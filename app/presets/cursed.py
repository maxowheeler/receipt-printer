"""Haunted-machine text: render as an image, then corrupt it."""
import random
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageOps
from .common import new_job, feed_and_cut, PAPER_DOTS

MARGIN = 24
FONT_SIZE = 56
CORRUPTION = 0.5     # fixed for now; future dial
FONT_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
]

META = {"name": "Cursed Text", "icon": "👹",
        "description": "Your message, printed by a haunted machine. Use | for a new line.",
        "params": [
            {"key": "message", "label": "Message", "type": "text",
             "required": True, "maxlen": 300},
        ]}


def _font():
    for path in FONT_PATHS:
        try:
            return ImageFont.truetype(path, FONT_SIZE)
        except OSError:
            pass
    return ImageFont.load_default(size=FONT_SIZE)


def _wrap(text, font, max_w):
    lines = []
    for para in text.split("|"):
        cur = ""
        for w in para.split():
            trial = (cur + " " + w).strip()
            if font.getlength(trial) <= max_w or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = w
        lines.append(cur)
    return lines


def _render(text, font, c):
    lines = _wrap(text, font, PAPER_DOTS - 2 * MARGIN)
    asc, desc = font.getmetrics()
    line_h = asc + desc + 8
    img = Image.new("L", (PAPER_DOTS, line_h * len(lines) + 2 * MARGIN), 255)
    d = ImageDraw.Draw(img)
    y = MARGIN
    for line in lines:
        x = (PAPER_DOTS - font.getlength(line)) / 2
        for ch in line:
            d.text((x + random.gauss(0, 2 * c), y + random.gauss(0, 4 * c)),
                   ch, font=font, fill=0)
            x += font.getlength(ch)
        y += line_h
    return img


def _corrupt(img, c):
    w, h = img.size
    out = img.copy()
    # ghost copy
    gx, gy = random.randint(-14, 14), random.randint(-8, 8)
    src, px = img.load(), out.load()
    for y in range(h):
        for x in range(w):
            sx, sy = x - gx, y - gy
            if (0 <= sx < w and 0 <= sy < h and src[sx, sy] < 128
                    and random.random() < 0.25 * c + 0.05):
                px[x, y] = 0
    # slice shifts
    for _ in range(int(3 + 10 * c)):
        bh = random.randint(2, max(3, int(h * 0.04)))
        y = random.randint(0, max(0, h - bh))
        band = out.crop((0, y, w, y + bh))
        out.paste(255, (0, y, w, y + bh))
        out.paste(band, (int(random.gauss(0, 24 * c)), y))
    # drips
    px = out.load()
    for _ in range(int(20 * c)):
        x = random.randint(MARGIN, w - MARGIN - 1)
        ys = [y for y in range(h) if px[x, y] < 128]
        if not ys:
            continue
        thick = random.choice([1, 2, 2, 3])
        for y in range(ys[-1], min(h, ys[-1] + random.randint(10, int(30 + 90 * c)))):
            if random.random() < 0.9:
                for t in range(thick):
                    if x + t < w:
                        px[x + t, y] = 0
    # ink bleed
    for _ in range(int(1 + 2 * c)):
        bw, bh = random.randint(60, 200), random.randint(20, 60)
        x, y = random.randint(0, w - bw), random.randint(0, max(0, h - bh))
        out.paste(out.crop((x, y, x + bw, y + bh)).filter(ImageFilter.MinFilter(3)), (x, y))
    # inverted glitch bar
    if random.random() < 0.3 + 0.6 * c:
        bh = random.randint(4, 14)
        y = random.randint(0, max(0, h - bh))
        x0 = random.randint(0, w // 2)
        x1 = random.randint(x0 + 40, w)
        out.paste(ImageOps.invert(out.crop((x0, y, x1, y + bh))), (x0, y))
    # static
    for _ in range(int(w * h * 0.002 * c)):
        px[random.randrange(w), random.randrange(h)] = 0
    return out.point(lambda v: 0 if v < 140 else 255, "1")


def render(message):
    return _corrupt(_render(message, _font(), CORRUPTION), CORRUPTION)


def build(values):
    p = new_job()
    p.image(render(values["message"]), center=True)
    feed_and_cut(p, 2)
    return p.output
