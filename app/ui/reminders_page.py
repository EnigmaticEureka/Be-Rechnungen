from __future__ import annotations

import logging
import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path

from PySide6.QtCore import QDate, Qt, Signal
from PySide6.QtPrintSupport import QPrintDialog, QPrintPreviewDialog, QPrinter
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateEdit, QDialog, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QTableWidget, QVBoxLayout, QWidget)

from app.models.entities import DOCUMENT_TYPE_INVOICE
from app.services.reminder_service import DEFAULT_TEXTS, ELIGIBLE_STATUSES, STAGES, ReminderDraft, ReminderService
from app.ui.icons import apply_window_icon
from app.ui.pdf_actions import _print_pdf_file, show_pdf_saved_actions
from app.ui.table_utils import configure_table, install_enter_to_open, selected_row_id, set_row_id
from app.ui.widgets import AppContext, confirm, make_page_title, readonly_item, show_error, show_info
from app.utils.money import format_chf, parse_decimal


def _show_pdf(parent: QWidget, pdf: bytes, preview: bool) -> bool:
    with tempfile.TemporaryDirectory(prefix="be_mahnung_", ignore_cleanup_errors=True) as folder:
        path = Path(folder) / "mahnung.pdf"
        path.write_bytes(pdf)
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        if preview:
            dialog = QPrintPreviewDialog(printer, parent)
            apply_window_icon(dialog)
            dialog.setWindowTitle("Druckvorschau")
            dialog.paintRequested.connect(lambda p: _print_pdf_file(path, p))
            dialog.exec()
            return True
        dialog = QPrintDialog(printer, parent)
        apply_window_icon(dialog)
        dialog.setWindowTitle("Mahnung drucken")
        if dialog.exec() != QPrintDialog.DialogCode.Accepted:
            return False
        _print_pdf_file(path, printer)
        return True


def _export_pdf(parent: QWidget, pdf: bytes, filename: str) -> bool:
    path, _ = QFileDialog.getSaveFileName(parent, "Mahnung als PDF speichern", filename, "PDF-Dateien (*.pdf)")
    if not path:
        return False
    target = Path(path)
    if target.suffix.lower() != ".pdf":
        target = target.with_suffix(".pdf")
        if target.exists() and not confirm(parent, "Die Datei existiert bereits. Möchten Sie sie überschreiben?"):
            return False
    target.write_bytes(pdf)
    show_pdf_saved_actions(parent, target)
    return True


class ReminderHistoryDialog(QDialog):
    def __init__(self, context: AppContext, document_id: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        apply_window_icon(self)
        self.service = ReminderService(context.database)
        self.setWindowTitle("Mahnhistorie")
        self.resize(720, 420)
        layout = QVBoxLayout(self)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Stufe", "Versandt", "Fällig", "Offener Betrag", "Rechnung"])
        configure_table(self.table, stretch_columns=(0,), adjustable=True)
        layout.addWidget(self.table)
        self.table.doubleClicked.connect(self.preview)
        buttons = QHBoxLayout()
        for title, action in [("Druckvorschau", self.preview), ("PDF exportieren", self.export), ("Schliessen", self.accept)]:
            button = QPushButton(title)
            button.clicked.connect(action)
            buttons.addWidget(button)
        layout.addLayout(buttons)
        rows = self.service.history(document_id)
        self.table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            for col, value in enumerate([STAGES[row["stage"]], row["sent_date"], row["due_date"], format_chf(Decimal(row["amount"])), row["invoice_number"]]):
                self.table.setItem(index, col, readonly_item(value))
            set_row_id(self.table, index, row["id"])
        self.table.resizeColumnsToContents()

    def _pdf(self) -> bytes | None:
        reminder_id = selected_row_id(self.table)
        if not reminder_id:
            show_info(self, "Bitte wählen Sie zuerst einen Eintrag aus.")
            return None
        return self.service.pdf_for_history(reminder_id)

    def preview(self) -> None:
        try:
            pdf = self._pdf()
            if pdf:
                _show_pdf(self, pdf, True)
        except Exception:
            logging.exception("Mahnhistorie konnte nicht angezeigt werden.")
            show_error(self, "Das Mahnschreiben konnte nicht angezeigt werden.")

    def export(self) -> None:
        try:
            pdf = self._pdf()
            if pdf:
                _export_pdf(self, pdf, "Mahnschreiben.pdf")
        except Exception:
            logging.exception("Mahnschreiben konnte nicht exportiert werden.")
            show_error(self, "Das Mahnschreiben konnte nicht exportiert werden.")


class ReminderTextsDialog(QDialog):
    def __init__(self, context: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        apply_window_icon(self)
        self.context = context
        self.setWindowTitle("Mahntexte bearbeiten")
        self.resize(640, 650)
        layout = QVBoxLayout(self)
        self.editors = []
        for stage, title in enumerate(STAGES):
            layout.addWidget(QLabel(title))
            editor = QPlainTextEdit()
            editor.setPlainText(context.settings.get(f"reminder_text_{stage}", DEFAULT_TEXTS[stage]))
            self.editors.append(editor)
            layout.addWidget(editor)
        buttons = QHBoxLayout()
        save = QPushButton("Speichern")
        save.clicked.connect(self.save_texts)
        cancel = QPushButton("Abbrechen")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(save)
        buttons.addWidget(cancel)
        layout.addLayout(buttons)

    def save_texts(self) -> None:
        if any(not editor.toPlainText().strip() for editor in self.editors):
            show_error(self, "Bitte erfassen Sie für jede Mahnstufe einen Text.")
            return
        try:
            self.context.settings.set_many({f"reminder_text_{i}": editor.toPlainText() for i, editor in enumerate(self.editors)})
            show_info(self, "Die Mahntexte wurden gespeichert.")
            self.accept()
        except Exception:
            logging.exception("Mahntexte konnten nicht gespeichert werden.")
            show_error(self, "Die Mahntexte konnten nicht gespeichert werden.")


class ReminderDialog(QDialog):
    def __init__(self, context: AppContext, document_id: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        apply_window_icon(self)
        self.context = context
        self.service = ReminderService(context.database)
        self.document_id = document_id
        self.document = context.documents.get(document_id)
        if not self.document or self.document.status not in ELIGIBLE_STATUSES:
            raise ValueError("Diese Rechnung kann nicht gemahnt werden.")
        self.customer = context.customers.get(self.document.customer_id)
        if not self.customer:
            raise ValueError("Der Kunde wurde nicht gefunden.")
        self.setWindowTitle("Mahnung erstellen")
        self.resize(680, 650)
        self._prepared = None
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"Rechnung {self.document.number} | {self.customer.display_name}"))
        form = QFormLayout()
        self.stage = QComboBox()
        self.stage.addItems(STAGES)
        history = self.service.history(document_id)
        self.stage.setCurrentIndex(min(max((r["stage"] for r in history), default=-1) + 1, len(STAGES) - 1))
        self.letter_date = QDateEdit(QDate.currentDate())
        self.letter_date.setCalendarPopup(True)
        self.due_date = QDateEdit(QDate.currentDate().addDays(14))
        self.due_date.setCalendarPopup(True)
        needs_balance_check = self.document.status == "Teilbezahlt" or bool(context.documents.payments_for_document(document_id))
        self.amount = QLineEdit("" if needs_balance_check else str(self.document.total_incl_vat))
        self.amount.setToolTip("Prüfen Sie den aktuell offenen Betrag. Bei Teilzahlungen muss er von Ihnen eingegeben und bestätigt werden.")
        self.amount.setAccessibleName("Offener Betrag in Schweizer Franken")
        self.balance_confirmed = QCheckBox("Ich habe den offenen Betrag geprüft.")
        self.balance_confirmed.setToolTip("Bestätigt, dass Sie den offenen Betrag unter Berücksichtigung bereits geleisteter Zahlungen geprüft haben.")
        self.balance_confirmed.setVisible(needs_balance_check)
        form.addRow("Mahnstufe", self.stage)
        form.addRow("Mahndatum", self.letter_date)
        form.addRow("Zahlbar bis", self.due_date)
        form.addRow("Offener Betrag CHF", self.amount)
        form.addRow("", self.balance_confirmed)
        layout.addLayout(form)
        layout.addWidget(QLabel("Mahntext"))
        self.text = QPlainTextEdit()
        self.text.setPlainText(self._default_text(self.stage.currentIndex()))
        self._previous_stage = self.stage.currentIndex()
        self.stage.currentIndexChanged.connect(self._stage_changed)
        layout.addWidget(self.text, 1)
        actions = QHBoxLayout()
        for title, action in [("Druckvorschau", self.preview), ("PDF exportieren", self.export), ("Drucken", self.print_letter)]:
            button = QPushButton(title)
            button.setToolTip("Erstellt das Schreiben, erfasst aber keinen Versand.")
            button.clicked.connect(action)
            actions.addWidget(button)
        layout.addLayout(actions)
        confirmation = QHBoxLayout()
        confirmation.addStretch()
        record_button = QPushButton("Als versendet erfassen")
        record_button.setToolTip("Bestätigen Sie nach dem tatsächlichen Versand den Versand und speichern Sie das Schreiben in der Mahnhistorie. Es wird nicht automatisch versendet.")
        record_button.clicked.connect(self.record)
        confirmation.addWidget(record_button)
        close_button = QPushButton("Schliessen")
        close_button.clicked.connect(self.reject)
        confirmation.addWidget(close_button)
        layout.addLayout(confirmation)

    def _default_text(self, stage: int) -> str:
        return self.context.settings.get(f"reminder_text_{stage}", DEFAULT_TEXTS[stage])

    def _stage_changed(self, stage: int) -> None:
        if self.text.toPlainText() == self._default_text(self._previous_stage):
            self.text.setPlainText(self._default_text(stage))
        self._previous_stage = stage

    def _draft(self) -> ReminderDraft:
        return ReminderDraft(self.document_id, self.stage.currentIndex(), self.letter_date.date().toPython(),
            self.due_date.date().toPython(), parse_decimal(self.amount.text()), self.text.toPlainText(), self.balance_confirmed.isChecked())

    def _render(self) -> bytes:
        document = self.context.documents.get(self.document_id)
        if not document:
            raise ValueError("Die Rechnung wurde nicht gefunden.")
        draft = self._draft()
        customer = self.context.customers.get(document.customer_id)
        settings = self.context.settings.get_all()
        pdf = self.service.create_pdf(draft, document, customer, settings)
        self._prepared = (draft, pdf, document, customer, settings)
        return pdf

    def _run(self, action) -> None:
        try:
            action()
        except ValueError as exc:
            show_error(self, str(exc))
        except Exception:
            logging.exception("Mahnschreiben konnte nicht verarbeitet werden.")
            show_error(self, "Das Mahnschreiben konnte nicht verarbeitet werden.")

    def _prepare_output(self, action) -> None:
        previous = self._prepared
        try:
            if not action(self._render()):
                self._prepared = previous
        except Exception:
            self._prepared = previous
            raise

    def preview(self) -> None:
        self._run(lambda: self._prepare_output(lambda pdf: _show_pdf(self, pdf, True)))

    def export(self) -> None:
        self._run(lambda: self._prepare_output(lambda pdf: _export_pdf(self, pdf, "Mahnung.pdf")))

    def print_letter(self) -> None:
        self._run(lambda: self._prepare_output(lambda pdf: _show_pdf(self, pdf, False)))

    def record(self) -> None:
        self._run(self._record)

    def _record(self) -> None:
        draft = self._draft()
        if not self._prepared or self._prepared[0] != draft:
            raise ValueError("Bitte erstellen Sie zuerst eine aktuelle Vorschau oder ein PDF.")
        current = self.context.documents.get(self.document_id)
        customer = self.context.customers.get(current.customer_id) if current else None
        if (current, customer, self.context.settings.get_all()) != self._prepared[2:]:
            raise ValueError("Rechnung, Kunde oder Einstellungen wurden geändert. Bitte erstellen Sie eine neue Vorschau.")
        dialog = QDialog(self)
        apply_window_icon(dialog)
        dialog.setWindowTitle("Versand erfassen")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Bitte bestätigen Sie, dass dieses Schreiben versendet wurde."))
        form = QFormLayout()
        sent_date = QDateEdit(QDate.currentDate())
        sent_date.setCalendarPopup(True)
        form.addRow("Versanddatum", sent_date)
        layout.addLayout(form)
        buttons = QHBoxLayout()
        save = QPushButton("Versand bestätigen")
        save.clicked.connect(dialog.accept)
        cancel = QPushButton("Abbrechen")
        cancel.clicked.connect(dialog.reject)
        buttons.addWidget(save)
        buttons.addWidget(cancel)
        layout.addLayout(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.service.record(draft, sent_date.date().toPython(), self._prepared[1], self._prepared[2], self._prepared[3])
        show_info(self, "Der Versand wurde in der Mahnhistorie erfasst.")
        self.accept()


class RemindersPage(QWidget):
    open_document_requested = Signal(int)
    status_message = Signal(str)

    def __init__(self, context: AppContext) -> None:
        super().__init__()
        self.context = context
        self.service = ReminderService(context.database)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 24)
        layout.addWidget(make_page_title("Mahnwesen", "Offene Rechnungen und Mahnhistorie"))
        controls = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Rechnung oder Kunde suchen")
        self.search.setAccessibleName("Rechnung oder Kunde suchen")
        self.search.textChanged.connect(self.refresh)
        controls.addWidget(self.search, 1)
        self.filter = QComboBox()
        self.filter.addItems(["Alle offenen Rechnungen", "Überfällig", "Ohne Fälligkeitsdatum"])
        self.filter.setAccessibleName("Mahnwesen filtern")
        self.filter.currentIndexChanged.connect(self.refresh)
        controls.addWidget(self.filter)
        self.selection_buttons = []
        for title, action in [("Rechnung öffnen", self.open_document), ("Mahnung erstellen", self.create_reminder), ("Mahnhistorie", self.history)]:
            button = QPushButton(title)
            button.clicked.connect(action)
            controls.addWidget(button)
            self.selection_buttons.append(button)
        layout.addLayout(controls)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["Rechnung", "Kunde", "Fällig", "Rechnungstotal", "Tage überfällig", "Status", "Letzte Mahnung"])
        configure_table(self.table, stretch_columns=(1,), adjustable=True)
        self.table.setToolTip("Doppelklick oder Enter öffnet die Rechnung.")
        self.table.setAccessibleName("Offene Rechnungen im Mahnwesen")
        self.table.horizontalHeaderItem(3).setToolTip("Gesamtbetrag der Rechnung inklusive MwSt. Bereits geleistete Zahlungen sind hier nicht abgezogen.")
        self.table.horizontalHeaderItem(4).setToolTip("Anzahl Tage seit dem Fälligkeitsdatum. Noch nicht fällige Rechnungen zeigen 0; ohne Fälligkeitsdatum wird kein Wert angezeigt.")
        self.table.doubleClicked.connect(self.open_document)
        self.table.itemSelectionChanged.connect(self._update_selection_actions)
        install_enter_to_open(self.table, self.open_document)
        layout.addWidget(self.table, 1)
        self._update_selection_actions()

    def _update_selection_actions(self) -> None:
        enabled = selected_row_id(self.table) is not None
        for button in self.selection_buttons:
            button.setEnabled(enabled)

    def refresh(self) -> None:
        selected = selected_row_id(self.table)
        rows = []
        for doc, customer in self.context.documents.list(document_type=DOCUMENT_TYPE_INVOICE, search=self.search.text()):
            if doc.status not in ELIGIBLE_STATUSES:
                continue
            overdue = bool(doc.due_date and doc.due_date < date.today())
            if self.filter.currentIndex() == 1 and not overdue:
                continue
            if self.filter.currentIndex() == 2 and doc.due_date:
                continue
            rows.append((doc, customer))
        self.table.setRowCount(0)
        self.table.setRowCount(len(rows))
        for row, (doc, customer) in enumerate(rows):
            history = self.service.history(doc.id)
            days = max(0, (date.today() - doc.due_date).days) if doc.due_date else None
            values = [doc.number, customer, doc.due_date.strftime("%d.%m.%Y") if doc.due_date else "Nicht hinterlegt",
                format_chf(doc.total_incl_vat),
                str(days) if days is not None else "-", doc.status, STAGES[history[0]["stage"]] if history else "-"]
            for col, value in enumerate(values):
                self.table.setItem(row, col, readonly_item(value))
            set_row_id(self.table, row, doc.id)
            if doc.id == selected:
                self.table.selectRow(row)
        self.table.resizeColumnsToContents()
        self._update_selection_actions()

    def _selected(self) -> int | None:
        value = selected_row_id(self.table)
        if not value:
            show_info(self, "Bitte wählen Sie zuerst eine Rechnung aus.")
        return value

    def open_document(self) -> None:
        value = self._selected()
        if value:
            self.open_document_requested.emit(value)

    def create_reminder(self) -> None:
        value = self._selected()
        if value:
            try:
                ReminderDialog(self.context, value, self).exec()
                self.refresh()
            except ValueError as exc:
                show_error(self, str(exc))
            except Exception:
                logging.exception("Mahnung konnte nicht geöffnet werden.")
                show_error(self, "Die Mahnung konnte nicht geöffnet werden.")

    def history(self) -> None:
        value = self._selected()
        if value:
            ReminderHistoryDialog(self.context, value, self).exec()
