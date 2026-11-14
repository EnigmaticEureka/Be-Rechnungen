from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from app.models.entities import DOCUMENT_TYPE_INVOICE, DOCUMENT_TYPE_OFFER, Document
from app.models.repositories import CustomerRepository, DocumentRepository


OPEN_INVOICE_STATUSES = {"Offen", "Teilbezahlt", "Überfällig"}
REVENUE_EXCLUDED_STATUSES = {"Entwurf", "Storniert"}


@dataclass(slots=True)
class ReportFilters:
    start_date: date
    end_date: date
    document_type: str = "all"
    status: str = "all"
    customer_id: int | None = None
    include_archived: bool = False


@dataclass(slots=True)
class ReportSummary:
    revenue_excl_vat: Decimal = Decimal("0.00")
    revenue_incl_vat: Decimal = Decimal("0.00")
    vat_total: Decimal = Decimal("0.00")
    open_invoices: int = 0
    paid_invoices: int = 0
    overdue_invoices: int = 0
    offer_value: Decimal = Decimal("0.00")
    accepted_offers: int = 0


@dataclass(slots=True)
class CustomerRevenue:
    customer_name: str
    subtotal_excl_vat: Decimal = Decimal("0.00")
    total_incl_vat: Decimal = Decimal("0.00")
    invoice_count: int = 0


@dataclass(slots=True)
class TrendPoint:
    label: str
    amount: Decimal = Decimal("0.00")


@dataclass(slots=True)
class ReportDocumentRow:
    document_id: int
    document_type: str
    number: str
    date: date
    due_date: date | None
    customer_name: str
    status: str
    project: str
    subtotal_excl_vat: Decimal
    vat_total: Decimal
    total_incl_vat: Decimal


@dataclass(slots=True)
class ReportResult:
    filters: ReportFilters
    summary: ReportSummary
    revenue_by_customer: list[CustomerRevenue] = field(default_factory=list)
    revenue_trend: list[TrendPoint] = field(default_factory=list)
    invoice_status_counts: dict[str, int] = field(default_factory=dict)
    offer_status_counts: dict[str, int] = field(default_factory=dict)
    open_invoices: list[ReportDocumentRow] = field(default_factory=list)
    paid_invoices: list[ReportDocumentRow] = field(default_factory=list)
    overdue_invoices: list[ReportDocumentRow] = field(default_factory=list)
    offers: list[ReportDocumentRow] = field(default_factory=list)


class ReportingService:
    def __init__(self, documents: DocumentRepository, customers: CustomerRepository) -> None:
        self.documents = documents
        self.customers = customers

    def build_report(self, filters: ReportFilters, today: date | None = None) -> ReportResult:
        today = today or date.today()
        customer_names = {customer.id: customer.display_name for customer in self.customers.list() if customer.id}
        document_type = None if filters.document_type == "all" else filters.document_type
        rows = self.documents.list(
            document_type=document_type,
            customer_id=filters.customer_id,
            include_archived=filters.include_archived,
        )
        filtered: list[tuple[Document, str]] = []
        for document, fallback_customer_name in rows:
            if not document.id or document.date < filters.start_date or document.date > filters.end_date:
                continue
            if not self._matches_status_filter(document, filters.status, today):
                continue
            customer_name = customer_names.get(document.customer_id or 0) or fallback_customer_name or "Ohne Kunde"
            filtered.append((document, customer_name))

        summary = ReportSummary()
        customer_revenue: dict[str, CustomerRevenue] = {}
        trend: dict[str, Decimal] = {}
        invoice_status_counts: dict[str, int] = {}
        offer_status_counts: dict[str, int] = {}
        open_invoices: list[ReportDocumentRow] = []
        paid_invoices: list[ReportDocumentRow] = []
        overdue_invoices: list[ReportDocumentRow] = []
        offers: list[ReportDocumentRow] = []

        for document, customer_name in filtered:
            row = self._document_row(document, customer_name)
            if document.type == DOCUMENT_TYPE_INVOICE:
                invoice_status_counts[document.status] = invoice_status_counts.get(document.status, 0) + 1
                if self._is_revenue_invoice(document):
                    summary.revenue_excl_vat += document.subtotal_excl_vat
                    summary.revenue_incl_vat += document.total_incl_vat
                    summary.vat_total += document.vat_total
                    bucket = self._trend_label(document.date, filters)
                    trend[bucket] = trend.get(bucket, Decimal("0.00")) + document.subtotal_excl_vat
                    customer = customer_revenue.setdefault(customer_name, CustomerRevenue(customer_name=customer_name))
                    customer.subtotal_excl_vat += document.subtotal_excl_vat
                    customer.total_incl_vat += document.total_incl_vat
                    customer.invoice_count += 1
                if self._is_open_invoice(document):
                    summary.open_invoices += 1
                    open_invoices.append(row)
                if document.status == "Bezahlt":
                    summary.paid_invoices += 1
                    paid_invoices.append(row)
                if self._is_overdue_invoice(document, today):
                    summary.overdue_invoices += 1
                    overdue_invoices.append(row)
            elif document.type == DOCUMENT_TYPE_OFFER:
                offer_status_counts[document.status] = offer_status_counts.get(document.status, 0) + 1
                if document.status != "Entwurf":
                    summary.offer_value += document.total_incl_vat
                if document.status == "Angenommen":
                    summary.accepted_offers += 1
                offers.append(row)

        return ReportResult(
            filters=filters,
            summary=summary,
            revenue_by_customer=sorted(customer_revenue.values(), key=lambda item: item.subtotal_excl_vat, reverse=True),
            revenue_trend=[TrendPoint(label=label, amount=trend.get(label, Decimal("0.00"))) for label in self._trend_labels(filters)],
            invoice_status_counts=dict(sorted(invoice_status_counts.items())),
            offer_status_counts=dict(sorted(offer_status_counts.items())),
            open_invoices=sorted(open_invoices, key=lambda row: (row.due_date or row.date, row.number)),
            paid_invoices=sorted(paid_invoices, key=lambda row: (row.date, row.number), reverse=True),
            overdue_invoices=sorted(overdue_invoices, key=lambda row: (row.due_date or row.date, row.number)),
            offers=sorted(offers, key=lambda row: (row.date, row.number), reverse=True),
        )

    def _matches_status_filter(self, document: Document, status_filter: str, today: date) -> bool:
        if status_filter == "all":
            return True
        if status_filter == "draft":
            return document.status == "Entwurf"
        if document.type != DOCUMENT_TYPE_INVOICE:
            return False
        if status_filter == "open":
            return self._is_open_invoice(document)
        if status_filter == "paid":
            return document.status == "Bezahlt"
        if status_filter == "overdue":
            return self._is_overdue_invoice(document, today)
        return True

    @staticmethod
    def _is_revenue_invoice(document: Document) -> bool:
        return document.type == DOCUMENT_TYPE_INVOICE and document.status not in REVENUE_EXCLUDED_STATUSES

    @staticmethod
    def _is_open_invoice(document: Document) -> bool:
        return document.type == DOCUMENT_TYPE_INVOICE and document.status in OPEN_INVOICE_STATUSES

    @staticmethod
    def _is_overdue_invoice(document: Document, today: date) -> bool:
        if document.type != DOCUMENT_TYPE_INVOICE or document.status in {"Bezahlt", "Storniert", "Entwurf"}:
            return False
        return document.status == "Überfällig" or bool(document.due_date and document.due_date < today)

    @staticmethod
    def _document_row(document: Document, customer_name: str) -> ReportDocumentRow:
        return ReportDocumentRow(
            document_id=int(document.id or 0),
            document_type=document.type,
            number=document.number,
            date=document.date,
            due_date=document.due_date,
            customer_name=customer_name,
            status=document.status,
            project=document.project,
            subtotal_excl_vat=document.subtotal_excl_vat,
            vat_total=document.vat_total,
            total_incl_vat=document.total_incl_vat,
        )

    @staticmethod
    def _trend_label(value: date, filters: ReportFilters) -> str:
        if (filters.end_date - filters.start_date).days <= 92:
            year, week, _ = value.isocalendar()
            return f"{year} KW {week:02d}"
        return f"{value.year}-{value.month:02d}"

    def _trend_labels(self, filters: ReportFilters) -> list[str]:
        labels: list[str] = []
        current = filters.start_date
        if (filters.end_date - filters.start_date).days <= 92:
            while current <= filters.end_date:
                label = self._trend_label(current, filters)
                if label not in labels:
                    labels.append(label)
                current = current.fromordinal(current.toordinal() + 7)
            end_label = self._trend_label(filters.end_date, filters)
            if end_label not in labels:
                labels.append(end_label)
            return labels
        while current <= filters.end_date:
            label = self._trend_label(current, filters)
            if label not in labels:
                labels.append(label)
            year = current.year + (1 if current.month == 12 else 0)
            month = 1 if current.month == 12 else current.month + 1
            current = date(year, month, 1)
        return labels
