"""Remote-control key names.

Names follow the Roku External Control Protocol, which covers the keys found on most TV remotes.
"""

import difflib

REMOTE_KEYS: tuple[str, ...] = (
    "Home",
    "Back",
    "Select",
    "Up",
    "Down",
    "Left",
    "Right",
    "Play",
    "Rev",
    "Fwd",
    "InstantReplay",
    "Info",
    "Search",
    "Enter",
    "Backspace",
    "VolumeUp",
    "VolumeDown",
    "VolumeMute",
    "PowerOn",
    "PowerOff",
    "ChannelUp",
    "ChannelDown",
    "InputTuner",
    "InputHDMI1",
    "InputHDMI2",
    "InputHDMI3",
    "InputHDMI4",
    "InputAV1",
    "FindRemote",
)

LITERAL_PREFIX = "Lit_"

_ALIASES = {
    "ok": "Select",
    "rewind": "Rev",
    "forward": "Fwd",
    "fastforward": "Fwd",
    "mute": "VolumeMute",
    "replay": "InstantReplay",
    "options": "Info",
    "star": "Info",
}
_BY_LOWER = {key.lower(): key for key in REMOTE_KEYS}


def normalize_key(name: str) -> str:
    """Return the canonical key name, accepting any case and a few common aliases.

    ``Lit_<char>`` sends a single literal character, as used for on-screen keyboards.

    Raises:
        ValueError: if the key is unknown.
    """
    if name.startswith(LITERAL_PREFIX):
        if len(name) != len(LITERAL_PREFIX) + 1:
            raise ValueError(f"{name!r}: Lit_ keys take exactly one character")
        return name

    lower = name.strip().lower()
    key = _BY_LOWER.get(lower) or _ALIASES.get(lower)
    if key is None:
        message = f"unknown remote key {name!r}"
        suggestion = difflib.get_close_matches(lower, [*_BY_LOWER, *_ALIASES], n=1)
        if suggestion:
            match = suggestion[0]
            message += f"; did you mean {_BY_LOWER.get(match) or _ALIASES[match]!r}?"
        raise ValueError(message)
    return key


def literal_keys(text: str) -> list[str]:
    """Split text into ``Lit_`` keys, one per character."""
    return [LITERAL_PREFIX + char for char in text]
