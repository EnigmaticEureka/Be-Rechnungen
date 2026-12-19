from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from app.models.entities import DOCUMENT_TYPE_INVOICE, DOCUMENT_TYPE_OFFER
from app.ui.table_utils import configure_document_table, install_enter_to_open, install_table_context_menu, resize_columns_to_contents_once, selected_row_id, select_row_by_id, set_row_id
from app.ui.widgets import AppContext, CardButton, make_page_title, money_item, readonly_item


class DashboardPage(QWidget):
    new_offer_requested = Signal()
    new_invoice_requested = Signal()
    convert_offer_requested = Signal()
    customers_requested = Signal()
    items_requested = Signal()
    documents_requested = Signal()
    settings_requested = Signal()
    open_document_requested = Signal(int)

    def __init__(self, context: AppContext) -> None:
        super().__init__()
        self.context = context
        self._setup_ui()
        self.refresh()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 24)
        layout.setSpacing(18)
        layout.addWidget(make_page_title("Start", "Schneller Zugriff auf Offerten, Rechnungen, Kunden und Einstellungen."))

        grid = QGridLayout()
        grid.setSpacing(12)
        actions = [
            ("Neue Offerte", "Angebot erstellen", self.new_offer_requested),
            ("Neue Rechnung", "Direkt fakturieren", self.new_invoice_requested),
            ("Rechnung aus Offerte", "Angenommene Offerte verrechnen", self.convert_offer_requested),
            ("Kunden", "Adressen verwalten", self.customers_requested),
            ("Artikel / Leistungen", "Standardpositionen pflegen", self.items_requested),
            ("Dokumente suchen", "Offerten und Rechnungen filtern", self.documents_requested),
            ("Einstellungen", "Firma, Nummern und MwSt", self.settings_requested),
        ]
        for index, (title, subtitle, signal) in enumerate(actions):
            button = CardButton(title, subtitle)
            button.clicked.connect(signal.emit)
            grid.addWidget(button, index // 3, index % 3)
        layout.addLayout(grid)

        label_row = QHBoxLayout()
        heading = QLabel("Letzte Dokumente")
        heading.setObjectName("sectionHeading")
        label_row.addWidget(heading)
        label_row.addStretch()
        layout.addLayout(label_row)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Typ", "Nummer", "Datum", "Kunde", "Status", "Betrag", "Bezahlt / Offen"])
        configure_document_table(self.table, adjustable=True)
        self.table.doubleClicked.connect(self.open_selected_document)
        install_enter_to_open(self.table, self.open_selected_document)
        install_table_context_menu(self.table, self._context_actions)
        layout.addWidget(self.table, 1)

    def refresh(self) -> None:
        selected_id = selected_row_id(self.table)
        rows = self.context.documents.recent(limit=10)
        self.table.setRowCount(len(rows))
        for row_index, (document, customer_name) in enumerate(rows):
            paid_state = "Bezahlt" if document.type == DOCUMENT_TYPE_INVOICE and document.status == "Bezahlt" else "Offen"
            if document.type == DOCUMENT_TYPE_OFFER:
                paid_state = "-"
            values = [
                document.german_type,
                document.number,
                document.date.strftime("%d.%m.%Y"),
                " ".join(customer_name.splitlines()),
                document.status,
            ]
            for column, value in enumerate(values):
                self.table.setItem(row_index, column, readonly_item(value))
            set_row_id(self.table, row_index, document.id)
            self.table.setItem(row_index, 5, money_item(document.total_incl_vat))
            self.table.setItem(row_index, 6, readonly_item(paid_state))
        resize_columns_to_contents_once(self.table)
        if not select_row_by_id(self.table, selected_id) and rows:
            self.table.selectRow(0)

    def open_selected_document(self) -> None:
        document_id = selected_row_id(self.table)
        if document_id:
            self.open_document_requested.emit(document_id)

    def _context_actions(self):
        has_selection = selected_row_id(self.table) is not None
        return [("Dokument öffnen", self.open_selected_document, has_selection)]
