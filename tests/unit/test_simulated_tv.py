import pytest

from tvpilot.devices.simulator import Screen, SimulatedTV
from tvpilot.devices.simulator.tv import MAX_VOLUME


def press(tv: SimulatedTV, *keys: str) -> None:
    for key in keys:
        tv.press(key)


def test_starts_on_home(tv: SimulatedTV) -> None:
    assert tv.screen is Screen.HOME
    assert tv.describe() == (
        "Home screen. Tiles: StreamFlix, TubeView, MusicBox, NewsNow, Settings. "
        "Focused: StreamFlix."
    )


@pytest.mark.parametrize(
    ("keys", "focus"),
    [
        (["Left"], 0),
        (["Right", "Right"], 2),
        (["Right", "Right", "Right"], 2),  # stops at the end of the row
        (["Down"], 3),
        (["Right", "Right", "Down"], 4),  # shorter last row: lands on its last tile
        (["Down", "Down"], 3),
        (["Down", "Up"], 0),
        (["Down", "Right", "Right"], 4),
    ],
)
def test_home_grid_navigation(tv: SimulatedTV, keys: list[str], focus: int) -> None:
    press(tv, *keys)
    assert tv.focus == focus


def test_select_tile_launches_app_and_back_returns_to_it(tv: SimulatedTV) -> None:
    press(tv, "Right", "Select")
    assert tv.screen is Screen.APP
    assert tv.active_app is not None
    assert tv.active_app.name == "TubeView"
    press(tv, "Play")
    assert tv.describe() == "App TubeView is open (playing)."
    press(tv, "Back")
    assert tv.snapshot()["screen"] == "home"
    assert tv.focus == 1
    assert tv.active_app is None


def test_settings_navigation_records_selection(tv: SimulatedTV) -> None:
    press(tv, "Down", "Right", "Select")  # Settings tile
    assert tv.screen is Screen.SETTINGS
    press(tv, "Down", "Select", "Select", "Down", "Select")  # Display > Picture mode > Vivid
    assert tv.selections == {"Picture mode": "Vivid"}
    assert tv.describe() == (
        "Settings > Display > Picture mode. Items: Standard, Vivid, Movie. "
        "Focused: Vivid. Current: Vivid."
    )


def test_settings_back_walks_up_then_home(tv: SimulatedTV) -> None:
    press(tv, "Down", "Right", "Select", "Down", "Down", "Right")  # Settings > Audio
    assert tv.snapshot()["menu"] == ["Settings", "Audio"]
    press(tv, "Left")
    assert tv.current_menu.label == "Settings"
    assert tv.focus == 2  # back on Audio
    press(tv, "Back")
    assert tv.screen is Screen.HOME
    assert tv.focus == 4  # Settings tile


def test_settings_focus_is_clamped(tv: SimulatedTV) -> None:
    press(tv, "Down", "Right", "Select", "Up")
    assert tv.focus == 0
    press(tv, *["Down"] * 10)
    assert tv.focus == 3


def test_right_on_leaf_does_not_select(tv: SimulatedTV) -> None:
    press(tv, "Down", "Right", "Select", "Select", "Right")  # Network > About
    assert tv.selections == {}


def test_home_key_resets_from_anywhere(tv: SimulatedTV) -> None:
    tv.launch("1004")
    press(tv, "Home")
    assert tv.screen is Screen.HOME
    assert tv.active_app is None


def test_launch_unknown_app(tv: SimulatedTV) -> None:
    with pytest.raises(KeyError):
        tv.launch("nope")


def test_power_off_ignores_keys_until_power_on(tv: SimulatedTV) -> None:
    press(tv, "PowerOff", "Right")
    assert tv.describe() == "The TV is off."
    assert tv.focus == 0
    press(tv, "PowerOn", "Right")
    assert tv.focus == 1


def test_volume_is_clamped(tv: SimulatedTV) -> None:
    press(tv, *["VolumeUp"] * (MAX_VOLUME + 5))
    assert tv.volume == MAX_VOLUME
    press(tv, *["VolumeDown"] * (MAX_VOLUME + 5))
    assert tv.volume == 0
    press(tv, "Mute")
    assert tv.muted


def test_text_input_and_inputs(tv: SimulatedTV) -> None:
    press(tv, "Lit_h", "Lit_i", "Lit_x", "Backspace", "InputHDMI2")
    assert tv.typed_text == "hi"
    assert tv.input_source == "HDMI2"


def test_key_log_and_reset(tv: SimulatedTV) -> None:
    press(tv, "ok", "back")
    assert tv.key_log == ["Select", "Back"]
    tv.reset()
    assert tv.key_log == []
    assert tv.screen is Screen.HOME
