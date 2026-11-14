from __future__ import annotations

import unittest
from decimal import Decimal

from app.models.entities import DocumentPosition
from app.services.calculation_service import CalculationService
from app.utils.money import format_chf, parse_decimal


class CalculationTests(unittest.TestCase):
    def test_sample_invoice_totals_with_five_cent_rounding(self) -> None:
        positions = [
            ("Tag 18.5.2026 Werkstatt Muster", "11.5", "Std.", "72.00"),
            ("Anhänger", "1", "Stk.", "40.00"),
            ("Tag 19.5.2026 Baustelle Nord", "9.5", "Std.", "72.00"),
            ("Auto", "30", "km", "0.80"),
            ("Tag 20.5.2026 Baustelle Nord", "9", "Std.", "72.00"),
            ("Auto", "30", "km", "0.80"),
            ("Tag 21.5.2026 Montage West", "1", "Std.", "72.00"),
            ("Tag 21.5.2026 Reparatur Schränke", "2", "Std.", "72.00"),
            ("Sperrholzplatten", "1", "Stk.", "15.80"),
            ("Tag 22.5.2026 Ausmass und Besprechung", "4", "Std.", "72.00"),
            ("Tag 22.5.2026 Glas messen", "2", "Std.", "72.00"),
            ("Auto", "65", "km", "0.80"),
        ]
        document_positions = [
            DocumentPosition(
                position_index=index,
                description=description,
                quantity=Decimal(quantity),
                unit=unit,
                unit_price=Decimal(price),
                vat_rate=Decimal("8.1"),
            )
            for index, (description, quantity, unit, price) in enumerate(positions, start=1)
        ]

        totals = CalculationService().calculate_document(document_positions, "0.05")

        self.assertEqual(totals.subtotal_excl_vat, Decimal("2963.80"))
        self.assertEqual(totals.vat_total, Decimal("240.05"))
        self.assertEqual(totals.total_incl_vat, Decimal("3203.85"))
        self.assertEqual(totals.vat_groups[0].base, Decimal("2963.80"))

    def test_vat_grouping_multiple_rates(self) -> None:
        positions = [
            DocumentPosition(description="Arbeit", quantity=Decimal("2"), unit_price=Decimal("100"), vat_rate=Decimal("8.1")),
            DocumentPosition(description="Gebühr", quantity=Decimal("1"), unit_price=Decimal("50"), vat_rate=Decimal("0")),
        ]
        totals = CalculationService().calculate_document(positions, "0.01")

        self.assertEqual(totals.subtotal_excl_vat, Decimal("250.00"))
        self.assertEqual(totals.vat_total, Decimal("16.20"))
        self.assertEqual(len(totals.vat_groups), 2)

    def test_swiss_currency_format_and_decimal_parsing(self) -> None:
        self.assertEqual(parse_decimal("11,5"), Decimal("11.5"))
        self.assertEqual(parse_decimal("CHF 2’963.80"), Decimal("2963.80"))
        self.assertEqual(parse_decimal("2'963,80"), Decimal("2963.80"))
        self.assertEqual(format_chf(Decimal("2963.80")), "CHF 2’963.80")


if __name__ == "__main__":
    unittest.main()
