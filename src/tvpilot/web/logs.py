"""The Logs tab: debug consoles over UART, Telnet, and SSH, followed live in the browser.

Any number of sessions can be open at once. Each keeps its own history; the browser follows one
over Server-Sent Events and can send it command lines, typed or saved. Runs record every open
session.
"""

import asyncio
import base64
import json
import re
import secrets
import threading
from collections.abc import AsyncIterator
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from tvpilot.devices.simulator import SimulatorConsole
from tvpilot.issues.store import default_data_dir
from tvpilot.logs import (
    CommandError,
    CommandStore,
    LogError,
    LogSession,
    SerialSettings,
    SerialTransport,
    SessionStatus,
    Transport,
    list_serial_ports,
    parse_source,
    send_command,
)
from tvpilot.logs.commands import Command, checked
from tvpilot.logs.digest import MAX_KEYWORD, MAX_KEYWORDS, search
from tvpilot.logs.session import RAW_KEEP

if TYPE_CHECKING:
    from tvpilot.web.app import WebState

SIM_SOURCE = "sim"
REPLAY_LINES = 2000  # lines a newly opened view starts with
WAIT_SLICE = 1.0  # see tvpilot.web.app
KEEPALIVE = 15.0
MAX_WRITE = 8192  # characters in one terminal message
WS_POLICY_VIOLATION = 1008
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

    def using_port(self, port: str) -> tuple[int, LogSession] | None:
        """The session that has this serial port, if any (Windows names ignore case)."""
        wanted = port.casefold()
        for session_id, session in self.items():
            transport = session.transport
            if isinstance(transport, SerialTransport) and transport.port.casefold() == wanted:
                return session_id, session
        return None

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


class WriteRequest(BaseModel):
    data: str = Field(min_length=1, max_length=8192)  # keys as typed, e.g. "" for Ctrl+C


class SessionChange(BaseModel):
    newline: Literal["cr", "lf", "crlf"] | None = None


class SerialRequest(BaseModel):
    baud: int = Field(gt=0, le=12_000_000)
    bits: Literal[5, 6, 7, 8] = 8
    parity: Literal["N", "E", "O", "M", "S"] = "N"
    stop: float = 1.0  # 1, 1.5, or 2 (checked by SerialSettings)
    flow: Literal["none", "rtscts", "xonxoff", "dsrdtr"] = "none"


class KeywordsRequest(BaseModel):
    keywords: list[str] = Field(max_length=MAX_KEYWORDS)


class FileRequest(BaseModel):
    on: bool


class BreakRequest(BaseModel):
    duration: float = Field(default=0.25, ge=0.01, le=5.0)


class LinesRequest(BaseModel):
    dtr: bool | None = None
    rts: bool | None = None


class CommandRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    text: str = Field(max_length=5000)
    replace: str | None = Field(default=None, max_length=200)  # the name it had before


class RunRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)


def tv_logs(state: "WebState") -> list[LogSession]:
    """The logs of the connected TV: the simulator's console says nothing about a real one."""
    return [
        session
        for session in state.logs.sessions()
        if state.simulator is not None or not isinstance(session.transport, SimulatorConsole)
    ]


def describe_logs(state: "WebState") -> str:
    """The open debug logs and what is new in them, for the chat's model."""
    shown = tv_logs(state)
    if not shown:
        return "No debug log is open."
    lines = [
        f"- id {session_id}: {session.name}, {session.status.value}"
        + (f" ({session.error})" if session.error else "")
        for session_id, session in state.logs.items()
        if session in shown
    ]
    news = state.chat_logs.new() or "no new lines."
    watched = ", ".join(state.log_keywords.texts) or "none"
    return (
        "Open debug logs:\n"
        + "\n".join(lines)
        + f"\nWatched keywords: {watched}.\nIn the logs since your last answer: {news}"
    )


def session_info(session_id: int, session: LogSession) -> dict[str, Any]:
    return {
        "id": session_id,
        "name": session.name,
        "label": session.transport.label,
        "status": session.status.value,
        "error": session.error,
        "lines": session.next_id - session.first_id,
        "newline": session.newline_name,
        "serial": isinstance(session.transport, SerialTransport),
        "file": str(path) if (path := session.saving_to) else None,
    }


def add_log_routes(app: FastAPI, state: "WebState") -> None:  # noqa: PLR0915 - routes
    @app.get("/api/logs")
    def list_logs() -> dict[str, Any]:
        return {
            "sessions": [session_info(i, s) for i, s in state.logs.items()],
            "simulator": state.simulator is not None,
            "keywords": list(state.log_keywords.texts),
        }

    @app.put("/api/logs/keywords")
    def set_keywords(body: KeywordsRequest) -> dict[str, Any]:
        """What the assistant and the agent are told about when it appears in a log."""
        if body.keywords and not tv_logs(state):
            raise HTTPException(409, "no debug log is open: open one first")
        try:
            state.log_keywords.set(body.keywords)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"ok": True, "keywords": list(state.log_keywords.texts)}

    @app.get("/api/logs/search")
    def search_logs(text: str) -> dict[str, Any]:
        if not 1 <= len(text) <= MAX_KEYWORD:
            raise HTTPException(400, f"search for 1 to {MAX_KEYWORD} characters")
        sessions = tv_logs(state)
        if not sessions:
            raise HTTPException(409, "no debug log is open: open one first")
        return dict(search(sessions, text))

    @app.get("/api/logs/ports")
    def ports() -> list[dict[str, str]]:
        return [
            {"device": port.device, "description": port.description} for port in list_serial_ports()
        ]

    @app.post("/api/logs")
    def open_log(body: OpenLogRequest) -> dict[str, Any]:
        transport = _transport(state, body)
        if isinstance(transport, SerialTransport):
            # A serial port has one reader at a time; a second session could never open it and
            # would retry forever ("access denied" on Windows). Hand back the one that has it.
            existing = state.logs.using_port(transport.port)
            if existing is not None:
                return session_info(*existing)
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

    @app.post("/api/logs/{session_id}/write")
    def write(session_id: int, body: WriteRequest) -> dict[str, bool]:
        """Keys typed in the terminal view, sent as they are."""
        try:
            state.logs.get(session_id).write(body.data.encode("utf-8"))
        except LogError as e:
            raise HTTPException(409, str(e)) from e
        return {"ok": True}

    @app.websocket("/api/logs/{session_id}/terminal")
    async def terminal(websocket: WebSocket, session_id: int) -> None:
        """Keys typed in the terminal view over one open connection: each text message is
        sent to the console as it is, without the cost of a request per key. Errors come back
        as ``{"error": ...}`` messages; the output still arrives on the session's stream."""
        if not _allowed(websocket, state.token):
            await websocket.close(code=WS_POLICY_VIOLATION)
            return
        try:
            session = state.logs.get(session_id)
        except HTTPException:
            await websocket.close(code=WS_POLICY_VIOLATION)
            return
        await websocket.accept()
        try:
            while not state.closing.is_set():
                data = await websocket.receive_text()
                if not data or len(data) > MAX_WRITE:
                    continue
                try:
                    # A write can block (flow control holding it back): keep the server free.
                    await asyncio.to_thread(session.write, data.encode("utf-8"))
                except LogError as e:
                    await websocket.send_json({"error": str(e)})
        except WebSocketDisconnect:
            pass

    @app.patch("/api/logs/{session_id}")
    def change_session(session_id: int, body: SessionChange) -> dict[str, Any]:
        session = state.logs.get(session_id)
        if body.newline is not None:
            session.set_newline(body.newline)
        return session_info(session_id, session)

    _add_serial_routes(app, state)

    @app.post("/api/logs/{session_id}/file")
    def save_to_file(session_id: int, body: FileRequest) -> dict[str, Any]:
        """Start or stop writing the session's lines to a file, like a terminal's log."""
        session = state.logs.get(session_id)
        if body.on and session.saving_to is None:
            folder = state.log_dir or _data_dir(state) / "logs"
            path = log_file_for(folder, session.name)
            assert path is not None
            try:
                session.start_file(path)
            except OSError as e:
                raise HTTPException(500, f"cannot write {path}: {e.strerror}") from e
        elif not body.on:
            session.stop_file()
        return session_info(session_id, session)

    @app.get("/api/logs/{session_id}/raw")
    def raw(session_id: int, limit: int = 4096) -> dict[str, Any]:
        """The last bytes received as they came, for a hex view."""
        data, offset = state.logs.get(session_id).raw(max(0, min(limit, RAW_KEEP)))
        return {"data": base64.b64encode(data).decode("ascii"), "offset": offset}

    @app.post("/api/logs/{session_id}/clear")
    def clear(session_id: int) -> dict[str, bool]:
        state.logs.get(session_id).clear()
        return {"ok": True}

    _add_command_routes(app, state)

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


def _add_serial_routes(app: FastAPI, state: "WebState") -> None:
    """A UART's controls: framing while connected, a break, and the DTR and RTS lines."""

    def serial(session_id: int) -> tuple[LogSession, SerialTransport]:
        session = state.logs.get(session_id)
        if not isinstance(session.transport, SerialTransport):
            raise HTTPException(400, f"{session.name} is not a serial port")
        return session, session.transport

    def describe(session: LogSession, transport: SerialTransport) -> dict[str, Any]:
        lines = None
        if session.status is SessionStatus.CONNECTED:
            try:
                lines = transport.lines()
            except LogError:
                lines = None
        return {"settings": asdict(transport.settings), "lines": lines, "label": transport.label}

    @app.get("/api/logs/{session_id}/serial")
    def get_serial(session_id: int) -> dict[str, Any]:
        return describe(*serial(session_id))

    @app.put("/api/logs/{session_id}/serial")
    def set_serial(session_id: int, body: SerialRequest) -> dict[str, Any]:
        session, transport = serial(session_id)
        old_label = transport.label
        try:
            transport.configure(SerialSettings(**body.model_dump()))
        except LogError as e:
            raise HTTPException(400, str(e)) from e
        if session.name == old_label:  # named after its settings: keep the name true
            session.name = transport.label
        return describe(session, transport)

    @app.post("/api/logs/{session_id}/break")
    def send_break(session_id: int, body: BreakRequest) -> dict[str, bool]:
        _, transport = serial(session_id)
        try:
            transport.send_break(body.duration)
        except LogError as e:
            raise HTTPException(409, str(e)) from e
        return {"ok": True}

    @app.post("/api/logs/{session_id}/lines")
    def set_lines(session_id: int, body: LinesRequest) -> dict[str, Any]:
        session, transport = serial(session_id)
        try:
            transport.set_lines(dtr=body.dtr, rts=body.rts)
        except LogError as e:
            raise HTTPException(409, str(e)) from e
        return describe(session, transport)


def _add_command_routes(app: FastAPI, state: "WebState") -> None:
    """Saved commands: listed above the command line, sent to the session shown."""

    def store() -> CommandStore:
        if state.commands is None:
            raise HTTPException(404, "saved commands are off")
        return state.commands

    def listed(commands: list[Command]) -> dict[str, Any]:
        return {
            "commands": [{"name": c.name, "text": c.text} for c in commands],
            "path": str(store().path),
        }

    @app.get("/api/logs/commands")
    def list_commands() -> dict[str, Any]:
        try:
            return listed(store().all())
        except CommandError as e:
            raise HTTPException(500, str(e)) from e

    @app.put("/api/logs/commands")
    def save_command(body: CommandRequest) -> dict[str, Any]:
        try:
            return listed(store().save(checked(body.name, body.text), replace=body.replace))
        except CommandError as e:
            raise HTTPException(400, str(e)) from e

    @app.delete("/api/logs/commands/{name}")
    def delete_command(name: str) -> dict[str, Any]:
        try:
            return listed(store().delete(name))
        except CommandError as e:
            raise HTTPException(404, str(e)) from e

    @app.post("/api/logs/{session_id}/run")
    def run_command(session_id: int, body: RunRequest) -> dict[str, bool]:
        session = state.logs.get(session_id)
        try:
            command = store().get(body.name)
        except CommandError as e:
            raise HTTPException(404, str(e)) from e
        try:
            send_command(session, command, sleep=state.sleep)
        except LogError as e:
            raise HTTPException(409, str(e)) from e
        return {"ok": True}


async def _feed(
    request: Request,
    session: LogSession,
    cursor: int,
    *,
    follow: bool,
    closing: threading.Event,
) -> AsyncIterator[str]:
    """Server-Sent Events with the session's new lines, its partial line, and status changes."""
    yield "retry: 2000\n\n"
    status = None
    revision = -1
    idle = 0.0
    while True:
        lines, partial, current = await asyncio.to_thread(
            session.follow, cursor, revision, timeout=WAIT_SLICE if follow else 0.0
        )
        if lines or session.status != status or current != revision:
            status, revision = session.status, current
            message = {
                "lines": [line.to_dict() for line in lines],
                "status": status.value,
                "error": session.error,
                # What the console has drawn of the line it has not ended yet.
                "partial": {"text": partial.text, "spans": [list(s) for s in partial.spans]},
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


def _allowed(websocket: WebSocket, token: str | None) -> bool:
    """Only this server's own page may type into a console.

    Browsers apply no CORS rules to WebSockets, and the token check is HTTP middleware, so
    without this any web page could open a socket to localhost and type into the TV.
    """
    origin = websocket.headers.get("origin")
    if origin is not None and urlsplit(origin).netloc != websocket.headers.get("host"):
        return False
    if token is None:
        return True
    from tvpilot.web.app import TOKEN_COOKIE  # noqa: PLC0415 - app imports this module

    given = websocket.query_params.get("token") or websocket.cookies.get(TOKEN_COOKIE, "")
    return secrets.compare_digest(given, token)


def _data_dir(state: "WebState") -> Path:
    return state.issues.data_dir if state.issues is not None else default_data_dir()


def log_file_for(log_dir: Path | None, name: str) -> Path | None:
    """A new file in ``log_dir`` for a session, or None when logs are not saved."""
    if log_dir is None:
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return log_dir / f"{_slug(name)}-{stamp}.log"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "log"
