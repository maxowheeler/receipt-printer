import textwrap
from datetime import date
from .common import new_job, feed_and_cut, WIDTH_A

BIG = 24
LINE_GAP = 72

CARDS = {
    "estimation": dict(
        theme="Estimation",
        title="How much does the air in this room weigh?",
        body=["Guess first. Then work it out below.",
              "Hint: a cubic meter of air weighs about "
              "1.2 kg. A cubic foot is about 0.028 cubic meters."],
        write=4,
        answer=["A 12 x 12 ft room with 8 ft ceilings is about "
                "1,150 cubic feet, or ~33 cubic meters.",
                "33 x 1.2 kg = ~40 kg, or roughly 85-90 lb. "
                "About the weight of a big dog."]),
    "logic": dict(
        theme="Logic Puzzle",
        title="Measure exactly 9 minutes",
        body=["You have two hourglasses: one runs 7 minutes, "
              "one runs 4 minutes.",
              "How do you time exactly 9 minutes?"],
        write=4,
        answer=["Start both. When the 4 runs out (4 min), flip it.",
                "When the 7 runs out (7 min), flip it. The 4 has "
                "1 minute left.",
                "When the 4 runs out (8 min), flip the 7. It has "
                "1 minute of sand to run back.",
                "When it empties, it's been exactly 9 minutes."]),
    "math": dict(
        theme="Mental Math",
        title="Squaring numbers that end in 5",
        body=["Take the digits before the 5. Multiply them by "
              "the next number up. Then stick 25 on the end.",
              "Example: 35 squared -> 3 x 4 = 12 -> 1225.",
              "Try these in your head:",
              "  15     45     65     85     115"],
        answer=["15 = 225    45 = 2025    65 = 4225",
                "85 = 7225   115 = 13225 (11 x 12 = 132)"]),
    "sky": dict(
        theme="Look Up Tonight",
        title="Find Orion",
        body=["After dark, face southeast. Orion is the "
              "brightest winter constellation.",
              "Look for three stars in a short, straight row: "
              "Orion's Belt.",
              "Above the belt: orange-red Betelgeuse, a giant star "
              "near the end of its life.",
              "Below the belt: blue-white Rigel.",
              "Bonus: follow the belt down and to the left to "
              "Sirius, the brightest star in the night sky."],
        checklist=["Belt", "Betelgeuse", "Rigel", "Sirius"]),
    "clouds": dict(
        theme="Spot It Today",
        title="Three kinds of clouds",
        body=["CIRRUS - thin, wispy streaks very high up. Made "
              "of ice crystals.",
              "CUMULUS - puffy cotton balls with flat bottoms.",
              "STRATUS - a flat, gray blanket covering the sky. "
              "Fog is stratus at ground level."],
        checklist=["Cirrus", "Cumulus", "Stratus"]),
    "drawing": dict(
        theme="Drawing Drill",
        title="Blind contour: your hand",
        body=["Set a 3-minute timer.",
              "Draw your other hand in the box below WITHOUT "
              "looking at the paper. Keep your eyes on your hand "
              "and move your pen as slowly as your eyes move.",
              "It will look weird. That's the point. It trains "
              "you to draw what you see, not what you think a "
              "hand looks like."],
        draw=14),
    "cooking": dict(
        theme="Cooking Technique",
        title="Make a pan sauce",
        body=["After searing meat, the brown bits stuck to the "
              "pan are called fond. They're pure flavor.",
              "1. Take the meat out. Pour off most of the fat.",
              "2. Add about 1/2 cup of liquid: stock, wine, or "
              "even water.",
              "3. Scrape up the brown bits as it bubbles.",
              "4. Simmer until it's reduced by about half.",
              "5. Off the heat, swirl in a pat of cold butter. "
              "Salt and pepper to taste."],
        checklist=["Tried it at dinner"]),
    "word": dict(
        theme="Word Origin",
        title="Where does \"clue\" come from?",
        body=["It started as \"clew,\" an old word for a ball "
              "of thread or yarn.",
              "In Greek myth, Theseus unwound a ball of thread "
              "as he walked into the Labyrinth to fight the "
              "Minotaur, then followed it back out.",
              "So a clue was the thread that leads you out of "
              "a maze. Today it's anything that leads you to "
              "an answer."],
        write=2),
    "invention": dict(
        theme="Invention Story",
        title="The Post-it Note",
        body=["1968: 3M chemist Spencer Silver was trying to make "
              "a super-strong glue. He made a weak one instead. "
              "It stuck, but peeled off cleanly. Nobody knew "
              "what to do with it.",
              "1974: coworker Art Fry was annoyed that his "
              "bookmarks kept falling out of his church hymnal. "
              "He remembered Silver's glue.",
              "1980: Post-it Notes went on sale nationwide.",
              "A failed experiment became one of the "
              "best-selling office products ever."],
        write=2),
    "explain": dict(
        theme="Explain It",
        title="Why is the sky blue?",
        body=["Your job: explain this to someone at dinner.",
              "Sunlight contains every color. When it hits the "
              "air, the tiny gas molecules scatter short "
              "wavelengths (blue) much more than long ones (red).",
              "That scattered blue light comes at you from every "
              "direction, so the whole sky looks blue.",
              "At sunset, light passes through much more air. "
              "Most of the blue gets scattered away before it "
              "reaches you, leaving oranges and reds."],
        checklist=["Explained it to someone"]),
}

META = {"name": "Daily Learning", "icon": "🧠",
        "description": "Learning cards: puzzles, skills, and things to notice.",
        "params": [
            {"key": "cards", "label": "Cards", "type": "multi",
             "options": [(k, c["theme"]) for k, c in CARDS.items()],
             "default": ["estimation"]},
        ]}


def _wrap(text, width=WIDTH_A):
    return textwrap.wrap(text, width) or [""]


def _card(p, c):
    p.set(align="center", bold=True)
    p.text(f"~ DAILY LEARNING ~  {c['theme'].upper()}\n")
    p.set(align="center", bold=False, normal_textsize=True)
    p.text(date.today().strftime("%A, %B %d, %Y") + "\n")
    p.text("-" * WIDTH_A + "\n\n")

    p.set(align="center", bold=True, double_width=True, double_height=True)
    for line in _wrap(c["title"], BIG):
        p.text(line + "\n")
    p.set(align="left", bold=False, normal_textsize=True)
    p.text("\n")

    for para in c["body"]:
        for line in _wrap(para):
            p.text(line + "\n")
        p.text("\n")

    for item in c.get("checklist", []):
        p.text(f"  [ ] {item}\n")
    if c.get("checklist"):
        p.text("\n")

    if c.get("write"):
        p._raw(b"\x1b\x33" + bytes([LINE_GAP]))
        for _ in range(c["write"]):
            p.text("_" * WIDTH_A + "\n")
        p._raw(b"\x1b\x32")
        p.text("\n")

    if c.get("draw"):
        p.text("+" + "-" * (WIDTH_A - 2) + "+\n")
        for _ in range(c["draw"]):
            p.text("|" + " " * (WIDTH_A - 2) + "|\n")
        p.text("+" + "-" * (WIDTH_A - 2) + "+\n\n")

    if c.get("answer"):
        p.text("\n" + "- " * (WIDTH_A // 2) + "\n")
        p.set(align="center")
        p.text("fold here - answer below\n\n")
        p.set(align="left")
        lines = ["ANSWER:"]
        for para in c["answer"]:
            lines += _wrap(para)
        # Upside-down mode flips each line; reverse order so the block
        # reads correctly when the card is turned around.
        p._raw(b"\x1b\x7b\x01")
        for line in reversed(lines):
            p.text(line + "\n")
        p._raw(b"\x1b\x7b\x00")
    feed_and_cut(p, 2)


def build(values):
    p = new_job()
    for key in values["cards"]:
        _card(p, CARDS[key])
    return p.output
