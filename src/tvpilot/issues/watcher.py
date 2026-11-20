"""Watch the screen for known-bad screens, and the logs for trigger lines; raise issues.

A pattern must match ``min_hits`` checks in a row (so one odd frame is not an issue). A bad
screen that stays up is one issue, however long it stays; the pattern can raise again only after
the screen has stopped matching and ``cooldown`` seconds have passed (so a flickering glitch is
not an issue per flicker). The issue keeps the screen, the matched sample, and the debug log
lines from ``log_before`` seconds before to ``log_after`` seconds after.

Each check also reads the log lines that arrived since the last one: a line matching a log
trigger raises an issue with the screen at that moment (see :mod:`tvpilot.issues.triggers`).

With ``frozen_after`` set, a screen that has not changed for that long raises a "frozen" issue
(a hung player, a stuck menu) with the log from just before it stopped changing. "Not changed"
means every check still looks like the screen at the start (similarity at least
``still_similarity``), so a slow fade counts as a change. One issue per still period: the
screen has to change before it can raise again.
"""

import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PIL import Image

from tvpilot.issues.features import FeatureError, Signature, signature, similarity
from tvpilot.issues.patterns import Match, PatternStore
from tvpilot.issues.store import Issue, IssueStore
from tvpilot.issues.triggers import LogTrigger, LogTriggerStore, TriggerError
from tvpilot.logs.session import LineKind, LogLine, LogSession
from tvpilot.video.frames import FrameError, FrameSource, encode_jpeg
from tvpilot.video.shared import LatestFrame

INTERVAL = 0.5
COOLDOWN = 60.0
LOG_BEFORE = 30.0
LOG_AFTER = 5.0
SCREEN_WIDTH = 1280
# A still TV seen through a camera scores 0.9998 against itself; video that is playing scores
# about 0.94 from one check to the next (measured with a webcam aimed at a TV).
STILL_SIMILARITY = 0.99
FROZEN_ID = "frozen"


@dataclass(frozen=True)
class WatchSettings:
    interval: float = INTERVAL
    cooldown: float = COOLDOWN
    log_before: float = LOG_BEFORE
    log_after: float = LOG_AFTER
    frozen_after: float = 0.0  # seconds without a change that raise an issue; 0: off
    still_similarity: float = STILL_SIMILARITY


class IssueWatcher:
    """Checks the screen against the patterns on its own thread. Thread-safe."""

    def __init__(
        self,
        screen: FrameSource,
        patterns: PatternStore,
        issues: IssueStore,
        *,
        logs: Callable[[], Sequence[LogSession]] = list,
        device: str = "",
        on_issue: Callable[[Issue], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        settings: WatchSettings | None = None,
        clock: Callable[[], float] = time.time,
        triggers: LogTriggerStore | None = None,
        press: Callable[[str], None] | None = None,
    ) -> None:
        self.screen = screen
        self.patterns = patterns
        self.triggers = triggers
        self.issues = issues
        self.logs = logs
        self.device = device
        self.on_issue = on_issue
        self.on_error = on_error
        self.press = press  # presses a pattern's keys on the TV when it is seen
        self.settings = settings or WatchSettings()
        self._clock = clock
        self._hits: dict[str, int] = {}
        self._last_issue: dict[str, float] = {}
        self._showing: set[str] = set()  # patterns whose issue is still on screen
        self._cursors: dict[LogSession, int] = {}  # the next log line to check, per session
        self._still: Signature | None = None  # the screen when it last changed
        self._still_since = 0.0
        self._frozen_raised = False  # this still period has its issue already
        self.scores: dict[str, float] = {}  # the latest score of each pattern, for display
        self.error = ""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="tvpilot-watch", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10)
            self._thread = None

    def check(self, image: Image.Image) -> list[Issue]:
        """Compare one screen with every pattern, and the new log lines with every trigger;
        return the issues raised."""
        now = self._clock()
        raised = self._check_logs(image, now)
        frozen_on = self.settings.frozen_after > 0
        if not self.patterns.all() and not frozen_on:
            self._still = None
            with self._lock:
                self.scores = {}
            return raised
        sig = signature(image)
        if frozen_on:
            raised.extend(self._check_frozen(sig, image, now))
        else:
            self._still = None
        matches = self.patterns.best_matches(sig) if self.patterns.all() else []
        with self._lock:
            self.scores = {match.pattern.id: round(match.score, 3) for match in matches}
        for match in matches:
            pid = match.pattern.id
            if match.score < match.pattern.threshold:
                self._hits[pid] = 0
                self._showing.discard(pid)
                continue
            self._hits[pid] = self._hits.get(pid, 0) + 1
            resting = now - self._last_issue.get(pid, -float("inf")) < self.settings.cooldown
            if (
                self._hits[pid] >= match.pattern.min_hits
                and pid not in self._showing
                and not resting
            ):
                self._last_issue[pid] = now
                self._showing.add(pid)
                raised.append(self._raise(match, image, now))
        return raised

    @property
    def still_for(self) -> float:
        """Seconds the screen has not changed (0 when not checking for a frozen screen)."""
        return 0.0 if self._still is None else max(0.0, self._clock() - self._still_since)

    def _check_frozen(self, sig: Signature, image: Image.Image, now: float) -> list[Issue]:
        if self._still is None or similarity(self._still, sig) < self.settings.still_similarity:
            self._still, self._still_since, self._frozen_raised = sig, now, False
            return []
        if self._frozen_raised or now - self._still_since < self.settings.frozen_after:
            return []
        self._frozen_raised = True
        return [self._raise_frozen(image, now)]

    def _raise_frozen(self, image: Image.Image, now: float) -> Issue:
        still = now - self._still_since
        # The interesting log is around the moment the screen stopped changing, not just now.
        lines = self._log_lines(self._still_since - self.settings.log_before, now)
        issue = self.issues.create(
            pattern_id=FROZEN_ID,
            pattern_name=f"Screen unchanged for {_minutes(still)}",
            score=1.0,
            device=self.device,
            screen=encode_jpeg(image, max_width=SCREEN_WIDTH, quality=85),
            sample=None,
            log=_format(lines),
            log_lines=len(lines),
            kind="frozen",
        )
        return self._announce(issue, now)

    def _check_logs(self, image: Image.Image, now: float) -> list[Issue]:
        """Raise an issue for each trigger that one of the new log lines matches."""
        sessions = list(self.logs())
        new: list[LogLine] = []
        for session in sessions:
            cursor = self._cursors.get(session, session.next_id)  # a new session: from now on
            lines = session.lines_since(cursor)
            self._cursors[session] = lines[-1].id + 1 if lines else cursor
            new.extend(line for line in lines if line.kind is LineKind.RX)
        self._cursors = {s: c for s, c in self._cursors.items() if s in sessions}
        if not new or self.triggers is None:
            return []
        try:
            triggers = [(trigger, trigger.regex()) for trigger in self.triggers.enabled()]
        except TriggerError as e:
            self.error = str(e)
            return []
        raised = []
        for line in sorted(new, key=lambda line: line.time):
            for trigger, regex in triggers:
                key = f"log:{trigger.id}"
                resting = now - self._last_issue.get(key, -float("inf")) < self.settings.cooldown
                if not resting and regex.search(line.text):
                    self._last_issue[key] = now
                    raised.append(self._raise_log(trigger, line, image, now))
        return raised

    def _raise_log(
        self, trigger: LogTrigger, line: LogLine, image: Image.Image, now: float
    ) -> Issue:
        lines = self._log_lines(now - self.settings.log_before, now)
        issue = self.issues.create(
            pattern_id=f"log:{trigger.id}",
            pattern_name=trigger.name,
            score=1.0,
            device=self.device,
            screen=encode_jpeg(image, max_width=SCREEN_WIDTH, quality=85),
            sample=None,
            log=_format(lines),
            log_lines=len(lines),
            kind="log",
            trigger=line.text,
        )
        return self._announce(issue, now)

    def _raise(self, match: Match, image: Image.Image, now: float) -> Issue:
        # React first, so the log collected afterwards shows what the keys did.
        pressed = self._press(match.pattern.keys)
        lines = self._log_lines(now - self.settings.log_before, now)
        sample = self.patterns.frame_path(match.pattern.id, match.frame).read_bytes()
        issue = self.issues.create(
            pattern_id=match.pattern.id,
            pattern_name=match.pattern.name,
            score=match.score,
            device=self.device,
            screen=encode_jpeg(image, max_width=SCREEN_WIDTH, quality=85),
            sample=sample,
            log=_format(lines),
            log_lines=len(lines),
            pressed=pressed,
        )
        return self._announce(issue, now)

    def _press(self, keys: Sequence[str]) -> list[str]:
        """Press the keys (already checked by the pattern store); return the ones pressed."""
        pressed: list[str] = []
        if self.press is None:
            return pressed
        for key in keys:
            try:
                self.press(key)
            except Exception as e:  # the TV did not take it: report, keep watching
                if self.on_error is not None:
                    self.on_error(f"could not press {key}: {e}")
                break
            pressed.append(key)
        return pressed

    def _announce(self, issue: Issue, now: float) -> Issue:
        """Collect the log that follows, and tell whoever listens."""
        if self.settings.log_after > 0 and self.logs():
            timer = threading.Timer(self.settings.log_after, self._finish_log, [issue, now])
            timer.daemon = True
            timer.start()
        if self.on_issue is not None:
            self.on_issue(issue)
        return issue

    def _finish_log(self, issue: Issue, raised_at: float) -> None:
        lines = [
            line for line in self._log_lines(raised_at, self._clock()) if line.time > raised_at
        ]
        if lines:
            self.issues.append_log(issue.id, _format(lines), len(lines))

    def _log_lines(self, start: float, end: float) -> list[LogLine]:
        lines = [
            line
            for session in self.logs()
            for line in session.lines_since(session.first_id)
            if start <= line.time <= end
        ]
        return sorted(lines, key=lambda line: line.time)

    def _run(self) -> None:
        while not self._stop.is_set():
            started = time.monotonic()
            try:
                if isinstance(self.screen, LatestFrame):
                    image = self.screen.latest()
                else:
                    image = self.screen.capture()
                self.check(image)
                self.error = ""
            except FrameError as e:
                if str(e) != self.error and self.on_error is not None:
                    self.on_error(str(e))
                self.error = str(e)
            except FeatureError as e:  # OpenCV is missing: nothing can be checked
                self.error = str(e)
                if self.on_error is not None:
                    self.on_error(str(e))
                return
            elapsed = time.monotonic() - started
            self._stop.wait(max(0.0, self.settings.interval - elapsed))


def _minutes(seconds: float) -> str:
    minutes = seconds / 60
    return f"{minutes:.0f} min" if minutes >= 1 else f"{seconds:.0f} s"


def _format(lines: Sequence[LogLine]) -> str:
    return "".join(line.format(source=True) + "\n" for line in lines)
