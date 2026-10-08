"""A simulated TV: a small, deterministic UI state machine driven by remote keys.

The simulated UI has three screens:

- **home**: a grid of app tiles followed by a Settings tile.
- **settings**: a nested menu. Selecting a leaf records it as the menu's current value,
  e.g. ``Picture mode -> Vivid``.
- **app**: a running app that can be played/paused; Back returns home. With ``load_time``, an
  app first shows a loading screen with a progress bar and ignores keys other than Home.

:meth:`SimulatedTV.fail` puts up a corrupted "system error" screen over everything (the console's
``crash`` command does this), for trying issue detection; Home clears it.
"""

import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from tvpilot.devices.base import App, DeviceInfo
from tvpilot.devices.keys import LITERAL_PREFIX, normalize_key

GRID_COLUMNS = 3
SETTINGS_TILE = "Settings"
MAX_VOLUME = 100


class Screen(StrEnum):
    HOME = "home"
    SETTINGS = "settings"
    APP = "app"


@dataclass(frozen=True)
class MenuNode:
    label: str
    children: tuple["MenuNode", ...] = ()


@dataclass(frozen=True)
class View:
    screen: Screen
    power_on: bool
    tiles: tuple[str, ...]
    focus: int
    menu_trail: tuple[str, ...]
    menu_items: tuple[tuple[str, bool], ...]  # (label, has submenu)
    menu_current: str | None
    app_name: str | None
    playing: bool
    typed_text: str
    muted: bool
    loading: float | None = None  # app loading progress 0-1, or None when not loading
    error: str | None = None  # a system error screen covers everything


def _menu(label: str, *children: str | MenuNode) -> MenuNode:
    return MenuNode(label, tuple(MenuNode(c) if isinstance(c, str) else c for c in children))


DEFAULT_APPS: tuple[App, ...] = (
    App("1001", "StreamFlix", "4.2.0"),
    App("1002", "TubeView", "2.3.1"),
    App("1003", "MusicBox", "1.0.4"),
    App("1004", "NewsNow", "5.1.0"),
)

DEFAULT_SETTINGS = _menu(
    "Settings",
    _menu("Network", "About", "Set up connection"),
    _menu(
        "Display",
        _menu("Picture mode", "Standard", "Vivid", "Movie"),
        _menu("Resolution", "Auto", "1080p", "4K"),
    ),
    _menu("Audio", _menu("Volume mode", "Off", "Leveling", "Night")),
    _menu("System", "About", "Restart"),
)

DEFAULT_INFO = DeviceInfo(
    name="TVPilot Simulator",
    model="SIM-1",
    serial="SIM0000001",
    software_version="1.0.0",
    power_mode="PowerOn",
)


class SimulatedTV:
    """In-memory TV whose state changes in response to remote keys. Thread-safe."""

    def __init__(
        self,
        apps: Sequence[App] = DEFAULT_APPS,
        settings: MenuNode = DEFAULT_SETTINGS,
        info: DeviceInfo = DEFAULT_INFO,
        *,
        load_time: float = 0.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.installed_apps = tuple(apps)
        self.settings_root = settings
        self.device_info = info
        self.load_time = load_time
        self._clock = clock
        self._launched_at = 0.0
        self._lock = threading.RLock()
        self._console_listeners: list[Callable[[str], None]] = []
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self.screen = Screen.HOME
            self.focus = 0
            self.menu_path: list[int] = []
            self.active_app: App | None = None
            self.playing = False
            self.power_on = True
            self.volume = 20
            self.muted = False
            self.input_source = ""
            self.typed_text = ""
            self.selections: dict[str, str] = {}
            self.key_log: list[str] = []
            self.error: str | None = None

    def add_console_listener(self, listener: Callable[[str], None]) -> None:
        """Call ``listener`` with each line the TV writes to its debug console."""
        with self._lock:
            self._console_listeners.append(listener)

    def remove_console_listener(self, listener: Callable[[str], None]) -> None:
        with self._lock:
            if listener in self._console_listeners:
                self._console_listeners.remove(listener)

    def console(self, message: str) -> None:
        """Write a line to the debug console."""
        with self._lock:
            listeners = list(self._console_listeners)
        for listener in listeners:
            listener(message)

    def fail(self, message: str) -> None:
        """Show a system error screen until Home is pressed."""
        with self._lock:
            self.error = message
        self.console(f"Kernel panic - not syncing: {message}")

    @property
    def tiles(self) -> list[str]:
        return [app.name for app in self.installed_apps] + [SETTINGS_TILE]

    @property
    def loading(self) -> float | None:
        """Progress (0-1) of the app that is still loading, or ``None``."""
        if self.screen is not Screen.APP or self.load_time <= 0:
            return None
        progress = (self._clock() - self._launched_at) / self.load_time
        return progress if progress < 1 else None

    @property
    def current_menu(self) -> MenuNode:
        node = self.settings_root
        for index in self.menu_path:
            node = node.children[index]
        return node

    def press(self, key: str) -> None:
        """Apply one remote key. Raises ``ValueError`` for unknown keys."""
        key = normalize_key(key)
        with self._lock:
            self.key_log.append(key)
            self.console(f"input: key {key}")
            if not self.power_on:
                if key == "PowerOn":
                    self.power_on = True
                    self.console("power: on")
                return
            if self.error is not None:
                if key == "Home":
                    self.error = None
                    self.console("system: recovered")
                    self._go_home()
                return
            if key.startswith(LITERAL_PREFIX):
                self.typed_text += key[len(LITERAL_PREFIX) :]
            elif key.startswith("Input"):
                self.input_source = key.removeprefix("Input")
            elif not self._handle_global_key(key):
                if self.screen is Screen.HOME:
                    self._handle_home_key(key)
                elif self.screen is Screen.SETTINGS:
                    self._handle_settings_key(key)
                elif self.loading is None:
                    self._handle_app_key(key)

    def launch(self, app_id: str) -> None:
        """Start an app by ID. Raises ``KeyError`` if it is not installed."""
        app = next((a for a in self.installed_apps if a.id == app_id), None)
        if app is None:
            raise KeyError(app_id)
        with self._lock:
            self.screen = Screen.APP
            self.active_app = app
            self.playing = False
            self._launched_at = self._clock()
            self.console(f"app: launching {app.name} (id {app.id})")

    def describe(self) -> str:
        """A one-line, human-readable description of what is on screen."""
        with self._lock:
            if not self.power_on:
                return "The TV is off."
            if self.error is not None:
                return f"System error screen: {self.error}."
            if self.screen is Screen.HOME:
                tiles = ", ".join(self.tiles)
                return f"Home screen. Tiles: {tiles}. Focused: {self.tiles[self.focus]}."
            if self.screen is Screen.SETTINGS:
                menu = self.current_menu
                trail = " > ".join(self._menu_trail())
                items = ", ".join(child.label for child in menu.children)
                focused = menu.children[self.focus].label
                current = self.selections.get(menu.label)
                suffix = f" Current: {current}." if current else ""
                return f"{trail}. Items: {items}. Focused: {focused}.{suffix}"
            assert self.active_app is not None
            if self.loading is not None:
                return f"App {self.active_app.name} is loading."
            state = "playing" if self.playing else "paused"
            return f"App {self.active_app.name} is open ({state})."

    def view(self) -> "View":
        """A consistent, immutable copy of everything needed to draw the screen."""
        with self._lock:
            menu = self.current_menu
            return View(
                screen=self.screen,
                power_on=self.power_on,
                tiles=tuple(self.tiles),
                focus=self.focus,
                menu_trail=tuple(self._menu_trail()),
                menu_items=tuple((child.label, bool(child.children)) for child in menu.children),
                menu_current=self.selections.get(menu.label),
                app_name=self.active_app.name if self.active_app else None,
                playing=self.playing,
                typed_text=self.typed_text,
                muted=self.muted,
                loading=self.loading,
                error=self.error,
            )

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return {
                "screen": self.screen.value,
                "description": self.describe(),
                "active_app": self.active_app.name if self.active_app else None,
                "focus": self.focus,
                "menu": self._menu_trail() if self.screen is Screen.SETTINGS else [],
                "selections": dict(self.selections),
                "volume": self.volume,
                "muted": self.muted,
                "input": self.input_source,
                "typed_text": self.typed_text,
                "power_on": self.power_on,
                "error": self.error,
            }

    def _menu_trail(self) -> list[str]:
        node = self.settings_root
        trail = [node.label]
        for index in self.menu_path:
            node = node.children[index]
            trail.append(node.label)
        return trail

    def _go_home(self, focus: int = 0) -> None:
        if self.active_app is not None:
            self.console(f"app: {self.active_app.name} exited")
        self.screen = Screen.HOME
        self.focus = focus
        self.menu_path = []
        self.active_app = None
        self.playing = False

    def _handle_global_key(self, key: str) -> bool:
        if key == "PowerOff":
            self.power_on = False
            self.console("power: standby")
        elif key == "Home":
            self._go_home()
        elif key == "VolumeUp":
            self.volume = min(MAX_VOLUME, self.volume + 1)
        elif key == "VolumeDown":
            self.volume = max(0, self.volume - 1)
        elif key == "VolumeMute":
            self.muted = not self.muted
        elif key == "Backspace":
            self.typed_text = self.typed_text[:-1]
        else:
            return False
        return True

    def _handle_home_key(self, key: str) -> None:
        count = len(self.tiles)
        column = self.focus % GRID_COLUMNS
        if key == "Left" and column > 0:
            self.focus -= 1
        elif key == "Right" and column < GRID_COLUMNS - 1 and self.focus + 1 < count:
            self.focus += 1
        elif key == "Up" and self.focus >= GRID_COLUMNS:
            self.focus -= GRID_COLUMNS
        elif key == "Down" and self.focus // GRID_COLUMNS < (count - 1) // GRID_COLUMNS:
            # Moving down into a shorter last row lands on its last tile.
            self.focus = min(self.focus + GRID_COLUMNS, count - 1)
        elif key == "Select":
            tile = self.tiles[self.focus]
            if tile == SETTINGS_TILE:
                self.screen = Screen.SETTINGS
                self.menu_path = []
                self.focus = 0
            else:
                self.launch(self.installed_apps[self.focus].id)

    def _handle_settings_key(self, key: str) -> None:
        menu = self.current_menu
        if key == "Up":
            self.focus = max(0, self.focus - 1)
        elif key == "Down":
            self.focus = min(len(menu.children) - 1, self.focus + 1)
        elif key in ("Select", "Right"):
            child = menu.children[self.focus]
            if child.children:
                self.menu_path.append(self.focus)
                self.focus = 0
            elif key == "Select":
                self.selections[menu.label] = child.label
                self.console(f"settings: {menu.label} = {child.label}")
        elif key in ("Back", "Left"):
            if self.menu_path:
                self.focus = self.menu_path.pop()
            else:
                self._go_home(focus=self.tiles.index(SETTINGS_TILE))

    def _handle_app_key(self, key: str) -> None:
        if key == "Back":
            assert self.active_app is not None
            self._go_home(focus=self.installed_apps.index(self.active_app))
        elif key in ("Play", "Select"):
            self.playing = not self.playing
            assert self.active_app is not None
            state = "playing" if self.playing else "paused"
            self.console(f"player: {self.active_app.name} {state}")
