from PIL import Image

from tvpilot.devices.simulator import SimulatedTV
from tvpilot.devices.simulator.render import FOCUS, HEIGHT, WIDTH, render


def pixel(image: Image.Image, xy: tuple[int, int]) -> tuple[int, ...]:
    value = image.getpixel(xy)
    assert isinstance(value, tuple)
    return value


def test_every_screen_renders_at_full_size(tv: SimulatedTV) -> None:
    screens = [render(tv.view())]
    for key in ("Down", "Right", "Select", "Down", "Select"):
        tv.press(key)
    screens.append(render(tv.view()))
    tv.launch("1001")
    tv.press("Play")
    tv.press("Mute")
    tv.press("Lit_a")
    screens.append(render(tv.view()))
    for image in screens:
        assert image.size == (WIDTH, HEIGHT)
        assert image.mode == "RGB"


def test_rendering_is_deterministic(tv: SimulatedTV) -> None:
    assert render(tv.view()).tobytes() == render(tv.view()).tobytes()


def test_focus_is_visible(tv: SimulatedTV) -> None:
    # The focus ring sits just outside the focused tile's top-left area.
    ring_point = (225, 135)  # above the first tile's top edge, inside the 8px ring
    assert pixel(render(tv.view()), ring_point) == FOCUS
    tv.press("Right")
    assert pixel(render(tv.view()), ring_point) != FOCUS


def test_screen_changes_with_state(tv: SimulatedTV) -> None:
    before = render(tv.view()).tobytes()
    tv.press("Down")
    assert render(tv.view()).tobytes() != before


def test_power_off_is_black(tv: SimulatedTV) -> None:
    tv.press("PowerOff")
    image = render(tv.view())
    assert image.getextrema() == ((0, 0), (0, 0), (0, 0))


def test_loading_screen_shows_progress() -> None:
    now = [0.0]
    tv = SimulatedTV(load_time=2.0, clock=lambda: now[0])
    tv.launch("1002")
    start = render(tv.view())
    now[0] = 1.5
    later = render(tv.view())
    now[0] = 3.0
    loaded = render(tv.view())
    assert start.tobytes() != later.tobytes()  # the progress bar moved
    assert later.tobytes() != loaded.tobytes()
