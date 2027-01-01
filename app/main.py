import hmac
from datetime import datetime
import ipaddress
import os
import re
from functools import wraps

from werkzeug.exceptions import HTTPException
from flask import (Flask, abort, flash, redirect, render_template, request,
                   session, url_for)

import history
import printer
import runner
import scheduler
import scripts_store
import settings
import uploads
from presets import (PRESETS, defaults, parse, quick_printable, schedulable,
                     to_script)

app = Flask(__name__)
app.secret_key = os.environ["SECRET_KEY"]
app.config.update(SESSION_COOKIE_SAMESITE="Lax",   # blocks cross-site form posts
                  SESSION_COOKIE_HTTPONLY=True,
                  MAX_CONTENT_LENGTH=25 * 1024 * 1024)  # uploads
PASSWORD = os.environ["APP_PASSWORD"]
HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}$")

NAV = [
    ("dashboard", "Dashboard", "📊"),
    ("presets_page", "Presets", "🧾"),
    ("editor", "Editor", "✏️"),
    ("schedules", "Schedules", "⏰"),
    ("history_page", "History", "📜"),
    ("settings_page", "Settings", "⚙️"),
]

printer.start_monitor()
scheduler.start()


@app.context_processor
def inject():
    return {"nav": NAV, "status": printer.status, "upload_name": uploads.name}


@app.errorhandler(413)
def too_large(_e):
    msg = "That file is too big (25 MB max)."
    if request.headers.get("X-Requested-With") == "fetch":
        return {"error": msg}, 413
    flash(msg, "error")
    return redirect(request.referrer or url_for("dashboard"))


def login_required(view):
    @wraps(view)
    def wrapped(*a, **kw):
        if not session.get("ok"):
            return redirect(url_for("login", next=request.path))
        return view(*a, **kw)
    return wrapped


def back(default="dashboard"):
    """Redirect to a same-site 'next' URL, or a default page."""
    nxt = request.form.get("next") or request.args.get("next") or ""
    return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//")
                    else url_for(default))


# ---------- auth ----------
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        if hmac.compare_digest(request.form.get("password", ""), PASSWORD):
            session["ok"] = True
            session.permanent = True
            return back()
        flash("Wrong password.", "error")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------- dashboard ----------
@app.route("/")
@login_required
def dashboard():
    up = [(when, sid, s, scheduler.target_info(s["target"]))
          for when, sid, s in scheduler.upcoming(3)]
    recent_prints, _ = history.recent(5)
    return render_template("dashboard.html", active="dashboard",
                           favorites=favorite_items(), upcoming=up,
                           fmt_when=scheduler.fmt_when, recent=recent_prints,
                           fmt_ts=fmt_ts)


def favorite_items():
    """Favorites as dicts the dashboard can render. Skips deleted items."""
    items, scripts = [], scripts_store.load_all()
    for key in settings.load()["favorites"]:
        if key.startswith("script:"):
            slug = key[7:]
            if slug in scripts:
                items.append({"label": scripts[slug]["name"], "icon": "🐍",
                              "quick": url_for("script_run", slug=slug)})
        elif key in PRESETS:
            p = PRESETS[key]
            items.append({"label": p.META["name"], "icon": p.META["icon"],
                          "quick": url_for("preset_quick", key=key)
                          if quick_printable(p) else None,
                          "open": url_for("preset_detail", key=key)})
    return items


def toggle_favorite(key):
    favs = settings.load()["favorites"]
    favs = [f for f in favs if f != key] if key in favs else favs + [key]
    settings.save({"favorites": favs})


@app.post("/status/check")
@login_required
def status_check():
    ok, msg = printer.refresh()
    flash(msg, "ok" if ok else "error")
    return back()


# ---------- presets ----------
@app.route("/presets")
@login_required
def presets_page():
    favs = settings.load()["favorites"]
    return render_template("presets.html", active="presets_page",
                           presets=PRESETS, favs=favs,
                           scripts=scripts_store.load_all())


def _form_with_uploads(preset):
    """request.form plus any new images (file or web address), stored and swapped for ids.

    Returns (form, {key: (id, name)}). Raises ValueError for unreadable files.
    """
    form = request.form.copy()
    new = {}
    for p in preset.META.get("params", []):
        if p["type"] == "image":
            f = request.files.get(p["key"] + "__file")
            url = (request.form.get(p["key"] + "__url") or "").strip()
            if f and f.filename:
                uid, name = uploads.save(f)
            elif url:
                uid, name = uploads.save_url(url)
            else:
                continue
            form[p["key"]] = uid
            new[p["key"]] = (uid, name)
    return form, new


@app.route("/presets/<key>", methods=["GET", "POST"])
@login_required
def preset_detail(key):
    preset = PRESETS.get(key) or abort(404)
    values, pv = defaults(preset), None
    if request.method == "POST":
        action = request.form.get("action", "print")
        form = request.form
        try:
            form, _ = _form_with_uploads(preset)
            if action == "edit":
                # Text options may be blank here; fill them so the script runs.
                values = parse(preset, _FilledForm(form, preset))
                form_ed = {"slug": "", "name": f"{preset.META['name']} (custom)"[:60],
                           "description": preset.META["description"][:200],
                           "code": to_script(key, values)}
                flash("This is an editable copy. Save it to keep it; the "
                      "original preset stays as it is.", "ok")
                return _editor_page(form_ed)
            values = parse(preset, form)
            job = preset.build(values)
            if action == "dryrun":
                pv = runner.preview_job(job)
                flash(f"Dry run: about {pv['paper_mm'] / 10:.0f} cm of paper. "
                      "Nothing was printed.", "ok")
            else:
                printer.send(job, name=preset.META["name"], source="Preset")
                flash(f"Printed: {preset.META['name']}", "ok")
                if not preset.META.get("live_preview"):
                    return redirect(url_for("preset_detail", key=key))
        except ValueError as e:
            flash(str(e), "error")
            values = _safe_values(preset, form, values)
        except Exception as e:
            if action == "print":
                printer.log_failure(e, "Preset", preset.META["name"], "Couldn't build the print")
            flash(f"{'Dry run' if action == 'dryrun' else 'Print'} failed: {e}", "error")
            values = _safe_values(preset, form, values)
    return render_template("preset.html", active="presets_page",
                           key=key, preset=preset, values=values, pv=pv)


@app.post("/presets/<key>/preview")
@login_required
def preset_preview(key):
    """Live preview for the preset page: returns the receipt as HTML."""
    preset = PRESETS.get(key) or abort(404)
    new = {}
    try:
        form, new = _form_with_uploads(preset)
        values = parse(preset, form)
        pv = runner.preview_job(preset.build(values))
        html = render_template("_receipt.html", pv=pv, partial=False, timed_out=False)
        msg = f"Preview: about {pv['paper_mm'] / 10:.0f} cm of paper. Nothing was printed."
        return {"html": html, "message": msg, "uploads": new}
    except HTTPException:
        raise                       # e.g. 413 file too large -> friendly handler
    except ValueError as e:
        return {"error": str(e), "uploads": new}
    except Exception as e:
        return {"error": f"Preview failed: {e}", "uploads": new}


class _FilledForm:
    """A form, with blank required text options given a placeholder."""
    def __init__(self, form, preset):
        self.form = form
        self.fill = {p["key"]: "YOUR MESSAGE HERE" for p in preset.META.get("params", [])
                     if p["type"] == "text" and p.get("required")}

    def get(self, key, default=None):
        v = self.form.get(key, default)
        return v if (v or "").strip() or key not in self.fill else self.fill[key]

    def getlist(self, key):
        return self.form.getlist(key)


def _safe_values(preset, form, fallback):
    """Keep whatever the user entered that's valid, field by field."""
    out = dict(fallback)
    for p in preset.META.get("params", []):
        one = type("One", (), {"META": {"params": [p]}})
        try:
            out.update(parse(one, form))
        except Exception:
            pass
    return out


@app.post("/presets/<key>/quick")
@login_required
def preset_quick(key):
    preset = PRESETS.get(key) or abort(404)
    try:
        job = preset.build(parse(preset, _DefaultsForm(preset)))
        printer.send(job, name=preset.META["name"], source="Favorite")
        flash(f"Printed: {preset.META['name']}", "ok")
    except Exception as e:
        printer.log_failure(e, "Favorite", preset.META["name"], "Couldn't build the print")
        flash(f"Print failed: {e}", "error")
    return back()


class _DefaultsForm(dict):
    """Looks like request.form, filled with a preset's defaults."""
    def __init__(self, preset):
        super().__init__(defaults(preset))

    def getlist(self, key):
        v = self.get(key)
        return v if isinstance(v, list) else ([] if v is None else [v])


@app.post("/presets/<key>/favorite")
@login_required
def preset_favorite(key):
    if key not in PRESETS:
        abort(404)
    toggle_favorite(key)
    return back("presets_page")


# ---------- editor ----------
STARTER = '''# `printer` is ready to use. Whatever you send to it prints
# when the script finishes (a cut is added if you forget one).
# print() output shows up in the panel below, not on paper.
from datetime import datetime

printer.set(align="center", bold=True, double_width=True, double_height=True)
printer.text("HELLO\\n")
printer.set(align="center", normal_textsize=True)
printer.text(datetime.now().strftime("%A %I:%M %p") + "\\n\\n")
printer.set(align="left")
printer.text(wrap("This line is long enough that it needs to wrap to "
                  "fit the 48-character paper width.") + "\\n")

print("Done!")
'''


def _editor_page(form, result=None, dry=False):
    return render_template("editor.html", active="editor", form=form,
                           scripts=scripts_store.load_all(),
                           result=result, dry=dry,
                           summary=runner.summary(result, dry) if result else None,
                           timeout=runner.TIMEOUT)


@app.route("/editor", methods=["GET", "POST"])
@login_required
def editor():
    if request.method == "GET":
        slug = request.args.get("script")
        if slug:
            sc = scripts_store.get(slug) or abort(404)
            form = {"slug": slug, "name": sc["name"],
                    "description": sc["description"], "code": sc["code"]}
        else:
            form = {"slug": "", "name": "", "description": "", "code": STARTER}
        return _editor_page(form)

    form = {k: request.form.get(k, "") for k in ("slug", "name", "description", "code")}
    form["name"] = form["name"].strip()[:60]
    form["description"] = form["description"].strip()[:200]
    form["code"] = form["code"].replace("\r\n", "\n")
    action = request.form.get("action")

    if action in ("run", "dryrun"):
        result = runner.run(form["code"], send=(action == "run"),
                            preview=(action == "dryrun"),
                            name=form["name"] or "Untitled script", source="Editor")
        return _editor_page(form, result, dry=(action == "dryrun"))

    if action == "save":
        if not form["name"]:
            flash("Give the script a name before saving.", "error")
            return _editor_page(form)
        if len(form["code"]) > runner.MAX_CODE:
            flash("Script is too long to save.", "error")
            return _editor_page(form)
        slug = scripts_store.save(form["slug"] or None, form["name"],
                                  form["description"], form["code"])
        flash(f"Saved \"{form['name']}\". It's now on the Presets page.", "ok")
        return redirect(url_for("editor", script=slug))

    if action == "delete" and form["slug"]:
        scripts_store.delete(form["slug"])
        favs = [f for f in settings.load()["favorites"] if f != f"script:{form['slug']}"]
        settings.save({"favorites": favs})
        flash("Script deleted.", "ok")
        return redirect(url_for("editor"))

    abort(400)


@app.post("/scripts/<slug>/run")
@login_required
def script_run(slug):
    sc = scripts_store.get(slug) or abort(404)
    r = runner.run(sc["code"], send=True, name=sc["name"], source="Script")
    msg = runner.summary(r)
    if not r["ok"] and r["output"].strip():
        msg += " Last line: " + r["output"].strip().splitlines()[-1][:200]
    flash(f"{sc['name']}: {msg}", "ok" if r["ok"] else "error")
    return back("presets_page")


@app.post("/scripts/<slug>/favorite")
@login_required
def script_favorite(slug):
    if not scripts_store.get(slug):
        abort(404)
    toggle_favorite(f"script:{slug}")
    return back("presets_page")


# ---------- schedules ----------
def _targets():
    """Everything that can be scheduled: [(target, label, icon)]."""
    out = [(f"preset:{k}", p.META["name"], p.META["icon"])
           for k, p in PRESETS.items() if schedulable(p)]
    out += [(f"script:{slug}", sc["name"], "🐍")
            for slug, sc in scripts_store.load_all().items()]
    return out


@app.route("/schedules")
@login_required
def schedules():
    now = datetime.now()
    rows = []
    for sid, s in scheduler.load_all().items():
        label, icon, exists = scheduler.target_info(s["target"])
        nr = scheduler.next_run(s, now)
        rows.append({"id": sid, "s": s, "label": label, "icon": icon, "exists": exists,
                     "next": nr, "next_txt": scheduler.fmt_when(nr, now) if nr else "—",
                     "when": scheduler.days_label(s["days"]) + " at "
                             + ", ".join(scheduler.fmt_time(t) for t in s["times"])})
    rows.sort(key=lambda r: (r["next"] is None, r["next"] or now, r["s"]["name"].lower()))
    return render_template("schedules.html", active="schedules", rows=rows,
                           now=now, fmt_when=scheduler.fmt_when)


@app.route("/schedules/new", methods=["GET", "POST"])
@login_required
def schedule_new():
    if request.method == "POST":
        return schedule_edit("new")
    target = request.args.get("target")
    if target and not scheduler.target_info(target)[2]:
        abort(404)
    kind, _, k = (target or "").partition(":")
    if kind == "preset" and not schedulable(PRESETS[k]):
        abort(404)
    if not target:
        return render_template("schedule_pick.html", active="schedules", targets=_targets())
    return _schedule_form(None, {"name": "", "target": target, "days": [0, 1, 2, 3, 4],
                                 "times": ["07:00"], "enabled": True, "values": None})


@app.route("/schedules/<sid>", methods=["GET", "POST"])
@login_required
def schedule_edit(sid):
    if sid == "new":
        s = {"target": request.form.get("target", ""), "values": None}
    else:
        s = scheduler.get(sid) or abort(404)
    if request.method == "GET":
        return _schedule_form(sid, s)

    target = s["target"] if sid != "new" else request.form.get("target", "")
    label, icon, exists = scheduler.target_info(target)
    form = {"name": request.form.get("name", "").strip()[:60] or label,
            "target": target, "enabled": request.form.get("enabled") == "on",
            "times_raw": request.form.get("times", ""),
            "days": sorted({int(d) for d in request.form.getlist("days")
                            if d.isdigit() and 0 <= int(d) <= 6}),
            "values": s.get("values")}
    sched_errors, opt_errors = [], []
    try:
        form["times"] = scheduler.parse_times(form["times_raw"])
    except ValueError as e:
        sched_errors.append(str(e))
        form["times"] = []
    if not form["days"]:
        sched_errors.append("Pick at least one day.")
    if not exists:
        opt_errors.append("What this schedule prints no longer exists. "
                          "Delete it or make a new schedule.")
    kind, _, key = target.partition(":")
    if kind == "preset" and key in PRESETS:
        try:
            form["values"] = parse(PRESETS[key], request.form)
        except ValueError as e:
            opt_errors.append(str(e))
            form["values"] = _safe_values(PRESETS[key], request.form, defaults(PRESETS[key]))

    if request.form.get("action") == "dryrun":
        if opt_errors:                  # days/times don't matter for a preview
            for e in opt_errors:
                flash(e, "error")
            return _schedule_form(sid, form)
        try:
            ok, msg, pv = scheduler.run_target(target, form["values"], preview=True)
        except Exception as e:
            ok, msg, pv = False, f"Dry run failed: {e}", None
        flash(msg, "ok" if ok else "error")
        return _schedule_form(sid, form, pv=pv, partial=not ok)

    if sched_errors or opt_errors:
        for e in sched_errors + opt_errors:
            flash(e, "error")
        return _schedule_form(sid, form)
    sched = {k: form[k] for k in ("name", "target", "enabled", "days", "times", "values")}
    new_id = scheduler.save(None if sid == "new" else sid, sched)
    flash(f"Saved \"{form['name']}\".", "ok")
    return redirect(url_for("schedules") + f"#s-{new_id}")


def _schedule_form(sid, s, pv=None, partial=False):
    target = s.get("target", "")
    label, icon, exists = scheduler.target_info(target)
    kind, _, key = target.partition(":")
    preset = PRESETS.get(key) if kind == "preset" else None
    values = s.get("values") or (defaults(preset) if preset else {})
    times = s.get("times_raw") or ", ".join(s.get("times") or [])
    return render_template("schedule_form.html", active="schedules",
                           sid=sid or "new", s=s, label=label, icon=icon, exists=exists,
                           preset=preset, values=values, times=times,
                           day_names=scheduler.DAY_NAMES, pv=pv, partial=partial,
                           is_script=(kind == "script"), script_slug=key)


@app.post("/schedules/<sid>/toggle")
@login_required
def schedule_toggle(sid):
    s = scheduler.get(sid) or abort(404)
    scheduler.set_enabled(sid, not s.get("enabled"))
    return redirect(url_for("schedules") + f"#s-{sid}")


@app.post("/schedules/<sid>/run")
@login_required
def schedule_run(sid):
    s = scheduler.get(sid) or abort(404)
    ok, msg = scheduler.fire(sid)
    flash(f"{s['name']}: {msg}", "ok" if ok else "error")
    return back("schedules")


@app.post("/schedules/<sid>/delete")
@login_required
def schedule_delete(sid):
    s = scheduler.get(sid) or abort(404)
    scheduler.delete(sid)
    flash(f"Deleted \"{s['name']}\".", "ok")
    return redirect(url_for("schedules"))


# ---------- history ----------
PAGE = 50


def fmt_ts(iso):
    """'2026-12-31T06:30:02' -> 'Today 6:30 AM' / 'Wed Dec 30, 6:30 AM'."""
    try:
        return scheduler.fmt_when(datetime.fromisoformat(iso))
    except (TypeError, ValueError):
        return iso or ""


@app.route("/history")
@login_required
def history_page():
    failures = request.args.get("show") == "failures"
    try:
        page = max(1, int(request.args.get("page", 1)))
    except ValueError:
        page = 1
    entries, total = history.recent(PAGE, (page - 1) * PAGE, failures)
    return render_template("history.html", active="history_page", entries=entries,
                           total=total, page=page, pages=max(1, -(-total // PAGE)),
                           failures=failures, fmt_ts=fmt_ts)


@app.route("/history/<eid>")
@login_required
def history_entry(eid):
    e = history.get(eid) or abort(404)
    data = history.job(eid) if e.get("has_job") else None
    pv = runner.preview_job(data) if data else None
    return render_template("history_entry.html", active="history_page", e=e,
                           pv=pv, has_job=data is not None, fmt_ts=fmt_ts)


@app.post("/history/<eid>/reprint")
@login_required
def history_reprint(eid):
    e = history.get(eid) or abort(404)
    data = history.job(eid)
    if not data:
        flash("That print's data is no longer kept, so it can't be reprinted.", "error")
        return back("history_page")
    try:
        printer.send(data, name=e["name"], source="Reprint")
        flash(f"Reprinted \"{e['name']}\".", "ok")
    except Exception as ex:
        flash(f"Reprint failed: {ex}", "error")
    return back("history_page")


@app.post("/history/clear")
@login_required
def history_clear():
    history.clear()
    flash("History cleared.", "ok")
    return redirect(url_for("history_page"))


@app.route("/favicon.ico")
def favicon():
    return redirect(url_for("static", filename="favicon.svg"), code=301)


# ---------- settings ----------
@app.route("/settings", methods=["GET", "POST"])
@login_required
def settings_page():
    if request.method == "POST":
        host = request.form.get("printer_host", "").strip()
        try:
            port = int(request.form.get("printer_port", "9100").strip())
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            flash("Port must be a number from 1 to 65535.", "error")
            return redirect(url_for("settings_page"))
        if host:
            try:
                ipaddress.ip_address(host)
            except ValueError:
                if not HOST_RE.match(host):
                    flash("That doesn't look like an IP or hostname.", "error")
                    return redirect(url_for("settings_page"))
        settings.save({"printer_host": host, "printer_port": port})
        printer.recheck_soon()
        flash("Saved.", "ok")
        return redirect(url_for("settings_page"))
    return render_template("settings.html", active="settings_page",
                           s=settings.load())


@app.post("/settings/test-print")
@login_required
def test_print():
    try:
        printer.send(PRESETS["hello"].build({}), name="Test print", source="Test")
        flash("Test print sent.", "ok")
    except Exception as e:
        flash(f"Print failed: {e}", "error")
    return redirect(url_for("settings_page"))


@app.get("/health")
def health():
    return {"status": "ok"}
