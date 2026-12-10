# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for self-contained El Grande desktop builds (Windows & macOS)."""

import os
from pathlib import Path
import sys
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
ICON_DIR = ROOT / "build" / "icons"

datas = []

# Bake EL_GRANDE_REQUIRE_LICENSE=1 + edition profile into all PyInstaller desktop builds
sys.path.insert(0, str(ROOT / "integrations" / "all_by_devoll"))
import editions as _el_editions
_build_sku = os.environ.get("EL_GRANDE_EDITION", "suite").strip().lower() or "suite"
_build_spec = _el_editions.EDITIONS.get(_build_sku, _el_editions.EDITIONS["suite"])
_edition_env_lines = [
    f"# El Grande Packaged Edition Profile — {_build_spec.name}",
    f"EL_GRANDE_EDITION={_build_spec.sku}",
    "EL_GRANDE_REQUIRE_LICENSE=1",
]
for _ek, _ev in sorted(_el_editions.default_env_for_edition(_build_spec.modules).items()):
    _edition_env_lines.append(f"{_ek}={_ev}")
_edition_env_path = ROOT / "build" / "edition.env"
_edition_env_path.parent.mkdir(parents=True, exist_ok=True)
_edition_env_path.write_text("\n".join(_edition_env_lines) + "\n", encoding="utf-8")
datas.append((str(_edition_env_path), "."))

# Keep all Desk .py sources & brand PNGs on disk so covenant verification & templates work 100%
abd_dir = ROOT / "integrations" / "all_by_devoll"
for py in sorted(abd_dir.glob("*.py")):
    if py.name.startswith("test_"):
        continue
    datas.append((str(py), "integrations/all_by_devoll"))

for png in sorted((abd_dir / "brand").glob("*.png")):
    datas.append((str(png), "integrations/all_by_devoll/brand"))

# Include full outreach workspace (excluding caches, tests, runtime DBs)
outreach_dir = ROOT / "outreach"
skip_dirs = {"__pycache__", "tests", "logs", "exports", "profile"}
skip_files = {".env", "leads.db"}
for path in sorted(outreach_dir.rglob("*")):
    if not path.is_file():
        continue
    rel = path.relative_to(outreach_dir)
    if any(part in skip_dirs for part in rel.parts) or rel.name in skip_files or path.suffix == ".pyc":
        continue
    dest = Path("outreach") / rel.parent
    datas.append((str(path), str(dest)))

# Include tzdata & reportlab data files so ZoneInfo and PDF generation work offline everywhere
datas += collect_data_files("tzdata")
datas += collect_data_files("reportlab")
datas += collect_data_files("certifi")

hiddenimports = sorted(set(
    [
        "flask",
        "jinja2",
        "werkzeug",
        "httpx",
        "httpcore",
        "anyio",
        "sniffio",
        "h11",
        "certifi",
        "idna",
        "dotenv",
        "dns",
        "dns.resolver",
        "dns.rdatatype",
        "PIL",
        "PIL.Image",
        "reportlab",
        "reportlab.pdfgen",
        "reportlab.pdfgen.canvas",
        "reportlab.lib.pagesizes",
        "reportlab.lib.colors",
        "reportlab.lib.utils",
        "tzdata",
        "zoneinfo",
        "sqlite3",
        "imaplib",
        "smtplib",
        "email.mime.multipart",
        "email.mime.text",
        "email.mime.image",
        "email.mime.application",
        "email.parser",
        "email.header",
        "email.policy",
        "email.message",
        "email.utils",
        "http",
        "http.client",
        "http.cookies",
        "http.server",
        "ast",
        "base64",
        "calendar",
        "collections",
        "contextlib",
        "csv",
        "dataclasses",
        "datetime",
        "decimal",
        "functools",
        "hashlib",
        "hmac",
        "html",
        "html.parser",
        "importlib",
        "io",
        "ipaddress",
        "itertools",
        "json",
        "logging",
        "platform",
        "random",
        "secrets",
        "socket",
        "ssl",
        "string",
        "subprocess",
        "tempfile",
        "textwrap",
        "threading",
        "unicodedata",
        "urllib.error",
        "urllib.parse",
        "urllib.request",
        "uuid",
        "xml.sax.saxutils",
        "zipfile",
        "tkinter",
        "tkinter.messagebox",
    ]
    + collect_submodules("dns")
    + collect_submodules("reportlab.graphics")
    + collect_submodules("reportlab.pdfbase")
))

icon_file = None
if sys.platform == "win32" and (ICON_DIR / "el-grande.ico").is_file():
    icon_file = str(ICON_DIR / "el-grande.ico")
elif sys.platform == "darwin" and (ICON_DIR / "el-grande.icns").is_file():
    icon_file = str(ICON_DIR / "el-grande.icns")

a = Analysis(
    [str(ROOT / "packaging" / "el_grande_desktop.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "playwright"],
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ElGrande",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=icon_file,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    name="ElGrande",
)

_MAC_EDITION_META = {
    "suite": ("WALT", "com.tomeygeneral.elgrande"),
    "outreach": ("WALT Outreach", "com.tomeygeneral.elgrande.outreach"),
    "dialer": ("WALT Dialer", "com.tomeygeneral.elgrande.dialer"),
    "pos": ("WALT POS", "com.tomeygeneral.elgrande.pos"),
    "shop_desk": ("WALT Shop Desk", "com.tomeygeneral.elgrande.shopdesk"),
    "bank_ledger": ("WALT Bank Ledger", "com.tomeygeneral.elgrande.bankledger"),
}
_mac_label, _mac_bundle_id = _MAC_EDITION_META.get(
    _build_spec.sku, ("WALT", "com.tomeygeneral.elgrande")
)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name=f"{_mac_label}.app",
        icon=icon_file,
        bundle_identifier=_mac_bundle_id,
        info_plist={
            "CFBundleDisplayName": _mac_label,
            "CFBundleShortVersionString": "0.18.34",
            "CFBundleVersion": "0.18.34",
            "NSHighResolutionCapable": True,
            "LSUIElement": False,
        },
    )
