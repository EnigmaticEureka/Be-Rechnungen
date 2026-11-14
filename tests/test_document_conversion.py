from __future__ import annotations

import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from app.models.database import Database
from app.models.entities import DOCUMENT_TYPE_OFFER, Customer, Document, DocumentPosition, NumberSequence
from app.models.repositories import CustomerRepository, DocumentRepository, NumberSequenceRepository, SettingsRepository
from app.services.calculation_service import CalculationService
from app.services.document_service import DocumentService
from app.services.numbering_service import NumberingService


class DocumentConversionTests(unittest.TestCase):
    def test_offer_to_invoice_copies_customer_positions_and_links_source(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Database(Path(temp_dir) / "test.sqlite3")
            database.initialize(seed_demo=False)
            customers = CustomerRepository(database)
            documents = DocumentRepository(database)
            settings = SettingsRepository(database)
            sequences = NumberSequenceRepository(database)
            settings.set_many(
                {
                    "default_payment_days": "15",
                    "rounding_mode": "0.01",
                    "invoice_intro": "",
                    "invoice_closing": "Ich grüsse Sie freundlich",
                    "invoice_terms": "Zahlbar rein netto innerhalb von 15 Tagen.",
                }
            )
            sequences.save(
                NumberSequence(
                    name="invoice",
                    prefix="",
                    next_number=1,
                    start_number=1,
                    year_reset=True,
                    last_year=2026,
                    format_template="{year}-{number:04d}",
                )
            )
            customer_id = customers.save(Customer(company_name="Testkunde AG", customer_number="K-0001"))
            offer = Document(
                type=DOCUMENT_TYPE_OFFER,
                number="OFF-2026-0005",
                date=date(2026, 5, 1),
                customer_id=customer_id,
                status="Angenommen",
                project="Werkbank",
                your_reference="Meier",
            )
            positions = [
                DocumentPosition(description="Arbeitsstunde Schreiner", quantity=Decimal("3"), unit="Std.", unit_price=Decimal("72"), vat_rate=Decimal("8.1")),
                DocumentPosition(description="Material", quantity=Decimal("1"), unit="Pauschal", unit_price=Decimal("120"), vat_rate=Decimal("8.1")),
            ]
            CalculationService().calculate_document(positions, "0.01")
            offer_id = documents.save(offer, positions)
            service = DocumentService(documents, settings, NumberingService(sequences), CalculationService())

            invoice, copied_positions = service.convert_offer_to_invoice(offer_id)

            self.assertEqual(invoice.customer_id, customer_id)
            self.assertEqual(invoice.source_offer_id, offer_id)
            self.assertEqual(invoice.project, "Werkbank")
            self.assertEqual(invoice.your_reference, "Meier")
            self.assertEqual(invoice.number, "2026-0001")
            self.assertEqual(len(copied_positions), 2)
            self.assertIsNone(copied_positions[0].id)
            self.assertEqual(documents.get(offer_id).status, "Verrechnet")


if __name__ == "__main__":
    unittest.main()
