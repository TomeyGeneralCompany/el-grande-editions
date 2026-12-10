#!/usr/bin/env python3
"""Cross-platform smoke test for built Windows, macOS, and ChromeOS El Grande binaries."""

from __future__ import annotations

import json as _json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import urllib.error as _uerr
import urllib.request


def _fetch(url: str, timeout: float = 10.0) -> tuple[int, bytes]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.status, resp.read()
    except _uerr.HTTPError as exc:
        return exc.code, exc.read()


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: smoke_desktop.py <executable> [args...]", file=sys.stderr)
        return 2
    cmd = sys.argv[1:]
    # Frozen installers (.exe / .app) and explicitly locked runs must enforce EL_GRANDE_REQUIRE_LICENSE=1.
    expect_locked = (
        os.environ.get("EL_GRANDE_REQUIRE_LICENSE", "").strip().lower() in ("1", "true", "yes")
        or Path(cmd[0]).name.lower().startswith("elgrande")
        or "el-grande-chromeos" in Path(cmd[0]).name.lower()
    )
    with tempfile.TemporaryDirectory() as td:
        env = {**os.environ, "HOME": td, "USERPROFILE": td, "LOCALAPPDATA": td}
        proc = subprocess.Popen(cmd, env=env)
        try:
            deadline = time.monotonic() + 35.0
            ready = False
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    raise RuntimeError(f"El Grande exited early with code {proc.returncode}")
                try:
                    s1, _ = _fetch("http://127.0.0.1:8765/health", timeout=2.0)
                    s2, _ = _fetch("http://127.0.0.1:5050/health", timeout=2.0)
                    if s1 == 200 and s2 == 200:
                        ready = True
                        break
                except Exception:
                    pass
                time.sleep(0.5)
            if not ready:
                log_file = Path(td) / ".local" / "share" / "el-grande" / "desktop.log"
                if log_file.is_file():
                    print("--- desktop.log ---", file=sys.stderr)
                    print(log_file.read_text(encoding="utf-8", errors="replace"), file=sys.stderr)
                raise RuntimeError("Timed out waiting for El Grande desktop servers (:8765 and :5050)")

            for url in (
                "http://127.0.0.1:8765/health",
                "http://127.0.0.1:8765/ready",
                "http://127.0.0.1:8765/brand/tomey.png",
                "http://127.0.0.1:8765/brand/walt.png",
                "http://127.0.0.1:8765/brand/tomey-seal.png",
                "http://127.0.0.1:5050/health",
                "http://127.0.0.1:5050/brand/logo.png",
                "http://127.0.0.1:5050/brand/walt.png",
                "http://127.0.0.1:5050/brand/tomey-seal.png",
            ):
                status, body = _fetch(url, timeout=10.0)
                assert status == 200 and len(body) > 0, f"Bad response from {url}: {status}"
                print(f"SMOKE OK {url} -> {status} ({len(body)} bytes)")

            expected_protected_status = 403 if expect_locked else 200
            for url in (
                "http://127.0.0.1:8765/",
                "http://127.0.0.1:8765/settings/templates",
                "http://127.0.0.1:5050/prospects",
                "http://127.0.0.1:5050/dialer",
            ):
                status, body = _fetch(url, timeout=10.0)
                assert status == expected_protected_status and len(body) > 0, (
                    f"Unexpected status from {url}: got {status}, expected {expected_protected_status}"
                )
                print(f"SMOKE OK {url} -> {status} ({len(body)} bytes)")

            if expected_protected_status == 200:
                from urllib.parse import urlencode as _urlencode
                save_body = _urlencode({
                    "SMTP_EMAIL": "smoke@example.com",
                    "SMTP_APP_PASSWORD": "abcd efgh ijkl mnop",
                    "SMTP_HOST": "smtp.gmail.com",
                    "SMTP_PORT": "587",
                    "IMAP_HOST": "imap.gmail.com",
                    "IMAP_PORT": "993",
                    "OUTREACH_FROM_NAME": "Smoke Test",
                    "OUTREACH_BUSINESS_NAME": "Smoke Shop",
                    "OUTREACH_AUTOSEND_ENABLED": "0",
                }).encode("utf-8")
                save_req = urllib.request.Request(
                    "http://127.0.0.1:8765/settings/save-outreach",
                    data=save_body,
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                    method="POST",
                )
                with urllib.request.urlopen(save_req, timeout=10) as save_resp:
                    save_html = save_resp.read().decode("utf-8", errors="replace")
                    assert save_resp.status == 200, f"Unexpected save-outreach status: {save_resp.status}"
                    assert "status=outreach-saved" in save_resp.geturl(), f"Expected outreach-saved redirect, got {save_resp.geturl()}"
                    assert "Email outreach settings saved" in save_html, "Missing outreach-saved confirmation text"
                    print(f"SMOKE OK POST /settings/save-outreach -> {save_resp.geturl()}")

            token_file = Path(td) / ".config" / "el-grande" / "qwen-controller.token"
            token = token_file.read_text(encoding="utf-8").strip()
            req = urllib.request.Request(
                "http://127.0.0.1:8766/health",
                headers={"Authorization": f"Bearer {token}"},
            )
            try:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    payload = _json.loads(resp.read().decode("utf-8"))
                    print(f"SMOKE OK http://127.0.0.1:8766/health -> {resp.status} {payload}")
            except _uerr.HTTPError as exc:
                # 503 is expected on CI runners without Ollama installed — confirms auth & JSON controller is live
                assert exc.code == 503, f"Unexpected controller status: {exc.code}"
                payload = _json.loads(exc.read().decode("utf-8"))
                assert "ollama_ok" in payload or "model" in payload, f"Unexpected payload: {payload}"
                print("SMOKE OK http://127.0.0.1:8766/health -> 503 (controller live, Ollama not installed on CI)")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
    print("ALL DESKTOP SMOKE CHECKS PASSED!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
