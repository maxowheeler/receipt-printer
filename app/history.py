"""Print history: one JSON line per print attempt in /data/history.jsonl.

The printed bytes are also kept (in /data/jobs/) for recent entries so they
can be previewed or reprinted. Old entries and job files are pruned
automatically.
"""
import json
import os
import threading
import uuid
from datetime import datetime

from settings import DATA_DIR

PATH = os.path.join(DATA_DIR, "history.jsonl")
JOBS = os.path.join(DATA_DIR, "jobs")
MAX_ENTRIES = 1000          # log lines kept
KEEP_JOBS = 200             # newest entries that keep their printed bytes
MAX_JOB_BYTES = 2 << 20     # don't keep jobs bigger than 2 MB
_LOCK = threading.Lock()


def _read():
    try:
        with open(PATH) as f:
            out = []
            for line in f:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
            return out
    except FileNotFoundError:
        return []


def record(source, name, ok, message, job=None):
    """Log one print attempt. Never raises: history must not break printing."""
    try:
        entry = {"id": uuid.uuid4().hex[:12],
                 "time": datetime.now().isoformat(timespec="seconds"),
                 "source": source, "name": (name or "Untitled")[:80],
                 "ok": bool(ok), "message": (message or "")[:300],
                 "bytes": len(job) if job else 0, "has_job": False}
        with _LOCK:
            os.makedirs(JOBS, exist_ok=True)
            if job and len(job) <= MAX_JOB_BYTES:
                with open(os.path.join(JOBS, entry["id"] + ".bin"), "wb") as f:
                    f.write(job)
                entry["has_job"] = True
            with open(PATH, "a") as f:
                f.write(json.dumps(entry) + "\n")
            _prune()
        return entry["id"]
    except Exception as e:
        print(f"history error: {e}", flush=True)
        return None


def _prune():
    entries = _read()
    if len(entries) > MAX_ENTRIES * 1.1:          # rewrite in batches, not every time
        entries = entries[-MAX_ENTRIES:]
        tmp = PATH + ".tmp"
        with open(tmp, "w") as f:
            for e in entries:
                f.write(json.dumps(e) + "\n")
        os.replace(tmp, PATH)
    keep = {e["id"] for e in entries[-KEEP_JOBS:] if e.get("has_job")}
    for fn in os.listdir(JOBS):
        if fn.endswith(".bin") and fn[:-4] not in keep:
            try:
                os.remove(os.path.join(JOBS, fn))
            except OSError:
                pass


def recent(limit=50, offset=0, failures_only=False):
    """Newest first. Returns (entries, total_matching)."""
    entries = _read()
    entries.reverse()
    if failures_only:
        entries = [e for e in entries if not e.get("ok")]
    return entries[offset:offset + limit], len(entries)


def get(eid):
    for e in _read():
        if e.get("id") == eid:
            return e
    return None


def job(eid):
    """Printed bytes for an entry, or None if they weren't kept."""
    if not eid.isalnum():
        return None
    try:
        with open(os.path.join(JOBS, eid + ".bin"), "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def clear():
    with _LOCK:
        try:
            os.remove(PATH)
        except FileNotFoundError:
            pass
        if os.path.isdir(JOBS):
            for fn in os.listdir(JOBS):
                try:
                    os.remove(os.path.join(JOBS, fn))
                except OSError:
                    pass
