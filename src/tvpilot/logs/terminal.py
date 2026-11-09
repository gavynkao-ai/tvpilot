"""What a terminal would show for one line of console output, with its colors.

Consoles draw lines rather than just print them: a carriage return goes back to the start of
the line and what follows overwrites it (progress counters, redrawn prompts), a backspace moves
left (a shell erasing a character echoes ``"\\b \\b"``), ``ESC [ K`` erases to the end, and
``ESC [ ... m`` (SGR) changes colors. :func:`render_line` plays one line's characters on a row
of cells the way a VT100-style terminal does and returns the plain text, for searching, triggers,
and reports, and colored spans, for the web UI. Escape sequences that move between lines or
clear the screen have no meaning for a log and are dropped.
"""

import re
from dataclasses import dataclass

TAB = 8
_SEQUENCE = re.compile(
    r"\x1b\[(?P<params>[0-?]*)[ -/]*(?P<final>[@-~])"  # CSI: colors, cursor, erase
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC: window titles and the like
    r"|\x1b[@-Z\\-_]"  # other two-character escapes
)

# Attributes kept per cell, as SGR parameters: "1" bold, "2" dim, "3" italic, "4" underline,
# "7" inverse; a foreground ("31", "91", "38;5;208", "38;2;r;g;b") and a background ("4x").
_ATTRIBUTES = {1: "1", 2: "2", 3: "3", 4: "4", 7: "7"}
_RESETS = {22: ("1", "2"), 23: ("3",), 24: ("4",), 27: ("7",)}


@dataclass(frozen=True)
class Rendered:
    text: str
    spans: tuple[tuple[str, str], ...] = ()  # (text, style) pieces when any text is styled


@dataclass
class _Style:
    attributes: frozenset[str] = frozenset()
    fg: str = ""
    bg: str = ""

    def code(self) -> str:
        """The style as space-separated SGR parameters, in a fixed order ("" when plain)."""
        return " ".join([*sorted(self.attributes), *filter(None, (self.fg, self.bg))])

    def apply(self, params: str) -> None:
        values = [int(p) if p.isdigit() else 0 for p in params.split(";")] if params else [0]
        i = 0
        while i < len(values):
            value = values[i]
            if value == 0:
                self.attributes, self.fg, self.bg = frozenset(), "", ""
            elif value in _ATTRIBUTES:
                self.attributes |= {_ATTRIBUTES[value]}
            elif value in _RESETS:
                self.attributes -= set(_RESETS[value])
            elif 30 <= value <= 37 or 90 <= value <= 97:  # noqa: PLR2004
                self.fg = str(value)
            elif 40 <= value <= 47 or 100 <= value <= 107:  # noqa: PLR2004
                self.bg = str(value)
            elif value == 39:  # noqa: PLR2004
                self.fg = ""
            elif value == 49:  # noqa: PLR2004
                self.bg = ""
            elif value in (38, 48):  # 256 colors (5;n) or true color (2;r;g;b)
                size = 3 if values[i + 1 : i + 2] == [5] else 5
                color = ";".join(str(v) for v in values[i : i + size])
                if value == 38:  # noqa: PLR2004
                    self.fg = color
                else:
                    self.bg = color
                i += size - 1
            i += 1


def render_line(raw: str) -> Rendered:  # noqa: PLR0912, PLR0915 - one escape each
    """Play one line of console output (without its newline) on a row of terminal cells."""
    chars: list[str] = []
    styles: list[str] = []
    cursor = 0
    style = _Style()
    position = 0

    def put(char: str) -> None:
        nonlocal cursor
        while len(chars) < cursor:  # the cursor moved past the end: fill with spaces
            chars.append(" ")
            styles.append("")
        if cursor < len(chars):
            chars[cursor], styles[cursor] = char, style.code()
        else:
            chars.append(char)
            styles.append(style.code())
        cursor += 1

    while position < len(raw):
        match = _SEQUENCE.match(raw, position)
        if match:
            position = match.end()
            final, params = match.group("final"), match.group("params") or ""
            count = int(params) if params.isdigit() else 1
            if final == "m":
                style.apply(params)
            elif final == "K":  # erase in line: 0 to the end, 1 to the start, 2 all of it
                mode = params or "0"
                if mode == "0":
                    del chars[cursor:], styles[cursor:]
                elif mode == "1":
                    for i in range(min(cursor + 1, len(chars))):
                        chars[i], styles[i] = " ", ""
                elif mode == "2":
                    chars.clear()
                    styles.clear()
            elif final == "D":
                cursor = max(0, cursor - count)
            elif final == "C":
                cursor += count
            elif final == "G":  # to column n (1-based)
                cursor = max(0, count - 1)
            continue
        char = raw[position]
        position += 1
        if char == "\r":
            cursor = 0
        elif char == "\b":
            cursor = max(0, cursor - 1)
        elif char == "\t":
            for _ in range(TAB - cursor % TAB):
                put(" ")
        elif char >= " " and char != "\x7f":
            put(char)
        # Other control characters (bell, escape fragments, NUL) show nothing.

    text = "".join(chars)
    if not any(styles):
        return Rendered(text)
    spans: list[tuple[str, str]] = []
    for char, code in zip(text, styles, strict=True):
        if spans and spans[-1][1] == code:
            spans[-1] = (spans[-1][0] + char, code)
        else:
            spans.append((char, code))
    return Rendered(text, tuple(spans))


def hexdump(data: bytes, offset: int = 0, *, width: int = 16) -> list[str]:
    """``00000010  6c 6f 67 0d 0a ...  |log..|`` lines, the way hex viewers show bytes."""
    rows = []
    for start in range(0, len(data), width):
        chunk = data[start : start + width]
        hexes = " ".join(f"{byte:02x}" for byte in chunk)
        text = "".join(chr(byte) if 32 <= byte < 127 else "." for byte in chunk)  # noqa: PLR2004
        rows.append(f"{offset + start:08x}  {hexes:<{width * 3 - 1}}  |{text}|")
    return rows
