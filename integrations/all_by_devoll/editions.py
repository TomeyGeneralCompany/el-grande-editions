"""Modular Product Edition Catalog & Route Entitlements for El Grande.

Ships all five $39 standalone El Grande apps AND the $119 Complete Suite from
one shared codebase and one SQLite database. Commercial entitlements are
cryptographically embedded inside the Ed25519-signed ELG1 license payload so
customers can buy one app today and unlock additional apps (or the full suite)
later by pasting an upgraded license key—no reinstall or data migration needed.
"""

from __future__ import annotations

from dataclasses import dataclass
import html
import os
import re
from typing import Iterable

STANDALONE_PRICE_USD = 39
SUITE_PRICE_USD = 119


@dataclass(frozen=True)
class EditionSpec:
    sku: str
    name: str
    short_name: str
    price_usd: int
    tagline: str
    pitch: str
    home_url: str
    services: tuple[str, ...]
    default_env: tuple[tuple[str, str], ...]
    modules: tuple[str, ...]


MODULE_SPECS: dict[str, EditionSpec] = {
    "outreach": EditionSpec(
        sku="outreach",
        name="El Grande Lead Finder & AI Cold Emailer",
        short_name="Lead Finder & Emailer",
        price_usd=STANDALONE_PRICE_USD,
        tagline="Local Google Maps/Chamber scraper, mailbox verifier, and local AI cold emailer",
        pitch="Local Google Maps & Chamber scraper, SMTP mailbox verifier, and Qwen3:4b cold emailer with $0 monthly API fees.",
        home_url="http://127.0.0.1:5050/prospects",
        services=("desk", "outreach", "qwen-controller"),
        default_env=(
            ("OUTREACH_DISCOVERY_ENABLED", "1"),
            ("OUTREACH_AUTOSEND_ENABLED", "0"),
            ("EL_GRANDE_QWEN_ENABLED", "1"),
        ),
        modules=("outreach",),
    ),
    "dialer": EditionSpec(
        sku="dialer",
        name="El Grande Local Power Dialer",
        short_name="Power Dialer",
        price_usd=STANDALONE_PRICE_USD,
        tagline="Twilio prospect-first power dialer with call-window rules",
        pitch="Twilio prospect-first power dialer with whisper screening, daily caps, and call-window rules—no $99/mo CRM required.",
        home_url="http://127.0.0.1:5050/dialer",
        services=("desk", "outreach"),
        default_env=(
            ("OUTREACH_DIALER_MODE", "prospect_first"),
            ("OUTREACH_DIALER_DAILY_CAP", "40"),
            ("OUTREACH_DIALER_WHISPER", "1"),
        ),
        modules=("dialer",),
    ),
    "pos": EditionSpec(
        sku="pos",
        name="El Grande Offline POS & Checkout",
        short_name="Offline POS",
        price_usd=STANDALONE_PRICE_USD,
        tagline="Offline-first register, receipt printer, PDF invoices, and payment links",
        pitch="Offline-first cash register, barcode catalog, cash drawer kick, PDF invoices, and Stripe/Square/PayPal payment links.",
        home_url="http://127.0.0.1:8765/pos",
        services=("desk",),
        default_env=(
            ("POS_TAX_RATE_PCT", "6.0"),
            ("POS_PRINTER_MODE", "browser"),
            ("POS_DRAWER_KICK", "0"),
        ),
        modules=("pos",),
    ),
    "shop_desk": EditionSpec(
        sku="shop_desk",
        name="El Grande Trades Shop Desk & Auto-Reminders",
        short_name="Trades Shop Desk",
        price_usd=STANDALONE_PRICE_USD,
        tagline="Work orders, quotes, parts auto-reorder, and automated customer reminders",
        pitch="Work orders, customer quotes & one-click approvals, parts inventory with auto-reorder, recurring plans, and automated appointment/overdue reminders.",
        home_url="http://127.0.0.1:8765/#dashboard",
        services=("desk", "qwen-controller"),
        default_env=(
            ("EL_GRANDE_AUTO_INVOICE_ENABLED", "1"),
            ("EL_GRANDE_AUTO_ORDER_ENABLED", "1"),
            ("EL_GRANDE_AUTO_APPT_REMINDERS", "1"),
            ("EL_GRANDE_AUTO_OVERDUE_REMINDERS", "1"),
            ("EL_GRANDE_AUTO_RECURRING_ENABLED", "1"),
        ),
        modules=("shop_desk",),
    ),
    "bank_ledger": EditionSpec(
        sku="bank_ledger",
        name="El Grande Local Bank Ledger & Tax Export",
        short_name="Bank Ledger & Tax",
        price_usd=STANDALONE_PRICE_USD,
        tagline="Local bank transaction tracker, Owner Vault, and accountant tax export",
        pitch="Plaid read-only bank import, local SQLite cashbook, safe cash count, Owner Vault, and clean accountant tax exports to replace QuickBooks.",
        home_url="http://127.0.0.1:8765/bank",
        services=("desk",),
        default_env=(),
        modules=("bank_ledger",),
    ),
}

ALL_MODULES: tuple[str, ...] = tuple(MODULE_SPECS.keys())

SUITE_SPEC = EditionSpec(
    sku="suite",
    name="El Grande Complete Suite",
    short_name="Complete Suite",
    price_usd=SUITE_PRICE_USD,
    tagline="All 5 El Grande apps unified on one local database (save $76)",
    pitch="All five standalone apps unified on one offline-first SQLite database: Lead Finder & AI Emailer, Power Dialer, Offline POS, Trades Shop Desk, and Bank Ledger & Tax Export.",
    home_url="http://127.0.0.1:8765/#dashboard",
    services=("desk", "outreach", "qwen-controller"),
    default_env=(
        ("OUTREACH_DISCOVERY_ENABLED", "1"),
        ("OUTREACH_AUTOSEND_ENABLED", "0"),
        ("OUTREACH_DIALER_MODE", "prospect_first"),
        ("OUTREACH_DIALER_DAILY_CAP", "40"),
        ("OUTREACH_DIALER_WHISPER", "1"),
        ("EL_GRANDE_AUTO_INVOICE_ENABLED", "1"),
        ("EL_GRANDE_AUTO_ORDER_ENABLED", "1"),
        ("EL_GRANDE_AUTO_APPT_REMINDERS", "1"),
        ("EL_GRANDE_AUTO_OVERDUE_REMINDERS", "1"),
        ("EL_GRANDE_AUTO_RECURRING_ENABLED", "1"),
    ),
    modules=ALL_MODULES,
)

EDITIONS: dict[str, EditionSpec] = {
    **MODULE_SPECS,
    "suite": SUITE_SPEC,
}

_SKU_ALIASES: dict[str, str] = {
    "all": "suite",
    "full": "suite",
    "full_suite": "suite",
    "el-grande": "suite",
    "lead_finder": "outreach",
    "emailer": "outreach",
    "cold_emailer": "outreach",
    "power_dialer": "dialer",
    "register": "pos",
    "checkout": "pos",
    "trades": "shop_desk",
    "desk": "shop_desk",
    "shop": "shop_desk",
    "bank": "bank_ledger",
    "ledger": "bank_ledger",
    "tax": "bank_ledger",
}


def normalize_entitlements(raw: str | Iterable[str] | None) -> list[str]:
    """Validate and canonicalize module entitlements in stable catalog order."""
    if raw is None:
        return list(ALL_MODULES)
    if isinstance(raw, str):
        tokens = [t.strip().lower() for t in re.split(r"[,;\s]+", raw.strip()) if t.strip()]
    else:
        tokens = [str(t or "").strip().lower() for t in raw if str(t or "").strip()]
    if not tokens:
        raise ValueError("At least one edition or module SKU is required")

    selected: set[str] = set()
    for tok in tokens:
        canon = _SKU_ALIASES.get(tok, tok)
        if canon == "suite":
            return list(ALL_MODULES)
        if canon not in MODULE_SPECS:
            valid = ", ".join((*ALL_MODULES, "suite"))
            raise ValueError(f"Unknown El Grande module SKU {tok!r}. Valid SKUs: {valid}")
        selected.add(canon)
    return [m for m in ALL_MODULES if m in selected]


def edition_sku_for_modules(modules: Iterable[str]) -> str:
    canon = normalize_entitlements(modules)
    if len(canon) == len(ALL_MODULES):
        return "suite"
    if len(canon) == 1:
        return canon[0]
    return "custom"


def edition_label_for_modules(modules: Iterable[str]) -> str:
    canon = normalize_entitlements(modules)
    if len(canon) == len(ALL_MODULES):
        return SUITE_SPEC.name
    if len(canon) == 1:
        return MODULE_SPECS[canon[0]].name
    return "El Grande Custom Bundle (" + " + ".join(MODULE_SPECS[m].short_name for m in canon) + ")"


def home_url_for_modules(modules: Iterable[str]) -> str:
    canon = normalize_entitlements(modules)
    if len(canon) == len(ALL_MODULES) or "shop_desk" in canon:
        return SUITE_SPEC.home_url
    for preferred in ("pos", "bank_ledger", "outreach", "dialer"):
        if preferred in canon:
            return MODULE_SPECS[preferred].home_url
    return SUITE_SPEC.home_url


def home_desk_path_for_modules(modules: Iterable[str]) -> str:
    """Return the preferred Desk path (or external Outreach URL) when '/' is requested."""
    canon = normalize_entitlements(modules)
    if "shop_desk" in canon:
        return "/"
    if "pos" in canon:
        return "/pos"
    if "bank_ledger" in canon:
        return "/bank"
    if "outreach" in canon:
        return "http://127.0.0.1:5050/prospects"
    if "dialer" in canon:
        return "http://127.0.0.1:5050/dialer"
    return "/license"


def required_services_for_modules(modules: Iterable[str]) -> tuple[str, ...]:
    canon = normalize_entitlements(modules)
    needed: set[str] = {"desk"}
    for m in canon:
        needed.update(MODULE_SPECS[m].services)
    return tuple(s for s in ("qwen-controller", "desk", "outreach") if s in needed)


def default_env_for_edition(sku_or_modules: str | Iterable[str]) -> dict[str, str]:
    canon = normalize_entitlements(sku_or_modules)
    sku = edition_sku_for_modules(canon)
    if sku in EDITIONS:
        env = dict(EDITIONS[sku].default_env)
    else:
        env = {}
        for m in canon:
            env.update(dict(MODULE_SPECS[m].default_env))
    env["EL_GRANDE_EDITION"] = sku if sku != "custom" else ",".join(canon)
    return env


def upgrade_to_suite_price_usd(modules: Iterable[str]) -> int:
    """Credit previously purchased standalone $39 apps toward the $119 Full Suite."""
    canon = normalize_entitlements(modules)
    if len(canon) >= len(ALL_MODULES):
        return 0
    paid_credit = len(canon) * STANDALONE_PRICE_USD
    return max(0, SUITE_PRICE_USD - paid_credit)


def combined_standalone_price_usd() -> int:
    return len(ALL_MODULES) * STANDALONE_PRICE_USD


def suite_savings_usd() -> int:
    return max(0, combined_standalone_price_usd() - SUITE_PRICE_USD)


# ---------------------------------------------------------------------------
# Authoritative Server-Side Route -> Module Mapping
# ---------------------------------------------------------------------------

_DESK_ALWAYS_ALLOWED_EXACT = frozenset({
    "/login",
    "/logout",
    "/setup",
    "/ready",
    "/health",
    "/license",
    "/license/activate",
    "/license/appeal",
    "/settings",
    "/settings/save-business",
    "/settings/save-gateways",
    "/settings/save-automation",
    "/settings/save-pos",
    "/settings/templates",
    "/staff",
    "/staff/create",
    "/staff/toggle",
    "/staff/reset-password",
    "/backup/download",
})


def required_module_for_desk_path(path: str) -> str | None:
    """Return the module SKU required to access a Desk (:8765) path, or None if shared."""
    p = str(path or "/").split("?", 1)[0]
    if p in _DESK_ALWAYS_ALLOWED_EXACT:
        return None
    if p.startswith(("/brand/", "/approve/", "/license/", "/settings/", "/staff/", "/setup/")):
        return None

    # Offline POS & Checkout ($39)
    if p == "/pos" or p.startswith("/pos/"):
        return "pos"
    if p == "/payments" or p.startswith("/payments/"):
        return "pos"

    # Local Bank Ledger & Tax Export ($39)
    if p == "/bank" or p.startswith("/bank/"):
        return "bank_ledger"
    if p == "/owner-vault" or p.startswith("/owner-vault/"):
        return "bank_ledger"
    if p == "/reports/accountant" or p.startswith("/reports/accountant"):
        return "bank_ledger"

    # Trades Shop Desk & Auto-Reminders ($39)
    if (
        p == "/"
        or p.startswith("/ticket/")
        or p.startswith("/tickets/")
        or p.startswith("/jobs")
        or p.startswith("/work-orders")
        or p.startswith("/inventory")
        or p.startswith("/purchases")
        or p.startswith("/recurring")
        or p.startswith("/automation")
        or p.startswith("/calendar")
        or p.startswith("/quotes")
        or p.startswith("/reports/purchases")
        or p.startswith("/parts")
    ):
        return "shop_desk"

    return None


def required_module_for_outreach_path(path: str) -> str | None:
    """Return the module SKU required to access an Outreach/Dialer (:5050) path."""
    p = str(path or "/").split("?", 1)[0]
    if p in ("/health", "/favicon.ico") or p.startswith(("/brand/", "/static/")):
        return None

    # Local Power Dialer ($39)
    if p == "/dialer" or p.startswith("/dialer/") or p.startswith("/api/dialer"):
        return "dialer"

    # Lead Finder & AI Cold Emailer ($39)
    if (
        p == "/"
        or p.startswith("/prospects")
        or p.startswith("/outreach")
        or p.startswith("/email-drafts")
        or p.startswith("/terminal")
        or p.startswith("/api/prospects")
        or p.startswith("/api/outreach")
        or p.startswith("/api/run")
        or p.startswith("/api/stream")
        or p.startswith("/api/email")
        or p.startswith("/api/drafts")
    ):
        return "outreach"

    return "outreach"


def render_upgrade_gate_page(
    required_module: str,
    active_info: dict,
    *,
    desk_base_url: str = "",
) -> str:
    """Render a clean pure-black + teal upgrade prompt when a user hits an unlicensed module."""
    esc = lambda v: html.escape(str(v or ""), quote=True)
    spec = MODULE_SPECS.get(required_module, SUITE_SPEC)
    owned = active_info.get("modules") or []
    owned_names = ", ".join(MODULE_SPECS[m].short_name for m in owned if m in MODULE_SPECS) or "None"
    upgrade_usd = int(active_info.get("upgrade_price_usd", SUITE_PRICE_USD))
    home_url = str(active_info.get("home_url") or (desk_base_url + "/license"))
    license_url = (desk_base_url.rstrip("/") + "/license") if desk_base_url else "/license"
    purchase_url = os.getenv("EL_GRANDE_PURCHASE_URL", "https://tomeygeneral.com/el-grande").strip()

    if upgrade_usd > 0:
        suite_cta = (
            f"Upgrade your existing install to the <strong>El Grande Complete Suite</strong> "
            f"for <strong>${upgrade_usd}</strong> (full ${len(owned) * STANDALONE_PRICE_USD} credit "
            f"applied toward the ${SUITE_PRICE_USD} suite — all 5 apps, zero reinstall)."
        )
    else:
        suite_cta = (
            f"Unlock all 5 apps forever with the <strong>El Grande Complete Suite (${SUITE_PRICE_USD})</strong>."
        )

    cards = []
    for sku in ALL_MODULES:
        m = MODULE_SPECS[sku]
        unlocked = sku in owned
        badge = (
            '<span style="color:#00c4bf;font-weight:700">UNLOCKED</span>'
            if unlocked
            else f'<span style="color:#9ca3af">${m.price_usd} standalone</span>'
        )
        border = "#00c4bf" if sku == required_module else "#1f2937"
        cards.append(
            f'<div style="border:1px solid {border};border-radius:10px;padding:12px 14px;background:#0a0a0a">'
            f'<div style="display:flex;justify-content:space-between;gap:8px;align-items:center">'
            f'<strong style="color:#fff">{esc(m.short_name)}</strong>{badge}</div>'
            f'<p style="margin:6px 0 0;color:#9ca3af;font-size:13px;line-height:1.4">{esc(m.tagline)}</p>'
            f'</div>'
        )

    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(spec.name)} — Unlock Module</title>
<style>
body{{margin:0;background:#000;color:#fff;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;padding:32px 16px}}
.wrap{{max-width:760px;margin:0 auto}}
.card{{background:#080808;border:1px solid #1f2937;border-radius:14px;padding:28px}}
.eyebrow{{color:#00c4bf;font-size:12px;font-weight:700;letter-spacing:.1em;text-transform:uppercase;margin:0 0 8px}}
h1{{margin:0 0 10px;font-size:26px}}
.pitch{{color:#d1d5db;font-size:15px;line-height:1.5;margin:0 0 18px}}
.offer{{background:#031b1b;border:1px solid #00c4bf;border-radius:10px;padding:14px 16px;margin:18px 0;color:#e5f9f8;font-size:14px;line-height:1.5}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:10px;margin:18px 0}}
.actions{{display:flex;flex-wrap:wrap;gap:10px;margin-top:20px}}
.btn{{display:inline-block;padding:10px 16px;border-radius:8px;text-decoration:none;font-weight:700;font-size:14px}}
.primary{{background:#00beb6;color:#000}}
.secondary{{background:#111827;color:#fff;border:1px solid #374151}}
.meta{{color:#9ca3af;font-size:13px;margin-top:14px}}
</style></head><body><div class="wrap"><div class="card">
<p class="eyebrow">MODULE NOT INCLUDED IN CURRENT EDITION</p>
<h1>Unlock {esc(spec.name)}</h1>
<p class="pitch">{esc(spec.pitch)}</p>
<div class="offer">
  <div><strong>Add just this app:</strong> ${spec.price_usd} one-time (no subscription)</div>
  <div style="margin-top:6px"><strong>Best value:</strong> {suite_cta}</div>
</div>
<p class="meta"><strong>Currently unlocked on this machine:</strong> {esc(owned_names)}</p>
<div class="grid">{"".join(cards)}</div>
<div class="actions">
  <a class="btn primary" href="{esc(license_url)}">Paste Upgraded License Key</a>
  <a class="btn secondary" href="{esc(home_url)}">Back to Your Active App</a>
  <a class="btn secondary" href="{esc(purchase_url)}" target="_blank" rel="noopener noreferrer">View Suite Pricing</a>
</div>
</div></div></body></html>"""
