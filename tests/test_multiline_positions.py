import os
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pytest
from PySide6.QtCore import Qt
from PySide6.QtPdf import QPdfDocument
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPlainTextEdit

from app.models.database import Database
from app.ui.document_editor import DESCRIPTION_COLUMN, NOTES_COLUMN, DocumentEditorDialog
from app.ui.widgets import AppContext


@pytest.mark.parametrize("document_type", ["invoice", "offer"])
def test_multiline_positions_can_be_edited_duplicated_and_reopened(document_type):
    app = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        db = Database(Path(folder) / "test.sqlite3")
        db.initialize(seed_demo=True)
        context = AppContext.create(db)
        document = context.documents.list(document_type=document_type)[0][0]
        dialog = DocumentEditorDialog(context, document_id=document.id)
        dialog.show()
        app.processEvents()
        original_total = dialog.document.total_incl_vat
        for column, text in [(DESCRIPTION_COLUMN, "Einbau\nZweite Zeile"), (NOTES_COLUMN, "Intern\nWeitere Angabe")]:
            dialog.table.setCurrentCell(0, column)
            dialog.table.editItem(dialog.table.item(0, column))
            app.processEvents()
            editor = next((widget for widget in dialog.table.findChildren(QPlainTextEdit) if widget.isVisible()), None)
            assert editor is not None
            editor.selectAll()
            QTest.keyClick(editor, Qt.Key.Key_Return)
            QTest.keyClick(editor, Qt.Key.Key_Return)
            QTest.keyClicks(editor, text.split("\n")[0])
            QTest.keyClick(editor, Qt.Key.Key_Return)
            QTest.keyClicks(editor, text.split("\n")[1])
            QTest.keyClick(editor, Qt.Key.Key_Return)
            QTest.keyClick(editor, Qt.Key.Key_Return)
            QTest.keyClick(editor, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
            app.processEvents()
            assert dialog.table.item(0, column).text() == text
        assert dialog.table.rowHeight(0) > 28
        assert dialog.document.total_incl_vat == original_total
        dialog.table.setCurrentCell(0, NOTES_COLUMN)
        dialog.table.editItem(dialog.table.item(0, NOTES_COLUMN))
        app.processEvents()
        editor = next(widget for widget in dialog.table.findChildren(QPlainTextEdit) if widget.isVisible())
        editor.setPlainText("\n\nIntern\nWeitere Angabe\nErgänzung\n\n")
        dialog.project_edit.setFocus()
        QTest.qWait(20)
        assert dialog.table.item(0, NOTES_COLUMN).text() == "Intern\nWeitere Angabe\nErgänzung"
        assert dialog._save_document(show_message=False)
        path = Path(folder) / "position.pdf"
        context.pdf_service.create_pdf(context.make_pdf_bundle(document.id), path)
        pdf = QPdfDocument()
        assert pdf.load(str(path)) == QPdfDocument.Error.None_
        extracted = "\n".join(pdf.getAllText(i).text() for i in range(pdf.pageCount()))
        assert "Einbau" in extracted and "Zweite Zeile" in extracted
        assert "Weitere Angabe" not in extracted
        pdf.close()
        del pdf
        dialog.table.selectRow(0)
        dialog.duplicate_row()
        positions = dialog._collect_positions()
        assert positions[0].description == positions[1].description == "Einbau\nZweite Zeile"
        assert positions[0].notes == positions[1].notes == "Intern\nWeitere Angabe\nErgänzung"
        assert dialog._save_document(show_message=False)
        dialog.close()
        reopened = DocumentEditorDialog(context, document_id=document.id)
        assert reopened.table.item(0, DESCRIPTION_COLUMN).text() == "Einbau\nZweite Zeile"
        assert reopened.table.item(0, NOTES_COLUMN).text() == "Intern\nWeitere Angabe\nErgänzung"
        reopened.close()
