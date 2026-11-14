from __future__ import annotations

import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from app.models.database import Database
from app.models.entities import DOCUMENT_TYPE_INVOICE, DOCUMENT_TYPE_OFFER, Customer, Document
from app.models.repositories import CustomerRepository, DocumentRepository
from app.services.reporting_service import ReportFilters, ReportingService


class ReportingServiceTests(unittest.TestCase):
    def test_report_groups_revenue_statuses_and_offers(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Database(Path(temp_dir) / "test.sqlite3")
            database.initialize(seed_demo=False)
            customers = CustomerRepository(database)
            documents = DocumentRepository(database)
            customer_id = customers.save(Customer(company_name="Musterkunde AG"))

            documents.save(
                self._document(
                    "R-001",
                    DOCUMENT_TYPE_INVOICE,
                    "Bezahlt",
                    customer_id,
                    Decimal("100.00"),
                    Decimal("8.10"),
                    Decimal("108.10"),
                    due_date=date(2026, 5, 15),
                ),
                [],
            )
            documents.save(
                self._document(
                    "R-002",
                    DOCUMENT_TYPE_INVOICE,
                    "Offen",
                    customer_id,
                    Decimal("200.00"),
                    Decimal("16.20"),
                    Decimal("216.20"),
                    due_date=date(2026, 5, 20),
                ),
                [],
            )
            documents.save(
                self._document("R-003", DOCUMENT_TYPE_INVOICE, "Entwurf", customer_id, Decimal("999.00"), Decimal("80.92"), Decimal("1079.92")),
                [],
            )
            documents.save(
                self._document("R-004", DOCUMENT_TYPE_INVOICE, "Storniert", customer_id, Decimal("500.00"), Decimal("40.50"), Decimal("540.50")),
                [],
            )
            documents.save(
                self._document("OFF-001", DOCUMENT_TYPE_OFFER, "Angenommen", customer_id, Decimal("300.00"), Decimal("24.30"), Decimal("324.30")),
                [],
            )

            report = ReportingService(documents, customers).build_report(
                ReportFilters(start_date=date(2026, 5, 1), end_date=date(2026, 5, 31)),
                today=date(2026, 6, 2),
            )

            self.assertEqual(report.summary.revenue_excl_vat, Decimal("300.00"))
            self.assertEqual(report.summary.revenue_incl_vat, Decimal("324.30"))
            self.assertEqual(report.summary.vat_total, Decimal("24.30"))
            self.assertEqual(report.summary.open_invoices, 1)
            self.assertEqual(report.summary.paid_invoices, 1)
            self.assertEqual(report.summary.overdue_invoices, 1)
            self.assertEqual(report.summary.offer_value, Decimal("324.30"))
            self.assertEqual(report.summary.accepted_offers, 1)
            self.assertEqual(report.revenue_by_customer[0].customer_name, "Musterkunde AG")

    def test_archived_documents_are_only_included_when_requested(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Database(Path(temp_dir) / "test.sqlite3")
            database.initialize(seed_demo=False)
            customers = CustomerRepository(database)
            documents = DocumentRepository(database)
            customer_id = customers.save(Customer(company_name="Archivkunde AG"))
            document_id = documents.save(
                self._document("R-010", DOCUMENT_TYPE_INVOICE, "Bezahlt", customer_id, Decimal("100.00"), Decimal("8.10"), Decimal("108.10")),
                [],
            )
            documents.archive(document_id)
            service = ReportingService(documents, customers)

            hidden = service.build_report(ReportFilters(start_date=date(2026, 5, 1), end_date=date(2026, 5, 31)))
            visible = service.build_report(ReportFilters(start_date=date(2026, 5, 1), end_date=date(2026, 5, 31), include_archived=True))

            self.assertEqual(hidden.summary.revenue_excl_vat, Decimal("0.00"))
            self.assertEqual(visible.summary.revenue_excl_vat, Decimal("100.00"))

    @staticmethod
    def _document(
        number: str,
        document_type: str,
        status: str,
        customer_id: int,
        subtotal: Decimal,
        vat: Decimal,
        total: Decimal,
        due_date: date | None = None,
    ) -> Document:
        return Document(
            type=document_type,
            number=number,
            date=date(2026, 5, 22),
            due_date=due_date,
            customer_id=customer_id,
            status=status,
            subtotal_excl_vat=subtotal,
            vat_total=vat,
            total_incl_vat=total,
        )


if __name__ == "__main__":
    unittest.main()
