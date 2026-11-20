"""Issues: a known-bad screen showed up again. Each is a folder with the evidence::

issues/
  0007/
    issue.json      {"number": 7, "pattern_name": "Decoder crash", "score": 0.96, ...}
    screen.jpg      what the TV showed
    sample.jpg      the pattern frame it matched
    log.txt         debug log lines around that moment
"""

import json
import os
import shutil
import sys
import threading
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

Status = Literal["open", "closed"]
# Raised by a known-bad screen, a log trigger, or a screen that stopped changing.
Kind = Literal["screen", "log", "frozen"]
FILES = ("screen.jpg", "sample.jpg", "log.txt")


class IssueError(Exception):
    """An issue could not be found."""


def default_data_dir() -> Path:
    """Where patterns and issues live: ``TVPILOT_DATA_DIR``, else the user's data folder."""
    if os.environ.get("TVPILOT_DATA_DIR"):
        return Path(os.environ["TVPILOT_DATA_DIR"])
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "tvpilot"
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "tvpilot"


@dataclass(frozen=True)
class Issue:
    id: str
    number: int
    pattern_id: str
    pattern_name: str
    score: float
    device: str = ""
    created: float = field(default_factory=time.time)
    status: Status = "open"
    note: str = ""
    log_lines: int = 0
    kind: Kind = "screen"
    trigger: str = ""  # with kind "log": the log line that raised it
    pressed: list[str] = field(default_factory=list)  # keys pressed when it was raised

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class IssueStore:
    """The issues in a folder, newest first. Thread-safe."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._lock = threading.Lock()

    def all(self) -> list[Issue]:
        with self._lock:
            issues = [issue for issue in map(self._read, self._folders()) if issue is not None]
        return sorted(issues, key=lambda issue: issue.number, reverse=True)

    def get(self, issue_id: str) -> Issue:
        with self._lock:
            issue = self._read(self._folder(issue_id))
        if issue is None:
            raise IssueError(f"no issue {issue_id!r}")
        return issue

    def file(self, issue_id: str, name: str) -> Path:
        if name not in FILES:
            raise IssueError(f"issues have no file {name!r}")
        path = self._folder(issue_id) / name
        if not path.is_file():
            raise IssueError(f"issue {issue_id!r} has no {name}")
        return path

    def create(
        self,
        *,
        pattern_id: str,
        pattern_name: str,
        score: float,
        device: str,
        screen: bytes,
        sample: bytes | None,  # the pattern's frame it matched; None for log triggers
        log: str,
        log_lines: int,
        kind: Kind = "screen",
        trigger: str = "",
        pressed: Sequence[str] = (),
    ) -> Issue:
        with self._lock:
            numbers = [int(folder.name) for folder in self._folders() if folder.name.isdigit()]
            number = max(numbers, default=0) + 1
            issue = Issue(
                f"{number:04d}",
                number,
                pattern_id,
                pattern_name,
                round(score, 3),
                device,
                log_lines=log_lines,
                kind=kind,
                trigger=trigger,
                pressed=list(pressed),
            )
            folder = self._folder(issue.id)
            folder.mkdir(parents=True)
            (folder / "screen.jpg").write_bytes(screen)
            if sample is not None:
                (folder / "sample.jpg").write_bytes(sample)
            (folder / "log.txt").write_text(log, encoding="utf-8")
            self._write(issue)
        return issue

    def append_log(self, issue_id: str, text: str, lines: int) -> Issue:
        """Add the log lines that arrived after the issue was raised."""
        with self._lock:
            issue = self._read(self._folder(issue_id))
            if issue is None:
                raise IssueError(f"no issue {issue_id!r}")
            with (self._folder(issue_id) / "log.txt").open("a", encoding="utf-8") as file:
                file.write(text)
            issue = replace(issue, log_lines=issue.log_lines + lines)
            self._write(issue)
        return issue

    def update(
        self, issue_id: str, *, status: Status | None = None, note: str | None = None
    ) -> Issue:
        with self._lock:
            issue = self._read(self._folder(issue_id))
            if issue is None:
                raise IssueError(f"no issue {issue_id!r}")
            if status is not None:
                issue = replace(issue, status=status)
            if note is not None:
                issue = replace(issue, note=note)
            self._write(issue)
        return issue

    def delete(self, issue_id: str) -> None:
        with self._lock:
            folder = self._folder(issue_id)
            if not (folder / "issue.json").is_file():
                raise IssueError(f"no issue {issue_id!r}")
            shutil.rmtree(folder)

    def _folders(self) -> list[Path]:
        return [p for p in self.root.iterdir() if p.is_dir()] if self.root.is_dir() else []

    def _folder(self, issue_id: str) -> Path:
        if not issue_id.isdigit():  # ids are numbers; this also keeps paths inside the root
            raise IssueError(f"no issue {issue_id!r}")
        return self.root / issue_id

    def _read(self, folder: Path) -> Issue | None:
        try:
            return Issue(**json.loads((folder / "issue.json").read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            return None

    def _write(self, issue: Issue) -> None:
        path = self._folder(issue.id) / "issue.json"
        path.write_text(json.dumps(issue.to_dict(), indent=2), encoding="utf-8")
