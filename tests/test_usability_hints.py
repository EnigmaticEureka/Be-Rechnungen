import os
from datetime import date, timedelta
from decimal import Decimal

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QToolButton

from app.models.database import Database
from app.models.entities import Customer, Document
from app.services.reporting_service import ReportFilters
from app.ui.document_editor import DESCRIPTION_COLUMN, QUANTITY_COLUMN, DocumentEditorDialog
from app.ui.reminders_page import ReminderDialog, RemindersPage
from app.ui.reports_page import ReportsPage
from app.ui.settings_page import SettingsPage
from app.ui.template_dialogs import PdfTemplateDialog
from app.ui.widgets import AppContext


@pytest.fixture
def context(tmp_path):
    app = QApplication.instance() or QApplication([])
    database = Database(tmp_path / "ui.sqlite3")
    database.initialize(seed_demo=True)
    yield AppContext.create(database)


def button(widget, title):
    return next(item for item in widget.findChildren(QPushButton) if item.text() == title)


def test_reminder_selection_refresh_keyboard_and_tooltips(context):
    app = QApplication.instance()
    customer_id = context.customers.save(Customer(company_name="Testkunde"))
    document = Document(type="invoice", number="R-HINWEIS", customer_id=customer_id, status="Teilbezahlt",
                        due_date=date.today() - timedelta(days=3), total_incl_vat=Decimal("100"))
    document.id = context.documents.save(document, [])
    page = RemindersPage(context)
    page.show()
    page.refresh()
    app.processEvents()
    assert all(not item.isEnabled() for item in page.selection_buttons)
    assert "nicht abgezogen" in page.table.horizontalHeaderItem(3).toolTip()
    assert "Fälligkeitsdatum" in page.table.horizontalHeaderItem(4).toolTip()
    page.search.setText("R-HINWEIS")
    app.processEvents()
    page.table.selectRow(0)
    assert all(item.isEnabled() for item in page.selection_buttons)
    opened = []
    page.open_document_requested.connect(opened.append)
    QTest.keyClick(page.table, Qt.Key.Key_Return)
    assert opened == [document.id]
    page.refresh()
    assert all(item.isEnabled() for item in page.selection_buttons)
    assert page.table.currentRow() == 0
    page.search.setText("kein passender eintrag")
    app.processEvents()
    assert all(not item.isEnabled() for item in page.selection_buttons)
    page.search.setText("R-HINWEIS")
    app.processEvents()
    page.table.selectRow(0)
    rect = page.table.visualItemRect(page.table.item(0, 0))
    QTest.mouseClick(page.table.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
    QTest.mouseDClick(page.table.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
    app.processEvents()
    assert opened[-1] == document.id and len(opened) == 2
    dialog = ReminderDialog(context, document.id)
    assert "Teilzahlungen" in dialog.amount.toolTip()
    assert "nicht automatisch" in button(dialog, "Als versendet erfassen").toolTip()
    assert "keinen Versand" in button(dialog, "PDF exportieren").toolTip()
    dialog.close()
    page.close()


@pytest.mark.parametrize("document_type", ["invoice", "offer"])
def test_section_tooltips_survive_move_duplicate_and_reload(context, document_type):
    document = context.documents.list(document_type=document_type)[0][0]
    dialog = DocumentEditorDialog(context, document_id=document.id)
    assert "beeinflusst weder Preise noch Totale" in button(dialog, "Abschnitt einfügen").toolTip()
    dialog.table.selectRow(0)
    dialog.add_heading_row()
    dialog.table.item(1, DESCRIPTION_COLUMN).setText("Abschnitt")
    assert "nicht berechnet" in dialog.table.item(1, QUANTITY_COLUMN).toolTip()
    dialog.table.selectRow(1)
    dialog.duplicate_row()
    dialog.reorder_row(2, 0)
    assert "nicht berechnet" in dialog.table.item(0, QUANTITY_COLUMN).toolTip()
    assert dialog._save_document(show_message=False)
    reopened = DocumentEditorDialog(context, document_id=document.id)
    assert "nicht berechnet" in reopened.table.item(0, QUANTITY_COLUMN).toolTip()
    assert reopened.table.item(0, QUANTITY_COLUMN).data(Qt.ItemDataRole.AccessibleDescriptionRole)
    reopened.close()
    dialog.close()


def test_settings_template_and_report_hints(context):
    settings = SettingsPage(context)
    assert "separat" in button(settings, "Datenbank sichern").toolTip()
    assert "nächsten Start" in button(settings, "Datenbank wiederherstellen").toolTip()
    template = PdfTemplateDialog(context.template_service, context.settings.get_all())
    editor = template.invoice_visual_editor
    assert "Totalblock" in editor.spacing_after_totals_spin.toolTip()
    assert "Tabelle" in editor.spacing_between_text_blocks_spin.toolTip()
    assert "Innenabstand" in editor.padding_spin.toolTip()
    assert "Folgeseiten" in editor.continuation_table_y_spin.toolTip()
    assert "nicht zusätzlich" in editor.show_intro_in_table_check.toolTip()
    assert any("nicht an ein Dokumentfeld" in item.toolTip() for item in editor.findChildren(QToolButton))
    reports = ReportsPage(context)
    assert reports.from_date.accessibleName()
    assert "Zahlungen werden nicht" in reports.metric_labels["revenue_excl"].toolTip()
    assert "Restbetrag" in reports.metric_labels["open"].toolTip()
    assert "Status oder" in reports.metric_labels["overdue"].toolTip()
    assert "nicht abgezogen" in reports.open_table.horizontalHeaderItem(6).toolTip()
    today = date.today()
    filters = ReportFilters(today - timedelta(days=3650), today + timedelta(days=3650))
    before = context.reporting_service.build_report(filters, today)
    reports.refresh()
    assert context.reporting_service.build_report(filters, today) == before
    reports.close()
    template.close()
    settings.close()


def test_reporting_counts_stay_unchanged_for_payment_statuses(context):
    customer_id = context.customers.save(Customer(company_name="Statusprüfung"))
    today = date.today()
    for index, (status, days) in enumerate([("Offen", 5), ("Teilbezahlt", -5), ("Überfällig", 5), ("Bezahlt", -5)]):
        document = Document(type="invoice", number=f"R-STATUS-{index}", customer_id=customer_id,
                            date=today, due_date=today + timedelta(days=days), status=status,
                            subtotal_excl_vat=Decimal("100"), vat_total=Decimal("8.10"), total_incl_vat=Decimal("108.10"))
        context.documents.save(document, [])
    filters = ReportFilters(today, today, customer_id=customer_id)
    before = context.reporting_service.build_report(filters, today)
    assert before.summary.open_invoices == 3
    assert before.summary.paid_invoices == 1
    assert before.summary.overdue_invoices == 2
    assert before.summary.revenue_excl_vat == Decimal("400")
    reports = ReportsPage(context)
    reports.refresh()
    assert context.reporting_service.build_report(filters, today) == before
    reports.close()
