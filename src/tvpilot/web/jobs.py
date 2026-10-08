"""Background jobs (runs, goals, spec generation) and the event feed the browser follows."""

import threading
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

MAX_EVENTS = 2000  # older events are dropped; a job's own events are far fewer

Event = dict[str, Any]


class JobBusyError(Exception):
    """Another job is still running."""


@dataclass
class Job:
    id: int
    kind: str  # "run", "goal", or "generate"
    title: str
    first_event: int  # id of this job's first event, so late subscribers can catch up
    status: str = "running"  # running, passed, failed, stopped, error
    started: float = field(default_factory=time.time)
    stop_requested: threading.Event = field(default_factory=threading.Event)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "title": self.title, "status": self.status}


JobBody = Callable[[Job, Callable[[Event], None]], dict[str, Any]]
"""Does the work. Gets the job and a ``publish`` function; returns fields for the final event,
including ``status``."""


class JobManager:
    """Runs one job at a time on a worker thread and records everything it reports."""

    def __init__(self) -> None:
        self._events: list[Event] = []
        self._base = 0  # id of ``self._events[0]``
        self._changed = threading.Condition()
        self._next_job = 1
        self.current: Job | None = None

    @property
    def busy(self) -> bool:
        return self.current is not None and self.current.status == "running"

    @property
    def next_event_id(self) -> int:
        with self._changed:
            return self._base + len(self._events)

    def publish(self, event: Event) -> None:
        with self._changed:
            event = {"id": self._base + len(self._events), **event}
            self._events.append(event)
            if len(self._events) > MAX_EVENTS:
                drop = len(self._events) - MAX_EVENTS
                del self._events[:drop]
                self._base += drop
            self._changed.notify_all()

    def events_since(self, cursor: int, *, timeout: float = 0.0) -> list[Event]:
        """Events with ``id >= cursor``, waiting up to ``timeout`` seconds for one to arrive."""
        with self._changed:
            self._changed.wait_for(lambda: self._base + len(self._events) > cursor, timeout)
            return self._events[max(0, cursor - self._base) :]

    def replay_cursor(self) -> int:
        """Where a new subscriber should start: the current (or last) job's first event."""
        return self.current.first_event if self.current else self.next_event_id

    def start(self, kind: str, title: str, body: JobBody) -> Job:
        with self._changed:
            if self.busy:
                raise JobBusyError("another job is running")
            job = Job(self._next_job, kind, title, first_event=self._base + len(self._events))
            self._next_job += 1
            self.current = job
        self.publish({"type": "job_started", "job": job.to_dict()})
        threading.Thread(target=self._work, args=(job, body), daemon=True).start()
        return job

    def stop(self) -> bool:
        """Ask the running job to stop at its next checkpoint."""
        job = self.current
        if job is None or job.status != "running":
            return False
        job.stop_requested.set()
        self.publish({"type": "log", "message": "Stopping…"})
        return True

    def wait(self, timeout: float = 30.0) -> Job | None:
        """Block until the current job finishes (for tests and scripts)."""
        deadline = time.monotonic() + timeout
        while self.busy and time.monotonic() < deadline:
            time.sleep(0.01)
        return self.current

    def _work(self, job: Job, body: JobBody) -> None:
        try:
            outcome = body(job, self.publish)
        except Exception as e:  # report anything; the server must keep running
            traceback.print_exc()
            outcome = {"status": "error", "message": f"{type(e).__name__}: {e}"}
        job.status = str(outcome.get("status", "error"))
        self.publish({"type": "job_finished", **outcome, "job": job.to_dict()})
