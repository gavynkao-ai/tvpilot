"""Serve a :class:`SimulatedTV` over the Roku ECP HTTP API.

Implements the subset of ECP that TVPilot uses, so :class:`~tvpilot.devices.roku.RokuDevice`
talks to the simulator exactly as it talks to real hardware. ``GET /sim/state`` additionally
returns the simulator state as JSON and ``GET /sim/screenshot.png`` the current picture.
"""

import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import TracebackType
from typing import Self
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET

from tvpilot.devices.base import App
from tvpilot.devices.simulator.render import render
from tvpilot.devices.simulator.tv import SimulatedTV

XML_TYPE = "text/xml; charset=utf-8"
POLL_INTERVAL = 0.05  # seconds; bounds how long stop() waits for the serve loop


class _SimHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], tv: SimulatedTV) -> None:
        super().__init__(address, _ECPHandler)
        self.tv = tv


class _ECPHandler(BaseHTTPRequestHandler):
    server: _SimHTTPServer

    def do_POST(self) -> None:
        command, _, arg = urlsplit(self.path).path.strip("/").partition("/")
        arg = unquote(arg)
        tv = self.server.tv
        if command in ("keypress", "keydown") and arg:
            try:
                tv.press(arg)
            except ValueError:
                self._send(400)
                return
            self._send(200)
        elif command == "keyup" and arg:
            self._send(200)
        elif command == "launch" and arg:
            try:
                tv.launch(arg)
            except KeyError:
                self._send(404)
                return
            self._send(200)
        else:
            self._send(404)

    def do_GET(self) -> None:
        path = urlsplit(self.path).path.rstrip("/")
        tv = self.server.tv
        if path == "/query/apps":
            root = ET.Element("apps")
            for app in tv.installed_apps:
                root.append(_app_element(app))
            self._send_xml(root)
        elif path == "/query/active-app":
            root = ET.Element("active-app")
            active = tv.active_app
            if active is None:
                ET.SubElement(root, "app").text = "Roku"
            else:
                root.append(_app_element(active))
            self._send_xml(root)
        elif path == "/query/device-info":
            info = tv.device_info
            root = ET.Element("device-info")
            fields = {
                "friendly-device-name": info.name,
                "model-name": info.model,
                "serial-number": info.serial,
                "software-version": info.software_version,
                "power-mode": "PowerOn" if tv.power_on else "DisplayOff",
            }
            for tag, value in fields.items():
                ET.SubElement(root, tag).text = value
            self._send_xml(root)
        elif path == "/query/media-player":
            # Simulated apps play on-demand video: never live.
            root = ET.Element("player", state="none", error="false")
            active = tv.active_app
            if active is not None and tv.loading is None:
                root.set("state", "play" if tv.playing else "pause")
                ET.SubElement(root, "plugin", id=active.id, name=active.name)
                ET.SubElement(root, "is_live").text = "false"
            self._send_xml(root)
        elif path == "/sim/screenshot.png":
            buffer = io.BytesIO()
            render(tv.view()).save(buffer, format="PNG")
            self._send(200, buffer.getvalue(), "image/png")
        elif path == "/sim/state":
            self._send(200, json.dumps(tv.snapshot()).encode(), "application/json")
        else:
            self._send(404)

    def _send_xml(self, root: ET.Element) -> None:
        self._send(200, ET.tostring(root, encoding="utf-8", xml_declaration=True), XML_TYPE)

    def _send(self, status: int, body: bytes = b"", content_type: str = XML_TYPE) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


def _app_element(app: App) -> ET.Element:
    element = ET.Element("app", id=app.id, type="appl", version=app.version)
    element.text = app.name
    return element


class SimulatorServer:
    """An ECP server for a simulated TV.

    Binds immediately (``port=0`` picks a free port). Use as a context manager to serve in a
    background thread, or call :meth:`serve_forever` to block.
    """

    def __init__(
        self, tv: SimulatedTV | None = None, *, host: str = "127.0.0.1", port: int = 0
    ) -> None:
        self.tv = tv or SimulatedTV()
        self._httpd = _SimHTTPServer((host, port), self.tv)
        self._thread: threading.Thread | None = None

    @property
    def host(self) -> str:
        return str(self._httpd.server_address[0])

    @property
    def port(self) -> int:
        return int(self._httpd.server_address[1])

    def start(self) -> Self:
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            args=(POLL_INTERVAL,),
            name="tvpilot-simulator",
            daemon=True,
        )
        self._thread.start()
        return self

    def serve_forever(self) -> None:
        try:
            self._httpd.serve_forever()
        finally:
            self._httpd.server_close()

    def stop(self) -> None:
        if self._thread is not None:
            self._httpd.shutdown()
            self._thread.join()
            self._thread = None
        self._httpd.server_close()

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.stop()
