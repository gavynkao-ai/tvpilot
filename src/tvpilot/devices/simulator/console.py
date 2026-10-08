"""The simulated TV's debug console, as a log transport (``--log sim``).

It prints what the TV does (keys, app launches, settings changes) with a kernel-style uptime
stamp, and answers a few commands, so the Logs tab and log checks can be tried without hardware.
"""

import queue
import time
from collections.abc import Callable

from tvpilot.devices.simulator.tv import SimulatedTV
from tvpilot.logs.transports import LogError

HELP = "commands: help, state, apps, keys, crash"


class SimulatorConsole:
    """A :class:`~tvpilot.logs.transports.Transport` reading a :class:`SimulatedTV`'s console."""

    label = "simulator console"
    newline = b"\n"

    def __init__(self, tv: SimulatedTV, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.tv = tv
        self._clock = clock
        self._started = clock()
        self._queue: queue.Queue[str] = queue.Queue()
        self._input = b""
        self._open = False

    def open(self) -> None:
        self.tv.add_console_listener(self._print)
        self._open = True
        self._print(f"TVPilot simulator console. {HELP}")

    def read(self, timeout: float) -> bytes:
        if not self._open:
            raise LogError("the simulator console is closed")
        try:
            lines = [self._queue.get(timeout=timeout)]
        except queue.Empty:
            return b""
        while not self._queue.empty():
            lines.append(self._queue.get_nowait())
        return "".join(lines).encode()

    def write(self, data: bytes) -> None:
        if not self._open:
            raise LogError("the simulator console is closed")
        self._input += data
        while b"\n" in self._input:
            line, self._input = self._input.split(b"\n", 1)
            self._command(line.decode(errors="replace").strip())

    def close(self) -> None:
        self.tv.remove_console_listener(self._print)
        self._open = False

    def _print(self, message: str) -> None:
        self._queue.put(f"[{self._clock() - self._started:12.6f}] {message}\n")

    def _command(self, command: str) -> None:
        if not command:
            return
        if command == "help":
            self._print(HELP)
        elif command == "state":
            self._print(self.tv.describe())
        elif command == "apps":
            for app in self.tv.installed_apps:
                self._print(f"{app.id:>8}  {app.name}")
        elif command == "keys":
            self._print("last keys: " + (" ".join(self.tv.key_log[-20:]) or "(none)"))
        elif command == "crash":
            self._print("Kernel panic - not syncing: simulated crash (the 'crash' command)")
        else:
            self._print(f"sh: {command.split(maxsplit=1)[0]}: not found")
