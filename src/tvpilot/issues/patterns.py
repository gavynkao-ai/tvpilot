"""Known-bad screens to watch for, taken from a video, images, or the live screen.

Each pattern is a folder with ``pattern.json`` and its sample frames as JPEG files::

    patterns/
      3f2a9c1e/
        pattern.json    {"name": "Decoder crash", "threshold": 0.9, "min_hits": 2, ...}

A pattern may name remote keys to press as soon as it is seen (``keys``, for example ``Play`` to
pause the video, so the log shows what happens next). Only the keys an agent may press are
allowed: never power or input switching.
        frame-01.jpg
        frame-02.jpg
"""

import json
import threading
import time
import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from PIL import Image

from tvpilot.agent.actions import AGENT_KEYS, MAX_KEYS_PER_TURN
from tvpilot.devices.keys import normalize_key
from tvpilot.issues.features import FeatureError, Signature, _cv2, signature, similarity

DEFAULT_THRESHOLD = 0.9
DEFAULT_MIN_HITS = 2  # consecutive matching frames before an issue is raised
SAMPLE_FPS = 4.0  # frames read per second of an uploaded video
DISTINCT = 0.95  # a video frame this similar to the last kept one adds nothing
MAX_FRAMES = 24
FRAME_WIDTH = 640
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".webp"}


class PatternError(Exception):
    """A pattern could not be created or found."""


@dataclass(frozen=True)
class Pattern:
    id: str
    name: str
    threshold: float = DEFAULT_THRESHOLD
    min_hits: int = DEFAULT_MIN_HITS
    enabled: bool = True
    source: str = ""  # the uploaded file's name, or "screen"
    created: float = field(default_factory=time.time)
    frames: tuple[str, ...] = ()  # file names in the pattern's folder
    keys: tuple[str, ...] = ()  # remote keys to press when it is seen

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["frames"] = list(self.frames)
        data["keys"] = list(self.keys)
        return data


def reaction_keys(keys: Sequence[str]) -> tuple[str, ...]:
    """Keys to press when a pattern is seen, checked against what an agent may press.

    Raises:
        PatternError: for an unknown or forbidden key, or too many.
    """
    try:
        names = tuple(normalize_key(str(key)) for key in keys)
    except ValueError as e:
        raise PatternError(str(e)) from e
    forbidden = [key for key in names if key not in AGENT_KEYS]
    if forbidden:
        raise PatternError(f"keys not allowed: {', '.join(forbidden)}")
    if len(names) > MAX_KEYS_PER_TURN:
        raise PatternError(f"at most {MAX_KEYS_PER_TURN} keys")
    return names


@dataclass(frozen=True)
class Match:
    pattern: Pattern
    score: float
    frame: str  # the sample frame that matched best


class PatternStore:
    """The patterns in a folder, with their signatures cached. Thread-safe."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._lock = threading.Lock()
        self._patterns: dict[str, Pattern] = {}
        self._signatures: dict[str, list[tuple[str, Signature]]] = {}
        self._load()

    # --- reading ------------------------------------------------------------------------------

    def all(self) -> list[Pattern]:
        with self._lock:
            return sorted(self._patterns.values(), key=lambda p: p.created)

    def get(self, pattern_id: str) -> Pattern:
        with self._lock:
            if pattern_id not in self._patterns:
                raise PatternError(f"no pattern {pattern_id!r}")
            return self._patterns[pattern_id]

    def frame_path(self, pattern_id: str, frame: str) -> Path:
        pattern = self.get(pattern_id)
        if frame not in pattern.frames:
            raise PatternError(f"pattern {pattern_id!r} has no frame {frame!r}")
        return self.root / pattern_id / frame

    def best_matches(self, screen: Signature) -> list[Match]:
        """Each enabled pattern's best score against ``screen``."""
        with self._lock:
            entries = [
                (self._patterns[pid], frames)
                for pid, frames in self._signatures.items()
                if self._patterns[pid].enabled and frames
            ]
        matches = []
        for pattern, frames in entries:
            score, frame = max((similarity(screen, sig), name) for name, sig in frames)
            matches.append(Match(pattern, score, frame))
        return matches

    # --- creating -----------------------------------------------------------------------------

    def add_images(
        self,
        name: str,
        images: Sequence[Image.Image],
        *,
        source: str = "",
        keys: Sequence[str] = (),
    ) -> Pattern:
        if not images:
            raise PatternError("a pattern needs at least one frame")
        checked_keys = reaction_keys(keys)
        small = [_shrink(image) for image in images[:MAX_FRAMES]]
        names = [f"frame-{index:02d}.jpg" for index in range(1, len(small) + 1)]
        frames = [(file, signature(image)) for file, image in zip(names, small, strict=True)]
        pattern_id = uuid.uuid4().hex[:8]
        folder = self.root / pattern_id
        folder.mkdir(parents=True)
        for file, image in zip(names, small, strict=True):
            image.save(folder / file, format="JPEG", quality=90)
        pattern = Pattern(
            pattern_id,
            name.strip() or "Pattern",
            source=source,
            frames=tuple(f for f, _ in frames),
            keys=checked_keys,
        )
        self._write(pattern)
        with self._lock:
            self._patterns[pattern_id] = pattern
            self._signatures[pattern_id] = frames
        return pattern

    def add_file(
        self, name: str, path: Path, *, source: str = "", keys: Sequence[str] = ()
    ) -> Pattern:
        """A pattern from an image, or from the distinct frames of a video."""
        source = source or path.name
        return self.add_images(name, read_frames(path, source), source=source, keys=keys)

    # --- changing -----------------------------------------------------------------------------

    def update(
        self,
        pattern_id: str,
        *,
        name: str | None = None,
        threshold: float | None = None,
        min_hits: int | None = None,
        enabled: bool | None = None,
        keys: Sequence[str] | None = None,
    ) -> Pattern:
        pattern = self.get(pattern_id)
        changes: dict[str, Any] = {}
        if keys is not None:
            changes["keys"] = reaction_keys(keys)
        if name is not None and name.strip():
            changes["name"] = name.strip()
        if threshold is not None:
            changes["threshold"] = threshold
        if min_hits is not None:
            changes["min_hits"] = min_hits
        if enabled is not None:
            changes["enabled"] = enabled
        pattern = replace(pattern, **changes)
        self._write(pattern)
        with self._lock:
            self._patterns[pattern_id] = pattern
        return pattern

    def remove_frame(self, pattern_id: str, frame: str) -> Pattern:
        path = self.frame_path(pattern_id, frame)
        pattern = self.get(pattern_id)
        if len(pattern.frames) == 1:
            raise PatternError("a pattern needs at least one frame: delete the pattern instead")
        pattern = replace(pattern, frames=tuple(f for f in pattern.frames if f != frame))
        self._write(pattern)
        path.unlink(missing_ok=True)
        with self._lock:
            self._patterns[pattern_id] = pattern
            self._signatures[pattern_id] = [
                entry for entry in self._signatures[pattern_id] if entry[0] != frame
            ]
        return pattern

    def delete(self, pattern_id: str) -> None:
        self.get(pattern_id)
        folder = self.root / pattern_id
        for file in folder.iterdir():
            file.unlink()
        folder.rmdir()
        with self._lock:
            self._patterns.pop(pattern_id, None)
            self._signatures.pop(pattern_id, None)

    # --- internals ----------------------------------------------------------------------------

    def _write(self, pattern: Pattern) -> None:
        path = self.root / pattern.id / "pattern.json"
        path.write_text(json.dumps(pattern.to_dict(), indent=2), encoding="utf-8")

    def _load(self) -> None:
        if not self.root.is_dir():
            return
        for file in self.root.glob("*/pattern.json"):
            try:
                data = json.loads(file.read_text(encoding="utf-8"))
                data["frames"] = tuple(data.get("frames", ()))
                try:  # a hand-edited file may name a key that is not allowed: press none
                    data["keys"] = reaction_keys(data.get("keys", ()))
                except PatternError:
                    data["keys"] = ()
                pattern = Pattern(**data)
                frames = []
                for name in pattern.frames:
                    with Image.open(file.parent / name) as image:
                        frames.append((name, signature(image)))
            except FeatureError:
                frames = []  # listed, but not matched until OpenCV is installed
            except (OSError, ValueError, TypeError):
                continue  # a damaged pattern is skipped, not fatal
            self._patterns[pattern.id] = pattern
            self._signatures[pattern.id] = frames


def read_frames(path: Path, source: str = "") -> list[Image.Image]:
    """An image as one frame, or the distinct frames of a video."""
    if path.suffix.lower() in IMAGE_SUFFIXES:
        try:
            with Image.open(path) as image:
                return [image.convert("RGB")]
        except OSError as e:
            raise PatternError(f"cannot read image {source or path.name}: {e}") from e
    return distinct_frames(path)


def distinct_frames(video: Path, *, fps: float = SAMPLE_FPS) -> list[Image.Image]:
    """The visibly different frames of a video, at most :data:`MAX_FRAMES`, evenly thinned."""
    cv2 = _cv2()
    capture: Any = cv2.VideoCapture(str(video))
    if not capture.isOpened():
        raise PatternError(f"cannot open {video.name}: not a video OpenCV can read")
    kept: list[tuple[Image.Image, Signature]] = []
    try:
        every = max(1, round((capture.get(cv2.CAP_PROP_FPS) or 30.0) / fps))
        index = 0
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            if index % every == 0:
                image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                sig = signature(image)
                if not kept or similarity(kept[-1][1], sig) < DISTINCT:
                    kept.append((image, sig))
            index += 1
    finally:
        capture.release()
    if not kept:
        raise PatternError(f"{video.name} has no readable frames")
    if len(kept) > MAX_FRAMES:
        step = (len(kept) - 1) / (MAX_FRAMES - 1)
        kept = [kept[round(i * step)] for i in range(MAX_FRAMES)]
    return [image for image, _ in kept]


def _shrink(image: Image.Image) -> Image.Image:
    image = image.convert("RGB")
    if image.width > FRAME_WIDTH:
        image = image.resize((FRAME_WIDTH, round(image.height * FRAME_WIDTH / image.width)))
    return image
