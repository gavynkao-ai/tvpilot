"""The web UI: a live view of the TV, a remote, and runs, goals, and recordings with live progress.

One process drives one TV. Long work (a spec run, an agent goal, writing a spec from a
recording) runs as a background job; the browser follows its progress over Server-Sent Events.
"""

import asyncio
import base64
import io
import json
import re
import secrets
import threading
import time
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from types import FrameType
from typing import Any, Literal

import yaml
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel, Field

from tvpilot import __version__
from tvpilot.agent import AgentSettings, AgentTurn, VisionAgent
from tvpilot.chat import (
    MAX_STEPS,
    ActionResult,
    ChatAttachment,
    ChatBusyError,
    ChatSession,
    RunContext,
    describe_run,
)
from tvpilot.devices.base import DeviceError, TVDevice, resolve_app
from tvpilot.devices.keys import literal_keys
from tvpilot.devices.simulator import SimulatedTV
from tvpilot.generate import GenerationError, Style, generate_spec, spec_from_events
from tvpilot.issues import WatchSettings
from tvpilot.llm.base import LLMError, ManagedModel
from tvpilot.llm.config import (
    SETUP_HINT,
    ModelSettings,
    build_model,
    fetch_models,
    resolve_settings,
)
from tvpilot.logs import CommandStore, Keywords, LogDigest
from tvpilot.menus import MenuError, MenuStore
from tvpilot.record import Recorder
from tvpilot.report import render_report
from tvpilot.spec import (
    Runner,
    SpecError,
    StepResult,
    StepStatus,
    TestSpec,
    dump_spec,
    load_spec,
    parse_spec,
)
from tvpilot.spec.models import GoalStep, GotoStep, LaunchStep, ScanMenusStep
from tvpilot.spec.rounds import MAX_ROUNDS, run_rounds
from tvpilot.spec.runner import SETTLE_QUIET, SIM_SETTLE_QUIET
from tvpilot.video.frames import FrameError, FrameSource, encode_jpeg
from tvpilot.video.shared import LatestFrame
from tvpilot.web.attachments import Attachments, add_attachment_routes, resolve
from tvpilot.web.camera import add_camera_routes
from tvpilot.web.connection import Connection, add_connection_routes
from tvpilot.web.growth import Growth, add_growth_routes
from tvpilot.web.issues import Issues, add_issue_routes
from tvpilot.web.jobs import Event, Job, JobBody, JobBusyError, JobManager
from tvpilot.web.logs import LogRegistry, add_log_routes, describe_logs, tv_logs
from tvpilot.web.settings import add_settings_routes

STATIC_DIR = Path(__file__).parent / "static"
STREAM_FPS = 25  # at most, for sources without a shared reader; each new frame is sent once
STREAM_WIDTH = 960
STREAM_QUALITY = 60  # the live view favors smoothness; models and reports get sharper frames
THUMBNAIL_WIDTH = 320
TOKEN_COOKIE = "tvpilot_token"
SKIPPED_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__"}
MAX_SPECS = 500
# Live feeds wait for news in short slices, so a stopping server never waits long on a feed's
# thread, and send a keep-alive comment when nothing happened for a while.
WAIT_SLICE = 1.0
KEEPALIVE = 15.0
SHUTDOWN_TIMEOUT = 3  # seconds a stopping server waits for connections before closing them


@dataclass
class WebState:
    """Everything the web app needs; built by ``tvpilot serve`` (or by tests)."""

    device: TVDevice
    device_label: str
    screen: FrameSource | None
    specs_dir: Path
    model_factory: Callable[[], ManagedModel | None]
    text_model_factory: Callable[[], ManagedModel | None] | None = None  # model_factory if None
    describe: Callable[[], str] | None = None
    token: str | None = None  # required on every request when set
    agent_settings: AgentSettings | None = None
    sleep: Callable[[float], None] = time.sleep
    jobs: JobManager = field(default_factory=JobManager)
    reports: dict[int, str] = field(default_factory=dict)
    recorder: Recorder | None = None
    device_lock: threading.Lock = field(default_factory=threading.Lock)
    chat: ChatSession = field(default_factory=ChatSession)
    last_run: RunContext | None = None  # what the assistant knows about the latest run
    logs: LogRegistry = field(default_factory=LogRegistry)
    log_keywords: Keywords = field(default_factory=Keywords)  # watched by the chat and the agent
    log_dir: Path | None = None  # where log sessions opened in the browser are saved
    simulator: SimulatedTV | None = None  # with --device sim: offers its debug console
    model_settings: ModelSettings | None = None  # entered in the web UI; wins over the rest
    build_model: Callable[[ModelSettings], ManagedModel] = build_model
    list_models: Callable[[ModelSettings], list[str]] = fetch_models
    issues: Issues | None = None  # patterns, issues, and the watcher (``--data-dir``)
    growth: Growth | None = None  # feature requests and the coding agent
    attachments: Attachments | None = None  # images and videos attached to chat messages
    watch_settings: WatchSettings | None = None
    closing: threading.Event = field(default_factory=threading.Event)  # the server is stopping
    connection: Connection = field(default_factory=Connection)  # switching the TV and screen
    commands: CommandStore | None = None  # saved console commands for the Logs tab
    menus: MenuStore | None = None  # remembered app menus, for scan_menus and goto steps

    def __post_init__(self) -> None:
        self.chat_logs = self.log_digest()  # what the chat has read of the logs

    def log_digest(self) -> LogDigest:
        """Follows the TV's logs from now on."""
        return LogDigest(lambda: tv_logs(self), self.log_keywords)

    def make_model(self) -> ManagedModel | None:
        """A new vision model from the web UI's settings, else from ``model_factory``."""
        if self.model_settings is not None:
            settings = self.model_settings
            return self.build_model(replace(settings, model=settings.vision_model))
        return self.model_factory()

    def make_text_model(self) -> ManagedModel | None:
        """A new text model from the web UI's settings, else from ``text_model_factory``
        (``model_factory`` when there is none)."""
        if self.model_settings is not None:
            settings = self.model_settings
            return self.build_model(replace(settings, model=settings.text_model))
        return (self.text_model_factory or self.model_factory)()


class PressRequest(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=20)


class TypeRequest(BaseModel):
    text: str = Field(min_length=1, max_length=200)


class LaunchRequest(BaseModel):
    app: str = Field(min_length=1)


class SpecText(BaseModel):
    text: str


class RunRequest(BaseModel):
    path: str | None = None
    text: str | None = None  # unsaved editor contents; takes precedence over ``path``
    repeat: int = Field(default=1, ge=1, le=MAX_ROUNDS)  # a loop test: rounds in a row
    stop_on_failure: bool = False


class GoalRequest(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    max_steps: int = Field(default=15, ge=1, le=100)


class ScanMenusRequest(BaseModel):
    app: str = Field(min_length=1, max_length=100)


class GotoRequest(BaseModel):
    item: str = Field(min_length=1, max_length=80)
    app: str | None = Field(default=None, max_length=100)
    select: bool = True


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    spec_text: str | None = Field(default=None, max_length=100_000)  # the editor's contents
    attachments: list[str] = Field(default_factory=list, max_length=4)  # ids from the upload


class ActionOutcome(BaseModel):
    status: Literal["passed", "failed", "stopped", "error"]
    detail: str = Field(default="", max_length=200_000)
    started: float = Field(default=0.0, ge=0, le=1e11)  # seconds since the epoch, like log lines
    ended: float = Field(default=0.0, ge=0, le=1e11)


class ChatContinueRequest(BaseModel):
    """The results of the last answer's actions, one for each."""

    results: list[ActionOutcome] = Field(min_length=1, max_length=MAX_STEPS)
    spec_text: str | None = Field(default=None, max_length=100_000)


class RecordStopRequest(BaseModel):
    style: Style | None = None
    ai: bool = True
    name: str | None = Field(default=None, max_length=80)


def run_server(state: WebState, *, host: str, port: int) -> None:
    """Serve the web UI until Ctrl+C.

    Live feeds (events, logs, the video stream) stay open as long as a page is open, so on
    Ctrl+C they are told to end first; otherwise stopping would wait for every browser tab.
    """
    import uvicorn  # noqa: PLC0415 - only needed when serving

    class Server(uvicorn.Server):
        def handle_exit(self, sig: int, frame: FrameType | None) -> None:
            state.closing.set()
            super().handle_exit(sig, frame)

    config = uvicorn.Config(
        create_app(state),
        host=host,
        port=port,
        log_level="warning",
        timeout_graceful_shutdown=SHUTDOWN_TIMEOUT,
    )
    Server(config).run()


def create_app(state: WebState) -> FastAPI:
    app = FastAPI(title="TVPilot", version=__version__, docs_url="/api/docs", redoc_url=None)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    if state.token:
        _require_token(app, state.token)
    _revalidate_page(app)

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/api/status")
    def status() -> dict[str, Any]:
        job = state.jobs.current
        return {
            "version": __version__,
            "device": state.device_label,
            "has_screen": state.screen is not None,
            "screen_fps": (
                round(state.screen.rate, 1) if isinstance(state.screen, LatestFrame) else None
            ),
            "job": job.to_dict() if job else None,
            "recording": state.recorder is not None,
            "model_configured": resolve_settings(override=state.model_settings) is not None,
            "specs_dir": str(state.specs_dir),
        }

    _add_screen_routes(app, state)
    _add_remote_routes(app, state)
    _add_spec_routes(app, state)
    _add_menu_routes(app, state)
    _add_job_routes(app, state)
    _add_recording_routes(app, state)
    _add_chat_routes(app, state)
    add_log_routes(app, state)
    add_settings_routes(app, state)
    add_connection_routes(app, state)
    add_camera_routes(app, state)
    add_issue_routes(app, state)
    add_growth_routes(app, state)
    add_attachment_routes(app, state)
    return app


def _add_screen_routes(app: FastAPI, state: WebState) -> None:
    """Live view: a single frame and an MJPEG stream."""

    @app.get("/api/screen.jpg")
    def screenshot() -> Response:
        return Response(_frame_jpeg(state), media_type="image/jpeg")

    @app.get("/api/stream.mjpg")
    async def stream(request: Request, limit: int = 0) -> StreamingResponse:
        _frame_jpeg(state)  # fail with a proper status before streaming starts

        async def frames() -> AsyncIterator[bytes]:
            sent = 0
            number = -1
            while not limit or sent < limit:
                if state.closing.is_set() or await request.is_disconnected():
                    break
                started = time.monotonic()
                number, jpeg = await asyncio.to_thread(_stream_frame, state, number)
                yield (
                    b"--frame\r\nContent-Type: image/jpeg\r\n"
                    + f"Content-Length: {len(jpeg)}\r\n\r\n".encode()
                    + jpeg
                    + b"\r\n"
                )
                sent += 1
                if not isinstance(state.screen, LatestFrame):
                    await asyncio.sleep(max(0.0, 1 / STREAM_FPS - (time.monotonic() - started)))
                # With a shared reader, waiting for its next frame already sets the pace. A
                # short sleep would be worse than none: on Windows it lasts a whole 15.6 ms
                # timer tick, which halved the frame rate.

        return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame")


def _add_remote_routes(app: FastAPI, state: WebState) -> None:
    """Remote keys, text input, and apps."""

    @app.post("/api/press")
    def press(body: PressRequest) -> dict[str, Any]:
        _require_idle(state, allow_recording=True)
        _send_keys(state, body.keys)
        return {"ok": True, "screen": state.describe() if state.describe else None}

    @app.post("/api/type")
    def type_text(body: TypeRequest) -> dict[str, Any]:
        _require_idle(state, allow_recording=True)
        _send_keys(state, literal_keys(body.text))
        return {"ok": True}

    @app.get("/api/apps")
    def apps() -> list[dict[str, str]]:
        try:
            return [{"id": a.id, "name": a.name} for a in state.device.apps()]
        except DeviceError as e:
            raise HTTPException(502, str(e)) from e

    @app.post("/api/launch")
    def launch(body: LaunchRequest) -> dict[str, Any]:
        """Open an app; the first time (no menus remembered for it), as a job that scans its
        menus, when a vision model and a screen are there."""
        _require_idle(state)
        try:
            target = resolve_app(body.app, state.device.apps())
            spec = TestSpec(name=f"Open {target.name}", steps=[LaunchStep(launch=target.id)])
            if _is_new_app(state, target.id) and _scans_new_apps(state, spec):
                started = _start(state, "goal", spec.name, _run_job(state, spec))
                return {"ok": True, "app": target.name, "scanning": True, **started}
            state.device.launch(target.id)
        except DeviceError as e:
            raise HTTPException(502, str(e)) from e
        return {"ok": True, "app": target.name}


def _add_spec_routes(app: FastAPI, state: WebState) -> None:
    """Listing, reading, and saving spec files under the specs directory."""

    @app.get("/api/specs")
    def specs() -> list[str]:
        return _list_specs(state.specs_dir)

    @app.get("/api/specs/{path:path}")
    def read_spec(path: str) -> dict[str, str]:
        file = _spec_path(state, path)
        if not file.is_file():
            raise HTTPException(404, f"no spec at {path}")
        return {"path": path, "text": file.read_text(encoding="utf-8")}

    @app.put("/api/specs/{path:path}")
    def save_spec(path: str, body: SpecText) -> dict[str, Any]:
        file = _spec_path(state, path)
        spec = _parse_text(body.text)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(body.text, encoding="utf-8")
        return {"ok": True, "path": path, "steps": len(spec.steps)}


def _add_menu_routes(app: FastAPI, state: WebState) -> None:
    """Remembered app menus: list, forget, and scan or go to an item as a background job."""

    @app.get("/api/menus")
    def menus() -> list[dict[str, Any]]:
        return [found.to_dict() for found in state.menus.all()] if state.menus else []

    @app.delete("/api/menus/{app_id}")
    def forget_menus(app_id: str) -> dict[str, bool]:
        if state.menus is None:
            raise HTTPException(404, "app menus are off on this server")
        try:
            state.menus.delete(app_id)
        except MenuError as e:
            raise HTTPException(404, str(e)) from e
        return {"ok": True}

    @app.post("/api/menus/scan")
    def scan_menus(body: ScanMenusRequest) -> dict[str, Any]:
        spec = TestSpec(name=f"Scan {body.app}", steps=[ScanMenusStep(scan_menus=body.app)])
        return _start(state, "goal", spec.name, _run_job(state, spec))

    @app.post("/api/menus/goto")
    def goto(body: GotoRequest) -> dict[str, Any]:
        step = GotoStep(goto=body.item, app=body.app, select=body.select)
        spec = TestSpec(name=step.describe(), steps=[step])
        return _start(state, "goal", spec.name, _run_job(state, spec))


def _add_job_routes(app: FastAPI, state: WebState) -> None:
    """Runs and goals as background jobs, their event feed, and reports."""

    @app.post("/api/run")
    def run(body: RunRequest) -> dict[str, Any]:
        if body.text is not None:
            spec = _parse_text(body.text)
        elif body.path:
            try:
                spec = load_spec(_spec_path(state, body.path))
            except SpecError as e:
                raise HTTPException(400, str(e)) from e
        else:
            raise HTTPException(400, "give a spec path or text")
        title = spec.name if body.repeat == 1 else f"{spec.name} x{body.repeat}"
        return _start(state, "run", title, _run_job(state, spec, body.repeat, body.stop_on_failure))

    @app.post("/api/goal")
    def goal(body: GoalRequest) -> dict[str, Any]:
        spec = TestSpec(
            name=f"Goal: {body.text}", steps=[GoalStep(goal=body.text, max_steps=body.max_steps)]
        )
        return _start(state, "goal", body.text, _run_job(state, spec))

    @app.post("/api/stop")
    def stop() -> dict[str, bool]:
        return {"stopping": state.jobs.stop()}

    @app.get("/api/events")
    async def events(request: Request, since: int = -1, follow: bool = True) -> StreamingResponse:
        last_seen = request.headers.get("last-event-id", "")
        if since >= 0:
            cursor = since
        elif last_seen.isdigit():  # the browser reconnecting after a dropped connection
            cursor = int(last_seen) + 1
        else:
            cursor = state.jobs.replay_cursor()

        async def feed() -> AsyncIterator[str]:
            nonlocal cursor
            yield "retry: 2000\n\n"
            idle = 0.0
            while True:
                batch = await asyncio.to_thread(
                    state.jobs.events_since, cursor, timeout=WAIT_SLICE if follow else 0.0
                )
                for event in batch:
                    yield f"id: {event['id']}\ndata: {json.dumps(event)}\n\n"
                    cursor = event["id"] + 1
                if not follow:
                    break
                idle = 0.0 if batch else idle + WAIT_SLICE
                if idle >= KEEPALIVE:
                    idle = 0.0
                    yield ": keep-alive\n\n"
                if state.closing.is_set() or await request.is_disconnected():
                    break

        return StreamingResponse(
            feed(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/reports/{job_id}", response_class=HTMLResponse)
    def report(job_id: int) -> str:
        if job_id not in state.reports:
            raise HTTPException(404, "no report for that job")
        return state.reports[job_id]


def _add_recording_routes(app: FastAPI, state: WebState) -> None:
    """Recording a session from the web remote and writing a spec from it."""

    @app.post("/api/record/start")
    def record_start() -> dict[str, Any]:
        _require_idle(state)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        root = _unique_path(state.specs_dir / "recordings", stamp, "")
        state.recorder = Recorder(root, state.screen, source_name=state.device_label)
        state.recorder.start()
        state.jobs.publish({"type": "recording", "active": True, "path": _relative(state, root)})
        return {"ok": True, "path": _relative(state, root)}

    @app.post("/api/record/stop")
    def record_stop(body: RecordStopRequest) -> dict[str, Any]:
        recorder = state.recorder
        if recorder is None:
            raise HTTPException(409, "not recording")
        recording = recorder.stop()
        state.recorder = None
        state.jobs.publish({"type": "recording", "active": False})
        summary = f"{len(recording.events)} keys, {len(recording.frames)} screen changes"

        def body_fn(job: Job, publish: Callable[[Event], None]) -> dict[str, Any]:
            publish({"type": "log", "message": f"Recorded {summary}."})
            model = state.make_model() if body.ai else None  # it sends keyframes: vision
            note = ""
            if model is not None:
                publish({"type": "log", "message": f"Writing the spec with {model.name}…"})
                model.on_retry = _retry_logger(publish)
                try:
                    generated = generate_spec(recording, model, style=body.style, name=body.name)
                except GenerationError as e:
                    return {"status": "error", "message": str(e)}
                finally:
                    model.close()
                spec, note = generated.spec, generated.note
            elif recording.events:
                if body.ai:
                    note = "no API key, so the spec has no AI checkpoints"
                name = body.name or f"Recorded {recording.name}"
                spec = spec_from_events(recording.events, name=name, frames=recording.frames)
            else:
                return {"status": "error", "message": "no keys were recorded"}
            file = _unique_spec_path(state.specs_dir, spec.name)
            text = dump_spec(spec)
            file.write_text(text, encoding="utf-8")
            return {
                "status": "done",
                "summary": f"Saved {_relative(state, file)}",
                "note": note,
                "spec_path": _relative(state, file),
                "spec_text": text,
            }

        return _start(state, "generate", "Write spec from recording", body_fn)


def _add_chat_routes(app: FastAPI, state: WebState) -> None:
    """The assistant: questions about the screen, the spec, and the last run."""

    @app.get("/api/chat")
    def chat_history() -> dict[str, Any]:
        return {"messages": state.chat.messages}

    @app.delete("/api/chat")
    def chat_clear() -> dict[str, bool]:
        state.chat.clear()
        return {"ok": True}

    @app.post("/api/chat")
    def chat(body: ChatRequest) -> dict[str, Any]:
        return answer(body.spec_text, body.message, resolve(state, body.attachments))

    @app.post("/api/chat/continue")
    def chat_continue(body: ChatContinueRequest) -> dict[str, Any]:
        """Go on with the last message once the browser has run the actions it led to."""
        results = [ActionResult(**result.model_dump()) for result in body.results]
        return answer(body.spec_text, results=results)

    def answer(
        spec_text: str | None,
        message: str = "",
        attachments: Sequence[ChatAttachment] = (),
        results: Sequence[ActionResult] = (),
    ) -> dict[str, Any]:
        screenshot = _screenshot_for_model(state)
        # With nothing to look at, the question is text only: the text model answers it.
        model = state.make_model() if screenshot or attachments else state.make_text_model()
        if model is None:
            raise HTTPException(400, f"the assistant needs a model: {SETUP_HINT}")
        model.on_retry = _retry_logger(state.jobs.publish)
        try:
            context: dict[str, Any] = {
                "screenshot": screenshot,
                "spec_text": spec_text,
                "last_run": state.last_run,
                "device": state.device_label,
                "specs": _list_specs(state.specs_dir),
                "menus": [found.describe() for found in state.menus.all()] if state.menus else [],
                "active_app": _active_app_name(state),
                "logs": describe_logs(state),
            }
            if results:
                reply = state.chat.resume(model, results, **context)
            else:
                reply = state.chat.ask(model, message, attachments=attachments, **context)
        except (ChatBusyError, ValueError) as e:
            raise HTTPException(409, str(e)) from e
        except LLMError as e:
            raise HTTPException(502, str(e)) from e
        finally:
            model.close()
        action = reply.action
        if action and action["type"] == "spec" and spec_text:
            # Diff against the editor's spec in the same layout, so only real changes show.
            before = _normalized_spec(spec_text)
            action = {**action, "before": before} if before else action
        return {
            "reply": reply.text,
            "action": action,
            "confirm": reply.confirm,
            "tokens": reply.usage.total,
        }


# --- helpers ----------------------------------------------------------------------------------


def _require_token(app: FastAPI, token: str) -> None:
    @app.middleware("http")
    async def check_token(request: Request, call_next: Callable[..., Any]) -> Response:
        given = request.query_params.get("token") or request.cookies.get(TOKEN_COOKIE, "")
        if not secrets.compare_digest(given, token):
            return Response("Missing or wrong token: open the URL printed by tvpilot serve.", 401)
        response: Response = await call_next(request)
        if request.query_params.get("token"):
            response.set_cookie(TOKEN_COOKIE, token, httponly=True, samesite="strict")
        return response


def _revalidate_page(app: FastAPI) -> None:
    """Make browsers check the page and its scripts on every load, so an upgrade shows at once
    (without this they may keep using a cached app.js)."""

    @app.middleware("http")
    async def no_stale_page(request: Request, call_next: Callable[..., Any]) -> Response:
        response: Response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response


def _frame_jpeg(state: WebState, *, live: bool = False) -> bytes:
    """The screen as JPEG. ``live`` frames may be a few ms old (for the preview stream)."""
    screen = state.screen
    if screen is None:
        raise HTTPException(404, "no screen source: choose one under Connection")
    try:
        frame = screen.latest() if live and isinstance(screen, LatestFrame) else screen.capture()
    except FrameError as e:
        raise HTTPException(503, str(e)) from e
    return encode_jpeg(frame, max_width=STREAM_WIDTH, quality=75)


def _stream_frame(state: WebState, after: int) -> tuple[int, bytes]:
    """The next live-view frame after frame ``after``, quickly encoded, with its number."""
    screen = state.screen
    if not isinstance(screen, LatestFrame):
        return after + 1, _frame_jpeg(state, live=True)
    try:
        number, frame = screen.newer(after, timeout=1.0)
    except FrameError as e:
        raise HTTPException(503, str(e)) from e
    return number, encode_jpeg(frame, max_width=STREAM_WIDTH, quality=STREAM_QUALITY, fast=True)


def _screenshot_for_model(state: WebState) -> bytes | None:
    if state.screen is None:
        return None
    try:
        return encode_jpeg(state.screen.capture(), max_width=1024, quality=75)
    except FrameError:
        return None


def _require_idle(state: WebState, *, allow_recording: bool = False) -> None:
    if state.jobs.busy:
        raise HTTPException(409, "a job is running; stop it first")
    if state.recorder is not None and not allow_recording:
        raise HTTPException(409, "recording; stop the recording first")


def _send_keys(state: WebState, keys: list[str]) -> None:
    with state.device_lock:
        try:
            for key in keys:
                state.device.press(key)
                if state.recorder is not None:
                    state.recorder.log_key(key)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except DeviceError as e:
            raise HTTPException(502, str(e)) from e


def _start(state: WebState, kind: str, title: str, body: JobBody) -> dict[str, Any]:
    if state.recorder is not None:
        raise HTTPException(409, "recording; stop the recording first")
    try:
        job = state.jobs.start(kind, title, body)
    except JobBusyError as e:
        raise HTTPException(409, str(e)) from e
    return {"job": job.to_dict()}


def _retry_logger(publish: Callable[[Event], None]) -> Callable[[float, str], None]:
    def log(delay: float, reason: str) -> None:
        publish({"type": "log", "message": f"Waiting {delay:.0f}s to retry ({reason[:120]})"})

    return log


def _thumbnail(jpeg: bytes) -> str:
    with Image.open(io.BytesIO(jpeg)) as image:
        small = encode_jpeg(image, max_width=THUMBNAIL_WIDTH, quality=65)
    return "data:image/jpeg;base64," + base64.b64encode(small).decode("ascii")


def _step_event(step: StepResult) -> Event:
    return {
        "type": "step",
        "step": {
            "index": step.index,
            "label": step.label,
            "status": step.status.value,
            "duration": round(step.duration, 2),
            "message": step.message,
            "tokens": step.usage.total,
            "check": (
                {"confirmed": step.check.confirmed, "text": step.check.text} if step.check else None
            ),
        },
    }


def _turn_event(turn: AgentTurn) -> Event:
    return {
        "type": "turn",
        "turn": {
            "index": turn.index,
            "action": turn.action,
            "observation": turn.observation,
            "reasoning": turn.reasoning,
            "note": turn.note,
            "duration": round(turn.duration, 1),
            "tokens": turn.usage.total,
            "image": _thumbnail(turn.screenshot),
        },
    }


def _active_app_name(state: WebState) -> str:
    """The app in front, for the chat (``"the home screen"``), or ``""`` if the TV won't say."""
    try:
        active = state.device.active_app()
    except DeviceError:
        return ""
    return active.name if active else "none (the home screen)"


def _is_new_app(state: WebState, app_id: str) -> bool:
    """No menus are remembered for this app yet."""
    try:
        return state.menus is not None and state.menus.get(app_id) is None
    except MenuError:
        return False


def _scans_new_apps(state: WebState, spec: TestSpec) -> bool:
    """The spec opens an app, and the first visit to an app can scan its menus."""
    if state.menus is None or state.screen is None:
        return False
    return any(isinstance(step, LaunchStep) for step in spec.steps)


def _run_job(
    state: WebState, spec: TestSpec, rounds: int = 1, stop_on_failure: bool = False
) -> JobBody:
    def body(job: Job, publish: Callable[[Event], None]) -> dict[str, Any]:
        model: ManagedModel | None = None
        if spec.needs_vision:
            if state.screen is None:
                return {"status": "error", "message": "AI steps need a screen source (--screen)"}
            model = state.make_model()
            if model is None:
                return {"status": "error", "message": f"this has AI steps: {SETUP_HINT}"}
        elif _scans_new_apps(state, spec):
            model = state.make_model()  # optional: without one, a new app is just opened
        if model is not None:
            model.on_retry = _retry_logger(publish)
        publish({"type": "spec", "steps": [step.label() for step in spec.steps]})
        try:
            agent = None
            if model is not None and state.screen is not None:
                agent = VisionAgent(
                    state.device,
                    state.screen,
                    model,
                    settings=state.agent_settings,
                    on_turn=lambda turn: publish(_turn_event(turn)),
                    should_stop=job.stop_requested.is_set,
                    sleep=state.sleep,
                    menus=state.menus,
                    new_logs=state.log_digest().new,
                )
            # No device lock here: while a job runs, the API rejects key presses (409).
            runner = Runner(
                state.device,
                agent=agent,
                screen=state.screen,
                logs=state.logs.sessions(),
                menus=state.menus,
                on_step=lambda step: publish(_step_event(step)),
                should_stop=job.stop_requested.is_set,
                settle_quiet=SIM_SETTLE_QUIET if state.simulator else SETTLE_QUIET,
                sleep=state.sleep,
            )

            def next_round(number: int, total: int) -> None:
                if total > 1:
                    publish({"type": "log", "message": f"Round {number} of {total}"})
                    if number > 1:  # a fresh step list for each round
                        publish({"type": "spec", "steps": [step.label() for step in spec.steps]})

            loop = run_rounds(
                lambda: runner.run(spec),
                rounds,
                stop_on_failure=stop_on_failure,
                on_round=next_round,
                should_stop=job.stop_requested.is_set,
            )
        finally:
            if model is not None:
                model.close()
        failure = loop.first_failure
        result = failure[1] if failure else loop.results[-1]  # the round worth reading
        state.last_run = describe_run(result)
        state.reports[job.id] = render_report(
            result, device=state.device_label, model=model.name if model else ""
        )
        passed = sum(step.status is StepStatus.PASSED for step in result.steps)
        summary = f"{passed}/{len(result.steps)} steps passed in {result.duration:.1f}s"
        if rounds > 1:
            summary = loop.summary()
        tokens = sum(r.usage.total for r in loop.results)
        if tokens:
            summary += f", {tokens:,} tokens"
        outcome: Literal["stopped", "passed", "failed"] = (
            "stopped" if loop.stopped else "passed" if loop.all_passed else "failed"
        )
        return {"status": outcome, "summary": summary, "report": f"/api/reports/{job.id}"}

    return body


def _normalized_spec(text: str) -> str | None:
    """``text`` re-written the way generated specs are written, or None if it is not a spec."""
    try:
        return dump_spec(parse_spec(yaml.safe_load(text)))
    except (yaml.YAMLError, SpecError):
        return None


def _parse_text(text: str) -> TestSpec:
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise HTTPException(400, f"invalid YAML: {e}") from e
    try:
        return parse_spec(data, source="spec")
    except SpecError as e:
        raise HTTPException(400, str(e)) from e


def _spec_path(state: WebState, relative: str) -> Path:
    """Resolve a spec path from the browser, refusing anything outside the specs directory."""
    root = state.specs_dir.resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or path.suffix not in (".yaml", ".yml"):
        raise HTTPException(400, "spec paths must be .yaml files inside the specs directory")
    return path


def _relative(state: WebState, path: Path) -> str:
    return path.resolve().relative_to(state.specs_dir.resolve()).as_posix()


def _list_specs(root: Path) -> list[str]:
    found: list[str] = []
    for pattern in ("*.yaml", "*.yml"):
        for path in root.rglob(pattern):
            parts = path.relative_to(root).parts
            if any(part.startswith(".") or part in SKIPPED_DIRS for part in parts):
                continue
            found.append(path.relative_to(root).as_posix())
    return sorted(found)[:MAX_SPECS]


def _unique_spec_path(root: Path, name: str) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "recorded"
    return _unique_path(root, slug, ".yaml")


def _unique_path(root: Path, stem: str, suffix: str) -> Path:
    """``root/stem+suffix``, or ``root/stem-2+suffix`` and so on if that exists."""
    path = root / f"{stem}{suffix}"
    n = 2
    while path.exists():
        path = root / f"{stem}-{n}{suffix}"
        n += 1
    return path
