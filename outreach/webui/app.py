"""Copyright (c) 2026 Tomey General Company, LLC. All rights reserved."""

from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from flask import Flask, Response, jsonify, redirect, request, send_file

BASE = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
# app.py is executed by path, which puts webui/ at sys.path[0]. Keep the
# outreach project root ahead of it so `from dialer import bridge` resolves to
# outreach/dialer/, not webui/dialer.py (this route module).
if str(BASE) in sys.path:
    sys.path.remove(str(BASE))
sys.path.insert(0, str(BASE))

from config import IDENTITY_IS_PLACEHOLDER, OUTREACH_IDENTITY, SEQUENCE, SMTP, TEST_SEND_ADDRESS  # noqa: E402
from sequencer import mailer                                            # noqa: E402
from storage import campaigns, store                                    # noqa: E402
from webui.dialer import bp as dialer_bp                                # noqa: E402
from webui.outreach_api import bp as outreach_api_bp                    # noqa: E402
from webui.prospects import bp as prospects_bp                          # noqa: E402
from webui.theme import EL_GRANDE_CSS                                   # noqa: E402

app = Flask(__name__)
app.register_blueprint(outreach_api_bp)
app.register_blueprint(prospects_bp)
app.register_blueprint(dialer_bp)


def _load_desk_entitlements():
    """Load authoritative signed license guard & edition entitlements from Desk."""
    import sqlite3
    desk_dir = BASE.parent / "integrations" / "all_by_devoll"
    if str(desk_dir) not in sys.path:
        sys.path.insert(0, str(desk_dir))
    import editions as _editions
    import license_guard as _lg

    db_path = Path(os.getenv("ABD_DB", str(desk_dir / "data" / "tickets.sqlite3")))
    if db_path.is_file():
        con = sqlite3.connect(str(db_path))
        con.row_factory = sqlite3.Row
        try:
            guard = _lg.check_runtime_guard(con)
            ent = _lg.active_entitlements(con)
        finally:
            con.close()
    else:
        guard = _lg.check_runtime_guard(None)
        ent = _lg.active_entitlements(None)
    return _editions, _lg, guard, ent


@app.before_request
def _enforce_license_and_edition():
    path = request.path or "/"
    if path.startswith("/brand/") or path.startswith("/static/") or path in ("/health", "/favicon.ico", "/el-grande-theme.css"):
        return None
    try:
        _editions, _lg, guard, ent = _load_desk_entitlements()
    except Exception:
        if path.startswith("/api/"):
            return jsonify({"ok": False, "error": "ERR-LICENSE-GUARD", "reason": "License guard unavailable."}), 403
        return Response(
            "<!doctype html><html><body style='background:#000;color:#fff;font-family:sans-serif;padding:32px'>"
            "<h1>WALT &mdash; Activation Required</h1>"
            "<p>License verification could not be completed. Open "
            "<a href='http://127.0.0.1:8765/license' style='color:#00c4bf'>License &amp; Activation</a>.</p>"
            "</body></html>",
            status=403,
            mimetype="text/html",
        )
    if not guard.get("allowed"):
        if path.startswith("/api/"):
            return jsonify({"ok": False, "error": guard.get("code", "ERR-UNACTIVATED"), "reason": guard.get("reason", "")}), 403
        return Response(_lg.render_lockout_page(guard), status=403, mimetype="text/html")
    req_mod = _editions.required_module_for_outreach_path(path)
    if req_mod is None or req_mod in (ent.get("modules") or []):
        return None
    if request.method == "GET" and path == "/" and "dialer" in (ent.get("modules") or []):
        return redirect("/dialer", code=302)
    if path.startswith("/api/"):
        return jsonify({
            "ok": False,
            "error": "module_not_licensed",
            "required_module": req_mod,
            "edition": ent.get("edition", ""),
            "upgrade_price_usd": ent.get("upgrade_price_usd", _editions.SUITE_PRICE_USD),
        }), 403
    return Response(
        _editions.render_upgrade_gate_page(req_mod, ent, desk_base_url="http://127.0.0.1:8765"),
        status=403,
        mimetype="text/html",
    )

_run = {
    "proc": None,
    "events": [],
    "done": True,
    "kind": None,
    "label": None,
    "lock": threading.Lock(),
}

_MARKERS = (
    ("@@LEAD@@", "lead"),
    ("@@LEADUPDATE@@", "leadupdate"),
    ("@@CURSOR@@", "cursor"),
    ("@@SYNC@@", "sync"),
)


def _pump_stdout(proc):
    for raw in iter(proc.stdout.readline, ""):
        line = raw.rstrip("\n")
        evt = ("log", line)
        for prefix, etype in _MARKERS:
            if line.startswith(prefix):
                evt = (etype, line[len(prefix):])
                break
        with _run["lock"]:
            _run["events"].append(evt)
    proc.stdout.close()
    proc.wait()
    with _run["lock"]:
        _run["done"] = True
        _run["events"].append(("done", ""))


def _run_embedded_job_in_thread(cmd: list[str], label: str):
    """Run outreach CLI scripts in-process inside bundled Windows/macOS/ChromeOS apps."""
    import importlib
    import logging
    from core import events as _core_events

    class _StreamHandler(logging.Handler):
        def emit(self, record):
            try:
                msg = self.format(record)
            except Exception:
                msg = str(record.getMessage())
            with _run["lock"]:
                _run["events"].append(("log", msg))

    handler = _StreamHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    root_log = logging.getLogger()
    root_log.addHandler(handler)
    _core_events.set_sink(lambda etype, payload_json: _run["events"].append((etype, payload_json)))
    try:
        with _run["lock"]:
            _run["events"].append(("log", f"Starting {label}..."))
        script_idx = next((i for i, a in enumerate(cmd) if str(a).endswith(".py")), -1)
        if script_idx < 0:
            raise RuntimeError(f"Unsupported command: {cmd}")
        _refresh_embedded_config()
        script_name = Path(cmd[script_idx]).stem
        script_args = list(cmd[script_idx + 1:])
        mod = importlib.import_module(script_name)
        if hasattr(mod, "main"):
            try:
                mod.main(script_args)
            except TypeError:
                mod.main()
    except Exception as exc:
        with _run["lock"]:
            _run["events"].append(("log", f"Error in {label}: {exc}"))
    finally:
        _core_events.set_sink(None)
        root_log.removeHandler(handler)
        with _run["lock"]:
            _run["done"] = True
            _run["proc"] = None
            _run["events"].append(("done", ""))


def _launch(cmd: list[str], label: str, kind: str = "job"):
    with _run["lock"]:
        active_proc = _run["proc"]
        busy = (
            (active_proc is not None and hasattr(active_proc, "poll") and active_proc.poll() is None)
            or (active_proc is None and not _run["done"])
        )
        if busy:
            return jsonify({"error": "A background job is already running."}), 409
        _run["events"] = []
        _run["done"] = False
        _run["kind"] = kind
        _run["label"] = label
    if os.environ.get("EL_GRANDE_EMBEDDED") == "1":
        threading.Thread(target=_run_embedded_job_in_thread, args=(cmd, label), daemon=True).start()
        return jsonify({"ok": True, "command": label})
    env = {
        **os.environ,
        "PYTHONUNBUFFERED": "1",
        "PYTHONIOENCODING": "utf-8",
        "LEADSCAN_EMIT_JSON": "1",
    }
    proc = subprocess.Popen(
        cmd, cwd=str(BASE), env=env, text=True, encoding="utf-8", bufsize=1,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    _run["proc"] = proc
    threading.Thread(target=_pump_stdout, args=(proc,), daemon=True).start()
    return jsonify({"ok": True, "command": label})


@app.route("/health")
def health():
    return jsonify({"ok": True, "service": "outreach"})


@app.route("/el-grande-theme.css")
def theme_css():
    return Response(EL_GRANDE_CSS, mimetype="text/css")


def _resolve_brand_asset(filename: str) -> Path | None:
    bundle_root = Path(os.environ.get("EL_GRANDE_BUNDLE_ROOT", "")) if os.environ.get("EL_GRANDE_BUNDLE_ROOT") else None
    candidates = [
        BASE / "brand" / filename,
        BASE.parent / "integrations" / "all_by_devoll" / "brand" / filename,
        Path("/opt/el-grande/integrations/all_by_devoll/brand") / filename,
    ]
    if bundle_root is not None:
        candidates.insert(0, bundle_root / "integrations" / "all_by_devoll" / "brand" / filename)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


@app.route("/brand/walt.png")
def brand_walt():
    asset = _resolve_brand_asset("walt.png") or _resolve_brand_asset("tomey.png")
    if asset is not None:
        return send_file(asset, mimetype="image/png")
    return Response(status=404)


@app.route("/brand/tomey-seal.png")
def brand_tomey_seal():
    asset = _resolve_brand_asset("tomey-seal.png") or _resolve_brand_asset("tomey.png")
    if asset is not None:
        return send_file(asset, mimetype="image/png")
    return Response(status=404)


@app.route("/brand/logo.png")
def brand_logo():
    try:
        import office_settings
        custom = office_settings.custom_logo_path()
        if custom and Path(custom).is_file():
            return send_file(custom)
    except Exception:
        pass
    asset = _resolve_brand_asset("walt.png") or _resolve_brand_asset("tomey.png")
    if asset is not None:
        return send_file(asset, mimetype="image/png")
    return Response(status=404)


def _webui_html(name: str) -> Path:
    override = os.environ.get("OUTREACH_WEBUI_DIR", "").strip()
    if override:
        cand = Path(override) / name
        if cand.is_file():
            return cand
    return HERE / name


@app.route("/")
def index():
    return send_file(_webui_html("index.html"))


@app.route("/outreach")
@app.route("/outreach/campaigns")
@app.route("/outreach/sender")
@app.route("/outreach/sequences")
def outreach_page():
    return send_file(_webui_html("outreach.html"))


@app.route("/terminal")
def terminal_page():
    return send_file(_webui_html("terminal.html"))


@app.route("/start", methods=["POST"])
def start_search():
    data = request.get_json(force=True, silent=True) or {}
    niche = str(data.get("niche") or "").strip()
    city = str(data.get("city") or "").strip()
    url = str(data.get("url") or "").strip()
    if not url and (not niche or not city):
        return jsonify({"error": "Enter a business type and location, or paste a Maps URL."}), 400
    cmd = [sys.executable, "-u", "main.py"]
    if url:
        cmd += ["--url", url]
    else:
        cmd.append(f"{niche} in {city}")
    if data.get("limit"):
        cmd += ["--limit", str(max(1, min(100, int(data["limit"]))))]
    if data.get("minRating"):
        cmd += ["--min-rating", str(float(data["minRating"]))]
    if data.get("withWebsite"):
        cmd.append("--with-website")
    if data.get("skipClosed"):
        cmd.append("--skip-closed")
    return _launch(cmd, " ".join(cmd[2:]), kind="scrape")


@app.route("/api/qualify/start", methods=["POST"])
def qualify_start():
    data = request.get_json(force=True, silent=True) or {}
    cmd = [sys.executable, "-u", "qualify.py"]
    if data.get("force"):
        cmd.append("--force")
    return _launch(cmd, "qualify.py", kind="qualify")


@app.route("/api/prospects/prepare", methods=["POST"])
def prepare_initial_prospects():
    return _launch(
        [sys.executable, "-u", "prepare_initial_contacts.py"],
        "prepare saved prospects",
        kind="prepare_initial_contacts",
    )


@app.route("/api/prospects/discover", methods=["POST"])
def discover_manistee_prospects():
    return _launch(
        [sys.executable, "-u", "discover_manistee_businesses.py"],
        "discover Chamber businesses",
        kind="discover_manistee_businesses",
    )


def _load_desk_settings() -> dict:
    try:
        import office_settings
        return office_settings.existing()
    except Exception:
        return {}


def _save_desk_settings(updates: dict[str, str]) -> None:
    try:
        import office_settings
        office_settings.save(updates)
    except ImportError:
        pass


def _normalize_website(raw: str) -> str:
    val = str(raw or "").strip()
    if not val:
        raise ValueError("Enter your business website address (for example: allbydevoll.com).")
    if any(ch in val for ch in ("'", '"', "\\", "%", " ", "\t", "\r", "\n")):
        raise ValueError("Website address cannot contain spaces, quotes, backslashes, or percent signs.")
    clean = val.removeprefix("https://").removeprefix("http://").strip("/")
    if not clean or "." not in clean or clean.lower() == "example.com":
        raise ValueError("Enter a real business website domain (for example: allbydevoll.com).")
    if len(clean) > 200:
        raise ValueError("Website address is too long.")
    return clean


def _current_website_url() -> str:
    saved = _load_desk_settings()
    raw = str(saved.get("OUTREACH_WEBSITE") or os.environ.get("OUTREACH_WEBSITE") or OUTREACH_IDENTITY.get("website") or "").strip()
    clean = raw.removeprefix("https://").removeprefix("http://").strip("/")
    if not clean:
        return ""
    return "https://" + clean


def _autopilot_enabled() -> bool:
    saved = _load_desk_settings()
    if "OUTREACH_AUTOSEND_ENABLED" in saved:
        return str(saved.get("OUTREACH_AUTOSEND_ENABLED") or "0").strip() == "1"
    return os.environ.get("OUTREACH_AUTOSEND_ENABLED", "0").strip() == "1"


def _systemctl_user(*args: str) -> tuple[bool, str]:
    try:
        res = subprocess.run(
            ["systemctl", "--user", *args],
            capture_output=True, text=True, timeout=12,
        )
        return res.returncode == 0, (res.stdout or res.stderr or "").strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)


def _refresh_embedded_config() -> None:
    if os.environ.get("EL_GRANDE_EMBEDDED") == "1":
        try:
            import config as _cfg
            if hasattr(_cfg, "reload_runtime_settings"):
                _cfg.reload_runtime_settings()
        except Exception:
            pass


def _live_smtp_credentials() -> tuple[str, str]:
    saved = _load_desk_settings()
    email_addr = str(
        saved.get("SMTP_EMAIL")
        or os.environ.get("SMTP_EMAIL")
        or SMTP.get("email")
        or saved.get("ABD_REPORT_SMTP_USER")
        or saved.get("ABD_IMAP_USER")
        or os.environ.get("ABD_IMAP_USER")
        or ""
    ).strip()
    password = str(
        saved.get("SMTP_APP_PASSWORD")
        or os.environ.get("SMTP_APP_PASSWORD")
        or SMTP.get("password")
        or saved.get("ABD_REPORT_SMTP_APP_PASSWORD")
        or saved.get("ABD_IMAP_APP_PASSWORD")
        or os.environ.get("ABD_IMAP_APP_PASSWORD")
        or ""
    ).replace(" ", "").strip()
    return email_addr, password


def _live_identity_is_placeholder() -> bool:
    saved = _load_desk_settings()
    from_name = str(
        saved.get("OUTREACH_FROM_NAME")
        or os.environ.get("OUTREACH_FROM_NAME")
        or OUTREACH_IDENTITY.get("from_name")
        or ""
    ).strip()
    biz_name = str(
        saved.get("OUTREACH_BUSINESS_NAME")
        or os.environ.get("OUTREACH_BUSINESS_NAME")
        or OUTREACH_IDENTITY.get("business_name")
        or ""
    ).strip()
    if from_name and biz_name:
        return from_name == "Your Name" or biz_name == "Your Company"
    return bool(IDENTITY_IS_PLACEHOLDER)


def _live_test_send_address() -> str:
    saved = _load_desk_settings()
    smtp_email, _ = _live_smtp_credentials()
    return str(
        saved.get("TEST_SEND_ADDRESS")
        or os.environ.get("TEST_SEND_ADDRESS")
        or TEST_SEND_ADDRESS
        or smtp_email
        or ""
    ).strip()


@app.route("/api/outreach/autopilot/status")
def outreach_autopilot_status():
    _refresh_embedded_config()
    enabled = _autopilot_enabled()
    if os.environ.get("EL_GRANDE_EMBEDDED") == "1":
        timer_active = enabled
    else:
        timer_ok, timer_out = _systemctl_user("is-active", "el-grande-outreach-send.timer")
        timer_active = bool(timer_ok and timer_out == "active")
    with _run["lock"]:
        running = (
            bool(_run["proc"] and _run["proc"].poll() is None and not _run["done"])
            or (_run["proc"] is None and not _run["done"])
        )
        kind = _run["kind"] if running else None
        command = _run["label"] if running else None
    site_url = _current_website_url()
    smtp_email, smtp_pw = _live_smtp_credentials()
    return jsonify({
        "enabled": enabled,
        "timer_active": timer_active,
        "running_now": running,
        "running_kind": kind,
        "running_command": command,
        "website": site_url,
        "daily_cap": SEQUENCE.get("daily_send_cap", 20),
        "smtp_configured": bool(smtp_email and smtp_pw),
    })


@app.route("/api/outreach/autopilot/start", methods=["POST"])
def outreach_autopilot_start():
    _refresh_embedded_config()
    if SEQUENCE.get("dry_run", False):
        return jsonify({"ok": False, "error": "Automatic sending is disabled by the code-level dry-run gate."}), 400
    if _live_identity_is_placeholder():
        return jsonify({"ok": False, "error": "Finish setting up your business name and sender identity in Settings first."}), 400
    smtp_email, smtp_pw = _live_smtp_credentials()
    if not (smtp_email and smtp_pw):
        return jsonify({"ok": False, "error": "Save your Gmail SMTP email and App Password in Settings before starting autopilot."}), 400
    site_url = _current_website_url()
    if not site_url or site_url.lower() == "https://example.com":
        return jsonify({"ok": False, "error": "Enter and save your real business website link below before starting autopilot."}), 400

    try:
        _save_desk_settings({
            "OUTREACH_AUTOSEND_ENABLED": "1",
            "OUTREACH_DISCOVERY_ENABLED": "1",
        })
    except (ValueError, OSError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    os.environ["OUTREACH_AUTOSEND_ENABLED"] = "1"
    os.environ["OUTREACH_DISCOVERY_ENABLED"] = "1"
    if os.environ.get("EL_GRANDE_EMBEDDED") != "1":
        _systemctl_user("enable", "--now", "el-grande-outreach-send.timer")

    started_now = False
    with _run["lock"]:
        busy = (
            bool(_run["proc"] and _run["proc"].poll() is None)
            or (_run["proc"] is None and not _run["done"])
        )
    if not busy:
        resp = _launch(
            [sys.executable, "-u", "automatic_sender.py"],
            "autopilot (scan, research, draft & send)",
            kind="autopilot",
        )
        started_now = isinstance(resp, Response) and resp.status_code == 200
    msg = (
        "Autopilot STARTED. Scanning prospects, researching websites, drafting with Qwen, "
        "and sending due emails now — and automatically every 15 minutes."
        if started_now
        else "Autopilot ENABLED (another outreach job is already running; the 15-minute timer is active)."
    )
    return jsonify({
        "ok": True,
        "enabled": True,
        "running_now": True,
        "started_now": started_now,
        "website": site_url,
        "message": msg,
    })


@app.route("/api/outreach/autopilot/stop", methods=["POST"])
def outreach_autopilot_stop():
    try:
        _save_desk_settings({"OUTREACH_AUTOSEND_ENABLED": "0"})
    except (ValueError, OSError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    os.environ["OUTREACH_AUTOSEND_ENABLED"] = "0"
    if os.environ.get("EL_GRANDE_EMBEDDED") != "1":
        _systemctl_user("disable", "--now", "el-grande-outreach-send.timer")
        _systemctl_user("stop", "el-grande-outreach-send.service")

    stopped_proc = False
    with _run["lock"]:
        proc = _run.get("proc")
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill()
                stopped_proc = True
            except OSError:
                pass
            _run["done"] = True
            _run["events"].append(("log", "Autopilot stopped by user."))
            _run["events"].append(("done", ""))

    return jsonify({
        "ok": True,
        "enabled": False,
        "running_now": False,
        "stopped_proc": stopped_proc,
        "message": "Autopilot STOPPED. Automatic scanning, drafting, and email sending are paused.",
    })


@app.route("/api/outreach/website", methods=["POST"])
def outreach_update_website():
    data = request.get_json(force=True, silent=True) or {}
    try:
        clean_site = _normalize_website(data.get("website", ""))
        _save_desk_settings({"OUTREACH_WEBSITE": clean_site})
    except (ValueError, OSError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    os.environ["OUTREACH_WEBSITE"] = clean_site
    OUTREACH_IDENTITY["website"] = clean_site
    try:
        from enrichment import llm_writer
        llm_writer.OUTREACH_IDENTITY["website"] = clean_site
    except Exception:
        pass
    full_url = "https://" + clean_site
    return jsonify({
        "ok": True,
        "website": full_url,
        "message": f"Saved business website link ({full_url}). The controller will insert this exact link into every email automatically.",
    })


@app.route("/api/outreach/logo", methods=["POST"])
def outreach_upload_logo():
    uploaded = request.files.get("file")
    if uploaded is None:
        return jsonify({"ok": False, "error": "Choose a PNG logo file first."}), 400
    raw = uploaded.read(512 * 1024 + 1)
    if len(raw) > 512 * 1024:
        return jsonify({"ok": False, "error": "Logo PNG must be 512 KB or smaller."}), 400
    try:
        import office_settings
        saved_path = office_settings.save_logo(raw)
        os.environ["OUTREACH_LOGO_PATH"] = str(saved_path)
    except ImportError:
        return jsonify({"ok": False, "error": "Logo storage module is unavailable."}), 500
    except (ValueError, OSError) as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({
        "ok": True,
        "has_custom_logo": True,
        "preview_url": f"/brand/logo.png?t={int(time.time())}",
        "message": "Uploaded business logo. Outgoing emails will now attach your logo at the bottom.",
    })


@app.route("/api/outreach/logo/remove", methods=["POST"])
def outreach_remove_logo():
    try:
        import office_settings
        office_settings.remove_logo()
    except ImportError:
        pass
    except OSError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    os.environ["OUTREACH_LOGO_PATH"] = ""
    return jsonify({
        "ok": True,
        "has_custom_logo": False,
        "preview_url": f"/brand/logo.png?t={int(time.time())}",
        "message": "Removed custom logo. Outgoing emails will use a clean text signature (Tomey General Company badge remains the placeholder).",
    })


@app.route("/api/outreach/start", methods=["POST"])
def outreach_start():
    return _launch(
        [sys.executable, "-u", "outreach.py"],
        "outreach.py (dry run)",
        kind="outreach",
    )


@app.route("/api/outreach/stats")
def outreach_stats():
    with store.connect() as conn:
        return jsonify(store.outreach_stats(conn))


@app.route("/api/outreach/sequences")
def outreach_sequences():
    with store.connect() as conn:
        return jsonify(store.all_sequences(conn))


@app.route("/api/outreach/send-campaign", methods=["POST"])
def outreach_send_campaign():
    data = request.get_json(force=True, silent=True) or {}
    query = str(data.get("query") or "").strip()
    count = data.get("count")
    order = str(data.get("order") or "oldest")
    if not query:
        return jsonify({"error": "Select a campaign first."}), 400
    if not isinstance(count, int) or count < 1:
        return jsonify({"error": "Enter a positive email count."}), 400
    if order not in ("oldest", "latest", "score"):
        return jsonify({"error": "Invalid send order."}), 400
    _refresh_embedded_config()
    if SEQUENCE.get("dry_run", True):
        return jsonify({"error": "Live sending is disabled in configuration."}), 400
    if _live_identity_is_placeholder():
        return jsonify({"error": "Finish setting up your business identity in Settings first."}), 400
    now = datetime.now().isoformat(timespec="seconds")
    with store.connect() as conn:
        rows = campaigns.campaigns(conn, now)
    avail = next((r["due_now"] for r in rows if r["query"] == query), 0)
    if count > avail:
        return jsonify({"error": f"Only {avail} email(s) due right now for '{query}'."}), 400
    cmd = [
        sys.executable, "-u", "outreach.py",
        "--campaign", query, "--count", str(count),
        "--order", order, "--live", "--skip-replies",
    ]
    return _launch(cmd, f"send {count} to '{query}'", kind="outreach_campaign")


@app.route("/api/outreach/test-send", methods=["POST"])
def outreach_test_send():
    _refresh_embedded_config()
    target_addr = _live_test_send_address()
    if not target_addr:
        return jsonify({"ok": False, "error": "Set TEST_SEND_ADDRESS or SMTP_EMAIL in Settings first."}), 400
    result = mailer.send_email(
        target_addr,
        "WALT — test email",
        "This is a safe test email sent only to your configured test address.\n\nNo prospects were emailed.",
        dry_run=False,
    )
    if result.status == "sent":
        return jsonify({"ok": True, "message": f"Sent test email to {target_addr}"})
    return jsonify({"ok": False, "error": result.error or "Test send failed"}), 500


@app.route("/api/status")
def run_status():
    with _run["lock"]:
        running = not _run["done"]
        return jsonify({
            "running": running,
            "kind": _run["kind"] if running else None,
            "command": _run["label"] if running else None,
        })


@app.route("/stream")
def stream():
    def _events():
        idx = 0
        while True:
            with _run["lock"]:
                chunk = _run["events"][idx:]
                idx = len(_run["events"])
                finished = _run["done"] and not chunk
            for etype, payload in chunk:
                yield f"event: {etype}\ndata: {payload}\n\n"
                if etype == "done":
                    return
            if finished:
                yield "event: done\ndata: \n\n"
                return
            time.sleep(0.25)

    return Response(
        _events(),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5050"))
    app.run(host="127.0.0.1", port=port, threaded=True)
