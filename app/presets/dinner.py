import random
import textwrap
from datetime import date
from .common import new_job, feed_and_cut, WIDTH_A

PROMPTS = {
    "silly": [
        "If our family had a mascot, what would it be and why?",
        "Describe your day as a weather forecast.",
        "What would you do with a free day and $20?",
        "What's a rule you'd add to our house?",
        "If you could swap lives with a pet for a day, which pet?",
        "What would your superhero name and useless power be?",
    ],
    "thoughtful": [
        "What made you laugh today?",
        "Who was kind to you today?",
        "What's something hard you did lately?",
        "What's something you were wrong about this week?",
        "What do you want to remember about this year?",
        "What's a question you've never asked anyone here?",
    ],
    "would you rather": [
        "Would you rather explore space or the deep ocean?",
        "Would you rather be able to fly or be invisible?",
        "Would you rather live in a castle or a treehouse?",
        "Would you rather always be early or always be late?",
    ],
}
BIG = 24
LINE_GAP = 72   # dots between writing lines (~9 mm)

META = {"name": "Dinner Prompts", "icon": "🍽️",
        "description": "Random dinner-table questions with lines to write answers.",
        "params": [
            {"key": "count", "label": "Cards", "type": "int",
             "min": 1, "max": 10, "default": 5},
            {"key": "lines", "label": "Writing lines per card", "type": "int",
             "min": 1, "max": 10, "default": 5},
            {"key": "categories", "label": "Categories", "type": "multi",
             "options": [(k, k.title()) for k in PROMPTS],
             "default": list(PROMPTS)},
        ]}


def _card(p, category, prompt, lines):
    p.set(align="center", bold=True)
    p.text(f"~ DINNER TABLE ~  {category.upper()}\n")
    p.set(align="center", bold=False, normal_textsize=True)
    p.text(date.today().strftime("%A, %B %d, %Y") + "\n")
    p.text("-" * WIDTH_A + "\n\n")
    p.set(align="center", bold=True, double_width=True, double_height=True)
    for line in textwrap.wrap(prompt, BIG):
        p.text(line + "\n")
    p.set(align="left", bold=False, normal_textsize=True)
    p._raw(b"\x1b\x33" + bytes([LINE_GAP]))
    p.text("\n")
    for _ in range(lines):
        p.text("_" * WIDTH_A + "\n")
    p.text("Name: ______________\n")
    p._raw(b"\x1b\x32")
    feed_and_cut(p, 1)


def build(values):
    pool = [(c, q) for c in values["categories"] for q in PROMPTS[c]]
    p = new_job()
    for category, prompt in random.sample(pool, min(values["count"], len(pool))):
        _card(p, category, prompt, values["lines"])
    return p.output
