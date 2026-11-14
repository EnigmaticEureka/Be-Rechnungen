from __future__ import annotations

import json
import re
from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any

from app.models.entities import DOCUMENT_TYPE_INVOICE, DOCUMENT_TYPE_OFFER, Customer, Document
from app.models.repositories import SettingsRepository


TEXT_BLOCKS_KEY = "text_blocks_json"
PDF_TEMPLATES_KEY = "pdf_templates_json"
A4_WIDTH_MM = 210.0
A4_HEIGHT_MM = 297.0
TEMPLATE_MODE_PDF_BACKGROUND = "pdf_background_overlay"
OVERLAY_DEFAULT_SAFE_MARGIN_TOP_MM = 15.0
OVERLAY_DEFAULT_SAFE_MARGIN_BOTTOM_MM = 20.0
OVERLAY_DEFAULT_SAFE_MARGIN_LEFT_MM = 18.0
OVERLAY_DEFAULT_SAFE_MARGIN_RIGHT_MM = 18.0
OVERLAY_DEFAULT_SPACING_AFTER_TOTALS_MM = 6.0
OVERLAY_DEFAULT_SPACING_BETWEEN_TEXT_BLOCKS_MM = 4.0
OVERLAY_DEFAULT_ITEM_PADDING_MM = 2.0
OVERLAY_SCHEMA_VERSION = 8

DOCUMENT_FIELD_BINDINGS: list[tuple[str, str]] = [
    ("document_title", "Dokumenttitel"),
    ("document_number", "Dokumentnummer"),
    ("date_location", "Datum und Ort"),
    ("customer_address", "Empfängeradresse"),
    ("customer_name", "Kundenname"),
    ("customer_number", "Kundennummer"),
    ("your_reference", "Ihre Referenz"),
    ("our_reference", "Unsere Referenz"),
    ("project", "Projekt / Objekt"),
    ("references", "Referenzen"),
    ("intro_text", "Einleitungstext"),
    ("closing_payment_text", "Schlusstext / Zahlungskonditionen"),
    ("footer_text", "Fusszeilentext"),
    ("company_name", "Firmenname"),
    ("company_address", "Firmenangaben"),
    ("positions_table", "Positionstabelle"),
    ("totals_block", "Totalblock"),
]

PLACEHOLDER_HELP = (
    "Verfügbare Platzhalter: {kunde}, {ansprechpartner}, {dokumentnummer}, {datum}, {projekt}, "
    "{kundennummer}, {ihre_referenz}, {unsere_referenz}, {zahlungsfrist}, {firma}"
)

PLACEHOLDER_PATTERN = re.compile(r"\{[a-zA-Z_]+\}")


@dataclass(slots=True)
class TextBlock:
    id: str
    name: str
    category: str
    content: str
    active: bool = True
    description: str = ""


class TemplateService:
    def __init__(self, settings_repository: SettingsRepository) -> None:
        self.settings_repository = settings_repository
        self.ensure_defaults()

    def ensure_defaults(self) -> None:
        if not self.settings_repository.get(TEXT_BLOCKS_KEY):
            self.save_text_blocks(default_text_blocks())
        if not self.settings_repository.get(PDF_TEMPLATES_KEY):
            self.save_templates(default_templates())

    def text_blocks(self, include_inactive: bool = True) -> list[TextBlock]:
        raw = self.settings_repository.get(TEXT_BLOCKS_KEY, "")
        try:
            payload = json.loads(raw) if raw else []
        except json.JSONDecodeError:
            payload = []
        blocks = [
            TextBlock(
                id=str(block.get("id", "")),
                name=str(block.get("name", "")),
                category=str(block.get("category", "Allgemein")),
                content=str(block.get("content", "")),
                active=bool(block.get("active", True)),
                description=str(block.get("description", "")),
            )
            for block in payload
            if isinstance(block, dict) and block.get("id")
        ]
        if not blocks:
            blocks = default_text_blocks()
        else:
            existing_ids = {block.id for block in blocks}
            required_new_defaults = {"invoice_closing_payment", "offer_closing_payment"}
            blocks.extend(block for block in default_text_blocks() if block.id in required_new_defaults and block.id not in existing_ids)
        return blocks if include_inactive else [block for block in blocks if block.active]

    def save_text_blocks(self, blocks: list[TextBlock]) -> None:
        payload = [asdict(block) for block in blocks]
        self.settings_repository.set(TEXT_BLOCKS_KEY, json.dumps(payload, ensure_ascii=False, indent=2))

    def reset_text_blocks(self) -> None:
        self.save_text_blocks(default_text_blocks())
        self._sync_legacy_text_settings()

    def save_text_block(self, block: TextBlock) -> None:
        blocks = self.text_blocks()
        for index, existing in enumerate(blocks):
            if existing.id == block.id:
                blocks[index] = block
                break
        else:
            blocks.append(block)
        self.save_text_blocks(blocks)
        self._sync_legacy_text_settings()

    def delete_text_block(self, block_id: str) -> None:
        blocks = [block for block in self.text_blocks() if block.id != block_id]
        self.save_text_blocks(blocks)
        self._sync_legacy_text_settings()

    def deactivate_text_block(self, block_id: str) -> None:
        blocks = self.text_blocks()
        for block in blocks:
            if block.id == block_id:
                block.active = False
        self.save_text_blocks(blocks)
        self._sync_legacy_text_settings()

    def text_block(self, block_id: str | None) -> TextBlock | None:
        if not block_id:
            return None
        for block in self.text_blocks():
            if block.id == block_id:
                return block
        return None

    def text_content(self, block_id: str | None, fallback: str = "") -> str:
        block = self.text_block(block_id)
        return block.content if block and block.active else fallback

    def templates(self) -> dict[str, Any]:
        raw = self.settings_repository.get(PDF_TEMPLATES_KEY, "")
        try:
            payload = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            payload = {}
        defaults = default_templates()
        merged = deepcopy(defaults)
        for key, value in payload.items():
            if isinstance(value, dict) and key in merged:
                merged[key].update(value)
                if "items" in value and "overlay_schema_version" not in value:
                    merged[key]["overlay_schema_version"] = 0
        for key, template in merged.items():
            ensure_visual_blocks(template, key)
            ensure_overlay_items(template, key)
        return merged

    def template_for(self, document_type: str) -> dict[str, Any]:
        return self.templates()["invoice" if document_type == DOCUMENT_TYPE_INVOICE else "offer"]

    def save_templates(self, templates: dict[str, Any]) -> None:
        self.settings_repository.set(PDF_TEMPLATES_KEY, json.dumps(templates, ensure_ascii=False, indent=2))

    def save_template(self, key: str, template: dict[str, Any]) -> None:
        templates = self.templates()
        templates[key] = template
        self.save_templates(templates)

    def reset_templates(self) -> None:
        self.save_templates(default_templates())

    def document_defaults(self, document_type: str) -> tuple[str, str, str]:
        template = self.template_for(document_type)
        if document_type == DOCUMENT_TYPE_INVOICE:
            intro = self._section_text(template, "intro", "invoice_intro")
            closing = self.text_content(
                "invoice_closing_payment",
                combined_closing_payment_text(
                    self._section_text(template, "payment_terms", "invoice_terms"),
                    self._section_text(template, "closing", "invoice_closing"),
                ),
            )
        else:
            intro = self._section_text(template, "intro", "offer_intro")
            validity = self._section_text(template, "validity", "offer_validity")
            terms = self._section_text(template, "payment_terms", "offer_terms")
            closing = self.text_content(
                "offer_closing_payment",
                combined_closing_payment_text(
                    combined_closing_payment_text(validity, terms),
                    self._section_text(template, "closing", "offer_closing"),
                ),
            )
        return intro, "", closing

    def validate_template(self, template: dict[str, Any]) -> tuple[bool, str]:
        if template.get("mode") == TEMPLATE_MODE_PDF_BACKGROUND:
            ensure_overlay_items(template, "invoice" if template.get("name") == "Rechnungsvorlage" else "offer")
            return validate_overlay_template(template)
        ensure_visual_blocks(template, "invoice" if template.get("name") == "Rechnungsvorlage" else "offer")
        sync_layout_from_blocks(template)
        valid, message = validate_visual_blocks(template)
        if not valid:
            return False, message
        layout = template.get("layout", {})
        sections = template.get("sections", [])
        section_ids = [section.get("id") for section in sections]
        required = {"recipient", "title", "positions", "totals"}
        if not required.issubset(set(section_ids)):
            return False, "Die Vorlage kann nicht gespeichert werden, weil sich wichtige Bereiche überschneiden."
        for section in sections:
            if section.get("id") in required and not section.get("visible", True):
                return False, "Die Vorlage kann nicht gespeichert werden, weil sich wichtige Bereiche überschneiden."
        if section_ids.index("positions") > section_ids.index("totals"):
            return False, "Diese Anordnung ist nicht möglich, weil wichtige Bereiche der Rechnung geschützt sind."
        try:
            address_x = float(layout.get("recipient_x", 112))
            address_y = float(layout.get("recipient_y", 238))
            title_y = float(layout.get("title_y", 207))
            reference_y = float(layout.get("reference_y", 178))
            table_y = float(layout.get("table_y", 155))
            footer_y = float(layout.get("footer_y", 14))
            bottom_margin = float(layout.get("bottom_margin", 35))
        except (TypeError, ValueError):
            return False, "Die Vorlage kann nicht gespeichert werden, weil sich wichtige Bereiche überschneiden."
        if not 95 <= address_x <= 135 or not 215 <= address_y <= 255:
            return False, "Die Vorlage kann nicht gespeichert werden, weil sich wichtige Bereiche überschneiden."
        if not 175 <= title_y <= 220 or not 145 <= reference_y <= 190:
            return False, "Die Vorlage kann nicht gespeichert werden, weil sich wichtige Bereiche überschneiden."
        if not 120 <= table_y <= 170 or table_y >= reference_y:
            return False, "Die Vorlage kann nicht gespeichert werden, weil sich wichtige Bereiche überschneiden."
        if footer_y < 8 or footer_y + 12 >= bottom_margin:
            return False, "Die Vorlage kann nicht gespeichert werden, weil sich wichtige Bereiche überschneiden."
        return True, ""

    def _section_text(self, template: dict[str, Any], section_id: str, fallback_block_id: str) -> str:
        section = section_by_id(template, section_id)
        block_id = section.get("text_block_id") if section else fallback_block_id
        fallback = self.text_content(fallback_block_id, default_block_content(fallback_block_id))
        return self.text_content(block_id, fallback)

    def _sync_legacy_text_settings(self) -> None:
        # Existing code and old databases use these simple keys; keep them in sync for compatibility.
        values = {
            "invoice_intro": self.text_content("invoice_intro"),
            "invoice_terms": self.text_content("invoice_terms"),
            "invoice_closing": self.text_content("invoice_closing"),
            "invoice_closing_payment": self.text_content("invoice_closing_payment"),
            "offer_intro": self.text_content("offer_intro"),
            "offer_closing": self.text_content("offer_closing"),
            "offer_closing_payment": self.text_content("offer_closing_payment"),
            "footer_text": self.text_content("general_footer", self.settings_repository.get("footer_text", "")),
        }
        self.settings_repository.set_many(values)


def section_by_id(template: dict[str, Any], section_id: str) -> dict[str, Any] | None:
    for section in template.get("sections", []):
        if section.get("id") == section_id:
            return section
    return None


def block_by_id(template: dict[str, Any], block_id: str) -> dict[str, Any] | None:
    for block in template.get("blocks", []):
        if block.get("id") == block_id:
            return block
    return None


def default_block_content(block_id: str) -> str:
    for block in default_text_blocks():
        if block.id == block_id:
            return block.content
    return ""


def combined_closing_payment_text(payment_terms: str = "", closing_text: str = "") -> str:
    return "\n\n".join(part.strip() for part in [payment_terms, closing_text] if part and part.strip())


def render_placeholders(text: str, document: Document, customer: Customer | None, settings: dict[str, str]) -> str:
    values = {
        "{kunde}": customer.display_name if customer else "",
        "{ansprechpartner}": customer.contact_person if customer else "",
        "{dokumentnummer}": document.number,
        "{datum}": german_date(document.date),
        "{projekt}": document.project,
        "{kundennummer}": customer.customer_number if customer else "",
        "{ihre_referenz}": document.your_reference,
        "{unsere_referenz}": document.our_reference,
        "{zahlungsfrist}": german_date(document.due_date) if document.due_date else "",
        "{firma}": settings.get("company_name", ""),
    }
    return PLACEHOLDER_PATTERN.sub(lambda match: values.get(match.group(0), match.group(0)), text)


def german_date(value: date | None) -> str:
    if not value:
        return ""
    months = [
        "Januar",
        "Februar",
        "März",
        "April",
        "Mai",
        "Juni",
        "Juli",
        "August",
        "September",
        "Oktober",
        "November",
        "Dezember",
    ]
    return f"{value.day}. {months[value.month - 1]} {value.year}"


def default_text_blocks() -> list[TextBlock]:
    return [
        TextBlock("invoice_intro", "Rechnung Einleitung", "Rechnung", "Sehr geehrte Damen und Herren\nWir erlauben uns, Ihnen wie folgt in Rechnung zu stellen:"),
        TextBlock("invoice_terms", "Rechnung Zahlungskonditionen", "Rechnung", "Zahlbar rein netto innerhalb von 15 Tagen."),
        TextBlock("invoice_closing", "Rechnung Schlusstext", "Rechnung", "Bei Fragen stehen wir Ihnen gerne zur Verfügung.\n\nIch grüsse Sie freundlich"),
        TextBlock(
            "invoice_closing_payment",
            "Rechnung Schlusstext / Zahlungskonditionen",
            "Rechnung",
            "Zahlungskonditionen: Zahlbar rein netto innerhalb von 15 Tagen.\nBei Fragen stehen wir Ihnen gerne zur Verfügung.\n\nIch grüsse Sie freundlich",
        ),
        TextBlock("invoice_footer", "Rechnung Fusszeilentext", "Rechnung", ""),
        TextBlock("invoice_reminder", "Mahnhinweis", "Rechnung", "", False, "Für eine spätere Mahnfunktion vorbereitet."),
        TextBlock("offer_intro", "Offerte Einleitung", "Offerte", "Sehr geehrte Damen und Herren\nBesten Dank für Ihre Anfrage. Gerne unterbreiten wir Ihnen folgende Offerte:"),
        TextBlock("offer_validity", "Offerte Gültigkeit", "Offerte", "Diese Offerte ist 30 Tage gültig."),
        TextBlock("offer_terms", "Offerte Zahlungskonditionen", "Offerte", ""),
        TextBlock("offer_closing", "Offerte Schlusstext", "Offerte", "Bei Fragen stehen wir Ihnen gerne zur Verfügung.\n\nIch grüsse Sie freundlich"),
        TextBlock(
            "offer_closing_payment",
            "Offerte Schlusstext / Zahlungskonditionen",
            "Offerte",
            "Diese Offerte ist 30 Tage gültig.\nBei Fragen stehen wir Ihnen gerne zur Verfügung.\n\nIch grüsse Sie freundlich",
        ),
        TextBlock("offer_footer", "Offerte Fusszeilentext", "Offerte", ""),
        TextBlock("general_greeting", "Freundliche Grussformel", "Allgemein", "Ich grüsse Sie freundlich"),
        TextBlock("general_delivery", "Hinweis zu Lieferterminen", "Allgemein", "Liefertermine erfolgen nach Absprache und Materialverfügbarkeit."),
        TextBlock("general_site_work", "Hinweis zu bauseitigen Arbeiten", "Allgemein", "Bauseitige Vorbereitungsarbeiten sind nicht Bestandteil dieser Offerte."),
        TextBlock("general_material_prices", "Hinweis zu Materialpreisen", "Allgemein", "Materialpreise können sich je nach Verfügbarkeit ändern."),
        TextBlock("general_extra", "Individueller Zusatztext", "Allgemein", ""),
        TextBlock("general_footer", "Allgemeiner Fusszeilentext", "Allgemein", ""),
    ]


def default_templates() -> dict[str, Any]:
    layout = {
        "left_margin": 18,
        "right_margin": 18,
        "top_margin": 16,
        "bottom_margin": 35,
        "recipient_x": 112,
        "recipient_y": 238,
        "title_x": 18,
        "title_y": 207,
        "reference_x": 18,
        "reference_y": 178,
        "table_y": 155,
        "footer_y": 14,
        "section_spacing": 4,
    }
    return {
        "invoice": {
            "name": "Rechnungsvorlage",
            "mode": TEMPLATE_MODE_PDF_BACKGROUND,
            "background_pdf_path": "",
            "background_cache_image_path": "",
            "background_page_index": 0,
            "overlay_schema_version": OVERLAY_SCHEMA_VERSION,
            "page_width_mm": A4_WIDTH_MM,
            "page_height_mm": A4_HEIGHT_MM,
            "safe_margin_top_mm": OVERLAY_DEFAULT_SAFE_MARGIN_TOP_MM,
            "safe_margin_bottom_mm": OVERLAY_DEFAULT_SAFE_MARGIN_BOTTOM_MM,
            "safe_margin_left_mm": OVERLAY_DEFAULT_SAFE_MARGIN_LEFT_MM,
            "safe_margin_right_mm": OVERLAY_DEFAULT_SAFE_MARGIN_RIGHT_MM,
            "spacing_after_totals_mm": OVERLAY_DEFAULT_SPACING_AFTER_TOTALS_MM,
            "spacing_between_text_blocks_mm": OVERLAY_DEFAULT_SPACING_BETWEEN_TEXT_BLOCKS_MM,
            "show_safe_area_guides": True,
            "items": default_overlay_items("invoice"),
            "layout": deepcopy(layout),
            "logo": default_logo_config(),
            "sections": default_sections("invoice"),
            "blocks": default_visual_blocks("invoice"),
        },
        "offer": {
            "name": "Offertenvorlage",
            "mode": TEMPLATE_MODE_PDF_BACKGROUND,
            "background_pdf_path": "",
            "background_cache_image_path": "",
            "background_page_index": 0,
            "overlay_schema_version": OVERLAY_SCHEMA_VERSION,
            "page_width_mm": A4_WIDTH_MM,
            "page_height_mm": A4_HEIGHT_MM,
            "safe_margin_top_mm": OVERLAY_DEFAULT_SAFE_MARGIN_TOP_MM,
            "safe_margin_bottom_mm": OVERLAY_DEFAULT_SAFE_MARGIN_BOTTOM_MM,
            "safe_margin_left_mm": OVERLAY_DEFAULT_SAFE_MARGIN_LEFT_MM,
            "safe_margin_right_mm": OVERLAY_DEFAULT_SAFE_MARGIN_RIGHT_MM,
            "spacing_after_totals_mm": OVERLAY_DEFAULT_SPACING_AFTER_TOTALS_MM,
            "spacing_between_text_blocks_mm": OVERLAY_DEFAULT_SPACING_BETWEEN_TEXT_BLOCKS_MM,
            "show_safe_area_guides": True,
            "items": default_overlay_items("offer"),
            "layout": deepcopy(layout),
            "logo": default_logo_config(),
            "sections": default_sections("offer"),
            "blocks": default_visual_blocks("offer"),
        },
    }


def default_logo_config() -> dict[str, Any]:
    return {
        "logo_path": "",
        "logo_visible": False,
        "logo_width": 35,
        "logo_height": 20,
        "logo_alignment": "links",
        "optional_image_path": "",
        "optional_image_visible": False,
        "optional_image_width": 25,
        "optional_image_height": 18,
        "optional_image_alignment": "rechts",
    }


def default_overlay_items(template_key: str) -> list[dict[str, Any]]:
    title = "Rechnung 425.235" if template_key == "invoice" else "Offerte OFF-2026-0001"
    intro_block = f"{template_key}_intro"
    closing_block = f"{template_key}_closing_payment"
    footer_block = f"{template_key}_footer"
    return [
        overlay_item("company_header", "Kopfbereich / Firmenangaben", "multiline_field", 58, 15, 94, 32, "company_address", font_size=7.3, alignment="zentriert", repeat_on_pages="first"),
        overlay_item("customer_address", "Empfängeradresse", "multiline_field", 112, 55, 76, 34, "customer_address", font_size=10.0, repeat_on_pages="first"),
        overlay_item("document_title", "Dokumenttitel", "field", 18, 88, 92, 12, "document_title", font_size=17.0, bold=True, static_text=title, repeat_on_pages="first"),
        overlay_item("date_location", "Datum und Ort", "field", 18, 105, 82, 8, "date_location", font_size=9.0, repeat_on_pages="first"),
        overlay_item("references", "Referenzen", "multiline_field", 18, 119, 92, 24, "references", font_size=8.8, repeat_on_pages="first"),
        overlay_item("intro_text", "Einleitungstext", "multiline_field", 18, 135, 174, 9, "intro_text", font_size=8.5, repeat_on_pages="first", standard_text_id=intro_block),
        overlay_item(
            "positions_table",
            "Positionstabelle",
            "table",
            18,
            145,
            174,
            76,
            "positions_table",
            font_size=8.0,
            repeat_on_pages="all",
            flow_role="table",
            show_intro_in_table=False,
            continuation_table_y_mm=22,
        ),
        overlay_item("totals_block", "Totalblock", "totals", 18, 223, 174, 28, "totals_block", font_size=8.7, repeat_on_pages="last", flow_role="after_table"),
        overlay_item(
            "closing_payment_text",
            "Schlusstext / Zahlungskonditionen",
            "multiline_field",
            18,
            254,
            132,
            28,
            "closing_payment_text",
            font_size=8.5,
            repeat_on_pages="last",
            flow_role="after_table",
            standard_text_id=closing_block,
        ),
        overlay_item("footer_text", "Fusszeilentext", "multiline_field", 45, 276, 122, 13, "footer_text", font_size=7.0, alignment="zentriert", repeat_on_pages="all", standard_text_id=footer_block),
    ]


def overlay_item(
    item_id: str,
    label: str,
    item_type: str,
    x_mm: float,
    y_mm: float,
    width_mm: float,
    height_mm: float,
    field_binding: str = "",
    *,
    font_size: float = 9.0,
    alignment: str = "links",
    bold: bool = False,
    italic: bool = False,
    color: str = "#222222",
    static_text: str = "",
    image_path: str = "",
    z_index: int = 10,
    document_type: str = "",
    standard_text_id: str = "",
    repeat_on_pages: str = "first",
    flow_role: str = "none",
    show_intro_in_table: bool | None = None,
    continuation_table_y_mm: float | None = None,
    respect_safe_margins: bool | None = None,
    spacing_before_mm: float = 0.0,
    spacing_after_mm: float = 0.0,
    padding_mm: float = OVERLAY_DEFAULT_ITEM_PADDING_MM,
) -> dict[str, Any]:
    item = {
        "id": item_id,
        "document_type": document_type,
        "type": item_type,
        "label": label,
        "visible": True,
        "x_mm": float(x_mm),
        "y_mm": float(y_mm),
        "width_mm": float(width_mm),
        "height_mm": float(height_mm),
        "z_index": int(z_index),
        "font_family": "Helvetica",
        "font_size": float(font_size),
        "bold": bool(bold),
        "italic": bool(italic),
        "color": color,
        "alignment": alignment,
        "field_binding": field_binding,
        "standard_text_id": standard_text_id,
        "repeat_on_pages": repeat_on_pages,
        "flow_role": flow_role,
        "static_text": static_text,
        "image_path": image_path,
        "spacing_before_mm": float(spacing_before_mm),
        "spacing_after_mm": float(spacing_after_mm),
        "padding_mm": float(padding_mm),
    }
    if show_intro_in_table is not None:
        item["show_intro_in_table"] = bool(show_intro_in_table)
    if continuation_table_y_mm is not None:
        item["continuation_table_y_mm"] = float(continuation_table_y_mm)
    if respect_safe_margins is not None:
        item["respect_safe_margins"] = bool(respect_safe_margins)
    return item


def ensure_overlay_items(template: dict[str, Any], template_key: str) -> None:
    template.setdefault("mode", TEMPLATE_MODE_PDF_BACKGROUND)
    template.setdefault("background_pdf_path", "")
    template.setdefault("background_cache_image_path", "")
    template.setdefault("background_page_index", 0)
    template.setdefault("page_width_mm", A4_WIDTH_MM)
    template.setdefault("page_height_mm", A4_HEIGHT_MM)
    _normalise_overlay_template_settings(template)
    if "items" not in template or not isinstance(template.get("items"), list):
        template["items"] = default_overlay_items(template_key)
        template["overlay_schema_version"] = OVERLAY_SCHEMA_VERSION
    else:
        try:
            schema_version = int(template.get("overlay_schema_version", 0) or 0)
        except (TypeError, ValueError):
            schema_version = 0
        if schema_version < 2:
            existing_ids = {str(item.get("id", "")) for item in template.get("items", []) if isinstance(item, dict)}
            for default_item in default_overlay_items(template_key):
                if default_item["id"] not in existing_ids:
                    template["items"].append(default_item)
            template["overlay_schema_version"] = 2
        if schema_version < 3:
            _migrate_overlay_schema_v3(template)
            template["overlay_schema_version"] = 3
        if schema_version < 4:
            _migrate_overlay_schema_v4(template, template_key)
            template["overlay_schema_version"] = 4
        if schema_version < 5:
            template["overlay_schema_version"] = 5
        if schema_version < 6:
            template["overlay_schema_version"] = OVERLAY_SCHEMA_VERSION
        if schema_version < 7:
            template["overlay_schema_version"] = OVERLAY_SCHEMA_VERSION
        if schema_version < 8:
            template["overlay_schema_version"] = OVERLAY_SCHEMA_VERSION
    for index, item in enumerate(template.get("items", [])):
        if isinstance(item, dict):
            _normalise_overlay_item(item, index, template_key)
    for item in template.get("items", []):
        if item.get("field_binding") in {"payment_terms", "closing_text"}:
            item["visible"] = False


def _normalise_overlay_template_settings(template: dict[str, Any]) -> None:
    numeric_defaults = {
        "safe_margin_top_mm": OVERLAY_DEFAULT_SAFE_MARGIN_TOP_MM,
        "safe_margin_bottom_mm": OVERLAY_DEFAULT_SAFE_MARGIN_BOTTOM_MM,
        "safe_margin_left_mm": OVERLAY_DEFAULT_SAFE_MARGIN_LEFT_MM,
        "safe_margin_right_mm": OVERLAY_DEFAULT_SAFE_MARGIN_RIGHT_MM,
        "spacing_after_totals_mm": OVERLAY_DEFAULT_SPACING_AFTER_TOTALS_MM,
        "spacing_between_text_blocks_mm": OVERLAY_DEFAULT_SPACING_BETWEEN_TEXT_BLOCKS_MM,
    }
    for key, default in numeric_defaults.items():
        if key not in template:
            template[key] = default
            continue
        try:
            template[key] = float(template.get(key, default))
        except (TypeError, ValueError):
            template[key] = default
    template["show_safe_area_guides"] = bool(template.get("show_safe_area_guides", True))


def validate_overlay_template(template: dict[str, Any]) -> tuple[bool, str]:
    try:
        safe_top = float(template.get("safe_margin_top_mm", OVERLAY_DEFAULT_SAFE_MARGIN_TOP_MM))
        safe_bottom = float(template.get("safe_margin_bottom_mm", OVERLAY_DEFAULT_SAFE_MARGIN_BOTTOM_MM))
        safe_left = float(template.get("safe_margin_left_mm", OVERLAY_DEFAULT_SAFE_MARGIN_LEFT_MM))
        safe_right = float(template.get("safe_margin_right_mm", OVERLAY_DEFAULT_SAFE_MARGIN_RIGHT_MM))
    except (TypeError, ValueError):
        return False, "Der Mindestabstand ist ungültig. Bitte wählen Sie einen sinnvollen Wert."
    if safe_top < 0 or safe_bottom < 0 or safe_top + safe_bottom > A4_HEIGHT_MM - 70:
        return False, "Der Mindestabstand ist ungültig. Bitte wählen Sie einen sinnvollen Wert."
    if safe_left < 0 or safe_right < 0 or safe_left + safe_right > A4_WIDTH_MM - 40:
        return False, "Der Mindestabstand ist ungültig. Bitte wählen Sie einen sinnvollen Wert."
    items = [item for item in template.get("items", []) if isinstance(item, dict) and item.get("visible", True)]
    footer = next((item for item in items if str(item.get("field_binding", "")) == "footer_text"), None)
    content_bottom = A4_HEIGHT_MM - safe_bottom
    if footer:
        try:
            footer_y = float(footer.get("y_mm", A4_HEIGHT_MM - 22))
        except (TypeError, ValueError):
            return False, "Die Fusszeile überschneidet sich mit dem Inhaltsbereich."
        content_bottom = min(content_bottom, footer_y - 6.0)
    if content_bottom <= safe_top + 50:
        return False, "Die Fusszeile überschneidet sich mit dem Inhaltsbereich."
    address = next((item for item in items if str(item.get("field_binding", "")) == "customer_address"), None)
    if address and not _overlay_item_inside_page(address):
        return False, "Der Adressblock liegt ausserhalb des sichtbaren Bereichs."
    protected_bindings = {"customer_address", "document_title", "date_location", "references", "positions_table", "totals_block"}
    for item in items:
        binding = str(item.get("field_binding", ""))
        if binding in protected_bindings and not _overlay_item_inside_page(item):
            return False, "Ein oder mehrere Elemente liegen ausserhalb des sicheren Seitenbereichs."
    table = next((item for item in items if str(item.get("field_binding", "")) == "positions_table"), None)
    if table:
        try:
            table_y = float(table.get("y_mm", 145))
        except (TypeError, ValueError):
            return False, "Der Tabellenbeginn liegt zu weit unten."
        if table_y < safe_top or table_y >= content_bottom - 12:
            return False, "Der Tabellenbeginn liegt zu weit unten."
    return True, ""


def _overlay_item_inside_page(item: dict[str, Any]) -> bool:
    try:
        x = float(item.get("x_mm", 0))
        y = float(item.get("y_mm", 0))
        width = float(item.get("width_mm", 0))
        height = float(item.get("height_mm", 0))
    except (TypeError, ValueError):
        return False
    return x >= 0 and y >= 0 and width > 0 and height > 0 and x + width <= A4_WIDTH_MM and y + height <= A4_HEIGHT_MM


def _normalise_overlay_item(item: dict[str, Any], index: int = 0, template_key: str = "") -> None:
    item.setdefault("id", f"item_{index}")
    item.setdefault("document_type", template_key)
    if not item.get("document_type"):
        item["document_type"] = template_key
    item.setdefault("type", "field")
    item.setdefault("label", str(item.get("id", "Element")))
    item.setdefault("visible", True)
    item.setdefault("z_index", index + 10)
    item.setdefault("font_family", "Helvetica")
    item.setdefault("font_size", 9.0)
    item.setdefault("bold", False)
    item.setdefault("italic", False)
    item.setdefault("color", "#222222")
    item.setdefault("alignment", "links")
    item.setdefault("field_binding", "")
    if not item.get("standard_text_id"):
        item["standard_text_id"] = _standard_text_id_for_binding(template_key, str(item.get("field_binding", "")))
    if not item.get("repeat_on_pages"):
        item["repeat_on_pages"] = _repeat_for_binding(str(item.get("field_binding", "")))
    if not item.get("flow_role"):
        item["flow_role"] = _flow_role_for_binding(str(item.get("field_binding", "")))
    if "respect_safe_margins" not in item:
        item["respect_safe_margins"] = True
    if is_forced_safe_margin_binding(str(item.get("field_binding", ""))):
        item["respect_safe_margins"] = True
    if str(item.get("field_binding", "")) == "positions_table":
        item.setdefault("show_intro_in_table", False)
        item.setdefault("continuation_table_y_mm", 22.0)
    item.setdefault("static_text", "")
    item.setdefault("image_path", "")
    item.setdefault("spacing_before_mm", 0.0)
    item.setdefault("spacing_after_mm", 0.0)
    item.setdefault("padding_mm", OVERLAY_DEFAULT_ITEM_PADDING_MM)
    for key in [
        "x_mm",
        "y_mm",
        "width_mm",
        "height_mm",
        "font_size",
        "spacing_before_mm",
        "spacing_after_mm",
        "padding_mm",
    ]:
        try:
            item[key] = float(item.get(key, 0))
        except (TypeError, ValueError):
            item[key] = 0.0
    item["width_mm"] = max(4.0, min(item["width_mm"] or 30.0, A4_WIDTH_MM))
    item["height_mm"] = max(3.0, min(item["height_mm"] or 8.0, A4_HEIGHT_MM))
    item["x_mm"] = max(0.0, min(item["x_mm"], A4_WIDTH_MM - item["width_mm"]))
    item["y_mm"] = max(0.0, min(item["y_mm"], A4_HEIGHT_MM - item["height_mm"]))
    item["spacing_before_mm"] = max(0.0, min(item["spacing_before_mm"], 80.0))
    item["spacing_after_mm"] = max(0.0, min(item["spacing_after_mm"], 80.0))
    item["padding_mm"] = max(0.0, min(item["padding_mm"], 20.0))
    if "continuation_table_y_mm" in item:
        try:
            item["continuation_table_y_mm"] = max(0.0, min(float(item.get("continuation_table_y_mm", 22.0)), A4_HEIGHT_MM))
        except (TypeError, ValueError):
            item["continuation_table_y_mm"] = 22.0


def _migrate_overlay_schema_v3(template: dict[str, Any]) -> None:
    table_items = [
        item
        for item in template.get("items", [])
        if isinstance(item, dict) and str(item.get("field_binding", "")) == "positions_table"
    ]
    for item in table_items:
        item.setdefault("show_intro_in_table", True)
        item.setdefault("continuation_table_y_mm", 22.0)
    if not any(item.get("visible", True) and item.get("show_intro_in_table", True) for item in table_items):
        return
    for item in template.get("items", []):
        if isinstance(item, dict) and str(item.get("field_binding", "")) == "intro_text":
            item["visible"] = False


def _migrate_overlay_schema_v4(template: dict[str, Any], template_key: str) -> None:
    table_items = [
        item
        for item in template.get("items", [])
        if isinstance(item, dict) and str(item.get("field_binding", "")) == "positions_table"
    ]
    for item in table_items:
        item["show_intro_in_table"] = False
        if str(item.get("standard_text_id", "")) == f"{template_key}_intro":
            item["standard_text_id"] = ""
        item.setdefault("continuation_table_y_mm", 22.0)
    _ensure_separate_intro_overlay_item(template, template_key, table_items[0] if table_items else None)


def _ensure_separate_intro_overlay_item(template: dict[str, Any], template_key: str, table_item: dict[str, Any] | None) -> None:
    intro_items = [
        item
        for item in template.get("items", [])
        if isinstance(item, dict) and str(item.get("field_binding", "")) == "intro_text"
    ]
    if intro_items:
        if not any(item.get("visible", True) for item in intro_items):
            intro_items[0]["visible"] = True
        for item in intro_items:
            if not item.get("standard_text_id"):
                item["standard_text_id"] = f"{template_key}_intro"
        return
    try:
        table_x = float(table_item.get("x_mm", 18)) if table_item else 18.0
        table_y = float(table_item.get("y_mm", 145)) if table_item else 145.0
        table_width = float(table_item.get("width_mm", 174)) if table_item else 174.0
    except (TypeError, ValueError):
        table_x, table_y, table_width = 18.0, 145.0, 174.0
    existing_ids = {
        str(item.get("id", ""))
        for item in template.get("items", [])
        if isinstance(item, dict)
    }
    intro_id = _unique_overlay_item_id("intro_text", existing_ids)
    template.setdefault("items", []).append(
        overlay_item(
            intro_id,
            "Einleitungstext",
            "multiline_field",
            table_x,
            max(0.0, table_y - 10.0),
            table_width,
            9,
            "intro_text",
            font_size=8.5,
            repeat_on_pages="first",
            standard_text_id=f"{template_key}_intro",
        )
    )


def _unique_overlay_item_id(base_id: str, existing_ids: set[str]) -> str:
    if base_id not in existing_ids:
        return base_id
    counter = 2
    while f"{base_id}_{counter}" in existing_ids:
        counter += 1
    return f"{base_id}_{counter}"


def _standard_text_id_for_binding(template_key: str, binding: str) -> str:
    if binding == "intro_text":
        return f"{template_key}_intro" if template_key in {"invoice", "offer"} else ""
    if binding == "closing_payment_text":
        return f"{template_key}_closing_payment" if template_key in {"invoice", "offer"} else ""
    if binding == "footer_text":
        return f"{template_key}_footer" if template_key in {"invoice", "offer"} else ""
    return ""


def _repeat_for_binding(binding: str) -> str:
    if binding in {"positions_table", "footer_text"}:
        return "all"
    if binding in {"totals_block", "closing_payment_text"}:
        return "last"
    return "first"


def _flow_role_for_binding(binding: str) -> str:
    if binding == "positions_table":
        return "table"
    if binding in {"totals_block", "closing_payment_text"}:
        return "after_table"
    return "none"


def is_forced_safe_margin_binding(binding: str) -> bool:
    return binding in {"positions_table", "totals_block", "closing_payment_text"}


def overlay_item_respects_safe_margins(item: dict[str, Any]) -> bool:
    binding = str(item.get("field_binding", ""))
    if is_forced_safe_margin_binding(binding):
        return True
    return bool(item.get("respect_safe_margins", True))


def overlay_item_spacing_before_mm(item: dict[str, Any] | None) -> float:
    if not item:
        return 0.0
    try:
        return max(0.0, min(float(item.get("spacing_before_mm", 0.0)), 80.0))
    except (TypeError, ValueError):
        return 0.0


def overlay_item_spacing_after_mm(item: dict[str, Any] | None) -> float:
    if not item:
        return 0.0
    try:
        return max(0.0, min(float(item.get("spacing_after_mm", 0.0)), 80.0))
    except (TypeError, ValueError):
        return 0.0


def overlay_item_padding_mm(item: dict[str, Any] | None) -> float:
    if not item:
        return OVERLAY_DEFAULT_ITEM_PADDING_MM
    try:
        return max(0.0, min(float(item.get("padding_mm", OVERLAY_DEFAULT_ITEM_PADDING_MM)), 20.0))
    except (TypeError, ValueError):
        return OVERLAY_DEFAULT_ITEM_PADDING_MM


def overlay_safe_area_mm(template: dict[str, Any], content_top_mm: float | None = None, content_bottom_mm: float | None = None) -> dict[str, float]:
    try:
        top = float(template.get("safe_margin_top_mm", OVERLAY_DEFAULT_SAFE_MARGIN_TOP_MM))
    except (TypeError, ValueError):
        top = OVERLAY_DEFAULT_SAFE_MARGIN_TOP_MM
    try:
        bottom = A4_HEIGHT_MM - float(template.get("safe_margin_bottom_mm", OVERLAY_DEFAULT_SAFE_MARGIN_BOTTOM_MM))
    except (TypeError, ValueError):
        bottom = A4_HEIGHT_MM - OVERLAY_DEFAULT_SAFE_MARGIN_BOTTOM_MM
    try:
        left = float(template.get("safe_margin_left_mm", OVERLAY_DEFAULT_SAFE_MARGIN_LEFT_MM))
    except (TypeError, ValueError):
        left = OVERLAY_DEFAULT_SAFE_MARGIN_LEFT_MM
    try:
        right = A4_WIDTH_MM - float(template.get("safe_margin_right_mm", OVERLAY_DEFAULT_SAFE_MARGIN_RIGHT_MM))
    except (TypeError, ValueError):
        right = A4_WIDTH_MM - OVERLAY_DEFAULT_SAFE_MARGIN_RIGHT_MM
    if content_top_mm is not None:
        top = float(content_top_mm)
    if content_bottom_mm is not None:
        bottom = float(content_bottom_mm)
    top = max(0.0, min(top, A4_HEIGHT_MM - 3.0))
    bottom = max(top + 3.0, min(bottom, A4_HEIGHT_MM))
    left = max(0.0, min(left, A4_WIDTH_MM - 4.0))
    right = max(left + 4.0, min(right, A4_WIDTH_MM))
    return {"top_mm": top, "bottom_mm": bottom, "left_mm": left, "right_mm": right}


def project_overlay_item_geometry(
    item: dict[str, Any],
    template: dict[str, Any],
    *,
    content_top_mm: float | None = None,
    content_bottom_mm: float | None = None,
    y_mm: float | None = None,
    height_mm: float | None = None,
) -> dict[str, float]:
    geometry = {
        "x_mm": float(item.get("x_mm", 0.0)),
        "y_mm": float(item.get("y_mm", 0.0) if y_mm is None else y_mm),
        "width_mm": max(4.0, float(item.get("width_mm", 10.0))),
        "height_mm": max(3.0, float(item.get("height_mm", 8.0) if height_mm is None else height_mm)),
    }
    if not overlay_item_respects_safe_margins(item):
        return {key: round(value, 1) for key, value in geometry.items()}
    safe = overlay_safe_area_mm(template, content_top_mm, content_bottom_mm)
    usable_width = max(4.0, safe["right_mm"] - safe["left_mm"])
    usable_height = max(3.0, safe["bottom_mm"] - safe["top_mm"])
    # Respect the user's horizontal layout choice. Safe margins may shift an
    # element left/right, and only shrink it when it cannot fit into the usable
    # page width at all. They must not restore an older/wider textbox shape.
    width = geometry["width_mm"]
    if width > usable_width:
        width = usable_width
    x = geometry["x_mm"]
    if x < safe["left_mm"]:
        x = safe["left_mm"]
    if x + width > safe["right_mm"]:
        x = safe["right_mm"] - width
    height = min(geometry["height_mm"], usable_height)
    y = geometry["y_mm"]
    if y < safe["top_mm"]:
        y = safe["top_mm"]
    if y + height > safe["bottom_mm"]:
        y = safe["bottom_mm"] - height
    return {
        "x_mm": round(max(0.0, x), 1),
        "y_mm": round(max(0.0, y), 1),
        "width_mm": round(max(4.0, width), 1),
        "height_mm": round(max(3.0, height), 1),
    }


def plan_projected_overlay_items(
    items: list[dict[str, Any]],
    template: dict[str, Any],
    *,
    start_page_index: int = 0,
    content_top_mm: float | None = None,
    content_bottom_mm: float | None = None,
    anchor_y_mm: float | None = None,
    allow_page_breaks: bool = False,
) -> list[dict[str, Any]]:
    if not items:
        return []
    safe = overlay_safe_area_mm(template, content_top_mm, content_bottom_mm)
    free_items = [item for item in items if not overlay_item_respects_safe_margins(item)]
    safe_items = [item for item in items if overlay_item_respects_safe_margins(item)]
    planned: list[dict[str, Any]] = []
    for item in free_items:
        draw_item = dict(item)
        draw_item["page_index"] = start_page_index
        planned.append(draw_item)
    if not safe_items:
        return planned
    sorted_items = sorted(safe_items, key=lambda item: (float(item.get("y_mm", 0)), float(item.get("z_index", 10))))
    min_candidates = [float(item.get("y_mm", 0)) for item in sorted_items]
    if anchor_y_mm is not None:
        min_candidates.append(float(anchor_y_mm))
    shift = max(0.0, safe["top_mm"] - min(min_candidates))
    current_page = start_page_index
    current_page_has_items = False
    previous_bottom: float | None = None
    previous_spacing_after = 0.0
    for item in sorted_items:
        source_y = float(item.get("y_mm", 0))
        item_height = max(3.0, float(item.get("height_mm", 8)))
        render_y = max(safe["top_mm"], source_y + shift)
        if previous_bottom is not None:
            render_y = max(render_y, previous_bottom + max(previous_spacing_after, overlay_item_spacing_before_mm(item)))
        render_height = item_height
        if render_y + render_height > safe["bottom_mm"]:
            if allow_page_breaks and current_page_has_items and str(item.get("repeat_on_pages", "")) != "all":
                current_page += 1
                current_page_has_items = False
                previous_bottom = None
                previous_spacing_after = 0.0
                shift = safe["top_mm"] - source_y
                render_y = safe["top_mm"]
            else:
                available_height = safe["bottom_mm"] - render_y
                if available_height >= 3.0:
                    render_height = available_height
                else:
                    render_height = min(render_height, max(3.0, safe["bottom_mm"] - safe["top_mm"]))
                    render_y = max(safe["top_mm"], safe["bottom_mm"] - render_height)
        geometry = project_overlay_item_geometry(
            item,
            template,
            content_top_mm=safe["top_mm"],
            content_bottom_mm=safe["bottom_mm"],
            y_mm=render_y,
            height_mm=render_height,
        )
        draw_item = dict(item)
        draw_item.update(geometry)
        draw_item["page_index"] = current_page
        planned.append(draw_item)
        current_page_has_items = True
        previous_bottom = float(draw_item["y_mm"]) + float(draw_item["height_mm"])
        previous_spacing_after = overlay_item_spacing_after_mm(item)
    return planned


def default_sections(template_key: str) -> list[dict[str, Any]]:
    common = [
        section("header", "Kopfbereich / Logo", True, True, False),
        section("recipient", "Empfängeradresse", True, True, False),
        section("title", "Dokumenttitel", True, True, False),
        section("date_location", "Datum und Ort", True, True, False),
        section("references", "Referenzen", True, True, False),
        section("intro", "Einleitungstext", True, False, True, f"{template_key}_intro"),
        section("positions", "Positionstabelle", True, True, False),
        section("totals", "Zwischentotal / MwSt / Total", True, True, False),
    ]
    if template_key == "offer":
        common.append(section("validity", "Gültigkeitstext", True, False, True, "offer_validity"))
    common.extend(
        [
            section("payment_terms", "Zahlungskonditionen", True, False, True, f"{template_key}_terms"),
            section("closing", "Schlusstext", True, False, True, f"{template_key}_closing"),
            section("footer", "Fusszeile", True, False, False, f"{template_key}_footer"),
            section("images", "Optionale Bilder / Icons", False, False, True),
        ]
    )
    return common


def default_visual_blocks(template_key: str) -> list[dict[str, Any]]:
    blocks = [
        visual_block("logo", "Logo", 18, 16, 35, 20, False, False, True, True, "header", "header", image_role="logo"),
        visual_block("header", "Kopfbereich / Firmenangaben", 18, 16, 92, 38, True, True, True, True, "header"),
        visual_block(
            "recipient",
            "Empfängeradresse",
            112,
            59,
            76,
            34,
            True,
            True,
            True,
            True,
            "address_window",
            lock_zone_limits={"min_x": 95, "max_x": 135, "min_y": 42, "max_y": 82},
        ),
        visual_block("title", "Dokumenttitel", 18, 90, 82, 12, True, True, True, True, "left_header"),
        visual_block("date_location", "Datum und Ort", 18, 105, 82, 8, True, True, True, True, "left_header"),
        visual_block("references", "Referenzen", 18, 119, 95, 25, True, True, True, True, "left_header"),
        visual_block("intro", "Einleitungstext", 18, 132, 174, 18, True, False, True, True, "body", text_block_id=f"{template_key}_intro"),
        visual_block("positions", "Positionstabelle", 18, 154, 174, 66, True, True, True, True, "body"),
        visual_block("totals", "Zwischentotal / MwSt / Total", 96, 224, 96, 28, True, True, True, True, "body"),
    ]
    if template_key == "offer":
        blocks.append(visual_block("validity", "Gültigkeitstext", 18, 251, 120, 12, True, False, True, True, "body", text_block_id="offer_validity"))
    blocks.extend(
        [
            visual_block("payment_terms", "Zahlungskonditionen", 18, 251, 130, 13, True, False, True, True, "body", text_block_id=f"{template_key}_terms"),
            visual_block("closing", "Schlusstext", 18, 266, 110, 18, True, False, True, True, "body", text_block_id=f"{template_key}_closing"),
            visual_block("footer", "Fusszeile", 18, 265, 174, 24, True, True, True, True, "footer"),
            visual_block("footer_text", "Fusszeilentext", 48, 270, 114, 14, True, False, True, True, "footer", text_block_id=f"{template_key}_footer"),
            visual_block("images", "Optionales Bild / Icon", 18, 273, 25, 18, False, False, True, True, "footer", image_role="optional"),
        ]
    )
    return blocks


def visual_block(
    block_id: str,
    name: str,
    x_mm: float,
    y_mm: float,
    width_mm: float,
    height_mm: float,
    visible: bool,
    protected: bool,
    movable: bool,
    resizable: bool,
    lock_zone: str,
    text_block_id: str = "",
    image_role: str = "",
    font_size: float = 8.5,
    alignment: str = "links",
    lock_zone_limits: dict[str, float] | None = None,
) -> dict[str, Any]:
    return {
        "id": block_id,
        "name": name,
        "visible": visible,
        "protected": protected,
        "movable": movable,
        "resizable": resizable,
        "x_mm": float(x_mm),
        "y_mm": float(y_mm),
        "width_mm": float(width_mm),
        "height_mm": float(height_mm),
        "font_size": float(font_size),
        "alignment": alignment,
        "text_block_id": text_block_id,
        "image_path": "",
        "image_role": image_role,
        "lock_zone": lock_zone,
        "lock_zone_limits": lock_zone_limits or {},
    }


def ensure_visual_blocks(template: dict[str, Any], template_key: str) -> None:
    defaults = {block["id"]: block for block in default_visual_blocks(template_key)}
    existing = [block for block in template.get("blocks", []) if isinstance(block, dict) and block.get("id")]
    had_existing = bool(existing)
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for block in existing:
        block_id = str(block.get("id"))
        base = deepcopy(defaults.get(block_id, visual_block(block_id, str(block.get("name", block_id)), 18, 18, 40, 12, True, False, True, True, "body")))
        base.update(block)
        if block_id in defaults:
            base["movable"] = True
            base["resizable"] = True
        _normalise_block(base)
        merged.append(base)
        seen.add(block_id)
    for block_id, block in defaults.items():
        if block_id not in seen:
            merged.append(deepcopy(block))
    template["blocks"] = merged
    if not had_existing:
        sync_blocks_from_layout(template)


def sync_blocks_from_layout(template: dict[str, Any]) -> None:
    layout = template.get("layout", {})
    logo = template.get("logo", {})
    updates = {
        "header": {"x_mm": float(layout.get("left_margin", 18)), "y_mm": A4_HEIGHT_MM - float(layout.get("header_y", A4_HEIGHT_MM - float(layout.get("top_margin", 16))))},
        "recipient": {"x_mm": float(layout.get("recipient_x", 112)), "y_mm": A4_HEIGHT_MM - float(layout.get("recipient_y", 238))},
        "title": {"x_mm": float(layout.get("title_x", 18)), "y_mm": A4_HEIGHT_MM - float(layout.get("title_y", 207))},
        "date_location": {"x_mm": float(layout.get("title_x", 18)), "y_mm": A4_HEIGHT_MM - float(layout.get("date_y", 192))},
        "references": {"x_mm": float(layout.get("reference_x", 18)), "y_mm": A4_HEIGHT_MM - float(layout.get("reference_y", 178))},
        "positions": {"x_mm": float(layout.get("left_margin", 18)), "y_mm": A4_HEIGHT_MM - float(layout.get("table_y", 155))},
    }
    footer_y = float(layout.get("footer_y", 14))
    footer = block_by_id(template, "footer")
    updates["footer"] = {"y_mm": A4_HEIGHT_MM - footer_y - float((footer or {}).get("height_mm", 24))}
    logo_block = block_by_id(template, "logo")
    if logo_block:
        logo_block["visible"] = bool(logo.get("logo_visible", logo_block.get("visible", False)))
        logo_block["width_mm"] = float(logo.get("logo_width", logo_block.get("width_mm", 35)))
        logo_block["height_mm"] = float(logo.get("logo_height", logo_block.get("height_mm", 20)))
        logo_block["image_path"] = str(logo.get("logo_path", logo_block.get("image_path", "")))
    optional_block = block_by_id(template, "images")
    if optional_block:
        optional_block["visible"] = bool(logo.get("optional_image_visible", optional_block.get("visible", False)))
        optional_block["width_mm"] = float(logo.get("optional_image_width", optional_block.get("width_mm", 25)))
        optional_block["height_mm"] = float(logo.get("optional_image_height", optional_block.get("height_mm", 18)))
        optional_block["image_path"] = str(logo.get("optional_image_path", optional_block.get("image_path", "")))
    for block_id, values in updates.items():
        block = block_by_id(template, block_id)
        if block:
            block.update(values)
            _normalise_block(block)


def sync_layout_from_blocks(template: dict[str, Any]) -> None:
    layout = template.setdefault("layout", {})
    logo = template.setdefault("logo", default_logo_config())
    blocks = {block.get("id"): block for block in template.get("blocks", [])}

    def top_to_pdf_y(block_id: str, fallback: float) -> float:
        block = blocks.get(block_id)
        return A4_HEIGHT_MM - float(block.get("y_mm", A4_HEIGHT_MM - fallback)) if block else fallback

    def x_value(block_id: str, fallback: float) -> float:
        block = blocks.get(block_id)
        return float(block.get("x_mm", fallback)) if block else fallback

    layout["top_margin"] = float(blocks.get("header", {}).get("y_mm", layout.get("top_margin", 16)))
    layout["header_y"] = top_to_pdf_y("header", 281)
    layout["recipient_x"] = x_value("recipient", 112)
    layout["recipient_y"] = top_to_pdf_y("recipient", 238)
    layout["title_x"] = x_value("title", 18)
    layout["title_y"] = top_to_pdf_y("title", 207)
    layout["date_y"] = top_to_pdf_y("date_location", 192)
    layout["reference_x"] = x_value("references", 18)
    layout["reference_y"] = top_to_pdf_y("references", 178)
    layout["table_y"] = top_to_pdf_y("positions", 155)
    footer = blocks.get("footer")
    if footer:
        layout["footer_y"] = A4_HEIGHT_MM - float(footer.get("y_mm", 265)) - float(footer.get("height_mm", 24))
    logo_block = blocks.get("logo")
    if logo_block:
        logo["logo_visible"] = bool(logo_block.get("visible", False))
        logo["logo_width"] = float(logo_block.get("width_mm", logo.get("logo_width", 35)))
        logo["logo_height"] = float(logo_block.get("height_mm", logo.get("logo_height", 20)))
        logo["logo_path"] = str(logo_block.get("image_path") or logo.get("logo_path", ""))
    image_block = blocks.get("images")
    if image_block:
        logo["optional_image_visible"] = bool(image_block.get("visible", False))
        logo["optional_image_width"] = float(image_block.get("width_mm", logo.get("optional_image_width", 25)))
        logo["optional_image_height"] = float(image_block.get("height_mm", logo.get("optional_image_height", 18)))
        logo["optional_image_path"] = str(image_block.get("image_path") or logo.get("optional_image_path", ""))
    for section in template.get("sections", []):
        block = blocks.get(section.get("id"))
        if block:
            section["visible"] = bool(block.get("visible", section.get("visible", True))) or bool(section.get("protected"))
            section["font_size"] = float(block.get("font_size", section.get("font_size", 8.5)))
            section["alignment"] = str(block.get("alignment", section.get("alignment", "links")))
            section["text_block_id"] = str(block.get("text_block_id", section.get("text_block_id", "")))


def validate_visual_blocks(template: dict[str, Any]) -> tuple[bool, str]:
    blocks = {block.get("id"): block for block in template.get("blocks", [])}
    for block_id in ["recipient", "title", "date_location", "references", "positions", "totals", "footer"]:
        block = blocks.get(block_id)
        if block and block.get("protected") and not block.get("visible", True):
            return False, "Dieser Bereich ist geschützt und kann nicht ausgeblendet werden."
    recipient = blocks.get("recipient", {})
    if not _inside_zone(recipient, 95, 42, 135, 82):
        return False, "Diese Position ist nicht möglich, weil der Adressblock für Fensterkuverts geschützt ist."
    positions = blocks.get("positions", {})
    totals = blocks.get("totals", {})
    footer = blocks.get("footer", {})
    if positions and totals and float(positions.get("y_mm", 0)) >= float(totals.get("y_mm", 999)):
        return False, "Die Positionstabelle muss vor dem Totalbereich stehen."
    if totals and footer and _overlaps(totals, footer):
        return False, "Der Fussbereich darf die Totale nicht überdecken."
    if footer and float(footer.get("y_mm", 0)) < 235:
        return False, "Der Fussbereich darf die Totale nicht überdecken."
    critical_pairs = [
        ("recipient", "title"),
        ("recipient", "references"),
        ("recipient", "positions"),
        ("title", "positions"),
        ("references", "positions"),
        ("positions", "totals"),
    ]
    for first_id, second_id in critical_pairs:
        first = blocks.get(first_id)
        second = blocks.get(second_id)
        if first and second and _overlaps(first, second):
            return False, "Die Vorlage kann nicht gespeichert werden, weil sich wichtige Bereiche überschneiden."
    critical_targets = [blocks.get("recipient"), blocks.get("positions"), blocks.get("totals")]
    for block in blocks.values():
        block_id = str(block.get("id", ""))
        if block_id in {"logo", "images"}:
            continue
        if not (block.get("image_role") or block_id.startswith("image_")):
            continue
        for target in [target for target in critical_targets if target]:
            if _overlaps(block, target):
                return False, "Die Vorlage kann nicht gespeichert werden, weil sich wichtige Bereiche überschneiden."
    return True, ""


def _normalise_block(block: dict[str, Any]) -> None:
    for key in ["x_mm", "y_mm", "width_mm", "height_mm", "font_size"]:
        try:
            block[key] = float(block.get(key, 0))
        except (TypeError, ValueError):
            block[key] = 0.0
    block["width_mm"] = max(8.0, min(block["width_mm"], A4_WIDTH_MM))
    block["height_mm"] = max(5.0, min(block["height_mm"], A4_HEIGHT_MM))
    block["x_mm"] = max(0.0, min(block["x_mm"], A4_WIDTH_MM - block["width_mm"]))
    block["y_mm"] = max(0.0, min(block["y_mm"], A4_HEIGHT_MM - block["height_mm"]))


def _inside_zone(block: dict[str, Any], min_x: float, min_y: float, max_x: float, max_y: float) -> bool:
    x = float(block.get("x_mm", 0))
    y = float(block.get("y_mm", 0))
    width = float(block.get("width_mm", 0))
    height = float(block.get("height_mm", 0))
    return min_x <= x <= max_x and min_y <= y <= max_y and x + width <= A4_WIDTH_MM - 8 and y + height <= max_y + 38


def _overlaps(first: dict[str, Any], second: dict[str, Any]) -> bool:
    if not first.get("visible", True) or not second.get("visible", True):
        return False
    ax1 = float(first.get("x_mm", 0))
    ay1 = float(first.get("y_mm", 0))
    ax2 = ax1 + float(first.get("width_mm", 0))
    ay2 = ay1 + float(first.get("height_mm", 0))
    bx1 = float(second.get("x_mm", 0))
    by1 = float(second.get("y_mm", 0))
    bx2 = bx1 + float(second.get("width_mm", 0))
    by2 = by1 + float(second.get("height_mm", 0))
    return ax1 < bx2 and ax2 > bx1 and ay1 < by2 and ay2 > by1


def section(
    section_id: str,
    name: str,
    visible: bool,
    protected: bool,
    movable: bool,
    text_block_id: str = "",
) -> dict[str, Any]:
    return {
        "id": section_id,
        "name": name,
        "visible": visible,
        "protected": protected,
        "movable": movable,
        "text_block_id": text_block_id,
        "spacing_before": 0,
        "spacing_after": 4,
        "font_size": 8.5,
        "alignment": "links",
    }
