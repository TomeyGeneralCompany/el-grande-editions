#!/usr/bin/env python3
"""Preview or generate branded edition profiles from ONE El Grande codebase."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
DESK_DIR = ROOT / "integrations" / "all_by_devoll"
if str(DESK_DIR) not in sys.path:
    sys.path.insert(0, str(DESK_DIR))

import editions  # noqa: E402


def cmd_list() -> int:
    print("El Grande Single-Codebase Edition Matrix")
    print("=" * 76)
    for sku in (*editions.ALL_MODULES, "suite"):
        spec = editions.EDITIONS[sku]
        print(f"[{sku:11s}] ${spec.price_usd:<3d} | {spec.name}")
        print(f"              Home:     {spec.home_url}")
        print(f"              Services: {', '.join(spec.services)}")
        print(f"              Pitch:    {spec.pitch}")
    print("=" * 76)
    print(
        f"Bundle math: 1 app=${editions.STANDALONE_PRICE_USD} | "
        f"2 apps=${editions.STANDALONE_PRICE_USD * 2} | "
        f"3 apps=${editions.STANDALONE_PRICE_USD * 3} | "
        f"All 5 separately=${editions.combined_standalone_price_usd()} | "
        f"Full Suite=${editions.SUITE_PRICE_USD} (save ${editions.suite_savings_usd()})"
    )
    return 0


def generate_profiles(output_root: Path) -> list[Path]:
    output_root.mkdir(parents=True, exist_ok=True)
    created: list[Path] = []
    for sku in (*editions.ALL_MODULES, "suite"):
        spec = editions.EDITIONS[sku]
        prof_dir = output_root / f"el-grande-{sku.replace('_', '-')}"
        prof_dir.mkdir(parents=True, exist_ok=True)

        env_map = editions.default_env_for_edition(sku)
        env_lines = [
            f"# Branded default profile for {spec.name} (${spec.price_usd})",
            "# Commercial deployments should also set EL_GRANDE_REQUIRE_LICENSE=1",
        ]
        for k, v in sorted(env_map.items()):
            env_lines.append(f"{k}={v}")
        (prof_dir / "edition.env").write_text("\n".join(env_lines) + "\n", encoding="utf-8")

        desktop_entry = "\n".join([
            "[Desktop Entry]",
            "Type=Application",
            f"Name={spec.name}",
            f"Comment={spec.tagline}",
            f"Exec=python3 {ROOT / 'packaging' / 'el_grande_desktop.py'} --edition {sku}",
            "Icon=el-grande",
            "Terminal=false",
            "Categories=Office;Finance;",
            "",
        ])
        (prof_dir / f"el-grande-{sku.replace('_', '-')}.desktop").write_text(desktop_entry, encoding="utf-8")

        launcher_sh = "\n".join([
            "#!/usr/bin/env bash",
            "set -Eeuo pipefail",
            f'exec python3 "{ROOT / "packaging" / "el_grande_desktop.py"}" --edition "{sku}" "$@"',
            "",
        ])
        launcher_path = prof_dir / f"launch-{sku.replace('_', '-')}.sh"
        launcher_path.write_text(launcher_sh, encoding="utf-8")
        launcher_path.chmod(launcher_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

        manifest = {
            "sku": spec.sku,
            "name": spec.name,
            "short_name": spec.short_name,
            "price_usd": spec.price_usd,
            "tagline": spec.tagline,
            "pitch": spec.pitch,
            "home_url": spec.home_url,
            "services": list(spec.services),
            "modules": list(spec.modules),
            "default_env": env_map,
            "upgrade_to_suite_price_usd": editions.upgrade_to_suite_price_usd(spec.modules),
        }
        (prof_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        created.append(prof_dir)
    return created


def cmd_preview(sku_or_combo: str, no_browser: bool) -> int:
    modules = editions.normalize_entitlements(sku_or_combo)
    label = editions.edition_label_for_modules(modules)
    print(f"Launching preview: {label} (modules={','.join(modules)})")
    env = dict(os.environ)
    env.update(editions.default_env_for_edition(modules))
    cmd = [sys.executable, str(ROOT / "packaging" / "el_grande_desktop.py"), "--edition", ",".join(modules)]
    if no_browser:
        cmd.append("--no-browser")
    return subprocess.call(cmd, env=env)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="El Grande single-codebase edition builder & previewer")
    ap.add_argument("--list", action="store_true", help="Print the 5 standalone apps + Complete Suite matrix")
    ap.add_argument("--preview", default="", help="Launch a live local preview for an edition SKU (e.g. pos, dialer, suite)")
    ap.add_argument("--no-browser", action="store_true", help="Do not auto-open browser during --preview")
    ap.add_argument("--generate-profiles", action="store_true", help="Generate all 6 branded edition profiles")
    ap.add_argument("--output-dir", default=str(ROOT / "dist-editions"), help="Output directory for --generate-profiles")
    args = ap.parse_args(argv)

    if args.list:
        return cmd_list()
    if args.generate_profiles:
        dirs = generate_profiles(Path(args.output_dir))
        for d in dirs:
            print(f"Generated profile: {d}")
        return 0
    if args.preview:
        return cmd_preview(args.preview, args.no_browser)
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
