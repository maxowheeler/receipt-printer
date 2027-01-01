"""Runs one user script in a locked-down child process.

Called by runner.py as:  python harness.py <workdir>
The script gets a ready-made `printer`. Whatever it prints to `printer`
is saved to <workdir>/job.bin; the main app sends it to the real printer
after the script finishes, so jobs never collide on the paper.
"""
import os
import resource
import sys
import textwrap
import traceback

CPU_SECONDS = int(os.environ.get("RUN_CPU_SECONDS", "30"))
MEMORY = 1 << 30          # 1 GB
FILE_SIZE = 50 << 20      # 50 MB

resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))
resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
resource.setrlimit(resource.RLIMIT_FSIZE, (FILE_SIZE, FILE_SIZE))

workdir = os.path.abspath(sys.argv[1])
os.chdir(workdir)
PREVIEW = os.environ.get("RENDER_PREVIEW") == "1"

from PIL import Image, ImageDraw, ImageFont, ImageOps   # noqa: E402
from presets.common import PAPER_DOTS, WIDTH_A, WIDTH_B, new_job  # noqa: E402
from presets.cursed import render as cursed              # noqa: E402

printer = new_job()
_state = {"cut": False}
_real_cut = printer.cut


def _cut(*a, **kw):
    _state["cut"] = True
    return _real_cut(*a, **kw)


printer.cut = _cut


def wrap(text, width=WIDTH_A):
    """Word-wrap text to the paper width (48 chars by default)."""
    return "\n".join(textwrap.fill(p, width) if p else "" for p in text.split("\n"))


namespace = {
    "__name__": "__main__",
    "printer": printer, "p": printer,
    "WIDTH_A": WIDTH_A, "WIDTH_B": WIDTH_B, "PAPER_DOTS": PAPER_DOTS,
    "wrap": wrap, "cursed": cursed,
    "Image": Image, "ImageDraw": ImageDraw, "ImageFont": ImageFont,
    "ImageOps": ImageOps,
}

with open(os.path.join(workdir, "script.py")) as f:
    code = f.read()

rc = 0
try:
    exec(compile(code, "script.py", "exec"), namespace)
except SystemExit as e:
    rc = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
except BaseException:
    traceback.print_exc()
    rc = 1

data = printer.output
if data and not _state["cut"] and b"\x1dV" not in data[-6:]:
    printer.text("\n\n\n")
    _real_cut()
    data = printer.output

with open(os.path.join(workdir, "job.bin"), "wb") as f:
    f.write(data)

# Dry run: draw the receipt. Runs even if the script failed, so you can
# see what it printed before the error.
if PREVIEW and data:
    import json
    try:
        import sim
        res = sim.simulate(data)
        for k, img in enumerate(res["slips"]):
            img.save(os.path.join(workdir, f"preview_{k}.png"), optimize=True)
        info = {"count": len(res["slips"]), "cut_after": res["cut_after"],
                "warnings": res["warnings"], "paper_mm": res["paper_mm"]}
    except Exception as e:
        info = {"count": 0, "error": f"The simulator hit a problem: {e}"}
    with open(os.path.join(workdir, "preview.json"), "w") as f:
        json.dump(info, f)

sys.stdout.flush()
sys.exit(rc)
