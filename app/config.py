from __future__ import annotations

import os
import sys
from pathlib import Path

from app import APP_NAME


PROJECT_ROOT = Path(__file__).resolve().parents[1]
FROZEN = bool(getattr(sys, "frozen", False))


def runtime_paths(
    project_root: Path,
    *,
    frozen: bool,
    platform: str,
    executable: Path,
    home: Path,
    local_app_data: str | None = None,
    bundle_root: str | None = None,
) -> tuple[Path, Path]:
    if not frozen:
        return project_root, project_root
    local_root = Path(local_app_data) if local_app_data else home / "AppData" / "Local"
    if platform == "darwin":
        app_root = Path(bundle_root) if bundle_root else executable.resolve().parent
        modern = home / "Library" / "Application Support" / APP_NAME
        legacy = local_root / APP_NAME
        if not (modern / "data" / "be_rechungen.sqlite3").is_file() and (legacy / "data" / "be_rechungen.sqlite3").is_file():
            return app_root, legacy
        return app_root, modern
    return executable.resolve().parent, local_root / APP_NAME


APP_ROOT, USER_DATA_ROOT = runtime_paths(
    PROJECT_ROOT,
    frozen=FROZEN,
    platform=sys.platform,
    executable=Path(sys.executable),
    home=Path.home(),
    local_app_data=os.environ.get("LOCALAPPDATA"),
    bundle_root=getattr(sys, "_MEIPASS", None),
)

DATA_DIR = USER_DATA_ROOT / "data"
LOG_DIR = USER_DATA_ROOT / "logs"
DEFAULT_DB_PATH = DATA_DIR / "be_rechungen.sqlite3"
PDF_EXPORT_DIR = USER_DATA_ROOT / "exporte"
ASSETS_DIR = APP_ROOT / "app" / "assets"
APP_ICON_PATH = ASSETS_DIR / "billing_app_icon_rounded.ico"
APP_ICON_PNG_PATH = ASSETS_DIR / "billing_app_icon_rounded.png"

DEFAULT_WINDOW_TITLE = APP_NAME
