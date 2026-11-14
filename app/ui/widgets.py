from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.models.database import Database
from app.models.repositories import (
    BackupRepository,
    CustomerRepository,
    DocumentRepository,
    ItemRepository,
    NumberSequenceRepository,
    SettingsRepository,
)
from app.services.backup_service import BackupService
from app.services.calculation_service import CalculationService, VatGroup
from app.services.document_service import DocumentService
from app.services.numbering_service import NumberingService
from app.services.pdf_service import PdfBundle, PdfService
from app.services.reporting_service import ReportingService
from app.services.template_service import TemplateService
from app.ui.icons import apply_window_icon
from app.ui.table_utils import SortableTableWidgetItem, set_sort_value
from app.ui.theme import Theme
from app.utils.money import format_chf, parse_decimal


@dataclass(slots=True)
class AppContext:
    database: Database
    customers: CustomerRepository
    items: ItemRepository
    documents: DocumentRepository
    settings: SettingsRepository
    sequences: NumberSequenceRepository
    numbering: NumberingService
    calculations: CalculationService
    document_service: DocumentService
    pdf_service: PdfService
    backup_service: BackupService
    template_service: TemplateService
    reporting_service: ReportingService

    @classmethod
    def create(cls, database: Database) -> "AppContext":
        customers = CustomerRepository(database)
        items = ItemRepository(database)
        documents = DocumentRepository(database)
        settings = SettingsRepository(database)
        sequences = NumberSequenceRepository(database)
        numbering = NumberingService(sequences)
        calculations = CalculationService()
        template_service = TemplateService(settings)
        document_service = DocumentService(documents, settings, numbering, calculations)
        pdf_service = PdfService()
        backup_service = BackupService(BackupRepository(database), customers, documents)
        reporting_service = ReportingService(documents, customers)
        return cls(
            database=database,
            customers=customers,
            items=items,
            documents=documents,
            settings=settings,
            sequences=sequences,
            numbering=numbering,
            calculations=calculations,
            document_service=document_service,
            pdf_service=pdf_service,
            backup_service=backup_service,
            template_service=template_service,
            reporting_service=reporting_service,
        )

    def make_pdf_bundle(self, document_id: int) -> PdfBundle:
        document = self.documents.get(document_id)
        if not document:
            raise ValueError("Dokument wurde nicht gefunden.")
        positions = self.documents.get_positions(document_id)
        customer = self.customers.get(document.customer_id)
        settings = self.settings.get_all()
        totals = self.calculations.calculate_document(positions, settings.get("rounding_mode", "0.01"))
        vat_groups = totals.vat_groups
        if len(vat_groups) == 1:
            vat_groups = [
                VatGroup(
                    rate=vat_groups[0].rate,
                    base=document.subtotal_excl_vat,
                    vat=document.vat_total,
                )
            ]
        return PdfBundle(document=document, positions=positions, customer=customer, settings=settings, vat_groups=vat_groups)


class PdfExportThread(QThread):
    exported = Signal(str)
    failed = Signal(str)

    def __init__(self, pdf_service: PdfService, bundle: PdfBundle, output_path: Path | None = None) -> None:
        super().__init__()
        self.pdf_service = pdf_service
        self.bundle = bundle
        self.output_path = output_path

    def run(self) -> None:
        try:
            path = self.pdf_service.create_pdf(self.bundle, self.output_path)
            self.exported.emit(str(path))
        except Exception as exc:  # pragma: no cover - thread boundary
            logging.exception("PDF-Export fehlgeschlagen.")
            self.failed.emit(str(exc))


class CardButton(QPushButton):
    def __init__(self, text: str, subtitle: str = "", parent: QWidget | None = None) -> None:
        label = text if not subtitle else f"{text}\n{subtitle}"
        super().__init__(label, parent)
        self.setObjectName("cardButton")
        self.setMinimumHeight(84)
        self.setCursor(QtPointingHandCursor())


def QtPointingHandCursor():
    from PySide6.QtCore import Qt

    return Qt.CursorShape.PointingHandCursor


def make_page_title(title: str, subtitle: str = "") -> QWidget:
    wrapper = QWidget()
    layout = QVBoxLayout(wrapper)
    layout.setContentsMargins(0, 0, 0, 8)
    title_label = QLabel(title)
    title_label.setObjectName("pageTitle")
    layout.addWidget(title_label)
    if subtitle:
        subtitle_label = QLabel(subtitle)
        subtitle_label.setObjectName("subtleLabel")
        layout.addWidget(subtitle_label)
    return wrapper


def section_frame(title: str) -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("sectionFrame")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(14, 12, 14, 14)
    label = QLabel(title)
    label.setObjectName("cardTitle")
    layout.addWidget(label)
    return frame, layout


def money_item(value: Decimal) -> QTableWidgetItem:
    item = SortableTableWidgetItem(format_chf(value))
    item.setTextAlignment(0x0002 | 0x0080)
    set_sort_value(item, float(value))
    return item


def readonly_item(value: str) -> QTableWidgetItem:
    item = SortableTableWidgetItem(value)
    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
    set_sort_value(item, value.casefold() if isinstance(value, str) else value)
    return item


def scrollable_panel(widget: QWidget, minimum_width: int | None = None) -> QScrollArea:
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setWidget(widget)
    if minimum_width is not None:
        scroll.setMinimumWidth(minimum_width)
        widget.setMinimumWidth(minimum_width)
    return scroll


def show_error(parent: QWidget, message: str, title: str = "Fehler") -> None:
    box = QMessageBox(parent)
    apply_window_icon(box)
    box.setIcon(QMessageBox.Icon.Critical)
    box.setWindowTitle(title)
    box.setText(message)
    box.setStandardButtons(QMessageBox.StandardButton.Ok)
    box.exec()


def show_info(parent: QWidget, message: str, title: str = "Hinweis") -> None:
    box = QMessageBox(parent)
    apply_window_icon(box)
    box.setIcon(QMessageBox.Icon.Information)
    box.setWindowTitle(title)
    box.setText(message)
    box.setStandardButtons(QMessageBox.StandardButton.Ok)
    box.exec()


def confirm(parent: QWidget, message: str, title: str = "Bitte bestätigen") -> bool:
    box = QMessageBox(parent)
    apply_window_icon(box)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(title)
    box.setText(message)
    box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    yes_button = box.button(QMessageBox.StandardButton.Yes)
    no_button = box.button(QMessageBox.StandardButton.No)
    if yes_button:
        yes_button.setText("Ja")
    if no_button:
        no_button.setText("Nein")
    result = box.exec()
    return result == QMessageBox.StandardButton.Yes


def color_invalid(item: QTableWidgetItem | None, invalid: bool) -> None:
    if item is None:
        return
    item.setBackground(QColor(Theme.ERROR_BG if invalid else Theme.TABLE_BG))
    item.setForeground(QColor(Theme.ERROR if invalid else Theme.TEXT))


def parse_table_decimal(text: str, field_name: str) -> Decimal:
    try:
        return parse_decimal(text)
    except ValueError as exc:
        raise ValueError(f"{field_name}: {exc}") from exc
