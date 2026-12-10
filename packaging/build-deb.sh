#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT="$PWD"
VERS="${1:-0.18.34}"
EDITION="${2:-${EL_GRANDE_EDITION:-suite}}"
OUT="$ROOT/artifacts"
PKG="$ROOT/build/el-grande-package-${EDITION}"

case "$EDITION" in
    outreach)    OUT_NAME="WALT-Outreach-Linux-v${VERS}_all.deb";    APP_LABEL="WALT Outreach";    PKG_NAME="walt-outreach" ;;
    dialer)      OUT_NAME="WALT-Dialer-Linux-v${VERS}_all.deb";      APP_LABEL="WALT Dialer";      PKG_NAME="walt-dialer" ;;
    pos)         OUT_NAME="WALT-POS-Linux-v${VERS}_all.deb";         APP_LABEL="WALT POS";         PKG_NAME="walt-pos" ;;
    shop_desk)   OUT_NAME="WALT-Shop-Desk-Linux-v${VERS}_all.deb";   APP_LABEL="WALT Shop Desk";   PKG_NAME="walt-shop-desk" ;;
    bank_ledger) OUT_NAME="WALT-Bank-Ledger-Linux-v${VERS}_all.deb"; APP_LABEL="WALT Bank Ledger"; PKG_NAME="walt-bank-ledger" ;;
    suite|*)     EDITION="suite"; OUT_NAME="el-grande_${VERS}_all.deb"; APP_LABEL="WALT"; PKG_NAME="el-grande" ;;
esac

ALL_EDITION_PKGS="el-grande walt-outreach walt-dialer walt-pos walt-shop-desk walt-bank-ledger"
OTHER_PKGS="$(printf '%s
' $ALL_EDITION_PKGS | grep -vx "$PKG_NAME" | paste -sd ',' - | sed 's/,/, /g')"

rm -rf "$PKG"
mkdir -p "$PKG/DEBIAN" "$PKG/opt/el-grande/integrations/all_by_devoll" \
    "$PKG/opt/el-grande/packaging" \
    "$PKG/opt/el-grande/outreach" \
    "$PKG/usr/share/applications" "$PKG/usr/lib/systemd/user" "$OUT"

find integrations/all_by_devoll -maxdepth 1 -type f -name '*.py' \
    ! -name 'test_*.py' \
    -exec cp -a -t "$PKG/opt/el-grande/integrations/all_by_devoll/" {} +
mkdir -p "$PKG/opt/el-grande/integrations/all_by_devoll/brand"
cp -a integrations/all_by_devoll/brand/*.png "$PKG/opt/el-grande/integrations/all_by_devoll/brand/"
cp -a packaging/el-grande-launcher.py "$PKG/opt/el-grande/packaging/"
cp -a packaging/el-grande.desktop "$PKG/usr/share/applications/"
sed -i "s/^Name=.*/Name=${APP_LABEL}/" "$PKG/usr/share/applications/el-grande.desktop"
mkdir -p "$PKG/usr/share/icons/hicolor/256x256/apps"
if [[ -f build/icons/el-grande.png ]]; then
    cp -a build/icons/el-grande.png "$PKG/usr/share/icons/hicolor/256x256/apps/walt.png"
else
    cp -a integrations/all_by_devoll/brand/walt.png "$PKG/usr/share/icons/hicolor/256x256/apps/walt.png"
fi
cp -a packaging/el-grande-*.service "$PKG/usr/lib/systemd/user/"
cp -a packaging/el-grande-*.timer "$PKG/usr/lib/systemd/user/"
tar -C outreach --exclude='__pycache__' --exclude='*.pyc' \
    --exclude='.env' --exclude='leads.db' --exclude='logs' \
    --exclude='exports' --exclude='profile' --exclude='tests' -cf - . | \
    tar -C "$PKG/opt/el-grande/outreach" -xf -
if [[ -f packaging/private/manistee-county-prospects.csv ]]; then
    install -D -m 0644 packaging/private/manistee-county-prospects.csv \
        "$PKG/opt/el-grande/outreach/data/manistee-county-prospects.csv"
fi
python3 - "$EDITION" "$PKG/opt/el-grande/edition.env" <<'EMBED_PY'
import sys
from pathlib import Path
sys.path.insert(0, str(Path("integrations/all_by_devoll").resolve()))
import editions
sku = sys.argv[1].strip().lower() or "suite"
spec = editions.EDITIONS.get(sku, editions.EDITIONS["suite"])
lines = [
    f"# WALT Edition Profile — {spec.name}",
    f"EL_GRANDE_EDITION={spec.sku}",
    "EL_GRANDE_REQUIRE_LICENSE=1",
]
for k, v in sorted(editions.default_env_for_edition(spec.modules).items()):
    lines.append(f"{k}={v}")
Path(sys.argv[2]).write_text("\n".join(lines) + "\n", encoding="utf-8")
EMBED_PY
chmod 644 "$PKG/opt/el-grande/edition.env"
install -D -m 0644 LICENSE "$PKG/usr/share/doc/${PKG_NAME}/copyright"

cat >"$PKG/DEBIAN/control" <<EOF
Package: ${PKG_NAME}
Version: ${VERS}
Section: office
Priority: optional
Architecture: all
Conflicts: ${OTHER_PKGS}
Replaces: ${OTHER_PKGS}
Maintainer: Tomey General Company <noreply@github.com>
Depends: python3 (>= 3.10), python3-tk, python3-reportlab, python3-flask, python3-httpx, python3-dnspython, python3-dotenv
Description: ${APP_LABEL} local operations and outreach (${EDITION})
 Local jobs, inventory, invoicing, cashbook, prospect management, and paced
 email outreach with an authenticated local Qwen controller.
EOF

chmod 755 "$PKG/opt/el-grande/packaging/el-grande-launcher.py"
cat >"$PKG/DEBIAN/postinst" <<'POSTINST'
#!/bin/sh
set -e
if [ "$1" = configure ] && [ -n "${2:-}" ]; then
    for bus in /run/user/[0-9]*/bus; do
        [ -S "$bus" ] || continue
        uid=${bus#/run/user/}
        uid=${uid%/bus}
        user=$(getent passwd "$uid" | cut -d: -f1)
        [ -n "$user" ] || continue
        runuser -u "$user" -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=$bus" systemctl --user daemon-reload || continue
        runuser -u "$user" -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=$bus" systemctl --user try-restart el-grande-desk.service el-grande-outreach.service el-grande-qwen-controller.service || echo "WALT service restart failed for $user" >&2
    done
fi
exit 0
POSTINST
chmod 755 "$PKG/DEBIAN/postinst"
dpkg-deb --root-owner-group --build "$PKG" "$OUT/${OUT_NAME}"
echo "Package: $OUT/${OUT_NAME}"
