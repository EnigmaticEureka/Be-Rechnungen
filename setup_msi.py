from __future__ import annotations

from pathlib import Path

from cx_Freeze import Executable, setup
from cx_Freeze.command.bdist_msi import bdist_msi
from cx_Freeze.command.build_exe import build_exe

from app import APP_AUTHOR, APP_AUTHOR_EMAIL, APP_NAME, APP_VERSION
from msi_runtime_checks import validate_msi_runtime, validate_runtime_bundle


ROOT = Path(__file__).resolve().parent
ICON_PATH = ROOT / "app" / "assets" / "billing_app_icon_rounded.ico"


class CheckedBuildExe(build_exe):
    def run(self):
        super().run()
        validate_runtime_bundle(self.build_exe)


class CheckedBdistMsi(bdist_msi):
    def run(self):
        if not self.skip_build:
            self.run_command("build")
        validate_runtime_bundle(self.get_finalized_command("build_exe").build_exe)
        super().run()
        validate_msi_runtime(Path(self.dist_dir) / self.output_name)

build_exe_options = {
    "packages": [
        "app",
        "openpyxl",
        "reportlab",
        "PySide6.QtCharts",
        "PySide6.QtPdf",
        "PySide6.QtPrintSupport",
    ],
    "includes": [
        "sqlite3",
        "PySide6.QtCore",
        "PySide6.QtGui",
        "PySide6.QtWidgets",
        "PySide6.QtCharts",
    ],
    "excludes": [
        "tkinter",
        "unittest",
        "tests",
        "PySide6.QtQml",
        "PySide6.QtQuick",
        "PySide6.QtVirtualKeyboard",
    ],
    "bin_excludes": [
        "Qt6Qml.dll",
        "Qt6QmlModels.dll",
        "Qt6Quick.dll",
        "Qt6VirtualKeyboard.dll",
        "qtvirtualkeyboardplugin.dll",
        "qt_ar.qm",
        "qt_bg.qm",
        "qt_ca.qm",
        "qt_cs.qm",
        "qt_da.qm",
        "qt_en.qm",
        "qt_es.qm",
        "qt_fa.qm",
        "qt_fi.qm",
        "qt_fr.qm",
        "qt_gd.qm",
        "qt_gl.qm",
        "qt_he.qm",
        "qt_hr.qm",
        "qt_hu.qm",
        "qt_it.qm",
        "qt_ja.qm",
        "qt_ka.qm",
        "qt_ko.qm",
        "qt_lt.qm",
        "qt_lv.qm",
        "qt_nl.qm",
        "qt_nn.qm",
        "qt_pl.qm",
        "qt_pt_BR.qm",
        "qt_pt_PT.qm",
        "qt_ru.qm",
        "qt_sk.qm",
        "qt_sl.qm",
        "qt_sv.qm",
        "qt_tr.qm",
        "qt_uk.qm",
        "qt_zh_CN.qm",
        "qt_zh_TW.qm",
        "qtbase_ar.qm",
        "qtbase_bg.qm",
        "qtbase_ca.qm",
        "qtbase_cs.qm",
        "qtbase_da.qm",
        "qtbase_en.qm",
        "qtbase_es.qm",
        "qtbase_fa.qm",
        "qtbase_fi.qm",
        "qtbase_fr.qm",
        "qtbase_gd.qm",
        "qtbase_he.qm",
        "qtbase_hr.qm",
        "qtbase_hu.qm",
        "qtbase_it.qm",
        "qtbase_ja.qm",
        "qtbase_ka.qm",
        "qtbase_ko.qm",
        "qtbase_lv.qm",
        "qtbase_nl.qm",
        "qtbase_nn.qm",
        "qtbase_pl.qm",
        "qtbase_pt_BR.qm",
        "qtbase_ru.qm",
        "qtbase_sk.qm",
        "qtbase_tr.qm",
        "qtbase_uk.qm",
        "qtbase_zh_CN.qm",
        "qtbase_zh_TW.qm",
    ],
    "include_files": [
        (str(ROOT / "app" / "assets"), "app/assets"),
    ],
    "include_msvcr": True,
}

bdist_msi_options = {
    "add_to_path": False,
    "initial_target_dir": r"[LocalAppDataFolder]Programs\Be-Rechungen",
    "install_icon": str(ICON_PATH),
    "upgrade_code": "{0E46E0A0-DA09-4E87-A335-35F0D8750E33}",
}

executable = Executable(
    script=str(ROOT / "main.py"),
    target_name="Be-Rechungen.exe",
    base="Win32GUI",
    icon=str(ICON_PATH),
    shortcut_name="Be-Rechungen",
    shortcut_dir="ProgramMenuFolder",
)

setup(
    name=APP_NAME,
    version=APP_VERSION,
    author=APP_AUTHOR,
    author_email=APP_AUTHOR_EMAIL,
    description="Lokale Offerten- und Rechnungssoftware fuer Schweizer Schreinerbetriebe.",
    cmdclass={"build_exe": CheckedBuildExe, "bdist_msi": CheckedBdistMsi},
    options={
        "build_exe": build_exe_options,
        "bdist_msi": bdist_msi_options,
    },
    executables=[executable],
)
