import io
import json
import random
import textwrap
import urllib.request
from PIL import Image
from .common import new_job, feed_and_cut, PAPER_DOTS, WIDTH_A

UA = {"User-Agent": "receipt-printer (home)"}

META = {"name": "xkcd", "icon": "📰",
        "description": "Print an xkcd comic with its alt text.",
        "params": [
            {"key": "which", "label": "Comic", "type": "select",
             "options": [("latest", "Latest"), ("random", "Random"),
                         ("number", "By number")],
             "default": "latest"},
            {"key": "number", "label": "Comic number (for By number)",
             "type": "int", "min": 1, "max": 99999, "default": 1},
        ]}


def _get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.read()


def _info(n=None):
    url = f"https://xkcd.com/{n}/info.0.json" if n else "https://xkcd.com/info.0.json"
    return json.loads(_get(url))


def build(values):
    latest = _info()
    if values["which"] == "latest":
        info = latest
    else:
        n = values["number"] if values["which"] == "number" \
            else random.choice([i for i in range(1, latest["num"] + 1) if i != 404])
        info = _info(n)

    img = Image.open(io.BytesIO(_get(info["img"]))).convert("L")
    if img.width > img.height * 1.3:           # wide strips: rotate to fit
        img = img.rotate(90, expand=True)
    img = img.resize((PAPER_DOTS, round(img.height * PAPER_DOTS / img.width)))
    img = img.convert("1")                      # Floyd-Steinberg dither

    p = new_job()
    p.set(align="center", bold=True, double_height=True)
    p.text(f"xkcd #{info['num']}\n")
    p.set(align="center", bold=False, normal_textsize=True)
    p.text(info["safe_title"] + "\n\n")
    p.image(img, center=True)
    p.set(align="left")
    p.text("\n" + "\n".join(textwrap.wrap(info["alt"], WIDTH_A)) + "\n")
    feed_and_cut(p)
    return p.output
