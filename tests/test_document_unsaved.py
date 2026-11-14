import os
from datetime import timedelta
from decimal import Decimal

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox, QPlainTextEdit

from app.models.database import Database
from app.models.entities import DocumentPosition
from app.ui.document_editor import DESCRIPTION_COLUMN, NOTES_COLUMN, QUANTITY_COLUMN, DocumentEditorDialog
from app.ui.widgets import AppContext

REAL_ASK_UNSAVED_CHANGES = DocumentEditorDialog._ask_unsaved_changes


@pytest.fixture
def context(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    database = Database(tmp_path / "test.sqlite3")
    database.initialize(seed_demo=True)
    monkeypatch.setattr("app.ui.document_editor.show_info", lambda *args: None)
    monkeypatch.setattr("app.ui.document_editor.show_error", lambda *args: None)
    monkeypatch.setattr(DocumentEditorDialog, "_ask_unsaved_changes", lambda self: "discard")
    yield AppContext.create(database)


def open_existing(context, document_type):
    document = context.documents.list(document_type=document_type)[0][0]
    dialog = DocumentEditorDialog(context, document_id=document.id)
    dialog.show()
    QApplication.processEvents()
    return document, dialog


@pytest.mark.parametrize("document_type", ["invoice", "offer"])
def test_save_state_tracks_edits_reverts_and_ignores_recalculation(context, document_type):
    document, dialog = open_existing(context, document_type)
    assert dialog.save_state_label.text() == "Gespeichert"
    dialog.table.selectRow(0)
    dialog.recalculate()
    assert dialog.save_state_label.text() == "Gespeichert"
    for edit in (dialog.number_edit, dialog.your_reference_edit, dialog.our_reference_edit, dialog.project_edit):
        old = edit.text()
        edit.setText(old + " Änderung")
        assert dialog.save_state_label.text() == "Ungespeicherte Änderungen"
        edit.setText(old)
        assert dialog.save_state_label.text() == "Gespeichert"
    for edit in (dialog.intro_edit, dialog.closing_payment_edit):
        old = edit.toPlainText()
        edit.setPlainText(old + " Änderung")
        assert dialog._has_unsaved_changes()
        edit.setPlainText(old)
        assert not dialog._has_unsaved_changes()
    original_date = dialog.date_edit.date()
    dialog.date_edit.setDate(original_date.addDays(1))
    assert dialog._has_unsaved_changes()
    dialog.date_edit.setDate(original_date)
    assert not dialog._has_unsaved_changes()
    if document_type == "invoice":
        old_due = dialog.due_date_edit.date()
        dialog.due_date_edit.setDate(old_due.addDays(1))
        assert dialog._has_unsaved_changes()
        dialog.due_date_edit.setDate(old_due)
        assert not dialog._has_unsaved_changes()
    for combo in (dialog.customer_combo, dialog.status_combo):
        old = combo.currentIndex()
        combo.setCurrentIndex((old + 1) % combo.count())
        assert dialog._has_unsaved_changes()
        combo.setCurrentIndex(old)
        assert not dialog._has_unsaved_changes()
    item = dialog.table.item(0, QUANTITY_COLUMN)
    old = item.text()
    item.setText("ungültig")
    assert dialog._has_unsaved_changes()
    item.setText(old)
    assert not dialog._has_unsaved_changes()
    dialog.add_empty_row()
    assert dialog._has_unsaved_changes()
    dialog.table.removeRow(dialog.table.rowCount() - 1)
    assert not dialog._has_unsaved_changes()
    dialog.close()


@pytest.mark.parametrize("close_action", ["button", "window", "escape"])
def test_close_cancel_and_discard_leave_database_unchanged(context, monkeypatch, close_action):
    document, dialog = open_existing(context, "invoice")
    original = document.project
    dialog.project_edit.setText("Nicht gespeichert")
    calls = []
    monkeypatch.setattr(dialog, "_ask_unsaved_changes", lambda: calls.append("ask") or "cancel")
    if close_action == "button":
        dialog.reject()
    elif close_action == "window":
        dialog.close()
    else:
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
    QApplication.processEvents()
    assert calls == ["ask"] and dialog.isVisible()
    assert context.documents.get(document.id).project == original
    monkeypatch.setattr(dialog, "_ask_unsaved_changes", lambda: "discard")
    dialog.close()
    assert not dialog.isVisible()
    assert context.documents.get(document.id).project == original


def test_close_save_validates_and_keeps_edits_on_failure(context, monkeypatch):
    document, dialog = open_existing(context, "invoice")
    errors = []
    monkeypatch.setattr("app.ui.document_editor.show_error", lambda parent, message, *args: errors.append(message))
    monkeypatch.setattr(dialog, "_ask_unsaved_changes", lambda: "save")
    item = dialog.table.item(0, QUANTITY_COLUMN)
    original = item.text()
    item.setText("nicht gültig")
    dialog.project_edit.setText("Gespeichertes Projekt")
    assert not dialog.close()
    assert dialog.isVisible() and errors and dialog._has_unsaved_changes()
    assert context.documents.get(document.id).project != "Gespeichertes Projekt"
    item.setText(original)
    assert dialog.close()
    assert context.documents.get(document.id).project == "Gespeichertes Projekt"


@pytest.mark.parametrize("label,expected", [("Speichern", "save"), ("Nicht speichern", "discard"), ("Abbrechen", "cancel")])
def test_real_close_confirmation_buttons(context, label, expected):
    document, dialog = open_existing(context, "invoice")

    def click_choice():
        box = QApplication.activeModalWidget()
        assert isinstance(box, QMessageBox)
        next(item for item in box.buttons() if item.text() == label).click()

    QTimer.singleShot(0, click_choice)
    assert REAL_ASK_UNSAVED_CHANGES(dialog) == expected
    dialog.close()


def test_database_save_failure_keeps_dialog_and_dirty_state(context, monkeypatch):
    document, dialog = open_existing(context, "invoice")
    original = document.project
    dialog.project_edit.setText("Nicht gespeichert")
    monkeypatch.setattr(dialog, "_ask_unsaved_changes", lambda: "save")

    def fail_save(*args):
        raise OSError("Datenträger nicht verfügbar")

    monkeypatch.setattr(context.document_service, "save_document", fail_save)
    assert not dialog.close()
    assert dialog.isVisible() and dialog._has_unsaved_changes()
    assert context.documents.get(document.id).project == original
    monkeypatch.setattr(dialog, "_ask_unsaved_changes", lambda: "discard")
    dialog.close()


@pytest.mark.parametrize("column,text", [(DESCRIPTION_COLUMN, "Erste Zeile\nZweite Zeile"), (NOTES_COLUMN, "Interne Bemerkung")])
def test_uncommitted_multiline_cell_is_tracked_and_saved_on_close(context, monkeypatch, column, text):
    document, dialog = open_existing(context, "offer")
    monkeypatch.setattr(dialog, "_ask_unsaved_changes", lambda: "save")
    dialog.table.setCurrentCell(0, column)
    dialog.table.editItem(dialog.table.item(0, column))
    QApplication.processEvents()
    editor = next(item for item in dialog.table.findChildren(QPlainTextEdit) if item.isVisible())
    editor.setPlainText(text)
    assert dialog.save_state_label.text() == "Ungespeicherte Änderungen"
    assert dialog.close()
    saved = context.documents.get_positions(document.id)[0]
    assert (saved.description if column == DESCRIPTION_COLUMN else saved.notes) == text


def test_escape_in_multiline_editor_cancels_cell_not_document(context):
    document, dialog = open_existing(context, "invoice")
    original = dialog.table.item(0, DESCRIPTION_COLUMN).text()
    dialog.table.setCurrentCell(0, DESCRIPTION_COLUMN)
    dialog.table.editItem(dialog.table.item(0, DESCRIPTION_COLUMN))
    QApplication.processEvents()
    editor = next(item for item in dialog.table.findChildren(QPlainTextEdit) if item.isVisible())
    editor.setPlainText("Verworfen")
    assert dialog._has_unsaved_changes()
    QTest.keyClick(editor, Qt.Key.Key_Escape)
    QApplication.processEvents()
    assert dialog.isVisible()
    assert dialog.table.item(0, DESCRIPTION_COLUMN).text() == original
    assert not dialog._has_unsaved_changes()
    dialog.close()


def test_uncommitted_numeric_cell_is_tracked_and_saved(context, monkeypatch):
    document, dialog = open_existing(context, "invoice")
    monkeypatch.setattr(dialog, "_ask_unsaved_changes", lambda: "save")
    dialog.table.setCurrentCell(0, QUANTITY_COLUMN)
    dialog.table.editItem(dialog.table.item(0, QUANTITY_COLUMN))
    QApplication.processEvents()
    editor = next(item for item in dialog.table.findChildren(QLineEdit) if item.isVisible())
    editor.setText("3.5")
    assert dialog._has_unsaved_changes()
    assert dialog.close()
    assert context.documents.get_positions(document.id)[0].quantity == Decimal("3.5")


def test_reloading_standard_texts_updates_dirty_state(context, monkeypatch):
    document, dialog = open_existing(context, "offer")
    old = dialog.intro_edit.toPlainText()
    monkeypatch.setattr("app.ui.document_editor.confirm", lambda *args: True)
    monkeypatch.setattr(context.template_service, "document_defaults", lambda *args: ("Neue Einleitung", "", "Neuer Schluss"))
    dialog.reload_standard_texts()
    assert dialog._has_unsaved_changes()
    dialog.intro_edit.setPlainText(old)
    assert dialog._has_unsaved_changes()
    dialog.close()


def test_row_order_duplication_and_sections_update_save_state(context, monkeypatch):
    document, dialog = open_existing(context, "invoice")
    assert dialog.table.rowCount() > 1
    dialog.reorder_row(0, 2)
    assert dialog._has_unsaved_changes()
    dialog.reorder_row(1, 0)
    assert not dialog._has_unsaved_changes()
    dialog.table.selectRow(0)
    dialog.duplicate_row()
    assert dialog._has_unsaved_changes()
    monkeypatch.setattr("app.ui.document_editor.confirm", lambda *args: True)
    dialog.table.selectRow(1)
    dialog.delete_row()
    assert not dialog._has_unsaved_changes()
    dialog.table.selectRow(0)
    dialog.add_heading_row()
    QApplication.processEvents()
    editor = next(item for item in dialog.table.findChildren(QPlainTextEdit) if item.isVisible())
    editor.setPlainText("Abschnitt")
    dialog._commit_active_position_editor()
    assert dialog._has_unsaved_changes()
    dialog.table.selectRow(1)
    dialog.delete_row()
    assert not dialog._has_unsaved_changes()
    dialog.close()


def test_new_and_prefilled_documents_have_correct_close_state(context, monkeypatch):
    blank = DocumentEditorDialog(context, document_type="invoice")
    assert blank.save_state_label.text() == "Neuer Entwurf"
    monkeypatch.setattr(blank, "_ask_unsaved_changes", lambda: pytest.fail("Unchanged blank draft should not prompt"))
    assert blank.close()
    prefilled = DocumentEditorDialog(context, document=context.document_service.new_document("offer"),
                                    positions=[DocumentPosition(description="Arbeit", unit_price=Decimal("10"))])
    assert prefilled.save_state_label.text() == "Ungespeicherte Änderungen"
    seen = []
    monkeypatch.setattr(prefilled, "_ask_unsaved_changes", lambda: seen.append(True) or "cancel")
    assert not prefilled.close()
    assert seen == [True]
    monkeypatch.setattr(prefilled, "_ask_unsaved_changes", lambda: "discard")
    prefilled.close()


def test_cancelled_export_and_preview_still_mark_successful_save_clean(context, monkeypatch):
    document, dialog = open_existing(context, "invoice")
    dialog.project_edit.setText("PDF-Projekt")
    monkeypatch.setattr("app.ui.document_editor.ask_pdf_output_path", lambda *args: None)
    dialog.export_pdf()
    assert dialog.save_state_label.text() == "Gespeichert"
    assert context.documents.get(document.id).project == "PDF-Projekt"
    dialog.project_edit.setText("Vorschau-Projekt")
    monkeypatch.setattr("app.ui.document_editor.preview_pdf_bundle", lambda *args: None)
    dialog.preview_print()
    assert dialog.save_state_label.text() == "Gespeichert"
    assert context.documents.get(document.id).project == "Vorschau-Projekt"
    dialog.project_edit.setText("Druck-Projekt")
    monkeypatch.setattr("app.ui.document_editor.print_pdf_bundle", lambda *args: False)
    dialog.print_document()
    assert dialog.save_state_label.text() == "Gespeichert"
    assert context.documents.get(document.id).project == "Druck-Projekt"
    dialog.close()


def test_running_export_blocks_close_and_does_not_hide_later_edits(context, monkeypatch, tmp_path):
    class FakeExportThread(QObject):
        exported = Signal(str)
        failed = Signal(str)

        def __init__(self, *args):
            super().__init__()
            self.running = False

        def start(self):
            self.running = True

        def isRunning(self):
            return self.running

    document, dialog = open_existing(context, "invoice")
    monkeypatch.setattr("app.ui.document_editor.ask_pdf_output_path", lambda *args: tmp_path / "test.pdf")
    monkeypatch.setattr("app.ui.document_editor.PdfExportThread", FakeExportThread)
    monkeypatch.setattr("app.ui.document_editor.show_pdf_saved_actions", lambda *args: None)
    messages = []
    monkeypatch.setattr("app.ui.document_editor.show_info", lambda parent, text, *args: messages.append(text))
    dialog.export_pdf()
    assert dialog.pdf_thread.isRunning()
    dialog.project_edit.setText("Spätere Änderung")
    assert not dialog.close()
    assert dialog.isVisible() and "noch erstellt" in messages[0]
    dialog.pdf_thread.running = False
    dialog.pdf_thread.exported.emit(str(tmp_path / "test.pdf"))
    assert dialog.save_state_label.text() == "Ungespeicherte Änderungen"
    assert context.documents.get(document.id).project != "Spätere Änderung"
    dialog.close()
