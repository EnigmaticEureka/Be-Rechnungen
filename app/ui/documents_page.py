from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from app.models.entities import DOCUMENT_TYPE_INVOICE, DOCUMENT_TYPE_OFFER, INVOICE_STATUSES, OFFER_STATUSES
from app.ui.pdf_actions import ask_pdf_output_path, preview_pdf_bundle, print_pdf_bundle, show_pdf_saved_actions
from app.ui.table_utils import (
    apply_current_sort,
    configure_document_table,
    install_enter_to_open,
    install_table_context_menu,
    make_dropdown_button,
    resize_columns_to_contents_once,
    selected_row_id,
    select_row_by_id,
    set_row_id,
    set_sort_value,
)
from app.ui.widgets import AppContext, PdfExportThread, confirm, make_page_title, money_item, readonly_item, show_error, show_info


class DocumentsPage(QWidget):
    status_message = Signal(str)
    open_editor_requested = Signal(int)
    new_document_requested = Signal(str)
    data_changed = Signal()

    def __init__(self, context: AppContext, document_type: str) -> None:
        super().__init__()
        self.context = context
        self.document_type = document_type
        self.pdf_threads: list[PdfExportThread] = []
        self._setup_ui()
        self.refresh()

    @property
    def title(self) -> str:
        return "Offerten" if self.document_type == DOCUMENT_TYPE_OFFER else "Rechnungen"

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 24)
        layout.addWidget(
            make_page_title(
                self.title,
                "Dokumente suchen, öffnen, duplizieren, exportieren und archivieren.",
            )
        )

        filters = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Suche nach Nummer, Kunde, Projekt oder Referenz")
        self.search_edit.textChanged.connect(self.refresh)
        filters.addWidget(self.search_edit, 1)
        self.customer_combo = QComboBox()
        self.customer_combo.currentIndexChanged.connect(self.refresh)
        filters.addWidget(self.customer_combo)
        self.status_combo = QComboBox()
        self.status_combo.currentIndexChanged.connect(self.refresh)
        filters.addWidget(self.status_combo)
        if self.document_type == DOCUMENT_TYPE_INVOICE:
            self.paid_combo = QComboBox()
            self.paid_combo.addItems(["Alle", "Offen", "Bezahlt"])
            self.paid_combo.currentIndexChanged.connect(self.refresh)
            filters.addWidget(self.paid_combo)
        else:
            self.paid_combo = None
        self.archive_combo = QComboBox()
        self.archive_combo.addItems(["Aktive", "Archivierte anzeigen"])
        self.archive_combo.currentIndexChanged.connect(self.refresh)
        filters.addWidget(self.archive_combo)
        layout.addLayout(filters)

        actions = QHBoxLayout()
        new_button = QPushButton("Neu")
        new_button.setObjectName("primaryButton")
        new_button.clicked.connect(lambda: self.new_document_requested.emit(self.document_type))
        actions.addWidget(new_button)
        open_button = QPushButton("Öffnen")
        open_button.clicked.connect(self.open_selected)
        actions.addWidget(open_button)
        print_label = "Rechnung drucken" if self.document_type == DOCUMENT_TYPE_INVOICE else "Offerte drucken"
        output_button = make_dropdown_button(
            "Ausgabe",
            [
                ("PDF exportieren", self.export_selected_pdf, "Dokument als PDF speichern."),
                ("Druckvorschau", self.preview_selected_document, "Dokument vor dem Drucken anzeigen."),
                (print_label, self.print_selected_document, "Dokument über den Druckdialog drucken."),
                ("Liste als CSV", self.export_documents_csv, "Aktuelle Dokumentliste als CSV exportieren."),
            ],
        )
        actions.addWidget(output_button)
        action_specs = [
            ("Duplizieren", self.duplicate_selected, "Dokument kopieren."),
            ("Archivieren", self.archive_selected, "Dokument archivieren."),
            ("Löschen", self.delete_selected_document, "Entwürfe sicher löschen."),
        ]
        if self.document_type == DOCUMENT_TYPE_OFFER:
            action_specs.insert(0, ("Rechnung aus Offerte", self.convert_selected_offer, "Aus der Offerte eine Rechnung erstellen."))
        if self.document_type == DOCUMENT_TYPE_INVOICE:
            action_specs.extend(
                [
                    ("Stornieren", self.cancel_selected_invoice, "Rechnung stornieren."),
                    ("Als bezahlt markieren", self.mark_paid, "Rechnung als bezahlt markieren."),
                    ("Als offen markieren", self.mark_open, "Rechnung als offen markieren."),
                ]
            )
        actions.addWidget(make_dropdown_button("Aktionen", action_specs))
        actions.addStretch()
        layout.addLayout(actions)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Typ", "Nummer", "Datum", "Kunde", "Status", "Betrag", "Bezahlt / Offen"])
        configure_document_table(self.table, sortable=True)
        self.table.doubleClicked.connect(self.open_selected)
        install_enter_to_open(self.table, self.open_selected)
        install_table_context_menu(self.table, self._context_actions)
        layout.addWidget(self.table, 1)

    def refresh(self) -> None:
        selected_id = self.selected_document_id()
        self._refresh_filter_values()
        customer_id = self.customer_combo.currentData()
        include_archived = self.archive_combo.currentIndex() == 1
        rows = self.context.documents.list(
            document_type=self.document_type,
            search=self.search_edit.text(),
            status=self.status_combo.currentData() or "",
            customer_id=customer_id,
            include_archived=include_archived,
        )
        if self.paid_combo:
            paid_filter = self.paid_combo.currentText()
            if paid_filter == "Bezahlt":
                rows = [(doc, customer) for doc, customer in rows if doc.status == "Bezahlt"]
            elif paid_filter == "Offen":
                rows = [(doc, customer) for doc, customer in rows if doc.status != "Bezahlt"]
        self.table.setRowCount(len(rows))
        for row, (document, customer_name) in enumerate(rows):
            paid_state = "Bezahlt" if document.type == DOCUMENT_TYPE_INVOICE and document.status == "Bezahlt" else "Offen"
            if document.type == DOCUMENT_TYPE_OFFER:
                paid_state = "-"
            values = [
                (document.german_type, document.german_type.casefold()),
                (document.number, document.number.casefold()),
                (document.date.strftime("%d.%m.%Y"), document.date.toordinal()),
                (" ".join(customer_name.splitlines()), " ".join(customer_name.splitlines()).casefold()),
                (document.status, document.status.casefold()),
            ]
            for column, (text, sort_value) in enumerate(values):
                item = readonly_item(text)
                set_sort_value(item, sort_value)
                self.table.setItem(row, column, item)
            set_row_id(self.table, row, document.id)
            self.table.setItem(row, 5, money_item(document.total_incl_vat))
            paid_item = readonly_item(paid_state)
            set_sort_value(paid_item, paid_state.casefold())
            self.table.setItem(row, 6, paid_item)
        resize_columns_to_contents_once(self.table)
        apply_current_sort(self.table)
        if not select_row_by_id(self.table, selected_id) and rows:
            self.table.selectRow(0)

    def _refresh_filter_values(self) -> None:
        current_customer = self.customer_combo.currentData()
        self.customer_combo.blockSignals(True)
        self.customer_combo.clear()
        self.customer_combo.addItem("Alle Kunden", None)
        customer_index = 0
        for index, customer in enumerate(self.context.customers.list(), start=1):
            self.customer_combo.addItem(" ".join(customer.display_name.splitlines()), customer.id)
            if customer.id == current_customer:
                customer_index = index
        self.customer_combo.setCurrentIndex(customer_index)
        self.customer_combo.blockSignals(False)

        current_status = self.status_combo.currentData()
        self.status_combo.blockSignals(True)
        self.status_combo.clear()
        self.status_combo.addItem("Alle Status", "")
        statuses = OFFER_STATUSES if self.document_type == DOCUMENT_TYPE_OFFER else INVOICE_STATUSES
        status_index = 0
        for index, status in enumerate(statuses, start=1):
            self.status_combo.addItem(status, status)
            if status == current_status:
                status_index = index
        self.status_combo.setCurrentIndex(status_index)
        self.status_combo.blockSignals(False)

    def selected_document_id(self) -> int | None:
        return selected_row_id(self.table)

    def selected_document(self):
        document_id = self.selected_document_id()
        return self.context.documents.get(document_id) if document_id else None

    def open_selected(self) -> None:
        document_id = self.selected_document_id()
        if not document_id:
            show_error(self, "Bitte wählen Sie zuerst einen Eintrag aus.")
            return
        if not self.context.documents.get(document_id):
            show_error(self, "Das Dokument wurde nicht gefunden.")
            return
        self.open_editor_requested.emit(document_id)

    def _context_actions(self):
        has_selection = self.selected_document_id() is not None
        actions = [
            ("Öffnen", self.open_selected, has_selection),
            ("Duplizieren", self.duplicate_selected, has_selection),
            None,
            ("PDF exportieren", self.export_selected_pdf, has_selection),
            ("Druckvorschau", self.preview_selected_document, has_selection),
            ("Drucken", self.print_selected_document, has_selection),
            None,
        ]
        if self.document_type == DOCUMENT_TYPE_OFFER:
            actions.append(("Rechnung aus Offerte", self.convert_selected_offer, has_selection))
        if self.document_type == DOCUMENT_TYPE_INVOICE:
            actions.extend(
                [
                    ("Stornieren", self.cancel_selected_invoice, has_selection),
                    ("Als bezahlt markieren", self.mark_paid, has_selection),
                    ("Als offen markieren", self.mark_open, has_selection),
                ]
            )
        actions.extend(
            [
                ("Archivieren", self.archive_selected, has_selection),
                ("Löschen", self.delete_selected_document, has_selection),
            ]
        )
        return actions

    def duplicate_selected(self) -> None:
        document_id = self.selected_document_id()
        if not document_id:
            show_error(self, "Bitte wählen Sie zuerst einen Eintrag aus.")
            return
        try:
            document, positions = self.context.document_service.duplicate_document(document_id)
            new_id = self.context.document_service.save_document(document, positions)
            self.status_message.emit("Dokument wurde dupliziert.")
            self.data_changed.emit()
            self.open_editor_requested.emit(new_id)
        except Exception as exc:
            logging.exception("Dokument konnte nicht dupliziert werden.")
            show_error(self, f"Das Dokument konnte nicht dupliziert werden.\n\n{exc}")

    def convert_selected_offer(self) -> None:
        document_id = self.selected_document_id()
        if not document_id:
            show_error(self, "Bitte wählen Sie zuerst einen Eintrag aus.")
            return
        if not confirm(self, "Aus dieser Offerte eine Rechnung mit allen Positionen erstellen?"):
            return
        try:
            invoice, positions = self.context.document_service.convert_offer_to_invoice(document_id)
            invoice_id = self.context.document_service.save_document(invoice, positions)
            self.status_message.emit("Rechnung aus Offerte erstellt.")
            self.data_changed.emit()
            self.open_editor_requested.emit(invoice_id)
        except Exception as exc:
            logging.exception("Offerte konnte nicht in Rechnung umgewandelt werden.")
            show_error(self, f"Die Rechnung konnte nicht erstellt werden.\n\n{exc}")

    def export_selected_pdf(self) -> None:
        document_id = self.selected_document_id()
        if not document_id:
            show_error(self, "Bitte wählen Sie zuerst einen Eintrag aus.")
            return
        try:
            bundle = self.context.make_pdf_bundle(document_id)
            output_path = ask_pdf_output_path(self, bundle)
            if output_path is None:
                return
            thread = PdfExportThread(self.context.pdf_service, bundle, output_path)
            thread.exported.connect(self._pdf_exported)
            thread.failed.connect(self._pdf_failed)
            thread.finished.connect(lambda: self._cleanup_thread(thread))
            self.pdf_threads.append(thread)
            self.status_message.emit("PDF wird erstellt ...")
            thread.start()
        except Exception as exc:
            logging.exception("PDF-Export konnte nicht gestartet werden.")
            show_error(self, f"Der PDF-Export konnte nicht gestartet werden.\n\n{exc}")

    def _pdf_exported(self, path: str) -> None:
        self.status_message.emit("PDF exportiert.")
        show_pdf_saved_actions(self, path)

    def _pdf_failed(self, message: str) -> None:
        self.status_message.emit("PDF-Export fehlgeschlagen.")
        show_error(self, f"PDF konnte nicht gespeichert werden.\n\n{message}", "PDF-Export fehlgeschlagen")

    def _cleanup_thread(self, thread: PdfExportThread) -> None:
        if thread in self.pdf_threads:
            self.pdf_threads.remove(thread)

    def print_selected_document(self) -> None:
        document_id = self.selected_document_id()
        if not document_id:
            show_error(self, "Bitte wählen Sie zuerst einen Eintrag aus.")
            return
        try:
            bundle = self.context.make_pdf_bundle(document_id)
            self.status_message.emit("Druck wird vorbereitet ...")
            printed = print_pdf_bundle(self, self.context.pdf_service, bundle)
            if printed:
                self.status_message.emit("Druckauftrag gesendet.")
                show_info(self, "Dokument wurde an den Drucker gesendet.")
            else:
                self.status_message.emit("Druck abgebrochen.")
        except Exception as exc:
            logging.exception("Dokument konnte nicht gedruckt werden.")
            self.status_message.emit("Druck fehlgeschlagen.")
            show_error(self, f"Dokument konnte nicht gedruckt werden.\n\n{exc}", "Druckfehler")

    def preview_selected_document(self) -> None:
        document_id = self.selected_document_id()
        if not document_id:
            show_error(self, "Bitte wählen Sie zuerst einen Eintrag aus.")
            return
        try:
            bundle = self.context.make_pdf_bundle(document_id)
            self.status_message.emit("Druckvorschau wird vorbereitet ...")
            preview_pdf_bundle(self, self.context.pdf_service, bundle)
            self.status_message.emit("Druckvorschau geschlossen.")
        except Exception as exc:
            logging.exception("Druckvorschau konnte nicht erstellt werden.")
            self.status_message.emit("Druckvorschau fehlgeschlagen.")
            show_error(self, f"Druckvorschau konnte nicht erstellt werden.\n\n{exc}", "Druckvorschau")

    def mark_paid(self) -> None:
        document_id = self.selected_document_id()
        if not document_id:
            show_error(self, "Bitte wählen Sie zuerst einen Eintrag aus.")
            return
        try:
            self.context.document_service.mark_invoice_paid(document_id)
            self.status_message.emit("Rechnung als bezahlt markiert.")
            self.data_changed.emit()
            self.refresh()
        except Exception as exc:
            show_error(self, str(exc))

    def mark_open(self) -> None:
        document_id = self.selected_document_id()
        if not document_id:
            show_error(self, "Bitte wählen Sie zuerst einen Eintrag aus.")
            return
        try:
            self.context.document_service.mark_invoice_open(document_id)
            self.status_message.emit("Rechnung als offen markiert.")
            self.data_changed.emit()
            self.refresh()
        except Exception as exc:
            show_error(self, str(exc))

    def archive_selected(self) -> None:
        document = self.selected_document()
        if not document or not document.id:
            show_error(self, "Bitte wählen Sie zuerst einen Eintrag aus.")
            return
        if document.type == DOCUMENT_TYPE_INVOICE:
            message = "Möchten Sie diese Rechnung archivieren?"
            success = "Rechnung wurde archiviert."
        else:
            message = "Möchten Sie diese Offerte archivieren?"
            success = "Offerte wurde archiviert."
        if not confirm(self, message):
            return
        try:
            self.context.documents.archive(document.id)
            self.status_message.emit(success)
            self.data_changed.emit()
            self.refresh()
        except Exception as exc:
            logging.exception("Dokument konnte nicht archiviert werden.")
            show_error(self, f"Das Dokument konnte nicht archiviert werden.\n\n{exc}")

    def delete_selected_document(self) -> None:
        document = self.selected_document()
        if not document or not document.id:
            show_error(self, "Bitte wählen Sie zuerst einen Eintrag aus.")
            return
        if document.type == DOCUMENT_TYPE_INVOICE:
            from app.services.reminder_service import ReminderService
            if ReminderService(self.context.database).history(document.id):
                show_error(self, "Diese Rechnung hat eine Mahnhistorie und kann nicht gelöscht werden. Sie kann archiviert werden.")
                return
        if document.status != "Entwurf":
            if document.type == DOCUMENT_TYPE_INVOICE:
                show_error(
                    self,
                    "Diese Rechnung wurde bereits finalisiert. Sie sollte nicht gelöscht, sondern storniert oder archiviert werden.",
                )
            else:
                show_error(
                    self,
                    "Diese Offerte wurde bereits versendet oder weiterverarbeitet. Bitte archivieren Sie sie statt sie zu löschen.",
                )
            return
        if document.type == DOCUMENT_TYPE_INVOICE:
            message = "Möchten Sie diese Entwurfsrechnung wirklich löschen?"
            success = "Rechnung wurde gelöscht."
        else:
            message = "Möchten Sie diese Entwurfsofferte wirklich löschen?"
            success = "Offerte wurde gelöscht."
        if not confirm(self, message):
            return
        try:
            self.context.documents.delete(document.id)
            self.status_message.emit(success)
            self.data_changed.emit()
            self.refresh()
        except Exception as exc:
            logging.exception("Dokument konnte nicht gelöscht werden.")
            show_error(self, f"Das Dokument konnte nicht gelöscht werden.\n\n{exc}")

    def cancel_selected_invoice(self) -> None:
        document = self.selected_document()
        if not document or not document.id:
            show_error(self, "Bitte wählen Sie zuerst einen Eintrag aus.")
            return
        if document.type != DOCUMENT_TYPE_INVOICE:
            show_error(self, "Bitte wählen Sie eine Rechnung aus.")
            return
        if document.status == "Storniert":
            show_error(self, "Diese Rechnung ist bereits storniert.")
            return
        if not confirm(self, "Möchten Sie diese Rechnung wirklich stornieren?"):
            return
        try:
            self.context.documents.update_status(document.id, "Storniert")
            self.status_message.emit("Rechnung wurde storniert.")
            self.data_changed.emit()
            self.refresh()
        except Exception as exc:
            logging.exception("Rechnung konnte nicht storniert werden.")
            show_error(self, f"Die Rechnung konnte nicht storniert werden.\n\n{exc}")

    def export_documents_csv(self) -> None:
        filename, _ = QFileDialog.getSaveFileName(self, "Dokumentliste als CSV exportieren", "dokumente.csv", "CSV-Dateien (*.csv)")
        if not filename:
            return
        try:
            path = self.context.backup_service.export_documents_csv(Path(filename))
            show_info(self, f"Dokumentliste wurde exportiert:\n{path}")
        except Exception as exc:
            logging.exception("Dokumentliste konnte nicht exportiert werden.")
            show_error(self, f"Der Export ist fehlgeschlagen.\n\n{exc}")
