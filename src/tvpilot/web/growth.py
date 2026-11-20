"""The Requests tab: what users asked for that TVPilot cannot do yet, and a coding agent to add it.

A request's progress is announced on the event feed as ``{"type": "request"}``. The API key for
the coding agent comes in with the start request and goes only to the agent's process.
"""

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from tvpilot.growth import REQUESTS_FILE, Implementer, RequestError, RequestStore, find_repo
from tvpilot.growth.implement import Runner, run_command
from tvpilot.growth.store import MAX_DETAIL, MAX_SUMMARY

if TYPE_CHECKING:
    from tvpilot.web.app import WebState


class Growth:
    """The feature requests of one server, and the coding agent."""

    def __init__(
        self,
        data_dir: Path,
        *,
        repo: Path | None = None,  # the checkout to change; found from where TVPilot runs
        run: Runner = run_command,
        which: Callable[[str], str | None] = shutil.which,
    ) -> None:
        self.store = RequestStore(data_dir / REQUESTS_FILE)
        self.implementer = Implementer(
            self.store, repo or find_repo(), data_dir / "worktrees", run=run, which=which
        )


class NewRequest(BaseModel):
    summary: str = Field(min_length=1, max_length=MAX_SUMMARY)
    detail: str = Field(default="", max_length=MAX_DETAIL)
    asked: str = Field(default="", max_length=MAX_DETAIL)


class RequestChange(BaseModel):
    status: Literal["open", "closed"]


class ImplementRequest(BaseModel):
    agent: str = Field(min_length=1, max_length=40)
    api_key: str = Field(min_length=1, max_length=500)


def add_growth_routes(app: FastAPI, state: "WebState") -> None:
    def growth() -> Growth:
        if state.growth is None:
            raise HTTPException(404, "feature requests are off: start tvpilot serve normally")
        implementer = state.growth.implementer
        if implementer.on_change is None:
            implementer.on_change = lambda request: state.jobs.publish(
                {"type": "request", "request": request.to_dict()}
            )
        return state.growth

    def guarded(action: Any) -> Any:
        try:
            return action()
        except RequestError as e:
            raise HTTPException(404 if str(e).startswith("no request") else 400, str(e)) from e

    @app.get("/api/requests")
    def list_requests() -> dict[str, Any]:
        g = growth()
        return {
            "requests": [r.to_dict() for r in guarded(g.store.all)],
            "agents": [
                {"id": a.id, "label": a.label, "key_hint": a.key_hint}
                for a in g.implementer.agents()
            ],
            "busy": g.implementer.busy,
            "can_change": g.implementer.repo is not None,
        }

    @app.post("/api/requests")
    def add_request(body: NewRequest) -> dict[str, Any]:
        g = growth()
        request = guarded(lambda: g.store.add(body.summary, body.detail, body.asked))
        state.jobs.publish({"type": "request", "request": request.to_dict()})
        return dict(request.to_dict())

    @app.patch("/api/requests/{request_id}")
    def change_request(request_id: str, body: RequestChange) -> dict[str, Any]:
        g = growth()
        current = guarded(lambda: g.store.get(request_id))
        if current.status in ("working", "ready"):
            raise HTTPException(400, f"request {request_id} is {current.status}: finish it first")
        return dict(guarded(lambda: g.store.update(request_id, status=body.status)).to_dict())

    @app.delete("/api/requests/{request_id}")
    def remove_request(request_id: str) -> dict[str, bool]:
        g = growth()
        current = guarded(lambda: g.store.get(request_id))
        if current.status == "working":
            raise HTTPException(400, f"request {request_id} is being worked on")
        if current.branch and current.status != "merged":
            guarded(lambda: g.implementer.discard(request_id))
        guarded(lambda: g.store.remove(request_id))
        return {"ok": True}

    @app.post("/api/requests/{request_id}/implement")
    def implement(request_id: str, body: ImplementRequest) -> dict[str, Any]:
        g = growth()
        started = guarded(lambda: g.implementer.start(request_id, body.agent, body.api_key))
        return dict(started.to_dict())

    @app.get("/api/requests/{request_id}/diff")
    def diff(request_id: str) -> PlainTextResponse:
        g = growth()
        return PlainTextResponse(guarded(lambda: g.implementer.diff(request_id)))

    @app.post("/api/requests/{request_id}/merge")
    def merge(request_id: str) -> dict[str, Any]:
        g = growth()
        return dict(guarded(lambda: g.implementer.merge(request_id)).to_dict())

    @app.post("/api/requests/{request_id}/discard")
    def discard(request_id: str) -> dict[str, Any]:
        g = growth()
        return dict(guarded(lambda: g.implementer.discard(request_id)).to_dict())
