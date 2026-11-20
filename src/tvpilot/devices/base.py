"""Device-independent types shared by every TV driver."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable


class DeviceError(Exception):
    """A device could not be reached or rejected a command."""


@dataclass(frozen=True)
class App:
    id: str
    name: str
    version: str = ""


@dataclass(frozen=True)
class DeviceInfo:
    name: str
    model: str
    serial: str
    software_version: str
    power_mode: str = ""


@dataclass(frozen=True)
class Playback:
    """What the TV's media player reports: ``state`` is "play", "pause", "buffer", "close", or
    "none" (nothing playing); ``live`` is None when the TV does not say."""

    state: str
    live: bool | None = None
    app: str = ""


@runtime_checkable
class PlaybackDevice(Protocol):
    """A TV that can report what its media player is doing (Roku: ``/query/media-player``)."""

    def playback(self) -> Playback: ...


class TVDevice(Protocol):
    """The operations a test can perform on a TV."""

    def info(self) -> DeviceInfo: ...

    def press(self, key: str) -> None: ...

    def type_text(self, text: str) -> None: ...

    def apps(self) -> list[App]: ...

    def active_app(self) -> App | None:
        """Return the running app, or ``None`` when the home screen is showing."""
        ...

    def launch(self, app_id: str) -> None: ...


def resolve_app(query: str, apps: Sequence[App]) -> App:
    """Find an app by exact ID, exact name, or a unique partial name (case-insensitive).

    Raises:
        DeviceError: if no app matches, or the partial name matches several apps.
    """
    wanted = query.strip().casefold()
    for app in apps:
        if app.id.casefold() == wanted:
            return app
    for app in apps:
        if app.name.casefold() == wanted:
            return app

    partial = [app for app in apps if wanted in app.name.casefold()]
    if len(partial) == 1:
        return partial[0]
    if partial:
        names = ", ".join(sorted(app.name for app in partial))
        raise DeviceError(f"app {query!r} is ambiguous: {names}")
    raise DeviceError(f"no installed app matches {query!r}")
