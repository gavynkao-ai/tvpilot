"""Saved console commands: lines often typed into a debug console, sent with one click or name.

They live in ``commands.json`` in the user data folder (like patterns and issues), never in the
project, since they are a person's own shortcuts. A command may have several lines; they are
sent one after another with a short pause, so a slow console does not drop characters.
"""

import json
import os
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from tvpilot.logs.session import LogSession

MAX_COMMANDS = 100
MAX_NAME = 40
MAX_TEXT = 1000
MAX_LINES = 20
LINE_DELAY = 0.2  # seconds between the lines of one command


class CommandError(ValueError):
    pass


@dataclass(frozen=True)
class Command:
    name: str
    text: str

    @property
    def lines(self) -> list[str]:
        return self.text.splitlines() or [""]


def checked(name: str, text: str) -> Command:
    """A command from user input, or :class:`CommandError` saying what is wrong with it."""
    name = name.strip()
    text = text.replace("\r\n", "\n").rstrip("\n")
    if not name or len(name) > MAX_NAME:
        raise CommandError(f"a command needs a name of 1-{MAX_NAME} characters")
    if "\n" in name or "\r" in name:
        raise CommandError("a command's name must be one line")
    if len(text) > MAX_TEXT:
        raise CommandError(f"a command may be at most {MAX_TEXT} characters")
    if len(text.splitlines()) > MAX_LINES:
        raise CommandError(f"a command may have at most {MAX_LINES} lines")
    return Command(name, text)


class CommandStore:
    """The saved commands, in the order they were added. Thread-safe."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def all(self) -> list[Command]:
        with self._lock:
            return self._load()

    def get(self, name: str) -> Command:
        for command in self.all():
            if command.name == name:
                return command
        raise CommandError(f"no saved command {name!r}")

    def save(self, command: Command, *, replace: str | None = None) -> list[Command]:
        """Add ``command``, or change the one named ``replace`` (or with the same name) in place."""
        with self._lock:
            commands = self._load()
            names = [c.name for c in commands]
            old = replace if replace in names else command.name
            if command.name != old and command.name in names:
                raise CommandError(f"there is already a command named {command.name!r}")
            if old in names:
                commands[names.index(old)] = command
            elif len(commands) >= MAX_COMMANDS:
                raise CommandError(f"at most {MAX_COMMANDS} commands can be saved")
            else:
                commands.append(command)
            self._write(commands)
            return commands

    def delete(self, name: str) -> list[Command]:
        with self._lock:
            commands = self._load()
            kept = [c for c in commands if c.name != name]
            if len(kept) == len(commands):
                raise CommandError(f"no saved command {name!r}")
            self._write(kept)
            return kept

    def _load(self) -> list[Command]:
        if not self.path.is_file():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return [checked(str(item["name"]), str(item["text"])) for item in data["commands"]]
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise CommandError(f"cannot read {self.path}: {e}") from e

    def _write(self, commands: list[Command]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {"commands": [asdict(command) for command in commands]}
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, self.path)  # never leave a half-written file


def send_command(
    session: LogSession,
    command: Command,
    *,
    delay: float = LINE_DELAY,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Send each line of ``command`` to the console.

    Raises:
        LogError: if the session is not connected (or stops being connected on the way).
    """
    for n, line in enumerate(command.lines):
        if n:
            sleep(delay)
        session.send(line)
