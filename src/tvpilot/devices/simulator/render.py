"""Draw a :class:`View` of the simulated TV as a 1280x720 image.

The look is intentionally plain but TV-like: focus is shown only visually (a highlight), so a
vision model has to read the screen the same way it would on real hardware.
"""

from functools import cache

from PIL import Image, ImageDraw, ImageFont

from tvpilot.devices.simulator.tv import SETTINGS_TILE, Screen, View

WIDTH, HEIGHT = 1280, 720
MARGIN = 90

BACKGROUND = (18, 20, 28)
PANEL = (36, 40, 54)
TEXT = (236, 239, 245)
MUTED = (150, 156, 172)
FOCUS = (255, 255, 255)
ACCENT = (108, 84, 230)
SETTINGS_COLOR = (92, 96, 112)
APP_COLORS = ((192, 48, 64), (214, 82, 36), (36, 150, 104), (40, 108, 196), (150, 64, 170))

GRID_COLUMNS = 3
TILE_W, TILE_H, TILE_GAP = 340, 190, 40
ROW_H = 72

RGB = tuple[int, int, int]


@cache
def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    return ImageFont.load_default(size=size)


def tile_color(index: int, label: str) -> RGB:
    return SETTINGS_COLOR if label == SETTINGS_TILE else APP_COLORS[index % len(APP_COLORS)]


def render(view: View) -> Image.Image:
    if not view.power_on:
        return Image.new("RGB", (WIDTH, HEIGHT), (0, 0, 0))
    if view.error is not None:
        return _error_screen(view.error)
    image = Image.new("RGB", (WIDTH, HEIGHT), BACKGROUND)
    draw = ImageDraw.Draw(image)
    if view.screen is Screen.HOME:
        _draw_home(draw, view)
    elif view.screen is Screen.SETTINGS:
        _draw_settings(draw, view)
    else:
        _draw_app(draw, view)
    if view.typed_text:
        _draw_search_bar(draw, view.typed_text)
    if view.muted:
        _draw_badge(draw, "Muted")
    return image


def _error_screen(message: str) -> Image.Image:
    """A crash screen with corrupted blocks, like a decoder or GPU failure. Always the same."""
    image = Image.new("RGB", (WIDTH, HEIGHT), (20, 30, 120))
    draw = ImageDraw.Draw(image)
    for n in range(48):  # a fixed pattern of "macroblocks"
        x = (n * 211) % (WIDTH - 120)
        y = (n * 137) % (HEIGHT - 80)
        color = ((n * 67) % 256, (n * 29) % 256, (n * 151) % 256)
        draw.rectangle((x, y, x + 64 + (n % 3) * 32, y + 32 + (n % 2) * 32), fill=color)
    draw.rectangle((140, 250, WIDTH - 140, 470), fill=(10, 14, 60))
    _centered_text(draw, (140, 260, WIDTH - 140, 340), "System error", 52, TEXT)
    _centered_text(draw, (140, 350, WIDTH - 140, 400), message[:60], 26, MUTED)
    _centered_text(draw, (140, 410, WIDTH - 140, 450), "Press Home to restart", 22, MUTED)
    return image


def _centered_text(
    draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], text: str, size: int, fill: RGB
) -> None:
    left, top, right, bottom = box
    draw.text(
        ((left + right) / 2, (top + bottom) / 2), text, font=_font(size), fill=fill, anchor="mm"
    )


def _draw_home(draw: ImageDraw.ImageDraw, view: View) -> None:
    draw.text((MARGIN, 40), "Home", font=_font(44), fill=TEXT)
    grid_width = GRID_COLUMNS * TILE_W + (GRID_COLUMNS - 1) * TILE_GAP
    left0 = (WIDTH - grid_width) // 2
    for index, label in enumerate(view.tiles):
        row, column = divmod(index, GRID_COLUMNS)
        left = left0 + column * (TILE_W + TILE_GAP)
        top = 140 + row * (TILE_H + TILE_GAP)
        box = (left, top, left + TILE_W, top + TILE_H)
        if index == view.focus:
            draw.rounded_rectangle(
                (left - 10, top - 10, left + TILE_W + 10, top + TILE_H + 10),
                radius=22,
                outline=FOCUS,
                width=8,
            )
        draw.rounded_rectangle(box, radius=16, fill=tile_color(index, label))
        _centered_text(draw, box, label, 34, TEXT)
    draw.text((MARGIN, HEIGHT - 60), "Arrows: move   OK: open", font=_font(22), fill=MUTED)


def _draw_settings(draw: ImageDraw.ImageDraw, view: View) -> None:
    draw.text((MARGIN, 40), " > ".join(view.menu_trail), font=_font(40), fill=TEXT)
    panel = (MARGIN - 20, 120, 720, 120 + 20 + ROW_H * max(len(view.menu_items), 1))
    draw.rounded_rectangle(panel, radius=14, fill=PANEL)
    for index, (label, has_submenu) in enumerate(view.menu_items):
        top = 130 + index * ROW_H
        row = (MARGIN - 10, top, 710, top + ROW_H - 8)
        if index == view.focus:
            draw.rounded_rectangle(row, radius=10, fill=ACCENT)
        y = (row[1] + row[3]) / 2
        draw.text((MARGIN + 16, y), label, font=_font(30), fill=TEXT, anchor="lm")
        if has_submenu:
            draw.text((row[2] - 24, y), ">", font=_font(30), fill=TEXT, anchor="rm")
        elif label == view.menu_current:
            draw.ellipse((row[2] - 44, y - 10, row[2] - 24, y + 10), fill=TEXT)
    if view.menu_current:
        draw.text((780, 140), "Current", font=_font(26), fill=MUTED)
        draw.text((780, 180), view.menu_current, font=_font(40), fill=TEXT)
    draw.text((MARGIN, HEIGHT - 60), "OK: select   Back: up one level", font=_font(22), fill=MUTED)


def _draw_app(draw: ImageDraw.ImageDraw, view: View) -> None:
    index = view.tiles.index(view.app_name) if view.app_name in view.tiles else 0
    if view.loading is not None:
        _draw_loading(draw, view.app_name or "", view.loading)
        return
    draw.rectangle((0, 0, WIDTH, HEIGHT), fill=tile_color(index, view.app_name or ""))
    _centered_text(draw, (0, 0, WIDTH, HEIGHT - 80), view.app_name or "", 84, TEXT)
    cx, cy = WIDTH // 2 - 70, HEIGHT // 2 + 80
    if view.playing:
        draw.polygon([(cx, cy - 22), (cx, cy + 22), (cx + 38, cy)], fill=TEXT)
        status = "Playing"
    else:
        draw.rectangle((cx, cy - 22, cx + 12, cy + 22), fill=TEXT)
        draw.rectangle((cx + 24, cy - 22, cx + 36, cy + 22), fill=TEXT)
        status = "Paused"
    draw.text((cx + 56, cy), status, font=_font(36), fill=TEXT, anchor="lm")
    draw.text((MARGIN, HEIGHT - 60), "Play: play/pause   Back: home", font=_font(22), fill=TEXT)


def _draw_loading(draw: ImageDraw.ImageDraw, app_name: str, progress: float) -> None:
    _centered_text(draw, (0, 0, WIDTH, HEIGHT - 120), app_name, 64, TEXT)
    _centered_text(draw, (0, HEIGHT // 2 - 10, WIDTH, HEIGHT // 2 + 40), "Loading…", 30, MUTED)
    bar = (WIDTH // 2 - 240, HEIGHT // 2 + 70, WIDTH // 2 + 240, HEIGHT // 2 + 82)
    draw.rounded_rectangle(bar, radius=6, fill=PANEL)
    filled = bar[0] + round((bar[2] - bar[0]) * max(0.0, min(progress, 1.0)))
    if filled > bar[0]:
        draw.rounded_rectangle((bar[0], bar[1], filled, bar[3]), radius=6, fill=ACCENT)


def _draw_search_bar(draw: ImageDraw.ImageDraw, text: str) -> None:
    box = (MARGIN, HEIGHT - 130, WIDTH - MARGIN, HEIGHT - 80)
    draw.rounded_rectangle(box, radius=10, fill=PANEL)
    draw.text(
        (box[0] + 16, (box[1] + box[3]) / 2),
        f"Search: {text}",
        font=_font(26),
        fill=TEXT,
        anchor="lm",
    )


def _draw_badge(draw: ImageDraw.ImageDraw, text: str) -> None:
    box = (WIDTH - 200, 36, WIDTH - 50, 86)
    draw.rounded_rectangle(box, radius=10, fill=PANEL)
    _centered_text(draw, box, text, 26, TEXT)
