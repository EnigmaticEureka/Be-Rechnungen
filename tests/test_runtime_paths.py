from pathlib import Path
import sys
import types

from app import APP_NAME
from app.config import runtime_paths


def paths(tmp_path, *, frozen, platform, local=None, bundle=None):
    return runtime_paths(
        tmp_path / "projekt", frozen=frozen, platform=platform,
        executable=tmp_path / "installiert" / "app", home=tmp_path / "benutzer",
        local_app_data=str(local) if local else None,
        bundle_root=str(bundle) if bundle else None,
    )


def test_development_paths_remain_in_project(tmp_path):
    for platform in ("win32", "darwin"):
        assert paths(tmp_path, frozen=False, platform=platform) == (tmp_path / "projekt", tmp_path / "projekt")


def test_windows_frozen_paths_are_unchanged(tmp_path):
    local = tmp_path / "windows-local"
    app, data = paths(tmp_path, frozen=True, platform="win32", local=local, bundle=tmp_path / "ignored")
    assert app == tmp_path / "installiert"
    assert data == local / APP_NAME


def test_macos_bundle_and_existing_database_locations(tmp_path):
    home = tmp_path / "benutzer"
    modern = home / "Library" / "Application Support" / APP_NAME
    legacy = home / "AppData" / "Local" / APP_NAME
    bundle = tmp_path / "Be-Rechungen.app" / "Contents" / "Frameworks"
    app, data = paths(tmp_path, frozen=True, platform="darwin", bundle=bundle)
    assert app == bundle
    assert data == modern
    legacy_db = legacy / "data" / "be_rechungen.sqlite3"
    legacy_db.parent.mkdir(parents=True)
    legacy_db.write_bytes(b"legacy")
    assert paths(tmp_path, frozen=True, platform="darwin", bundle=bundle)[1] == legacy
    modern_db = modern / "data" / "be_rechungen.sqlite3"
    modern_db.parent.mkdir(parents=True)
    modern_db.write_bytes(b"modern")
    assert paths(tmp_path, frozen=True, platform="darwin", bundle=bundle)[1] == modern
    assert legacy_db.read_bytes() == b"legacy"
    assert modern_db.read_bytes() == b"modern"


def test_macos_build_command_includes_required_qt_modules_and_assets(tmp_path, monkeypatch):
    import build_macos

    calls = []
    monkeypatch.setattr(build_macos, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "argv", ["build_macos.py"])
    monkeypatch.setitem(sys.modules, "PyInstaller", types.ModuleType("PyInstaller"))

    def fake_run(command, **kwargs):
        calls.append(command)
        (tmp_path / "dist" / f"{APP_NAME}.app").mkdir(parents=True)

    monkeypatch.setattr(build_macos.subprocess, "run", fake_run)
    assert build_macos.main() == 0
    command = calls[0]
    assert "PySide6.QtCharts" in command
    assert "PySide6.QtPdf" in command
    assert "PySide6.QtPrintSupport" in command
    assert "PySide6.QtSvg" in command
    assert "reportlab" in command
    assert f"{tmp_path / 'app' / 'assets'}:app/assets" in command
    assert not any("be_rechungen.sqlite3" in arg for arg in command)


def test_macos_dmg_is_a_new_file_and_includes_applications_link(tmp_path, monkeypatch):
    import build_macos

    calls, links = [], []
    monkeypatch.setattr(build_macos, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(sys, "argv", ["build_macos.py", "--dmg"])
    monkeypatch.setitem(sys.modules, "PyInstaller", types.ModuleType("PyInstaller"))
    monkeypatch.setattr(build_macos.os, "symlink", lambda source, dest: links.append((source, dest)))

    def fake_run(command, **kwargs):
        calls.append(command)
        if "PyInstaller" in command:
            (tmp_path / "dist" / f"{APP_NAME}.app").mkdir(parents=True)

    monkeypatch.setattr(build_macos.subprocess, "run", fake_run)
    assert build_macos.main() == 0
    assert [command[0] for command in calls[1:]] == ["ditto", "hdiutil"]
    assert links[0][0] == "/Applications"
    assert Path(calls[-1][-1]).parent == tmp_path / "dist"
    assert calls[-1][-1].endswith(".dmg")
    assert "-ov" not in calls[-1]
