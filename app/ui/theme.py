from __future__ import annotations

import logging
import sys

from PySide6.QtWidgets import QStyleFactory

from app.config import ASSETS_DIR
from app.ui.icons import app_icon


class Theme:
    BACKGROUND = "#FFFFFF"
    SURFACE = "#FFFFFF"
    SURFACE_2 = "#FFF3F1"
    SURFACE_3 = "#F9E2DF"
    SIDEBAR = "#5B171B"
    SIDEBAR_ACTIVE = "#B72A2A"
    PRIMARY = "#B72A2A"
    PRIMARY_HOVER = "#D23A32"
    PRIMARY_PRESSED = "#8F1D1D"
    SECONDARY = "#7A3034"
    SECONDARY_HOVER = "#92383D"
    PRIMARY_GRADIENT = "qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #D8453B, stop:0.55 #B72A2A, stop:1 #951F22)"
    PRIMARY_HOVER_GRADIENT = "qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #EA5146, stop:0.55 #D23A32, stop:1 #B72A2A)"
    PRIMARY_PRESSED_GRADIENT = "qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #9F2426, stop:1 #6E1518)"
    SECONDARY_GRADIENT = "qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #934247, stop:1 #6E272B)"
    SECONDARY_HOVER_GRADIENT = "qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #A84B50, stop:1 #823236)"
    CARD_GRADIENT = "qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #FFF0EE)"
    CARD_HOVER_GRADIENT = "qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FFFFFF, stop:1 #F8DCD8)"
    HEADER_GRADIENT = "qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #762025, stop:1 #4D1115)"
    SIDEBAR_ACTIVE_GRADIENT = "qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #D23A32, stop:1 #9D2427)"
    SIDEBAR_GRADIENT = "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #651A1F, stop:0.55 #5B171B, stop:1 #471014)"
    BORDER = "#D7B9B6"
    BORDER_SOFT = "#E9D6D3"
    TEXT = "#321014"
    TEXT_MUTED = "#6E4B4D"
    TEXT_SUBTLE = "#8E6D6F"
    ON_DARK = "#FFFFFF"
    ON_DARK_MUTED = "#F6DEDA"
    INPUT_BG = "#FFFFFF"
    INPUT_FOCUS_BG = "#FFFDFC"
    INPUT_TEXT = "#321014"
    INPUT_BORDER = "#B9827E"
    TABLE_BG = "#FFFFFF"
    TABLE_ALT = "#FFF5F3"
    TABLE_HEADER = "#5B171B"
    SELECTION = "#9F2626"
    DISABLED_BG = "#EFE3E1"
    DISABLED_TEXT = "#927A78"
    ERROR = "#8B2E13"
    ERROR_BG = "#FFE7D6"
    SUCCESS = "#217A3A"


def configure_application_appearance(app, *, platform: str | None = None) -> None:
    """Apply the shared theme, using a consistent Qt base style on macOS."""
    platform = sys.platform if platform is None else platform
    if platform == "darwin":
        try:
            style = QStyleFactory.create("Fusion")
            if style is None:
                logging.warning("Qt Fusion style is unavailable; using the default style.")
            else:
                app.setStyle(style)
        except Exception:
            logging.exception("Could not initialize Qt Fusion style; using the default style.")
    app.setWindowIcon(app_icon())
    stylesheet = app_stylesheet()
    if platform == "darwin":
        stylesheet += mac_indicator_stylesheet()
    app.setStyleSheet(stylesheet)


def mac_indicator_stylesheet() -> str:
    def image(name: str) -> str:
        return (ASSETS_DIR / name).as_posix().replace('"', '%22')

    check = image("check_white.svg")
    up = image("arrow_up_dark.svg")
    down = image("arrow_down_dark.svg")
    up_light = image("arrow_up_light.svg")
    down_light = image("arrow_down_light.svg")
    return f"""
    QCheckBox::indicator:checked {{ image: url(\"{check}\"); }}
    QCheckBox::indicator:checked:disabled {{
        background: {Theme.TEXT_SUBTLE};
        border-color: {Theme.TEXT_SUBTLE};
        image: url(\"{check}\");
    }}
    QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: url(\"{up}\"); width: 8px; height: 6px; }}
    QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: url(\"{down}\"); width: 8px; height: 6px; }}
    QSpinBox::up-arrow:hover, QDoubleSpinBox::up-arrow:hover,
    QSpinBox::up-arrow:pressed, QDoubleSpinBox::up-arrow:pressed {{ image: url(\"{up_light}\"); }}
    QSpinBox::down-arrow:hover, QDoubleSpinBox::down-arrow:hover,
    QSpinBox::down-arrow:pressed, QDoubleSpinBox::down-arrow:pressed {{ image: url(\"{down_light}\"); }}
    """


def app_stylesheet() -> str:
    combo_down = (ASSETS_DIR / "combo_chevron_gray.svg").as_posix().replace('"', "%22")
    combo_down_disabled = (ASSETS_DIR / "combo_chevron_disabled.svg").as_posix().replace('"', "%22")
    return f"""
    QMainWindow, QDialog, QWidget {{
        background: {Theme.BACKGROUND};
        color: {Theme.TEXT};
        font-family: Segoe UI, Arial, sans-serif;
        font-size: 13px;
    }}

    QLabel {{
        background: transparent;
        color: {Theme.TEXT};
    }}
    QLabel#pageTitle {{
        font-size: 22px;
        font-weight: 700;
        color: {Theme.TEXT};
    }}
    QLabel#dialogTitle {{
        font-size: 20px;
        font-weight: 700;
        color: {Theme.TEXT};
    }}
    QLabel#sectionHeading {{
        font-size: 16px;
        font-weight: 700;
        color: {Theme.TEXT};
    }}
    QLabel#cardTitle {{
        font-size: 14px;
        font-weight: 700;
        color: {Theme.TEXT};
    }}
    QLabel#mutedLabel {{
        color: {Theme.TEXT_MUTED};
    }}
    QLabel#subtleLabel {{
        color: {Theme.TEXT_SUBTLE};
        font-size: 12px;
    }}
    QLabel#totalLabel {{
        font-size: 16px;
        font-weight: 700;
        color: {Theme.TEXT};
    }}

    QFrame#sidebar {{
        background: {Theme.SIDEBAR_GRADIENT};
        border-right: 1px solid {Theme.BORDER_SOFT};
    }}
    QFrame#sectionFrame {{
        background: {Theme.SURFACE};
        border: 1px solid {Theme.BORDER};
        border-radius: 8px;
    }}
    QFrame#helpHero {{
        background: {Theme.CARD_GRADIENT};
        border: 1px solid {Theme.BORDER};
        border-radius: 8px;
    }}
    QFrame#helpCard {{
        background: {Theme.SURFACE};
        border: 1px solid {Theme.BORDER};
        border-radius: 8px;
    }}
    QLabel#helpStepNumber {{
        color: {Theme.ON_DARK};
        background: {Theme.PRIMARY_GRADIENT};
        border: 1px solid {Theme.PRIMARY};
        border-radius: 11px;
        font-weight: 700;
    }}
    QLabel#helpIconFallback {{
        color: {Theme.ON_DARK};
        background: {Theme.PRIMARY_GRADIENT};
        border-radius: 12px;
        font-weight: 800;
    }}

    QPushButton {{
        padding: 6px 10px;
        border: 1px solid {Theme.BORDER};
        border-radius: 5px;
        min-height: 22px;
        background: {Theme.SECONDARY_GRADIENT};
        color: {Theme.ON_DARK};
        font-weight: 600;
    }}
    QPushButton:hover {{
        background: {Theme.SECONDARY_HOVER_GRADIENT};
        border-color: {Theme.INPUT_BORDER};
    }}
    QPushButton:pressed {{
        background: {Theme.PRIMARY_PRESSED_GRADIENT};
        color: {Theme.ON_DARK};
    }}
    QPushButton:checked {{
        background: {Theme.SIDEBAR_ACTIVE_GRADIENT};
        border-color: {Theme.PRIMARY_HOVER};
        color: {Theme.ON_DARK};
    }}
    QPushButton:default,
    QPushButton#primaryButton {{
        background: {Theme.PRIMARY_GRADIENT};
        color: white;
        border-color: {Theme.PRIMARY};
    }}
    QPushButton:default:hover,
    QPushButton#primaryButton:hover {{
        background: {Theme.PRIMARY_HOVER_GRADIENT};
        border-color: {Theme.PRIMARY_HOVER};
    }}
    QPushButton:default:pressed,
    QPushButton#primaryButton:pressed {{
        background: {Theme.PRIMARY_PRESSED_GRADIENT};
        border-color: {Theme.PRIMARY_PRESSED};
    }}
    QPushButton:disabled {{
        background: {Theme.DISABLED_BG};
        color: {Theme.DISABLED_TEXT};
        border-color: {Theme.BORDER_SOFT};
    }}

    QToolButton#dropdownButton {{
        padding: 6px 11px;
        border: 1px solid {Theme.BORDER};
        border-radius: 5px;
        min-height: 22px;
        background: {Theme.SECONDARY_GRADIENT};
        color: {Theme.ON_DARK};
        font-weight: 600;
    }}
    QToolButton#dropdownButton:hover {{
        background: {Theme.SECONDARY_HOVER_GRADIENT};
        border-color: {Theme.INPUT_BORDER};
    }}
    QToolButton#dropdownButton:pressed,
    QToolButton#dropdownButton:open {{
        background: {Theme.PRIMARY_PRESSED_GRADIENT};
        color: {Theme.ON_DARK};
        border-color: {Theme.PRIMARY_PRESSED};
    }}
    QToolButton#dropdownButton:disabled {{
        background: {Theme.DISABLED_BG};
        color: {Theme.DISABLED_TEXT};
        border-color: {Theme.BORDER_SOFT};
    }}
    QToolButton#dropdownButton::menu-indicator {{
        image: none;
        width: 0px;
    }}

    QPushButton#sidebarButton {{
        text-align: left;
        padding: 10px 15px;
        border: none;
        border-radius: 0;
        background: transparent;
        color: {Theme.ON_DARK_MUTED};
    }}
    QPushButton#sidebarButton:hover {{
        background: {Theme.PRIMARY_PRESSED_GRADIENT};
        color: {Theme.ON_DARK};
    }}
    QPushButton#sidebarButton:checked {{
        background: {Theme.SIDEBAR_ACTIVE_GRADIENT};
        color: {Theme.ON_DARK};
        font-weight: 700;
    }}

    QPushButton#cardButton {{
        text-align: left;
        padding: 12px 15px;
        border: 1px solid {Theme.BORDER};
        border-radius: 8px;
        background: {Theme.CARD_GRADIENT};
        color: {Theme.TEXT};
        font-size: 15px;
        font-weight: 700;
    }}
    QPushButton#cardButton:hover {{
        background: {Theme.CARD_HOVER_GRADIENT};
        border-color: {Theme.PRIMARY};
    }}
    QPushButton#cardButton:pressed {{
        background: {Theme.PRIMARY_PRESSED_GRADIENT};
        color: {Theme.ON_DARK};
    }}

    QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QDateEdit, QSpinBox, QDoubleSpinBox {{
        padding: 5px;
        border: 1px solid {Theme.INPUT_BORDER};
        border-radius: 4px;
        background: {Theme.INPUT_BG};
        color: {Theme.INPUT_TEXT};
        selection-background-color: {Theme.PRIMARY};
        selection-color: white;
    }}
    QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus,
    QComboBox:focus, QDateEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
        border-color: {Theme.PRIMARY_HOVER};
        background: {Theme.INPUT_FOCUS_BG};
    }}
    QLineEdit:disabled, QTextEdit:disabled, QPlainTextEdit:disabled,
    QComboBox:disabled, QDateEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
        background: {Theme.DISABLED_BG};
        color: {Theme.DISABLED_TEXT};
        border-color: {Theme.BORDER_SOFT};
    }}

    QComboBox, QDateEdit {{
        margin: 1px;
        padding: 5px 36px 5px 7px;
    }}
    QComboBox::down-arrow, QDateEdit::down-arrow {{
        image: url(\"{combo_down}\");
        width: 11px;
        height: 7px;
    }}
    QComboBox::down-arrow:disabled, QDateEdit::down-arrow:disabled {{
        image: url(\"{combo_down_disabled}\");
    }}
    QComboBox::drop-down, QDateEdit::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: top right;
        width: 30px;
        margin: 1px;
        border-left: 1px solid {Theme.BORDER_SOFT};
        border-top-right-radius: 3px;
        border-bottom-right-radius: 3px;
        background: {Theme.CARD_GRADIENT};
    }}
    QComboBox::drop-down:hover, QDateEdit::drop-down:hover {{
        background: {Theme.SURFACE_2};
        border-left-color: {Theme.INPUT_BORDER};
    }}
    QComboBox::drop-down:pressed, QDateEdit::drop-down:pressed {{
        background: {Theme.SURFACE_3};
    }}
    QComboBox::drop-down:disabled, QDateEdit::drop-down:disabled {{
        background: {Theme.DISABLED_BG};
        border-left-color: {Theme.BORDER_SOFT};
    }}

    QSpinBox, QDoubleSpinBox {{
        padding-right: 25px;
    }}
    QSpinBox::up-button, QDoubleSpinBox::up-button {{
        subcontrol-origin: border;
        subcontrol-position: top right;
        width: 22px;
        border-left: 1px solid {Theme.INPUT_BORDER};
        border-bottom: 1px solid {Theme.BORDER_SOFT};
        border-top-right-radius: 3px;
        background: {Theme.CARD_GRADIENT};
    }}
    QSpinBox::down-button, QDoubleSpinBox::down-button {{
        subcontrol-origin: border;
        subcontrol-position: bottom right;
        width: 22px;
        border-left: 1px solid {Theme.INPUT_BORDER};
        border-bottom-right-radius: 3px;
        background: {Theme.CARD_GRADIENT};
    }}
    QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
    QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{
        background: {Theme.PRIMARY_HOVER_GRADIENT};
        border-left-color: {Theme.PRIMARY_HOVER};
    }}
    QSpinBox::up-button:pressed, QDoubleSpinBox::up-button:pressed,
    QSpinBox::down-button:pressed, QDoubleSpinBox::down-button:pressed {{
        background: {Theme.PRIMARY_PRESSED_GRADIENT};
    }}
    QSpinBox::up-button:disabled, QDoubleSpinBox::up-button:disabled,
    QSpinBox::down-button:disabled, QDoubleSpinBox::down-button:disabled {{
        background: {Theme.DISABLED_BG};
        border-left-color: {Theme.BORDER_SOFT};
    }}

    QComboBox QAbstractItemView {{
        background: {Theme.INPUT_BG};
        color: {Theme.INPUT_TEXT};
        selection-background-color: {Theme.SELECTION};
        selection-color: white;
        border: 1px solid {Theme.INPUT_BORDER};
    }}

    QCheckBox {{
        color: {Theme.TEXT};
        background: transparent;
        spacing: 7px;
    }}
    QCheckBox::indicator {{
        width: 16px;
        height: 16px;
        border: 1px solid {Theme.INPUT_BORDER};
        border-radius: 4px;
        background: {Theme.INPUT_BG};
    }}
    QCheckBox::indicator:hover {{
        border-color: {Theme.PRIMARY_HOVER};
        background: {Theme.SURFACE_2};
    }}
    QCheckBox::indicator:checked {{
        border-color: {Theme.PRIMARY};
        background: {Theme.PRIMARY_GRADIENT};
        image: none;
    }}
    QCheckBox::indicator:checked:hover {{
        border-color: {Theme.PRIMARY_HOVER};
        background: {Theme.PRIMARY_HOVER_GRADIENT};
    }}
    QCheckBox::indicator:disabled {{
        background: {Theme.DISABLED_BG};
        border-color: {Theme.BORDER_SOFT};
    }}
    QCheckBox:disabled {{
        color: {Theme.DISABLED_TEXT};
    }}

    QTabWidget::pane {{
        border: 1px solid {Theme.BORDER};
        border-radius: 5px;
        background: {Theme.SURFACE};
        top: -1px;
    }}
    QTabBar::tab {{
        padding: 7px 15px;
        border: 1px solid {Theme.BORDER};
        border-bottom: none;
        border-top-left-radius: 5px;
        border-top-right-radius: 5px;
        background: {Theme.CARD_GRADIENT};
        color: {Theme.TEXT_MUTED};
        font-weight: 600;
        margin-right: 2px;
    }}
    QTabBar::tab:selected {{
        background: {Theme.PRIMARY_GRADIENT};
        color: {Theme.ON_DARK};
        border-color: {Theme.PRIMARY};
    }}
    QTabBar::tab:hover:!selected {{
        background: {Theme.CARD_HOVER_GRADIENT};
        color: {Theme.TEXT};
    }}

    QTableWidget, QTableView {{
        background: {Theme.TABLE_BG};
        alternate-background-color: {Theme.TABLE_ALT};
        color: {Theme.TEXT};
        gridline-color: {Theme.BORDER_SOFT};
        selection-background-color: {Theme.SELECTION};
        selection-color: white;
        border: 1px solid {Theme.BORDER};
        border-radius: 4px;
    }}
    QTableWidget::item, QTableView::item {{
        padding: 4px;
    }}
    QTableWidget::item:selected, QTableView::item:selected {{
        background: {Theme.SELECTION};
        color: white;
    }}
    QHeaderView::section {{
        background: {Theme.HEADER_GRADIENT};
        color: {Theme.ON_DARK};
        padding: 6px;
        border: 1px solid {Theme.BORDER};
        font-weight: 700;
    }}
    QTableCornerButton::section {{
        background: {Theme.HEADER_GRADIENT};
        border: 1px solid {Theme.BORDER};
    }}

    QSplitter::handle {{
        background: {Theme.BORDER_SOFT};
    }}
    QScrollArea {{
        border: none;
        background: {Theme.BACKGROUND};
    }}
    QScrollBar:vertical, QScrollBar:horizontal {{
        background: {Theme.SURFACE};
        border: none;
        margin: 0;
    }}
    QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{
        background: {Theme.BORDER};
        border-radius: 4px;
        min-height: 24px;
        min-width: 24px;
    }}
    QScrollBar::handle:hover {{
        background: {Theme.PRIMARY};
    }}
    QScrollBar::add-line, QScrollBar::sub-line {{
        height: 0;
        width: 0;
    }}

    QStatusBar {{
        background: {Theme.SIDEBAR};
        color: {Theme.ON_DARK_MUTED};
        border-top: 1px solid {Theme.BORDER_SOFT};
    }}
    QMenu {{
        background: {Theme.SURFACE};
        color: {Theme.TEXT};
        border: 1px solid {Theme.BORDER};
    }}
    QMenu::item {{
        padding: 6px 18px;
    }}
    QMenu::item:selected {{
        background: {Theme.SELECTION};
        color: white;
    }}
    QCalendarWidget QWidget {{
        background: {Theme.SURFACE};
        color: {Theme.TEXT};
    }}
    QCalendarWidget QToolButton {{
        background: {Theme.SECONDARY};
        color: {Theme.ON_DARK};
        border: 1px solid {Theme.BORDER};
        border-radius: 4px;
        margin: 2px;
    }}
    QCalendarWidget QToolButton:hover {{
        background: {Theme.SECONDARY_HOVER};
    }}
    QCalendarWidget QAbstractItemView {{
        background: {Theme.INPUT_BG};
        color: {Theme.INPUT_TEXT};
        selection-background-color: {Theme.SELECTION};
        selection-color: white;
    }}
    QMessageBox {{
        background: {Theme.BACKGROUND};
        color: {Theme.TEXT};
    }}
    QToolTip {{
        background: {Theme.INPUT_BG};
        color: {Theme.INPUT_TEXT};
        border: 1px solid {Theme.INPUT_BORDER};
        padding: 4px;
    }}
    """
