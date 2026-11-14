from __future__ import annotations

from functools import lru_cache

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QWidget

from app.config import APP_ICON_PATH, APP_ICON_PNG_PATH


@lru_cache(maxsize=1)
def app_icon() -> QIcon:
    for path in [APP_ICON_PATH, APP_ICON_PNG_PATH]:
        if path.exists():
            icon = QIcon(str(path))
            if not icon.isNull():
                return icon
    return QIcon()


def apply_window_icon(widget: QWidget) -> None:
    icon = app_icon()
    if not icon.isNull():
        widget.setWindowIcon(icon)
