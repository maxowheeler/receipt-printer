from datetime import datetime
from .common import new_job, feed_and_cut, WIDTH_A

META = {"name": "Hello World", "icon": "👋",
        "description": "Test print with the date, both fonts, and a QR code.",
        "params": []}


def build(values):
    p = new_job()
    p.set(align="center", bold=True, double_width=True, double_height=True)
    p.text("HELLO, WORLD\n")
    p.set(align="center", bold=False, normal_textsize=True)
    p.text(datetime.now().strftime("%a %b %d %Y  %I:%M %p") + "\n")
    p.text("-" * WIDTH_A + "\n")
    p.set(align="left")
    p.text("Font A: The quick brown fox jumps.\n")
    p.set(font="b")
    p.text("Font B: The quick brown fox jumps over the lazy dog.\n")
    p.set(font="a", align="center")
    p.text("\n")
    p.qr("https://xkcd.com", size=6, center=True)
    p.text("\nIf you can read this, it works.\n")
    feed_and_cut(p)
    return p.output
