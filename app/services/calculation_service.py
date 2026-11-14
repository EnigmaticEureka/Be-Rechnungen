from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from app.models.entities import DocumentPosition
from app.utils.money import MONEY_01, parse_decimal, round_to_increment


@dataclass(slots=True)
class VatGroup:
    rate: Decimal
    base: Decimal = Decimal("0.00")
    vat: Decimal = Decimal("0.00")


@dataclass(slots=True)
class DocumentTotals:
    subtotal_excl_vat: Decimal = Decimal("0.00")
    vat_total: Decimal = Decimal("0.00")
    total_incl_vat: Decimal = Decimal("0.00")
    vat_groups: list[VatGroup] = field(default_factory=list)


class CalculationService:
    def calculate_line(
        self,
        quantity: Decimal,
        unit_price: Decimal,
        discount_percent: Decimal = Decimal("0"),
        rounding_mode: str | Decimal = MONEY_01,
    ) -> Decimal:
        quantity = parse_decimal(quantity)
        unit_price = parse_decimal(unit_price)
        discount_percent = parse_decimal(discount_percent, Decimal("0"))
        line_base = quantity * unit_price
        discount_amount = line_base * discount_percent / Decimal("100")
        line_total = line_base - discount_amount
        return round_to_increment(line_total, rounding_mode)

    def calculate_document(
        self,
        positions: list[DocumentPosition],
        rounding_mode: str | Decimal = MONEY_01,
    ) -> DocumentTotals:
        subtotal = Decimal("0.00")
        grouped: dict[Decimal, Decimal] = {}
        for position in positions:
            if position.position_type == "heading":
                position.line_total_excl_vat = Decimal("0.00")
                continue
            position.line_total_excl_vat = self.calculate_line(
                position.quantity,
                position.unit_price,
                position.discount_percent,
                rounding_mode,
            )
            subtotal += position.line_total_excl_vat
            grouped[position.vat_rate] = grouped.get(position.vat_rate, Decimal("0.00")) + position.line_total_excl_vat

        subtotal = round_to_increment(subtotal, rounding_mode)
        vat_groups: list[VatGroup] = []
        vat_total = Decimal("0.00")
        for rate in sorted(grouped):
            base = round_to_increment(grouped[rate], rounding_mode)
            vat = round_to_increment(base * rate / Decimal("100"), rounding_mode)
            vat_groups.append(VatGroup(rate=rate, base=base, vat=vat))
            vat_total += vat

        vat_total = round_to_increment(vat_total, rounding_mode)
        total = round_to_increment(subtotal + vat_total, rounding_mode)
        return DocumentTotals(
            subtotal_excl_vat=subtotal,
            vat_total=vat_total,
            total_incl_vat=total,
            vat_groups=vat_groups,
        )
