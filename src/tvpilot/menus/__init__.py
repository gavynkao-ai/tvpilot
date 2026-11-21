"""App menus: scan an app's menus once, then walk to an item with every key checked.

The walking lives in :mod:`tvpilot.menus.navigator` (it needs the vision agent, which reads
the remembered menus from here as a map, so it is not imported by this package).
"""

from tvpilot.menus.store import AppMenus, Menu, MenuError, MenuStore

__all__ = ["AppMenus", "Menu", "MenuError", "MenuStore"]
