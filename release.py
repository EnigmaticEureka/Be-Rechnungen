from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent
APP_NAME = "Be-Rechungen"


def run(command: list[str], *, env: dict[str, str] | None = None) -> None:
    print(f"\n> {' '.join(command)}", flush=True)
    subprocess.run(command, cwd=ROOT, env=env, check=True)


def venv_python() -> Path:
    if os.name == "nt":
        return ROOT / ".venv" / "Scripts" / "python.exe"
    return ROOT / ".venv" / "bin" / "python"


def ensure_environment() -> Path:
    python = venv_python()
    if not python.is_file():
        print("Erstelle die lokale Python-Umgebung ...", flush=True)
        run([sys.executable, "-m", "venv", str(ROOT / ".venv")])
    if not python.is_file():
        raise RuntimeError("Die Python-Umgebung konnte nicht erstellt werden.")

    requirements = [ROOT / "requirements.txt"]
    requirements.append(ROOT / ("requirements-build.txt" if os.name == "nt" else "requirements-macos-build.txt"))
    for requirement_file in requirements:
        run([str(python), "-m", "pip", "install", "--disable-pip-version-check", "-r", str(requirement_file)])
    return python


def run_tests(python: Path) -> None:
    environment = os.environ.copy()
    environment.setdefault("QT_QPA_PLATFORM", "offscreen")
    run([str(python), "-m", "pytest", "-q"], env=environment)


def build_windows(python: Path, install: bool) -> None:
    run([str(python), "setup_msi.py", "bdist_msi"])
    installers = sorted((ROOT / "dist").glob("*.msi"), key=lambda path: path.stat().st_mtime, reverse=True)
    if not installers:
        raise RuntimeError("Es wurde kein MSI-Installer erstellt.")
    installer = installers[0]
    print(f"\nMSI erstellt: {installer}", flush=True)
    if install:
        print("Starte den Windows-Installer ...", flush=True)
        os.startfile(str(installer))


def install_macos(app_bundle: Path, dmg: Path) -> None:
    target = Path("/Applications") / app_bundle.name
    print(f"\nInstallationsziel: {target}", flush=True)
    if target.exists():
        answer = input("Bestehende App in Programme ersetzen? [j/N] ").strip().lower()
        if answer not in {"j", "ja", "y", "yes"}:
            subprocess.run(["open", str(dmg)], check=False)
            return

    running = subprocess.run(["pgrep", "-f", str(target / "Contents" / "MacOS" / APP_NAME)], check=False)
    if running.returncode == 0:
        print("Die bestehende App läuft noch. Bitte zuerst schliessen.", flush=True)
        subprocess.run(["open", str(dmg)], check=False)
        return

    try:
        subprocess.run(["ditto", str(app_bundle), str(target)], check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"Automatische Installation nicht möglich: {exc}", flush=True)
        print("Die DMG-Datei wird geöffnet. Bitte die App manuell nach Programme ziehen.", flush=True)
        subprocess.run(["open", str(dmg)], check=False)
        return
    print(f"App installiert: {target}", flush=True)


def build_macos(python: Path, install: bool) -> None:
    run([str(python), "build_macos.py", "--dmg"])
    dist = ROOT / "dist"
    app_bundle = dist / f"{APP_NAME}.app"
    dmgs = sorted(dist.glob("*.dmg"), key=lambda path: path.stat().st_mtime, reverse=True)
    if not app_bundle.is_dir() or not dmgs:
        raise RuntimeError("App oder DMG wurde nicht erstellt.")
    dmg = dmgs[0]
    print(f"\nDMG erstellt: {dmg}", flush=True)
    if install:
        install_macos(app_bundle, dmg)


def main() -> int:
    parser = argparse.ArgumentParser(description="Erstellt und installiert Be-Rechungen auf Windows oder macOS.")
    parser.add_argument("--install", action="store_true", help="Installer starten bzw. macOS-App installieren")
    parser.add_argument("--skip-tests", action="store_true", help="Tests überspringen (nur für wiederholte Builds)")
    args = parser.parse_args()

    if sys.platform not in {"win32", "darwin"}:
        raise SystemExit("Dieses Release-Skript unterstützt nur Windows und macOS.")
    python = ensure_environment()
    if not args.skip_tests:
        run_tests(python)
    if sys.platform == "win32":
        build_windows(python, args.install)
    else:
        build_macos(python, args.install)
    print("\nFertig.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
