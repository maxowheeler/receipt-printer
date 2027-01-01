"""Send ESC/POS jobs to a network printer and track whether it's online."""
import socket
import threading
import time
from datetime import datetime

import history
import settings

PRINT_LOCK = threading.Lock()      # one job on the paper at a time
CHECK_EVERY = 60                   # seconds between background checks

status = {"ok": None, "msg": "Not checked yet", "checked": None}
_wake = threading.Event()


def check(host, port, timeout=3):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, f"Connected to {host}:{port}"
    except Exception as e:
        return False, f"Could not reach {host}:{port}: {e}"


def refresh():
    s = settings.load()
    if not s["printer_host"]:
        ok, msg = False, "No printer IP set"
    else:
        ok, msg = check(s["printer_host"], int(s["printer_port"]))
    status.update(ok=ok, msg=msg, checked=datetime.now())
    return ok, msg


def _loop():
    while True:
        try:
            refresh()
        except Exception as e:                    # never let the thread die
            status.update(ok=False, msg=str(e), checked=datetime.now())
        _wake.wait(CHECK_EVERY)
        _wake.clear()


def start_monitor():
    threading.Thread(target=_loop, daemon=True, name="printer-monitor").start()


def recheck_soon():
    _wake.set()


def send(data, name=None, source="Manual", timeout=15):
    """Send a finished job to the printer and log it in History.

    On failure the exception is re-raised with .recorded = True, so callers
    know not to log it a second time.
    """
    try:
        s = settings.load()
        if not s["printer_host"]:
            raise RuntimeError("No printer IP set. Add it in Settings.")
        host, port = s["printer_host"], int(s["printer_port"])
        with PRINT_LOCK:
            with socket.create_connection((host, port), timeout=timeout) as sock:
                sock.sendall(data)
    except Exception as e:
        history.record(source, name, False, f"Printer error: {e}", data)
        try:
            e.recorded = True
        except AttributeError:
            pass
        raise
    status.update(ok=True, msg=f"Connected to {host}:{port}", checked=datetime.now())
    history.record(source, name, True, f"Printed {len(data):,} bytes.", data)


def log_failure(exc, source, name, prefix="Failed"):
    """Log an error that happened before anything reached the printer."""
    if not getattr(exc, "recorded", False):
        history.record(source, name, False, f"{prefix}: {exc}")
