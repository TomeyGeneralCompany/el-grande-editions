"""End-to-end tests for El Grande modular $39 editions & $119 Complete Suite."""

from __future__ import annotations

import base64
from contextlib import closing
import http.client
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import editions  # noqa: E402
import license_guard  # noqa: E402
import shop_ui  # noqa: E402


class TestElGrandeEditions(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="elg-editions-test-"))
        self.orig_env = dict(os.environ)
        self.orig_hw = license_guard._collect_hardware_signals
        self.vendor_seed = secrets.token_bytes(32)
        self.vendor_pub = license_guard.ed25519_public_key(self.vendor_seed)
        os.environ["EL_GRANDE_VENDOR_PUBKEY_HEX"] = self.vendor_pub.hex()
        os.environ["EL_GRANDE_LICENSE_FILE"] = str(self.tmp / "license.key")
        os.environ["ABD_DB"] = str(self.tmp / "tickets.sqlite3")
        os.environ["EL_GRANDE_REQUIRE_LICENSE"] = "0"
        os.environ.pop("EL_GRANDE_EDITION", None)
        license_guard._collect_hardware_signals = lambda: {
            "machine_id": "test-machine-editions-001",
            "board_serial": "SN-EDITION-1",
            "root_uuid": "UUID-EDITION-1",
            "mac": "11:22:33:44:55:66",
            "arch": "x86_64",
        }

    def tearDown(self):
        license_guard._collect_hardware_signals = self.orig_hw
        os.environ.clear()
        os.environ.update(self.orig_env)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_catalog_pricing_and_upgrade_credit_math(self):
        self.assertEqual(len(editions.ALL_MODULES), 5)
        self.assertEqual(editions.STANDALONE_PRICE_USD, 39)
        self.assertEqual(editions.SUITE_PRICE_USD, 119)
        self.assertEqual(editions.combined_standalone_price_usd(), 195)
        self.assertEqual(editions.suite_savings_usd(), 76)
        self.assertEqual(editions.upgrade_to_suite_price_usd(["pos"]), 80)
        self.assertEqual(editions.upgrade_to_suite_price_usd(["pos", "bank_ledger"]), 41)
        self.assertEqual(editions.upgrade_to_suite_price_usd(["pos", "bank_ledger", "shop_desk"]), 2)
        self.assertEqual(editions.upgrade_to_suite_price_usd(editions.ALL_MODULES), 0)
        self.assertEqual(editions.required_services_for_modules(["pos"]), ("desk",))
        self.assertEqual(editions.required_services_for_modules(["bank_ledger"]), ("desk",))
        self.assertEqual(editions.required_services_for_modules(["dialer"]), ("desk", "outreach"))
        self.assertEqual(editions.required_services_for_modules(["outreach"]), ("qwen-controller", "desk", "outreach"))

    def test_covenant_integrity_preserved(self):
        ok, digest, broken = license_guard.verify_covenant_integrity()
        self.assertTrue(ok, f"Broken covenant modules: {broken}")
        self.assertEqual(digest, license_guard.EXPECTED_COVENANT_SHA256)

    def test_signed_entitlements_fail_closed_and_tamper_rejected(self):
        mid = license_guard.machine_id()
        pos_key = license_guard.mint_license_key(
            self.vendor_seed.hex(),
            target_machine_id=mid,
            licensee="Corner Market POS",
            order_id="ORD-POS-39",
            edition="pos",
        )
        ver = license_guard.verify_license_key(pos_key, expected_machine_id=mid)
        self.assertTrue(ver["ok"])
        self.assertEqual(ver["edition"], "pos")
        self.assertEqual(ver["entitlements"], ["pos"])

        # Tampering with payload entitlements MUST fail signature check
        parts = pos_key.split(".")
        tampered_payload = json.loads(base64.urlsafe_b64decode(parts[1] + "==").decode("utf-8"))
        tampered_payload["entitlements"] = list(editions.ALL_MODULES)
        tampered_b64 = base64.urlsafe_b64encode(
            json.dumps(tampered_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).rstrip(b"=").decode("ascii")
        tampered_key = f"ELG1.{tampered_b64}.{parts[2]}"
        bad = license_guard.verify_license_key(tampered_key, expected_machine_id=mid)
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["code"], "ERR-LICENSE-FORGED")

        # Activate POS-only key into config file; env override EL_GRANDE_EDITION=suite MUST NOT expand access
        Path(os.environ["EL_GRANDE_LICENSE_FILE"]).write_text(pos_key + "\n", encoding="utf-8")
        os.environ["EL_GRANDE_EDITION"] = "suite"
        ent = license_guard.active_entitlements(None)
        self.assertEqual(ent["source"], "license")
        self.assertEqual(ent["edition"], "pos")
        self.assertEqual(ent["modules"], ["pos"])
        self.assertFalse(ent["is_suite"])
        self.assertEqual(ent["upgrade_price_usd"], 80)

    def test_legacy_key_without_entitlements_unlocks_full_suite(self):
        mid = license_guard.machine_id()
        legacy_payload = {
            "v": 1,
            "product": "el-grande",
            "type": "perpetual-single-machine",
            "machine_id": mid,
            "licensee": "Legacy Buyer",
            "order_id": "ORD-OLD-1",
            "issued_at": "2026-01-01T00:00:00+00:00",
        }
        payload_bytes = json.dumps(legacy_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        sig = license_guard.ed25519_sign(
            self.vendor_seed,
            license_guard._signing_message(payload_bytes, license_guard.EXPECTED_COVENANT_SHA256),
        )
        legacy_key = f"ELG1.{license_guard._b64u_encode(payload_bytes)}.{license_guard._b64u_encode(sig)}"
        res = license_guard.verify_license_key(legacy_key, expected_machine_id=mid)
        self.assertTrue(res["ok"])
        self.assertEqual(res["edition"], "suite")
        self.assertEqual(res["entitlements"], list(editions.ALL_MODULES))

    def test_cli_mint_and_profile_generator(self):
        mid = license_guard.machine_id()
        seed_file = self.tmp / "vendor.seed"
        seed_file.write_text(self.vendor_seed.hex() + "\n", encoding="utf-8")
        tool = ROOT / "tools" / "el_grande_license_tool.py"

        # Mint custom 2-app bundle via CLI
        proc = subprocess.run(
            [
                sys.executable, str(tool),
                "--seed-file", str(seed_file),
                "--mint",
                "--machine-id", mid,
                "--customer", "Two App Shop",
                "--order", "ORD-2APP",
                "--modules", "pos,bank_ledger",
            ],
            capture_output=True, text=True, check=True,
        )
        key = proc.stdout.strip()
        ver = license_guard.verify_license_key(key, expected_machine_id=mid)
        self.assertTrue(ver["ok"])
        self.assertEqual(ver["edition"], "custom")
        self.assertEqual(ver["entitlements"], ["pos", "bank_ledger"])

        # Profile generator produces all 6 branded profiles
        out_dir = self.tmp / "dist-editions"
        subprocess.run(
            [
                sys.executable, str(ROOT / "packaging" / "build_editions.py"),
                "--generate-profiles",
                "--output-dir", str(out_dir),
            ],
            capture_output=True, text=True, check=True,
        )
        for slug in ("outreach", "dialer", "pos", "shop-desk", "bank-ledger", "suite"):
            prof = out_dir / f"el-grande-{slug}"
            self.assertTrue((prof / "edition.env").is_file())
            self.assertTrue((prof / "manifest.json").is_file())
            self.assertTrue((prof / f"el-grande-{slug}.desktop").is_file())

    def test_route_mapping_and_sidebar_filtering(self):
        # Desk route mappings
        self.assertEqual(editions.required_module_for_desk_path("/pos"), "pos")
        self.assertEqual(editions.required_module_for_desk_path("/pos/api/checkout"), "pos")
        self.assertEqual(editions.required_module_for_desk_path("/bank"), "bank_ledger")
        self.assertEqual(editions.required_module_for_desk_path("/owner-vault"), "bank_ledger")
        self.assertEqual(editions.required_module_for_desk_path("/reports/accountant"), "bank_ledger")
        self.assertEqual(editions.required_module_for_desk_path("/work-orders"), "shop_desk")
        self.assertEqual(editions.required_module_for_desk_path("/inventory"), "shop_desk")
        self.assertEqual(editions.required_module_for_desk_path("/recurring"), "shop_desk")
        self.assertIsNone(editions.required_module_for_desk_path("/license"))
        self.assertIsNone(editions.required_module_for_desk_path("/settings"))

        # Outreach vs Dialer route mappings
        self.assertEqual(editions.required_module_for_outreach_path("/dialer"), "dialer")
        self.assertEqual(editions.required_module_for_outreach_path("/api/dialer/status"), "dialer")
        self.assertEqual(editions.required_module_for_outreach_path("/prospects"), "outreach")
        self.assertEqual(editions.required_module_for_outreach_path("/outreach"), "outreach")
        self.assertEqual(editions.required_module_for_outreach_path("/api/prospects/discover"), "outreach")

        # Dynamic sidebar hides non-entitled modules in POS-only mode
        os.environ["EL_GRANDE_EDITION"] = "pos"
        html_pos = shop_ui.page_shell("<p>POS content</p>")
        self.assertIn('href="/pos"', html_pos)
        self.assertIn('href="/license"', html_pos)
        self.assertIn("Upgrade to Full Suite ($80)", html_pos)
        self.assertNotIn('href="/bank"', html_pos)
        self.assertNotIn('href="/work-orders"', html_pos)
        self.assertNotIn("/dialer", html_pos)
        self.assertNotIn("/prospects", html_pos)

    def test_live_desk_http_edition_gating_and_inplace_suite_upgrade(self):
        try:
            import desk
        except ModuleNotFoundError as exc:
            self.skipTest(f"Optional Desk dependency missing in environment: {exc}")

        orig_db = desk.DB
        desk.DB = Path(os.environ["ABD_DB"])
        os.environ["EL_GRANDE_SETUP_COMPLETE"] = "1"
        os.environ["ABD_DASHBOARD_PASSWORD"] = ""
        os.environ["EL_GRANDE_REQUIRE_LICENSE"] = "1"
        desk.init()

        mid = license_guard.machine_id()
        pos_key = license_guard.mint_license_key(
            self.vendor_seed.hex(),
            target_machine_id=mid,
            licensee="Live POS Shop",
            order_id="ORD-LIVE-POS",
            edition="pos",
        )
        suite_key = license_guard.mint_license_key(
            self.vendor_seed.hex(),
            target_machine_id=mid,
            licensee="Live POS Shop",
            order_id="ORD-LIVE-UPGRADE",
            edition="suite",
        )
        with closing(desk.db()) as con, con:
            license_guard.activate_license(con, pos_key)

        server = desk.ThreadingHTTPServer(("127.0.0.1", 0), desk.Handler)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            def get(path: str):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                c.request("GET", path, headers={"Host": f"127.0.0.1:{port}"})
                r = c.getresponse()
                body = r.read().decode("utf-8", errors="replace")
                hdrs = dict(r.getheaders())
                c.close()
                return r.status, body, hdrs

            # POS is allowed; '/' redirects cleanly to /pos; Bank & Work Orders return 403 upgrade page
            st_pos, body_pos, _ = get("/pos")
            self.assertEqual(st_pos, 200)
            self.assertIn("Upgrade to Full Suite ($80)", body_pos)

            st_root, _, hdrs_root = get("/")
            self.assertEqual(st_root, 303)
            self.assertEqual(hdrs_root.get("Location"), "/pos")

            st_bank, body_bank, _ = get("/bank")
            self.assertEqual(st_bank, 403)
            self.assertIn("MODULE NOT INCLUDED IN CURRENT EDITION", body_bank)
            self.assertIn("$80", body_bank)

            st_wo, _, _ = get("/work-orders")
            self.assertEqual(st_wo, 403)

            st_lic, body_lic, _ = get("/license")
            self.assertEqual(st_lic, 200)
            self.assertIn("1 of 5 apps unlocked", body_lic)

            # In-place upgrade to Full Suite unlocks /bank & /work-orders immediately
            with closing(desk.db()) as con, con:
                license_guard.activate_license(con, suite_key)

            st_bank2, _, _ = get("/bank")
            self.assertEqual(st_bank2, 200)
            st_wo2, _, _ = get("/work-orders")
            self.assertEqual(st_wo2, 200)
        finally:
            server.shutdown()
            server.server_close()
            desk.DB = orig_db




class FailClosedAndInstallerEnforcementTests(unittest.TestCase):
    def test_outreach_theme_fails_closed_when_license_guard_errors(self):
        root = Path(__file__).resolve().parents[2]
        outreach_dir = str(root / "outreach")
        if outreach_dir not in sys.path:
            sys.path.insert(0, outreach_dir)
        from unittest.mock import patch
        from webui import theme

        with patch.dict(sys.modules, {"license_guard": None}):
            ent = theme._active_edition_state()
            sidebar = theme._sidebar_html("prospects")
        self.assertEqual(ent["edition"], "locked")
        self.assertEqual(ent["modules"], [])
        self.assertFalse(ent["is_suite"])
        self.assertIn("/license", ent["home_url"])
        self.assertNotIn("Point of Sale", sidebar)
        self.assertNotIn("Bank Ledger", sidebar)
        self.assertIn("Upgrade to Full Suite", sidebar)

    def test_installers_enforce_require_license(self):
        root = Path(__file__).resolve().parents[2]
        desk_svc = (root / "packaging" / "el-grande-desk.service").read_text(encoding="utf-8")
        outreach_svc = (root / "packaging" / "el-grande-outreach.service").read_text(encoding="utf-8")
        build_deb = (root / "packaging" / "build-deb.sh").read_text(encoding="utf-8")
        build_cros = (root / "packaging" / "build-chromeos-deb.sh").read_text(encoding="utf-8")
        spec = (root / "packaging" / "el-grande.spec").read_text(encoding="utf-8")
        iss = (root / "packaging" / "windows" / "el-grande.iss").read_text(encoding="utf-8")

        self.assertIn("Environment=EL_GRANDE_REQUIRE_LICENSE=1", desk_svc)
        self.assertNotIn("EL_GRANDE_REQUIRE_LICENSE=0", desk_svc)
        self.assertIn("Environment=EL_GRANDE_REQUIRE_LICENSE=1", outreach_svc)
        self.assertIn("EL_GRANDE_REQUIRE_LICENSE=1", build_deb)
        self.assertIn("EL_GRANDE_REQUIRE_LICENSE=1", build_cros)
        self.assertIn("EL_GRANDE_REQUIRE_LICENSE=1", spec)
        self.assertIn("edition.env", iss)


if __name__ == "__main__":
    unittest.main()
