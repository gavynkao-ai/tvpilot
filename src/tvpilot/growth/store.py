"""Feature requests: things a user asked the chat for that TVPilot cannot do yet.

The chat proposes a request when nothing it can do (a key press, a goal, a spec, watching the
screen, a log trigger, a pattern) does what the user asked; the user confirms it, and it is kept
in ``requests.json`` in the data folder. A request can then be handed to a coding agent (see
:mod:`tvpilot.growth.implement`), whose progress is kept on the request too.
"""

import json
import os
import threading
import time
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

REQUESTS_FILE = "requests.json"
MAX_SUMMARY = 120
MAX_DETAIL = 2000
MAX_REQUESTS = 200
MAX_LOG = 20_000  # characters of the coding agent's output kept on a request

# open: waiting; working: a coding agent is on it; ready: its change passed the checks and
# waits for review; failed: it did not; merged / closed: done with.
Status = Literal["open", "working", "ready", "failed", "merged", "closed"]
STATUSES: tuple[Status, ...] = ("open", "working", "ready", "failed", "merged", "closed")


class RequestError(Exception):
    """A request is invalid, missing, or cannot change that way."""


@dataclass(frozen=True)
class FeatureRequest:
    number: int
    summary: str  # one line: what the user wants
    detail: str  # why it cannot be done now, and what would be needed
    asked: str = ""  # the user's own words
    created: float = 0.0
    status: Status = "open"
    branch: str = ""  # the coding agent's git branch
    log: str = ""  # the coding agent's and the checks' output (the end of it)
    files: list[str] = field(default_factory=list)  # files the change touches

    @property
    def id(self) -> str:
        return f"{self.number:04d}"

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, **asdict(self)}


def _checked(summary: str, detail: str, asked: str) -> tuple[str, str, str]:
    summary = " ".join(summary.split())
    if not summary or len(summary) > MAX_SUMMARY:
        raise RequestError(f"a request needs a summary of 1-{MAX_SUMMARY} characters")
    detail = detail.strip()
    if len(detail) > MAX_DETAIL:
        raise RequestError(f"a request's detail can have at most {MAX_DETAIL} characters")
    return summary, detail, asked.strip()[:MAX_DETAIL]


class RequestStore:
    """The feature requests, newest last. Thread-safe; written atomically."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def all(self) -> list[FeatureRequest]:
        with self._lock:
            return self._load()

    def get(self, request_id: str) -> FeatureRequest:
        for request in self.all():
            if request.id == request_id:
                return request
        raise RequestError(f"no request {request_id}")

    def add(self, summary: str, detail: str = "", asked: str = "") -> FeatureRequest:
        summary, detail, asked = _checked(summary, detail, asked)
        with self._lock:
            requests = self._load()
            if len(requests) >= MAX_REQUESTS:
                raise RequestError(f"at most {MAX_REQUESTS} requests can be kept")
            number = max((r.number for r in requests), default=0) + 1
            request = FeatureRequest(number, summary, detail, asked, created=time.time())
            self._write([*requests, request])
        return request

    def update(self, request_id: str, **changes: Any) -> FeatureRequest:
        if "status" in changes and changes["status"] not in STATUSES:
            raise RequestError(f"unknown status {changes['status']!r}")
        if "log" in changes:
            changes["log"] = str(changes["log"])[-MAX_LOG:]
        with self._lock:
            requests = self._load()
            for index, request in enumerate(requests):
                if request.id == request_id:
                    requests[index] = replace(request, **changes)
                    self._write(requests)
                    return requests[index]
        raise RequestError(f"no request {request_id}")

    def remove(self, request_id: str) -> None:
        with self._lock:
            requests = self._load()
            kept = [r for r in requests if r.id != request_id]
            if len(kept) == len(requests):
                raise RequestError(f"no request {request_id}")
            self._write(kept)

    def _load(self) -> list[FeatureRequest]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as e:
            raise RequestError(f"cannot read {self.path}: {e}") from e
        requests = []
        for item in data.get("requests", []):
            try:
                requests.append(
                    FeatureRequest(
                        number=int(item["number"]),
                        summary=str(item["summary"]),
                        detail=str(item.get("detail", "")),
                        asked=str(item.get("asked", "")),
                        created=float(item.get("created", 0)),
                        status=item["status"] if item.get("status") in STATUSES else "open",
                        branch=str(item.get("branch", "")),
                        log=str(item.get("log", "")),
                        files=[str(f) for f in item.get("files", [])],
                    )
                )
            except (KeyError, TypeError, ValueError):
                continue  # one damaged entry does not hide the others
        return requests

    def _write(self, requests: list[FeatureRequest]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        data = {"requests": [asdict(r) for r in requests]}
        temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, self.path)
