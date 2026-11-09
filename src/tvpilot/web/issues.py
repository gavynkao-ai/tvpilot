"""The Issues tab: known-bad screens (patterns), watching the screen for them, and the issues.

Patterns come from an uploaded video or image (sent as the raw request body, so no multipart
parser is needed) or from the live screen. Log triggers are regular expressions for debug log
lines. A found issue is announced on the event feed as ``{"type": "issue"}`` so every open page
can notify.
"""

import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from tvpilot.issues import (
    FeatureError,
    Issue,
    IssueError,
    IssueStore,
    IssueWatcher,
    LogTriggerStore,
    PatternError,
    PatternStore,
    TriggerError,
)
from tvpilot.issues.patterns import IMAGE_SUFFIXES
from tvpilot.issues.triggers import TRIGGERS_FILE
from tvpilot.video.frames import FrameError

if TYPE_CHECKING:
    from tvpilot.web.app import WebState

MAX_UPLOAD = 1024 * 1024 * 1024  # 1 GB
VIDEO_SUFFIXES = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".ts"}


class Issues:
    """Patterns, issues, and the watcher of one server."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.patterns = PatternStore(data_dir / "patterns")
        self.issues = IssueStore(data_dir / "issues")
        self.triggers = LogTriggerStore(data_dir / TRIGGERS_FILE)
        self.watcher: IssueWatcher | None = None

    def close(self) -> None:
        if self.watcher is not None:
            self.watcher.stop()


class PatternFromScreen(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class PatternChange(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    threshold: float | None = Field(default=None, ge=0.5, le=1.0)
    min_hits: int | None = Field(default=None, ge=1, le=20)
    enabled: bool | None = None


class TriggerRequest(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    pattern: str = Field(min_length=1, max_length=300)


class TriggerChange(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    pattern: str | None = Field(default=None, max_length=300)
    enabled: bool | None = None


class IssueChange(BaseModel):
    status: Literal["open", "closed"] | None = None
    note: str | None = Field(default=None, max_length=2000)


def issue_event(issue: Issue) -> dict[str, Any]:
    return {"type": "issue", "issue": issue.to_dict()}


async def _receive(request: Request, path: Path) -> None:
    """Write the request body to ``path``, refusing empty and oversized files."""
    size = 0
    with path.open("wb") as file:
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_UPLOAD:
                raise HTTPException(413, "the file is larger than 1 GB")
            file.write(chunk)
    if size == 0:
        raise HTTPException(400, "the file is empty")


def start_watching(state: "WebState") -> None:
    """Start the watcher (once there is a screen and a pattern); announce it on the feed."""
    issues = _store(state)
    if state.screen is None:
        raise HTTPException(404, "no screen source: choose one under Connection")
    try:
        has_triggers = bool(issues.triggers.enabled())
    except TriggerError as e:
        raise HTTPException(500, str(e)) from e
    if not issues.patterns.all() and not has_triggers:
        raise HTTPException(400, "add a pattern (a video or the screen) or a log trigger first")
    if issues.watcher is None:
        issues.watcher = IssueWatcher(
            state.screen,
            issues.patterns,
            issues.issues,
            logs=state.logs.sessions,
            device=state.device_label,
            on_issue=lambda issue: state.jobs.publish(issue_event(issue)),
            on_error=lambda message: state.jobs.publish({"type": "log", "message": message}),
            settings=state.watch_settings,
            triggers=issues.triggers,
        )
    issues.watcher.start()
    state.jobs.publish({"type": "watch", "running": True})


def _store(state: "WebState") -> Issues:
    if state.issues is None:
        raise HTTPException(404, "issue detection is off: start tvpilot serve with --data-dir")
    return state.issues


def add_issue_routes(app: FastAPI, state: "WebState") -> None:
    _add_pattern_routes(app, state)
    _add_trigger_routes(app, state)
    _add_watch_routes(app, state)
    _add_issue_routes(app, state)


def _add_pattern_routes(app: FastAPI, state: "WebState") -> None:
    def store() -> Issues:
        return _store(state)

    @app.get("/api/patterns")
    def list_patterns() -> list[dict[str, Any]]:
        return [pattern.to_dict() for pattern in store().patterns.all()]

    @app.post("/api/patterns")
    async def upload_pattern(request: Request, name: str, filename: str) -> dict[str, Any]:
        suffix = Path(filename).suffix.lower()
        if suffix not in IMAGE_SUFFIXES | VIDEO_SUFFIXES:
            kinds = ", ".join(sorted(IMAGE_SUFFIXES | VIDEO_SUFFIXES))
            raise HTTPException(400, f"upload a video or an image ({kinds})")
        issues = store()
        issues.data_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=issues.data_dir) as tmp:
            path = Path(tmp) / f"upload{suffix}"
            await _receive(request, path)
            try:
                pattern = issues.patterns.add_file(name, path, source=Path(filename).name)
            except FeatureError as e:
                raise HTTPException(501, str(e)) from e
            except PatternError as e:
                raise HTTPException(400, str(e)) from e
        return pattern.to_dict()

    @app.post("/api/patterns/from-screen")
    def pattern_from_screen(body: PatternFromScreen) -> dict[str, Any]:
        issues = store()
        if state.screen is None:
            raise HTTPException(404, "no screen source: choose one under Connection")
        try:
            image = state.screen.capture()
            pattern = issues.patterns.add_images(body.name, [image], source="screen")
        except FrameError as e:
            raise HTTPException(503, str(e)) from e
        except FeatureError as e:
            raise HTTPException(501, str(e)) from e
        return pattern.to_dict()

    @app.patch("/api/patterns/{pattern_id}")
    def change_pattern(pattern_id: str, body: PatternChange) -> dict[str, Any]:
        try:
            pattern = store().patterns.update(pattern_id, **body.model_dump())
        except PatternError as e:
            raise HTTPException(404, str(e)) from e
        return pattern.to_dict()

    @app.delete("/api/patterns/{pattern_id}")
    def delete_pattern(pattern_id: str) -> dict[str, bool]:
        try:
            store().patterns.delete(pattern_id)
        except PatternError as e:
            raise HTTPException(404, str(e)) from e
        return {"ok": True}

    @app.get("/api/patterns/{pattern_id}/frames/{frame}")
    def pattern_frame(pattern_id: str, frame: str) -> FileResponse:
        try:
            return FileResponse(store().patterns.frame_path(pattern_id, frame))
        except PatternError as e:
            raise HTTPException(404, str(e)) from e

    @app.delete("/api/patterns/{pattern_id}/frames/{frame}")
    def delete_pattern_frame(pattern_id: str, frame: str) -> dict[str, Any]:
        try:
            return store().patterns.remove_frame(pattern_id, frame).to_dict()
        except PatternError as e:
            raise HTTPException(400, str(e)) from e


def _add_trigger_routes(app: FastAPI, state: "WebState") -> None:
    def triggers() -> LogTriggerStore:
        return _store(state).triggers

    @app.get("/api/log-triggers")
    def list_triggers() -> list[dict[str, Any]]:
        try:
            return [trigger.to_dict() for trigger in triggers().all()]
        except TriggerError as e:
            raise HTTPException(500, str(e)) from e

    @app.post("/api/log-triggers")
    def add_trigger(body: TriggerRequest) -> dict[str, Any]:
        try:
            return triggers().add(body.name, body.pattern).to_dict()
        except TriggerError as e:
            raise HTTPException(400, str(e)) from e

    @app.patch("/api/log-triggers/{trigger_id}")
    def change_trigger(trigger_id: str, body: TriggerChange) -> dict[str, Any]:
        try:
            return triggers().update(trigger_id, **body.model_dump()).to_dict()
        except TriggerError as e:
            status = 404 if "no log trigger" in str(e) else 400
            raise HTTPException(status, str(e)) from e

    @app.delete("/api/log-triggers/{trigger_id}")
    def delete_trigger(trigger_id: str) -> dict[str, bool]:
        try:
            triggers().delete(trigger_id)
        except TriggerError as e:
            raise HTTPException(404, str(e)) from e
        return {"ok": True}


def _add_watch_routes(app: FastAPI, state: "WebState") -> None:
    def store() -> Issues:
        return _store(state)

    @app.get("/api/watch")
    def watch_status() -> dict[str, Any]:
        issues = store()
        watcher = issues.watcher
        return {
            "running": bool(watcher and watcher.running),
            "scores": dict(watcher.scores) if watcher else {},
            "error": watcher.error if watcher else "",
            "has_screen": state.screen is not None,
            "data_dir": str(issues.data_dir),
        }

    @app.post("/api/watch/start")
    def watch_start() -> dict[str, Any]:
        start_watching(state)
        return watch_status()

    @app.post("/api/watch/stop")
    def watch_stop() -> dict[str, Any]:
        issues = store()
        if issues.watcher is not None:
            issues.watcher.stop()
        state.jobs.publish({"type": "watch", "running": False})
        return watch_status()


def _add_issue_routes(app: FastAPI, state: "WebState") -> None:
    def store() -> Issues:
        return _store(state)

    @app.get("/api/issues")
    def list_issues() -> list[dict[str, Any]]:
        return [issue.to_dict() for issue in store().issues.all()]

    @app.get("/api/issues/{issue_id}")
    def get_issue(issue_id: str) -> dict[str, Any]:
        try:
            return store().issues.get(issue_id).to_dict()
        except IssueError as e:
            raise HTTPException(404, str(e)) from e

    @app.get("/api/issues/{issue_id}/{name}")
    def issue_file(issue_id: str, name: str) -> FileResponse:
        try:
            path = store().issues.file(issue_id, name)
        except IssueError as e:
            raise HTTPException(404, str(e)) from e
        media = "text/plain; charset=utf-8" if name.endswith(".txt") else "image/jpeg"
        return FileResponse(path, media_type=media)

    @app.patch("/api/issues/{issue_id}")
    def change_issue(issue_id: str, body: IssueChange) -> dict[str, Any]:
        try:
            return store().issues.update(issue_id, status=body.status, note=body.note).to_dict()
        except IssueError as e:
            raise HTTPException(404, str(e)) from e

    @app.delete("/api/issues/{issue_id}")
    def delete_issue(issue_id: str) -> dict[str, bool]:
        try:
            store().issues.delete(issue_id)
        except IssueError as e:
            raise HTTPException(404, str(e)) from e
        return {"ok": True}
