import pytest

from tvpilot.logs import Keywords, LineKind, LogDigest, LogLine, LogSession
from tvpilot.logs.digest import MAX_KEYWORDS, MAX_MATCHES, search
from tvpilot.logs.transports import LogError


class Silent:
    label = "console"
    newline = b"\n"

    def open(self) -> None:
        raise LogError("not used")

    def read(self, timeout: float) -> bytes:
        return b""

    def write(self, data: bytes) -> None: ...

    def close(self) -> None: ...


def session(*lines: str) -> LogSession:
    made = LogSession(Silent(), name="tv", clock=lambda: 1000.0)
    add(made, *lines)
    return made


def add(made: LogSession, *lines: str) -> None:
    made._feed("".join(line + "\n" for line in lines))


def test_only_new_lines_are_told() -> None:
    tv = session("old line")
    digest = LogDigest(lambda: [tv])
    assert digest.new() == ""
    add(tv, "app started")
    text = digest.new()
    assert text.startswith("1 new line.")
    assert "app started" in text
    assert "old line" not in text
    assert digest.new() == ""


def test_a_log_opened_later_is_read_from_its_start() -> None:
    sessions: list[LogSession] = []
    digest = LogDigest(lambda: sessions)
    sessions.append(session("boot"))
    assert "boot" in digest.new()


def test_keywords_and_problems_survive_a_flood() -> None:
    tv = session()
    digest = LogDigest(lambda: [tv], Keywords(["DRM"]))
    add(tv, "drm: no license", "player: ERROR 5", *(f"tick {n}" for n in range(5000)))
    text = digest.new()
    assert "Lines with the watched keywords ('DRM'): 1." in text
    assert "drm: no license" in text
    assert "player: ERROR 5" in text
    assert "tick 4999" in text
    assert "tick 100\n" not in text
    assert len(text) < 2000


def test_repeated_lines_are_counted_once() -> None:
    tv = session()
    digest = LogDigest(lambda: [tv], Keywords(["retry"]))
    add(tv, *(f"retry {n} at 0x{n:x}" for n in range(50)))
    assert "(and 49 more like it)" in digest.new()
    add(tv, *(f"retry {chr(97 + n)}" for n in range(MAX_MATCHES + 3)))
    assert "and 3 other kinds of lines" in digest.new()


def test_no_match_is_said() -> None:
    tv = session()
    digest = LogDigest(lambda: [tv], Keywords(["panic"]))
    add(tv, "all fine")
    assert "('panic'): none." in digest.new()


def test_our_own_commands_do_not_match() -> None:
    line = LogLine(0, 0.0, "crash", LineKind.TX)
    assert line.kind is not LineKind.RX
    tv = session()
    tv._add("crash", LineKind.TX)
    assert LogDigest(lambda: [tv]).new() == ""
    assert search([tv], "crash")["count"] == 0


def test_keywords_are_checked() -> None:
    words = Keywords([" crash ", "crash", "", "[bad"])
    assert words.texts == ("crash", "[bad")
    assert words.match("a CRASH")
    assert words.match("x [bad y")
    with pytest.raises(ValueError, match="at most"):
        words.set([str(n) for n in range(MAX_KEYWORDS + 1)])
    assert words.texts == ("crash", "[bad")  # as before


def test_search_returns_the_latest() -> None:
    found = search([session(*(f"error {n}" for n in range(5)), "ok")], "error", limit=2)
    assert found["count"] == 5
    assert [str(line)[-7:] for line in found["lines"]] == ["error 3", "error 4"]  # type: ignore[attr-defined]
