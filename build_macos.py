from __future__ import annotations

import argparse
import os
import platform
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from app import APP_NAME, APP_VERSION


ROOT = Path(__file__).resolve().parent


def main() -> int:
    parser = argparse.ArgumentParser(description="Erstellt die macOS-App von Be-Rechungen.")
    parser.add_argument("--dmg", action="store_true", help="Zusätzlich ein DMG zur Installation erstellen")
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("Dieser Build muss auf einem Mac ausgeführt werden.")
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        parser.error("PyInstaller fehlt. Bitte zuerst requirements-macos-build.txt installieren.")

    build_dir = ROOT / "build"
    spec_dir = build_dir / "macos-spec"
    spec_dir.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir", "--windowed",
        "--name", APP_NAME,
        "--osx-bundle-identifier", "ch.berechungen.desktop",
        "--distpath", str(ROOT / "dist"),
        "--workpath", str(build_dir / "macos-work"),
        "--specpath", str(spec_dir),
        "--add-data", f"{ROOT / 'app' / 'assets'}:app/assets",
        "--icon", str(ROOT / "app" / "assets" / "billing_app_icon_rounded.png"),
        "--hidden-import", "PySide6.QtPdf",
        "--hidden-import", "PySide6.QtCharts",
        "--hidden-import", "PySide6.QtPrintSupport",
        "--hidden-import", "PySide6.QtSvg",
        "--collect-data", "reportlab",
        str(ROOT / "main.py"),
    ]
    subprocess.run(command, cwd=ROOT, check=True)
    app_bundle = ROOT / "dist" / f"{APP_NAME}.app"
    if not app_bundle.is_dir():
        raise RuntimeError("Die macOS-App wurde nicht erstellt.")
    print(f"App erstellt: {app_bundle}", flush=True)

    if args.dmg:
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        target = ROOT / "dist" / f"{APP_NAME}-{APP_VERSION}-macOS-{platform.machine()}-{timestamp}.dmg"
        with tempfile.TemporaryDirectory(prefix="be-rechungen-dmg-") as temporary:
            staging = Path(temporary)
            subprocess.run(["ditto", str(app_bundle), str(staging / app_bundle.name)], check=True)
            os.symlink("/Applications", staging / "Applications")
            subprocess.run([
                "hdiutil", "create", "-volname", APP_NAME, "-srcfolder", str(staging),
                "-format", "UDZO", str(target),
            ], check=True)
        print(f"DMG erstellt: {target}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
