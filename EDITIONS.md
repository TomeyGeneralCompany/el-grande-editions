# El Grande — Modular Editions & Suite Bundle

This cloned repository implements the **single-codebase, multi-edition ("Microsoft Office") model** on top of `TomeyGeneralCompany/el-grande` so you can evaluate it side-by-side against packaging 5 separate repos/apps.

## Pricing & Bundle Math

| SKU | Standalone App | One-Time Price | Home URL | Services Started |
|---|---|---:|---|---|
| `outreach` | **El Grande Lead Finder & AI Cold Emailer** | **$39** | `http://127.0.0.1:5050/prospects` | Desk, Outreach, Qwen |
| `dialer` | **El Grande Local Power Dialer** | **$39** | `http://127.0.0.1:5050/dialer` | Desk, Outreach |
| `pos` | **El Grande Offline POS & Checkout** | **$39** | `http://127.0.0.1:8765/pos` | Desk only |
| `shop_desk` | **El Grande Trades Shop Desk & Auto-Reminders** | **$39** | `http://127.0.0.1:8765/#dashboard` | Desk, Qwen |
| `bank_ledger` | **El Grande Local Bank Ledger & Tax Export** | **$39** | `http://127.0.0.1:8765/bank` | Desk only |
| `suite` | **El Grande Complete Suite (All 5 Apps)** | **$119** | `http://127.0.0.1:8765/#dashboard` | All services |

- **1 app:** $39 &nbsp;|&nbsp; **2 apps:** $78 &nbsp;|&nbsp; **3 apps:** $117 &nbsp;|&nbsp; **All 5 separately:** $195
- **Complete Suite ($119):** Anyone who wants 3 apps ($117) pays **$2 more** and gets all 5 forever (saving **$76**).
- **Flat suite pricing:** Each standalone app is **$39** and the Complete Suite is **$119** flat (no partial upgrade credit). Buyers who later purchase additional standalone apps or the Complete Suite simply paste their new key on `/license` to unlock those modules immediately on their existing local SQLite database.

---

## Try Every Edition Right Now (No Reinstall Needed)

```bash
# 1. Print the 5 standalone apps + $119 Suite matrix
python3 packaging/build_editions.py --list

# 2. Preview any edition live on localhost
python3 packaging/build_editions.py --preview pos
python3 packaging/build_editions.py --preview dialer
python3 packaging/build_editions.py --preview outreach
python3 packaging/build_editions.py --preview shop_desk
python3 packaging/build_editions.py --preview bank_ledger
python3 packaging/build_editions.py --preview pos,bank_ledger
python3 packaging/build_editions.py --preview suite

# 3. Generate all 6 branded installer profiles (edition.env + .desktop + manifest.json)
python3 packaging/build_editions.py --generate-profiles
```

## Mint Edition-Locked Keys (Offline Vendor Tool)

```bash
# List available SKUs
python3 tools/el_grande_license_tool.py --list-editions

# Mint a single $39 POS key
python3 tools/el_grande_license_tool.py --mint \
  --machine-id ELG-HW-1A2B-3C4D-5E6F-7A8B \
  --customer "Joe's Auto Repair" \
  --order "ORD-1001" \
  --edition pos

# Mint a custom 2-app key (POS + Bank Ledger)
python3 tools/el_grande_license_tool.py --mint \
  --machine-id ELG-HW-1A2B-3C4D-5E6F-7A8B \
  --customer "Joe's Auto Repair" \
  --order "ORD-1002" \
  --modules pos,bank_ledger

# Mint a $119 Complete Suite key
python3 tools/el_grande_license_tool.py --mint \
  --machine-id ELG-HW-1A2B-3C4D-5E6F-7A8B \
  --customer "Joe's Auto Repair" \
  --order "ORD-1003" \
  --edition suite
```

## Safeguards Built In
- **Signed entitlements:** Unlocked modules are embedded inside the offline Ed25519-signed `ELG1` license payload (`integrations/all_by_devoll/license_guard.py`). Once activated, local environment variables (`EL_GRANDE_EDITION`) cannot expand access beyond the signed key.
- **Server-side route gating on both ports:** Every GET, POST, and API route on Desk (`:8765`) and Outreach/Dialer (`:5050`) verifies signed entitlements server-side. Direct navigation to locked apps returns `403` with an upgrade screen (or JSON `module_not_licensed` on API routes), and the sidebar hides locked modules.
- **7-module integrity seal untouched:** All 7 `_COVENANT_ANCHOR` modules remain intact in one codebase, preserving `EXPECTED_COVENANT_SHA256` without alteration.
- **Legacy key compatibility:** Older `ELG1` keys minted without an `entitlements` field automatically unlock the full `suite`.
- **Lean startup for standalone buyers:** `pos` and `bank_ledger` editions only boot Desk (`:8765`), skipping Ollama/Qwen and the Flask Outreach service.

## Zero-Server Gumroad Activation (Alternative to Minting `ELG1` Keys)

`/license` accepts **both** Gumroad license keys and offline-signed `ELG1` keys:

1. Configure your 6 Gumroad `product_id`s in `integrations/all_by_devoll/license_guard.py` (`GUMROAD_PRODUCT_IDS`) or via environment variables (`EL_GRANDE_GUMROAD_PRODUCT_ID_OUTREACH`, `_DIALER`, `_POS`, `_SHOP_DESK`, `_BANK_LEDGER`, `_SUITE`, or `EL_GRANDE_GUMROAD_PRODUCT_IDS` JSON).
2. On first boot, the buyer pastes their Gumroad license key on `/license`. El Grande calls Gumroad's `/v2/licenses/verify` once (capped at `2` machine activations via `GUMROAD_MAX_USES`), binds the verified edition to the local `ELG-HW-...` Machine ID as an `ELG-GUM1` receipt, and runs **100% offline forever after**.
