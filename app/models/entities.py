from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Optional


DOCUMENT_TYPE_OFFER = "offer"
DOCUMENT_TYPE_INVOICE = "invoice"

OFFER_STATUSES = [
    "Entwurf",
    "Versendet",
    "Angenommen",
    "Abgelehnt",
    "Verrechnet",
    "Archiviert",
]

INVOICE_STATUSES = [
    "Entwurf",
    "Offen",
    "Teilbezahlt",
    "Bezahlt",
    "Überfällig",
    "Storniert",
]

UNITS = ["Std.", "Stk.", "km", "m²", "m", "Pauschal"]
CATEGORIES = ["Arbeit", "Material", "Fahrt", "Fremdkosten", "Sonstiges"]
VAT_RATES = [Decimal("8.1"), Decimal("2.6"), Decimal("3.8"), Decimal("0")]


@dataclass(slots=True)
class Customer:
    id: Optional[int] = None
    company_name: str = ""
    contact_person: str = ""
    street: str = ""
    postal_code: str = ""
    city: str = ""
    phone: str = ""
    email: str = ""
    customer_number: str = ""
    reference: str = ""
    notes: str = ""

    @property
    def display_name(self) -> str:
        return self.company_name or self.contact_person or "Unbenannter Kunde"

    @property
    def address_block(self) -> str:
        lines = [self.company_name]
        if self.contact_person:
            lines.append(self.contact_person)
        if self.street:
            lines.append(self.street)
        city_line = " ".join(part for part in [self.postal_code, self.city] if part)
        if city_line:
            lines.append(city_line)
        return "\n".join(line for line in lines if line)


@dataclass(slots=True)
class Item:
    id: Optional[int] = None
    description: str = ""
    unit: str = "Std."
    standard_price: Decimal = Decimal("0.00")
    vat_rate: Decimal = Decimal("8.1")
    category: str = "Arbeit"
    active: bool = True


@dataclass(slots=True)
class DocumentPosition:
    id: Optional[int] = None
    document_id: Optional[int] = None
    position_index: int = 1
    description: str = ""
    quantity: Decimal = Decimal("1")
    unit: str = "Std."
    unit_price: Decimal = Decimal("0.00")
    discount_percent: Decimal = Decimal("0")
    vat_rate: Decimal = Decimal("8.1")
    line_total_excl_vat: Decimal = Decimal("0.00")
    notes: str = ""
    position_type: str = "position"


@dataclass(slots=True)
class Document:
    id: Optional[int] = None
    type: str = DOCUMENT_TYPE_INVOICE
    number: str = ""
    date: date = field(default_factory=date.today)
    due_date: Optional[date] = None
    customer_id: Optional[int] = None
    status: str = "Entwurf"
    project: str = ""
    your_reference: str = ""
    our_reference: str = ""
    intro_text: str = ""
    closing_text: str = ""
    payment_terms: str = ""
    subtotal_excl_vat: Decimal = Decimal("0.00")
    vat_total: Decimal = Decimal("0.00")
    total_incl_vat: Decimal = Decimal("0.00")
    source_offer_id: Optional[int] = None

    @property
    def german_type(self) -> str:
        return "Offerte" if self.type == DOCUMENT_TYPE_OFFER else "Rechnung"


@dataclass(slots=True)
class Payment:
    id: Optional[int] = None
    document_id: int = 0
    payment_date: date = field(default_factory=date.today)
    amount: Decimal = Decimal("0.00")
    note: str = ""


@dataclass(slots=True)
class NumberSequence:
    name: str
    prefix: str = ""
    next_number: int = 1
    start_number: int = 1
    year_reset: bool = True
    last_year: int = 0
    format_template: str = "{prefix}{year}-{number:04d}"
