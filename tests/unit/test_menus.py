"""App menus: the store, scanning, and walking to an item with every key checked."""

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from tvpilot.agent import AgentSettings, AgentTurn, VisionAgent
from tvpilot.chat import _validate_action
from tvpilot.devices import DeviceError, RokuDevice
from tvpilot.devices.simulator import SimulatedTV
from tvpilot.llm import ScriptedModel
from tvpilot.menus import AppMenus, Menu, MenuError, MenuStore
from tvpilot.menus.navigator import Focus, MenuNavigator, NavigatorSettings
from tvpilot.menus.store import same_label
from tvpilot.spec import Runner, StepStatus, parse_spec
from tvpilot.video import SimulatorFrameSource
from tvpilot.video.frames import signature
from tvpilot.web import WebState, create_app

FAST = AgentSettings(settle_timeout=0, settle_interval=0, key_delay=0)
STREAMFLIX = "1001"
STEP = NavigatorSettings(batch=1)  # a look after every key
TOP = ("Home", "Movies", "Live", "Search")


def focus(item: str, where: str = "top") -> dict[str, Any]:
    """A reply for both looks: the whole screen ("where", "item") and a menu strip ("items",
    "focused")."""
    focused = 0 if where in ("top", "left") else -1
    return {
        "seen": f"{item} is highlighted",
        "where": where,
        "item": item,
        "items": [item],
        "different": "filled",
        "focused": focused,
    }


@pytest.fixture
def store(tmp_path: Path) -> MenuStore:
    return MenuStore(tmp_path / "menus")


def remember(store: MenuStore, items: tuple[str, ...] = TOP) -> None:
    store.save(AppMenus(STREAMFLIX, "StreamFlix", (Menu("top", items),)))


def navigator(
    tv: SimulatedTV,
    roku: RokuDevice,
    store: MenuStore,
    replies: list[Any],
    settings: NavigatorSettings = STEP,
) -> tuple[MenuNavigator, ScriptedModel, list[AgentTurn]]:
    model = ScriptedModel(replies)
    turns: list[AgentTurn] = []
    agent = VisionAgent(
        roku,
        SimulatorFrameSource(tv),
        model,
        settings=FAST,
        on_turn=turns.append,
        sleep=lambda _: None,
    )
    return MenuNavigator(agent, store, settings=settings), model, turns


# --- the store ------------------------------------------------------------------------------


def test_labels_read_off_a_camera_match_loosely() -> None:
    assert same_label("PureNostalgia", "Pure Nostalgia")
    assert same_label("Live Right Now", "live right now")
    assert same_label("Sci-Fi Unleashed", "Sci-Fi Unleashe")
    assert not same_label("Movies", "Search")
    assert not same_label("TV", "TVs")  # short names must match exactly
    assert not same_label("", "")


def test_store_keeps_finds_and_forgets(store: MenuStore) -> None:
    assert store.all() == []
    remember(store)
    found = store.find("streamflix")
    assert found is not None
    assert found.find("live") == (found.menus[0], 2)
    assert store.find(STREAMFLIX) == found
    assert "Up to reach it" in found.describe()
    store.delete(STREAMFLIX)
    assert store.find("StreamFlix") is None
    with pytest.raises(MenuError):
        store.delete(STREAMFLIX)
    with pytest.raises(MenuError):
        store.get("../evil")


def test_store_skips_a_damaged_file(store: MenuStore) -> None:
    remember(store)
    (store.root / "2002.json").write_text("{not json")
    assert [menus.app_id for menus in store.all()] == [STREAMFLIX]


# --- scanning -------------------------------------------------------------------------------


def test_scan_walks_the_top_menu_and_confirms_each_end(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    nav, model, turns = navigator(
        tv,
        roku,
        store,
        [
            focus("Featured show", "other"),  # after launching
            focus("Home"),  # Up: in the top menu
            focus("Home"),  # Left: no move...
            focus("Home"),  # ...Left again: the first item, confirmed
            focus("Movies"),  # Right
            focus("Live"),  # Right
            focus("Live"),  # Right: no move...
            focus("Live"),  # ...again: the end
            focus("Home"),  # Left x2: back at the start, to look for a left menu
            focus("Home"),  # Left past the start: still the top menu...
            *[focus("Home")] * 2,  # ...and twice no move: no menu on the left
        ],
    )
    result = nav.scan("StreamFlix")
    assert result.success, result.message
    assert result.message == "remembered the menus of StreamFlix: 3 items along the top"
    saved = store.get(STREAMFLIX)
    assert saved is not None
    assert saved.menus == (Menu("top", ("Home", "Movies", "Live")),)
    assert [turn.action for turn in turns] == [
        "launch StreamFlix",
        *["press Up", "press Left", "press Left", "press Right", "press Right"],
        *["press Right", "press Right", "press Left x2", *["press Left"] * 3],
    ]
    notes = [turn.note for turn in turns]
    assert "verified: in the menu along the top" in notes
    assert "verified: the first item (no move twice)" in notes
    assert "pressed Right again, still no move: the end" in notes
    assert result.turns == turns  # every turn is reported once, in order
    assert "verified: at 'Home', the first item" in notes
    assert len(model.calls) == 12


def test_scan_reads_a_repeated_name_again(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    roku.launch(STREAMFLIX)
    nav, _, turns = navigator(
        tv,
        roku,
        store,
        [
            focus("Home"),  # in the top menu
            *[focus("Home")] * 2,  # Left twice: the start
            focus("Movies"),  # Right
            focus("Home"),  # Right: "Home" again?
            focus("Live"),  # a second look: no, Live
            *[focus("Live")] * 2,  # Right twice: the end
            focus("Movies"),  # Left: back to the top menu's start
            *[focus("Home")] * 3,  # Left to Home, twice no move: the start
            *[focus("Home")] * 3,  # Left past the start, twice no move: no left menu
            focus("Movies"),  # Right: to Movies
        ],
    )
    nav.goto("Movies", select=False)
    saved = store.get(STREAMFLIX)
    assert saved is not None
    assert saved.menus[0].items == ("Home", "Movies", "Live")
    assert "the second look says 'Live': going by that" in [turn.note for turn in turns]


def test_scan_uses_an_app_already_in_front_without_opening_it_again(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    roku.launch(STREAMFLIX)  # a profile may have been picked: opening it again would undo that
    sent: list[str] = []
    launch, press = roku.launch, roku.press

    def record_launch(app: str) -> None:
        sent.append("launch")
        launch(app)

    def record_press(key: str) -> None:
        sent.append(key)
        press(key)

    monkeypatch.setattr(roku, "launch", record_launch)
    monkeypatch.setattr(roku, "press", record_press)
    nav, _, _ = navigator(tv, roku, store, [focus("A show", "other")] * 40)
    nav.scan("StreamFlix")
    assert sent[0] != "launch"  # (Back later leaves the app, which is then opened again)


def test_scan_without_a_menu_fails(tv: SimulatedTV, roku: RokuDevice, store: MenuStore) -> None:
    other = focus("A show", "other")
    nav, _, turns = navigator(tv, roku, store, [other] * 40)
    result = nav.scan("StreamFlix")
    assert not result.success
    assert result.message == "found no menu along the top or the left of StreamFlix"
    remembered = store.get(STREAMFLIX)  # as having none, so a launch does not scan it again
    assert remembered is not None
    assert remembered.menus == ()
    assert remembered.describe() == "StreamFlix: no menus found"
    # It pressed Back twice to leave a page without menus, and opened the app again each time
    # Back left it (the simulator's apps go back to the home screen).
    assert [t.action for t in turns].count("press Back") == 2
    assert [t.note for t in turns].count("Back left StreamFlix: opening it again") == 2


# --- going to an item -----------------------------------------------------------------------


def test_goto_checks_every_key_and_presses_a_dropped_one_again(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    remember(store)
    roku.launch(STREAMFLIX)
    nav, model, turns = navigator(
        tv,
        roku,
        store,
        [
            focus("Movies"),  # a look: Movies is marked, on item 2
            focus("Movies"),  # Right: no move (the mark may only show the current page)...
            focus("Movies"),  # ...so Up, into the menu
            focus("Movies"),  # Right was dropped
            focus("Live"),  # Right again
            focus("Featured show", "other"),  # Select: the menu no longer has Live focused
        ],
    )
    result = nav.goto("Live")
    assert result.success, result.message
    assert result.message == "at 'Live' in StreamFlix"
    assert [turn.action for turn in turns] == [
        "look",
        "press Right",
        "press Up",
        "press Right",
        "press Right",
        "press Select",
    ]
    assert [turn.note for turn in turns] == [
        "the focus is on 'Movies', item 2",
        "no move: that item may only mark the page you are on; pressing Up",
        "",
        "not verified: Right did not move the focus; pressing it again",
        "verified: Right moved to 'Live' as expected",
        "verified: reached 'Live'; verified: the screen changed and the menu no longer has 'Live' "
        "focused: its page opened",
    ]
    assert len(model.calls) == 6


def test_goto_goes_on_from_where_a_jump_landed(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    remember(store)
    nav, _, turns = navigator(
        tv,
        roku,
        store,
        [
            focus("Featured show", "other"),  # after launching
            focus("Home"),  # Up: in the menu, item 1
            focus("Live"),  # Right counted twice: Movies skipped
            focus("Live"),  # a second look says the same
            focus("Search"),  # Right
        ],
    )
    result = nav.goto("search", "StreamFlix", select=False)
    assert result.success, result.message
    assert turns[0].action == "launch StreamFlix"
    assert "expected 'Movies' but the focus is on 'Live': going on" in [t.note for t in turns]


def test_goto_scans_again_when_a_key_does_nothing_twice(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    remember(store)
    roku.launch(STREAMFLIX)
    nav, _, turns = navigator(
        tv,
        roku,
        store,
        [
            focus("Live"),  # a look: on Live, Search should be next
            focus("Live"),  # Right: no move, so Up in case Live only marks the page
            focus("Live"),  # Up
            focus("Live"),  # Right: no move
            focus("Live"),  # Right: still no move, so the menu changed
            focus("Live"),  # a look before scanning again
            focus("Home"),  # Left x2 (the remembered way to the start): Home
            focus("Live"),  # Right
            *[focus("Live")] * 2,  # Right twice no move: the end
            focus("Home"),  # Left: the start again, on the way to a left menu
            *[focus("Home")] * 3,  # Left past the start, twice no move: no left menu
        ],
    )
    result = nav.goto("Search")
    assert not result.success
    assert result.message == "'Search' is not in the menus of StreamFlix: Home, Live"
    notes = [turn.note for turn in turns]
    assert any(n.startswith("stuck at 'Live': Right does nothing") for n in notes), notes
    remembered = store.get(STREAMFLIX)
    assert remembered is not None
    assert remembered.menus[0].items == ("Home", "Live")


def test_goto_steps_back_and_scans_again_when_the_menu_ends_early(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    remember(store)  # Home, Movies, Live, Search; the menu is now Live, Search
    roku.launch(STREAMFLIX)
    out = focus("Featured", "other")
    nav, _, turns = navigator(
        tv,
        roku,
        store,
        [
            focus("Live"),  # a look: on Live, remembered as item 3
            out,  # Left x2: out of the menu, before reaching Home
            focus("Live"),  # Right: back in
            focus("Live"),  # a look before scanning again
            out,  # Left x2, the remembered way to the start: out of the menu
            *[out] * 2,  # Left, and a second look: out
            focus("Live"),  # Right: back in, on the first item
            *[focus("Search")] * 3,  # Right, then twice no move: the end
            focus("Live"),  # Left: the start, on the way to a left menu
            *[out] * 3,  # Left, then twice no move: no left menu
        ],
        settings=NavigatorSettings(),
    )
    result = nav.goto("Home", select=False)
    assert not result.success
    assert result.message == "'Home' is not in the menus of StreamFlix: Live, Search"
    notes = " ".join(turn.note for turn in turns)
    assert "the focus left the menu after Left x2: Right to go back" in notes
    assert "the menu ended before 'Home': the menu may have changed, so scanning it again" in notes


def test_goto_presses_the_keys_together_then_checks_where_they_led(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    remember(store)
    roku.launch(STREAMFLIX)
    pressed: list[str] = []
    press = roku.press

    def record(key: str) -> None:
        pressed.append(key)
        press(key)

    roku.press = record  # type: ignore[method-assign]
    nav, model, turns = navigator(
        tv,
        roku,
        store,
        [
            focus("Home"),  # a look: item 1
            focus("Live"),  # Right x3, but one was dropped: item 3
            focus("Live"),  # a second look says the same
            focus("Search"),  # Right
        ],
        settings=NavigatorSettings(),
    )
    result = nav.goto("Search", select=False)
    assert result.success, result.message
    assert [turn.action for turn in turns] == [
        "look",
        "press Right x3",
        "look again",
        "press Right",
    ]
    assert "expected 'Search' but the focus is on 'Live': going on" in turns[2].note
    assert pressed == ["Right"] * 4
    assert len(model.calls) == 4  # the surprise was looked at twice


def test_goto_finds_the_start_when_the_focus_is_on_an_unknown_item(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    remember(store)
    roku.launch(STREAMFLIX)
    nav, _, _ = navigator(
        tv,
        roku,
        store,
        [
            focus("Holiday Specials"),  # not remembered
            focus("Search"),  # Left
            focus("Home"),  # Left x3
            focus("Home"),  # Left: no move
            focus("Home"),  # Left: no move again: the start
            focus("Movies"),  # Right
        ],
    )
    result = nav.goto("Movies", select=False)
    assert result.success, result.message


def test_goto_fails_when_select_does_not_open_the_item(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    remember(store)
    roku.launch(STREAMFLIX)
    nav, model, _ = navigator(tv, roku, store, [focus("Live"), *[focus("Live")] * 3])
    result = nav.goto("Live")
    assert not result.success
    assert result.message == "Select on 'Live' did not open it: the menu still has it focused"
    assert len(model.calls) == 4  # the screen changed, but Live kept the focus in three looks


def test_select_is_pressed_again_when_the_screen_does_not_change(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    remember(store)
    roku.launch(STREAMFLIX)
    nav, _, turns = navigator(tv, roku, store, [focus("Search")] * 3)
    roku.press = lambda key: None  # type: ignore[method-assign]  # the TV ignores every key
    result = nav.goto("Search")
    assert not result.success
    assert result.message == "Select on 'Search' did not change the screen"
    assert [turn.action for turn in turns] == ["look", "press Select", "press Select"]
    assert turns[1].note.endswith("the screen did not change: pressing Select again")


def test_goto_scans_an_app_it_does_not_know_yet(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    roku.launch(STREAMFLIX)
    nav, _, turns = navigator(
        tv,
        roku,
        store,
        [
            focus("Home"),  # a look: in the top menu
            focus("Home"),  # Left: no move
            focus("Home"),  # Left: the start
            focus("Movies"),  # Right
            focus("Movies"),  # Right: no move
            focus("Movies"),  # Right: the end
            focus("Home"),  # Left: the start, as just read
            *[focus("Home")] * 3,  # Left past the start, twice no move: no left menu
            focus("Movies"),  # Right
        ],
    )
    result = nav.goto("Movies", select=False)
    assert result.success, result.message
    assert turns[0].note == "StreamFlix has no remembered menus: scanning them first"
    assert store.get(STREAMFLIX) is not None


def test_goto_opens_the_home_page_for_the_menu_along_the_top(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    left = Menu("left", ("Search", "Home", "Categories"))
    store.save(AppMenus(STREAMFLIX, "StreamFlix", (Menu("top", TOP), left), home="Home"))
    roku.launch(STREAMFLIX)
    nav, _, turns = navigator(
        tv,
        roku,
        store,
        [
            focus("Action", "other"),  # a look: a page with no menu along the top
            *[focus("Action", "other")] * 2,  # Up, twice no move
            *[focus("Action", "other")] * 6,  # Back, then Up twice: twice over
            focus("Categories", "left"),  # Left: in the left menu
            focus("Home", "left"),  # Up: on Home
            focus("Featured", "other"),  # Select: Home no longer focused, so it opened
            focus("Movies"),  # a look: the home page, focus in the top menu
            focus("Live"),  # Right
        ],
    )
    ignore_back(roku)
    result = nav.goto("Live", select=False)
    assert result.success, result.message
    notes = " ".join(turn.note for turn in turns)
    assert "the menu along the top is on the 'Home' page: opening it" in notes
    assert "verified: Right moved to 'Live' as expected" in notes


def ignore_back(roku: RokuDevice) -> None:
    """Back does nothing (the simulator's Back would leave the app)."""
    press = roku.press

    def stay(key: str) -> None:
        if key != "Back":
            press(key)

    roku.press = stay  # type: ignore[method-assign]


def test_scan_opens_home_to_find_the_menu_along_the_top(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    other = focus("Action", "other")
    nav, _, turns = navigator(
        tv,
        roku,
        store,
        [
            other,  # after launching: a page with no menu along the top
            *[other] * 2,  # Up, twice no move
            *[other] * 6,  # Back, then Up twice: twice over
            focus("Categories", "left"),  # Left: in the left menu
            focus("Home", "left"),  # Up
            *[focus("Search", "left")] * 3,  # Up, then twice no move: the start
            focus("Home", "left"),  # Down
            *[focus("Categories", "left")] * 3,  # Down, then twice no move: the end
            focus("Home", "left"),  # Up: back on Home
            other,  # Select: Home no longer focused
            focus("Movies"),  # a look: on Home's page, in the top menu
            *[focus("Home")] * 3,  # Left, then twice no move: the start
            *[focus("Movies")] * 3,  # Right, then twice no move: the end
        ],
    )
    ignore_back(roku)
    result = nav.scan("StreamFlix")
    assert result.success, result.message
    saved = store.get(STREAMFLIX)
    assert saved is not None
    assert saved.menus == (
        Menu("top", ("Home", "Movies")),
        Menu("left", ("Search", "Home", "Categories")),
    )
    assert saved.home == "Home"
    notes = " ".join(turn.note for turn in turns)
    assert "no menu along the top here: opening 'Home' to look there" in notes


def test_scan_goes_into_a_menu_whose_page_mark_was_read_as_the_focus(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    home = focus("Home")  # the current page's mark, while the focus is on a show below
    nav, _, turns = navigator(
        tv,
        roku,
        store,
        [
            home,  # after launching
            *[home] * 2,  # Left, twice no move
            *[home] * 2,  # Right, twice no move: one item, not a menu...
            home,  # ...so Up: now the focus really is on Home
            *[focus("Search")] * 3,  # Left, then twice no move: the start
            focus("Home"),  # Right
            *[focus("Movies")] * 3,  # Right, then twice no move: the end
            focus("Search"),  # Left x2: the start, to look for a left menu
            *[focus("Search")] * 3,  # Left past the start, twice no move: no left menu
        ],
    )
    result = nav.scan("StreamFlix")
    assert result.success, result.message
    saved = store.get(STREAMFLIX)
    assert saved is not None
    assert saved.menus == (Menu("top", ("Search", "Home", "Movies")),)
    notes = " ".join(turn.note for turn in turns)
    assert "no move: that item may only mark the page you are on; pressing Up" in notes


def test_a_page_that_keeps_its_tab_marked_counts_as_opened_when_the_rest_changed(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    roku.launch(STREAMFLIX)
    # The opened page marks its tab, and the strip read takes that mark for the focus.
    nav, _, turns = navigator(tv, roku, store, [focus("Live")])
    nav._begin("select")
    nav._last = signature(Image.new("RGB", (1280, 720)))  # before: a black screen
    nav._select("Live", "top")
    assert turns[-1].note.startswith("verified: ")
    assert "of the screen outside the menu changed: 'Live' opened its page" in turns[-1].note


def test_a_key_the_tv_did_not_answer_is_sent_again(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    remember(store)
    roku.launch(STREAMFLIX)
    nav, _, _ = navigator(tv, roku, store, [focus("Movies"), focus("Live"), focus("Live")])
    press, failures = roku.press, [1]

    def flaky(key: str) -> None:
        if failures:
            failures.pop()
            raise DeviceError("cannot reach Roku: Server disconnected")
        press(key)

    roku.press = flaky  # type: ignore[method-assign]
    assert nav.goto("Live", select=False).success
    failures[:] = [1, 1]  # twice in a row: the walk stops with the TV's error
    result = nav.goto("Movies", select=False)
    assert not result.success
    assert result.message == "cannot reach Roku: Server disconnected"


def test_goto_without_an_open_app_needs_one(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    nav, _, _ = navigator(tv, roku, store, [])
    result = nav.goto("Live")
    assert not result.success
    assert result.message == "no app is open: name the app to go to"


# --- specs, the goal agent, chat, and the web API -------------------------------------------


def test_spec_steps_run_through_the_runner(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    spec = parse_spec(
        {"name": "go", "steps": [{"goto": "Live", "app": "StreamFlix", "select": False}]}
    )
    assert spec.needs_vision
    assert spec.steps[0].label() == "go to Live in StreamFlix"
    remember(store)
    roku.launch(STREAMFLIX)
    agent = VisionAgent(
        roku, SimulatorFrameSource(tv), ScriptedModel([focus("Live")]), settings=FAST
    )
    passed = Runner(roku, agent=agent, menus=store, sleep=lambda _: None).run(spec)
    assert passed.passed
    assert passed.steps[0].turns[0].note == "the focus is on 'Live', item 3"
    failed = Runner(roku, agent=agent, sleep=lambda _: None).run(spec)
    assert failed.steps[0].status is StepStatus.FAILED
    assert failed.steps[0].message == "this step needs a data folder to remember app menus in"


def test_a_launch_of_a_new_app_scans_its_menus_first(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    spec = parse_spec({"name": "open", "steps": [{"launch": "StreamFlix"}]})
    model = ScriptedModel([focus("A show", "other")] * 40)  # it has no menus
    agent = VisionAgent(roku, SimulatorFrameSource(tv), model, settings=FAST, sleep=lambda _: None)
    first = Runner(roku, agent=agent, menus=store, sleep=lambda _: None).run(spec)
    assert first.passed  # a scan that finds nothing does not fail the launch
    assert first.steps[0].message.startswith("opened StreamFlix, but scanning its menus failed")
    assert first.steps[0].turns
    active = roku.active_app()
    assert active is not None
    assert active.id == STREAMFLIX
    remembered = store.get(STREAMFLIX)
    assert remembered is not None
    assert remembered.menus == ()
    calls = len(model.calls)
    again = Runner(roku, agent=agent, menus=store, sleep=lambda _: None).run(spec)
    assert again.passed
    assert again.steps[0].message == ""
    assert len(model.calls) == calls  # remembered: no second scan


def test_a_launch_of_a_known_app_or_with_scanning_off_does_not_scan(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    spec = parse_spec({"name": "open", "steps": [{"launch": "StreamFlix"}]})
    model = ScriptedModel([])
    agent = VisionAgent(roku, SimulatorFrameSource(tv), model, settings=FAST, sleep=lambda _: None)
    off = Runner(roku, agent=agent, menus=store, sleep=lambda _: None, scan_new_apps=False)
    assert off.run(spec).passed
    remember(store)
    assert Runner(roku, agent=agent, menus=store, sleep=lambda _: None).run(spec).passed
    assert model.calls == []


def test_goal_agent_gets_the_remembered_menus_as_a_map(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    remember(store)
    model = ScriptedModel([{"observation": "x", "reasoning": "y", "action": "done"}])
    agent = VisionAgent(
        roku, SimulatorFrameSource(tv), model, settings=FAST, sleep=lambda _: None, menus=store
    )
    agent.achieve("play something live in StreamFlix")
    assert "Menus remembered from a scan" in model.calls[0].prompt
    assert "Home, Movies, Live, Search" in model.calls[0].prompt


def test_chat_proposes_scan_and_goto() -> None:
    goto = _validate_action({"goto": "Live Right Now", "app": "Tubi"}, reply="")
    assert goto == {"type": "goto", "item": "Live Right Now", "app": "Tubi"}
    assert _validate_action({"type": "scan", "app": "Tubi"}, reply="") == {
        "type": "scan",
        "app": "Tubi",
    }
    with pytest.raises(ValueError, match="goto"):
        _validate_action({"type": "goto"}, reply="")


def test_web_lists_scans_and_forgets_menus(
    tmp_path: Path, tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    replies: list[Any] = [focus("Live")]
    state = WebState(
        device=roku,
        device_label="sim",
        screen=SimulatorFrameSource(tv),
        specs_dir=tmp_path,
        model_factory=lambda: ScriptedModel(replies),
        agent_settings=FAST,
        sleep=lambda _: None,
        menus=store,
    )
    client = TestClient(create_app(state))
    assert client.get("/api/menus").json() == []
    remember(store)
    assert client.get("/api/menus").json()[0]["menus"][0]["items"] == list(TOP)
    roku.launch(STREAMFLIX)
    started = client.post("/api/menus/goto", json={"item": "Live", "select": False})
    assert started.status_code == 200
    state.jobs.wait()
    assert state.jobs.current is not None
    assert state.jobs.current.status == "passed"
    assert client.delete(f"/api/menus/{STREAMFLIX}").json() == {"ok": True}
    assert client.delete(f"/api/menus/{STREAMFLIX}").status_code == 404


def test_web_launch_of_a_new_app_runs_a_scan_job(
    tmp_path: Path, tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    state = WebState(
        device=roku,
        device_label="sim",
        screen=SimulatorFrameSource(tv),
        specs_dir=tmp_path,
        model_factory=lambda: ScriptedModel([focus("A show", "other")] * 40),
        agent_settings=FAST,
        sleep=lambda _: None,
        menus=store,
    )
    client = TestClient(create_app(state))
    reply = client.post("/api/launch", json={"app": "StreamFlix"}).json()
    assert reply["scanning"] is True
    assert reply["job"]["title"] == "Open StreamFlix"
    state.jobs.wait()
    assert state.jobs.current is not None
    assert state.jobs.current.status == "passed"
    assert store.get(STREAMFLIX) is not None
    assert "job" not in client.post("/api/launch", json={"app": "StreamFlix"}).json()


def test_a_resumed_video_is_left_with_back(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    remember(store)
    roku.launch(STREAMFLIX)
    nothing = {"seen": "a movie is playing", "where": "none", "item": ""}
    nav, _, turns = navigator(tv, roku, store, [nothing, nothing, focus("Live")])
    result = nav.goto("Live", select=False)
    assert result.success, result.message
    notes = [turn.note for turn in turns]
    assert notes[:2] == [
        "nothing has the focus yet: waiting for it to load",
        "nothing has the focus: a video may be playing, so pressing Back",
    ]
    assert turns[2].action == "launch StreamFlix"
    assert notes[2] == "Back left StreamFlix: opening it again; the focus is on 'Live', item 3"


def strip_reply(items: list[str], focused: int) -> dict[str, Any]:
    marked = [{"item": items[focused], "look": "yellow"}] if focused >= 0 else []
    return {"items": items, "marked": marked, "different": "yellow", "focused": focused}


def test_a_strip_is_read_in_one_call(tv: SimulatedTV, roku: RokuDevice, store: MenuStore) -> None:
    menu = ["Movies", "Live", "Search"]
    model = ScriptedModel([strip_reply(menu, 1), strip_reply(menu, -1)])
    agent = VisionAgent(roku, SimulatorFrameSource(tv), model, settings=FAST)
    nav = MenuNavigator(agent, store)
    live = nav._read("look", side="top")
    assert (live.where, live.item) == ("top", "Live")
    gone = nav._read("look", side="top")
    assert (gone.where, gone.item) == ("other", "")
    assert [len(call.images) for call in model.calls] == [1, 1]
    assert "marked" in model.calls[0].json_schema["required"]  # type: ignore[index]


def walk(tv: SimulatedTV, roku: RokuDevice, store: MenuStore, replies: list[Any]) -> list[str]:
    nav, _, _ = navigator(tv, roku, store, replies)
    nav._begin("walk")
    items, _ = nav._walk_all("top", Focus(where="top", item="Home"))
    return items


def test_a_wrap_counts_when_the_next_item_follows_again(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    replies = [focus("Movies"), focus("Live"), focus("Home"), focus("Home"), focus("Movies")]
    assert walk(tv, roku, store, replies) == ["Home", "Movies", "Live"]


def test_a_stray_read_after_no_move_is_looked_at_again(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    # At the end: Right does nothing, then one look misreads the last item as a new one.
    replies = [focus("Movies"), focus("Movies"), focus("Live"), focus("Movies")]
    assert walk(tv, roku, store, replies) == ["Home", "Movies"]


def test_a_misread_first_item_is_not_a_wrap(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    replies = [
        focus("Kids"),
        focus("Home"),  # "Home" again...
        focus("Home"),  # ...on a second look too
        focus("Categories"),  # but next is not Kids: the first item was not Home
        *[focus("Categories")] * 2,  # the end
    ]
    assert walk(tv, roku, store, replies) == [
        "(item 1, not read)",
        "Kids",
        "Home",
        "Categories",
    ]


def test_no_highlight_is_looked_at_twice_before_it_ends_the_menu(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    nothing = focus("", "other")
    replies = [
        focus("Movies"),
        nothing,  # Right: nothing highlighted?
        focus("Live"),  # a second look: Live
        nothing,  # Right: nothing...
        nothing,  # ...on a second look either: the end
        focus("Live"),  # Left: back in the menu
    ]
    nav, _, _ = navigator(tv, roku, store, replies)
    nav._begin("walk")
    items, last = nav._walk_all("top", Focus(where="top", item="Home"))
    assert items == ["Home", "Movies", "Live"]
    assert (last.where, last.item) == ("top", "Live")  # where the focus is now, back in


def test_a_page_still_loading_after_select_is_looked_at_again(
    tv: SimulatedTV, roku: RokuDevice, store: MenuStore
) -> None:
    remember(store)
    nav, _, turns = navigator(
        tv,
        roku,
        store,
        [
            focus("Home", "other"),  # the home screen after launching... the simulator's app
            focus("Live"),  # Up: in the menu, on Live
            focus("Live"),  # Select: the menu still has Live focused while it loads
            focus("Live Now", "other"),  # a look later: open
        ],
    )
    result = nav.goto("Live", "StreamFlix")
    assert result.success, result.message
    assert [turn.action for turn in turns][-2:] == ["press Select", "look"]
    assert turns[-2].note.endswith("still has it focused: looking again once it has loaded")
    assert turns[-1].note.startswith("verified: the screen changed")
