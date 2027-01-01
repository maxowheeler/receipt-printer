"""Saved user scripts, stored in /data/scripts.json."""
import json
import os
import re
import tempfile
import threading
from datetime import datetime

from settings import DATA_DIR

PATH = os.path.join(DATA_DIR, "scripts.json")
_LOCK = threading.Lock()


def load_all():
    try:
        with open(PATH) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def get(slug):
    return load_all().get(slug)


def _write(data):
    os.makedirs(DATA_DIR, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=DATA_DIR)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, PATH)


def slugify(name):
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40]
    return s or "script"


def save(slug, name, description, code):
    """Create (slug=None) or update a script. Returns its slug."""
    with _LOCK:
        data = load_all()
        if not slug or slug not in data:
            base = slugify(name)
            slug, n = base, 2
            while slug in data:
                slug, n = f"{base}-{n}", n + 1
        data[slug] = {"name": name, "description": description, "code": code,
                      "updated": datetime.now().isoformat(timespec="seconds")}
        _write(data)
    return slug


def delete(slug):
    with _LOCK:
        data = load_all()
        if data.pop(slug, None) is not None:
            _write(data)
