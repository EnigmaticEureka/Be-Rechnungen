from __future__ import annotations

import logging

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from app import APP_NAME
from app.models.database import Database
from app.models.entities import DOCUMENT_TYPE_INVOICE, DOCUMENT_TYPE_OFFER
from app.ui.dashboard_page import DashboardPage
from app.ui.documents_page import DocumentsPage
from app.ui.customers_page import CustomersPage
from app.ui.help_page import HelpPage
from app.ui.icons import apply_window_icon
from app.ui.items_page import ItemsPage
from app.ui.reports_page import ReportsPage
from app.ui.reminders_page import RemindersPage
from app.ui.settings_page import SettingsPage
from app.ui.widgets import AppContext, show_error


class MainWindow(QMainWindow):
    def __init__(self, database: Database) -> None:
        super().__init__()
        apply_window_icon(self)
        self.context = AppContext.create(database)
        self.setWindowTitle(APP_NAME)
        self.resize(1280, 820)
        self._buttons: dict[str, QPushButton] = {}
        self._setup_actions()
        self._setup_ui()
        self.statusBar().showMessage("Bereit")

    def _setup_actions(self) -> None:
        save_action = QAction("Speichern", self)
        save_action.setShortcut(QKeySequence("Ctrl+S"))
        save_action.triggered.connect(self._forward_save)
        self.addAction(save_action)

        new_action = QAction("Neues Dokument", self)
        new_action.setShortcut(QKeySequence("Ctrl+N"))
        new_action.triggered.connect(lambda: self.open_document_editor(DOCUMENT_TYPE_INVOICE))
        self.addAction(new_action)

        print_action = QAction("PDF exportieren", self)
        print_action.setShortcut(QKeySequence("Ctrl+P"))
        print_action.triggered.connect(self._forward_pdf)
        self.addAction(print_action)

    def _setup_ui(self) -> None:
        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(220)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(0, 18, 0, 18)
        side_layout.setSpacing(4)

        self.stack = QStackedWidget()
        self.dashboard_page = DashboardPage(self.context)
        self.offers_page = DocumentsPage(self.context, DOCUMENT_TYPE_OFFER)
        self.invoices_page = DocumentsPage(self.context, DOCUMENT_TYPE_INVOICE)
        self.customers_page = CustomersPage(self.context)
        self.items_page = ItemsPage(self.context)
        self.reports_page = ReportsPage(self.context)
        self.reminders_page = RemindersPage(self.context)
        self.settings_page = SettingsPage(self.context)
        self.help_page = HelpPage()

        pages = [
            ("start", "Start", self.dashboard_page),
            ("offers", "Offerten", self.offers_page),
            ("invoices", "Rechnungen", self.invoices_page),
            ("reminders", "Mahnwesen", self.reminders_page),
            ("customers", "Kunden", self.customers_page),
            ("items", "Artikel / Leistungen", self.items_page),
            ("reports", "Auswertungen", self.reports_page),
            ("help", "Hilfe", self.help_page),
            ("settings", "Einstellungen", self.settings_page),
        ]
        for key, label, page in pages:
            button = QPushButton(label)
            button.setObjectName("sidebarButton")
            button.setCheckable(True)
            button.clicked.connect(lambda checked=False, page_key=key: self.show_page(page_key))
            self._buttons[key] = button
            side_layout.addWidget(button)
            self.stack.addWidget(page)
        side_layout.addStretch(1)

        root.addWidget(sidebar)
        root.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self.setStatusBar(QStatusBar())
        self._connect_pages()
        self.show_page("start")

    def _connect_pages(self) -> None:
        self.dashboard_page.new_offer_requested.connect(lambda: self.open_document_editor(DOCUMENT_TYPE_OFFER))
        self.dashboard_page.new_invoice_requested.connect(lambda: self.open_document_editor(DOCUMENT_TYPE_INVOICE))
        self.dashboard_page.convert_offer_requested.connect(lambda: self.show_page("offers"))
        self.dashboard_page.customers_requested.connect(lambda: self.show_page("customers"))
        self.dashboard_page.items_requested.connect(lambda: self.show_page("items"))
        self.dashboard_page.documents_requested.connect(lambda: self.show_page("invoices"))
        self.dashboard_page.settings_requested.connect(lambda: self.show_page("settings"))
        self.dashboard_page.open_document_requested.connect(self.open_existing_document)

        for page in [self.offers_page, self.invoices_page]:
            page.status_message.connect(self.statusBar().showMessage)
            page.open_editor_requested.connect(self.open_existing_document)
            page.new_document_requested.connect(self.open_document_editor)
            page.data_changed.connect(self.refresh_all)
        self.customers_page.status_message.connect(self.statusBar().showMessage)
        self.customers_page.data_changed.connect(self.refresh_all)
        self.customers_page.open_document_requested.connect(self.open_existing_document)
        self.items_page.status_message.connect(self.statusBar().showMessage)
        self.items_page.data_changed.connect(self.refresh_all)
        self.reports_page.status_message.connect(self.statusBar().showMessage)
        self.reports_page.open_document_requested.connect(self.open_existing_document)
        self.reminders_page.status_message.connect(self.statusBar().showMessage)
        self.reminders_page.open_document_requested.connect(self.open_existing_document)
        self.settings_page.status_message.connect(self.statusBar().showMessage)
        self.help_page.new_offer_requested.connect(lambda: self.open_document_editor(DOCUMENT_TYPE_OFFER))
        self.help_page.new_invoice_requested.connect(lambda: self.open_document_editor(DOCUMENT_TYPE_INVOICE))
        self.help_page.offers_requested.connect(lambda: self.show_page("offers"))
        self.help_page.invoices_requested.connect(lambda: self.show_page("invoices"))
        self.help_page.customers_requested.connect(lambda: self.show_page("customers"))
        self.help_page.items_requested.connect(lambda: self.show_page("items"))
        self.help_page.settings_requested.connect(lambda: self.show_page("settings"))
        self.help_page.reminders_requested.connect(lambda: self.show_page("reminders"))
        self.help_page.reports_requested.connect(lambda: self.show_page("reports"))

    def show_page(self, key: str) -> None:
        keys = list(self._buttons)
        index = keys.index(key)
        self.stack.setCurrentIndex(index)
        for page_key, button in self._buttons.items():
            button.setChecked(page_key == key)
        current = self.stack.currentWidget()
        if hasattr(current, "refresh"):
            current.refresh()

    def open_document_editor(self, document_type: str) -> None:
        from app.ui.document_editor import DocumentEditorDialog

        try:
            dialog = DocumentEditorDialog(self.context, document_type=document_type, parent=self)
            dialog.saved.connect(self.refresh_all)
            dialog.exec()
        except Exception as exc:
            logging.exception("Dokumenteditor konnte nicht geöffnet werden.")
            show_error(self, f"Der Dokumenteditor konnte nicht geöffnet werden.\n\n{exc}")

    def open_existing_document(self, document_id: int) -> None:
        from app.ui.document_editor import DocumentEditorDialog

        try:
            dialog = DocumentEditorDialog(self.context, document_id=document_id, parent=self)
            dialog.saved.connect(self.refresh_all)
            dialog.exec()
        except Exception as exc:
            logging.exception("Dokument konnte nicht geöffnet werden.")
            show_error(self, f"Das Dokument konnte nicht geöffnet werden.\n\n{exc}")

    def refresh_all(self) -> None:
        for page in [
            self.dashboard_page,
            self.offers_page,
            self.invoices_page,
            self.reminders_page,
            self.customers_page,
            self.items_page,
            self.reports_page,
            self.help_page,
            self.settings_page,
        ]:
            if hasattr(page, "refresh"):
                page.refresh()

    def _forward_save(self) -> None:
        widget = self.focusWidget()
        window = widget.window() if widget else self
        if hasattr(window, "save"):
            window.save()

    def _forward_pdf(self) -> None:
        widget = self.focusWidget()
        window = widget.window() if widget else self
        if hasattr(window, "export_pdf"):
            window.export_pdf()
