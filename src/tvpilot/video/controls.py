"""A camera's own picture controls (exposure, gain, white balance, sharpness, ...) on Linux.

:class:`CameraControls` reads and sets them through V4L2, also while the camera is streaming to
someone else. :class:`CameraSettings` remembers the values a person chose, per camera model, and
puts them back whenever the camera is opened: a camera forgets them when it loses power.
"""

import contextlib
import json
import os
import struct
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from tvpilot.video.v4l2 import ioctl_code, supported

CAMERA_FILE = "camera.json"  # in the data dir

INTEGER, BOOLEAN, MENU = 1, 2, 3
KINDS = {INTEGER: "int", BOOLEAN: "bool", MENU: "menu"}
FLAG_DISABLED, FLAG_READ_ONLY, FLAG_INACTIVE = 0x1, 0x4, 0x10

# The controls offered, by their names in v4l2-ctl. Switches between automatic and manual come
# before the values they lock: a value can only be set once its switch is on manual.
CONTROLS = {
    "auto_exposure": 0x009A0901,
    "exposure_time_absolute": 0x009A0902,  # in units of 0.1 ms
    "gain": 0x00980913,
    "white_balance_automatic": 0x0098090C,
    "white_balance_temperature": 0x0098091A,
    "focus_automatic_continuous": 0x009A090C,
    "focus_absolute": 0x009A090A,
    "brightness": 0x00980900,
    "contrast": 0x00980901,
    "saturation": 0x00980902,
    "sharpness": 0x0098091B,
    "gamma": 0x00980910,
    "backlight_compensation": 0x0098091C,
    "power_line_frequency": 0x00980918,
}

QUERY = struct.Struct("=II32siiiiI8x")  # id, type, name, minimum, maximum, step, default, flags
MENU_ITEM = struct.Struct("=II32sI")  # id, index, name, reserved
VALUE = struct.Struct("=Ii")  # id, value
G_CTRL = ioctl_code(3, 27, VALUE.size)
S_CTRL = ioctl_code(3, 28, VALUE.size)
QUERYCTRL = ioctl_code(3, 36, QUERY.size)
QUERYMENU = ioctl_code(3, 37, MENU_ITEM.size)


class ControlError(Exception):
    """The camera's controls cannot be read, or a value was refused."""


@dataclass(frozen=True)
class Control:
    name: str
    kind: str  # "int", "bool", or "menu"
    minimum: int
    maximum: int
    step: int
    default: int
    value: int
    active: bool  # False while its automatic switch is in charge
    options: dict[int, str] = field(default_factory=dict)  # of a menu

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def check(self, value: int) -> None:
        """Raise ControlError unless the camera can take this value."""
        if self.kind == "menu":
            if value not in self.options:
                known = ", ".join(f"{k} ({v})" for k, v in self.options.items())
                raise ControlError(f"{self.name} must be one of: {known}")
        elif not self.minimum <= value <= self.maximum:
            raise ControlError(f"{self.name} must be from {self.minimum} to {self.maximum}")
        elif (value - self.minimum) % max(1, self.step):
            raise ControlError(f"{self.name} goes in steps of {self.step} from {self.minimum}")


class CameraControls:
    """The controls of ``/dev/video<index>``."""

    def __init__(self, index: int) -> None:
        self.index = index
        self._fd = -1
        if not supported():
            raise ControlError("camera settings are available on Linux only")
        try:
            self._fd = os.open(f"/dev/video{index}", os.O_RDWR | os.O_NONBLOCK)
        except OSError as e:
            raise ControlError(f"cannot open camera {index}: {e.strerror}") from e

    @property
    def camera(self) -> str:
        """What the camera calls itself, with its USB ids: the same after replugging it."""
        node = Path(f"/sys/class/video4linux/video{self.index}")
        parts = []
        for path in ("name", "device/../idVendor", "device/../idProduct"):
            with contextlib.suppress(OSError):
                parts.append((node / path).read_text().strip())
        return " ".join(parts) or f"camera {self.index}"

    def all(self) -> list[Control]:
        """The controls this camera has, in the order of :data:`CONTROLS`."""
        found = (self._query(name) for name in CONTROLS)
        return [control for control in found if control is not None]

    def get(self, name: str) -> Control:
        control = self._query(name) if name in CONTROLS else None
        if control is None:
            raise ControlError(f"this camera has no control {name!r}")
        return control

    def set(self, name: str, value: int) -> None:
        control = self.get(name)
        control.check(value)
        if not control.active:
            raise ControlError(f"{name} is automatic now: switch it to manual first")
        try:
            self._ioctl(S_CTRL, VALUE.pack(CONTROLS[name], value))
        except OSError as e:
            raise ControlError(f"the camera refused {name}={value}: {e.strerror}") from e

    def apply(self, values: Mapping[str, int]) -> list[str]:
        """Set several values, switches first. Returns what could not be set, and why."""
        problems = []
        for name in sorted(values, key=lambda n: list(CONTROLS).index(n) if n in CONTROLS else -1):
            try:
                self.set(name, values[name])
            except ControlError as e:
                problems.append(str(e))
        return problems

    def reset(self) -> None:
        """Every control back to the camera's default; values first, their switches last."""
        for control in reversed(self.all()):
            if control.active and control.value != control.default:
                with contextlib.suppress(ControlError):
                    self.set(control.name, control.default)

    def close(self) -> None:
        if self._fd >= 0:
            os.close(self._fd)
            self._fd = -1

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def _query(self, name: str) -> Control | None:
        number = CONTROLS[name]
        try:
            data = self._ioctl(QUERYCTRL, QUERY.pack(number, 0, b"", 0, 0, 0, 0, 0))
            _, kind, _, minimum, maximum, step, default, flags = QUERY.unpack(data)
            if kind not in KINDS or flags & (FLAG_DISABLED | FLAG_READ_ONLY):
                return None
            _, value = VALUE.unpack(self._ioctl(G_CTRL, VALUE.pack(number, 0)))
        except OSError:
            return None
        options = self._options(number, minimum, maximum) if kind == MENU else {}
        active = not flags & FLAG_INACTIVE
        return Control(name, KINDS[kind], minimum, maximum, step, default, value, active, options)

    def _options(self, number: int, minimum: int, maximum: int) -> dict[int, str]:
        options = {}
        for index in range(minimum, maximum + 1):
            with contextlib.suppress(OSError):  # menus have gaps
                data = self._ioctl(QUERYMENU, MENU_ITEM.pack(number, index, b"", 0))
                label = MENU_ITEM.unpack(data)[2].split(b"\0")[0]
                options[index] = label.decode("utf-8", "replace")
        return options

    def _ioctl(self, request: int, data: bytes) -> bytes:
        import fcntl  # noqa: PLC0415 - not on Windows

        return fcntl.ioctl(self._fd, request, data)


@dataclass
class CameraSettings:
    """The values chosen for each camera, kept in a file."""

    path: Path
    open_controls: Any = CameraControls  # opens a camera's controls by index; tests replace it

    def saved(self, camera: str) -> dict[str, int]:
        values = self._load().get(camera, {})
        return {
            name: value
            for name, value in (values.items() if isinstance(values, dict) else ())
            if name in CONTROLS and type(value) is int
        }

    def set(self, index: int, values: Mapping[str, int]) -> list[Control]:
        """Set values on a camera and remember those it took; ControlError if one is refused."""
        with self.open_controls(index) as controls:
            before = self.saved(controls.camera)
            done: dict[str, int] = {}
            order = sorted(values, key=lambda n: list(CONTROLS).index(n) if n in CONTROLS else -1)
            try:
                for name in order:
                    controls.set(name, values[name])
                    done[name] = values[name]
            finally:
                if done:
                    self._save(controls.camera, before | done)
            result: list[Control] = controls.all()
            return result

    def reset(self, index: int) -> list[Control]:
        """The camera's defaults again, and nothing remembered for it."""
        with self.open_controls(index) as controls:
            controls.reset()
            self._save(controls.camera, {})
            result: list[Control] = controls.all()
            return result

    def restore(self, index: int) -> None:
        """Put the remembered values back on a camera just opened. Never fails: a camera without
        its settings still shows the TV."""
        with contextlib.suppress(ControlError, OSError), self.open_controls(index) as controls:
            controls.apply(self.saved(controls.camera))

    def _load(self) -> dict[str, Any]:
        with contextlib.suppress(OSError, ValueError):
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        return {}

    def _save(self, camera: str, values: dict[str, int]) -> None:
        data = self._load()
        data.pop(camera, None)
        if values:
            data[camera] = values
        self.path.parent.mkdir(parents=True, exist_ok=True)
        part = self.path.with_suffix(".part")
        part.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        part.replace(self.path)
