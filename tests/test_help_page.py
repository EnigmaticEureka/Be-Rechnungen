import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QScrollArea

from app.models.database import Database
from app.ui.main_window import MainWindow


def test_help_search_and_navigation(tmp_path):
    app = QApplication.instance() or QApplication([])
    database = Database(tmp_path / "help.sqlite3")
    database.initialize(seed_demo=True)
    window = MainWindow(database)
    window.resize(900, 600)
    window.show()
    window.show_page("help")
    app.processEvents()
    page = window.help_page

    for query, expected in [
        ("Abschnitt einfügen", "Positionen und Abschnitte"),
        ("Teilzahlungen", "Mahnwesen"),
        ("Mahnhistorie", "Mahnwesen"),
        ("Mahntexte bearbeiten", "PDF-Vorlagen"),
        ("Auswertungen", "Auswertungen"),
        ("Windows und Mac", "Datensicherung"),
    ]:
        page.search_edit.setText(query)
        app.processEvents()
        visible = [card for card in page.cards if not card.widget.isHidden()]
        assert visible
        assert any(expected in [label.text() for label in card.widget.findChildren(QLabel)] for card in visible)
        assert page.empty_label.isHidden()

    page.search_edit.setText("kein passendes hilfethema xyz")
    app.processEvents()
    assert not page.empty_label.isHidden()
    page.search_edit.clear()
    app.processEvents()
    assert all(not card.widget.isHidden() for card in page.cards)
    scroll = page.findChild(QScrollArea)
    assert scroll.verticalScrollBar().maximum() > 0
    for label in page.findChildren(QLabel):
        if label.wordWrap() and label.isVisible():
            assert label.height() >= label.fontMetrics().height()

    for label, target in [
        ("Mahnwesen öffnen", window.reminders_page),
        ("Auswertungen öffnen", window.reports_page),
        ("Kunden öffnen", window.customers_page),
    ]:
        window.show_page("help")
        button = next(button for button in page.findChildren(QPushButton) if button.text() == label)
        button.click()
        app.processEvents()
        assert window.stack.currentWidget() is target
    window.close()
