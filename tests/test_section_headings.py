import os
import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QApplication, QPlainTextEdit

from app.models.database import Database
from app.models.entities import DocumentPosition
from app.services.calculation_service import CalculationService
from app.services.pdf_service import PdfBundle, PdfService
from app.services.template_service import PDF_TEMPLATES_KEY, default_templates, ensure_overlay_items
from app.ui.document_editor import DESCRIPTION_COLUMN, QUANTITY_COLUMN, DocumentEditorDialog
from app.ui.widgets import AppContext


def test_migration_backs_up_existing_database_and_is_repeatable(tmp_path):
    path = tmp_path / "old.sqlite3"
    database = Database(path)
    database.initialize(seed_demo=True)
    with database.connect() as connection:
        connection.execute("ALTER TABLE document_positions DROP COLUMN position_type")
        connection.execute("PRAGMA user_version = 2")
        before = [tuple(row) for row in connection.execute("SELECT * FROM document_positions ORDER BY id")]
        customers = [tuple(row) for row in connection.execute("SELECT * FROM customers ORDER BY id")]
    database.initialize(seed_demo=False)
    backups = list(tmp_path.glob("old_vor_abschnitte_*.sqlite3"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as backup:
        assert backup.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert backup.execute("SELECT * FROM document_positions ORDER BY id").fetchall() == before
    with database.connect() as connection:
        after = [tuple(row) for row in connection.execute("SELECT * FROM document_positions ORDER BY id")]
        assert [row[:-1] for row in after] == before
        assert all(row[-1] == "position" for row in after)
        assert [tuple(row) for row in connection.execute("SELECT * FROM customers ORDER BY id")] == customers
    database.initialize(seed_demo=False)
    assert len(list(tmp_path.glob("old_vor_abschnitte_*.sqlite3"))) == 1


def test_heading_does_not_affect_totals_or_vat_groups():
    positions = [
        DocumentPosition(description="Abschnitt", position_type="heading", quantity=Decimal("50"), unit_price=Decimal("100"), vat_rate=Decimal("2.6")),
        DocumentPosition(description="Arbeit", quantity=Decimal("2"), unit_price=Decimal("72"), vat_rate=Decimal("8.1")),
    ]
    totals = CalculationService().calculate_document(positions)
    assert positions[0].line_total_excl_vat == 0
    assert totals.subtotal_excl_vat == Decimal("144.00")
    assert totals.vat_total == Decimal("11.66")
    assert [group.rate for group in totals.vat_groups] == [Decimal("8.1")]


def test_failed_backup_leaves_database_unmigrated(tmp_path, monkeypatch):
    path = tmp_path / "old.sqlite3"
    database = Database(path)
    database.initialize(seed_demo=True)
    with database.connect() as connection:
        connection.execute("ALTER TABLE document_positions DROP COLUMN position_type")
        connection.execute("PRAGMA user_version = 2")
        before = [tuple(row) for row in connection.execute("SELECT * FROM document_positions ORDER BY id")]

    def fail_backup(*args):
        raise OSError("Datensicherung fehlgeschlagen")

    monkeypatch.setattr(database, "_backup_before_migration", fail_backup)
    with pytest.raises(OSError):
        database.initialize(seed_demo=False)
    with database.connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 2
        assert "position_type" not in {row["name"] for row in connection.execute("PRAGMA table_info(document_positions)")}
        assert [tuple(row) for row in connection.execute("SELECT * FROM document_positions ORDER BY id")] == before


@pytest.mark.parametrize("document_type", ["invoice", "offer"])
def test_heading_editor_save_reopen_duplicate_and_pdf(tmp_path, document_type, monkeypatch):
    app = QApplication.instance() or QApplication([])
    db = Database(tmp_path / "test.sqlite3")
    db.initialize(seed_demo=True)
    context = AppContext.create(db)
    document = context.documents.list(document_type=document_type)[0][0]
    dialog = DocumentEditorDialog(context, document_id=document.id)
    dialog.show()
    app.processEvents()
    original_total = dialog.document.total_incl_vat
    dialog.table.selectRow(0)
    dialog.add_heading_row()
    app.processEvents()
    editor = next(widget for widget in dialog.table.findChildren(QPlainTextEdit) if widget.isVisible())
    editor.setPlainText("Innenausbau\nUntergeschoss")
    dialog.project_edit.setFocus()
    app.processEvents()
    assert dialog.table.item(1, DESCRIPTION_COLUMN).text() == "Innenausbau\nUntergeschoss"
    assert not dialog.table.item(1, QUANTITY_COLUMN).flags() & Qt.ItemFlag.ItemIsEditable
    assert dialog.document.total_incl_vat == original_total
    dialog.table.selectRow(1)
    dialog.duplicate_row()
    positions = dialog._collect_positions()
    assert [position.position_type for position in positions[1:3]] == ["heading", "heading"]
    monkeypatch.setattr("app.ui.document_editor.confirm", lambda *args: True)
    dialog.table.selectRow(2)
    dialog.delete_row()
    assert sum(position.position_type == "heading" for position in dialog._collect_positions()) == 1
    dialog.table.selectRow(1)
    dialog.duplicate_row()
    dialog.reorder_row(2, 0)
    assert dialog._save_document(show_message=False)
    reopened = DocumentEditorDialog(context, document_id=document.id)
    assert reopened._collect_positions()[0].position_type == "heading"
    assert reopened._collect_positions()[0].description == "Innenausbau\nUntergeschoss"
    duplicate, copied = context.document_service.duplicate_document(document.id)
    assert copied[0].position_type == "heading"
    if document_type == "offer":
        invoice, copied = context.document_service.convert_offer_to_invoice(document.id)
        assert copied[0].position_type == "heading"
    bundle = context.make_pdf_bundle(document.id)
    for overlay in (False, True):
        import json
        templates = default_templates()
        template = templates[document_type]
        ensure_overlay_items(template, document_type)
        template["mode"] = "pdf_background_overlay" if overlay else "legacy"
        bundle.settings[PDF_TEMPLATES_KEY] = json.dumps(templates)
        path = tmp_path / f"{document_type}-{overlay}.pdf"
        context.pdf_service.create_pdf(bundle, path)
        pdf = QPdfDocument()
        assert pdf.load(str(path)) == QPdfDocument.Error.None_
        text = " ".join(pdf.getAllText(i).text() for i in range(pdf.pageCount()))
        assert "Innenausbau" in text and "Untergeschoss" in text
        pdf.close()
    reopened.close()
    dialog.close()


@pytest.mark.parametrize("document_type", ["invoice", "offer"])
@pytest.mark.parametrize("overlay", [False, True])
def test_multipage_pdf_keeps_heading_and_next_position_together(tmp_path, document_type, overlay):
    import json
    from app.models.entities import Customer, Document

    app = QApplication.instance() or QApplication([])
    positions = [DocumentPosition(description=f"Arbeit {i}", unit_price=Decimal("72")) for i in range(60)]
    positions.insert(20, DocumentPosition(description="BESONDERER ABSCHNITT", position_type="heading"))
    totals = CalculationService().calculate_document(positions)
    templates = default_templates()
    template = templates[document_type]
    ensure_overlay_items(template, document_type)
    template["mode"] = "pdf_background_overlay" if overlay else "legacy"
    bundle = PdfBundle(Document(type=document_type, number="TEST", subtotal_excl_vat=totals.subtotal_excl_vat,
                                vat_total=totals.vat_total, total_incl_vat=totals.total_incl_vat),
                       positions, Customer(company_name="Test"), {PDF_TEMPLATES_KEY: json.dumps(templates)}, totals.vat_groups)
    path = tmp_path / "long.pdf"
    PdfService().create_pdf(bundle, path)
    pdf = QPdfDocument()
    assert pdf.load(str(path)) == QPdfDocument.Error.None_
    assert pdf.pageCount() > 1
    pages = [pdf.getAllText(i).text() for i in range(pdf.pageCount())]
    page = next(text for text in pages if "BESONDERER ABSCHNITT" in text)
    assert "Arbeit 20" in page
    pdf.close()
