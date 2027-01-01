"""Schedules: stored in /data/schedules.json, fired by a background thread.

A schedule prints one target (a built-in preset or a saved script) on chosen
weekdays at one or more times. Times use the container's clock
(TZ=America/Chicago).

Missed runs: if the container was down at the scheduled time, the run still
fires if it comes back within GRACE. After that it's skipped for the day.
"""
import json
import os
import re
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta

import history
import printer
import runner
import scripts_store
from presets import PRESETS
from settings import DATA_DIR

PATH = os.path.join(DATA_DIR, "schedules.json")
GRACE = timedelta(minutes=15)
TICK = 20                      # seconds between checks
DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")

_LOCK = threading.RLock()        # guards the JSON file
_RUN_LOCK = threading.Lock()     # one scheduled job at a time
_started = False


# ---------- storage ----------
def load_all():
    try:
        with open(PATH) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def get(sid):
    return load_all().get(sid)


def _write(data):
    os.makedirs(DATA_DIR, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=DATA_DIR)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, PATH)


def _update(sid, **fields):
    with _LOCK:
        data = load_all()
        if sid in data:
            data[sid].update(fields)
            _write(data)


def save(sid, sched, now=None):
    """Create (sid=None) or replace a schedule. Returns its id.

    Times that already passed today are marked done, so saving at 6:05
    doesn't immediately fire a 6:00 job.
    """
    now = now or datetime.now()
    today = now.date().isoformat()
    with _LOCK:
        data = load_all()
        old = data.get(sid, {}) if sid else {}
        sid = sid if sid in data else uuid.uuid4().hex[:10]
        fired = {t: today for t in sched["times"] if _at(now, t) <= now}
        data[sid] = {**sched,
                     "last_fired": fired,
                     "last_run": old.get("last_run"),
                     "last_ok": old.get("last_ok"),
                     "last_msg": old.get("last_msg")}
        _write(data)
    return sid


def delete(sid):
    with _LOCK:
        data = load_all()
        if data.pop(sid, None) is not None:
            _write(data)


def set_enabled(sid, enabled, now=None):
    with _LOCK:
        data = load_all()
        s = data.get(sid)
        if not s:
            return
        s["enabled"] = bool(enabled)
        if enabled:            # don't fire runs that passed while paused
            now = now or datetime.now()
            today = now.date().isoformat()
            for t in s["times"]:
                if _at(now, t) <= now:
                    s.setdefault("last_fired", {})[t] = today
        _write(data)


# ---------- validation / display ----------
def parse_times(raw):
    """'6:00, 18:30' -> ['06:00', '18:30']. Raises ValueError."""
    out = []
    for part in re.split(r"[,\s]+", raw.strip()):
        if not part:
            continue
        m = TIME_RE.match(part)
        if not m:
            raise ValueError(f"\"{part}\" isn't a time. Use 24-hour HH:MM, like 06:00 or 18:30.")
        t = f"{int(m.group(1)):02d}:{m.group(2)}"
        if t not in out:
            out.append(t)
    if not out:
        raise ValueError("Add at least one time.")
    if len(out) > 24:
        raise ValueError("That's a lot of times. Keep it to 24 or fewer.")
    return sorted(out)


def days_label(days):
    days = sorted(days)
    if days == list(range(7)):
        return "Every day"
    if days == [0, 1, 2, 3, 4]:
        return "Weekdays"
    if days == [5, 6]:
        return "Weekends"
    return ", ".join(DAY_NAMES[d] for d in days)


def fmt_time(t):
    """'18:30' -> '6:30 PM'."""
    h, m = map(int, t.split(":"))
    return f"{(h % 12) or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def fmt_when(dt, now=None):
    now = now or datetime.now()
    clock = dt.strftime("%I:%M %p").lstrip("0")
    if dt.date() == now.date():
        return f"Today {clock}"
    if dt.date() == (now + timedelta(days=1)).date():
        return f"Tomorrow {clock}"
    return dt.strftime("%a %b %d, ") + clock


def target_info(target):
    """(label, icon, exists) for 'preset:key' or 'script:slug'."""
    kind, _, key = target.partition(":")
    if kind == "preset" and key in PRESETS:
        m = PRESETS[key].META
        return m["name"], m["icon"], True
    if kind == "script":
        sc = scripts_store.get(key)
        if sc:
            return sc["name"], "🐍", True
        return f"Deleted script ({key})", "⚠️", False
    return f"Unknown ({target})", "⚠️", False


# ---------- timing ----------
def _at(day, t):
    h, m = map(int, t.split(":"))
    return day.replace(hour=h, minute=m, second=0, microsecond=0)


def next_run(s, now=None):
    """When this schedule will print next, or None."""
    if not s.get("enabled") or not s.get("days") or not s.get("times"):
        return None
    now = now or datetime.now()
    today = now.date().isoformat()
    fired = s.get("last_fired", {})
    for offset in range(8):
        day = now + timedelta(days=offset)
        if day.weekday() not in s["days"]:
            continue
        for t in s["times"]:
            dt = _at(day, t)
            if offset == 0:
                if fired.get(t) == today or dt + GRACE <= now:
                    continue
                return max(dt, now)      # due now (within grace) or later today
            return dt
    return None


def upcoming(limit=5, now=None):
    now = now or datetime.now()
    out = []
    for sid, s in load_all().items():
        nr = next_run(s, now)
        if nr:
            out.append((nr, sid, s))
    out.sort(key=lambda x: x[0])
    return out[:limit]


def due(now):
    """[(sid, time)] that should fire now."""
    today = now.date().isoformat()
    hits = []
    for sid, s in load_all().items():
        if not s.get("enabled") or now.weekday() not in s.get("days", []):
            continue
        fired = s.get("last_fired", {})
        for t in s.get("times", []):
            at = _at(now, t)
            if at <= now < at + GRACE and fired.get(t) != today:
                hits.append((sid, t))
    return hits


# ---------- running ----------
def run_target(target, values, preview=False, name=None, source="Schedule"):
    """Run a preset or script. Returns (ok, message, preview_or_None)."""
    kind, _, key = target.partition(":")
    if kind == "preset":
        preset = PRESETS.get(key)
        if not preset:
            msg = f"Preset \"{key}\" no longer exists."
            if not preview:
                history.record(source, name, False, msg)
            return False, msg, None
        try:
            job = preset.build(values or {})
        except Exception as e:
            if not preview:
                printer.log_failure(e, source, name, "Couldn't build the print")
            raise
        if preview:
            pv = runner.preview_job(job)
            return True, f"Dry run: about {pv['paper_mm'] / 10:.0f} cm of paper.", pv
        printer.send(job, name=name, source=source)
        return True, f"Printed {len(job):,} bytes.", None
    if kind == "script":
        sc = scripts_store.get(key)
        if not sc:
            if not preview:
                history.record(source, name, False, "The script was deleted.")
            return False, "The script was deleted.", None
        r = runner.run(sc["code"], send=not preview, preview=preview,
                       name=name, source=source)
        msg = runner.summary(r, dry=preview)
        if not r["ok"] and r["output"].strip():
            msg += " Last line: " + r["output"].strip().splitlines()[-1][:200]
        return r["ok"], msg, r.get("preview")
    if not preview:
        history.record(source, name, False, f"Unknown target \"{target}\".")
    return False, f"Unknown target \"{target}\".", None


def fire(sid, now=None, mark_time=None):
    """Run a schedule for real and record the result."""
    s = get(sid)
    if not s:
        return False, "Schedule not found."
    now = now or datetime.now()
    if mark_time:                       # claim the slot before running
        with _LOCK:
            data = load_all()
            if sid in data:
                data[sid].setdefault("last_fired", {})[mark_time] = now.date().isoformat()
                _write(data)
    with _RUN_LOCK:
        try:
            ok, msg, _ = run_target(s["target"], s.get("values"), name=s["name"])
        except Exception as e:
            ok, msg = False, f"Failed: {e}"
    _update(sid, last_run=datetime.now().isoformat(timespec="seconds"),
            last_ok=ok, last_msg=msg[:300])
    return ok, msg


def tick(now=None):
    now = now or datetime.now()
    for sid, t in due(now):
        fire(sid, now, mark_time=t)


def _loop():
    while True:
        try:
            tick()
        except Exception as e:        # never let the thread die
            print(f"scheduler error: {e}", flush=True)
        time.sleep(TICK)


def start():
    global _started
    if _started:
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name="scheduler").start()
