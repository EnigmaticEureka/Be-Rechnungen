import os
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QApplication

from app.models.database import Database
from app.services.pdf_service import PdfService
from app.services.reminder_service import ReminderDraft, ReminderService
from app.services.reminder_template import default_reminder_template, save_reminder_template
from app.ui.customers_page import CustomersPage
from app.ui.table_utils import select_row_by_id
from app.ui.widgets import AppContext


@pytest.fixture
def context(tmp_path):
    app = QApplication.instance() or QApplication([])
    database = Database(tmp_path / "customers.sqlite3")
    database.initialize(seed_demo=True)
    yield AppContext.create(database)


def pdf_text(path: Path) -> str:
    pdf = QPdfDocument()
    assert pdf.load(str(path)) == QPdfDocument.Error.None_
    result = "\n".join(pdf.getAllText(i).text() for i in range(pdf.pageCount()))
    pdf.close()
    return result


def test_existing_database_unchanged_by_customer_page(context):
    with context.database.connect() as connection:
        schema = connection.execute("SELECT sql FROM sqlite_master ORDER BY name").fetchall()
        before = connection.execute("SELECT * FROM customers ORDER BY id").fetchall()
    page = CustomersPage(context)
    page.close()
    with context.database.connect() as connection:
        assert connection.execute("SELECT sql FROM sqlite_master ORDER BY name").fetchall() == schema
        assert connection.execute("SELECT * FROM customers ORDER BY id").fetchall() == before


@pytest.mark.parametrize("document_type", ["invoice", "offer"])
@pytest.mark.parametrize("overlay", [False, True])
def test_multiline_customer_roundtrip_and_pdf(context, tmp_path, document_type, overlay):
    page = CustomersPage(context)
    document = context.documents.list(document_type=document_type)[0][0]
    customer = context.customers.get(document.customer_id)
    assert select_row_by_id(page.table, customer.id)
    page.company_edit.setPlainText("\nMuster & Partner\nAbteilung <Holz>\n\nFrau Beispiel\n")
    page.save_customer()
    customer = context.customers.get(document.customer_id)
    assert customer.company_name == "Muster & Partner\nAbteilung <Holz>\n\nFrau Beispiel"
    page._load_selected_customer()
    assert page.company_edit.toPlainText() == customer.company_name
    assert "\n" not in page.table.item(page.table.currentRow(), 1).text()
    if overlay:
        template = context.template_service.template_for(document_type)
        context.template_service.save_template(document_type, template)
    bundle = context.make_pdf_bundle(document.id)
    path = tmp_path / f"{document_type}.pdf"
    context.pdf_service.create_pdf(bundle, path)
    text = pdf_text(path)
    assert text.index("Muster & Partner") < text.index("Abteilung <Holz>") < text.index("Frau Beispiel")
    page.close()


def test_small_overlay_address_is_rejected(context, tmp_path):
    document = context.documents.list(document_type="invoice")[0][0]
    customer = context.customers.get(document.customer_id)
    customer.company_name = "Erste Zeile\nZweite Zeile\nDritte Zeile\nVierte Zeile"
    context.customers.save(customer)
    template = context.template_service.template_for("invoice")
    address = next(item for item in template["items"] if item.get("field_binding") == "customer_address")
    address["height_mm"] = 4
    context.template_service.save_template("invoice", template)
    with pytest.raises(ValueError, match="Kundenadresse"):
        PdfService().create_pdf(context.make_pdf_bundle(document.id), tmp_path / "small.pdf")


@pytest.mark.parametrize("overlay", [False, True])
def test_multiline_reminder_and_saved_snapshot(context, tmp_path, overlay):
    document = context.documents.list(document_type="invoice")[0][0]
    customer = context.customers.get(document.customer_id)
    customer.company_name = "Muster & Partner\nAbteilung <Holz>\nFrau Beispiel"
    context.customers.save(customer)
    if overlay:
        template = default_reminder_template(context.template_service.templates()["invoice"])
        save_reminder_template(context.settings, template)
    service = ReminderService(context.database)
    draft = ReminderDraft(document.id, 0, date.today(), date.today() + timedelta(days=14), Decimal("100"), "Bitte bezahlen.")
    content = service.create_pdf(draft, document, customer, context.settings.get_all())
    path = tmp_path / "reminder.pdf"
    path.write_bytes(content)
    text = pdf_text(path)
    assert text.index("Muster & Partner") < text.index("Abteilung <Holz>") < text.index("Frau Beispiel")
    reminder_id = service.record(draft, date.today(), content, document, customer)
    customer.company_name = "Geänderter Name"
    context.customers.save(customer)
    assert service.pdf_for_history(reminder_id) == content
