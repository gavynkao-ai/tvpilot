"""Remembered app menus: what a scan found along the top or the left edge of an app.

One JSON file per app in the data folder (``menus/<app id>.json``)::

    {"app_id": "41468", "app_name": "Tubi - Free Movies & TV", "scanned": 1763600000.0,
     "menus": [{"side": "top", "items": ["Movies, Movies, Movies", "Newly Added", ...]}],
     "home": "Home"}

``home`` is the item of the left menu whose page has the top menu (the page the left menu
opened on when the scan went into it from the top menu): from another page, goto opens it.

Only the names and their order are kept, not key paths from the app's start: apps come back
where they were left (a show's page, a row far down, the last tab), so a path from the start
would land somewhere else. The navigator finds where the focus is and walks from there.
"""

import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Literal, get_args

Side = Literal["top", "left"]
SIDES: tuple[Side, ...] = get_args(Side)
MAX_ITEMS = 30
MAX_LABEL = 80
APP_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
# Names read off a camera picture differ a little between reads ("PureNostalgia").
SIMILAR = 0.85
MIN_FUZZY = 4  # shorter names must match exactly


class MenuError(Exception):
    """A remembered menu is missing or invalid."""


def _key(label: str) -> str:
    return re.sub(r"[\W_]+", "", label.casefold())


def same_label(a: str, b: str) -> bool:
    """Whether two names read off the screen are the same item."""
    ka, kb = _key(a), _key(b)
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    if min(len(ka), len(kb)) < MIN_FUZZY:
        return False
    return SequenceMatcher(None, ka, kb).ratio() >= SIMILAR


def clean_label(text: str) -> str:
    """A name from the model, made safe to keep and show: one line, no control characters."""
    return " ".join("".join(c for c in str(text) if c.isprintable()).split())[:MAX_LABEL]


@dataclass(frozen=True)
class Menu:
    side: Side
    items: tuple[str, ...]

    def find(self, label: str) -> int | None:
        for index, item in enumerate(self.items):
            if same_label(item, label):
                return index
        return None

    def describe(self) -> str:
        where = {"top": "bar along the top", "left": "menu along the left"}[self.side]
        keys = {"top": "Up to reach it, Left/Right to move", "left": "Left to reach it"}
        keys["left"] += ", Up/Down to move"
        return f"{where} ({keys[self.side]}): " + ", ".join(self.items)


@dataclass(frozen=True)
class AppMenus:
    app_id: str
    app_name: str
    menus: tuple[Menu, ...]
    scanned: float = field(default_factory=time.time)
    home: str = ""  # the item of the left menu whose page has the menu along the top

    def find(self, label: str) -> tuple[Menu, int] | None:
        for menu in self.menus:
            index = menu.find(label)
            if index is not None:
                return menu, index
        return None

    def describe(self) -> str:
        if not self.menus:  # scanned, but no menu was found
            return f"{self.app_name}: no menus found"
        return f"{self.app_name}: " + "; ".join(menu.describe() for menu in self.menus)

    def to_dict(self) -> dict[str, Any]:
        return {
            "app_id": self.app_id,
            "app_name": self.app_name,
            "scanned": self.scanned,
            "menus": [{"side": m.side, "items": list(m.items)} for m in self.menus],
            "home": self.home,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppMenus":
        menus = []
        for menu in data.get("menus", []):
            if menu.get("side") not in SIDES:
                raise MenuError(f"unknown menu side {menu.get('side')!r}")
            items = tuple(clean_label(item) for item in menu.get("items", []))[:MAX_ITEMS]
            menus.append(Menu(menu["side"], tuple(item for item in items if item)))
        return cls(
            str(data["app_id"]),
            clean_label(data.get("app_name", "")),
            tuple(menus),
            float(data.get("scanned", 0)),
            clean_label(data.get("home", "")),
        )


class MenuStore:
    """The remembered menus, one file per app. Thread-safe; written atomically."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._lock = threading.Lock()

    def all(self) -> list[AppMenus]:
        with self._lock:
            found = []
            for path in sorted(self.root.glob("*.json")) if self.root.is_dir() else []:
                try:
                    found.append(self._read(path))
                except MenuError:
                    continue  # one damaged file does not hide the others
        return sorted(found, key=lambda menus: menus.app_name.casefold())

    def get(self, app_id: str) -> AppMenus | None:
        path = self._path(app_id)
        with self._lock:
            if not path.is_file():
                return None
            return self._read(path)

    def find(self, app: str) -> AppMenus | None:
        """By app ID, or by a name or part of one ("Tubi")."""
        wanted = app.casefold().strip()
        if APP_ID.fullmatch(app) and (exact := self.get(app)) is not None:
            return exact
        for menus in self.all():
            if wanted and wanted in menus.app_name.casefold():
                return menus
        return None

    def save(self, menus: AppMenus) -> None:
        path = self._path(menus.app_id)
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp")
            text = json.dumps(menus.to_dict(), indent=2, ensure_ascii=False)
            temporary.write_text(text, encoding="utf-8")
            os.replace(temporary, path)

    def delete(self, app_id: str) -> None:
        path = self._path(app_id)
        with self._lock:
            if not path.is_file():
                raise MenuError(f"no menus remembered for {app_id!r}")
            path.unlink()

    def _path(self, app_id: str) -> Path:
        if not APP_ID.fullmatch(app_id):  # also keeps paths inside the root
            raise MenuError(f"invalid app ID {app_id!r}")
        return self.root / f"{app_id}.json"

    @staticmethod
    def _read(path: Path) -> AppMenus:
        try:
            return AppMenus.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise MenuError(f"cannot read {path.name}: {e}") from e
