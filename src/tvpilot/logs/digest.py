"""What is new in the debug logs, short enough for a model to read along.

A console can print thousands of lines while the agent takes one turn. :class:`LogDigest` keeps a
cursor per session and picks from the new lines the ones that match the watched keywords, the
ones that look like a problem, and the latest few.
"""

import re
import threading
from collections.abc import Callable, Sequence

from tvpilot.logs.session import LineKind, LogLine, LogSession

PROBLEM = re.compile(
    r"panic|fatal|crash|exception|segfault|segmentation fault|oops|watchdog|out of memory"
    r"|\berr(?:or)?\b|\bfail(?:ed|ure)?\b",
    re.IGNORECASE,
)
MAX_KEYWORDS = 20
MAX_KEYWORD = 200
MAX_MATCHES = 20  # lines shown per digest that match a keyword...
MAX_PROBLEMS = 8  # ...that look like a problem...
MAX_LATEST = 6  # ...and that came last
MAX_TEXT = 240
MAX_FOUND = 100  # lines a search returns
NUMBERS = re.compile(r"0x[0-9a-f]+|\d+", re.IGNORECASE)


class Keywords:
    """The words (or regular expressions, ignoring case) to look for in the logs. Thread-safe:
    the texts are replaced as a whole."""

    def __init__(self, texts: Sequence[str] = ()) -> None:
        self.texts: tuple[str, ...] = ()
        self._patterns: tuple[re.Pattern[str], ...] = ()
        self.set(texts)

    def set(self, texts: Sequence[str]) -> None:
        """Raises ValueError for too many or too long keywords."""
        cleaned = tuple(dict.fromkeys(text.strip() for text in texts if text.strip()))
        if len(cleaned) > MAX_KEYWORDS or any(len(text) > MAX_KEYWORD for text in cleaned):
            raise ValueError(f"at most {MAX_KEYWORDS} keywords of up to {MAX_KEYWORD} characters")
        self._patterns = tuple(keyword_pattern(text) for text in cleaned)
        self.texts = cleaned

    def match(self, text: str) -> bool:
        return any(pattern.search(text) for pattern in self._patterns)


def keyword_pattern(text: str) -> re.Pattern[str]:
    """``text`` as a regular expression, or as plain text when it is not a valid one."""
    try:
        return re.compile(text, re.IGNORECASE)
    except re.error:
        return re.compile(re.escape(text), re.IGNORECASE)


class LogDigest:
    """Follows the sessions; each :meth:`new` tells what came since the one before."""

    def __init__(
        self, sessions: Callable[[], Sequence[LogSession]], keywords: Keywords | None = None
    ) -> None:
        self._sessions = sessions
        self.keywords = keywords or Keywords()
        self._cursors = {session: session.next_id for session in sessions()}
        self._lock = threading.Lock()

    def new(self) -> str:
        """The new lines in short, or ``""`` when nothing was received."""
        with self._lock:
            lines: list[LogLine] = []
            cursors = {}
            for session in self._sessions():
                # A session opened meanwhile is new from its first line.
                found = session.lines_since(self._cursors.get(session, session.first_id))
                cursors[session] = found[-1].id + 1 if found else session.next_id
                lines.extend(line for line in found if line.kind is LineKind.RX)
            self._cursors = cursors
        if not lines:
            return ""
        return describe_lines(sorted(lines, key=lambda line: line.time), self.keywords)


def describe_lines(lines: Sequence[LogLine], keywords: Keywords) -> str:
    matching = [line for line in lines if keywords.match(line.text)]
    problems = [
        line for line in lines if PROBLEM.search(line.text) and not keywords.match(line.text)
    ]
    parts = [f"{len(lines)} new line{'s' if len(lines) != 1 else ''}."]
    if keywords.texts:
        names = ", ".join(repr(text) for text in keywords.texts)
        parts.append(f"Lines with the watched keywords ({names}): {len(matching) or 'none'}.")
        parts.extend(_shown(matching, MAX_MATCHES))
    if problems:
        parts.append(f"Lines that may be a problem: {len(problems)}.")
        parts.extend(_shown(problems, MAX_PROBLEMS))
    parts.append("Latest lines:")
    parts.extend(_format(line) for line in lines[-MAX_LATEST:])
    return "\n".join(parts)


def _shown(lines: Sequence[LogLine], limit: int) -> list[str]:
    """Up to ``limit`` lines; ones that differ only in their numbers are shown once, with how
    often they came."""
    groups: dict[str, list[LogLine]] = {}
    for line in lines:
        groups.setdefault(NUMBERS.sub("#", line.text), []).append(line)
    shown = [
        _format(same[0]) + (f" (and {len(same) - 1} more like it)" if len(same) > 1 else "")
        for same in list(groups.values())[:limit]
    ]
    if len(groups) > limit:
        shown.append(f"  ... and {len(groups) - limit} other kinds of lines")
    return shown


def _format(line: LogLine) -> str:
    text = line.format(source=True)
    return "  " + (text if len(text) <= MAX_TEXT else text[: MAX_TEXT - 1] + "…")


def search(
    sessions: Sequence[LogSession], text: str, *, limit: int = MAX_FOUND
) -> dict[str, object]:
    """The kept lines matching ``text`` (a word or a regular expression), the latest ``limit``."""
    pattern = keyword_pattern(text)
    found = sorted(
        (
            line
            for session in sessions
            for line in session.lines_since(session.first_id)
            if line.kind is LineKind.RX and pattern.search(line.text)
        ),
        key=lambda line: line.time,
    )
    return {"count": len(found), "lines": [_format(line).strip() for line in found[-limit:]]}
