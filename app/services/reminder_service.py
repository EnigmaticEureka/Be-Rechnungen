from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.models.database import Database
from app.models.entities import DOCUMENT_TYPE_INVOICE, Customer, Document
from app.utils.money import format_chf


STAGES = ("Zahlungserinnerung", "1. Mahnung", "2. Mahnung")
DEFAULT_TEXTS = (
    "Guten Tag\n\nBei der Durchsicht unserer Unterlagen haben wir festgestellt, dass die nachfolgende Rechnung noch offen ist. Bitte prüfen Sie den Zahlungseingang und begleichen Sie den offenen Betrag bis zum angegebenen Termin.\n\nFalls sich Ihre Zahlung mit diesem Schreiben gekreuzt hat, betrachten Sie es bitte als gegenstandslos.\n\nFreundliche Grüsse",
    "Guten Tag\n\nTrotz unserer Zahlungserinnerung ist die nachfolgende Rechnung gemäss unseren Unterlagen noch offen. Wir bitten Sie, den offenen Betrag bis zum angegebenen Termin zu begleichen.\n\nFalls Sie inzwischen bezahlt haben, betrachten Sie dieses Schreiben bitte als gegenstandslos.\n\nFreundliche Grüsse",
    "Guten Tag\n\nDie nachfolgende Rechnung ist gemäss unseren Unterlagen weiterhin offen. Wir bitten Sie, den offenen Betrag bis zum angegebenen Termin zu begleichen oder uns bei Fragen zu kontaktieren.\n\nFalls Sie inzwischen bezahlt haben, betrachten Sie dieses Schreiben bitte als gegenstandslos.\n\nFreundliche Grüsse",
)
ELIGIBLE_STATUSES = {"Offen", "Teilbezahlt", "Überfällig"}


@dataclass(frozen=True)
class ReminderDraft:
    document_id: int
    stage: int
    letter_date: date
    due_date: date
    amount: Decimal
    text: str
    balance_confirmed: bool = False


class ReminderService:
    def __init__(self, database: Database) -> None:
        self.database = database

    def history(self, document_id: int) -> list[dict]:
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT id, document_id, stage, letter_date, sent_date, due_date, amount, invoice_number, customer_name FROM reminder_history WHERE document_id = ? ORDER BY id DESC",
                (document_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def pdf_for_history(self, reminder_id: int) -> bytes:
        with self.database.connect() as connection:
            row = connection.execute("SELECT pdf_bytes FROM reminder_history WHERE id = ?", (reminder_id,)).fetchone()
        if not row:
            raise ValueError("Das Mahnschreiben wurde nicht gefunden.")
        return bytes(row["pdf_bytes"])

    def validate(self, draft: ReminderDraft, document: Document) -> None:
        if document.type != DOCUMENT_TYPE_INVOICE or document.status not in ELIGIBLE_STATUSES:
            raise ValueError("Diese Rechnung kann nicht gemahnt werden. Bitte prüfen Sie den Rechnungsstatus.")
        if document.id != draft.document_id or draft.stage not in range(len(STAGES)):
            raise ValueError("Die Mahnung ist ungültig.")
        if draft.due_date < draft.letter_date:
            raise ValueError("Die Zahlungsfrist darf nicht vor dem Mahndatum liegen.")
        try:
            valid_amount = (draft.amount.is_finite() and draft.amount > 0
                            and draft.amount <= document.total_incl_vat
                            and draft.amount == draft.amount.quantize(Decimal("0.01")))
        except (InvalidOperation, AttributeError):
            valid_amount = False
        if not valid_amount:
            raise ValueError("Bitte geben Sie einen gültigen offenen Betrag ein.")
        with self.database.connect() as connection:
            has_payments = connection.execute("SELECT 1 FROM payments WHERE document_id = ? LIMIT 1", (draft.document_id,)).fetchone()
        if (document.status == "Teilbezahlt" or has_payments) and not draft.balance_confirmed:
            raise ValueError("Bitte bestätigen Sie den aktuell offenen Betrag.")
        if not draft.text.strip():
            raise ValueError("Bitte erfassen Sie einen Mahntext.")

    def record(self, draft: ReminderDraft, sent_date: date, pdf: bytes, expected_document: Document, expected_customer: Customer) -> int:
        if not pdf.startswith(b"%PDF-"):
            raise ValueError("Das Mahnschreiben konnte nicht erstellt werden.")
        if sent_date < draft.letter_date or sent_date > date.today():
            raise ValueError("Bitte wählen Sie ein gültiges Versanddatum.")
        with self.database.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM documents WHERE id = ?", (draft.document_id,)).fetchone()
            if not row:
                raise ValueError("Die Rechnung wurde nicht gefunden.")
            from app.models.repositories import CustomerRepository, DocumentRepository
            document = DocumentRepository._document_from_row(row)
            customer_row = connection.execute("SELECT * FROM customers WHERE id = ?", (document.customer_id,)).fetchone()
            customer = CustomerRepository._from_row(customer_row) if customer_row else None
            if document != expected_document or customer != expected_customer:
                raise ValueError("Rechnung oder Kunde wurde geändert. Bitte erstellen Sie eine neue Vorschau.")
            self.validate(draft, document)
            cursor = connection.execute(
                """INSERT INTO reminder_history
                   (document_id, stage, letter_date, sent_date, due_date, amount, letter_text,
                    invoice_number, customer_name, pdf_bytes, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (draft.document_id, draft.stage, draft.letter_date.isoformat(), sent_date.isoformat(),
                 draft.due_date.isoformat(), str(draft.amount), draft.text, document.number,
                 customer.display_name, pdf, datetime.now().isoformat(timespec="seconds")),
            )
            return int(cursor.lastrowid)

    def create_pdf(self, draft: ReminderDraft, document: Document, customer: Customer, settings: dict[str, str]) -> bytes:
        self.validate(draft, document)
        if not customer or not customer.address_block:
            raise ValueError("Bitte erfassen Sie eine Kundenadresse.")
        from app.services.reminder_template import REMINDER_TEMPLATE_KEY, parse_reminder_template, render_reminder_overlay
        if settings.get(REMINDER_TEMPLATE_KEY):
            template = parse_reminder_template(settings[REMINDER_TEMPLATE_KEY], {})
            return render_reminder_overlay(template, draft, document, customer, settings)
        output = BytesIO()
        styles = getSampleStyleSheet()
        story = [Paragraph(escape(STAGES[draft.stage]), styles["Title"]), Spacer(1, 8 * mm)]
        rows = [
            ["Rechnung", document.number],
            ["Rechnungsdatum", document.date.strftime("%d.%m.%Y")],
            ["Ursprünglich fällig", document.due_date.strftime("%d.%m.%Y") if document.due_date else "Nicht hinterlegt"],
            ["Offener Betrag", format_chf(draft.amount)],
            ["Zahlbar bis", draft.due_date.strftime("%d.%m.%Y")],
        ]
        table = Table([[Paragraph(escape(str(v)), styles["Normal"]) for v in row] for row in rows], colWidths=[54 * mm, 112 * mm], hAlign="LEFT")
        table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOTTOMPADDING", (0, 0), (-1, -1), 5), ("LINEBELOW", (0, -1), (-1, -1), 0.5, colors.grey)]))
        story.extend([table, Spacer(1, 7 * mm)])
        for paragraph in draft.text.split("\n\n"):
            story.extend([Paragraph(escape(paragraph).replace("\n", "<br/>"), styles["Normal"]), Spacer(1, 4 * mm)])
        payment = " | ".join(v for v in (settings.get("bank_name", ""), settings.get("iban", "")) if v)
        if payment:
            story.extend([Spacer(1, 3 * mm), Paragraph(escape(payment), styles["Normal"])])
        pdf = SimpleDocTemplate(output, pagesize=A4, leftMargin=22 * mm, rightMargin=22 * mm, topMargin=95 * mm, bottomMargin=22 * mm)

        def page_header(canvas, doc):
            canvas.saveState()
            canvas.setFont("Helvetica", 9)
            for i, line in enumerate(filter(None, [settings.get("company_name", ""), settings.get("company_street", ""), settings.get("company_postal_city", "")])):
                canvas.drawString(22 * mm, (282 - i * 4) * mm, line)
            if doc.page == 1:
                for i, line in enumerate(customer.address_block.splitlines()):
                    canvas.drawString(112 * mm, (240 - i * 5) * mm, line)
                canvas.drawString(22 * mm, 211 * mm, draft.letter_date.strftime("%d.%m.%Y"))
            canvas.restoreState()

        pdf.build(story, onFirstPage=page_header, onLaterPages=page_header)
        return output.getvalue()
