"""Preset registry.

Each preset module defines:
  META  = {"name", "description", "params": [...]}
  build(values) -> bytes      (the finished ESC/POS job)

Param types: int / range (min/max), text, select (options), multi (options),
bool (checkbox), image (an uploaded image id, see uploads.py).

Optional META flags: live_preview (re-render the preview on every change),
schedulable (default True).
"""
import inspect
import pprint
import re

from . import hello, dinner, learning, xkcd, ascii_art, cursed, image

_MODULES = [hello, dinner, learning, xkcd, ascii_art, cursed, image]
PRESETS = {m.__name__.rsplit(".", 1)[-1]: m for m in _MODULES}


def parse(preset, form):
    """Turn submitted form data into validated values. Raises ValueError."""
    values = {}
    for p in preset.META.get("params", []):
        key, kind = p["key"], p["type"]
        if kind in ("int", "range"):
            raw = form.get(key, p["default"])
            try:
                v = int(raw)
            except (TypeError, ValueError):
                raise ValueError(f"{p['label']} must be a whole number.")
            values[key] = max(p["min"], min(p["max"], v))
        elif kind == "text":
            v = (form.get(key) or "").strip()
            if p.get("required") and not v:
                raise ValueError(f"{p['label']} is required.")
            values[key] = v[: p.get("maxlen", 500)]
        elif kind == "select":
            v = form.get(key, p["default"])
            values[key] = v if v in dict(p["options"]) else p["default"]
        elif kind == "multi":
            allowed = dict(p["options"])
            picked = [v for v in form.getlist(key) if v in allowed]
            if not picked:
                raise ValueError(f"Pick at least one {p['label'].lower()}.")
            values[key] = picked
        elif kind == "bool":
            values[key] = form.get(key) in ("on", "1", "true", True)
        elif kind == "image":
            import uploads
            v = (form.get(key) or "").strip()
            if not uploads.exists(v):
                v = ""
            if p.get("required") and not v:
                raise ValueError(p.get("missing", "Choose an image to print first."))
            values[key] = v
    return values


def schedulable(preset):
    return preset.META.get("schedulable", True)


def defaults(preset):
    out = {}
    for p in preset.META.get("params", []):
        out[p["key"]] = p.get("default")
    return out


def quick_printable(preset):
    """True if the preset can print with defaults (no required text)."""
    return not any(p.get("required") for p in preset.META.get("params", []))


def to_script(key, values):
    """Turn a built-in preset into a standalone Editor script.

    The preset's full source is copied, so anything in it can be changed.
    The values chosen on the preset page become the `values` dict.
    """
    mod = PRESETS[key]
    src = inspect.getsource(mod)
    src = re.sub(r"^from \.(\w+) import", r"from presets.\1 import", src, flags=re.M)
    src = re.sub(r"^from \. import", "from presets import", src, flags=re.M)
    header = (
        f"# Editable copy of the built-in \"{mod.META['name']}\" preset.\n"
        "# Changes here don't affect the original. Save to keep your version.\n"
        "# The options are in `values` at the bottom.\n\n"
        f"__file__ = {mod.__file__!r}  # keeps relative paths (like art files) working\n\n"
    )
    footer = (
        "\n\n# ---- run it ------------------------------------------------------\n"
        f"values = {pprint.pformat(values, width=70, sort_dicts=False)}\n"
        "printer._raw(build(values))\n"
    )
    return header + src.rstrip() + footer
