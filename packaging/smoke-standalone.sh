#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
root="$PWD"
package="${1:-artifacts/el-grande_0.18.21_all.deb}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
dpkg-deb -x "$package" "$work/package"
# The installed graphical launcher must point to valid HTTP routes.
# This caught the real-world regression where the URL omitted a slash.
launcher="$work/package/opt/el-grande/packaging/el-grande-launcher.py"
python3 - "$launcher" <<'PY'
from pathlib import Path
import sys
source = Path(sys.argv[1]).read_text()
assert 'URL + "/ready"' in source, "Launcher readiness route is malformed"
assert 'URL + ("/settings" if "--setup" in sys.argv else "")' in source, "Launcher settings route is malformed"
PY
app="$work/package/opt/el-grande/integrations/all_by_devoll"
test ! -e "$work/package/opt/el-grande/java"
test "$(find "$work/package/usr/lib/systemd/user" -type f | wc -l)" -eq 5
test -f "$work/package/usr/lib/systemd/user/el-grande-outreach.service"
grep -q '^Environment=EL_GRANDE_REQUIRE_LICENSE=1$' "$work/package/usr/lib/systemd/user/el-grande-desk.service"
grep -q '^Environment=EL_GRANDE_REQUIRE_LICENSE=1$' "$work/package/usr/lib/systemd/user/el-grande-outreach.service"
grep -q '^EL_GRANDE_REQUIRE_LICENSE=1$' "$work/package/opt/el-grande/edition.env"
if grep -q 'EL_GRANDE_REQUIRE_LICENSE=0' "$work/package/usr/lib/systemd/user/el-grande-desk.service"; then
    echo "ERROR: EL_GRANDE_REQUIRE_LICENSE=0 found in packaged desk service" >&2
    exit 1
fi

test -f "$work/package/usr/lib/systemd/user/el-grande-outreach-send.timer"
test -f "$work/package/opt/el-grande/outreach/automatic_sender.py"
test -f "$work/package/opt/el-grande/outreach/discover_manistee_businesses.py"
test -f "$work/package/opt/el-grande/outreach/tools/preview_proposal.py"
if dpkg-deb -f "$package" Depends | grep -Ei 'jre|jdk|java'; then exit 1; fi
python="$(command -v python3)"
mkdir "$work/no-java"
cat >"$work/no-java/java" <<'EOF'
#!/bin/sh
touch "$JAVA_ATTEMPT"
exit 125
EOF
chmod +x "$work/no-java/java"
export JAVA_ATTEMPT="$work/java-attempt"
cd "$work"
PATH="$work/no-java:$PATH" PYTHONPATH="$app:$root/integrations/all_by_devoll" "$python" -c '
import desk, os, unittest
assert "/opt/el-grande/" in desk.__file__, desk.__file__
suite = unittest.defaultTestLoader.loadTestsFromNames(["test_standalone", "test_stock", "test_qwen_controller"])
raise SystemExit(not unittest.TextTestRunner().run(suite).wasSuccessful())
'
test ! -e "$JAVA_ATTEMPT"
