"""Drive the TV from the terminal keyboard while recording."""

from collections.abc import Callable

from tvpilot.devices.base import DeviceError, TVDevice
from tvpilot.devices.keys import literal_keys
from tvpilot.record.recording import Recorder

KEYMAP: dict[str, str] = {
    # Arrows: POSIX escape sequences and Windows console scan codes.
    "\x1b[A": "Up",
    "\x1b[B": "Down",
    "\x1b[C": "Right",
    "\x1b[D": "Left",
    "\xe0H": "Up",
    "\xe0P": "Down",
    "\xe0M": "Right",
    "\xe0K": "Left",
    "\r": "Select",
    "\n": "Select",
    "\x7f": "Back",
    "\x08": "Back",
    "b": "Back",
    "h": "Home",
    " ": "Play",
    "i": "Info",
    "r": "Rev",
    "f": "Fwd",
    "s": "Search",
    "+": "VolumeUp",
    "-": "VolumeDown",
    "m": "VolumeMute",
}
QUIT_KEYS = frozenset({"q", "Q", "\x03", "\x04"})  # q, Ctrl+C, Ctrl+D
TYPE_KEY = "t"

HELP = (
    "Arrows: move   Enter: OK   Backspace/b: Back   h: Home   Space: Play/Pause   "
    "i: Info   r/f: rewind/forward   s: Search   +/-: volume   m: mute   t: type text   q: finish"
)


def run_session(
    device: TVDevice,
    recorder: Recorder,
    *,
    read_key: Callable[[], str],
    read_text: Callable[[], str],
    echo: Callable[[str], None],
    describe: Callable[[], str] | None = None,
) -> int:
    """Forward keyboard keys to the TV and log them, until a quit key. Returns keys sent."""
    sent = 0
    while True:
        raw = read_key()
        if raw in QUIT_KEYS:
            return sent
        if raw == TYPE_KEY:
            text = read_text()
            if not text:
                continue
            keys = literal_keys(text)
            label = f"type {text!r}"
        elif raw in KEYMAP:
            keys = [KEYMAP[raw]]
            label = keys[0]
        else:
            echo(f"(unmapped key {raw!r})  {HELP}")
            continue

        try:
            for key in keys:
                device.press(key)
                recorder.log_key(key)
        except DeviceError as e:
            echo(f"error: {e}")
            continue
        sent += len(keys)
        echo(f"{label}  →  {describe()}" if describe else label)
