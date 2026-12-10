"""Run the existing El Grande Python desk inside a private Android process."""
import logging
import os
import secrets
import sys
import time
import types
from decimal import Decimal
from pathlib import Path
from threading import Thread

_server_started = False
log = logging.getLogger("el-grande.mobile")


def _configure_android_ca_bundle(ca_bundle: Path) -> None:
    """Point Python OpenSSL (smtplib, imaplib, urllib, httpx) at Android's exported CA roots."""
    deadline = time.monotonic() + 2.5
    while time.monotonic() < deadline:
        if ca_bundle.is_file() and ca_bundle.stat().st_size > 1000:
            os.environ["SSL_CERT_FILE"] = str(ca_bundle)
            return
        time.sleep(0.1)
    if ca_bundle.is_file() and ca_bundle.stat().st_size > 1000:
        os.environ["SSL_CERT_FILE"] = str(ca_bundle)
        return
    try:
        import certifi
        os.environ.setdefault("SSL_CERT_FILE", certifi.where())
    except Exception:
        pass


def _load_saved_desk_env(env_path: Path) -> None:
    """Hydrate saved Gmail, Outreach, and Qwen settings before booting local servers."""
    if not env_path.is_file():
        return
    try:
        from dotenv import load_dotenv
        load_dotenv(env_path, override=False)
    except Exception:
        try:
            for line in env_path.read_text(encoding="utf-8").splitlines():
                if "=" in line and not line.lstrip().startswith("#"):
                    key, _, val = line.partition("=")
                    key = key.strip()
                    if key:
                        os.environ.setdefault(key, val.strip())
        except OSError:
            pass


def _android_autopilot_loop() -> None:
    """Run Outreach autopilot every 15 minutes on Android when enabled in Settings."""
    time.sleep(45)
    while True:
        try:
            import office_settings
            saved = office_settings.existing()
            enabled = str(
                saved.get("OUTREACH_AUTOSEND_ENABLED")
                or os.environ.get("OUTREACH_AUTOSEND_ENABLED")
                or "0"
            ).strip() == "1"
            if enabled:
                os.environ["OUTREACH_AUTOSEND_ENABLED"] = "1"
                import automatic_sender
                automatic_sender.main()
        except Exception:
            log.exception("Android autopilot background pass failed")
        time.sleep(900)


def _android_invoice_adapter(home):
    """Use the Android PDF engine without depending on native ReportLab wheels."""
    from java import jclass
    module = types.ModuleType("invoice_pdf")
    directory = Path(home) / "invoices"

    def create(ticket, completed, root=None):
        if not ticket["finalized_at"]:
            raise ValueError("A finalized bill is required before issuing a PDF")
        total = Decimal(str(ticket["bill_total"]))
        if not total.is_finite() or total < 0 or (completed is not None and
                total != Decimal(str(completed["actual_invoice"]))):
            raise ValueError("Customer invoice does not agree with final bill")
        target = Path(root) / ("ABD-%06d.pdf" % ticket["id"]) if root else directory / ("ABD-%06d.pdf" % ticket["id"])
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            description = (completed["work_performed"] if completed is not None else
                           ticket["notes"] or "Service as recorded on the job ticket")
            biz_name = "WALT"
            biz_sub = ""
            try:
                import office_settings
                saved_cfg = office_settings.existing()
                raw_biz = str(saved_cfg.get("OUTREACH_BUSINESS_NAME") or os.environ.get("OUTREACH_BUSINESS_NAME") or "").strip()
                if raw_biz:
                    biz_name = raw_biz
                parts = [
                    str(saved_cfg.get("OUTREACH_TITLE") or "").strip(),
                    str(saved_cfg.get("OUTREACH_LOCATION") or "").strip(),
                ]
                biz_sub = "  |  ".join(p for p in parts if p)
            except Exception:
                pass
            jclass("com.tomeygeneral.elgrande.AndroidPdf").render(
                str(target), int(ticket["id"]), str(ticket["customer"] or "Customer"),
                str(ticket["phone"] or ""), str(ticket["location"] or ""),
                str(ticket["machine"] or ""), str(ticket["service"] or "Repair service"),
                str(ticket["problem"] or ""), str(description or ""), format(total, ".2f"),
                str(ticket["finalized_at"]), biz_name, biz_sub)
        return target
    module.ROOT = directory
    module.create = create
    sys.modules["invoice_pdf"] = module


def start(home, token, edition="suite", android_id=""):
    global _server_started
    if _server_started:
        return "running"
    if not token or len(token) < 32:
        raise ValueError("Missing private app session")
    home = str(Path(home).resolve())
    os.environ["HOME"] = home
    # The outreach inbox/campaign UI is a separate local Flask service. Keep
    # its database and exports in the app's private storage, and make it read
    # the same locally saved Gmail settings as the shop desk.
    outreach_home = Path(home) / "outreach"
    outreach_home.mkdir(parents=True, exist_ok=True)
    env_file = Path(home) / ".config" / "el-grande" / "desk.env"
    os.environ["OUTLEAD_HOME"] = str(outreach_home)
    os.environ["OUTLEAD_ENV_FILE"] = str(env_file)
    os.environ["OUTREACH_WEBUI_DIR"] = str(outreach_home / "webui")
    clean_edition = str(edition or "suite").strip().lower() or "suite"
    clean_android_id = str(android_id or "").strip()
    os.environ["EL_GRANDE_EMBEDDED"] = "1"
    os.environ["EL_GRANDE_EDITION"] = clean_edition
    os.environ["EL_GRANDE_REQUIRE_LICENSE"] = "1"
    if clean_android_id:
        os.environ["EL_GRANDE_ANDROID_ID"] = clean_android_id
    os.environ["PORT"] = "5050"

    ca_bundle = Path(home) / "ollama" / "cacerts.pem"
    os.environ["EL_GRANDE_CA_BUNDLE"] = str(ca_bundle)
    _configure_android_ca_bundle(ca_bundle)
    _load_saved_desk_env(env_file)
    # Commercial APK invariant: saved desk.env can never disable licensing, spoof edition, or override device ID
    os.environ["EL_GRANDE_EDITION"] = clean_edition
    os.environ["EL_GRANDE_REQUIRE_LICENSE"] = "1"
    if clean_android_id:
        os.environ["EL_GRANDE_ANDROID_ID"] = clean_android_id

    # Restore the local Qwen controller on Android. The Android activity starts
    # El Grande's bundled Ollama foreground service; El Grande owns the
    # authenticated controller and its durable task database just as on desktop.
    saved_model = os.environ.get("EL_GRANDE_QWEN_MODEL", "").strip()
    if saved_model not in {"qwen3:0.6b", "qwen3:1.7b", "qwen3:4b", "qwen3:8b"}:
        os.environ["EL_GRANDE_QWEN_MODEL"] = "qwen3:4b"
    os.environ["EL_GRANDE_OLLAMA_URL"] = "http://127.0.0.1:11434/api/chat"
    os.environ["EL_GRANDE_OLLAMA_RUNTIME_STATUS"] = str(Path(home) / "ollama" / "runtime" / "status.txt")
    os.environ["EL_GRANDE_OLLAMA_MODELS"] = str(Path(home) / ".ollama" / "models")
    # Match mobile RAM budget (4096 ctx + half-core threads) without touching controller stage gates
    os.environ.setdefault("EL_GRANDE_QWEN_NUM_CTX", "4096")
    os.environ.setdefault("EL_GRANDE_QWEN_NUM_THREADS", str(min(4, max(2, (os.cpu_count() or 4) // 2))))
    os.environ["EL_GRANDE_CONTROLLER_BIND"] = "127.0.0.1"
    os.environ["EL_GRANDE_CONTROLLER_PORT"] = "8766"
    os.environ["EL_GRANDE_CONTROLLER_URL"] = "http://127.0.0.1:8766"
    os.environ["EL_GRANDE_CONTROLLER_TOKEN"] = token
    os.environ["EL_GRANDE_CONTROLLER_DB"] = str(Path(home) / "data" / "qwen-controller.sqlite3")
    os.environ["ABD_DB"] = str(Path(home) / "data" / "tickets.sqlite3")
    os.environ["ABD_BIND"] = "127.0.0.1"
    os.environ["ABD_PORT"] = "8765"
    os.environ.pop("ABD_DASHBOARD_PASSWORD", None)
    _android_invoice_adapter(home)

    import desk
    original_auth = desk.Handler.auth

    def private_auth(handler):
        # Other local Android apps can reach loopback. Require a per-launch
        # random browser session for every page and every mutation.
        cookie = handler.headers.get("Cookie", "")
        values = [p.strip().partition("=") for p in cookie.split(";")]
        supplied = next((v for name, _, v in values if name == "eg_session"), "")
        if not secrets.compare_digest(supplied, token):
            handler.response_headers(403, "text/plain")
            handler.wfile.write(b"Private El Grande session required")
            return False
        return original_auth(handler)

    desk.Handler.auth = private_auth
    Thread(target=desk.main, name="el-grande-local-server", daemon=True).start()
    import qwen_controller_server
    Thread(target=qwen_controller_server.main, name="el-grande-qwen-controller", daemon=True).start()
    # Start the actual outreach app in the same Android process. Its inbox,
    # drafts, and email actions stay on-device and use SMTP/IMAP directly;
    # they must not be handed to an external browser.
    from webui.app import app as outreach_app
    Thread(
        target=lambda: outreach_app.run(
            host="127.0.0.1", port=5050, debug=False, use_reloader=False, threaded=True
        ),
        name="el-grande-outreach-server",
        daemon=True,
    ).start()
    Thread(
        target=_android_autopilot_loop,
        name="el-grande-android-autopilot",
        daemon=True,
    ).start()
    _server_started = True
    return "started"
