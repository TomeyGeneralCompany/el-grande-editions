#!/usr/bin/env python3
"""End-to-end commercial guard & edition-gate verifier for all 6 WALT editions.

Verifies:
  1. Scripture Covenant Dead Man's Switch (all 7 anchors + canonical SHA-256).
  2. Fail-closed commercial lockout (EL_GRANDE_REQUIRE_LICENSE=1) on both Desk (:8765)
     and Outreach/Dialer (:5050) while keeping /health and /brand/* reachable.
  3. Per-edition signed Ed25519 ELG1 activation & cross-module isolation across ALL 6
     commercial editions: outreach, dialer, pos, shop_desk, bank_ledger, suite.
  4. Env-escalation immunity (setting EL_GRANDE_EDITION=suite cannot expand a $39 key).
  5. Anti-tamper signature check (ERR-LICENSE-FORGED) and hardware binding (ERR-HW-MISMATCH).
  6. Gumroad product ID mapping for all 6 SKUs + fail-closed unknown ID rejection.
  7. Optional CLI artifact verification (--check-edition-env, --check-deb).
"""

from __future__ import annotations

import base64
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
DESK_DIR = ROOT / "integrations" / "all_by_devoll"
OUTREACH_DIR = ROOT / "outreach"

for _p in (str(OUTREACH_DIR), str(DESK_DIR), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _check_edition_env_file(env_path: Path, expected_sku: str) -> None:
    if not env_path.is_file():
        raise AssertionError(f"Missing edition.env: {env_path}")
    pairs: dict[str, str] = {}
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        pairs[k.strip()] = v.strip()
    if pairs.get("EL_GRANDE_EDITION") != expected_sku:
        raise AssertionError(
            f"{env_path}: expected EL_GRANDE_EDITION={expected_sku!r}, got {pairs.get('EL_GRANDE_EDITION')!r}"
        )
    if pairs.get("EL_GRANDE_REQUIRE_LICENSE") != "1":
        raise AssertionError(
            f"{env_path}: expected EL_GRANDE_REQUIRE_LICENSE=1, got {pairs.get('EL_GRANDE_REQUIRE_LICENSE')!r}"
        )
    print(f"EDITION ENV OK: {env_path} -> edition={expected_sku}, require_license=1")


def _check_deb_package(deb_path: Path, expected_sku: str) -> None:
    if not deb_path.is_file():
        raise AssertionError(f"Missing .deb package: {deb_path}")
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        subprocess.run(["dpkg-deb", "-x", str(deb_path), str(root)], check=True)
        chromeos_env = root / "opt" / "el-grande-chromeos" / "edition.env"
        linux_env = root / "opt" / "el-grande" / "edition.env"
        if chromeos_env.is_file():
            _check_edition_env_file(chromeos_env, expected_sku)
            launcher = root / "usr" / "local" / "bin" / "el-grande-chromeos"
            ltxt = launcher.read_text(encoding="utf-8")
            assert "EL_GRANDE_REQUIRE_LICENSE=1" in ltxt, f"{deb_path}: missing license lock in launcher"
            assert expected_sku in ltxt, f"{deb_path}: missing edition {expected_sku} in launcher"
            brand_dir = root / "opt" / "el-grande-chromeos" / "integrations" / "all_by_devoll" / "brand"
        elif linux_env.is_file():
            _check_edition_env_file(linux_env, expected_sku)
            for svc in ("el-grande-desk.service", "el-grande-outreach.service"):
                stxt = (root / "usr" / "lib" / "systemd" / "user" / svc).read_text(encoding="utf-8")
                assert "Environment=EL_GRANDE_REQUIRE_LICENSE=1" in stxt, f"{deb_path}: {svc} missing license lock"
                assert "EnvironmentFile=-/opt/el-grande/edition.env" in stxt, f"{deb_path}: {svc} missing edition.env"
            brand_dir = root / "opt" / "el-grande" / "integrations" / "all_by_devoll" / "brand"
        else:
            raise AssertionError(f"{deb_path}: no edition.env found inside .deb")
        assert (brand_dir / "walt.png").is_file(), f"{deb_path}: missing brand/walt.png"
        assert (brand_dir / "tomey-seal.png").is_file(), f"{deb_path}: missing brand/tomey-seal.png"
    print(f"DEB PACKAGE GUARD OK: {deb_path.name} -> edition={expected_sku}")


def _http_req(url: str, *, method: str = "GET", form: dict[str, str] | None = None, origin: str = "") -> tuple[int, str]:
    data = urllib.parse.urlencode(form).encode("utf-8") if form is not None else None
    headers: dict[str, str] = {}
    if data is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    if origin:
        headers["Origin"] = origin
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", errors="replace")


def run_full_guard_suite() -> None:
    import editions
    import license_guard
    import desk

    # 1. Scripture Covenant Dead Man's Switch
    cov_ok, cov_digest, broken = license_guard.verify_covenant_integrity()
    assert cov_ok, f"Covenant integrity FAILED! broken={broken} digest={cov_digest}"
    assert cov_digest == license_guard.EXPECTED_COVENANT_SHA256, (
        f"Unexpected covenant digest {cov_digest} != {license_guard.EXPECTED_COVENANT_SHA256}"
    )
    print(f"GUARD OK [1/6]: Scripture Covenant Integrity verified ({cov_digest[:16]}...)")

    # Generate an ephemeral Ed25519 vendor keypair for test signing/verification
    seed = secrets.token_bytes(32)
    pub_hex = license_guard.ed25519_public_key(seed).hex()

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        old_env = dict(os.environ)
        try:
            os.environ["HOME"] = str(tmp)
            os.environ["EL_GRANDE_LICENSE_FILE"] = str(tmp / ".config" / "el-grande" / "license.key")
            os.environ["EL_GRANDE_REQUIRE_LICENSE"] = "1"
            os.environ["EL_GRANDE_VENDOR_PUBKEY_HEX"] = pub_hex
            os.environ["OUTLEAD_HOME"] = str(tmp / "outreach")
            os.environ["OUTLEAD_ENV_FILE"] = str(tmp / "desk.env")
            os.environ["EL_GRANDE_EMBEDDED"] = "1"
            os.environ.pop("ABD_DASHBOARD_PASSWORD", None)
            (tmp / "outreach").mkdir(parents=True, exist_ok=True)

            # Boot real Desk HTTP server on an ephemeral port
            db_path = tmp / "tickets.sqlite3"
            os.environ["ABD_DB"] = str(db_path)
            desk.DB = db_path
            desk.init()
            server = ThreadingHTTPServer(("127.0.0.1", 0), desk.Handler)
            port = server.server_address[1]
            base = f"http://127.0.0.1:{port}"
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()

            from webui.app import app as outreach_app
            outreach_client = outreach_app.test_client()

            try:
                # 0. Vendor public key must NOT be the public RFC 8032 test vector
                assert license_guard.DEFAULT_VENDOR_PUBLIC_KEY_HEX != (
                    "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a"
                ), "DEFAULT_VENDOR_PUBLIC_KEY_HEX is still the public RFC 8032 test key!"

                # 2. Unactivated fail-closed lockout
                for p in ("/health", "/ready", "/brand/walt.png", "/brand/tomey-seal.png"):
                    code, _ = _http_req(base + p)
                    assert code == 200, f"Unactivated Desk {p} expected 200, got {code}"
                for p in ("/", "/pos", "/bank", "/owner-vault", "/inventory", "/work-orders"):
                    code, body = _http_req(base + p)
                    assert code == 403, f"Unactivated Desk {p} expected 403 lockout, got {code}"
                    assert "ERR-UNACTIVATED" in body, f"Unactivated Desk {p} missing ERR-UNACTIVATED"

                for p in ("/health", "/brand/walt.png", "/brand/tomey-seal.png"):
                    r = outreach_client.get(p)
                    assert r.status_code == 200, f"Unactivated Outreach {p} expected 200, got {r.status_code}"
                for p in ("/", "/prospects", "/dialer", "/outreach", "/api/outreach/stats"):
                    r = outreach_client.get(p)
                    assert r.status_code == 403, f"Unactivated Outreach {p} expected 403 lockout, got {r.status_code}"
                print("GUARD OK [2/6]: Fail-closed lockout (403) enforced on Desk & Outreach when unactivated")

                # 3. Anti-tamper & hardware mismatch checks
                live_mid = license_guard.machine_id()
                valid_pos_key = license_guard.mint_license_key(
                    seed.hex(),
                    target_machine_id=live_mid,
                    licensee="Guard Test Shop",
                    order_id="ORD-POS-001",
                    edition="pos",
                )
                # Forge payload by escalating entitlements from ["pos"] -> all 5 modules while reusing signature
                p_prefix, p_b64, p_sig = valid_pos_key.split(".")
                pad = "=" * (-len(p_b64) % 4)
                forged_payload = json.loads(base64.urlsafe_b64decode(p_b64 + pad).decode("utf-8"))
                forged_payload["edition"] = "suite"
                forged_payload["entitlements"] = list(editions.ALL_MODULES)
                forged_b64 = base64.urlsafe_b64encode(
                    json.dumps(forged_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
                ).decode("ascii").rstrip("=")
                forged_key = f"{p_prefix}.{forged_b64}.{p_sig}"
                res_forged = license_guard.verify_license_key(forged_key, expected_machine_id=live_mid)
                assert not res_forged["ok"] and res_forged["code"] == "ERR-LICENSE-FORGED", (
                    f"Forged key not rejected properly: {res_forged}"
                )

                wrong_hw_key = license_guard.mint_license_key(
                    seed.hex(),
                    target_machine_id="ELG-HW-DEAD-BEEF-CAFE-BABE",
                    licensee="Copied USB Key",
                    order_id="ORD-HW-999",
                    edition="suite",
                )
                res_hw = license_guard.verify_license_key(wrong_hw_key, expected_machine_id=live_mid)
                assert not res_hw["ok"] and res_hw["code"] == "ERR-HW-MISMATCH", (
                    f"Wrong hardware key not rejected properly: {res_hw}"
                )
                print("GUARD OK [3/6]: Forged escalation (ERR-LICENSE-FORGED) & wrong-machine copy (ERR-HW-MISMATCH) blocked")

                # 4. Per-edition activation, env-escalation immunity & route isolation across ALL 6 editions
                all_editions = ("outreach", "dialer", "pos", "shop_desk", "bank_ledger", "suite")
                for sku in all_editions:
                    # Reset license DB + license file cleanly for each edition
                    lic_file = Path(os.environ["HOME"]) / ".config" / "el-grande" / "license.key"
                    if lic_file.exists():
                        lic_file.unlink()
                    con = sqlite3.connect(str(db_path))
                    con.execute("DELETE FROM software_license")
                    con.commit()
                    con.close()

                    # Deliberately set EL_GRANDE_EDITION=suite in env to prove env can NEVER bypass a $39 license!
                    os.environ["EL_GRANDE_EDITION"] = "suite"

                    key = license_guard.mint_license_key(
                        seed.hex(),
                        target_machine_id=live_mid,
                        licensee=f"Buyer ({sku})",
                        order_id=f"ORD-{sku.upper()}",
                        edition=sku,
                    )
                    code, _ = _http_req(
                        base + "/license/activate",
                        method="POST",
                        form={"license_key": key},
                        origin=base,
                    )
                    assert code in (200, 302, 303), f"[{sku}] /license/activate failed with HTTP {code}"

                    con = sqlite3.connect(str(db_path))
                    con.row_factory = sqlite3.Row
                    try:
                        ent = license_guard.active_entitlements(con)
                    finally:
                        con.close()

                    expected_mods = list(editions.EDITIONS[sku].modules)
                    assert ent["source"] == "license", f"[{sku}] unexpected source: {ent}"
                    assert ent["modules"] == expected_mods, f"[{sku}] expected {expected_mods}, got {ent['modules']}"
                    expected_upgrade = 0 if sku == "suite" else 119
                    assert ent["upgrade_price_usd"] == expected_upgrade, (
                        f"[{sku}] expected upgrade_price_usd={expected_upgrade}, got {ent['upgrade_price_usd']}"
                    )

                    # Verify Desk routes
                    desk_matrix = [
                        ("pos", "/pos"),
                        ("pos", "/payments.csv"),
                        ("bank_ledger", "/bank"),
                        ("bank_ledger", "/owner-vault"),
                        ("bank_ledger", "/reports/accountant"),
                        ("bank_ledger", "/reports/quickbooks.csv"),
                        ("bank_ledger", "/reports/year-end.csv"),
                        ("bank_ledger", "/export.csv"),
                        ("shop_desk", "/inventory"),
                        ("shop_desk", "/work-orders"),
                    ]
                    for req_mod, path in desk_matrix:
                        c, _ = _http_req(base + path)
                        if req_mod in expected_mods:
                            assert c == 200, f"[{sku}] Desk {path} should be UNLOCKED (200), got {c}"
                        else:
                            assert c == 403, f"[{sku}] Desk {path} should be BLOCKED (403), got {c}"

                    # Verify Outreach / Dialer Flask routes
                    outreach_matrix = [
                        ("outreach", "/outreach"),
                        ("outreach", "/api/outreach/stats"),
                        ("dialer", "/dialer"),
                        ("dialer", "/api/dialer/queue"),
                    ]
                    for req_mod, path in outreach_matrix:
                        r = outreach_client.get(path)
                        if req_mod in expected_mods:
                            assert r.status_code == 200, (
                                f"[{sku}] Outreach {path} should be UNLOCKED (200), got {r.status_code}"
                            )
                        else:
                            assert r.status_code == 403, (
                                f"[{sku}] Outreach {path} should be BLOCKED (403), got {r.status_code}"
                            )

                    print(f"  -> Edition [{sku:11s}] VERIFIED: unlocked={expected_mods}, all other modules 403")
                print("GUARD OK [4/6]: All 6 editions enforce exact module entitlements & resist EL_GRANDE_EDITION spoofing")

                # 5. Gumroad 6-SKU product ID routing
                fake_ids = {
                    "outreach": "gum_outreach_39",
                    "dialer": "gum_dialer_39",
                    "pos": "gum_pos_39",
                    "shop_desk": "gum_shopdesk_39",
                    "bank_ledger": "gum_bankledger_39",
                    "suite": "gum_suite_119",
                }
                os.environ["EL_GRANDE_GUMROAD_PRODUCT_IDS"] = json.dumps(fake_ids)
                for sku, pid in fake_ids.items():
                    assert license_guard.edition_for_gumroad_product_id(pid) == sku, (
                        f"Gumroad product_id mapping failed for {sku}"
                    )
                assert license_guard.edition_for_gumroad_product_id("unknown_id") is None
                print("GUARD OK [5/6]: Gumroad 6-SKU product_id routing verified (fail-closed on unknown IDs)")

                # 6. Verify Qwen controller stage gates are untouched
                import qwen_controller
                for sym in ("QwenController", "MAX_REVIEW_ATTEMPTS", "MAX_READ_CHUNKS", "MAX_FACTS_PER_READ", "MAX_FACTS_PER_WRITE"):
                    assert hasattr(qwen_controller, sym), f"qwen_controller missing stage-gate symbol {sym}"
                print("GUARD OK [6/6]: Local Qwen controller stage-gate module intact")
            finally:
                server.shutdown()
                server.server_close()
        finally:
            os.environ.clear()
            os.environ.update(old_env)

    print("ALL 6 COMMERCIAL EDITION GUARD & SECURITY CHECKS PASSED!")


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 3 and args[0] == "--check-edition-env":
        _check_edition_env_file(Path(args[1]), args[2])
        return 0
    if len(args) == 3 and args[0] == "--check-deb":
        _check_deb_package(Path(args[1]), args[2])
        return 0
    if not args:
        run_full_guard_suite()
        return 0
    print(
        "Usage:\n"
        "  verify_edition_guards.py\n"
        "  verify_edition_guards.py --check-edition-env <path> <sku>\n"
        "  verify_edition_guards.py --check-deb <path.deb> <sku>",
        file=sys.stderr,
    )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
