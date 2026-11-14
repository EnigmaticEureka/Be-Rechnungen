from __future__ import annotations

import json
from copy import deepcopy
from io import BytesIO
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.platypus import Paragraph
from reportlab.pdfgen import canvas

from app.services.pdf_service import PdfBundle, PdfLayout, PdfService
from app.services.template_service import (A4_HEIGHT_MM, OVERLAY_SCHEMA_VERSION,
    overlay_item, overlay_safe_area_mm, plan_projected_overlay_items, validate_overlay_template)
from app.utils.money import format_chf


REMINDER_TEMPLATE_KEY = "reminder_pdf_template_json"
REMINDER_FIELDS = [
    ("document_title", "Mahnstufe / Titel"), ("company_address", "Firmenangaben"),
    ("customer_address", "Empfängeradresse"), ("date_location", "Mahndatum"),
    ("document_number", "Rechnungsnummer"), ("invoice_date", "Rechnungsdatum"),
    ("original_due_date", "Ursprüngliche Fälligkeit"), ("outstanding_amount", "Offener Betrag"),
    ("reminder_due_date", "Neue Zahlungsfrist"), ("reminder_text", "Mahntext"),
    ("payment_details", "Bankangaben"), ("footer_text", "Fusszeile"),
]


def default_reminder_template(invoice: dict) -> dict:
    template = deepcopy(invoice)
    template["name"] = "Mahnungsvorlage"
    template["overlay_schema_version"] = OVERLAY_SCHEMA_VERSION
    keep = {"company_address", "company_name", "customer_address", "document_title", "date_location", "footer_text"}
    items = [deepcopy(item) for item in invoice.get("items", [])
             if item.get("type") == "image" or item.get("field_binding") in keep]
    for item in items:
        item["document_type"] = "reminder"
        item["standard_text_id"] = ""
        item["static_text"] = ""
        item["flow_role"] = "none"
    fields = [
        ("document_number", "Rechnungsnummer", 120, 8),
        ("invoice_date", "Rechnungsdatum", 130, 8),
        ("original_due_date", "Ursprüngliche Fälligkeit", 140, 8),
        ("outstanding_amount", "Offener Betrag", 150, 8),
        ("reminder_due_date", "Neue Zahlungsfrist", 160, 8),
        ("reminder_text", "Mahntext", 171, 55),
        ("payment_details", "Bankangaben", 233, 12),
    ]
    for binding, label, y, height in fields:
        items.append(overlay_item(binding, label, "multiline_field", 18, y, 174, height, binding,
                                  font_size=9, document_type="reminder", respect_safe_margins=True))
    template["items"] = items
    return template


def load_reminder_template(settings_repository, invoice: dict) -> dict:
    raw = settings_repository.get(REMINDER_TEMPLATE_KEY, "")
    return parse_reminder_template(raw, invoice)


def parse_reminder_template(raw: str, invoice: dict) -> dict:
    if raw:
        try:
            value = json.loads(raw)
            if isinstance(value, dict) and isinstance(value.get("items"), list):
                return value
        except (ValueError, TypeError):
            pass
        raise ValueError("Die gespeicherte Mahnungsvorlage konnte nicht geladen werden.")
    return default_reminder_template(invoice)


def save_reminder_template(settings_repository, template: dict) -> None:
    valid, message = validate_overlay_template(template)
    if not valid:
        raise ValueError(message)
    settings_repository.set(REMINDER_TEMPLATE_KEY, json.dumps(template, ensure_ascii=False))


def render_reminder_overlay(template: dict, draft, document, customer, settings: dict) -> bytes:
    from app.services.reminder_service import STAGES
    service = PdfService()
    bundle = PdfBundle(document, [], customer, settings, [])
    template = deepcopy(template)
    valid, message = validate_overlay_template(template)
    if not valid:
        raise ValueError(message)
    background = str(template.get("background_cache_image_path", "")).strip()
    if (background and not Path(background).is_file()) or (template.get("background_pdf_path") and not background):
        raise ValueError("Die gespeicherte PDF-Hintergrundvorlage wurde nicht gefunden. Bitte importieren Sie sie erneut.")
    if background:
        try:
            ImageReader(background).getSize()
        except Exception as exc:
            raise ValueError("Die PDF-Hintergrundvorlage konnte nicht geladen werden. Bitte importieren Sie sie erneut.") from exc
    values = {
        "document_title": STAGES[draft.stage],
        "date_location": draft.letter_date.strftime("%d.%m.%Y"),
        "document_number": "Rechnung: " + document.number,
        "invoice_date": "Rechnungsdatum: " + document.date.strftime("%d.%m.%Y"),
        "original_due_date": "Ursprünglich fällig: " + (document.due_date.strftime("%d.%m.%Y") if document.due_date else "Nicht hinterlegt"),
        "outstanding_amount": "Offener Betrag: " + format_chf(draft.amount),
        "reminder_due_date": "Zahlbar bis: " + draft.due_date.strftime("%d.%m.%Y"),
        "reminder_text": draft.text,
        "payment_details": " | ".join(v for v in (settings.get("bank_name", ""), settings.get("iban", "")) if v),
    }
    output = BytesIO()
    pdf = canvas.Canvas(output, pagesize=A4)
    visible = [item for item in template.get("items", []) if item.get("visible", True)]
    planned = plan_projected_overlay_items(visible, template, allow_page_breaks=False)
    safe = overlay_safe_area_mm(template)
    body = next((item for item in planned if item.get("field_binding") == "reminder_text"), None)
    top_mm, bottom_mm = safe["top_mm"], safe["bottom_mm"]
    if body:
        body_left, body_right = float(body["x_mm"]), float(body["x_mm"]) + float(body["width_mm"])
        for item in planned:
            if item is body or item.get("repeat_on_pages") != "all":
                continue
            left = float(item.get("x_mm", 0))
            right = left + float(item.get("width_mm", 0))
            if left >= body_right or right <= body_left:
                continue
            y = float(item.get("y_mm", 0))
            if y < float(body["y_mm"]):
                top_mm = max(top_mm, y + float(item.get("height_mm", 0)) + 3)
            else:
                bottom_mm = min(bottom_mm, y - 3)
        if bottom_mm <= top_mm:
            raise ValueError("Für den Mahntext ist auf Folgeseiten nicht genügend Platz vorhanden.")
    chunks = []
    if body and draft.text:
        rect = service._overlay_inner_rect(body)
        paragraph = Paragraph(service._html(draft.text), service._overlay_text_style(body))
        remaining = [paragraph]
        height = rect["height"]
        continuation_height = max(0, bottom_mm - top_mm) * PdfLayout.MM
        while remaining:
            piece = remaining.pop(0)
            _, natural = piece.wrap(rect["width"], 100000)
            if natural <= height + 0.01:
                chunks.append(piece)
            else:
                split = piece.split(rect["width"], height)
                if not split:
                    if not chunks and height < continuation_height:
                        chunks.append(None)
                        remaining.insert(0, piece)
                    else:
                        raise ValueError("Der Mahntext passt nicht in den verfügbaren Bereich. Bitte vergrössern Sie das Textfeld.")
                else:
                    chunks.append(split[0])
                    remaining = list(split[1:]) + remaining
            height = continuation_height
            if len(chunks) > 100:
                raise ValueError("Der Mahntext ist zu lang.")
    page_count = max(1, len(chunks))
    for page in range(page_count):
        service._draw_overlay_background(pdf, template, *A4)
        for item in sorted(planned, key=lambda entry: float(entry.get("z_index", 10))):
            binding = str(item.get("field_binding", ""))
            if binding == "reminder_text":
                if page < len(chunks) and chunks[page] is not None:
                    rect = service._overlay_inner_rect(item)
                    top = rect["top"] if page == 0 else (A4_HEIGHT_MM - top_mm) * PdfLayout.MM
                    _, height = chunks[page].wrap(rect["width"], 100000)
                    chunks[page].drawOn(pdf, rect["x"], top - height)
                continue
            repeat = str(item.get("repeat_on_pages", "first"))
            if not (repeat == "all" or (repeat == "last" and page == page_count - 1) or (repeat not in {"all", "last"} and page == 0)):
                continue
            if item.get("type") == "image":
                image_path = str(item.get("image_path", "")).strip()
                if not image_path:
                    continue
                if image_path and not Path(image_path).is_file():
                    raise ValueError(f"Das Bild im Bereich «{item.get('label', 'Bild')}» wurde nicht gefunden.")
                try:
                    ImageReader(image_path).getSize()
                except Exception as exc:
                    raise ValueError(f"Das Bild im Bereich «{item.get('label', 'Bild')}» konnte nicht geladen werden.") from exc
                service._draw_overlay_image(pdf, item)
                continue
            value = values.get(binding)
            if value is None:
                value = service._overlay_item_value(bundle, item)
            if value:
                rect = service._overlay_inner_rect(item)
                paragraph = Paragraph(service._html(value), service._overlay_text_style(item))
                _, height = paragraph.wrap(rect["width"], 100000)
                if height > rect["height"] + 0.01:
                    raise ValueError(f"Der Bereich «{item.get('label', 'Text')}» ist zu klein. Bitte vergrössern Sie das Textfeld.")
                paragraph.drawOn(pdf, rect["x"], rect["top"] - height)
        pdf.showPage()
    pdf.save()
    return output.getvalue()
