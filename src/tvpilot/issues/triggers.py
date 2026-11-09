"""Log triggers: debug log lines (a kernel panic, a crash message) that raise an issue.

While watching, every new line from the open consoles is checked against the triggers. A match
raises an issue at once, with the screen at that moment and the log around it, so a crash seen
only in the UART log still gets its screenshot. A trigger rests for the watcher's ``cooldown``
after raising, so a burst of matching lines is one issue.

Triggers live in ``log_triggers.json`` in the data folder, next to the patterns.
"""

import json
import os
import re
import threading
import uuid
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

TRIGGERS_FILE = "log_triggers.json"  # in the data folder
MAX_TRIGGERS = 50
MAX_NAME = 80
MAX_PATTERN = 300


class TriggerError(ValueError):
    pass


@dataclass(frozen=True)
class LogTrigger:
    id: str
    name: str
    pattern: str  # a regular expression, searched case-insensitively in each line
    enabled: bool = True

    def regex(self) -> re.Pattern[str]:
        return re.compile(self.pattern, re.IGNORECASE)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _checked(name: str, pattern: str) -> tuple[str, str]:
    name = name.strip()
    if not name or len(name) > MAX_NAME:
        raise TriggerError(f"a trigger needs a name of 1-{MAX_NAME} characters")
    if not pattern or len(pattern) > MAX_PATTERN:
        raise TriggerError(f"a trigger needs a pattern of 1-{MAX_PATTERN} characters")
    try:
        re.compile(pattern)
    except re.error as e:
        raise TriggerError(f"invalid pattern: {e}") from e
    return name, pattern


class LogTriggerStore:
    """The log triggers, in the order they were added. Thread-safe."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        # (file mtime, size) and the triggers read then; mtimes can be coarse, hence the size
        self._cache: tuple[tuple[int, int], list[LogTrigger]] | None = None

    def all(self) -> list[LogTrigger]:
        with self._lock:
            return self._load()

    def enabled(self) -> list[LogTrigger]:
        return [trigger for trigger in self.all() if trigger.enabled]

    def add(self, name: str, pattern: str) -> LogTrigger:
        name, pattern = _checked(name, pattern)
        with self._lock:
            triggers = self._load()
            if len(triggers) >= MAX_TRIGGERS:
                raise TriggerError(f"at most {MAX_TRIGGERS} log triggers can be kept")
            trigger = LogTrigger(uuid.uuid4().hex[:8], name, pattern)
            self._write([*triggers, trigger])
        return trigger

    def update(
        self,
        trigger_id: str,
        *,
        name: str | None = None,
        pattern: str | None = None,
        enabled: bool | None = None,
    ) -> LogTrigger:
        with self._lock:
            triggers = self._load()
            index = self._index(triggers, trigger_id)
            trigger = triggers[index]
            new_name, new_pattern = _checked(
                trigger.name if name is None else name,
                trigger.pattern if pattern is None else pattern,
            )
            trigger = replace(
                trigger,
                name=new_name,
                pattern=new_pattern,
                enabled=trigger.enabled if enabled is None else enabled,
            )
            triggers[index] = trigger
            self._write(triggers)
        return trigger

    def delete(self, trigger_id: str) -> None:
        with self._lock:
            triggers = self._load()
            del triggers[self._index(triggers, trigger_id)]
            self._write(triggers)

    @staticmethod
    def _index(triggers: list[LogTrigger], trigger_id: str) -> int:
        for index, trigger in enumerate(triggers):
            if trigger.id == trigger_id:
                return index
        raise TriggerError(f"no log trigger {trigger_id!r}")

    def _load(self) -> list[LogTrigger]:
        """The triggers in the file; read again only when it changed (the watcher asks often)."""
        try:
            stat = self.path.stat()
            stamp = (stat.st_mtime_ns, stat.st_size)
        except FileNotFoundError:
            return []
        except OSError as e:
            raise TriggerError(f"cannot read {self.path}: {e}") from e
        if self._cache is not None and self._cache[0] == stamp:
            return list(self._cache[1])
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            triggers = []
            for item in data["triggers"]:
                name, pattern = _checked(str(item["name"]), str(item["pattern"]))
                triggers.append(
                    LogTrigger(str(item["id"]), name, pattern, bool(item.get("enabled", True)))
                )
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise TriggerError(f"cannot read {self.path}: {e}") from e
        self._cache = (stamp, triggers)
        return list(triggers)

    def _write(self, triggers: list[LogTrigger]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {"triggers": [trigger.to_dict() for trigger in triggers]}
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, self.path)
        self._cache = None
