"""Print a photo or picture as dither, halftone, or plain black and white."""
import math

from PIL import Image, ImageChops, ImageDraw, ImageOps

import uploads
from .common import new_job, feed_and_cut, PAPER_DOTS

MAX_HEIGHT = 3200          # dots (~40 cm); taller images are scaled down

MODES = [
    ("floyd", "Dither: smooth (Floyd–Steinberg)"),
    ("atkinson", "Dither: crisp (Atkinson)"),
    ("ordered", "Pattern: crosshatch grid (ordered)"),
    ("halftone", "Halftone: newspaper dots"),
    ("threshold", "Black & white only"),
]

META = {
    "name": "Image", "icon": "🖼️",
    "description": "Print a photo or picture. Sliders update the preview as you move them.",
    "live_preview": True,       # the preset page re-renders on every change
    "schedulable": False,       # an uploaded image, not something to repeat
    "params": [
        {"key": "image", "label": "Image", "type": "image", "required": True},
        {"key": "mode", "label": "Style", "type": "select",
         "options": MODES, "default": "floyd"},
        {"key": "brightness", "label": "Brightness", "type": "range",
         "min": -100, "max": 100, "step": 5, "default": 0},
        {"key": "contrast", "label": "Contrast", "type": "range",
         "min": -100, "max": 100, "step": 5, "default": 0},
        {"key": "size", "label": "Dot size", "type": "range",
         "min": 1, "max": 8, "step": 1, "default": 1,
         "hint": "Bigger = chunkier dots. Larger dots often print cleaner on thermal paper."},
        {"key": "width", "label": "Width", "type": "range",
         "min": 25, "max": 100, "step": 5, "default": 100, "unit": "%"},
        {"key": "rotate", "label": "Turn wide images sideways to fill the paper",
         "type": "bool", "default": True},
    ],
}

# 8x8 Bayer matrix, used by the ordered pattern
_BAYER = [
    [0, 32, 8, 40, 2, 34, 10, 42], [48, 16, 56, 24, 50, 18, 58, 26],
    [12, 44, 4, 36, 14, 46, 6, 38], [60, 28, 52, 20, 62, 30, 54, 22],
    [3, 35, 11, 43, 1, 33, 9, 41], [51, 19, 59, 27, 49, 17, 57, 25],
    [15, 47, 7, 39, 13, 45, 5, 37], [63, 31, 55, 23, 61, 29, 53, 21],
]


def _radius_table(steps=256):
    """Dot radius (as a fraction of the cell) that inks exactly `dark` of a
    square cell, for dark = 0..1. Accounts for dots spilling past the cell
    edge, so 50% gray really prints about 50% black."""
    def coverage(r):                       # area of circle ∩ unit square, centered
        n, a, total = 200, 0.5, 0.0
        for k in range(n):
            x = -a + (k + 0.5) / n
            if abs(x) < r:
                total += min(2 * math.sqrt(r * r - x * x), 1.0) / n
        return total
    rs = [i * 0.7072 / 400 for i in range(401)]
    cov = [coverage(r) for r in rs]
    table, j = [], 0
    for i in range(steps):
        target = i / (steps - 1)
        while j < 400 and cov[j] < target:
            j += 1
        table.append(rs[j])
    return table


_RADIUS = _radius_table()


# ---------- tone ----------
def _tone(img, brightness, contrast):
    """Stretch levels, then apply brightness and contrast (each -100..100)."""
    img = ImageOps.autocontrast(img, cutoff=0.5)
    factor = 2 ** (contrast / 50)              # 0.25x .. 4x
    shift = brightness * 1.28                  # about ±128 levels
    lut = [max(0, min(255, round((v - 128) * factor + 128 + shift))) for v in range(256)]
    return img.point(lut)


# ---------- dithering ----------
def _floyd(img):
    return img.convert("1", dither=Image.Dither.FLOYDSTEINBERG)


def _threshold(img):
    return img.point(lambda v: 255 if v >= 128 else 0).convert("1", dither=Image.Dither.NONE)


def _atkinson(img):
    """Atkinson dither: spreads only 3/4 of the error, so highlights and
    shadows stay clean (the classic early-Mac look)."""
    w, h = img.size
    px = list(img.getdata())
    out = bytearray(w * h)
    for y in range(h):
        row = y * w
        last_row, last2 = y + 1 >= h, y + 2 >= h
        for x in range(w):
            i = row + x
            old = px[i]
            if old >= 128:
                out[i] = 255
                err = (old - 255) >> 3
            else:
                err = old >> 3
            if err:
                if x + 1 < w:
                    px[i + 1] += err
                    if x + 2 < w:
                        px[i + 2] += err
                if not last_row:
                    j = i + w
                    if x:
                        px[j - 1] += err
                    px[j] += err
                    if x + 1 < w:
                        px[j + 1] += err
                    if not last2:
                        px[j + w] += err
    return Image.frombytes("L", (w, h), bytes(out)).convert("1", dither=Image.Dither.NONE)


def _ordered(img):
    w, h = img.size
    tile = Image.new("L", (8, 8))
    tile.putdata([round((v + 0.5) * 4) for row in _BAYER for v in row])
    thresholds = Image.new("L", (w, h))
    for ty in range(0, h, 8):
        for tx in range(0, w, 8):
            thresholds.paste(tile, (tx, ty))
    # white where pixel > threshold
    diff = ImageChops.subtract(img, thresholds, scale=1, offset=128)
    return diff.point(lambda v: 255 if v > 128 else 0).convert("1", dither=Image.Dither.NONE)


def _halftone(img, size):
    """Round dots on a 45° grid. Dot area follows how dark each cell is."""
    cell = 3 + 2 * size                         # 5 .. 19 dots per cell
    ss = 2                                      # supersample for round dots
    w, h = img.size
    rot = img.rotate(45, expand=True, fillcolor=255, resample=Image.BILINEAR)
    rw, rh = rot.size
    cols, rows = math.ceil(rw / cell), math.ceil(rh / cell)
    means = rot.resize((cols, rows), Image.BOX).load()
    canvas = Image.new("L", (rw * ss, rh * ss), 255)
    draw = ImageDraw.Draw(canvas)
    unit = cell * ss
    for r in range(rows):
        cy = (r + 0.5) * unit
        for c in range(cols):
            dark = 255 - means[c, r]
            if dark < 5:
                continue
            rad = unit * _RADIUS[dark]
            cx = (c + 0.5) * unit
            draw.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=0)
    back = canvas.rotate(-45, expand=True, fillcolor=255, resample=Image.BILINEAR)
    bw, bh = back.size
    left, top = (bw - w * ss) // 2, (bh - h * ss) // 2
    back = back.crop((left, top, left + w * ss, top + h * ss)).resize((w, h), Image.BOX)
    return back.point(lambda v: 255 if v >= 128 else 0).convert("1", dither=Image.Dither.NONE)


# ---------- pipeline ----------
def render(values):
    """Uploaded image + settings -> 1-bit image ready for the printer."""
    img = uploads.load(values["image"])
    if values.get("rotate", True) and img.width > img.height * 1.25:
        img = img.rotate(90, expand=True)

    width = max(64, round(PAPER_DOTS * values.get("width", 100) / 100) // 8 * 8)
    height = max(1, round(img.height * width / img.width))
    if height > MAX_HEIGHT:                     # keep very tall images to ~40 cm
        width = max(64, round(width * MAX_HEIGHT / height) // 8 * 8)
        height = max(1, round(img.height * width / img.width))
    img = img.resize((width, height), Image.LANCZOS)
    img = _tone(img, values.get("brightness", 0), values.get("contrast", 0))

    mode, size = values.get("mode", "floyd"), max(1, int(values.get("size", 1)))
    if mode == "halftone":
        return _halftone(img, size)

    # Other styles: work at 1/size resolution, then enlarge with hard edges
    small = img.resize((max(1, width // size), max(1, height // size)), Image.BOX) \
        if size > 1 else img
    fn = {"atkinson": _atkinson, "ordered": _ordered, "threshold": _threshold}.get(mode, _floyd)
    out = fn(small)
    if size > 1:
        out = out.resize((width, height), Image.NEAREST)
    return out


def build(values):
    p = new_job()
    p.image(render(values), center=True)
    feed_and_cut(p, 2)
    return p.output
