#!/usr/bin/env bash
# Builds a ChromeOS (Crostini Linux) double-click .deb installer that works on
# both Intel/AMD and ARM Chromebooks without requiring systemd --user.
set -euo pipefail

cd "$(dirname "$0")/.."
ROOT="$PWD"
VERS="${1:-0.18.29}"
EDITION="${2:-${EL_GRANDE_EDITION:-suite}}"
OUT="$ROOT/artifacts"
PKG="$ROOT/build/el-grande-chromeos-package"

rm -rf "$PKG"
mkdir -p "$PKG/DEBIAN" \
    "$PKG/opt/el-grande-chromeos/integrations/all_by_devoll/brand" \
    "$PKG/opt/el-grande-chromeos/packaging" \
    "$PKG/opt/el-grande-chromeos/outreach" \
    "$PKG/usr/local/bin" \
    "$PKG/usr/share/applications" \
    "$PKG/usr/share/icons/hicolor/256x256/apps" \
    "$OUT"

find integrations/all_by_devoll -maxdepth 1 -type f -name '*.py' \
    ! -name 'test_*.py' \
    -exec cp -a -t "$PKG/opt/el-grande-chromeos/integrations/all_by_devoll/" {} +
cp -a integrations/all_by_devoll/brand/*.png "$PKG/opt/el-grande-chromeos/integrations/all_by_devoll/brand/"
cp -a packaging/el_grande_desktop.py "$PKG/opt/el-grande-chromeos/packaging/"
chmod 755 "$PKG/opt/el-grande-chromeos/packaging/el_grande_desktop.py"

tar -C outreach --exclude='__pycache__' --exclude='*.pyc' \
    --exclude='.env' --exclude='leads.db' --exclude='logs' \
    --exclude='exports' --exclude='profile' --exclude='tests' -cf - . | \
    tar -C "$PKG/opt/el-grande-chromeos/outreach" -xf -

if [[ -f build/icons/el-grande.png ]]; then
    cp -a build/icons/el-grande.png "$PKG/usr/share/icons/hicolor/256x256/apps/el-grande.png"
else
    cp -a integrations/all_by_devoll/brand/tomey.png "$PKG/usr/share/icons/hicolor/256x256/apps/el-grande.png"
fi

python3 - "$EDITION" "$PKG/opt/el-grande-chromeos/edition.env" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, str(Path("integrations/all_by_devoll").resolve()))
import editions
sku = sys.argv[1].strip().lower() or "suite"
spec = editions.EDITIONS.get(sku, editions.EDITIONS["suite"])
lines = [
    f"# El Grande ChromeOS Edition Profile — {spec['name']}",
    f"EL_GRANDE_EDITION={spec['sku']}",
    "EL_GRANDE_REQUIRE_LICENSE=1",
]
for k, v in sorted(editions.default_env_for_edition(spec["modules"]).items()):
    lines.append(f"{k}={v}")
Path(sys.argv[2]).write_text("\n".join(lines) + "\n", encoding="utf-8")
PY
chmod 644 "$PKG/opt/el-grande-chromeos/edition.env"

cat >"$PKG/usr/local/bin/el-grande-chromeos" <<EOF
#!/usr/bin/env bash
export EL_GRANDE_REQUIRE_LICENSE=1
export EL_GRANDE_EDITION="\${EL_GRANDE_EDITION:-${EDITION}}"
exec python3 /opt/el-grande-chromeos/packaging/el_grande_desktop.py "\$@"
EOF
chmod 755 "$PKG/usr/local/bin/el-grande-chromeos"

cat >"$PKG/usr/share/applications/el-grande-chromeos.desktop" <<'DESKTOP'
[Desktop Entry]
Type=Application
Name=El Grande
Comment=Local operations, invoicing, outreach & Autopilot workspace (Tomey General Company)
Exec=/usr/local/bin/el-grande-chromeos
Icon=el-grande
Terminal=false
Categories=Office;Business;
StartupNotify=true
DESKTOP

install -D -m 0644 LICENSE "$PKG/usr/share/doc/el-grande-chromeos/copyright"

cat >"$PKG/DEBIAN/control" <<EOF
Package: el-grande-chromeos
Version: $VERS
Section: office
Priority: optional
Architecture: all
Maintainer: Tomey General Company <noreply@github.com>
Depends: python3 (>= 3.10), python3-tk, python3-reportlab, python3-flask, python3-httpx, python3-dnspython, python3-dotenv
Description: El Grande for ChromeOS (Chromebook Linux)
 Self-contained local operations, POS, invoicing, prospects, and 15-minute
 Autopilot outreach workspace for Chromebooks (no systemd required).
EOF

dpkg-deb --root-owner-group --build "$PKG" "$OUT/El-Grande-ChromeOS-v${VERS}.deb"
echo "ChromeOS Package: $OUT/El-Grande-ChromeOS-v${VERS}.deb"
