"""Images and videos attached to a chat message.

An upload is kept in the data folder (``attachments/``) under a random id, with a few JPEG frames
the model sees: the image itself, or distinct frames of a video. A pattern can then be made from
the original file, with all of a video's distinct frames. Only the newest attachments are kept.
"""

import json
import re
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from tvpilot.chat import ChatAttachment
from tvpilot.issues import FeatureError, PatternError
from tvpilot.issues.patterns import IMAGE_SUFFIXES, read_frames
from tvpilot.video.frames import encode_jpeg
from tvpilot.web.issues import VIDEO_SUFFIXES, _receive, start_watching

if TYPE_CHECKING:
    from tvpilot.web.app import WebState

MODEL_FRAMES = 4  # frames of a video the model sees
KEEP = 30  # attachments kept; older ones are deleted
ID = re.compile(r"[0-9a-f]{8}")
MAX_ATTACHMENTS = 4  # per message


class AttachmentError(Exception):
    """An attachment is missing or cannot be read."""


class Attachments:
    """The attachments of one server, in a folder. Each is ``ID.json``, ``ID<suffix>`` (the
    upload), and ``ID-N.jpg`` (the frames the model sees)."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def add(self, upload: Path, filename: str) -> ChatAttachment:
        """Keep an uploaded file (moved here) and make its model frames."""
        suffix = Path(filename).suffix.lower()
        kind = "image" if suffix in IMAGE_SUFFIXES else "video"
        try:
            frames = read_frames(upload, filename)
        except (PatternError, FeatureError) as e:
            raise AttachmentError(str(e)) from e
        if len(frames) > MODEL_FRAMES:
            step = (len(frames) - 1) / (MODEL_FRAMES - 1)
            frames = [frames[round(i * step)] for i in range(MODEL_FRAMES)]
        jpegs = tuple(encode_jpeg(frame, max_width=1024, quality=80) for frame in frames)
        attachment_id = uuid.uuid4().hex[:8]
        self.folder.mkdir(parents=True, exist_ok=True)
        shutil.move(upload, self.folder / f"{attachment_id}{suffix}")
        for index, jpeg in enumerate(jpegs, 1):
            (self.folder / f"{attachment_id}-{index}.jpg").write_bytes(jpeg)
        meta = {"name": Path(filename).name, "kind": kind, "suffix": suffix, "frames": len(jpegs)}
        (self.folder / f"{attachment_id}.json").write_text(json.dumps(meta), encoding="utf-8")
        self._prune()
        return ChatAttachment(attachment_id, kind, meta["name"], jpegs)  # type: ignore[arg-type]

    def get(self, attachment_id: str) -> ChatAttachment:
        meta = self._meta(attachment_id)
        frames = tuple(
            (self.folder / f"{attachment_id}-{i}.jpg").read_bytes()
            for i in range(1, meta["frames"] + 1)
        )
        return ChatAttachment(attachment_id, meta["kind"], meta["name"], frames)

    def original(self, attachment_id: str) -> tuple[Path, str]:
        """The uploaded file and its name."""
        meta = self._meta(attachment_id)
        return self.folder / f"{attachment_id}{meta['suffix']}", str(meta["name"])

    def preview(self, attachment_id: str) -> Path:
        self._meta(attachment_id)
        return self.folder / f"{attachment_id}-1.jpg"

    def _meta(self, attachment_id: str) -> dict[str, Any]:
        if not ID.fullmatch(attachment_id):
            raise AttachmentError(f"no attachment {attachment_id!r}")
        try:
            meta: dict[str, Any] = json.loads(
                (self.folder / f"{attachment_id}.json").read_text(encoding="utf-8")
            )
        except (OSError, ValueError) as e:
            raise AttachmentError(f"no attachment {attachment_id!r}") from e
        return meta

    def _prune(self) -> None:
        metas = sorted(self.folder.glob("*.json"), key=lambda path: path.stat().st_mtime)
        for meta in metas[:-KEEP]:
            for file in self.folder.glob(f"{meta.stem}*"):
                file.unlink(missing_ok=True)


class PatternFromAttachment(BaseModel):
    attachment: str = Field(min_length=8, max_length=8)
    name: str = Field(min_length=1, max_length=80)
    keys: list[str] = Field(default_factory=list, max_length=5)
    watch: bool = True  # start watching once it is added


def resolve(state: "WebState", ids: list[str]) -> list[ChatAttachment]:
    """The attachments a chat message names, or a 400 error."""
    if not ids:
        return []
    if state.attachments is None:
        raise HTTPException(404, "attachments are off on this server")
    try:
        return [state.attachments.get(attachment_id) for attachment_id in ids]
    except AttachmentError as e:
        raise HTTPException(400, str(e)) from e


def add_attachment_routes(app: FastAPI, state: "WebState") -> None:
    def store() -> Attachments:
        if state.attachments is None:
            raise HTTPException(404, "attachments are off on this server")
        return state.attachments

    @app.post("/api/chat/attachments")
    async def upload(request: Request, filename: str) -> dict[str, Any]:
        suffix = Path(filename).suffix.lower()
        if suffix not in IMAGE_SUFFIXES | VIDEO_SUFFIXES:
            kinds = ", ".join(sorted(IMAGE_SUFFIXES | VIDEO_SUFFIXES))
            raise HTTPException(400, f"attach a video or an image ({kinds})")
        attachments = store()
        attachments.folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=attachments.folder) as tmp:
            path = Path(tmp) / f"upload{suffix}"
            await _receive(request, path)
            try:
                attachment = attachments.add(path, filename)
            except AttachmentError as e:
                raise HTTPException(400, str(e)) from e
        return {
            "id": attachment.id,
            "kind": attachment.kind,
            "name": attachment.name,
            "frames": len(attachment.frames),
        }

    @app.get("/api/chat/attachments/{attachment_id}/preview.jpg")
    def preview(attachment_id: str) -> FileResponse:
        try:
            return FileResponse(store().preview(attachment_id), media_type="image/jpeg")
        except AttachmentError as e:
            raise HTTPException(404, str(e)) from e

    @app.post("/api/patterns/from-attachment")
    def pattern_from_attachment(body: PatternFromAttachment) -> dict[str, Any]:
        """A pattern from an attached image or video (all of its distinct frames)."""
        if state.issues is None:
            raise HTTPException(404, "issue detection is off: start tvpilot serve with --data-dir")
        try:
            path, name = store().original(body.attachment)
            pattern = state.issues.patterns.add_file(body.name, path, source=name, keys=body.keys)
        except AttachmentError as e:
            raise HTTPException(404, str(e)) from e
        except FeatureError as e:
            raise HTTPException(501, str(e)) from e
        except PatternError as e:
            raise HTTPException(400, str(e)) from e
        if body.watch:
            start_watching(state)
        return pattern.to_dict()
