"""Hardware-Bound One-Time Licensing & Scripture Integrity Guard for El Grande.

Provides two layered anti-piracy protections designed for one-time ($99.99)
perpetual single-machine licenses:

1. Hardware-Locked Ed25519 Licensing (Zero External Dependencies):
   - Computes a deterministic local Machine ID (ELG-HW-XXXX-XXXX-XXXX-XXXX)
     from stable OS/hardware anchors (/etc/machine-id, DMI UUID/board serial,
     root filesystem UUID, MAC node, CPU arch) bound to the integrity seal.
   - Verifies offline Ed25519-signed license keys (ELG1.<payload>.<signature>).
   - ONLY the vendor's Ed25519 public key ships with El Grande; the private
     signing key stays offline in the vendor's minting workflow.
   - Copying an installed copy onto a flash drive and running it on another
     computer causes an immediate Hardware Mismatch lockout.

2. Load-Bearing Embedded Scripture Dead Man's Switch:
   - Seven KJV Bible verses are embedded across core El Grande modules
     (desk, owner_vault, pos_store, job_reports, office_settings, shop_ui,
     license_guard).
   - Their canonical SHA-256 digest is verified against both runtime attributes
     and on-disk source files AND is mixed into the hardware fingerprint and
     Ed25519 signature verification domain.
   - If an AI clone or unauthorized copy prunes, alters, or deletes any
     embedded scripture anchor, the Dead Man's Switch trips and locks out the
     software with a legal notice, purchase URL, and support appeal contact.
"""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import hmac
import html
import importlib
import json
import os
from pathlib import Path
import ipaddress
import platform
import re
import socket
import sys
import threading
from urllib.parse import urlencode, urlsplit
import urllib.error
import urllib.request
import uuid

# Load-bearing embedded scripture anchor (7 of 7)
_COVENANT_ANCHOR = (
    "2 Thessalonians 3:3 — But the Lord is faithful, who shall stablish you, and keep you from evil."
)

# Canonical registry of modules that carry load-bearing scripture anchors.
# Each module must define `_COVENANT_ANCHOR` AND retain the exact text on disk.
COVENANT_MODULES = (
    "desk",
    "owner_vault",
    "pos_store",
    "job_reports",
    "office_settings",
    "shop_ui",
    "license_guard",
)

# SHA-256 of the 7 canonical (module_name, _COVENANT_ANCHOR) pairs.
# Any alteration, pruning, or deletion of even one character trips the Dead Man's Switch.
EXPECTED_COVENANT_SHA256 = (
    "ca7048bbd6027454ed58e777b5b0e6fc0095749b685aacfd1e9012f7c08009e3"
)

# Default vendor Ed25519 public key (32 bytes hex). Replace with your own generated
# public key from `python3 tools/el_grande_license_tool.py --init-keys` before
# shipping commercial releases. Never place a private key in this file.
DEFAULT_VENDOR_PUBLIC_KEY_HEX = (
    "b935f54d6397ca34bdf74cf88a274281e7d86e83713af73ce0b3f5e998340474"
)

# Commercial license & support contact details (customizable via env or before build)
DEFAULT_PURCHASE_URL = "https://tomeygeneral.gumroad.com"
DEFAULT_LICENSE_PRICE = "$40/app standalone or $149 Complete Suite (one-time, no subscription)"
DEFAULT_SUPPORT_PHONE = ""
DEFAULT_SUPPORT_EMAIL = "tomeygeneral@gmail.com"
DEFAULT_INCIDENT_WEBHOOK_URL = ""  # Set to your HTTPS receiver (e.g. https://license.tomeygeneral.com/v1/license-incident)
APP_VERSION = "0.18.34"

LICENSE_FILE_DEFAULT = Path.home() / ".config" / "el-grande" / "license.key"

# Zero-server Gumroad License API configuration.
# Paste your 6 Gumroad product_id values here before cutting commercial builds
# (or override via EL_GRANDE_GUMROAD_PRODUCT_ID_<EDITION> / EL_GRANDE_GUMROAD_PRODUCT_IDS).
GUMROAD_VERIFY_URL = "https://api.gumroad.com/v2/licenses/verify"
GUMROAD_MAX_USES = 2
GUMROAD_PRODUCT_IDS: dict[str, str] = {
    "outreach": "dcril_hRl8-zNAEUl5SJzg==",      # 1. Lead Finder & AI Cold Emailer ($40, walt-outreach)
    "dialer": "",                                  # 2. Local Power Dialer ($40 standalone; included in suite)
    "pos": "kzsSpGqIppJ6rqxzo8aUxQ==",           # 3. Offline POS & PDF Invoicing ($40, walt-invoicing)
    "shop_desk": "1UecHpZGg3LVTx03BhP_uQ==",     # 4. Trades Shop Desk, Ticketing & Email Scanner ($40, walt-ticketing)
    "bank_ledger": "",                             # 5. Local Bank Ledger & Tax Export ($40 standalone; included in suite)
    "suite": "fp-4_o-iAw3HhV2jhskIKw==",         # 6. WALT Complete Suite ($149, walt-suite)
}
GUMROAD_PRODUCT_ID_ALIASES: dict[str, str] = {
    "y8puAbuBBWKusBYEelcJEw==": "shop_desk",       # walt-email-scanner -> bundled into shop_desk
}

DDL = """
CREATE TABLE IF NOT EXISTS software_license(
    id INTEGER PRIMARY KEY CHECK(id = 1),
    license_key TEXT NOT NULL DEFAULT '',
    machine_id TEXT NOT NULL DEFAULT '',
    licensee TEXT NOT NULL DEFAULT '',
    order_id TEXT NOT NULL DEFAULT '',
    issued_at TEXT NOT NULL DEFAULT '',
    activated_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS license_incidents(
    incident_id TEXT PRIMARY KEY,
    lockout_code TEXT NOT NULL,
    machine_id TEXT NOT NULL,
    copied_machine_id TEXT NOT NULL DEFAULT '',
    copied_licensee TEXT NOT NULL DEFAULT '',
    copied_order_id TEXT NOT NULL DEFAULT '',
    reported_at TEXT NOT NULL DEFAULT '',
    report_status TEXT NOT NULL DEFAULT '',
    appeal_submitted_at TEXT NOT NULL DEFAULT '',
    appeal_detail TEXT NOT NULL DEFAULT ''
);
"""


# ---------------------------------------------------------------------------
# Pure-Python RFC 8032 Ed25519 (stdlib only — zero third-party dependencies)
# ---------------------------------------------------------------------------

_P = 2**255 - 19
_L = 2**252 + 27742317777372353535851937790883648493
_D = (-121665 * pow(121666, _P - 2, _P)) % _P
_I = pow(2, (_P - 1) // 4, _P)


def _ed_xrecover(y: int) -> int:
    xx = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    x = pow(xx, (_P + 3) // 8, _P)
    if (x * x - xx) % _P != 0:
        x = (x * _I) % _P
    if x % 2 != 0:
        x = _P - x
    return x


_BY = (4 * pow(5, _P - 2, _P)) % _P
_BX = _ed_xrecover(_BY)
_B = (_BX % _P, _BY % _P, 1, (_BX * _BY) % _P)
_ZERO = (0, 1, 1, 0)


def _ed_add(P1: tuple[int, int, int, int], P2: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    X1, Y1, Z1, T1 = P1
    X2, Y2, Z2, T2 = P2
    A = ((Y1 - X1) * (Y2 - X2)) % _P
    B = ((Y1 + X1) * (Y2 + X2)) % _P
    C = (2 * _D * T1 * T2) % _P
    D = (2 * Z1 * Z2) % _P
    E = (B - A) % _P
    F = (D - C) % _P
    G = (D + C) % _P
    H = (B + A) % _P
    return ((E * F) % _P, (G * H) % _P, (F * G) % _P, (E * H) % _P)


def _ed_double(P1: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    X1, Y1, Z1, _T1 = P1
    A = (X1 * X1) % _P
    B = (Y1 * Y1) % _P
    C = (2 * Z1 * Z1) % _P
    H = (A + B) % _P
    E = (H - ((X1 + Y1) * (X1 + Y1)) % _P) % _P
    G = (A - B) % _P
    F = (C + G) % _P
    return ((E * F) % _P, (G * H) % _P, (F * G) % _P, (E * H) % _P)


def _ed_scalarmult(P1: tuple[int, int, int, int], e: int) -> tuple[int, int, int, int]:
    Q = _ZERO
    N = P1
    k = e
    while k > 0:
        if k & 1:
            Q = _ed_add(Q, N)
        N = _ed_double(N)
        k >>= 1
    return Q


def _ed_encodepoint(P1: tuple[int, int, int, int]) -> bytes:
    X, Y, Z, _T = P1
    zi = pow(Z, _P - 2, _P)
    x = (X * zi) % _P
    y = (Y * zi) % _P
    bits = y | ((x & 1) << 255)
    return bits.to_bytes(32, "little")


def _ed_decodepoint(s: bytes) -> tuple[int, int, int, int]:
    if len(s) != 32:
        raise ValueError("Invalid Ed25519 point length")
    unclamped = int.from_bytes(s, "little")
    y = unclamped & ((1 << 255) - 1)
    sign = (unclamped >> 255) & 1
    if y >= _P:
        raise ValueError("Invalid Ed25519 y coordinate")
    u = (y * y - 1) % _P
    v = (_D * y * y + 1) % _P
    v3 = pow(v, 3, _P)
    v7 = pow(v, 7, _P)
    x = (u * v3 * pow((u * v7) % _P, (_P - 5) // 8, _P)) % _P
    vx2 = (v * x * x) % _P
    if vx2 == u:
        pass
    elif vx2 == (-u) % _P:
        x = (x * _I) % _P
    else:
        raise ValueError("Point not on Ed25519 curve")
    if x == 0 and sign == 1:
        raise ValueError("Invalid negative zero point")
    if (x & 1) != sign:
        x = _P - x
    return (x, y, 1, (x * y) % _P)


def ed25519_public_key(seed32: bytes) -> bytes:
    """Derive 32-byte Ed25519 public key from a 32-byte private seed."""
    if len(seed32) != 32:
        raise ValueError("Ed25519 private seed must be 32 bytes")
    h = hashlib.sha512(seed32).digest()
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    return _ed_encodepoint(_ed_scalarmult(_B, a))


def ed25519_sign(seed32: bytes, message: bytes) -> bytes:
    """Create a 64-byte RFC 8032 Ed25519 signature."""
    if len(seed32) != 32:
        raise ValueError("Ed25519 private seed must be 32 bytes")
    h = hashlib.sha512(seed32).digest()
    a = int.from_bytes(h[:32], "little")
    a &= (1 << 254) - 8
    a |= 1 << 254
    prefix = h[32:]
    pub = _ed_encodepoint(_ed_scalarmult(_B, a))
    r = int.from_bytes(hashlib.sha512(prefix + message).digest(), "little") % _L
    R = _ed_encodepoint(_ed_scalarmult(_B, r))
    k = int.from_bytes(hashlib.sha512(R + pub + message).digest(), "little") % _L
    S = (r + k * a) % _L
    return R + S.to_bytes(32, "little")


def ed25519_verify(public_key32: bytes, message: bytes, signature64: bytes) -> bool:
    """Verify a 64-byte RFC 8032 Ed25519 signature using a 32-byte public key."""
    try:
        if len(public_key32) != 32 or len(signature64) != 64:
            return False
        A = _ed_decodepoint(public_key32)
        R_bytes = signature64[:32]
        R = _ed_decodepoint(R_bytes)
        S = int.from_bytes(signature64[32:], "little")
        if S >= _L:
            return False
        k = int.from_bytes(hashlib.sha512(R_bytes + public_key32 + message).digest(), "little") % _L
        lhs = _ed_encodepoint(_ed_scalarmult(_B, S))
        rhs = _ed_encodepoint(_ed_add(R, _ed_scalarmult(A, k)))
        return hmac.compare_digest(lhs, rhs)
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Embedded Scripture Dead Man's Switch (Load-Bearing Integrity Verification)
# ---------------------------------------------------------------------------

def _module_source_contains(mod, anchor_text: str) -> bool:
    """Verify the module's on-disk Python source file retains the exact scripture text."""
    path_str = getattr(mod, "__file__", "") or ""
    if not path_str:
        return True
    p = Path(path_str)
    if p.suffix != ".py" or not p.is_file():
        return True
    try:
        src = p.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    # Allow either single-line or split string literals across lines by normalizing quotes/joins,
    # while still requiring the exact verse words and punctuation in order.
    if anchor_text in src:
        return True
    # Check normalized collapsed string literals for multi-line Python string literals
    collapsed = re.sub(r'["\']\s*\n\s*["\']', "", src)
    return anchor_text in collapsed


def _extract_anchor_from_ast(mod_name: str) -> str | None:
    """Read _COVENANT_ANCHOR string literal from sibling .py file AST without importing optional deps."""
    import ast
    src_path = Path(__file__).resolve().parent / f"{mod_name}.py"
    if not src_path.is_file():
        return None
    try:
        tree = ast.parse(src_path.read_text(encoding="utf-8", errors="ignore"))
    except Exception:
        return None
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id == "_COVENANT_ANCHOR":
                    if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                        return node.value.value
    return None


def compute_covenant_digest() -> tuple[str, list[str]]:
    """Compute live SHA-256 digest of all 7 embedded scripture anchors across core modules.

    Returns (digest_hex, list_of_missing_or_tampered_module_names).
    """
    h = hashlib.sha256()
    broken: list[str] = []
    for mod_name in COVENANT_MODULES:
        mod = sys.modules.get(mod_name)
        if mod is None:
            try:
                mod = importlib.import_module(mod_name)
            except Exception:
                mod = None
        if mod is not None:
            anchor = getattr(mod, "_COVENANT_ANCHOR", None)
            if not isinstance(anchor, str) or not anchor.strip():
                broken.append(mod_name)
                h.update(f"{mod_name}:EMPTY\x00".encode("utf-8"))
                continue
            if not _module_source_contains(mod, anchor):
                broken.append(mod_name)
                h.update(f"{mod_name}:SOURCE_TAMPERED\x00".encode("utf-8"))
                continue
        else:
            anchor = _extract_anchor_from_ast(mod_name)
            if not isinstance(anchor, str) or not anchor.strip():
                broken.append(mod_name)
                h.update(f"{mod_name}:MISSING\x00".encode("utf-8"))
                continue
        h.update(f"{mod_name}:{anchor}\x00".encode("utf-8"))
    return h.hexdigest(), broken


def verify_covenant_integrity() -> tuple[bool, str, list[str]]:
    """Check whether all 7 embedded scripture anchors are intact.

    Returns (ok, live_digest, broken_modules).
    """
    live_digest, broken = compute_covenant_digest()
    ok = (not broken) and hmac.compare_digest(live_digest, EXPECTED_COVENANT_SHA256)
    return ok, live_digest, broken


# ---------------------------------------------------------------------------
# Hardware Fingerprinting (Single-Machine Binding)
# ---------------------------------------------------------------------------

def _read_first_line(path: str) -> str:
    try:
        p = Path(path)
        if p.is_file():
            return p.read_text(encoding="utf-8", errors="ignore").strip().splitlines()[0].strip()
    except Exception:
        pass
    return ""


def _root_fs_uuid() -> str:
    """Return stable root filesystem UUID on Linux if inspectable without root privileges."""
    try:
        by_uuid = Path("/dev/disk/by-uuid")
        if by_uuid.is_dir():
            root_dev = os.stat("/").st_dev
            for entry in sorted(by_uuid.iterdir()):
                try:
                    if os.stat(entry).st_rdev == root_dev:
                        return entry.name.strip()
                except OSError:
                    continue
    except Exception:
        pass
    return ""


def _windows_machine_guid() -> str:
    """Return stable Windows MachineGuid from registry (unaffected by Wi-Fi/VPN/dock)."""
    if sys.platform != "win32":
        return ""
    try:
        import winreg
        for view in (winreg.KEY_WOW64_64KEY, 0):
            try:
                with winreg.OpenKey(
                    winreg.HKEY_LOCAL_MACHINE,
                    r"SOFTWARE\Microsoft\Cryptography",
                    0,
                    winreg.KEY_READ | view,
                ) as key:
                    val, _ = winreg.QueryValueEx(key, "MachineGuid")
                    s = str(val or "").strip()
                    if s:
                        return s.lower()
            except OSError:
                continue
    except Exception:
        pass
    return ""


def _macos_platform_uuid() -> str:
    """Return stable macOS IOPlatformUUID from IORegistry (unaffected by Wi-Fi/dock/VPN)."""
    if sys.platform != "darwin":
        return ""
    try:
        import subprocess
        out = subprocess.check_output(
            ["/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice"],
            stderr=subprocess.DEVNULL,
            timeout=3,
            text=True,
        )
        m = re.search(r'"IOPlatformUUID"\s*=\s*"([^"]+)"', out)
        if m:
            return m.group(1).strip().lower()
    except Exception:
        pass
    return ""


def _collect_hardware_signals() -> dict[str, str]:
    """Gather deterministic local hardware/OS identifiers for this physical machine.

    Uses stable OS-native anchors on Windows, macOS, Android, and Linux/ChromeOS so
    switching Wi-Fi, plugging in a USB dock, toggling a VPN, or running offline never
    changes the Machine ID. Falls back to non-random MAC only if no stable OS anchor exists.
    """
    signals: dict[str, str] = {}

    # 1. Android: app-scoped Settings.Secure.ANDROID_ID passed by MainActivity
    android_id = os.getenv("EL_GRANDE_ANDROID_ID", "").strip()
    if android_id:
        signals["android_id"] = android_id.lower()

    # 2. Windows: HKLM\SOFTWARE\Microsoft\Cryptography\MachineGuid
    win_guid = _windows_machine_guid()
    if win_guid:
        signals["win_machine_guid"] = win_guid

    # 3. macOS: IOPlatformUUID
    mac_uuid = _macos_platform_uuid()
    if mac_uuid:
        signals["macos_platform_uuid"] = mac_uuid

    # 4. Linux / ChromeOS Crostini: /etc/machine-id, DMI, root filesystem UUID
    mid = _read_first_line("/etc/machine-id") or _read_first_line("/var/lib/dbus/machine-id")
    if mid:
        signals["machine_id"] = mid.lower()
    prod_uuid = _read_first_line("/sys/class/dmi/id/product_uuid")
    if prod_uuid:
        signals["product_uuid"] = prod_uuid.lower()
    board_serial = _read_first_line("/sys/class/dmi/id/board_serial")
    if board_serial and board_serial.lower() not in ("default string", "to be filled by o.e.m.", "none", "0"):
        signals["board_serial"] = board_serial.lower()
    fs_uuid = _root_fs_uuid()
    if fs_uuid:
        signals["root_fs_uuid"] = fs_uuid.lower()

    # Only fall back to MAC if no stable OS/hardware anchor was found above.
    stable_keys = (
        "android_id",
        "win_machine_guid",
        "macos_platform_uuid",
        "machine_id",
        "product_uuid",
        "board_serial",
        "root_fs_uuid",
    )
    if not any(k in signals for k in stable_keys):
        mac_int = uuid.getnode()
        if mac_int and ((mac_int >> 40) & 1) == 0:
            signals["mac"] = f"{mac_int:012x}"

    signals["arch"] = platform.machine().lower()
    if not any(k in signals for k in (*stable_keys, "mac")):
        signals["node"] = platform.node().lower()
    return signals


def machine_fingerprint() -> tuple[str, str]:
    """Return (hardware_hash_hex, formatted_machine_id) bound to this hardware & covenant digest."""
    signals = _collect_hardware_signals()
    live_digest, _ = compute_covenant_digest()
    canonical = json.dumps(signals, sort_keys=True, separators=(",", ":"))
    hw_hash = hashlib.sha256(
        f"EL-GRANDE-HW-V1:{live_digest}:{canonical}".encode("utf-8")
    ).hexdigest()
    short = hw_hash[:16].upper()
    mid = f"ELG-HW-{short[0:4]}-{short[4:8]}-{short[8:12]}-{short[12:16]}"
    return hw_hash, mid


def machine_id() -> str:
    return machine_fingerprint()[1]


# ---------------------------------------------------------------------------
# License Key Encoding, Minting Helper & Verification
# ---------------------------------------------------------------------------

def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64u_decode(text: str) -> bytes:
    s = str(text or "").strip()
    pad = "=" * ((4 - len(s) % 4) % 4)
    return base64.urlsafe_b64decode(s + pad)


def vendor_public_key_bytes() -> bytes:
    hex_key = os.getenv("EL_GRANDE_VENDOR_PUBKEY_HEX", "").strip() or DEFAULT_VENDOR_PUBLIC_KEY_HEX
    raw = bytes.fromhex(hex_key)
    if len(raw) != 32:
        raise ValueError("Invalid vendor public key length")
    return raw


def _signing_message(payload_bytes: bytes, covenant_digest: str) -> bytes:
    return f"EL-GRANDE-V1:{covenant_digest}:".encode("utf-8") + payload_bytes


def mint_license_key(
    private_seed_hex: str,
    *,
    target_machine_id: str,
    licensee: str,
    order_id: str = "",
    edition: str = "suite",
    entitlements: list[str] | tuple[str, ...] | None = None,
    covenant_digest: str | None = None,
) -> str:
    """Create a hardware-locked one-time license key with signed module entitlements."""
    import editions as _editions

    seed = bytes.fromhex(str(private_seed_hex).strip())
    mid = str(target_machine_id or "").strip().upper()
    if not re.fullmatch(r"ELG-HW-[A-F0-9]{4}-[A-F0-9]{4}-[A-F0-9]{4}-[A-F0-9]{4}", mid):
        raise ValueError("Target Machine ID must look like ELG-HW-XXXX-XXXX-XXXX-XXXX")
    owner_name = str(licensee or "").strip()[:120]
    if not owner_name:
        raise ValueError("Licensee name is required")
    modules = _editions.normalize_entitlements(entitlements if entitlements is not None else edition)
    canon_edition = _editions.edition_sku_for_modules(modules)
    digest = covenant_digest or EXPECTED_COVENANT_SHA256
    payload = {
        "v": 1,
        "product": "el-grande",
        "type": "perpetual-single-machine",
        "edition": canon_edition,
        "entitlements": modules,
        "machine_id": mid,
        "licensee": owner_name,
        "order_id": str(order_id or "").strip()[:80],
        "issued_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    payload_bytes = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    sig = ed25519_sign(seed, _signing_message(payload_bytes, digest))
    return f"ELG1.{_b64u_encode(payload_bytes)}.{_b64u_encode(sig)}"


# ---------------------------------------------------------------------------
# Zero-Server Gumroad Verification & Offline Hardware-Bound Receipt (ELG-GUM1)
# ---------------------------------------------------------------------------

def gumroad_max_uses() -> int:
    raw = os.getenv("EL_GRANDE_GUMROAD_MAX_USES", str(GUMROAD_MAX_USES)).strip()
    try:
        return max(1, int(raw))
    except ValueError:
        return GUMROAD_MAX_USES


def gumroad_product_ids() -> dict[str, str]:
    """Return the mapping from each of the 6 El Grande editions to its Gumroad product_id."""
    mapping = {sku: str(pid or "").strip() for sku, pid in GUMROAD_PRODUCT_IDS.items()}
    raw_json = os.getenv("EL_GRANDE_GUMROAD_PRODUCT_IDS", "").strip()
    if raw_json:
        try:
            parsed = json.loads(raw_json)
            if isinstance(parsed, dict):
                for sku in tuple(mapping.keys()):
                    val = str(parsed.get(sku, "") or "").strip()
                    if val:
                        mapping[sku] = val
        except Exception:
            pass
    for sku in tuple(mapping.keys()):
        env_val = os.getenv(f"EL_GRANDE_GUMROAD_PRODUCT_ID_{sku.upper()}", "").strip()
        if env_val:
            mapping[sku] = env_val
    return mapping


def edition_for_gumroad_product_id(product_id: str) -> str | None:
    """Resolve a Gumroad product_id back to its canonical El Grande edition SKU."""
    needle = str(product_id or "").strip()
    if not needle:
        return None
    for sku, pid in gumroad_product_ids().items():
        if pid and hmac.compare_digest(pid, needle):
            return sku
    for pid, sku in GUMROAD_PRODUCT_ID_ALIASES.items():
        if pid and hmac.compare_digest(pid, needle):
            return sku
    return None


def _gumroad_receipt_secret(live_mid: str, covenant_digest: str, product_id: str,
                            public_key_bytes: bytes | None = None) -> bytes:
    pub = public_key_bytes if public_key_bytes is not None else vendor_public_key_bytes()
    return hashlib.sha256(
        b"EL-GRANDE-GUM1-HW-BIND\x00"
        + live_mid.strip().upper().encode("utf-8") + b"\x00"
        + covenant_digest.encode("utf-8") + b"\x00"
        + str(product_id or "").strip().encode("utf-8") + b"\x00"
        + pub
    ).digest()


def _mint_gumroad_receipt(
    *,
    live_mid: str,
    covenant_digest: str,
    edition_sku: str,
    entitlements: list[str],
    gumroad_product_id: str,
    gumroad_key: str,
    uses: int,
    licensee: str = "",
    order_id: str = "",
    issued_at: str = "",
    public_key_bytes: bytes | None = None,
) -> str:
    payload = {
        "v": 1,
        "product": "el-grande",
        "source": "gumroad",
        "machine_id": live_mid.strip().upper(),
        "edition": edition_sku,
        "entitlements": list(entitlements),
        "gumroad_product_id": str(gumroad_product_id).strip(),
        "gumroad_key_sha256": hashlib.sha256(gumroad_key.strip().encode("utf-8")).hexdigest(),
        "gumroad_uses": int(uses),
        "licensee": str(licensee or "").strip(),
        "order_id": str(order_id or "").strip(),
        "issued_at": str(issued_at or datetime.now(timezone.utc).isoformat(timespec="seconds")).strip(),
    }
    payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    secret = _gumroad_receipt_secret(live_mid, covenant_digest, payload["gumroad_product_id"], public_key_bytes)
    mac = hmac.new(secret, payload_bytes, hashlib.sha256).digest()
    return f"ELG-GUM1.{_b64u_encode(payload_bytes)}.{_b64u_encode(mac)}"


def _verify_gumroad_receipt(
    parts: list[str],
    *,
    live_digest: str,
    expected_machine_id: str | None = None,
    public_key_bytes: bytes | None = None,
) -> dict:
    try:
        payload_bytes = _b64u_decode(parts[1])
        mac_bytes = _b64u_decode(parts[2])
        payload = json.loads(payload_bytes.decode("utf-8"))
    except Exception:
        return {
            "ok": False,
            "code": "ERR-LICENSE-FORGED",
            "reason": "Stored Gumroad hardware receipt could not be decoded.",
            "payload": {},
        }

    if (
        not isinstance(payload, dict)
        or payload.get("product") != "el-grande"
        or int(payload.get("v", 0)) != 1
        or payload.get("source") != "gumroad"
        or not str(payload.get("gumroad_product_id", "") or "").strip()
    ):
        return {
            "ok": False,
            "code": "ERR-LICENSE-FORGED",
            "reason": "Stored Gumroad license receipt is invalid for this version of WALT.",
            "payload": payload if isinstance(payload, dict) else {},
        }

    live_mid = (expected_machine_id or machine_id()).strip().upper()
    lic_mid = str(payload.get("machine_id", "") or "").strip().upper()
    if not hmac.compare_digest(lic_mid, live_mid):
        return {
            "ok": False,
            "code": "ERR-HW-MISMATCH",
            "reason": (
                f"This license is hardware-locked to {lic_mid}, "
                f"but this computer's Machine ID is {live_mid}."
            ),
            "payload": payload,
        }

    secret = _gumroad_receipt_secret(
        live_mid,
        live_digest,
        str(payload.get("gumroad_product_id", "")),
        public_key_bytes,
    )
    expected_mac = hmac.new(secret, payload_bytes, hashlib.sha256).digest()
    if not hmac.compare_digest(mac_bytes, expected_mac):
        return {
            "ok": False,
            "code": "ERR-LICENSE-FORGED",
            "reason": "Stored Gumroad hardware receipt was altered or does not match this computer.",
            "payload": payload,
        }

    import editions as _editions

    try:
        resolved_modules = _editions.normalize_entitlements(payload.get("entitlements"))
        resolved_edition = _editions.edition_sku_for_modules(resolved_modules)
    except ValueError:
        return {
            "ok": False,
            "code": "ERR-LICENSE-FORGED",
            "reason": "Stored Gumroad license entitlements claim is malformed.",
            "payload": payload,
        }

    payload = dict(payload)
    payload["entitlements"] = resolved_modules
    payload["edition"] = resolved_edition
    return {
        "ok": True,
        "code": "OK",
        "reason": "Valid offline hardware-bound Gumroad license.",
        "payload": payload,
        "edition": resolved_edition,
        "entitlements": resolved_modules,
    }


def _post_gumroad_verify(product_id: str, license_key: str, *, increment_uses_count: bool, timeout: float = 12.0) -> tuple[int, dict]:
    url = os.getenv("EL_GRANDE_GUMROAD_VERIFY_URL", GUMROAD_VERIFY_URL).strip() or GUMROAD_VERIFY_URL
    form = urlencode({
        "product_id": product_id,
        "license_key": license_key,
        "increment_uses_count": "true" if increment_uses_count else "false",
    }).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=form,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "User-Agent": f"ElGrande/{APP_VERSION}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return int(getattr(resp, "status", 200)), json.loads(raw or "{}")
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8", errors="replace") or "{}")
        except Exception:
            body = {}
        return int(exc.code), body


def verify_gumroad_license_key(
    license_key: str,
    *,
    expected_machine_id: str | None = None,
    existing_modules: list[str] | None = None,
    timeout: float = 12.0,
) -> dict:
    """Verify a Gumroad license key once online against the 6 edition product_ids,
    enforce the uses cap (default 2), and bind the verified edition offline to ELG-HW-..."""
    cov_ok, live_digest, broken = verify_covenant_integrity()
    if not cov_ok:
        return {
            "ok": False,
            "code": "ERR-INTEGRITY-ANCHOR",
            "reason": "Core software integrity anchors are missing or modified.",
            "broken_modules": broken,
            "payload": {},
        }

    clean_key = str(license_key or "").strip()
    if not clean_key or len(clean_key) < 8 or len(clean_key) > 128 or any(ord(ch) < 33 for ch in clean_key):
        return {
            "ok": False,
            "code": "ERR-LICENSE-FORGED",
            "reason": "Gumroad license key format is invalid.",
            "payload": {},
        }

    product_map = {sku: pid for sku, pid in gumroad_product_ids().items() if pid}
    if not product_map:
        return {
            "ok": False,
            "code": "ERR-GUMROAD-UNCONFIGURED",
            "reason": (
                "No Gumroad product IDs are configured in this build. "
                "Set GUMROAD_PRODUCT_IDS in license_guard.py (or EL_GRANDE_GUMROAD_PRODUCT_ID_* env vars) "
                "or activate with an offline ELG1... key."
            ),
            "payload": {},
        }

    # Try the active build edition's product_id first, then the remaining configured editions.
    preferred_sku = os.getenv("EL_GRANDE_EDITION", "").strip().lower()
    ordered_candidates: list[tuple[str, str]] = []
    if preferred_sku in product_map:
        ordered_candidates.append((preferred_sku, product_map[preferred_sku]))
    for sku, pid in product_map.items():
        if sku != preferred_sku:
            ordered_candidates.append((sku, pid))
    for alias_pid, alias_sku in GUMROAD_PRODUCT_ID_ALIASES.items():
        if alias_pid:
            ordered_candidates.append((alias_sku, alias_pid))

    max_uses = gumroad_max_uses()
    matched: tuple[str, str, dict] | None = None
    saw_network_error = False

    # Step 1: Probe with increment_uses_count=false so wrong products or over-cap keys never burn a use.
    for sku, pid in ordered_candidates:
        try:
            status, body = _post_gumroad_verify(pid, clean_key, increment_uses_count=False, timeout=timeout)
        except Exception:
            saw_network_error = True
            continue
        if status == 200 and body.get("success") is True:
            matched = (sku, pid, body)
            break

    if matched is None:
        if saw_network_error:
            return {
                "ok": False,
                "code": "ERR-GUMROAD-NETWORK",
                "reason": (
                    "Could not reach Gumroad to verify your license key. "
                    "Connect to the internet once for initial activation; after activation WALT runs offline forever."
                ),
                "payload": {},
            }
        return {
            "ok": False,
            "code": "ERR-GUMROAD-INVALID",
            "reason": "Gumroad did not recognize this license key for any WALT edition.",
            "payload": {},
        }

    matched_sku, matched_pid, probe_body = matched
    purchase = probe_body.get("purchase") if isinstance(probe_body.get("purchase"), dict) else {}
    if (
        purchase.get("refunded")
        or purchase.get("chargebacked")
        or purchase.get("disputed")
        or purchase.get("subscription_ended_at")
        or purchase.get("subscription_failed_at")
    ):
        return {
            "ok": False,
            "code": "ERR-GUMROAD-REVOKED",
            "reason": "This Gumroad purchase was refunded, disputed, or cancelled and cannot be activated.",
            "payload": {},
        }

    uses_before = int(probe_body.get("uses", 0) or 0)
    if uses_before >= max_uses:
        return {
            "ok": False,
            "code": "ERR-GUMROAD-USES-EXCEEDED",
            "reason": (
                f"This Gumroad license key has already reached its activation limit "
                f"({uses_before}/{max_uses} machines). Contact support for a hardware transfer."
            ),
            "payload": {},
        }

    # Step 2: Increment Gumroad's activation counter once on the matched product_id.
    try:
        commit_status, commit_body = _post_gumroad_verify(
            matched_pid, clean_key, increment_uses_count=True, timeout=timeout
        )
    except Exception:
        return {
            "ok": False,
            "code": "ERR-GUMROAD-NETWORK",
            "reason": "Lost connection to Gumroad while completing activation. Please try again.",
            "payload": {},
        }

    if commit_status != 200 or commit_body.get("success") is not True:
        return {
            "ok": False,
            "code": "ERR-GUMROAD-INVALID",
            "reason": str(commit_body.get("message") or "Gumroad activation failed."),
            "payload": {},
        }

    uses_after = int(commit_body.get("uses", uses_before + 1) or (uses_before + 1))
    if uses_after > max_uses:
        return {
            "ok": False,
            "code": "ERR-GUMROAD-USES-EXCEEDED",
            "reason": (
                f"This Gumroad license key exceeded its activation limit "
                f"({uses_after}/{max_uses} machines). Contact support for a hardware transfer."
            ),
            "payload": {},
        }

    commit_purchase = commit_body.get("purchase") if isinstance(commit_body.get("purchase"), dict) else purchase
    import editions as _editions

    new_modules = list(_editions.EDITIONS[matched_sku].modules)
    if existing_modules:
        combined = _editions.normalize_entitlements(list(existing_modules) + new_modules)
    else:
        combined = _editions.normalize_entitlements(new_modules)
    resolved_edition = _editions.edition_sku_for_modules(combined)

    live_mid = (expected_machine_id or machine_id()).strip().upper()
    licensee = str(commit_purchase.get("full_name") or commit_purchase.get("email") or "").strip()
    order_id = str(commit_purchase.get("order_number") or commit_purchase.get("sale_id") or "").strip()
    issued_at = str(commit_purchase.get("sale_timestamp") or datetime.now(timezone.utc).isoformat(timespec="seconds")).strip()

    receipt = _mint_gumroad_receipt(
        live_mid=live_mid,
        covenant_digest=live_digest,
        edition_sku=resolved_edition,
        entitlements=combined,
        gumroad_product_id=matched_pid,
        gumroad_key=clean_key,
        uses=uses_after,
        licensee=licensee,
        order_id=order_id,
        issued_at=issued_at,
    )
    verified = verify_license_key(receipt, expected_machine_id=live_mid)
    if not verified.get("ok"):
        return verified
    verified["stored_key"] = receipt
    verified["gumroad_product_id"] = matched_pid
    verified["gumroad_uses"] = uses_after
    return verified


def verify_license_key(
    license_key: str,
    *,
    expected_machine_id: str | None = None,
    public_key_bytes: bytes | None = None,
) -> dict:
    """Validate an ELG1 license key cryptographically against this machine & covenant integrity.

    Returns dict with keys: ok, code, reason, payload.
    Codes: OK, ERR-INTEGRITY-ANCHOR, ERR-LICENSE-FORGED, ERR-HW-MISMATCH.
    """
    cov_ok, live_digest, broken = verify_covenant_integrity()
    if not cov_ok:
        return {
            "ok": False,
            "code": "ERR-INTEGRITY-ANCHOR",
            "reason": "Core software integrity anchors are missing or modified.",
            "broken_modules": broken,
            "payload": {},
        }

    raw = re.sub(r"\s+", "", str(license_key or "").strip())
    parts = raw.split(".")
    if len(parts) == 3 and parts[0] == "ELG-GUM1":
        return _verify_gumroad_receipt(
            parts,
            live_digest=live_digest,
            expected_machine_id=expected_machine_id,
            public_key_bytes=public_key_bytes,
        )
    if len(parts) != 3 or parts[0] != "ELG1":
        return {
            "ok": False,
            "code": "ERR-LICENSE-FORGED",
            "reason": "License key format is invalid or corrupted.",
            "payload": {},
        }

    try:
        payload_bytes = _b64u_decode(parts[1])
        sig_bytes = _b64u_decode(parts[2])
        pub = public_key_bytes if public_key_bytes is not None else vendor_public_key_bytes()
    except Exception:
        return {
            "ok": False,
            "code": "ERR-LICENSE-FORGED",
            "reason": "License key could not be decoded.",
            "payload": {},
        }

    if not ed25519_verify(pub, _signing_message(payload_bytes, live_digest), sig_bytes):
        return {
            "ok": False,
            "code": "ERR-LICENSE-FORGED",
            "reason": "License digital signature is invalid or was altered.",
            "payload": {},
        }

    try:
        payload = json.loads(payload_bytes.decode("utf-8"))
    except Exception:
        return {
            "ok": False,
            "code": "ERR-LICENSE-FORGED",
            "reason": "License payload is malformed.",
            "payload": {},
        }

    if payload.get("product") != "el-grande" or int(payload.get("v", 0)) != 1:
        return {
            "ok": False,
            "code": "ERR-LICENSE-FORGED",
            "reason": "License is not valid for this version of WALT.",
            "payload": payload,
        }

    live_mid = expected_machine_id or machine_id()
    lic_mid = str(payload.get("machine_id", "") or "").strip().upper()
    if not hmac.compare_digest(lic_mid, live_mid):
        return {
            "ok": False,
            "code": "ERR-HW-MISMATCH",
            "reason": (
                f"This license is hardware-locked to {lic_mid}, "
                f"but this computer's Machine ID is {live_mid}."
            ),
            "payload": payload,
        }

    import editions as _editions

    raw_ent = payload.get("entitlements")
    if raw_ent is None:
        # Legacy ELG1 keys without an explicit entitlements claim unlock the full suite.
        resolved_modules = list(_editions.ALL_MODULES)
        resolved_edition = "suite"
    else:
        try:
            resolved_modules = _editions.normalize_entitlements(raw_ent)
            resolved_edition = _editions.edition_sku_for_modules(resolved_modules)
        except ValueError:
            return {
                "ok": False,
                "code": "ERR-LICENSE-FORGED",
                "reason": "License entitlements claim is malformed.",
                "payload": payload,
            }
    payload = dict(payload)
    payload["entitlements"] = resolved_modules
    payload["edition"] = resolved_edition
    return {
        "ok": True,
        "code": "OK",
        "reason": "Valid hardware-bound license.",
        "payload": payload,
        "edition": resolved_edition,
        "entitlements": resolved_modules,
    }


# ---------------------------------------------------------------------------
# Persistence & Runtime Guard Evaluation
# ---------------------------------------------------------------------------

def init(con) -> None:
    con.executescript(DDL)


def _license_file_path() -> Path:
    env_p = os.getenv("EL_GRANDE_LICENSE_FILE", "").strip()
    return Path(env_p) if env_p else LICENSE_FILE_DEFAULT


def load_stored_license_key(con=None) -> str:
    """Read activated license key from SQLite first, then local config file."""
    if con is not None:
        try:
            init(con)
            row = con.execute("SELECT license_key FROM software_license WHERE id = 1").fetchone()
            if row and str(row["license_key"] or "").strip():
                return str(row["license_key"]).strip()
        except Exception:
            pass
    lf = _license_file_path()
    try:
        if lf.is_file():
            txt = lf.read_text(encoding="utf-8", errors="ignore").strip()
            if txt:
                return txt
    except OSError:
        pass
    return ""


def activate_license(con, license_key: str, *, actor: dict | None = None, remote_ip: str = "") -> dict:
    """Verify and save a hardware-bound one-time license key (ELG1 or Gumroad) on this machine."""
    init(con)
    stripped = str(license_key or "").strip()
    compact = re.sub(r"\s+", "", stripped)
    if compact.startswith("ELG1.") or compact.startswith("ELG-GUM1."):
        res = verify_license_key(compact)
        stored_key = compact
    else:
        # Preserve any already-verified entitlements on this same machine when stacking standalone Gumroad apps.
        existing_modules: list[str] = []
        prior_key = load_stored_license_key(con)
        if prior_key:
            prior_res = verify_license_key(prior_key)
            if prior_res.get("ok"):
                existing_modules = list(prior_res.get("entitlements") or [])
        res = verify_gumroad_license_key(stripped, existing_modules=existing_modules)
        stored_key = str(res.get("stored_key") or "")
    if not res["ok"]:
        raise PermissionError(f"{res['code']}: {res['reason']}")

    clean_key = stored_key
    payload = res["payload"]
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    con.execute(
        """INSERT INTO software_license(id, license_key, machine_id, licensee, order_id, issued_at, activated_at)
           VALUES(1, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(id) DO UPDATE SET
               license_key = excluded.license_key,
               machine_id = excluded.machine_id,
               licensee = excluded.licensee,
               order_id = excluded.order_id,
               issued_at = excluded.issued_at,
               activated_at = excluded.activated_at""",
        (
            clean_key,
            payload.get("machine_id", ""),
            payload.get("licensee", ""),
            payload.get("order_id", ""),
            payload.get("issued_at", ""),
            now,
        ),
    )
    # Mirror to user config file (chmod 600) so license persists cleanly across DB maintenance
    try:
        lf = _license_file_path()
        lf.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        lf.write_text(clean_key + "\n", encoding="utf-8")
        os.chmod(lf, 0o600)
    except OSError:
        pass

    try:
        import staff_auth

        staff_auth.log_audit(
            con,
            actor=actor or {"username": "owner", "role": "owner"},
            action="software_license_activated",
            target=payload.get("machine_id", ""),
            detail=f"licensee={payload.get('licensee', '')} order={payload.get('order_id', '')}",
            remote_ip=remote_ip,
        )
    except Exception:
        pass
    return payload


def check_runtime_guard(con=None) -> dict:
    """Evaluate BOTH the Scripture Dead Man's Switch AND Hardware-Bound License status.

    Enforcement rules:
      1. Scripture Dead Man's Switch is ALWAYS enforced on every run — any missing
         or altered verse immediately locks out the software (ERR-INTEGRITY-ANCHOR).
      2. If ANY license key is installed (in DB or license file), its Ed25519 signature
         and Machine ID hardware lock are ALWAYS enforced — copying to a flash drive
         and booting on another computer immediately locks out (ERR-HW-MISMATCH),
         and forged keys immediately lock out (ERR-LICENSE-FORGED).
      3. When EL_GRANDE_REQUIRE_LICENSE=1 (set in shipped commercial installs), an
         unactivated machine is gated to the Activation / Purchase screen (ERR-UNACTIVATED).
    """
    cov_ok, _live_digest, broken = verify_covenant_integrity()
    if not cov_ok:
        return {
            "allowed": False,
            "code": "ERR-INTEGRITY-ANCHOR",
            "reason": (
                "Required software integrity provisions have been altered, stripped, or removed "
                "from this copy of WALT."
            ),
            "allow_activation": False,
            "machine_id": "INTEGRITY-LOCKED",
            "license": {},
            "broken_modules": broken,
        }

    live_mid = machine_id()
    stored_key = load_stored_license_key(con)
    if stored_key:
        res = verify_license_key(stored_key, expected_machine_id=live_mid)
        if not res["ok"]:
            return {
                "allowed": False,
                "code": res["code"],
                "reason": res["reason"],
                "allow_activation": True,
                "machine_id": live_mid,
                "license": res.get("payload", {}),
            }
        return {
            "allowed": True,
            "code": "OK",
            "reason": "Licensed to this machine.",
            "allow_activation": True,
            "machine_id": live_mid,
            "license": res["payload"],
        }

    require_license = os.getenv("EL_GRANDE_REQUIRE_LICENSE", "0").strip().lower() in ("1", "true", "yes")
    if require_license:
        return {
            "allowed": False,
            "code": "ERR-UNACTIVATED",
            "reason": "No valid hardware-bound license is activated on this computer.",
            "allow_activation": True,
            "machine_id": live_mid,
            "license": {},
        }

    return {
        "allowed": True,
        "code": "DEV-UNACTIVATED",
        "reason": "Running in unactivated mode (install a hardware-locked license on /license).",
        "allow_activation": True,
        "machine_id": live_mid,
        "license": {},
    }


def active_entitlements(con=None) -> dict:
    """Resolve active unlocked El Grande modules.

    Security invariant:
      - When a cryptographically verified hardware-bound license is installed,
        entitlements come EXCLUSIVELY from the signed Ed25519 payload. Local
        environment variables (such as EL_GRANDE_EDITION) can NEVER expand
        access beyond the signed license key.
      - When running unactivated in preview/dev mode (EL_GRANDE_REQUIRE_LICENSE=0),
        EL_GRANDE_EDITION lets you preview any standalone $39 app or the $119
        Complete Suite (defaults to "suite").
    """
    import editions as _editions

    guard = check_runtime_guard(con)
    if guard.get("code") == "OK":
        lic = guard.get("license") or {}
        modules = _editions.normalize_entitlements(lic.get("entitlements"))
        source = "license"
    elif not guard.get("allowed"):
        modules = []
        source = "locked"
    else:
        env_edition = os.getenv("EL_GRANDE_EDITION", "").strip()
        if env_edition:
            try:
                modules = _editions.normalize_entitlements(env_edition)
                source = "env_preview"
            except ValueError:
                modules = list(_editions.ALL_MODULES)
                source = "default_suite"
        else:
            modules = list(_editions.ALL_MODULES)
            source = "default_suite"

    if modules:
        sku = _editions.edition_sku_for_modules(modules)
        label = _editions.edition_label_for_modules(modules)
        home_url = _editions.home_url_for_modules(modules)
        home_desk = _editions.home_desk_path_for_modules(modules)
        upgrade_usd = _editions.upgrade_to_suite_price_usd(modules)
        is_suite = len(modules) == len(_editions.ALL_MODULES)
    else:
        sku = "locked"
        label = "WALT (Activation Required)"
        home_url = "http://127.0.0.1:8765/license"
        home_desk = "/license"
        upgrade_usd = _editions.SUITE_PRICE_USD
        is_suite = False

    return {
        "edition": sku,
        "edition_name": label,
        "modules": modules,
        "is_suite": is_suite,
        "source": source,
        "home_url": home_url,
        "home_desk_path": home_desk,
        "upgrade_price_usd": upgrade_usd,
        "guard_code": guard.get("code", ""),
        "allowed": bool(guard.get("allowed")),
    }


def is_module_unlocked(module_sku: str, con=None) -> bool:
    info = active_entitlements(con)
    return bool(info.get("allowed")) and module_sku in (info.get("modules") or [])


# ---------------------------------------------------------------------------
# Legal Lockout Screen & License Management UI
# ---------------------------------------------------------------------------

def _purchase_url() -> str:
    return os.getenv("EL_GRANDE_PURCHASE_URL", "").strip() or DEFAULT_PURCHASE_URL


def _support_phone() -> str:
    return os.getenv("EL_GRANDE_SUPPORT_PHONE", "").strip() or DEFAULT_SUPPORT_PHONE


def _support_email() -> str:
    return os.getenv("EL_GRANDE_SUPPORT_EMAIL", "").strip() or DEFAULT_SUPPORT_EMAIL


def _incident_webhook_url() -> str:
    return os.getenv("EL_GRANDE_INCIDENT_WEBHOOK_URL", "").strip() or DEFAULT_INCIDENT_WEBHOOK_URL


def _validate_public_https_url(url: str) -> str:
    """Validate an HTTPS incident webhook URL and block private/loopback/metadata hosts."""
    raw = str(url or "").strip()
    if not raw or len(raw) > 500 or any(ch.isspace() for ch in raw):
        raise ValueError("Invalid incident webhook URL")
    parsed = urlsplit(raw)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise ValueError("Incident webhook URL must use https://")
    host = parsed.hostname.strip().lower()
    if host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local"):
        raise ValueError("Incident webhook URL cannot target localhost")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise ValueError("Incident webhook URL cannot target private or link-local IP addresses")
    except ValueError as exc:
        if "cannot target" in str(exc):
            raise
        # Hostname — resolve if possible and block private/metadata IP resolution
        try:
            infos = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)
            for info in infos:
                resolved = ipaddress.ip_address(info[4][0])
                if (
                    resolved.is_private
                    or resolved.is_loopback
                    or resolved.is_link_local
                    or resolved.is_reserved
                    or resolved.is_multicast
                ):
                    raise ValueError("Incident webhook host resolved to non-public address")
        except socket.gaierror:
            pass
    return raw


def compute_incident_id(guard_result: dict, *, utc_day: str | None = None) -> str:
    """Generate a deterministic daily Case/Incident ID (INC-YYYYMMDD-XXXXXXXX)."""
    day = utc_day or datetime.now(timezone.utc).strftime("%Y%m%d")
    code = str(guard_result.get("code") or "ERR-UNLICENSED")
    mid = str(guard_result.get("machine_id") or "UNKNOWN")
    lic = guard_result.get("license") or {}
    orig_order = str(lic.get("order_id") or lic.get("machine_id") or "")
    digest = hashlib.sha256(f"{day}|{code}|{mid}|{orig_order}".encode("utf-8")).hexdigest()[:8].upper()
    return f"INC-{day}-{digest}"


def build_incident_payload(
    guard_result: dict,
    *,
    event: str = "lockout_incident",
    incident_id: str | None = None,
    appeal: dict | None = None,
) -> dict:
    """Build a strictly license-metadata-only payload (NEVER includes shop or customer data)."""
    lic = guard_result.get("license") or {}
    inc_id = incident_id or compute_incident_id(guard_result)
    payload = {
        "event": str(event),
        "incident_id": inc_id,
        "lockout_code": str(guard_result.get("code") or "ERR-UNLICENSED"),
        "lockout_reason": str(guard_result.get("reason") or "")[:300],
        "machine_id": str(guard_result.get("machine_id") or ""),
        "copied_license": {
            "licensed_machine_id": str(lic.get("machine_id") or ""),
            "licensee": str(lic.get("licensee") or ""),
            "order_id": str(lic.get("order_id") or ""),
            "issued_at": str(lic.get("issued_at") or ""),
        },
        "app_version": APP_VERSION,
        "os_platform": platform.system(),
        "os_arch": platform.machine(),
        "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    if appeal:
        payload["appeal"] = {
            "contact_name": str(appeal.get("contact_name") or "")[:120],
            "contact_info": str(appeal.get("contact_info") or "")[:160],
            "order_number": str(appeal.get("order_number") or "")[:80],
            "explanation": str(appeal.get("explanation") or "")[:1000],
        }
    return payload


def _post_webhook_json(url: str, payload: dict, *, timeout: int = 6) -> tuple[bool, str]:
    """Send a JSON incident/appeal report to the vendor HTTPS receiver."""
    safe_url = _validate_public_https_url(url)
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    req = urllib.request.Request(
        safe_url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "User-Agent": f"ElGrande/{APP_VERSION}",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = getattr(resp, "status", 200)
        return (200 <= int(status) < 300), f"webhook_http_{status}"


def _send_incident_email_fallback(payload: dict) -> tuple[bool, str]:
    """Optional fallback when SMTP is configured locally and no HTTPS webhook URL is set."""
    support_to = _support_email()
    if not support_to or "@" not in support_to:
        return False, "no_support_email"
    try:
        import job_reports
        subject = f"[WALT {payload['event']}] {payload['incident_id']} ({payload['lockout_code']})"
        body = json.dumps(payload, indent=2, sort_keys=True)
        job_reports.send_report(support_to, subject, body)
        return True, "email_sent"
    except Exception as exc:
        return False, f"email_unavailable:{str(exc)[:120]}"


def dispatch_lockout_incident(
    con,
    guard_result: dict,
    *,
    async_send: bool = True,
    post_fn=None,
    email_fn=None,
) -> str:
    """Record and (once per daily Incident ID) dispatch a disclosed lockout notice to the vendor.

    Only sends license/hardware/incident metadata — never customer tickets, invoices, or shop data.
    Never blocks or breaks the lockout screen if the computer is offline or firewalled.
    """
    inc_id = compute_incident_id(guard_result)
    lic = guard_result.get("license") or {}
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")

    already_reported = False
    if con is not None:
        try:
            init(con)
            row = con.execute(
                "SELECT reported_at FROM license_incidents WHERE incident_id = ?",
                (inc_id,),
            ).fetchone()
            if row and str(row["reported_at"] or "").strip():
                already_reported = True
            else:
                con.execute(
                    """INSERT INTO license_incidents(
                           incident_id, lockout_code, machine_id,
                           copied_machine_id, copied_licensee, copied_order_id,
                           reported_at, report_status
                       ) VALUES(?, ?, ?, ?, ?, ?, ?, 'queued')
                       ON CONFLICT(incident_id) DO NOTHING""",
                    (
                        inc_id,
                        str(guard_result.get("code") or ""),
                        str(guard_result.get("machine_id") or ""),
                        str(lic.get("machine_id") or ""),
                        str(lic.get("licensee") or ""),
                        str(lic.get("order_id") or ""),
                        now,
                    ),
                )
        except Exception:
            pass

    if already_reported:
        return inc_id

    payload = build_incident_payload(guard_result, event="lockout_incident", incident_id=inc_id)
    webhook_url = _incident_webhook_url()

    def _deliver():
        status_note = "offline_or_unconfigured"
        try:
            if webhook_url:
                sender = post_fn or _post_webhook_json
                ok, st = sender(webhook_url, payload)
                status_note = st if ok else f"webhook_failed:{st}"
            elif email_fn is not None:
                ok, st = email_fn(payload)
                status_note = st if ok else f"email_failed:{st}"
            else:
                ok, st = _send_incident_email_fallback(payload)
                status_note = st
        except Exception as exc:
            status_note = f"delivery_skipped:{str(exc)[:120]}"
        if con is not None and not async_send:
            try:
                con.execute(
                    "UPDATE license_incidents SET report_status = ? WHERE incident_id = ?",
                    (status_note[:160], inc_id),
                )
            except Exception:
                pass

    if async_send:
        threading.Thread(target=_deliver, daemon=True).start()
    else:
        _deliver()
    return inc_id


def submit_lockout_appeal(
    con,
    guard_result: dict,
    *,
    contact_name: str,
    contact_info: str,
    order_number: str = "",
    explanation: str = "",
    post_fn=None,
    email_fn=None,
) -> dict:
    """Validate and transmit a customer's lockout appeal / hardware transfer request."""
    name = str(contact_name or "").strip()[:120]
    contact = str(contact_info or "").strip()[:160]
    order = str(order_number or "").strip()[:80]
    note = str(explanation or "").strip()[:1000]
    if not name or not contact:
        raise ValueError("Please enter your name and a phone number or email address so we can reach you.")
    if not note:
        raise ValueError("Please briefly describe what happened (for example: replaced motherboard, reinstalled OS, or suspected bug).")

    inc_id = compute_incident_id(guard_result)
    appeal_data = {
        "contact_name": name,
        "contact_info": contact,
        "order_number": order,
        "explanation": note,
    }
    payload = build_incident_payload(
        guard_result,
        event="lockout_appeal",
        incident_id=inc_id,
        appeal=appeal_data,
    )
    delivered = False
    channel = "recorded_locally"
    webhook_url = _incident_webhook_url()
    try:
        if webhook_url:
            sender = post_fn or _post_webhook_json
            ok, st = sender(webhook_url, payload)
            delivered = bool(ok)
            channel = st
        else:
            sender_email = email_fn or _send_incident_email_fallback
            ok, st = sender_email(payload)
            delivered = bool(ok)
            channel = st
    except Exception as exc:
        delivered = False
        channel = f"offline:{str(exc)[:120]}"

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    lic = guard_result.get("license") or {}
    if con is not None:
        init(con)
        con.execute(
            """INSERT INTO license_incidents(
                   incident_id, lockout_code, machine_id,
                   copied_machine_id, copied_licensee, copied_order_id,
                   reported_at, report_status, appeal_submitted_at, appeal_detail
               ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(incident_id) DO UPDATE SET
                   appeal_submitted_at = excluded.appeal_submitted_at,
                   appeal_detail = excluded.appeal_detail,
                   report_status = excluded.report_status""",
            (
                inc_id,
                str(guard_result.get("code") or ""),
                str(guard_result.get("machine_id") or ""),
                str(lic.get("machine_id") or ""),
                str(lic.get("licensee") or ""),
                str(lic.get("order_id") or ""),
                now,
                channel[:160],
                now,
                f"{name} ({contact}) order={order}: {note}"[:500],
            ),
        )
    return {"incident_id": inc_id, "delivered": delivered, "channel": channel}


def render_lockout_page(guard_result: dict, *, error: str = "", appeal_notice: str = "", incident_id: str = "") -> str:
    """Render the full-screen Pirated / Unlicensed Software Legal Lockout Notice."""
    esc = html.escape
    code = str(guard_result.get("code") or "ERR-UNLICENSED")
    reason = str(guard_result.get("reason") or "This copy of WALT failed license verification.")
    mid = str(guard_result.get("machine_id") or "")
    allow_act = bool(guard_result.get("allow_activation"))
    purchase_url = _purchase_url()
    phone = _support_phone()
    email = _support_email()
    inc_id = str(incident_id or compute_incident_id(guard_result))
    lic_info = guard_result.get("license") or {}
    prefill_order = str(lic_info.get("order_id") or "")

    is_piracy_tamper = code in ("ERR-INTEGRITY-ANCHOR", "ERR-HW-MISMATCH", "ERR-LICENSE-FORGED")
    headline = (
        "UNLICENSED OR PIRATED COPY DETECTED — SOFTWARE LOCKED"
        if is_piracy_tamper
        else "LICENSE ACTIVATION REQUIRED — HARDWARE-BOUND COPY"
    )
    intro_copy = (
        "This installation of WALT has been identified as an unauthorized, illegally copied, "
        "hardware-transferred, or modified copy of copyrighted software. Built-in software integrity "
        "and hardware-binding provisions have locked out this program."
        if is_piracy_tamper
        else "This copy of WALT requires a valid one-time hardware-bound license key before use. "
        "Built-in licensing provisions have locked out the application until this computer is activated."
    )

    err_box = (
        f'<div class="alert"><strong>Notice:</strong> {esc(error)}</div>'
        if error
        else ""
    )
    appeal_ok_box = (
        f'<div style="background:#14532d;border:1px solid #22c55e;color:#dcfce7;padding:12px 14px;border-radius:8px;margin:12px 0">'
        f'<strong>Appeal Recorded:</strong> {esc(appeal_notice)}</div>'
        if appeal_notice
        else ""
    )

    activation_section = ""
    if allow_act:
        activation_section = (
            '<div class="box">'
            '<h2>Have a Valid License Key for This Computer?</h2>'
            '<p>Paste your hardware-bound WALT license key below to unlock this machine:</p>'
            f'<p class="mid">Your Machine ID: <code>{esc(mid)}</code></p>'
            '<form method="post" action="/license/activate">'
            '<p style="font-size:13px;color:#94a3b8;margin:4px 0 8px">Paste your <strong>Gumroad license key</strong> (verified once online, then locked to this Machine ID offline forever) or an offline <code>ELG1...</code> key.</p>'
            '<textarea name="license_key" rows="3" required spellcheck="false" '
            'placeholder="XXXXXXXX-XXXXXXXX-XXXXXXXX-XXXXXXXX or ELG1.eyJ..."></textarea>'
            '<button type="submit">Activate Hardware-Bound License</button>'
            '</form></div>'
        )
    else:
        activation_section = (
            '<div class="box">'
            '<h2>Integrity Lockout Active</h2>'
            '<p>Core source-code integrity provisions in this copy have been altered or removed. '
            'Activation is disabled on modified builds. Reinstall an unmodified copy from the official '
            'source below.</p></div>'
        )

    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>WALT — Software Locked</title>"
        "<style>"
        "body{font-family:system-ui,-apple-system,sans-serif;background:#0f172a;color:#f8fafc;margin:0;padding:28px;line-height:1.55}"
        ".wrap{max-width:780px;margin:0 auto;background:#1e293b;border:2px solid #dc2626;border-radius:14px;padding:28px 32px;box-shadow:0 24px 60px rgba(0,0,0,.55)}"
        ".badge{display:inline-block;background:#dc2626;color:#fff;font-size:12px;font-weight:800;letter-spacing:.08em;padding:4px 10px;border-radius:6px;margin-bottom:10px}"
        "h1{margin:4px 0 10px;font-size:24px;color:#fecaca}h2{margin:0 0 8px;font-size:17px;color:#f8fafc}"
        ".reason{background:#450a0a;border:1px solid #ef4444;border-radius:10px;padding:14px 16px;margin:14px 0;color:#fee2e2}"
        ".laws{background:#0f172a;border:1px solid #334155;border-radius:10px;padding:16px 18px;margin:16px 0}"
        ".laws ul{margin:8px 0 0 18px;padding:0}.laws li{margin-bottom:6px;color:#cbd5e1;font-size:14px}"
        ".grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:14px;margin:16px 0}"
        ".box{background:#0f172a;border:1px solid #334155;border-radius:10px;padding:16px 18px;margin-top:14px}"
        ".cta{display:inline-block;margin-top:8px;background:#16a34a;color:#fff;text-decoration:none;font-weight:700;padding:11px 16px;border-radius:8px}"
        ".mid code{background:#1e293b;padding:4px 8px;border-radius:6px;font-size:15px;color:#fbbf24;user-select:all}"
        "textarea{width:100%;box-sizing:border-box;padding:10px;border-radius:8px;border:1px solid #475569;background:#1e293b;color:#f8fafc;font-family:monospace;font-size:13px;margin:8px 0}"
        "button{background:#0284c7;color:#fff;border:0;border-radius:8px;padding:10px 16px;font-weight:700;font-size:14px;cursor:pointer}"
        ".alert{background:#991b1b;color:#fff;padding:10px 14px;border-radius:8px;margin:12px 0}"
        ".meta{font-size:13px;color:#94a3b8;margin-top:14px}"
        "</style></head><body><div class='wrap'>"
        f"<span class='badge'>LOCKOUT CODE: {esc(code)}</span> "
        f"<span class='badge' style='background:#334155'>INCIDENT ID: {esc(inc_id)}</span>"
        f"<div style='display:flex;align-items:center;gap:14px;margin-bottom:10px'><img src='/brand/walt.png' alt='WALT' style='width:56px;height:56px;border-radius:50%'><img src='/brand/tomey-seal.png' alt='Official Tomey General Company LLC Seal of Quality' style='width:58px;height:58px;object-fit:contain'></div><h1>{esc(headline)}</h1>"
        f"<p>{esc(intro_copy)}</p>"
        f"<div class='reason'><strong>Lockout Detail:</strong> {esc(reason)}</div>"
        + err_box
        + appeal_ok_box
        + "<div class='laws'><h2>Applicable Copyright &amp; Software Protection Laws</h2>"
        "<p style='margin:0;color:#cbd5e1;font-size:14px'>Obtaining, copying, transferring without authorization, or tampering with this software violates federal copyright and anti-circumvention statutes, including:</p>"
        "<ul>"
        "<li><strong>17 U.S.C. &sect; 106 &amp; &sect; 501 (U.S. Copyright Act):</strong> Prohibits unauthorized reproduction, distribution, or derivative use of copyrighted computer software.</li>"
        "<li><strong>17 U.S.C. &sect; 504 &amp; &sect; 506:</strong> Provides civil statutory damages of up to $150,000 per willful infringement as well as criminal penalties for willful copyright infringement.</li>"
        "<li><strong>17 U.S.C. &sect; 1201 (Digital Millennium Copyright Act — Anti-Circumvention):</strong> Prohibits bypassing or removing technological access controls and hardware-binding mechanisms.</li>"
        "<li><strong>17 U.S.C. &sect; 1202 (Integrity of Copyright Management Information):</strong> Prohibits intentionally removing or altering embedded identifying and copyright integrity data.</li>"
        "</ul></div>"
        "<div class='grid'>"
        "<div class='box'><h2>Purchase an Official License</h2>"
        f"<p style='font-size:14px;color:#cbd5e1'>Own WALT outright with a <strong>{esc(DEFAULT_LICENSE_PRICE)}</strong> — no recurring subscriptions.</p>"
        f"<p style='font-size:13px;color:#94a3b8;word-break:break-all'>{esc(purchase_url)}</p>"
        f"<a class='cta' href='{esc(purchase_url)}' target='_blank' rel='noopener noreferrer'>Purchase Official License</a></div>"
        "<div class='box'><h2>Not a Pirated Copy? Appeal / Hardware Transfer</h2>"
        "<p style='font-size:14px;color:#cbd5e1'>If you hit a bug, purchased WALT legitimately, or upgraded your computer hardware, email us or submit an appeal below and we will review your case individually:</p>"
        + (f"<p style='font-size:15px'><strong>Phone:</strong> {esc(phone)}<br><strong>Email:</strong> {esc(email)}</p>" if phone else f"<p style='font-size:15px'><strong>Email:</strong> {esc(email)}</p>")
        + f"<p style='font-size:13px;color:#94a3b8'>Reference Incident ID <code>{esc(inc_id)}</code>, Lockout Code <code>{esc(code)}</code>, and your Machine ID.</p></div>"
        "</div>"
        + '<div class="box"><h2>Submit an Appeal / Request Review Online</h2>'
        + '<p style="font-size:14px;color:#cbd5e1">Send your Machine ID and Incident ID directly to our support team for individual case review or a fresh copy:</p>'
        + '<form method="post" action="/license/appeal">'
        + '<input name="contact_name" type="text" required placeholder="Your name or business name" style="width:100%;box-sizing:border-box;padding:9px 10px;border-radius:8px;border:1px solid #475569;background:#1e293b;color:#f8fafc;margin:6px 0">'
        + '<input name="contact_info" type="text" required placeholder="Best phone number or email to reach you" style="width:100%;box-sizing:border-box;padding:9px 10px;border-radius:8px;border:1px solid #475569;background:#1e293b;color:#f8fafc;margin:6px 0">'
        + f'<input name="order_number" type="text" value="{esc(prefill_order)}" placeholder="Original order number (optional)" style="width:100%;box-sizing:border-box;padding:9px 10px;border-radius:8px;border:1px solid #475569;background:#1e293b;color:#f8fafc;margin:6px 0">'
        + '<textarea name="explanation" rows="2" required placeholder="Briefly explain what happened (e.g., replaced motherboard, reinstalled OS, or suspected bug)"></textarea>'
        + '<button type="submit" style="background:#d97706">Submit Case Appeal</button></form></div>'
        + activation_section
        + f"<p class='meta'>Disclosure: For license verification and appeal tracking, this Incident ID (<code>{esc(inc_id)}</code>), Lockout Code (<code>{esc(code)}</code>), Machine ID (<code>{esc(mid)}</code>), and license identifier (no customer or shop records) are logged with Tomey General Company LLC.</p>"
        "</div></body></html>"
    )


def render_license_page(con, *, status: str = "", error: str = "") -> str:
    """Render the in-app License & Hardware Binding page (/license)."""
    import shop_ui

    esc = html.escape
    guard = check_runtime_guard(con)
    lic = guard.get("license") or {}
    mid = guard.get("machine_id") or machine_id()
    cov_ok, cov_digest, _ = verify_covenant_integrity()

    notice = ""
    if status == "activated":
        notice = '<div class="notice" style="margin-bottom:14px">Hardware-bound one-time license activated on this machine.</div>'
    if error:
        notice += f'<div class="notice" style="margin-bottom:14px;border-left:4px solid #b91c1c"><strong>Error:</strong> {esc(error)}</div>'

    import editions as _editions

    ent = active_entitlements(con)
    unlocked_set = set(ent.get("modules") or [])
    if guard["code"] == "OK":
        lic_summary = (
            f"<p><strong>Status:</strong> Active &amp; Hardware-Locked ({esc(ent['edition_name'])})</p>"
            f"<p><strong>Licensed to:</strong> {esc(str(lic.get('licensee', '')))} "
            f"&middot; <strong>Order:</strong> {esc(str(lic.get('order_id', '') or 'N/A'))} "
            f"&middot; <strong>Issued:</strong> {esc(str(lic.get('issued_at', '')))}</p>"
        )
    else:
        lic_summary = (
            f"<p><strong>Status:</strong> {esc(guard['code'])} — {esc(guard['reason'])}</p>"
            f"<p class='small muted'>Purchase a one-time license ({esc(DEFAULT_LICENSE_PRICE)}) at "
            f"<a href='{esc(_purchase_url())}' target='_blank' rel='noopener noreferrer'>{esc(_purchase_url())}</a>, "
            + (f"or call <strong>{esc(_support_phone())}</strong> for support.</p>" if _support_phone() else f"or email <strong>{esc(_support_email())}</strong> for support.</p>")
        )

    body = (
        '<div class="intro"><div><p class="eyebrow">HARDWARE-LOCKED LICENSE &amp; INTEGRITY</p>'
        '<h1>Software License &amp; Machine Binding</h1>'
        '<p class="muted">WALT uses one-time perpetual licensing cryptographically bound to this physical computer and verified by embedded source-integrity anchors.</p>'
        '</div></div>'
        + notice
        + '<section class="panel"><h2>This Computer\'s Hardware Fingerprint</h2>'
        f'<p><strong>Machine ID:</strong> <code style="font-size:16px;font-weight:700;user-select:all">{esc(mid)}</code></p>'
        f'<p class="small muted">Source Integrity Seal: {"Verified (" + esc(cov_digest[:16]) + "...)" if cov_ok else "LOCKED — TAMPER DETECTED"}</p>'
        + lic_summary
        + '</section>'
        + (
            '<section class="panel"><h2>Unlocked Apps &amp; Suite Bundle</h2>'
            f'<p class="small muted">Active edition: <strong>{esc(ent["edition_name"])}</strong> '
            f'({len(unlocked_set)} of {len(_editions.ALL_MODULES)} apps unlocked'
            + (
                ' &mdash; Complete Suite active)'
                if ent["is_suite"]
                else f' &mdash; unlock all 5 apps with the Complete Suite (<strong>${_editions.SUITE_PRICE_USD}</strong>)'
            )
            + '</p><div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:10px;margin-top:12px">'
            + "".join(
                f'<div style="border:1px solid {"#00c4bf" if sku in unlocked_set else "#334155"};border-radius:10px;padding:10px 12px">'
                f'<div style="display:flex;justify-content:space-between;gap:8px;align-items:center">'
                f'<strong>{esc(_editions.MODULE_SPECS[sku].short_name)}</strong>'
                + (
                    '<span style="color:#00c4bf;font-weight:700;font-size:12px">UNLOCKED</span>'
                    if sku in unlocked_set
                    else f'<span class="small muted">${_editions.MODULE_SPECS[sku].price_usd}</span>'
                )
                + f'</div><p class="small muted" style="margin:6px 0 0">{esc(_editions.MODULE_SPECS[sku].tagline)}</p></div>'
                for sku in _editions.ALL_MODULES
            )
            + '</div></section>'
        )
        + '<section class="panel"><h2>Activate or Update Hardware-Bound License Key</h2>'
        '<p class="small muted">Paste your Gumroad license key (verified once online and hardware-bound to your Machine ID above, then runs offline forever) or an offline signed ELG1 key.</p>'
        '<form method="post" action="/license/activate">'
        '<label>License Key (Gumroad key or ELG1... key)<textarea name="license_key" rows="3" required spellcheck="false" placeholder="XXXXXXXX-XXXXXXXX-XXXXXXXX-XXXXXXXX or ELG1.eyJ..."></textarea></label>'
        '<div class="footactions"><button type="submit">Verify &amp; Activate License</button></div>'
        '</form></section>'
    )
    return shop_ui.page_shell(body)
