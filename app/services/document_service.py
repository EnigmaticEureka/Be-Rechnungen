from __future__ import annotations

from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal

from app.models.entities import (
    DOCUMENT_TYPE_INVOICE,
    DOCUMENT_TYPE_OFFER,
    Document,
    DocumentPosition,
)
from app.models.repositories import DocumentRepository, SettingsRepository
from app.services.calculation_service import CalculationService, DocumentTotals
from app.services.numbering_service import NumberingService
from app.services.template_service import TemplateService
from app.utils.money import parse_decimal


class DocumentValidationError(ValueError):
    pass


class DocumentService:
    def __init__(
        self,
        document_repository: DocumentRepository,
        settings_repository: SettingsRepository,
        numbering_service: NumberingService,
        calculation_service: CalculationService | None = None,
    ) -> None:
        self.document_repository = document_repository
        self.settings_repository = settings_repository
        self.numbering_service = numbering_service
        self.calculation_service = calculation_service or CalculationService()
        self.template_service = TemplateService(settings_repository)

    def new_document(self, document_type: str, customer_id: int | None = None) -> Document:
        settings = self.settings_repository.get_all()
        today = date.today()
        is_invoice = document_type == DOCUMENT_TYPE_INVOICE
        payment_days = int(settings.get("default_payment_days", "15") or "15")
        intro_text, payment_terms, closing_text = self.template_service.document_defaults(document_type)
        return Document(
            type=document_type,
            number=self.numbering_service.generate("invoice" if is_invoice else "offer"),
            date=today,
            due_date=today + timedelta(days=payment_days) if is_invoice else None,
            customer_id=customer_id,
            status="Entwurf",
            intro_text=intro_text,
            closing_text=closing_text,
            payment_terms=payment_terms,
        )

    def recalculate(self, document: Document, positions: list[DocumentPosition]) -> DocumentTotals:
        rounding_mode = self.settings_repository.get("rounding_mode", "0.01")
        totals = self.calculation_service.calculate_document(positions, rounding_mode)
        document.subtotal_excl_vat = totals.subtotal_excl_vat
        document.vat_total = totals.vat_total
        document.total_incl_vat = totals.total_incl_vat
        return totals

    def save_document(self, document: Document, positions: list[DocumentPosition]) -> int:
        self._validate_document(document, positions)
        self.recalculate(document, positions)
        document_id = self.document_repository.save(document, positions)
        document.id = document_id
        return document_id

    def convert_offer_to_invoice(
        self,
        offer_id: int,
        selected_position_ids: list[int] | None = None,
    ) -> tuple[Document, list[DocumentPosition]]:
        offer = self.document_repository.get(offer_id)
        if not offer or offer.type != DOCUMENT_TYPE_OFFER:
            raise DocumentValidationError("Bitte wählen Sie eine Offerte aus.")

        source_positions = self.document_repository.get_positions(offer_id)
        if selected_position_ids is not None:
            allowed = set(selected_position_ids)
            source_positions = [position for position in source_positions if position.id in allowed]
        if not any(position.position_type == "position" for position in source_positions):
            raise DocumentValidationError("Die Offerte enthält keine verrechenbaren Positionen.")

        invoice = self.new_document(DOCUMENT_TYPE_INVOICE, offer.customer_id)
        invoice.project = offer.project
        invoice.your_reference = offer.your_reference
        invoice.our_reference = offer.our_reference
        invoice.source_offer_id = offer.id
        invoice.status = "Entwurf"
        invoice.intro_text, invoice.payment_terms, invoice.closing_text = self.template_service.document_defaults(DOCUMENT_TYPE_INVOICE)

        copied_positions = []
        for index, position in enumerate(source_positions, start=1):
            copied = deepcopy(position)
            copied.id = None
            copied.document_id = None
            copied.position_index = index
            copied_positions.append(copied)
        self.recalculate(invoice, copied_positions)
        self.document_repository.update_status(offer_id, "Verrechnet")
        return invoice, copied_positions

    def duplicate_document(self, document_id: int) -> tuple[Document, list[DocumentPosition]]:
        document = self.document_repository.get(document_id)
        if not document:
            raise DocumentValidationError("Dokument wurde nicht gefunden.")
        positions = self.document_repository.get_positions(document_id)
        copy_doc = deepcopy(document)
        copy_doc.id = None
        copy_doc.number = self.numbering_service.generate("invoice" if document.type == DOCUMENT_TYPE_INVOICE else "offer")
        copy_doc.status = "Entwurf"
        for index, position in enumerate(positions, start=1):
            position.id = None
            position.document_id = None
            position.position_index = index
        self.recalculate(copy_doc, positions)
        return copy_doc, positions

    def mark_invoice_paid(self, document_id: int) -> None:
        document = self.document_repository.get(document_id)
        if not document or document.type != DOCUMENT_TYPE_INVOICE:
            raise DocumentValidationError("Bitte wählen Sie eine Rechnung aus.")
        self.document_repository.update_status(document_id, "Bezahlt")

    def mark_invoice_open(self, document_id: int) -> None:
        document = self.document_repository.get(document_id)
        if not document or document.type != DOCUMENT_TYPE_INVOICE:
            raise DocumentValidationError("Bitte wählen Sie eine Rechnung aus.")
        self.document_repository.update_status(document_id, "Offen")

    def _validate_document(self, document: Document, positions: list[DocumentPosition]) -> None:
        if not document.number.strip():
            raise DocumentValidationError("Die Dokumentnummer fehlt.")
        if document.type == DOCUMENT_TYPE_INVOICE and not document.customer_id:
            raise DocumentValidationError("Für eine Rechnung muss ein Kunde ausgewählt sein.")
        if not positions:
            raise DocumentValidationError("Bitte erfassen Sie mindestens eine Position.")
        if not any(position.position_type == "position" for position in positions):
            raise DocumentValidationError("Bitte erfassen Sie mindestens eine verrechenbare Position.")
        for index, position in enumerate(positions, start=1):
            if not position.description.strip():
                raise DocumentValidationError(f"Position {index}: Die Bezeichnung fehlt.")
            if position.position_type == "heading":
                continue
            if parse_decimal(position.quantity) <= Decimal("0"):
                raise DocumentValidationError(f"Position {index}: Die Menge muss grösser als 0 sein.")
            if parse_decimal(position.unit_price) < Decimal("0"):
                raise DocumentValidationError(f"Position {index}: Der Einzelpreis darf nicht negativ sein.")
