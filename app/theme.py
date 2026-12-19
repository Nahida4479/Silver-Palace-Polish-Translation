import sys
from functools import lru_cache
from pathlib import Path

from PIL import Image

TOP = (46, 4, 10)
BOTTOM = (10, 2, 4)
GLOW = (196, 18, 44)
BUTTON = "#a3122a"
BUTTON_HOVER = "#d41f3c"
BUTTON_BORDER = "#ff5c77"
TEXT = "#ffe9ec"
ACCENT = "#ff8fa3"
LOG_BG = "#1c0509"
LOG_BORDER = "#7a1222"


def asset(name):
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / "assets" / name


@lru_cache(maxsize=1)
def character():
    path = asset("red_rose.webp")
    return Image.open(path).convert("RGBA") if path.exists() else None


def color_at(y, height):
    t = min(max(y / max(height, 1), 0), 1)
    rgb = tuple(round(a + (b - a) * t) for a, b in zip(TOP, BOTTOM))
    return "#%02x%02x%02x" % rgb


def background(width, height):
    mask = Image.linear_gradient("L").resize((width, height))
    image = Image.composite(Image.new("RGB", (width, height), BOTTOM), Image.new("RGB", (width, height), TOP), mask)
    size = int(max(width, height) * 1.1)
    glow = Image.radial_gradient("L").resize((size, size)).point(lambda v: max(0, 200 - v))
    layer = Image.new("RGB", (width, height), GLOW)
    glow_mask = Image.new("L", (width, height), 0)
    glow_mask.paste(glow, (width - size // 2 - width // 5, height - size // 2 - height // 6))
    image = Image.composite(layer, image, glow_mask)
    art = character()
    if art:
        scale = height * 0.98 / art.height
        art = art.resize((int(art.width * scale), int(art.height * scale)), Image.LANCZOS)
        image.paste(art, (width - art.width + art.width // 6, height - art.height), art)
    shade = Image.linear_gradient("L").rotate(90).point(lambda v: int(((255 - v) / 255) ** 0.6 * 235)).resize((int(width * 0.72), height))
    image.paste(Image.new("RGB", shade.size, BOTTOM), (0, 0), shade)
    return image


def rounded(x1, y1, x2, y2, r):
    """Punkty zaokrąglonego prostokąta dla Canvas.create_polygon(smooth=True)."""
    return [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
            x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
