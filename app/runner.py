"""Run user code in a separate, unprivileged, time-limited process."""
import base64
import json
import os
import pwd
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import history
import printer

TIMEOUT = 30                 # wall-clock seconds (proxy times out at 60)
MAX_OUTPUT = 20_000          # characters of output kept
MAX_CODE = 50_000            # characters of code accepted
RUN_USER = "runner"
HARNESS = str(Path(__file__).with_name("harness.py"))
APP_DIR = str(Path(__file__).parent)


def _user():
    """Drop to the 'runner' account when we're root (inside Docker)."""
    if os.geteuid() != 0:
        return None
    try:
        return pwd.getpwnam(RUN_USER)
    except KeyError:
        return None


def run(code, send=True, preview=False, name=None, source="Editor"):
    """Run code. Returns a dict describing what happened.

    preview=True also draws the receipt (see sim.py) into result["preview"].
    """
    result = {"ok": False, "output": "", "bytes": 0, "printed": False,
              "error": None, "timed_out": False, "exit": None, "seconds": 0.0,
              "preview": None}
    if len(code) > MAX_CODE:
        result["error"] = f"Script is too long (limit {MAX_CODE:,} characters)."
        return result

    tmp = tempfile.mkdtemp(prefix="run-")
    start = time.monotonic()
    try:
        user = _user()
        script = os.path.join(tmp, "script.py")
        with open(script, "w") as f:
            f.write(code)
        if user:
            os.chown(tmp, user.pw_uid, user.pw_gid)
            os.chown(script, user.pw_uid, user.pw_gid)
        os.chmod(tmp, 0o700)

        # Clean environment: the app's password and secret key are NOT passed.
        env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "PYTHONPATH": APP_DIR,
               "HOME": tmp, "TZ": os.environ.get("TZ", "UTC"),
               "LANG": "C.UTF-8", "PYTHONUNBUFFERED": "1",
               "PYTHONDONTWRITEBYTECODE": "1",
               "RUN_CPU_SECONDS": str(TIMEOUT),
               "DATA_DIR": os.environ.get("DATA_DIR", "/data"),
               "RENDER_PREVIEW": "1" if preview else "0"}
        kw = {}
        if user:
            kw = {"user": user.pw_uid, "group": user.pw_gid, "extra_groups": []}

        proc = subprocess.Popen(
            [sys.executable, HARNESS, tmp], cwd=tmp, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, start_new_session=True, **kw)
        try:
            out, _ = proc.communicate(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)   # kill any children too
            except ProcessLookupError:
                pass
            out, _ = proc.communicate()
            result["timed_out"] = True

        text = out.decode("utf-8", "replace")
        if len(text) > MAX_OUTPUT:
            text = text[:MAX_OUTPUT] + "\n... output truncated ..."
        result["output"] = text
        result["exit"] = proc.returncode

        job_path = os.path.join(tmp, "job.bin")
        job = b""
        if os.path.exists(job_path):
            with open(job_path, "rb") as f:
                job = f.read()
        result["bytes"] = len(job)
        result["ok"] = proc.returncode == 0 and not result["timed_out"]
        if preview:
            result["preview"] = _read_preview(tmp)

        if send and result["ok"] and job:
            try:
                printer.send(job, name=name, source=source)
                result["printed"] = True
            except Exception as e:
                result["ok"] = False
                result["error"] = f"Script ran, but printing failed: {e}"
        elif send:
            _log_unprinted(result, name, source)
    except Exception as e:
        result["error"] = f"Could not run script: {e}"
        if send:
            history.record(source, name, False, result["error"])
    finally:
        result["seconds"] = round(time.monotonic() - start, 1)
        shutil.rmtree(tmp, ignore_errors=True)
    return result


def _log_unprinted(r, name, source):
    """A real run that didn't print: log why."""
    if r["timed_out"]:
        msg, ok = f"Stopped after {TIMEOUT} s.", False
    elif not r["ok"]:
        last = r["output"].strip().splitlines()[-1][:200] if r["output"].strip() else ""
        msg, ok = f"Script failed (exit {r['exit']}). {last}".strip(), False
    else:
        msg, ok = "Ran, but sent nothing to the printer.", True
    history.record(source, name, ok, msg)


MAX_PREVIEW_BYTES = 8 << 20


def _read_preview(tmp):
    """Load the simulator's output as data: URIs for the page."""
    path = os.path.join(tmp, "preview.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path) as f:
            info = json.load(f)
        images, total = [], 0
        for k in range(int(info.get("count", 0))):
            with open(os.path.join(tmp, f"preview_{k}.png"), "rb") as f:
                png = f.read()
            total += len(png)
            if total > MAX_PREVIEW_BYTES:
                info.setdefault("warnings", []).append(
                    "Preview is too large to show in full.")
                break
            images.append("data:image/png;base64," + base64.b64encode(png).decode())
        info["images"] = images
        return info
    except Exception as e:
        return {"images": [], "error": f"Could not load the preview: {e}"}


def preview_job(data):
    """Simulate an already-built job (used for built-in presets)."""
    import sim
    res = sim.simulate(data)
    images, total = [], 0
    for img in res["slips"]:
        import io
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=True)
        total += buf.tell()
        if total > MAX_PREVIEW_BYTES:
            res["warnings"].append("Preview is too large to show in full.")
            break
        images.append("data:image/png;base64," + base64.b64encode(buf.getvalue()).decode())
    return {"images": images, "cut_after": res["cut_after"],
            "warnings": res["warnings"], "paper_mm": res["paper_mm"]}


def summary(r, dry=False):
    """One-line description for flash messages and the output panel."""
    if r["error"]:
        return r["error"]
    if r["timed_out"]:
        return f"Stopped: the script ran longer than {TIMEOUT} seconds."
    if not r["ok"]:
        return f"Script failed (exit code {r['exit']}). See the output below."
    if not r["bytes"]:
        return f"Ran in {r['seconds']} s. Nothing was sent to the printer."
    if dry:
        p = r.get("preview") or {}
        paper = f", about {p['paper_mm'] / 10:.0f} cm of paper" if p.get("paper_mm") else ""
        return f"Dry run OK in {r['seconds']} s: {r['bytes']:,} bytes{paper}."
    return f"Printed {r['bytes']:,} bytes in {r['seconds']} s."
