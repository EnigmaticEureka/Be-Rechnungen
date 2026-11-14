import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QDoubleSpinBox, QSpinBox, QStyleFactory, QVBoxLayout, QWidget

from app.ui import theme


class FakeApplication:
    def __init__(self):
        self.styles = []
        self.icon = None
        self.stylesheet = None

    def setStyle(self, style):
        self.styles.append(style)

    def setWindowIcon(self, icon):
        self.icon = icon

    def setStyleSheet(self, stylesheet):
        self.stylesheet = stylesheet


def test_windows_appearance_keeps_existing_style(monkeypatch):
    fake = FakeApplication()
    icon = object()
    monkeypatch.setattr(theme, "app_icon", lambda: icon)
    monkeypatch.setattr(theme.QStyleFactory, "create", lambda name: pytest.fail("Windows style must not be replaced"))
    theme.configure_application_appearance(fake, platform="win32")
    assert fake.styles == []
    assert fake.icon is icon
    assert fake.stylesheet == theme.app_stylesheet()


@pytest.mark.parametrize("failure", ["missing", "exception"])
def test_mac_style_falls_back_if_fusion_unavailable(monkeypatch, failure):
    fake = FakeApplication()
    monkeypatch.setattr(theme, "app_icon", lambda: object())

    def create(name):
        assert name == "Fusion"
        if failure == "exception":
            raise RuntimeError("unavailable")
        return None

    monkeypatch.setattr(theme.QStyleFactory, "create", create)
    theme.configure_application_appearance(fake, platform="darwin")
    assert not fake.styles
    assert "check_white.svg" in fake.stylesheet


def test_mac_requests_fusion(monkeypatch):
    fake = FakeApplication()
    style = object()
    monkeypatch.setattr(theme, "app_icon", lambda: object())
    monkeypatch.setattr(theme.QStyleFactory, "create", lambda name: style if name == "Fusion" else None)
    theme.configure_application_appearance(fake, platform="darwin")
    assert fake.styles == [style]
    assert "arrow_up_dark.svg" in fake.stylesheet


def test_mac_style_and_control_interactions():
    app = QApplication.instance() or QApplication([])
    old_style_name = app.style().objectName()
    old_stylesheet = app.styleSheet()
    old_icon = app.windowIcon()
    try:
        theme.configure_application_appearance(app, platform="darwin")
        widget = QWidget()
        layout = QVBoxLayout(widget)
        checkbox = QCheckBox("Aktiv")
        spinbox = QSpinBox()
        double_spinbox = QDoubleSpinBox()
        for child in (checkbox, spinbox, double_spinbox):
            layout.addWidget(child)
        widget.show()
        app.processEvents()
        QTest.mouseClick(checkbox, Qt.MouseButton.LeftButton, pos=checkbox.rect().center())
        assert checkbox.isChecked()
        image = checkbox.grab().toImage()
        assert any(
            image.pixelColor(x, y).red() > 230 and image.pixelColor(x, y).green() > 230
            for x in range(3, 14) for y in range(3, min(14, image.height()))
        )
        for box in (spinbox, double_spinbox):
            box.setValue(5)
            QTest.mouseClick(box, Qt.MouseButton.LeftButton, pos=box.rect().topRight() + QPoint(-10, 5))
            assert box.value() > 5
            QTest.mouseClick(box, Qt.MouseButton.LeftButton, pos=box.rect().bottomRight() + QPoint(-10, -5))
            assert box.value() == 5
        widget.close()
    finally:
        old_style = QStyleFactory.create(old_style_name)
        if old_style:
            app.setStyle(old_style)
        app.setStyleSheet(old_stylesheet)
        app.setWindowIcon(old_icon)
