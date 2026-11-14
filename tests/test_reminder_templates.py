import os
import tempfile
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QApplication

from app.models.database import Database
from app.models.entities import Customer, Document
from app.models.repositories import CustomerRepository, DocumentRepository, SettingsRepository
from app.services.reminder_service import ReminderDraft, ReminderService, STAGES
from app.services.reminder_template import (REMINDER_TEMPLATE_KEY, default_reminder_template,
    load_reminder_template, render_reminder_overlay, save_reminder_template)
from app.services.template_service import TemplateService


def pdf_text(path: Path, content: bytes) -> tuple[str, int]:
    QApplication.instance() or QApplication([])
    path.write_bytes(content)
    document = QPdfDocument()
    assert document.load(str(path)) == QPdfDocument.Error.None_
    count = document.pageCount()
    text = "\n".join(document.getAllText(i).text() for i in range(count))
    document.close()
    del document
    return text, count


def test_reminder_template_is_independent_and_round_trips():
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        db = Database(Path(folder) / "test.db")
        db.initialize(seed_demo=True)
        settings = SettingsRepository(db)
        service = TemplateService(settings)
        invoice = service.templates()["invoice"]
        original = deepcopy(invoice)
        template = default_reminder_template(invoice)
        assert template["background_pdf_path"] == invoice["background_pdf_path"]
        assert not any(item.get("field_binding") == "positions_table" for item in template["items"])
        template["items"][0]["x_mm"] = 42
        save_reminder_template(settings, template)
        assert load_reminder_template(settings, invoice)["items"][0]["x_mm"] == 42
        assert service.templates()["invoice"] == original


def test_reminder_stages_long_text_and_historical_pdf():
    app = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        db = Database(Path(folder) / "test.db")
        db.initialize(seed_demo=False)
        customers, documents, settings = CustomerRepository(db), DocumentRepository(db), SettingsRepository(db)
        customer = Customer(company_name="Muster AG", street="Weg 1", city="Musterstadt")
        customer.id = customers.save(customer)
        document = Document(number="R-123", customer_id=customer.id, status="Offen", total_incl_vat=Decimal("100.00"))
        document.id = documents.save(document, [])
        template = default_reminder_template(TemplateService(settings).templates()["invoice"])
        save_reminder_template(settings, template)
        service = ReminderService(db)
        for stage in range(3):
            text = "Besonderer Mahntext " + str(stage)
            draft = ReminderDraft(document.id, stage, date.today(), date.today() + timedelta(days=14), Decimal("100"), text)
            content = service.create_pdf(draft, document, customer, settings.get_all())
            extracted, count = pdf_text(Path(folder) / f"stage{stage}.pdf", content)
            assert count == 1
            assert STAGES[stage] in extracted and text in extracted and "R-123" in extracted
        long_text = "\n\n".join(f"Abschnitt {i}: " + ("Bitte überprüfen Sie die Rechnung. " * 8) for i in range(45))
        draft = ReminderDraft(document.id, 0, date.today(), date.today() + timedelta(days=14), Decimal("100"), long_text)
        content = service.create_pdf(draft, document, customer, settings.get_all())
        extracted, count = pdf_text(Path(folder) / "long.pdf", content)
        assert count > 1 and "Abschnitt 44" in extracted
        reminder_id = service.record(draft, date.today(), content, document, customer)
        template["items"][0]["x_mm"] = 10
        save_reminder_template(settings, template)
        assert service.pdf_for_history(reminder_id) == content
        assert settings.get(REMINDER_TEMPLATE_KEY)


def test_small_fields_and_missing_images_are_reported():
    customer = Customer(company_name="Muster AG")
    document = Document(id=1, number="R-123", status="Offen", total_incl_vat=Decimal("100.00"))
    draft = ReminderDraft(1, 0, date.today(), date.today(), Decimal("100"), "Mahntext")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        db = Database(Path(folder) / "test.db")
        db.initialize(seed_demo=False)
        template = default_reminder_template(TemplateService(SettingsRepository(db)).templates()["invoice"])
        field = next(item for item in template["items"] if item.get("field_binding") == "outstanding_amount")
        field["height_mm"] = 3
        field["font_size"] = 48
        with pytest.raises(ValueError, match="zu klein"):
            render_reminder_overlay(template, draft, document, customer, {})
        field["height_mm"] = 8
        field["font_size"] = 9
        template["items"].append({"id": "missing", "label": "Logo", "type": "image", "image_path": str(Path(folder) / "missing.png"), "x_mm": 10, "y_mm": 10, "width_mm": 10, "height_mm": 10, "visible": True})
        with pytest.raises(ValueError, match="nicht gefunden"):
            render_reminder_overlay(template, draft, document, customer, {})


def test_reminder_editor_saves_independently():
    from app.ui.template_dialogs import PdfTemplateDialog
    app = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        db = Database(Path(folder) / "test.db")
        db.initialize(seed_demo=True)
        settings = SettingsRepository(db)
        template_service = TemplateService(settings)
        before = settings.get("pdf_templates_json", "")
        dialog = PdfTemplateDialog(template_service, settings.get_all())
        assert dialog.tabs.count() == 3
        editor = dialog.reminder_visual_editor
        assert editor.current_key() == "reminder"
        item = next(item for item in editor.current_template()["items"] if item.get("field_binding") == "document_number")
        item["x_mm"] = 34
        editor.dirty = True
        assert dialog._save_reminder_template(show_message=False)
        assert settings.get("pdf_templates_json", "") == before
        saved = load_reminder_template(settings, template_service.templates()["invoice"])
        assert next(i for i in saved["items"] if i.get("field_binding") == "document_number")["x_mm"] == 34
        dialog.close()
