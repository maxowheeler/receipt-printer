from pathlib import Path
from .common import new_job, feed_and_cut, WIDTH_A, WIDTH_B

ART_DIR = Path(__file__).parent / "art"
ART = {"skull": "Skull", "oni": "Oni demon"}

META = {"name": "ASCII Art", "icon": "💀",
        "description": "Print the skull or the oni in the small font.",
        "params": [
            {"key": "art", "label": "Art", "type": "select",
             "options": list(ART.items()), "default": "skull"},
        ]}


def build(values):
    lines = (ART_DIR / f"{values['art']}.txt").read_text().rstrip("\n").splitlines()
    width = max(len(l) for l in lines)
    font = "b" if width > WIDTH_A else "a"
    cols = WIDTH_B if font == "b" else WIDTH_A
    pad = " " * ((cols - width) // 2)
    p = new_job()
    p.set(font=font, align="left")
    p.text("\n".join(pad + l for l in lines) + "\n")
    p.set(font="a")
    feed_and_cut(p, 2)
    return p.output
