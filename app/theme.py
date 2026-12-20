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
ON = "#1d7a45"
ON_HOVER = "#26a05a"
ON_BORDER = "#6ee7a0"
TOAST_BG = "#1c0509"
TOAST_BORDER = "#ff5c77"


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
    return [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
            x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]


def portrait(name):
    """Render a circular avatar for the character selector, leaving the source intact."""
    from PIL import ImageDraw

    def candidates(stem):
        folders = []
        if getattr(sys, "frozen", False):
            folder = Path(sys.executable).parent
            folders.append(folder)
            if folder.name in ("linux", "windows") and folder.parent.name == "dist":
                folders.append(folder.parent.parent / "app" / "assets")
        folders.append(asset(stem).parent)
        for folder in folders:
            for suffix in (".png", ".webp", ".jpg", ".jpeg"):
                path = folder / (stem + suffix)
                if path.is_file():
                    yield path

    duplicates = set()
    if name == "Munin":
        for candidate in candidates("hugin"):
            try:
                duplicates.add(candidate.read_bytes())
            except OSError:
                continue
    for path in candidates(name.lower()):
        try:
            if duplicates and path.read_bytes() in duplicates:
                continue
            with Image.open(path) as original:
                image = original.convert("RGBA")
            break
        except (OSError, ValueError, Image.DecompressionBombError):
            continue
    else:
        # Keep the selector usable when a portrait is absent or duplicated.
        from PIL import ImageFont
        badge = Image.new("RGBA", (208, 208))
        draw = ImageDraw.Draw(badge)
        draw.ellipse((0, 0, 207, 207), fill="#382442", outline=ACCENT, width=5)
        draw.text((104, 104), name[0], fill=TEXT, anchor="mm", font=ImageFont.load_default(size=118))
        return badge.resize((52, 52), Image.Resampling.LANCZOS)

    # Face centre and crop width relative to the original character artwork.
    cx, cy, scale = {
        "Hugin": (0.434, 0.374, 0.338),
        "Munin": (0.49, 0.373, 0.49),
    }[name]
    side = min(image.size) * scale
    x = image.width * cx - side / 2
    y = image.height * cy - side / 2
    face = image.crop((x, y, x + side, y + side))

    # Supersample the outline so the circle remains smooth on the 58 px button.
    size = 208
    bounds = (0, 0, size - 1, size - 1)
    avatar = Image.new("RGBA", (size, size), TOAST_BG)
    avatar.alpha_composite(face.resize(avatar.size, Image.Resampling.LANCZOS))
    ImageDraw.Draw(avatar).ellipse(bounds, outline=ACCENT, width=5)
    mask = Image.new("L", avatar.size)
    ImageDraw.Draw(mask).ellipse(bounds, fill=255)
    avatar.putalpha(mask)
    return avatar.resize((52, 52), Image.Resampling.LANCZOS)
