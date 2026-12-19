from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QPlainTextEdit,
    QSplitter,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from app.models.entities import Customer
from app.ui.table_utils import (
    apply_current_sort,
    configure_document_table,
    configure_table,
    install_enter_to_open,
    install_table_context_menu,
    make_dropdown_button,
    resize_columns_to_contents_once,
    selected_row_id,
    select_row_by_id,
    set_row_id,
    set_sort_value,
)
from app.ui.widgets import AppContext, confirm, make_page_title, money_item, readonly_item, scrollable_panel, show_error, show_info
from app.utils.validators import validate_email, validate_required


class CustomersPage(QWidget):
    status_message = Signal(str)
    data_changed = Signal()
    open_document_requested = Signal(int)

    def __init__(self, context: AppContext) -> None:
        super().__init__()
        self.context = context
        self.current_customer_id: int | None = None
        self._setup_ui()
        self.refresh()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 24)
        layout.addWidget(make_page_title("Kunden", "Adressen, Referenzen und frühere Dokumente verwalten."))

        toolbar = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Suche nach Name, Ort oder Kundennummer")
        self.search_edit.textChanged.connect(self.refresh)
        toolbar.addWidget(self.search_edit, 1)
        new_button = QPushButton("Neu")
        new_button.clicked.connect(self.new_customer)
        toolbar.addWidget(new_button)
        save_button = QPushButton("Speichern")
        save_button.setObjectName("primaryButton")
        save_button.clicked.connect(self.save_customer)
        toolbar.addWidget(save_button)
        actions_button = make_dropdown_button(
            "Aktionen",
            [
                ("Kunde löschen", self.delete_customer, "Ausgewählten Kunden sicher löschen."),
                ("CSV exportieren", self.export_csv, "Kundenliste als CSV-Datei exportieren."),
            ],
        )
        toolbar.addWidget(actions_button)
        layout.addLayout(toolbar)

        splitter = QSplitter()
        splitter.setChildrenCollapsible(False)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Kundennummer", "Firma / Name", "Ort", "Telefon"])
        configure_table(self.table, stretch_columns=(1,), resize_columns=(0, 2, 3), sortable=True)
        self.table.itemSelectionChanged.connect(self._load_selected_customer)
        self.table.doubleClicked.connect(lambda *_: self.company_edit.setFocus())
        install_enter_to_open(self.table, lambda: self.company_edit.setFocus())
        install_table_context_menu(self.table, self._customer_context_actions)
        self.table.setMinimumWidth(390)
        splitter.addWidget(self.table)

        detail = QWidget()
        detail.setMinimumWidth(480)
        detail_layout = QVBoxLayout(detail)
        form = QFormLayout()
        self.company_edit = QPlainTextEdit()
        self.company_edit.setMaximumHeight(80)
        self.company_edit.setToolTip("Mehrere Zeilen werden in der Empfängeradresse übernommen.")
        self.contact_edit = QLineEdit()
        self.street_edit = QLineEdit()
        self.postal_edit = QLineEdit()
        self.city_edit = QLineEdit()
        self.phone_edit = QLineEdit()
        self.email_edit = QLineEdit()
        self.number_edit = QLineEdit()
        self.reference_edit = QLineEdit()
        self.notes_edit = QPlainTextEdit()
        self.notes_edit.setMaximumHeight(90)
        for label, widget in [
            ("Firma / Name", self.company_edit),
            ("Ansprechpartner", self.contact_edit),
            ("Strasse", self.street_edit),
            ("PLZ", self.postal_edit),
            ("Ort", self.city_edit),
            ("Telefon", self.phone_edit),
            ("E-Mail", self.email_edit),
            ("Kundennummer", self.number_edit),
            ("Referenz / Kontaktperson", self.reference_edit),
            ("Notizen", self.notes_edit),
        ]:
            form.addRow(label, widget)
        detail_layout.addLayout(form)
        history_row = QHBoxLayout()
        history_label = QLabel("Bisherige Dokumente")
        history_label.setObjectName("sectionHeading")
        history_row.addWidget(history_label)
        history_row.addStretch()
        self.open_history_button = QPushButton("Dokument öffnen")
        self.open_history_button.clicked.connect(self.open_selected_history_document)
        self.open_history_button.setEnabled(False)
        history_row.addWidget(self.open_history_button)
        detail_layout.addLayout(history_row)
        self.history_table = QTableWidget(0, 5)
        self.history_table.setHorizontalHeaderLabels(["Typ", "Nummer", "Datum", "Status", "Betrag"])
        configure_document_table(self.history_table, adjustable=True)
        self.history_table.setMinimumHeight(220)
        self.history_table.setToolTip("Doppelklick öffnet die Rechnung oder Offerte.")
        self.history_table.itemSelectionChanged.connect(self._update_history_actions)
        self.history_table.doubleClicked.connect(self.open_selected_history_document)
        install_enter_to_open(self.history_table, self.open_selected_history_document)
        install_table_context_menu(self.history_table, self._history_context_actions)
        detail_layout.addWidget(self.history_table)
        splitter.addWidget(scrollable_panel(detail, minimum_width=480))
        splitter.setSizes([520, 620])
        layout.addWidget(splitter, 1)

    def refresh(self) -> None:
        selected_id = self.current_customer_id or selected_row_id(self.table)
        customers = self.context.customers.list(self.search_edit.text())
        self.table.setRowCount(len(customers))
        for row, customer in enumerate(customers):
            values = [
                (customer.customer_number, customer.customer_number.casefold()),
                (" ".join(customer.company_name.splitlines()), " ".join(customer.company_name.splitlines()).casefold()),
                (customer.city, customer.city.casefold()),
                (customer.phone, customer.phone.casefold()),
            ]
            for column, (text, sort_value) in enumerate(values):
                item = readonly_item(text)
                set_sort_value(item, sort_value)
                self.table.setItem(row, column, item)
            set_row_id(self.table, row, customer.id)
        resize_columns_to_contents_once(self.table)
        apply_current_sort(self.table)
        if not select_row_by_id(self.table, selected_id) and customers:
            self.table.selectRow(0)
        elif not customers:
            self.new_customer()

    def new_customer(self) -> None:
        self.current_customer_id = None
        for widget in [
            self.company_edit,
            self.contact_edit,
            self.street_edit,
            self.postal_edit,
            self.city_edit,
            self.phone_edit,
            self.email_edit,
            self.number_edit,
            self.reference_edit,
        ]:
            widget.clear()
        self.notes_edit.clear()
        self.history_table.setRowCount(0)
        self._update_history_actions()
        self.company_edit.setFocus()

    def _load_selected_customer(self) -> None:
        items = self.table.selectedItems()
        if not items:
            return
        customer_id = selected_row_id(self.table)
        customer = self.context.customers.get(customer_id)
        if not customer:
            return
        self.current_customer_id = customer.id
        self.company_edit.setPlainText(customer.company_name)
        self.contact_edit.setText(customer.contact_person)
        self.street_edit.setText(customer.street)
        self.postal_edit.setText(customer.postal_code)
        self.city_edit.setText(customer.city)
        self.phone_edit.setText(customer.phone)
        self.email_edit.setText(customer.email)
        self.number_edit.setText(customer.customer_number)
        self.reference_edit.setText(customer.reference)
        self.notes_edit.setPlainText(customer.notes)
        self._load_history(customer.id or 0)

    def _load_history(self, customer_id: int) -> None:
        selected_id = selected_row_id(self.history_table)
        documents = self.context.documents.by_customer(customer_id)
        self.history_table.setRowCount(len(documents))
        for row, document in enumerate(documents):
            for column, value in enumerate(
                [
                    document.german_type,
                    document.number,
                    document.date.strftime("%d.%m.%Y"),
                    document.status,
                ]
            ):
                self.history_table.setItem(row, column, readonly_item(value))
            set_row_id(self.history_table, row, document.id)
            self.history_table.setItem(row, 4, money_item(document.total_incl_vat))
        resize_columns_to_contents_once(self.history_table)
        if not select_row_by_id(self.history_table, selected_id) and documents:
            self.history_table.selectRow(0)
        self._update_history_actions()

    def open_selected_history_document(self) -> None:
        document_id = selected_row_id(self.history_table)
        if not document_id:
            show_error(self, "Bitte wählen Sie zuerst einen Eintrag aus.")
            return
        if not self.context.documents.get(document_id):
            show_error(self, "Das Dokument wurde nicht gefunden.")
            return
        self.open_document_requested.emit(document_id)

    def _update_history_actions(self) -> None:
        if hasattr(self, "open_history_button"):
            self.open_history_button.setEnabled(selected_row_id(self.history_table) is not None)

    def _customer_context_actions(self):
        has_selection = selected_row_id(self.table) is not None
        return [
            ("Bearbeiten", self.company_edit.setFocus, has_selection),
            None,
            ("Kunde löschen", self.delete_customer, has_selection),
            ("CSV exportieren", self.export_csv, True),
        ]

    def _history_context_actions(self):
        has_selection = selected_row_id(self.history_table) is not None
        return [("Dokument öffnen", self.open_selected_history_document, has_selection)]

    def save_customer(self) -> None:
        company_name = self.company_edit.toPlainText()
        ok, message = validate_required(company_name, "Firma / Name")
        if not ok:
            show_error(self, message)
            return
        ok, message = validate_email(self.email_edit.text())
        if not ok:
            show_error(self, message)
            return
        number = self.number_edit.text().strip()
        if not number:
            number = self.context.numbering.generate("customer")
        name_lines = company_name.split("\n")
        while name_lines and not name_lines[0].strip():
            name_lines.pop(0)
        while name_lines and not name_lines[-1].strip():
            name_lines.pop()
        customer = Customer(
            id=self.current_customer_id,
            company_name="\n".join(name_lines),
            contact_person=self.contact_edit.text().strip(),
            street=self.street_edit.text().strip(),
            postal_code=self.postal_edit.text().strip(),
            city=self.city_edit.text().strip(),
            phone=self.phone_edit.text().strip(),
            email=self.email_edit.text().strip(),
            customer_number=number,
            reference=self.reference_edit.text().strip(),
            notes=self.notes_edit.toPlainText().strip(),
        )
        try:
            self.current_customer_id = self.context.customers.save(customer)
            self.number_edit.setText(number)
            self.status_message.emit("Kunde gespeichert.")
            self.data_changed.emit()
            self.refresh()
        except Exception as exc:
            logging.exception("Kunde konnte nicht gespeichert werden.")
            show_error(self, f"Der Kunde konnte nicht gespeichert werden.\n\n{exc}")

    def delete_customer(self) -> None:
        if not self.current_customer_id:
            show_error(self, "Bitte wählen Sie zuerst einen Eintrag aus.")
            return
        document_count = self.context.customers.document_count(self.current_customer_id)
        if document_count > 0:
            show_error(
                self,
                "Dieser Kunde kann nicht gelöscht werden, weil bereits Offerten oder Rechnungen vorhanden sind.",
            )
            return
        if not confirm(self, "Möchten Sie diesen Kunden wirklich löschen?"):
            return
        try:
            self.context.customers.delete(self.current_customer_id)
            self.current_customer_id = None
            self.status_message.emit("Kunde wurde gelöscht.")
            self.data_changed.emit()
            self.refresh()
        except Exception as exc:
            logging.exception("Kunde konnte nicht gelöscht werden.")
            show_error(self, f"Der Kunde konnte nicht gelöscht werden.\n\n{exc}")

    def export_csv(self) -> None:
        filename, _ = QFileDialog.getSaveFileName(self, "Kunden als CSV exportieren", "kunden.csv", "CSV-Dateien (*.csv)")
        if not filename:
            return
        try:
            path = self.context.backup_service.export_customers_csv(Path(filename))
            show_info(self, f"Kunden wurden exportiert:\n{path}")
        except Exception as exc:
            logging.exception("Kundenexport fehlgeschlagen.")
            show_error(self, f"Der Export ist fehlgeschlagen.\n\n{exc}")
