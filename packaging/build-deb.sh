#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
VERS="${1:-0.18.31}"
EDITION="${2:-${EL_GRANDE_EDITION:-suite}}"
OUT="$ROOT/artifacts"
PKG="$ROOT/build/el-grande-package"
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
python3 - "$EDITION" "$PKG/opt/el-grande/edition.env" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, str(Path("integrations/all_by_devoll").resolve()))
import editions
sku = sys.argv[1].strip().lower() or "suite"
spec = editions.EDITIONS.get(sku, editions.EDITIONS["suite"])
lines = [
    f"# El Grande Edition Profile — {spec.name}",
    f"EL_GRANDE_EDITION={spec.sku}",
    "EL_GRANDE_REQUIRE_LICENSE=1",
]
for k, v in sorted(editions.default_env_for_edition(spec.modules).items()):
    lines.append(f"{k}={v}")
Path(sys.argv[2]).write_text("\n".join(lines) + "\n", encoding="utf-8")
PY
chmod 644 "$PKG/opt/el-grande/edition.env"

install -D -m 0644 LICENSE "$PKG/usr/share/doc/el-grande/copyright"
cat >"$PKG/DEBIAN/control" <<EOF
Package: el-grande
Version: $VERS
Section: office
Priority: optional
Architecture: all
Maintainer: Tomey General Company <noreply@github.com>
Depends: python3 (>= 3.10), python3-tk, python3-reportlab, python3-flask, python3-httpx, python3-dnspython, python3-dotenv
Description: El Grande local operations and outreach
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
        runuser -u "$user" -- env XDG_RUNTIME_DIR="/run/user/$uid" DBUS_SESSION_BUS_ADDRESS="unix:path=$bus" systemctl --user try-restart el-grande-desk.service el-grande-outreach.service el-grande-qwen-controller.service || echo "El Grande service restart failed for $user" >&2
    done
fi
exit 0
POSTINST
chmod 755 "$PKG/DEBIAN/postinst"
dpkg-deb --root-owner-group --build "$PKG" "$OUT/el-grande_${VERS}_all.deb"
echo "Package: $OUT/el-grande_${VERS}_all.deb"
