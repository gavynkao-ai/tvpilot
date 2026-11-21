"""Scan an app's menus, and walk to a menu item, checking every key on the screen.

A small vision model is poor at planning a route but good at one narrow question: which item
has the focus, and is it in a menu along the top or the left? The navigator asks only that, after
every key, and compares the answer with what the key should have done:

- the next remembered item: the key worked, go on;
- the same item as before: the key did nothing (dropped, or the end of the menu), so it is
  pressed once more, and only a second miss counts as the end;
- another remembered item: the focus jumped (a key counted twice); the walk goes on from there;
- the focus left the menu: it goes back in and finds its place again.

Scanning checks every key that way. Walking to an item presses the keys to it together (it
knows how far it is), then checks where the focus landed the same way and walks the rest from
there. When the menu no longer matches the remembered one (apps change their tabs), it is
scanned again once.

After Select on the target, it checks that the item's page opened: the screen changed and the
menu no longer has the item focused. Select is pressed once more if the screen did not change.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Literal

from PIL import Image
from pydantic import BaseModel, ConfigDict, field_validator

from tvpilot.agent.loop import AgentResult, AgentTurn, VisionAgent
from tvpilot.devices.base import App, DeviceError, resolve_app
from tvpilot.llm.base import LLMError, Usage
from tvpilot.menus.store import (
    SIDES,
    AppMenus,
    Menu,
    MenuStore,
    Side,
    clean_label,
    same_label,
)
from tvpilot.video.frames import CHANGE_THRESHOLD, difference, encode_jpeg, signature

ENTER: dict[Side, str] = {"top": "Up", "left": "Left"}  # repeated until the focus is in it
FORWARD: dict[Side, str] = {"top": "Right", "left": "Down"}
BACKWARD: dict[Side, str] = {"top": "Left", "left": "Up"}
LEAVE: dict[Side, str] = {"top": "Down", "left": "Right"}  # out of it, into the content
MAX_BACKS = 2  # Back presses to leave a page without menus (a show's page) for the app's main one
SELECT_LOOKS = 3  # looks at the page Select opened, while it loads
MISSES = 2  # presses in a row that move nothing before it counts as the end
HOME = "Home"  # a left menu's item whose page may have the menu along the top
# Share of the screen outside a menu's strip that changes when Select opens a page. Measured on
# Tubi and The Roku Channel through a camera: 0.60-0.67 when a page opened, at most 0.001 when the
# focus moved along a menu (even with live video tiles on screen).
PAGE_CHANGE = 0.3
KEY_RETRY_SECONDS = 1.0  # a TV that drops the connection now and then: one more try after this

FOCUS_SYSTEM = """\
You look at a photo of a TV screen showing an app, taken with a camera. One item has the focus: \
it is highlighted (filled with a bright color, outlined, enlarged, or underlined) while the \
others are not. Find it and reply with one JSON object:
- "seen": one short sentence: what the focused item is and where it is.
- "where": "top" if it is in a menu bar or row of tabs along the top edge, "left" if it is in a \
menu along the left edge, "other" if it is anywhere else (a row of shows, a page, a dialog, a \
keyboard), "none" if nothing is focused or the screen is loading.
- "item": the exact text on the focused item, as written. If it has no text, a few words \
naming it (for example "search icon").
Reply with the JSON object only."""
FOCUS_PROMPT = "The attached photo shows the TV screen now. Which item has the focus?"
FOCUS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "seen": {"type": "string"},
        "where": {"type": "string", "enum": ["top", "left", "other", "none"]},
        "item": {"type": "string"},
    },
    "required": ["seen", "where", "item"],
}


# Once the focus is in a menu, only the menu's strip is read: a 4B model reading the whole
# camera picture named the wrong tab in about one look of three. On the strip it still mistook
# other marks for the focus: Tubi's left menu boxes the page you are on (Home) in a paler color,
# and shows only icons while closed. Asked to list every marked item and how it looks before
# picking one, it got 40 of 40 strips right (Tubi through a camera: 21 of the top bar, 19 of the
# left menu, 12 with no focus), against 34 of 40 asked for the focused item straight away.
STRIP = {"top": (0.0, 0.0, 1.0, 0.3), "left": (0.0, 0.0, 0.3, 1.0)}  # left, top, right, bottom
LAYOUT = {"top": ("top", "row", "left to right"), "left": ("left", "column", "top to bottom")}
MENU_SYSTEM = """\
You look at the {edge} strip of a TV app's screen, cut out of a photo taken with a camera. It \
holds a menu: a {line} of items (tabs or buttons with text). Usually one item has the focus: it \
is drawn in a color that stands out, for example filled with vivid yellow, green or white while \
the others are plain. A menu may also mark the page you are on with a softer box (a lighter \
shade of the screen's background color); that is not the focus. Sometimes no item has the \
focus, because it is somewhere else on the screen; a menu along the left that shows only icons \
with no words is closed and has no focus. Reply with one JSON object:
- "items": the text of each item of the menu, in order from {order}, as written.
- "marked": every item that does not look like the plain ones, each with "item" (its text) and \
"look" (its fill color or mark, in a few words). An empty list if they all look alike.
- "different": which of the marked items has the focus and why (the one in the color that \
stands out most), or "all alike".
- "focused": the position in "items" of the focused item, counting from 0, or -1 if none has \
the focus.
Reply with the JSON object only."""
MENU_PROMPT = "Which item of this menu has the focus?"
MENU_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "items": {"type": "array", "items": {"type": "string"}},
        "marked": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"item": {"type": "string"}, "look": {"type": "string"}},
                "required": ["item", "look"],
            },
        },
        "different": {"type": "string"},
        "focused": {"type": "integer"},
    },
    "required": ["items", "marked", "different", "focused"],
}


class MenuFocus(BaseModel):
    """A menu strip as the model reads it: its items, and which has the focus (-1: none)."""

    model_config = ConfigDict(extra="ignore")

    items: list[str] = []
    different: str = ""
    focused: int = -1

    @property
    def item(self) -> str:
        if 0 <= self.focused < len(self.items):
            return clean_label(self.items[self.focused])
        return ""


class Focus(BaseModel):
    """Where the focus is, as the model reads it."""

    model_config = ConfigDict(extra="ignore")

    seen: str = ""
    where: Literal["top", "left", "other", "none"] = "none"
    item: str = ""

    @field_validator("item", "seen")
    @classmethod
    def _clean(cls, value: str) -> str:
        return clean_label(value)

    def summary(self) -> str:
        return f"focus: {self.item or '-'} ({self.where})"


def _outside(sig: Image.Image, side: Side) -> Image.Image:
    """The part of a screen signature outside the menu strip along ``side``."""
    _, _, right, bottom = STRIP[side]
    width, height = sig.size
    if side == "top":
        return sig.crop((0, round(bottom * height), width, height))
    return sig.crop((round(right * width), 0, width, height))


def _keys(key: str, count: int) -> str:
    return key if count == 1 else f"{key} x{count}"


def _index(items: list[str], label: str) -> int | None:
    return next((n for n, item in enumerate(items) if same_label(label, item)), None)


def _strip(frame: Image.Image, side: Side) -> Image.Image:
    left, top, right, bottom = STRIP[side]
    width, height = frame.size
    return frame.crop(
        (round(left * width), round(top * height), round(right * width), round(bottom * height))
    )


class NavigationError(Exception):
    """The walk cannot go on; the message says why."""


class MenuChanged(NavigationError):
    """The menu on the screen does not match the remembered one."""


def _missing(item: str, known: AppMenus) -> str:
    names = "; ".join(", ".join(m.items) for m in known.menus)
    return f"{item!r} is not in the menus of {known.app_name}: {names}"


@dataclass(frozen=True)
class NavigatorSettings:
    load_seconds: float = 10.0  # after launching an app, before the first look
    load_tries: int = 4  # looks while nothing has the focus (loading, or a video playing)
    max_enter: int = 8  # Up (or Left) presses to reach a menu
    max_items: int = 20  # items read in one menu
    max_moves: int = 40  # keys pressed in one walk to an item
    image_width: int = 1280  # menu text is small: more pixels than the agent's 1024
    jpeg_quality: int = 80
    batch: int = 8  # keys pressed toward an item before looking (1: look after every key)
    key_interval: float = 0.4  # between keys pressed together


class MenuNavigator:
    """Scans and walks app menus with an agent's device, screen, and model."""

    def __init__(
        self,
        agent: VisionAgent,
        store: MenuStore,
        *,
        settings: NavigatorSettings | None = None,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self.agent = agent
        self.store = store
        self.settings = settings or NavigatorSettings()
        self._clock = clock
        self._wall_clock = wall_clock
        self._result = AgentResult("", success=False, message="")
        self._last: Image.Image | None = None  # signature of the last screen read
        self._pending: AgentTurn | None = None  # the last look, until its note is known
        self._carried: list[str] = []  # notes for the next look
        self._known: dict[Side, tuple[str, ...]] = {}  # menus already read, to skip along
        self._home: tuple[Menu, int] | None = None  # the left item whose page has the top menu

    # --- scanning -------------------------------------------------------------------------

    def scan(self, app: str) -> AgentResult:
        """Open ``app``, find its menus along the top and the left, and remember their items."""
        self._begin(f"scan the menus of {app}")
        try:
            target = self._resolve(app)  # an app in front is used where it is (a profile picked)
            remembered, _ = self._scan(target, self._open(target, always=False))
        except NavigationError as e:
            return self._finish(False, str(e))
        found = "; ".join(f"{len(m.items)} items along the {m.side}" for m in remembered.menus)
        return self._finish(True, f"remembered the menus of {remembered.app_name}: {found}")

    def _scan(self, target: App, focus: Focus | None = None) -> tuple[AppMenus, Focus]:
        """Find and remember the menus; ``focus`` is where it is now in the open app (else the
        app is opened first). Returns them and where the focus ended.

        The menu along the top is looked for first, leaving pages without it with Back: a page
        the app resumed on (such as Tubi's Categories) may have a list of its own along the
        left, and only after Back is the focus in the app's own menu there. When only a menu
        along the left is found and it has a Home item, Home is opened to look for the top
        menu on its page."""
        if focus is None:
            focus = self._open(target, always=True)
        top: tuple[str, ...] = ()
        inside = False
        for backs in range(MAX_BACKS + 1):
            if backs:  # a page without it, such as a show's: back toward the app's main page
                focus = self._back(target)
            focus, inside = self._enter("top", focus)
            if inside:
                break
        if inside:
            top, focus = self._read_menu("top", focus)
            if not top:
                top, focus = self._read_menu("top", self._nudge("top"))
        from_top = focus.where == "top"
        focus, inside = self._enter("left", focus)
        left: tuple[str, ...] = ()
        home = ""
        if inside:
            if from_top and top:
                home = focus.item  # a menu on the left opens on the page you are on
            left, focus = self._read_menu("left", focus)
            if not left:
                left, focus = self._read_menu("left", self._nudge("left"))
        if left and not top and (at := Menu("left", left).find(HOME)) is not None:
            home = left[at]
            top, focus = self._top_on_home(Menu("left", left), at, focus, target)
            home = home if top else ""
        found: tuple[tuple[Side, tuple[str, ...]], ...] = (("top", top), ("left", left))
        menus = tuple(Menu(side, items) for side, items in found if items)
        if not menus:
            if self.store.get(target.id) is None:  # remembered as none: a launch won't rescan
                self.store.save(AppMenus(target.id, target.name, (), self._wall_clock()))
            raise NavigationError(f"found no menu along the top or the left of {target.name}")
        remembered = AppMenus(target.id, target.name, menus, self._wall_clock(), home)
        self.store.save(remembered)
        return remembered, focus

    def _read_menu(self, side: Side, focus: Focus) -> tuple[tuple[str, ...], Focus]:
        """The items of the menu the focus is in, from its first to its last (none if it has
        only one: that is a button, not a menu)."""
        focus = self._to_start(side, focus)
        items, focus = self._walk_all(side, focus)
        self._known[side] = tuple(items)
        return (tuple(items) if len(items) >= 2 else ()), focus  # noqa: PLR2004

    def _top_on_home(
        self, left: Menu, at: int, focus: Focus, app: App
    ) -> tuple[tuple[str, ...], Focus]:
        """Open the Home item of the left menu and read the menu along the top of its page."""
        self._note(f"no menu along the top here: opening {left.items[at]!r} to look there")
        try:
            focus = self._walk_to(left, at, focus, app)
            self._select(left.items[at], "left")
            focus, inside = self._enter("top", self._read("look"))
        except MenuChanged:
            return (), focus
        if not inside:
            return (), focus
        return self._read_menu("top", focus)

    def _walk_all(self, side: Side, focus: Focus) -> tuple[list[str], Focus]:
        """From the start of a menu, step forward to its end, collecting the items. The end is
        taken only when it is seen twice: a second press that does not move, or a second look
        that shows no item highlighted either."""
        items = [focus.item]
        self._note(f"item 1: {focus.item!r}")
        misses = 0
        ahead: Focus | None = None  # already pressed and read
        while len(items) < self.settings.max_items:
            previous = focus
            focus = ahead or self._press(FORWARD[side], side)
            ahead = None
            if focus.where != side:
                focus = self._confirm(side, focus, "no item highlighted")
                if focus.where != side:
                    self._note("the focus left the menu: that was its last item")
                    focus = self._press(BACKWARD[side], side)
                    self._note("back in the menu")
                    break
            if same_label(focus.item, previous.item):
                misses += 1
                if misses >= MISSES:
                    self._note(f"pressed {FORWARD[side]} again, still no move: the end")
                    break
                self._note(f"no move: pressing {FORWARD[side]} once more to make sure")
                continue
            if misses and _index(items, focus.item) is None:
                # A new item right after a key that did nothing: at the end of a menu a stray
                # misread looks just like that, so it is looked at again.
                focus = self._confirm(side, focus, f"{focus.item!r} after no move")
                if same_label(focus.item, previous.item):
                    self._note(f"still {previous.item!r}: the end")
                    break
            misses = 0
            seen = _index(items, focus.item)
            if seen is not None:
                focus = self._confirm(side, focus, f"{focus.item!r} again")
                seen = _index(items, focus.item)
            if seen is not None:
                # Back at an earlier item: the menu wraps around, if the next is the one that
                # followed it before; else that earlier item was misread.
                ahead = self._press(FORWARD[side], side)
                follows = items[seen + 1] if seen + 1 < len(items) else None
                if ahead.where == side and follows and same_label(ahead.item, follows):
                    self._note(f"then {follows!r} again: the menu wraps around")
                    focus = ahead
                    break
                self._note(f"not a wrap: item {seen + 1} was misread as {focus.item!r}")
                items[seen] = f"(item {seen + 1}, not read)"
            items.append(focus.item)
            self._note(f"item {len(items)}: {focus.item!r}")
        return items, focus

    # --- walking to an item ---------------------------------------------------------------

    def goto(self, item: str, app: str | None = None, *, select: bool = True) -> AgentResult:
        """Walk the focus to a remembered menu item (scanning first if the app has none), then
        press Select and check that its page opened. ``app`` is opened first unless it is in
        front; without it, the app in front is used."""
        where = f" in {app}" if app else ""
        self._begin(f"go to {item!r}{where}")
        try:
            target = self._resolve(app) if app else self._active()
            focus = self._open(target, always=False)
            known = self.store.get(target.id)
            found = known.find(item) if known else None
            scanned = found is None
            if found is None:
                why = "is not in its remembered menus" if known else "has no remembered menus"
                self._note(f"{target.name} {why}: scanning them first")
                known, focus = self._scan(target, focus)
                found = known.find(item)
                if found is None:
                    raise NavigationError(_missing(item, known))
            if known is not None:
                self._remember(known)
            menu, index = found
            try:
                focus = self._walk_to(menu, index, focus, target)
            except MenuChanged as e:
                if scanned:
                    raise
                self._note(f"{e}: the menu may have changed, so scanning it again")
                known, focus = self._scan(target, self._read("look"))
                self._remember(known)
                found = known.find(item)
                if found is None:
                    raise NavigationError(_missing(item, known)) from e
                menu, index = found
                focus = self._walk_to(menu, index, focus, target)
            if select:
                self._select(menu.items[index], menu.side)
        except NavigationError as e:
            return self._finish(False, str(e))
        return self._finish(True, f"at {menu.items[index]!r} in {target.name}")

    def _walk_to(self, menu: Menu, index: int, focus: Focus, app: App) -> Focus:
        """Walk to item ``index``: the keys to it are pressed together (up to ``batch``), then
        the focus is read and checked against the remembered menu; from wherever it is, the
        rest of the way is walked the same way. Raises MenuChanged when the menu does not
        match what was remembered."""
        side, wanted = menu.side, menu.items[index]
        focus = self._reach(side, focus, app)
        position = self._locate(menu, focus)
        if position is None:
            focus = self._to_start(side, focus)
            position = 0
            if not same_label(focus.item, menu.items[0]):
                self._note(f"the menu starts with {focus.item!r} now, not {menu.items[0]!r}")
        misses = moves = strangers = 0
        nudge = True  # nothing has moved yet: the item read may only mark the current page
        while not same_label(focus.item, wanted):
            if moves >= self.settings.max_moves:
                raise MenuChanged(f"did not reach {wanted!r} in {moves} keys")
            step = 1 if index > position else -1
            count = max(1, min(abs(index - position), self.settings.batch))
            key = FORWARD[side] if step > 0 else BACKWARD[side]
            previous = focus
            focus = self._press(key, side, count)
            moves += count
            if focus.where != side:
                # The keys never go past the item wanted, so the menu ended before it: its
                # items are not where they were. Back into the menu, then scan it again.
                undo = BACKWARD[side] if step > 0 else FORWARD[side]
                self._note(f"the focus left the menu after {_keys(key, count)}: {undo} to go back")
                focus = self._press(undo, side)
                raise MenuChanged(f"the menu ended before {wanted!r}")
            ahead = position + step * count
            expected = menu.items[ahead] if 0 <= ahead < len(menu.items) else None
            moved = expected is not None and same_label(focus.item, expected)
            if not moved and same_label(focus.item, previous.item):
                if nudge:
                    nudge = False
                    focus = self._nudge(side)
                    continue
                misses += 1
                if misses >= MISSES:
                    raise MenuChanged(
                        f"stuck at {focus.item!r}: {key} does nothing, so {wanted!r} is not "
                        "where it was"
                    )
                self._note(f"not verified: {key} did not move the focus; pressing it again")
                continue
            misses, nudge = 0, False
            focus, position, known = self._place(menu, focus, _keys(key, count), ahead)
            strangers = 0 if known else strangers + 1
            if strangers >= MISSES:
                raise MenuChanged(f"{focus.item!r} and the item before are not in the menu")
        self._note(f"verified: reached {wanted!r}")
        return focus

    def _nudge(self, side: Side) -> Focus:
        """The menu's keys did not move the item read as focused: menus mark the page you are
        on, and with the focus elsewhere (on a show below) that mark is read as the focus. One
        press toward the menu brings the focus into it."""
        self._note(f"no move: that item may only mark the page you are on; pressing {ENTER[side]}")
        return self._press(ENTER[side], side)

    def _reach(self, side: Side, focus: Focus, app: App) -> Focus:
        """Go into the menu along ``side``: from a page without it, with Back, or through the
        home page for the menu along the top."""
        focus, inside = self._enter(side, focus)
        for _ in range(MAX_BACKS):
            if inside:
                break
            focus = self._back(app)
            focus, inside = self._enter(side, focus)
        if not inside and side == "top" and self._home is not None:
            focus, inside = self._via_home(focus, app)
        if not inside:
            raise NavigationError(f"cannot reach the menu along the {side} (pressed {ENTER[side]})")
        return focus

    def _via_home(self, focus: Focus, app: App) -> tuple[Focus, bool]:
        """Open the page of the left menu that has the menu along the top (another page, such
        as Tubi's Categories, has none, and Back does not leave it), then go into that menu."""
        assert self._home is not None
        menu, index = self._home
        self._home = None  # once
        self._note(f"the menu along the top is on the {menu.items[index]!r} page: opening it")
        focus = self._walk_to(menu, index, focus, app)
        self._select(menu.items[index], menu.side)
        return self._enter("top", self._read("look"))

    def _remember(self, known: AppMenus) -> None:
        """What goto may use of the remembered menus: their items, and the home page."""
        self._known = {m.side: m.items for m in known.menus}
        left = next((m for m in known.menus if m.side == "left"), None)
        at = left.find(known.home) if left is not None and known.home else None
        self._home = (left, at) if left is not None and at is not None else None

    def _place(self, menu: Menu, focus: Focus, keys: str, ahead: int) -> tuple[Focus, int, bool]:
        """Where the focus is after ``keys`` moved it, which should be item ``ahead``: checked
        against the remembered menu, with a second look when it is somewhere else. Also says
        whether the item read is a remembered one."""
        expected = menu.items[ahead] if 0 <= ahead < len(menu.items) else None
        if expected is not None and same_label(focus.item, expected):
            self._note(f"verified: {keys} moved to {expected!r} as expected")
            return focus, ahead, True
        focus = self._confirm(menu.side, focus, f"expected {expected!r}, read {focus.item!r}")
        if expected is not None and same_label(focus.item, expected):
            self._note(f"verified: {keys} moved to {expected!r} as expected")
            return focus, ahead, True
        found = menu.find(focus.item)
        if found is not None:
            self._note(f"expected {expected!r} but the focus is on {focus.item!r}: going on")
            return focus, found, True
        self._note(f"{focus.item!r} is not in the remembered menu; it may have changed")
        return focus, max(0, min(ahead, len(menu.items) - 1)), False

    def _launch(self, app: App) -> None:
        self._check_stop()
        try:
            self.agent.device.launch(app.id)
        except DeviceError:
            self.agent.sleep(KEY_RETRY_SECONDS)  # the TV is slow to answer around a launch
            try:
                self.agent.device.launch(app.id)
            except DeviceError as e:
                raise NavigationError(str(e)) from e
        self.agent.sleep(self.settings.load_seconds)

    def _in_front(self, app: App) -> bool:
        try:
            active = self.agent.device.active_app()
        except DeviceError:
            return True  # cannot tell: carry on
        return active is not None and active.id == app.id

    def _back(self, app: App) -> Focus:
        """Back, out of a page without the menus; if that left the app, open it again."""
        focus = self._press("Back")
        if self._in_front(app):
            self._note("pressed Back to leave a page without menus")
            return focus
        self._note(f"Back left {app.name}: opening it again")
        return self._open(app, always=True)

    def _locate(self, menu: Menu, focus: Focus) -> int | None:
        position = menu.find(focus.item)
        if position is not None:
            self._note(f"the focus is on {menu.items[position]!r}, item {position + 1}")
        return position

    def _select(self, item: str, side: Side) -> None:
        """Select the item (the walk saw it has the focus) and check that its page opened: the
        screen changed, and the menu no longer shows the item with the focus. Asking a small
        model whether "the item's page" opened failed on pages titled after one of their parts
        (Tubi's Categories opens on "Recommended"). A page still loading is looked at again;
        Select is pressed once more only if the screen did not change at all."""
        for attempt in (1, 2):
            self._check_stop()
            before = self._last
            self._send("Select")
            frame = self.agent.stable_frame(before)
            if before is not None and difference(before, signature(frame)) < CHANGE_THRESHOLD:
                self._read("press Select", side=side, frame=frame)
                if attempt == 2:  # noqa: PLR2004
                    raise NavigationError(f"Select on {item!r} did not change the screen")
                self._note("the screen did not change: pressing Select again")
                continue
            action = "press Select"
            for _ in range(SELECT_LOOKS):
                focus = self._read(action, side=side, frame=frame)
                if not (focus.where == side and same_label(focus.item, item)):
                    self._note(
                        f"verified: the screen changed and the menu no longer has {item!r} "
                        "focused: its page opened"
                    )
                    return
                change = 0.0
                if before is not None and self._last is not None:
                    change = difference(_outside(before, side), _outside(self._last, side))
                if change >= PAGE_CHANGE:  # the item now only marks the page you are on
                    self._note(
                        f"verified: {change:.0%} of the screen outside the menu changed: "
                        f"{item!r} opened its page"
                    )
                    return
                self._note("the menu still has it focused: looking again once it has loaded")
                self.agent.sleep(self.settings.load_seconds / 2)
                frame, action = self.agent.stable_frame(), "look"
            raise NavigationError(
                f"Select on {item!r} did not open it: the menu still has it focused"
            )

    # --- shared steps ---------------------------------------------------------------------

    def _resolve(self, app: str) -> App:
        try:
            return resolve_app(app, self.agent.device.apps())
        except DeviceError as e:
            raise NavigationError(str(e)) from e

    def _active(self) -> App:
        try:
            active = self.agent.device.active_app()
        except DeviceError as e:
            raise NavigationError(str(e)) from e
        if active is None:
            raise NavigationError("no app is open: name the app to go to")
        return active

    def _open(self, app: App, *, always: bool) -> Focus:
        """Launch the app (unless it is in front and ``always`` is false) and read the focus,
        waiting while it loads."""
        try:
            active = self.agent.device.active_app()
        except DeviceError:
            active = None
        if always or active is None or active.id != app.id:
            self._launch(app)
            action = f"launch {app.name}"
        else:
            action = "look"
        before = None
        for attempt in range(self.settings.load_tries):
            focus = self._read(action, before)
            if focus.where != "none":
                return focus
            if attempt == 0:
                self._note("nothing has the focus yet: waiting for it to load")
                self.agent.sleep(self.settings.load_seconds)
                action, before = "look", None
                continue
            # Still nothing: apps resume a video where it was left; Back leaves the player.
            self._note("nothing has the focus: a video may be playing, so pressing Back")
            self._check_stop()
            before = self._last
            self._send("Back")
            action = "press Back"
            if not self._in_front(app):
                self._note(f"Back left {app.name}: opening it again")
                self._launch(app)
                action, before = f"launch {app.name}", None
        raise NavigationError(f"{app.name} shows nothing with the focus after it opened")

    def _enter(self, side: Side, focus: Focus) -> tuple[Focus, bool]:
        """Move the focus into the menu along ``side``. Returns where the focus is now, and
        whether that is in the menu (false: there is none)."""
        if focus.where == side:
            return focus, True
        if focus.where == "top" and side == "left":
            # Left past the first item of the top menu reaches a menu on the left; from the
            # content, Left only scrolls a row of shows.
            focus = self._to_start("top", focus)
            focus = self._press(ENTER[side])
            if focus.where == side:
                self._note(f"verified: in the menu along the {side}")
                return focus, True
        elif focus.where in SIDES:  # in the other menu: out into the content first
            focus = self._press(LEAVE[focus.where])
            self._note("out of the other menu")
        misses = 0
        for _ in range(self.settings.max_enter):
            previous = focus
            focus = self._press(ENTER[side])
            if focus.where == side:
                self._note(f"verified: in the menu along the {side}")
                return focus, True
            if same_label(focus.item, previous.item) and focus.where == previous.where:
                misses += 1
                if misses >= MISSES:
                    break
                self._note(f"no move: pressing {ENTER[side]} once more")
            else:
                misses = 0
                self._note(f"not in the {side} menu yet")
        self._note(f"no menu along the {side}")
        return focus, False

    def _to_start(self, side: Side, focus: Focus) -> Focus:
        """Step back to the first item; the start counts as reached after two presses that
        did not move the focus. In a menu already read, the keys to its first item are pressed
        together, and the start is taken when that item has the focus."""
        known = self._known.get(side, ())
        at = _index(list(known), focus.item) if focus.where == side else None
        if at:
            focus = self._press(BACKWARD[side], side, at)
            if same_label(focus.item, known[0]):
                self._note(f"verified: at {known[0]!r}, the first item")
                return focus
            self._note(f"expected the first item, {known[0]!r}: going back one key at a time")
        misses = 0
        for _ in range(self.settings.max_items + MISSES):
            previous = focus
            focus = self._press(BACKWARD[side], side)
            if focus.where != side:
                focus = self._confirm(side, focus, "no item highlighted")
            if focus.where != side:  # past the start, out of the menu: one step back in
                focus = self._press(FORWARD[side], side)
                if focus.where != side:
                    raise NavigationError(f"lost the menu along the {side}")
                if same_label(focus.item, previous.item):
                    self._note(f"verified: {previous.item!r} is the first item")
                else:
                    self._note(f"back in at {focus.item!r}, the first item")
                return focus
            if same_label(focus.item, previous.item):
                misses += 1
                if misses >= MISSES:
                    self._note("verified: the first item (no move twice)")
                    return focus
                self._note(f"no move: pressing {BACKWARD[side]} once more to make sure")
            else:
                misses = 0
                self._note("going to the first item")
        raise NavigationError(f"did not reach the start of the menu along the {side}")

    def _press(self, key: str, side: Side | None = None, count: int = 1) -> Focus:
        self._check_stop()
        before = self._last
        for n in range(count):
            if n:
                self.agent.sleep(self.settings.key_interval)
            self._send(key)
        return self._read(f"press {_keys(key, count)}", before, side)

    def _send(self, key: str) -> None:
        """Press a key, trying once more if the TV did not answer."""
        try:
            self.agent.device.press(key)
        except DeviceError:
            self.agent.sleep(KEY_RETRY_SECONDS)
            try:
                self.agent.device.press(key)
            except DeviceError as e:
                raise NavigationError(str(e)) from e

    def _read(
        self,
        action: str,
        before: Image.Image | None = None,
        side: Side | None = None,
        frame: Image.Image | None = None,
    ) -> Focus:
        """Wait for the screen to settle (unless ``frame`` is the settled screen), ask where the
        focus is, and add a turn for it. With ``side``, only that menu's strip is read: is one
        of its items highlighted, and which."""
        s = self.settings
        started = self._clock()
        frame = frame or self.agent.stable_frame(before)
        seen_at = self._wall_clock()
        self._last = signature(frame)
        try:
            if side is None:
                image = encode_jpeg(frame, max_width=s.image_width, quality=s.jpeg_quality)
                focus, usage = self.agent.ask(
                    FOCUS_SYSTEM, FOCUS_PROMPT, image, FOCUS_SCHEMA, Focus
                )
            else:
                image = encode_jpeg(_strip(frame, side), max_width=s.image_width, quality=90)
                focus, usage = self._read_strip(side, image)
        except LLMError as e:
            raise NavigationError(f"model error: {e}") from e
        self._add(
            image,
            observation=focus.summary(),
            reasoning=focus.seen,
            action=action,
            started=started,
            usage=usage,
            seen_at=seen_at,
        )
        return focus

    def _read_strip(self, side: Side, image: bytes) -> tuple[Focus, Usage]:
        """Which item of a menu strip has the focus, if any."""
        edge, line, order = LAYOUT[side]
        system = MENU_SYSTEM.format(edge=edge, line=line, order=order)
        menu, usage = self.agent.ask(system, MENU_PROMPT, image, MENU_SCHEMA, MenuFocus)
        where = side if menu.item else "other"
        seen = f"{menu.different}; items: {', '.join(menu.items)}"
        return Focus(seen=seen, where=where, item=menu.item), usage

    def _confirm(self, side: Side, focus: Focus, why: str) -> Focus:
        """Read a surprising answer once more, from a new picture of the same screen."""
        self._note(f"{why}: reading the menu again to make sure")
        again = self._read("look again", None, side)
        if again.where == focus.where and same_label(again.item, focus.item):
            return again
        self._note(f"the second look says {again.item!r}: going by that")
        return again

    def _add(
        self,
        image: bytes,
        *,
        observation: str,
        reasoning: str,
        action: str,
        started: float,
        usage: Usage,
        seen_at: float,
    ) -> None:
        """A turn for one look; it is reported with its note (``_note``), or without one
        before the next key."""
        self._flush()
        self._pending = AgentTurn(
            index=len(self._result.turns) + 1,
            screenshot=image,
            observation=observation,
            reasoning=reasoning,
            action=action,
            duration=self._clock() - started,
            usage=usage,
            time=seen_at,
        )

    def _note(self, note: str) -> None:
        """What the last look showed: reported with its turn. A note with no look to go with
        (something done between looks) goes with the next one."""
        if self._pending is None:
            self._carried.append(note)
            return
        self._pending = replace(self._pending, note="; ".join([*self._carried, note]))
        self._carried = []
        self._flush()

    def _flush(self) -> None:
        if self._pending is not None:
            if self._carried:
                self._pending = replace(self._pending, note="; ".join(self._carried))
                self._carried = []
            self.agent.report_turn(self._result, self._pending)
            self._pending = None

    def _check_stop(self) -> None:
        self._flush()
        if self.agent.stopping():
            raise NavigationError("stopped")

    def _begin(self, goal: str) -> None:
        self._result = AgentResult(goal, success=False, message="")
        self._pending = None
        self._carried = []
        self._known = {}
        self._home = None
        self._last = None

    def _finish(self, success: bool, message: str) -> AgentResult:
        self._flush()
        self._result.success = success
        self._result.message = message
        return self._result
