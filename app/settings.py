"""Settings stored as JSON in the mounted /data folder."""
import json
import os
import tempfile

DATA_DIR = os.environ.get("DATA_DIR", "/data")
PATH = os.path.join(DATA_DIR, "settings.json")
DEFAULTS = {"printer_host": "", "printer_port": 9100,
            "favorites": ["hello", "dinner"]}


def load():
    try:
        with open(PATH) as f:
            return {**DEFAULTS, **json.load(f)}
    except (FileNotFoundError, json.JSONDecodeError):
        return dict(DEFAULTS)


def save(values):
    os.makedirs(DATA_DIR, exist_ok=True)
    data = {**load(), **values}
    fd, tmp = tempfile.mkstemp(dir=DATA_DIR)          # atomic write
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, PATH)
    return data
