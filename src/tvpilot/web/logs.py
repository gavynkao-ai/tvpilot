"""The Logs tab: debug consoles over UART, Telnet, and SSH, followed live in the browser.

Any number of sessions can be open at once. Each keeps its own history; the browser follows one
over Server-Sent Events and can send it command lines. Runs record every open session.
"""

import asyncio
import json
import re
import threading
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from tvpilot.devices.simulator import SimulatorConsole
from tvpilot.logs import (
    LogError,
    LogSession,
    SessionStatus,
    Transport,
    list_serial_ports,
    parse_source,
)

if TYPE_CHECKING:
    from tvpilot.web.app import WebState

SIM_SOURCE = "sim"
REPLAY_LINES = 2000  # lines a newly opened view starts with
WAIT_SLICE = 1.0  # see tvpilot.web.app
KEEPALIVE = 15.0
CONNECT_WAIT = 0.5  # seconds to wait so a quick failure is reported in the reply


class LogRegistry:
    """The open log sessions, by id. Thread-safe."""

    def __init__(self) -> None:
        self._sessions: dict[int, LogSession] = {}
        self._next = 1
        self._lock = threading.Lock()

    def adopt(self, session: LogSession) -> int:
        """Add a session that is already running."""
        with self._lock:
            session_id = self._next
            self._next += 1
            self._sessions[session_id] = session
            return session_id

    def get(self, session_id: int) -> LogSession:
        with self._lock:
            if session_id not in self._sessions:
                raise HTTPException(404, f"no log session {session_id}")
            return self._sessions[session_id]

    def items(self) -> list[tuple[int, LogSession]]:
        with self._lock:
            return sorted(self._sessions.items())

    def sessions(self) -> list[LogSession]:
        return [session for _, session in self.items()]

    def close(self, session_id: int) -> None:
        with self._lock:
            session = self._sessions.pop(session_id, None)
        if session is None:
            raise HTTPException(404, f"no log session {session_id}")
        session.close()

    def close_all(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for session in sessions:
            session.close()


class OpenLogRequest(BaseModel):
    source: str = Field(min_length=1, max_length=500)
    name: str | None = Field(default=None, max_length=60)
    password: str | None = Field(default=None, max_length=200)  # SSH; never stored in the URL


class SendRequest(BaseModel):
    text: str = Field(max_length=1000)


def session_info(session_id: int, session: LogSession) -> dict[str, Any]:
    return {
        "id": session_id,
        "name": session.name,
        "label": session.transport.label,
        "status": session.status.value,
        "error": session.error,
        "lines": session.next_id - session.first_id,
    }


def add_log_routes(app: FastAPI, state: "WebState") -> None:
    @app.get("/api/logs")
    def list_logs() -> dict[str, Any]:
        return {
            "sessions": [session_info(i, s) for i, s in state.logs.items()],
            "simulator": state.simulator is not None,
        }

    @app.get("/api/logs/ports")
    def ports() -> list[dict[str, str]]:
        return [
            {"device": port.device, "description": port.description} for port in list_serial_ports()
        ]

    @app.post("/api/logs")
    def open_log(body: OpenLogRequest) -> dict[str, Any]:
        transport = _transport(state, body)
        name = body.name or transport.label
        session = LogSession(transport, name=name, log_file=log_file_for(state.log_dir, name))
        session.start()
        session.wait_connected(CONNECT_WAIT)
        session_id = state.logs.adopt(session)
        return session_info(session_id, session)

    @app.delete("/api/logs/{session_id}")
    def close_log(session_id: int) -> dict[str, bool]:
        state.logs.close(session_id)
        return {"ok": True}

    @app.post("/api/logs/{session_id}/send")
    def send(session_id: int, body: SendRequest) -> dict[str, bool]:
        try:
            state.logs.get(session_id).send(body.text)
        except LogError as e:
            raise HTTPException(409, str(e)) from e
        return {"ok": True}

    @app.post("/api/logs/{session_id}/clear")
    def clear(session_id: int) -> dict[str, bool]:
        state.logs.get(session_id).clear()
        return {"ok": True}

    @app.get("/api/logs/{session_id}/download")
    def download(session_id: int) -> PlainTextResponse:
        session = state.logs.get(session_id)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        filename = f"{_slug(session.name)}-{stamp}.log"
        return PlainTextResponse(
            session.text(),
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/api/logs/{session_id}/stream")
    async def stream(
        request: Request, session_id: int, since: int = -1, follow: bool = True
    ) -> StreamingResponse:
        session = state.logs.get(session_id)
        last_seen = request.headers.get("last-event-id", "")
        if since >= 0:
            cursor = since
        elif last_seen.isdigit():  # the browser reconnecting after a dropped connection
            cursor = int(last_seen) + 1
        else:
            cursor = max(session.first_id, session.next_id - REPLAY_LINES)

        return StreamingResponse(
            _feed(request, session, cursor, follow=follow, closing=state.closing),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )


async def _feed(
    request: Request,
    session: LogSession,
    cursor: int,
    *,
    follow: bool,
    closing: threading.Event,
) -> AsyncIterator[str]:
    """Server-Sent Events with the session's new lines and status changes."""
    yield "retry: 2000\n\n"
    status = None
    idle = 0.0
    while True:
        lines = await asyncio.to_thread(
            session.lines_since, cursor, timeout=WAIT_SLICE if follow else 0.0
        )
        if lines or session.status != status:
            status = session.status
            message = {
                "lines": [line.to_dict() for line in lines],
                "status": status.value,
                "error": session.error,
            }
            if lines:
                cursor = lines[-1].id + 1
            yield f"id: {cursor - 1}\ndata: {json.dumps(message)}\n\n"
            idle = 0.0
        else:
            idle += WAIT_SLICE
            if idle >= KEEPALIVE:
                idle = 0.0
                yield ": keep-alive\n\n"
        closed = status is SessionStatus.CLOSED and not lines
        if closed or not follow or closing.is_set() or await request.is_disconnected():
            break


def _transport(state: "WebState", body: OpenLogRequest) -> Transport:
    if body.source.strip() == SIM_SOURCE:
        if state.simulator is None:
            raise HTTPException(400, "the simulator console needs tvpilot serve --device sim")
        return SimulatorConsole(state.simulator)
    try:
        return parse_source(body.source, password=body.password or None)
    except LogError as e:
        raise HTTPException(400, str(e)) from e


def log_file_for(log_dir: Path | None, name: str) -> Path | None:
    """A new file in ``log_dir`` for a session, or None when logs are not saved."""
    if log_dir is None:
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return log_dir / f"{_slug(name)}-{stamp}.log"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "log"
