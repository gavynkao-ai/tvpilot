"""Choosing the TV and the screen in the web UI while the server runs.

The TV is a Roku at an address typed in (or found on the network), or the built-in simulator
when the server was started with ``--device sim``. The screen is a capture card picked from
the cameras on this computer, the simulator's own picture, or none. Switching is refused while
a job, a recording, or the issue watcher is using the current ones.
"""

import base64
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from fastapi import FastAPI, HTTPException
from PIL import Image
from pydantic import BaseModel, Field

from tvpilot.devices import DeviceError, RokuDevice, TVDevice
from tvpilot.devices.discovery import DiscoveredDevice, discover
from tvpilot.devices.roku import ECP_PORT
from tvpilot.devices.simulator import SimulatedTV
from tvpilot.video import FrameError, FrameSource, SimulatorFrameSource, encode_jpeg, is_blank
from tvpilot.video.capture import MAX_CAMERAS, Camera, CaptureCardSource, list_cameras
from tvpilot.video.controls import CameraSettings
from tvpilot.video.shared import LatestFrame

if TYPE_CHECKING:
    from tvpilot.web.app import WebState

SIM = "sim"
NO_SCREEN = "none"
SIMULATOR_SCREEN = "simulator"
CAMERA_FPS = 30  # a capture card keeps up with a smooth live view; the simulator draws each frame
SIM_FPS = 10
PREVIEW_WIDTH = 320
DISCOVER_SECONDS = 3.0
MAX_PORT = 65535
HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,252})")
# Opening capture devices concurrently crashes the DirectShow/Media Foundation
# backends on Windows; only one browser request may probe cameras at a time.
CAMERA_SCAN_LOCK = threading.Lock()


class DeviceRequest(BaseModel):
    address: str = Field(min_length=1, max_length=260)  # HOST, HOST:PORT, or "sim"


class ScreenRequest(BaseModel):
    kind: Literal["camera", "simulator", "none"]
    index: int | None = Field(default=None, ge=0, lt=MAX_CAMERAS)


def _open_roku(host: str, port: int) -> TVDevice:
    """A Roku client, once the TV has answered (without the retries meant for busy TVs)."""
    with RokuDevice(host, port=port, retry_delays=()) as probe:
        probe.info()
    return RokuDevice(host, port=port)


@dataclass
class Connection:
    """What the TV and the screen can be switched to, and what is in use now."""

    simulator: SimulatedTV | None = None  # with --device sim: stays available to switch back
    sim_device: TVDevice | None = None  # the client of the simulator's ECP server
    screen_label: str = NO_SCREEN  # "simulator", "camera 1", a screenshot URL, or "none"
    open_device: Callable[[str, int], TVDevice] = _open_roku
    open_camera: Callable[[int], FrameSource] = CaptureCardSource
    find_cameras: Callable[..., list[Camera]] = list_cameras
    find_devices: Callable[[float], list[DiscoveredDevice]] = discover
    camera_settings: CameraSettings | None = None  # picture settings, remembered per camera
    camera_fps: float = CAMERA_FPS
    opened: list[LatestFrame] = field(default_factory=list)  # screens opened here

    @property
    def camera_index(self) -> int | None:
        name, _, index = self.screen_label.partition(" ")
        return int(index) if name == "camera" and index.isdigit() else None

    def close(self) -> None:
        for screen in self.opened:
            _close_screen(screen)
        self.opened.clear()


def parse_address(address: str) -> tuple[str, int]:
    """``HOST`` or ``HOST:PORT`` from the browser, checked so it can only name a host."""
    host, sep, port_text = address.strip().rpartition(":")
    if not sep:
        host, port_text = address.strip(), str(ECP_PORT)
    if not HOST.fullmatch(host) or not port_text.isdigit() or not 0 < int(port_text) <= MAX_PORT:
        raise HTTPException(400, "enter the TV's address, e.g. 192.168.1.20 or 192.168.1.20:8060")
    return host, int(port_text)


def describe(state: "WebState") -> dict[str, Any]:
    connection = state.connection
    return {
        "device": state.device_label,
        "simulator_available": connection.simulator is not None,
        "screen": connection.screen_label,
        "camera": connection.camera_index,
        "has_screen": state.screen is not None,
    }


def _changed(state: "WebState") -> dict[str, Any]:
    """Tell every open page about the new TV or screen; return what the caller shows."""
    info = describe(state)
    state.jobs.publish({"type": "connection", "connection": info})
    return info


def add_connection_routes(app: FastAPI, state: "WebState") -> None:  # noqa: PLR0915 - routes
    @app.get("/api/connection")
    def get_connection() -> dict[str, Any]:
        return describe(state)

    @app.get("/api/connection/discover")
    def find_devices() -> list[dict[str, Any]]:
        try:
            found = state.connection.find_devices(DISCOVER_SECONDS)
        except OSError as e:
            raise HTTPException(502, f"cannot search the network: {e}") from e
        return [{"host": d.host, "port": d.port} for d in found]

    @app.get("/api/connection/cameras")
    def cameras() -> list[dict[str, Any]]:
        """The cameras on this computer with a preview each; the one in use is not reopened."""
        connection = state.connection
        in_use = connection.camera_index
        try:
            with CAMERA_SCAN_LOCK:
                found = connection.find_cameras(skip=() if in_use is None else (in_use,))
        except FrameError as e:
            raise HTTPException(503, str(e)) from e
        listed = [_camera(camera.index, camera.backend, camera.preview) for camera in found]
        if in_use is not None and state.screen is not None:
            try:
                listed.append(_camera(in_use, "", state.screen.capture(), in_use=True))
            except FrameError:
                listed.append({"index": in_use, "in_use": True, "preview": None})
        return sorted(listed, key=lambda camera: camera["index"])

    @app.put("/api/connection/device")
    def set_device(body: DeviceRequest) -> dict[str, Any]:
        _require_unused(state)
        connection = state.connection
        if body.address.strip().lower() == SIM:
            if connection.simulator is None or connection.sim_device is None:
                raise HTTPException(400, "the simulator needs tvpilot serve --device sim")
            _switch_device(state, connection.sim_device, SIM, connection.simulator)
            if state.screen is None:
                _switch_screen(state, _open_simulator_screen(connection), SIMULATOR_SCREEN)
            return _changed(state)
        host, port = parse_address(body.address)
        try:
            device = connection.open_device(host, port)
        except DeviceError as e:
            raise HTTPException(
                502,
                f"{e}. Check the address, and that the TV allows control by mobile apps "
                "(Settings > System > Advanced system settings).",
            ) from e
        _switch_device(state, device, host if port == ECP_PORT else f"{host}:{port}", None)
        if connection.screen_label == SIMULATOR_SCREEN:  # the simulator's picture is not this TV
            _switch_screen(state, None, NO_SCREEN)
        return _changed(state)

    @app.put("/api/connection/screen")
    def set_screen(body: ScreenRequest) -> dict[str, Any]:
        _require_unused(state)
        connection = state.connection
        if body.kind == "none":
            _switch_screen(state, None, NO_SCREEN)
        elif body.kind == "simulator":
            if state.simulator is None:
                raise HTTPException(400, "the simulator's picture needs the simulator as the TV")
            _switch_screen(state, _open_simulator_screen(connection), SIMULATOR_SCREEN)
        else:
            if body.index is None:
                raise HTTPException(400, "choose a camera")
            if body.index == connection.camera_index:
                return describe(state)
            # Let go of the current camera first: it may be the same device under a new index.
            _switch_screen(state, None, NO_SCREEN)
            try:
                source = connection.open_camera(body.index)
            except FrameError as e:
                _changed(state)  # the old screen is gone either way
                raise HTTPException(503, str(e)) from e
            screen = LatestFrame(source, fps=connection.camera_fps).start()
            connection.opened.append(screen)
            _switch_screen(state, screen, f"camera {body.index}")
        return _changed(state)


def _camera(
    index: int, backend: str, preview: Image.Image, *, in_use: bool = False
) -> dict[str, Any]:
    jpeg = encode_jpeg(preview, max_width=PREVIEW_WIDTH, quality=70)
    return {
        "index": index,
        "backend": backend,
        "width": preview.width,
        "height": preview.height,
        "in_use": in_use,
        "blank": is_blank(preview),
        "preview": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii"),
    }


def _require_unused(state: "WebState") -> None:
    if state.jobs.busy:
        raise HTTPException(409, "a job is running; stop it first")
    if state.recorder is not None:
        raise HTTPException(409, "recording; stop the recording first")
    watcher = state.issues.watcher if state.issues else None
    if watcher is not None and watcher.running:
        raise HTTPException(409, "watching for issues; stop watching first")


def _open_simulator_screen(connection: Connection) -> LatestFrame:
    assert connection.simulator is not None
    screen = LatestFrame(SimulatorFrameSource(connection.simulator), fps=SIM_FPS).start()
    connection.opened.append(screen)
    return screen


def _switch_device(
    state: "WebState", device: TVDevice, label: str, simulator: SimulatedTV | None
) -> None:
    with state.device_lock:
        old, state.device = state.device, device
        state.device_label = label
        state.simulator = simulator
        state.describe = simulator.describe if simulator else None
    if old is not device and old is not state.connection.sim_device:
        _close(old)


def _switch_screen(state: "WebState", screen: LatestFrame | None, label: str) -> None:
    old, state.screen = state.screen, screen
    state.connection.screen_label = label
    if old is not None and old is not screen:
        _close_screen(old)
        if old in state.connection.opened:
            state.connection.opened.remove(old)
    # The issue watcher reads frames from the screen it was started with: start a new one.
    if state.issues is not None and state.issues.watcher is not None:
        state.issues.watcher = None


def _close_screen(screen: FrameSource) -> None:
    """Stop a screen and the device behind it (closing twice is harmless)."""
    if isinstance(screen, LatestFrame):
        screen.stop()
        screen = screen.source
    _close(screen)


def _close(thing: object) -> None:
    close = getattr(thing, "close", None)
    if callable(close):
        close()
