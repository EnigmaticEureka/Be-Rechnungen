from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4
from xml.sax.saxutils import escape

from app.config import DATA_DIR, PDF_EXPORT_DIR
from app.models.entities import DOCUMENT_TYPE_INVOICE, Customer, Document, DocumentPosition
from app.services.calculation_service import CalculationService, VatGroup
from app.services.template_service import (
    A4_HEIGHT_MM,
    A4_WIDTH_MM,
    OVERLAY_DEFAULT_SAFE_MARGIN_BOTTOM_MM,
    OVERLAY_DEFAULT_SAFE_MARGIN_TOP_MM,
    OVERLAY_DEFAULT_SPACING_AFTER_TOTALS_MM,
    OVERLAY_DEFAULT_SPACING_BETWEEN_TEXT_BLOCKS_MM,
    PDF_TEMPLATES_KEY,
    TEMPLATE_MODE_PDF_BACKGROUND,
    TEXT_BLOCKS_KEY,
    block_by_id,
    combined_closing_payment_text,
    default_templates,
    ensure_overlay_items,
    ensure_visual_blocks,
    overlay_item_respects_safe_margins,
    overlay_item_padding_mm,
    overlay_item_spacing_after_mm,
    overlay_item_spacing_before_mm,
    plan_projected_overlay_items,
    project_overlay_item_geometry,
    render_placeholders,
    section_by_id,
    sync_layout_from_blocks,
)
from app.utils.money import format_chf, format_decimal


@dataclass(slots=True)
class PdfBundle:
    document: Document
    positions: list[DocumentPosition]
    customer: Customer | None
    settings: dict[str, str]
    vat_groups: list[VatGroup]


@dataclass(slots=True)
class OverlayRenderItem:
    item: dict
    page_index: int


class PdfLayout:
    """Central Swiss business-letter placement constants in ReportLab points."""

    MM = 72 / 25.4

    PAGE_MARGIN_LEFT = 18 * MM
    PAGE_MARGIN_RIGHT = 18 * MM
    BOTTOM_MARGIN = 35 * MM
    HEADER_TOP_Y = 280 * MM
    RECIPIENT_X = 112 * MM
    RECIPIENT_TOP_Y = 238 * MM
    RECIPIENT_WIDTH = 76 * MM
    TITLE_X = PAGE_MARGIN_LEFT
    TITLE_Y = 207 * MM
    DATE_Y = 192 * MM
    REFERENCE_TOP_Y = 178 * MM
    TABLE_START_Y = 155 * MM
    FOOTER_Y = 14 * MM
    FOOTER_HEIGHT = 18 * MM


class PdfService:
    def __init__(self) -> None:
        self.calculation_service = CalculationService()

    def default_output_path(self, document: Document) -> Path:
        PDF_EXPORT_DIR.mkdir(parents=True, exist_ok=True)
        safe_number = "".join(char if char.isalnum() or char in "-_." else "_" for char in document.number)
        return PDF_EXPORT_DIR / f"{document.german_type}_{safe_number}.pdf"

    def create_pdf(self, bundle: PdfBundle, output_path: Path | None = None) -> Path:
        try:
            from reportlab.lib import colors
            from reportlab.lib.pagesizes import A4
            from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
            from reportlab.lib.units import mm
            from reportlab.platypus import (
                BaseDocTemplate,
                Frame,
                PageTemplate,
                Paragraph,
                Spacer,
                Table,
                TableStyle,
            )
        except ImportError as exc:
            raise RuntimeError(
                "ReportLab ist nicht installiert. Bitte installieren Sie die Abhängigkeiten mit: pip install -r requirements.txt"
            ) from exc

        document = bundle.document
        template = self._template_for(bundle)
        if template.get("mode") == TEMPLATE_MODE_PDF_BACKGROUND:
            output_path = output_path or self.default_output_path(document)
            return self._create_overlay_pdf(bundle, template, output_path)
        layout = self._layout(template)
        output_path = output_path or self.default_output_path(document)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        page_width, page_height = A4
        content_width = page_width - layout["left_margin"] - layout["right_margin"]
        frame_bottom = layout["bottom_margin"]
        frame_height = layout.get("body_top_y", layout["table_y"]) - frame_bottom

        doc = BaseDocTemplate(
            str(output_path),
            pagesize=A4,
            leftMargin=layout["left_margin"],
            rightMargin=layout["right_margin"],
            topMargin=0,
            bottomMargin=frame_bottom,
            title=f"{document.german_type} {document.number}",
        )
        frame = Frame(
            layout["left_margin"],
            frame_bottom,
            content_width,
            frame_height,
            id="document_body",
            leftPadding=0,
            rightPadding=0,
            topPadding=0,
            bottomPadding=0,
        )
        doc.addPageTemplates(
            [
                PageTemplate(
                    id="swiss_letter",
                    frames=[frame],
                    onPage=lambda canvas, doc_obj: self._draw_fixed_page_areas(canvas, bundle, template, layout, page_width, page_height),
                )
            ]
        )

        styles = getSampleStyleSheet()
        normal = ParagraphStyle("NormalGerman", parent=styles["Normal"], fontName="Helvetica", fontSize=8.5, leading=10)
        small = ParagraphStyle("SmallGerman", parent=normal, fontSize=7.8, leading=9, textColor=colors.HexColor("#555555"))

        layout["content_width"] = content_width
        story = self._body_story(bundle, template, normal, mm, layout)

        if document.type == DOCUMENT_TYPE_INVOICE and bundle.settings.get("qr_bill_enabled", "0") == "1":
            story.append(
                Paragraph(
                    "QR-Rechnung: vorbereitet, vollständige QR-Bill-Erzeugung ist in dieser Version noch nicht aktiv.",
                    small,
                )
            )

        doc.build(story)
        return output_path

    def _create_overlay_pdf(self, bundle: PdfBundle, template: dict, output_path: Path) -> Path:
        try:
            from reportlab.lib.pagesizes import A4
            from reportlab.pdfgen import canvas as canvas_module
        except ImportError as exc:
            raise RuntimeError(
                "ReportLab ist nicht installiert. Bitte installieren Sie die Abhängigkeiten mit: pip install -r requirements.txt"
            ) from exc

        output_path.parent.mkdir(parents=True, exist_ok=True)
        ensure_overlay_items(template, "invoice" if bundle.document.type == DOCUMENT_TYPE_INVOICE else "offer")
        page_width, page_height = A4
        pdf_canvas = canvas_module.Canvas(str(output_path), pagesize=A4)
        items = [item for item in template.get("items", []) if item.get("visible", True)]
        table_item = self._first_overlay_item(items, {"table"}, "positions_table")
        totals_item = self._first_overlay_item(items, {"totals"}, "totals_block")
        closing_item = self._first_overlay_item_by_binding(items, "closing_payment_text")
        flow_items = {id(item) for item in [table_item, totals_item, closing_item] if item}
        fixed_items = [item for item in items if id(item) not in flow_items]
        intro_in_table = self._show_intro_in_table(table_item)
        content_top_mm = self._overlay_content_top_mm(template)
        content_bottom_mm = self._overlay_content_bottom_mm(template, items)
        hard_content_bottom_mm = self._overlay_safe_bottom_mm(template)
        table_chunks = self._overlay_table_chunks(pdf_canvas, bundle, table_item, fixed_items, content_top_mm, content_bottom_mm, template) if table_item else []
        tail_page = self._overlay_tail_page(pdf_canvas, bundle, table_chunks, totals_item, closing_item, content_top_mm, content_bottom_mm, template)
        page_count = max(1, len(table_chunks) + (1 if tail_page else 0))
        fixed_page_items = self._build_fixed_overlay_page_plan(fixed_items, table_item, len(table_chunks), page_count, content_top_mm, hard_content_bottom_mm, template)
        page_count = max(page_count, len(fixed_page_items))

        for page_index in range(page_count):
            self._draw_overlay_background(pdf_canvas, template, page_width, page_height)
            is_tail_page = bool(tail_page and page_index == page_count - 1)
            for planned_item in fixed_page_items[page_index] if page_index < len(fixed_page_items) else []:
                item = planned_item.item
                if item.get("field_binding") == "intro_text" and intro_in_table:
                    continue
                self._draw_overlay_item(pdf_canvas, bundle, item)
            if table_item and not is_tail_page and page_index < len(table_chunks):
                chunk = table_chunks[page_index]
                self._draw_overlay_positions_table(
                    pdf_canvas,
                    bundle,
                    table_item,
                    chunk["positions"],
                    start_y_mm=chunk["start_y_mm"],
                    include_intro=chunk["include_intro"],
                    template=template,
                    content_top_mm=content_top_mm,
                    content_bottom_mm=content_bottom_mm,
                )
            if page_index == page_count - 1:
                tail_layout = tail_page or self._overlay_tail_layout(pdf_canvas, bundle, table_chunks[-1] if table_chunks else None, totals_item, closing_item, content_top_mm, content_bottom_mm, template)
                self._draw_overlay_tail(pdf_canvas, bundle, totals_item, closing_item, tail_layout, template, content_top_mm, content_bottom_mm)
            pdf_canvas.showPage()
        pdf_canvas.save()
        return output_path

    @staticmethod
    def _first_overlay_item(items: list[dict], item_types: set[str], binding: str) -> dict | None:
        for item in items:
            if str(item.get("type", "")) in item_types or str(item.get("field_binding", "")) == binding:
                return item
        return None

    @staticmethod
    def _first_overlay_item_by_binding(items: list[dict], binding: str) -> dict | None:
        for item in items:
            if str(item.get("field_binding", "")) == binding:
                return item
        return None

    def _build_fixed_overlay_page_plan(
        self,
        fixed_items: list[dict],
        table_item: dict | None,
        table_page_count: int,
        page_count: int,
        content_top_mm: float,
        content_bottom_mm: float,
        template: dict | None = None,
    ) -> list[list[OverlayRenderItem]]:
        pages: list[list[OverlayRenderItem]] = [[] for _ in range(max(1, page_count))]
        for page_index in range(max(1, page_count)):
            page_items = [
                item
                for item in fixed_items
                if self._should_draw_fixed_overlay_item(item, page_index, page_count)
            ]
            anchor_y_mm = self._overlay_table_natural_y_mm(table_item, page_index) if page_index < table_page_count else None
            for render_item in self._plan_overlay_item_group(page_items, page_index, content_top_mm, content_bottom_mm, anchor_y_mm, template):
                while render_item.page_index >= len(pages):
                    pages.append([])
                pages[render_item.page_index].append(render_item)
        for page in pages:
            page.sort(key=lambda entry: float(entry.item.get("z_index", 10)))
        return pages

    def _plan_overlay_item_group(
        self,
        items: list[dict],
        start_page_index: int,
        content_top_mm: float,
        content_bottom_mm: float,
        anchor_y_mm: float | None = None,
        template: dict | None = None,
    ) -> list[OverlayRenderItem]:
        planned = plan_projected_overlay_items(
            items,
            template or {},
            start_page_index=start_page_index,
            content_top_mm=content_top_mm,
            content_bottom_mm=content_bottom_mm,
            anchor_y_mm=anchor_y_mm,
            allow_page_breaks=True,
        )
        return [
            OverlayRenderItem(
                {key: value for key, value in item.items() if key != "page_index"},
                int(item.get("page_index", start_page_index)),
            )
            for item in planned
        ]

    @staticmethod
    def _overlay_item_respects_safe_margins(item: dict) -> bool:
        return overlay_item_respects_safe_margins(item)

    @staticmethod
    def _project_overlay_item(
        item: dict,
        template: dict,
        content_top_mm: float | None = None,
        content_bottom_mm: float | None = None,
        *,
        y_mm: float | None = None,
        height_mm: float | None = None,
    ) -> dict:
        draw_item = dict(item)
        geometry = project_overlay_item_geometry(
            item,
            template,
            content_top_mm=content_top_mm,
            content_bottom_mm=content_bottom_mm,
            y_mm=y_mm,
            height_mm=height_mm,
        )
        draw_item.update(geometry)
        return draw_item

    @staticmethod
    def _overlay_item_height_mm(item: dict) -> float:
        try:
            return max(0.0, float(item.get("height_mm", 0)))
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _overlay_rows_per_page(table_item: dict | None) -> int:
        if not table_item:
            return 9999
        try:
            height_mm = float(table_item.get("height_mm", 66))
        except (TypeError, ValueError):
            height_mm = 66
        return max(1, int((height_mm - 8) / 5.2))

    def _overlay_table_chunks(
        self,
        pdf_canvas,
        bundle: PdfBundle,
        table_item: dict | None,
        fixed_items: list[dict],
        content_top_mm: float,
        content_bottom_mm: float,
        template: dict,
    ) -> list[dict]:
        if not table_item:
            return []
        chunks: list[dict] = []
        current: list[DocumentPosition] = []
        for position in bundle.positions:
            candidate = [*current, position]
            page_shift_mm = self._overlay_page_top_shift(fixed_items, table_item, len(chunks), content_top_mm)
            start_y_mm = self._overlay_table_start_y_mm(table_item, page_index=len(chunks), content_top_mm=content_top_mm, page_shift_mm=page_shift_mm)
            draw_table_item = self._project_overlay_item(table_item, template, content_top_mm, content_bottom_mm, y_mm=start_y_mm)
            table_padding_mm = overlay_item_padding_mm(draw_table_item)
            available_height = max(12.0, (content_bottom_mm - start_y_mm - table_padding_mm * 2) * PdfLayout.MM)
            table = self._overlay_positions_table(bundle, draw_table_item, candidate, include_intro=not chunks and self._show_intro_in_table(table_item))
            _, height = table.wrapOn(pdf_canvas, self._overlay_inner_rect(draw_table_item)["width"], available_height)
            if current and height > available_height:
                # Keep a section heading with its first position when possible.
                carry = []
                while len(current) > 1 and current[-1].position_type == "heading":
                    carry.insert(0, current.pop())
                chunks.append(self._overlay_table_chunk(pdf_canvas, bundle, table_item, current, len(chunks), fixed_items, content_top_mm, content_bottom_mm, template))
                current = [*carry, position]
            else:
                current = candidate
        chunks.append(self._overlay_table_chunk(pdf_canvas, bundle, table_item, current, len(chunks), fixed_items, content_top_mm, content_bottom_mm, template))
        return chunks or [self._overlay_table_chunk(pdf_canvas, bundle, table_item, [], 0, fixed_items, content_top_mm, content_bottom_mm, template)]

    def _overlay_table_chunk(
        self,
        pdf_canvas,
        bundle: PdfBundle,
        table_item: dict,
        positions: list[DocumentPosition],
        page_index: int,
        fixed_items: list[dict],
        content_top_mm: float,
        content_bottom_mm: float,
        template: dict,
    ) -> dict:
        page_shift_mm = self._overlay_page_top_shift(fixed_items, table_item, page_index, content_top_mm)
        start_y_mm = self._overlay_table_start_y_mm(table_item, page_index, content_top_mm, page_shift_mm)
        include_intro = page_index == 0 and self._show_intro_in_table(table_item)
        draw_table_item = self._project_overlay_item(table_item, template, content_top_mm, content_bottom_mm, y_mm=start_y_mm)
        table = self._overlay_positions_table(bundle, draw_table_item, positions, include_intro=include_intro)
        table_padding_mm = overlay_item_padding_mm(draw_table_item)
        _, height = table.wrapOn(pdf_canvas, self._overlay_inner_rect(draw_table_item)["width"], max(12.0, (content_bottom_mm - start_y_mm - table_padding_mm * 2) * PdfLayout.MM))
        return {
            "positions": positions,
            "page_index": page_index,
            "start_y_mm": start_y_mm,
            "include_intro": include_intro,
            "height_mm": height / PdfLayout.MM + table_padding_mm * 2,
            "table_item": table_item,
        }

    @staticmethod
    def _show_intro_in_table(table_item: dict | None) -> bool:
        return bool(table_item and table_item.get("show_intro_in_table", False))

    @staticmethod
    def _overlay_table_natural_y_mm(table_item: dict | None, page_index: int) -> float | None:
        if not table_item:
            return None
        if page_index == 0:
            return float(table_item.get("y_mm", 145))
        return float(table_item.get("continuation_table_y_mm", 22.0) or 22.0)

    @classmethod
    def _overlay_table_start_y_mm(cls, table_item: dict, page_index: int, content_top_mm: float, page_shift_mm: float = 0.0) -> float:
        natural_y_mm = cls._overlay_table_natural_y_mm(table_item, page_index)
        return max(content_top_mm, float(natural_y_mm or 0.0) + page_shift_mm + overlay_item_spacing_before_mm(table_item))

    def _overlay_page_top_shift(self, fixed_items: list[dict], table_item: dict | None, page_index: int, content_top_mm: float) -> float:
        candidates: list[float] = []
        table_y_mm = self._overlay_table_natural_y_mm(table_item, page_index)
        if table_y_mm is not None:
            candidates.append(table_y_mm)
        for item in fixed_items:
            if not self._overlay_item_respects_safe_margins(item):
                continue
            repeat = str(item.get("repeat_on_pages", "") or "")
            if repeat == "all" or (page_index == 0 and repeat in {"", "first"}):
                try:
                    candidates.append(float(item.get("y_mm", 0)))
                except (TypeError, ValueError):
                    continue
        if not candidates:
            return 0.0
        return max(0.0, content_top_mm - min(candidates))

    @staticmethod
    def _overlay_content_top_mm(template: dict) -> float:
        try:
            return max(0.0, min(float(template.get("safe_margin_top_mm", OVERLAY_DEFAULT_SAFE_MARGIN_TOP_MM)), A4_HEIGHT_MM - 40.0))
        except (TypeError, ValueError):
            return OVERLAY_DEFAULT_SAFE_MARGIN_TOP_MM

    @staticmethod
    def _overlay_content_bottom_mm(template: dict, items: list[dict]) -> float:
        content_bottom = PdfService._overlay_safe_bottom_mm(template)
        footer_tops = [
            float(item.get("y_mm", A4_HEIGHT_MM - 22))
            for item in items
            if item.get("visible", True) and str(item.get("field_binding", "")) == "footer_text"
        ]
        if footer_tops:
            content_bottom = min(content_bottom, min(footer_tops) - 6.0)
        return max(40.0, min(content_bottom, A4_HEIGHT_MM - 5.0))

    @staticmethod
    def _overlay_safe_bottom_mm(template: dict) -> float:
        try:
            bottom_margin = max(0.0, float(template.get("safe_margin_bottom_mm", OVERLAY_DEFAULT_SAFE_MARGIN_BOTTOM_MM)))
        except (TypeError, ValueError):
            bottom_margin = OVERLAY_DEFAULT_SAFE_MARGIN_BOTTOM_MM
        return max(40.0, min(A4_HEIGHT_MM - bottom_margin, A4_HEIGHT_MM - 5.0))

    def _overlay_tail_page(
        self,
        pdf_canvas,
        bundle: PdfBundle,
        table_chunks: list[dict],
        totals_item: dict | None,
        closing_item: dict | None,
        content_top_mm: float,
        content_bottom_mm: float,
        template: dict,
    ) -> dict | None:
        layout = self._overlay_tail_layout(pdf_canvas, bundle, table_chunks[-1] if table_chunks else None, totals_item, closing_item, content_top_mm, content_bottom_mm, template)
        return None if layout["fits"] else self._overlay_tail_layout(pdf_canvas, bundle, None, totals_item, closing_item, content_top_mm, content_bottom_mm, template)

    def _overlay_tail_layout(
        self,
        pdf_canvas,
        bundle: PdfBundle,
        table_chunk: dict | None,
        totals_item: dict | None,
        closing_item: dict | None,
        content_top_mm: float,
        content_bottom_mm: float,
        template: dict,
    ) -> dict:
        content_top_mm = max(0.0, content_top_mm)
        totals_draw_item = self._project_overlay_item(totals_item, template, content_top_mm, content_bottom_mm) if totals_item else None
        closing_draw_item = self._project_overlay_item(closing_item, template, content_top_mm, content_bottom_mm) if closing_item else None
        if table_chunk:
            cursor_y_mm = float(table_chunk["start_y_mm"]) + float(table_chunk["height_mm"]) + self._overlay_gap_table_to_totals_mm(template, table_chunk.get("table_item"), totals_item)
        else:
            cursor_y_mm = content_top_mm
        totals_height_mm = self._overlay_totals_height(pdf_canvas, bundle, totals_draw_item) if totals_draw_item else 0.0
        closing_height_mm = self._overlay_text_height(pdf_canvas, closing_draw_item, self._overlay_item_value(bundle, closing_item)) if closing_draw_item else 0.0
        totals_y_mm = max(content_top_mm, cursor_y_mm)
        closing_y_mm = totals_y_mm + totals_height_mm + (self._overlay_gap_after_totals_mm(template, totals_item, closing_item) if totals_item and closing_item else 0.0)
        bottom_y_mm = closing_y_mm + closing_height_mm if closing_item else totals_y_mm + totals_height_mm
        return {
            "fits": bottom_y_mm <= content_bottom_mm,
            "totals_y_mm": totals_y_mm,
            "closing_y_mm": closing_y_mm,
            "totals_height_mm": totals_height_mm,
            "closing_height_mm": closing_height_mm,
        }

    @staticmethod
    def _overlay_spacing_after_totals_mm(template: dict) -> float:
        try:
            return max(0.0, min(float(template.get("spacing_after_totals_mm", OVERLAY_DEFAULT_SPACING_AFTER_TOTALS_MM)), 60.0))
        except (TypeError, ValueError):
            return OVERLAY_DEFAULT_SPACING_AFTER_TOTALS_MM

    @staticmethod
    def _overlay_spacing_between_text_blocks_mm(template: dict) -> float:
        try:
            return max(0.0, min(float(template.get("spacing_between_text_blocks_mm", OVERLAY_DEFAULT_SPACING_BETWEEN_TEXT_BLOCKS_MM)), 60.0))
        except (TypeError, ValueError):
            return OVERLAY_DEFAULT_SPACING_BETWEEN_TEXT_BLOCKS_MM

    def _overlay_gap_table_to_totals_mm(self, template: dict, table_item: dict | None, totals_item: dict | None) -> float:
        after_table = overlay_item_spacing_after_mm(table_item)
        before_totals = overlay_item_spacing_before_mm(totals_item)
        if after_table > 0 or before_totals > 0:
            return max(after_table, before_totals)
        return self._overlay_spacing_between_text_blocks_mm(template)

    def _overlay_gap_after_totals_mm(self, template: dict, totals_item: dict | None, closing_item: dict | None) -> float:
        after = overlay_item_spacing_after_mm(totals_item)
        base = after if after > 0 else self._overlay_spacing_after_totals_mm(template)
        return max(base, overlay_item_spacing_before_mm(closing_item))

    def _draw_overlay_tail(
        self,
        pdf_canvas,
        bundle: PdfBundle,
        totals_item: dict | None,
        closing_item: dict | None,
        layout: dict,
        template: dict,
        content_top_mm: float,
        content_bottom_mm: float,
    ) -> None:
        if totals_item:
            item = self._project_overlay_item(
                totals_item,
                template,
                content_top_mm,
                content_bottom_mm,
                y_mm=layout["totals_y_mm"],
                height_mm=max(float(totals_item.get("height_mm", 0) or 0), layout["totals_height_mm"]),
            )
            self._draw_overlay_totals(pdf_canvas, bundle, item)
        if closing_item:
            text = self._overlay_item_value(bundle, closing_item)
            if text:
                item = self._project_overlay_item(
                    closing_item,
                    template,
                    content_top_mm,
                    content_bottom_mm,
                    y_mm=layout["closing_y_mm"],
                    height_mm=max(float(closing_item.get("height_mm", 0) or 0), layout["closing_height_mm"] + 2.0),
                )
                self._draw_overlay_text(pdf_canvas, item, text)

    @staticmethod
    def _should_draw_fixed_overlay_item(item: dict, page_index: int, page_count: int) -> bool:
        repeat = str(item.get("repeat_on_pages", "") or "")
        if repeat == "all":
            return True
        if repeat == "last":
            return page_index == page_count - 1
        return page_index == 0

    @staticmethod
    def _should_draw_overlay_item(item: dict, table_item: dict | None, page_index: int, table_pages: int) -> bool:
        return PdfService._should_draw_fixed_overlay_item(item, page_index, table_pages)

    def _draw_overlay_background(self, pdf_canvas, template: dict, page_width: float, page_height: float) -> None:
        pdf_canvas.setFillColorRGB(1, 1, 1)
        pdf_canvas.rect(0, 0, page_width, page_height, stroke=0, fill=1)
        cache_value = str(template.get("background_cache_image_path", "")).strip()
        if not cache_value:
            return
        cache_path = Path(cache_value)
        if not cache_path.is_file():
            if template.get("background_cache_image_path"):
                logging.warning("Gespeicherte PDF-Hintergrundvorlage nicht gefunden: %s", cache_path)
            return
        try:
            pdf_canvas.drawImage(str(cache_path), 0, 0, width=page_width, height=page_height, preserveAspectRatio=False)
        except Exception:
            logging.exception("PDF-Hintergrundvorlage konnte nicht gezeichnet werden.")

    def _draw_overlay_item(self, pdf_canvas, bundle: PdfBundle, item: dict) -> None:
        item_type = str(item.get("type", "field"))
        binding = str(item.get("field_binding", ""))
        if item_type == "table" or binding == "positions_table":
            self._draw_overlay_positions_table(pdf_canvas, bundle, item, bundle.positions)
            return
        if item_type == "totals" or binding == "totals_block":
            self._draw_overlay_totals(pdf_canvas, bundle, item)
            return
        if item_type == "image":
            self._draw_overlay_image(pdf_canvas, item)
            return
        value = self._overlay_item_value(bundle, item)
        if value:
            self._draw_overlay_text(pdf_canvas, item, value)

    def _draw_overlay_text(self, pdf_canvas, item: dict, text: str) -> None:
        style = self._overlay_text_style(item)
        from reportlab.platypus import Frame, Paragraph

        rect = self._overlay_inner_rect(item)
        frame = Frame(rect["x"], rect["bottom"], rect["width"], rect["height"], leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
        remaining = [Paragraph(self._html(text), style)]
        frame.addFromList(remaining, pdf_canvas)
        if remaining and str(item.get("field_binding", "")) in {"customer_address", "customer_name"}:
            raise ValueError("Die Kundenadresse passt nicht in das vorgesehene Vorlagenfeld. Bitte vergrössern Sie das Feld.")

    def _overlay_text_style(self, item: dict):
        from reportlab.lib import colors
        from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
        from reportlab.lib.styles import ParagraphStyle

        alignments = {"links": TA_LEFT, "zentriert": TA_CENTER, "rechts": TA_RIGHT}
        font_size = max(5.0, min(float(item.get("font_size", 9) or 9), 48.0))
        font_name = "Helvetica-Bold" if item.get("bold") else "Helvetica"
        if item.get("italic") and item.get("bold"):
            font_name = "Helvetica-BoldOblique"
        elif item.get("italic"):
            font_name = "Helvetica-Oblique"
        try:
            text_color = colors.HexColor(str(item.get("color", "#222222")))
        except Exception:
            text_color = colors.HexColor("#222222")
        return ParagraphStyle(
            f"Overlay_{item.get('id', 'text')}",
            fontName=font_name,
            fontSize=font_size,
            leading=max(font_size + 1.5, font_size * 1.18),
            textColor=text_color,
            alignment=alignments.get(str(item.get("alignment", "links")), TA_LEFT),
        )

    def _overlay_text_height(self, pdf_canvas, item: dict | None, text: str) -> float:
        if not item or not text:
            return 0.0
        from reportlab.platypus import Paragraph

        rect = self._overlay_inner_rect(item)
        paragraph = Paragraph(self._html(text), self._overlay_text_style(item))
        _, height = paragraph.wrapOn(pdf_canvas, rect["width"], 10000)
        return max(height / PdfLayout.MM + overlay_item_padding_mm(item) * 2, float(item.get("height_mm", 0) or 0))

    def _draw_overlay_image(self, pdf_canvas, item: dict) -> None:
        path = Path(str(item.get("image_path", "")))
        if not path.exists():
            if item.get("image_path"):
                logging.warning("Gespeichertes PDF-Bild nicht gefunden: %s", path)
            return
        try:
            rect = self._overlay_inner_rect(item)
            pdf_canvas.drawImage(
                str(path),
                rect["x"],
                rect["bottom"],
                width=rect["width"],
                height=rect["height"],
                preserveAspectRatio=True,
                mask="auto",
            )
        except Exception:
            logging.exception("PDF-Bild konnte nicht gezeichnet werden.")

    def _draw_overlay_positions_table(
        self,
        pdf_canvas,
        bundle: PdfBundle,
        item: dict,
        positions: list[DocumentPosition],
        start_y_mm: float | None = None,
        include_intro: bool = False,
        template: dict | None = None,
        content_top_mm: float | None = None,
        content_bottom_mm: float | None = None,
    ) -> None:
        draw_item = dict(item)
        if start_y_mm is not None:
            draw_item["y_mm"] = start_y_mm
        if template is not None:
            draw_item = self._project_overlay_item(
                draw_item,
                template,
                content_top_mm,
                content_bottom_mm,
                y_mm=draw_item.get("y_mm"),
                height_mm=draw_item.get("height_mm"),
            )
        rect = self._overlay_inner_rect(draw_item)
        table = self._overlay_positions_table(bundle, draw_item, positions, include_intro=include_intro)
        _, height = table.wrapOn(pdf_canvas, rect["width"], rect["height"])
        table.drawOn(pdf_canvas, rect["x"], rect["top"] - height)

    def _overlay_positions_table(self, bundle: PdfBundle, item: dict, positions: list[DocumentPosition], include_intro: bool = False):
        from reportlab.lib import colors
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.platypus import Paragraph, Table, TableStyle

        rect = self._overlay_inner_rect(item)
        font_size = max(5.0, min(float(item.get("font_size", 8) or 8), 14.0))
        normal = ParagraphStyle("OverlayTableNormal", fontName="Helvetica", fontSize=font_size, leading=font_size + 1.4)
        heading = ParagraphStyle("OverlayTableHeading", parent=normal, fontName="Helvetica-Bold")
        intro_style = ParagraphStyle("OverlayTableIntro", parent=normal, leading=font_size + 1.8)
        proportions = [84, 17, 16, 22, 15, 20]
        total = sum(proportions)
        col_widths = [rect["width"] * part / total for part in proportions]
        table_data = [["Bezeichnung", "Menge", "Einheit", "Preis", "Rabatt", "Total"]]
        style_commands = [
            ("LINEABOVE", (0, 0), (-1, 0), 0.5, colors.HexColor("#404040")),
            ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.HexColor("#404040")),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), font_size),
            ("TEXTCOLOR", (0, 0), (-1, -1), colors.HexColor("#303030")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
            ("ALIGN", (1, 0), (-1, 0), "RIGHT"),
            ("TOPPADDING", (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ]
        if include_intro and bundle.document.intro_text.strip():
            table_data.append([Paragraph(self._html(render_placeholders(bundle.document.intro_text, bundle.document, bundle.customer, bundle.settings)), intro_style), "", "", "", "", ""])
            style_commands.extend(
                [
                    ("SPAN", (0, 1), (-1, 1)),
                    ("ALIGN", (0, 1), (0, 1), "LEFT"),
                    ("TOPPADDING", (0, 1), (-1, 1), 8),
                    ("BOTTOMPADDING", (0, 1), (-1, 1), 7),
                ]
            )
        for position in positions:
            if position.position_type == "heading":
                row = len(table_data)
                table_data.append([Paragraph(self._html(position.description), heading), "", "", "", "", ""])
                style_commands.append(("SPAN", (0, row), (-1, row)))
                continue
            table_data.append(
                [
                    Paragraph(self._html(position.description), normal),
                    format_decimal(position.quantity, 2).rstrip("0").rstrip("."),
                    position.unit,
                    format_chf(position.unit_price).replace("CHF ", ""),
                    f"{format_decimal(position.discount_percent, 1).rstrip('0').rstrip('.')}%",
                    format_chf(position.line_total_excl_vat).replace("CHF ", ""),
                ]
            )
        table = Table(table_data, colWidths=col_widths, repeatRows=1, hAlign="LEFT")
        table.setStyle(TableStyle(style_commands))
        return table

    def _draw_overlay_totals(self, pdf_canvas, bundle: PdfBundle, item: dict) -> None:
        rect = self._overlay_inner_rect(item)
        table = self._overlay_totals_table(bundle, item)
        _, height = table.wrapOn(pdf_canvas, rect["width"], rect["height"])
        table.drawOn(pdf_canvas, rect["x"], rect["top"] - height)

    def _overlay_totals_height(self, pdf_canvas, bundle: PdfBundle, item: dict | None) -> float:
        if not item:
            return 0.0
        rect = self._overlay_inner_rect(item)
        table = self._overlay_totals_table(bundle, item)
        _, height = table.wrapOn(pdf_canvas, rect["width"], 10000)
        return max(height / PdfLayout.MM + overlay_item_padding_mm(item) * 2, float(item.get("height_mm", 0) or 0))

    def _overlay_totals_table(self, bundle: PdfBundle, item: dict):
        from reportlab.lib import colors
        from reportlab.platypus import Table, TableStyle

        rect = self._overlay_inner_rect(item)
        document = bundle.document
        rows = [["Total exkl. MwSt", format_chf(document.subtotal_excl_vat)]]
        for group in bundle.vat_groups:
            rows.append(
                [
                    f"Zuzüglich MwSt {format_decimal(group.rate, 1).rstrip('0').rstrip('.')}% auf {format_chf(group.base)}",
                    format_chf(group.vat),
                ]
            )
        rows.append(["Total inkl. MwSt", format_chf(document.total_incl_vat)])
        table = Table(rows, colWidths=[rect["width"] * 0.72, rect["width"] * 0.28], hAlign="LEFT")
        table.setStyle(
            TableStyle(
                [
                    ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
                    ("LINEABOVE", (0, 0), (-1, 0), 0.5, colors.HexColor("#404040")),
                    ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.HexColor("#404040")),
                    ("LINEBELOW", (0, -1), (-1, -1), 0.7, colors.HexColor("#404040")),
                    ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), max(5.0, min(float(item.get("font_size", 8.7) or 8.7), 14.0))),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        return table

    def _overlay_item_value(self, bundle: PdfBundle, item: dict) -> str:
        document = bundle.document
        customer = bundle.customer
        settings = bundle.settings
        binding = str(item.get("field_binding", ""))
        static_text = str(item.get("static_text", ""))
        if binding == "document_title":
            return f"{document.german_type} {document.number}"
        if binding == "document_number":
            return document.number
        if binding == "date_location":
            return f"{self._company_location(settings)}, {self._format_date(document.date)}"
        if binding == "customer_address":
            return customer.address_block if customer else "Kunde nicht zugeordnet"
        if binding == "customer_name":
            return customer.display_name if customer else ""
        if binding == "customer_number":
            return customer.customer_number if customer else ""
        if binding == "your_reference":
            return document.your_reference
        if binding == "our_reference":
            return document.our_reference
        if binding == "project":
            return document.project
        if binding == "references":
            rows = [
                ("Ihre Referenz", document.your_reference),
                ("Unsere Referenz", document.our_reference),
                ("Kundennummer", customer.customer_number if customer else ""),
                ("Projekt / Objekt", document.project),
            ]
            return "\n".join(f"{label}: {value}" for label, value in rows if value)
        if binding == "intro_text":
            return render_placeholders(document.intro_text, document, customer, settings)
        if binding == "closing_payment_text":
            return render_placeholders(
                combined_closing_payment_text(document.payment_terms, document.closing_text),
                document,
                customer,
                settings,
            )
        if binding == "payment_terms":
            return render_placeholders(document.payment_terms, document, customer, settings)
        if binding == "closing_text":
            return render_placeholders(document.closing_text, document, customer, settings)
        if binding == "footer_text":
            footer_lines = [
                settings.get("footer_text", ""),
                " | ".join(line for line in [settings.get("bank_name", ""), settings.get("iban", ""), settings.get("company_uid", "")] if line),
                settings.get("slogan", ""),
            ]
            return "\n".join(line for line in footer_lines if line)
        if binding == "company_name":
            return settings.get("company_name", "")
        if binding == "company_address":
            return "\n".join(
                line
                for line in [
                    settings.get("company_name", ""),
                    settings.get("company_extra", ""),
                    settings.get("company_street", ""),
                    settings.get("company_postal_city", ""),
                    settings.get("company_phone", ""),
                    settings.get("company_email", ""),
                    settings.get("company_website", ""),
                ]
                if line
            )
        return render_placeholders(static_text, document, customer, settings)

    @staticmethod
    def _overlay_rect(item: dict) -> dict[str, float]:
        x = float(item.get("x_mm", 0)) * PdfLayout.MM
        y_top = (A4_HEIGHT_MM - float(item.get("y_mm", 0))) * PdfLayout.MM
        width = float(item.get("width_mm", 10)) * PdfLayout.MM
        height = float(item.get("height_mm", 8)) * PdfLayout.MM
        return {"x": x, "top": y_top, "bottom": y_top - height, "width": width, "height": height}

    @staticmethod
    def _overlay_inner_rect(item: dict) -> dict[str, float]:
        rect = PdfService._overlay_rect(item)
        padding = min(
            overlay_item_padding_mm(item) * PdfLayout.MM,
            max(0.0, rect["width"] / 2 - 0.5),
            max(0.0, rect["height"] / 2 - 0.5),
        )
        return {
            "x": rect["x"] + padding,
            "top": rect["top"] - padding,
            "bottom": rect["bottom"] + padding,
            "width": max(1.0, rect["width"] - padding * 2),
            "height": max(1.0, rect["height"] - padding * 2),
        }

    def _body_story(self, bundle: PdfBundle, template: dict, normal, mm, layout: dict) -> list[object]:
        from reportlab.platypus import Paragraph, Spacer

        story: list[object] = []
        document = bundle.document
        body_ids = {"intro", "positions", "totals", "payment_terms", "closing", "closing_payment"}
        rendered_texts = {
            "intro": render_placeholders(document.intro_text, document, bundle.customer, bundle.settings),
            "payment_terms": render_placeholders(document.payment_terms, document, bundle.customer, bundle.settings),
            "closing": render_placeholders(document.closing_text, document, bundle.customer, bundle.settings),
            "closing_payment": render_placeholders(combined_closing_payment_text(document.payment_terms, document.closing_text), document, bundle.customer, bundle.settings),
        }
        sections = template.get("sections", [])
        blocks = {block.get("id"): block for block in template.get("blocks", []) if block.get("id") in body_ids}
        if blocks:
            body_order = [
                block_id
                for block_id, block in sorted(blocks.items(), key=lambda pair: float(pair[1].get("y_mm", 999)))
                if block_id in body_ids
            ]
        else:
            body_order = [section.get("id") for section in sections if section.get("id") in body_ids]
        if "positions" not in body_order or "totals" not in body_order or body_order.index("positions") > body_order.index("totals"):
            body_order = ["intro", "positions", "totals", "closing_payment"]

        previous_bottom_mm: float | None = None
        for section_id in body_order:
            section = section_by_id(template, section_id) or {}
            if not section.get("visible", True) and not section.get("protected", False):
                continue
            block = blocks.get(section_id)
            if block and previous_bottom_mm is not None:
                gap = float(block.get("y_mm", previous_bottom_mm)) - previous_bottom_mm
                if gap > 0:
                    story.append(Spacer(1, min(gap, 35) * mm))
            added = False
            if section_id == "positions":
                self._append_indented(story, self._positions_table(bundle, normal, block), block, layout)
                added = True
            elif section_id == "totals":
                self._append_indented(story, self._totals_table(bundle, block), block, layout)
                added = True
            else:
                text = rendered_texts.get(section_id, "")
                if text:
                    self._append_indented(
                        story,
                        Paragraph(self._html(text), self._section_style(normal, section, block, layout)),
                        block,
                        layout,
                    )
                    added = True
            after = float(section.get("spacing_after", template.get("layout", {}).get("section_spacing", 4)) or 0)
            if block:
                previous_bottom_mm = float(block.get("y_mm", previous_bottom_mm or 0)) + float(block.get("height_mm", 0))
            if added and after > 0 and not block:
                story.append(Spacer(1, min(after, 20) * mm))
        return story

    def _append_indented(self, story: list[object], element, block: dict | None, layout: dict) -> None:
        if not block:
            story.append(element)
            return
        from reportlab.platypus import Indenter

        try:
            left_delta = max(0, (float(block.get("x_mm", layout.get("left_margin_mm", 18))) - float(layout.get("left_margin_mm", 18))) * PdfLayout.MM)
        except (TypeError, ValueError):
            left_delta = 0
        if left_delta:
            story.append(Indenter(left=left_delta))
            story.append(element)
            story.append(Indenter(left=-left_delta))
        else:
            story.append(element)

    def _positions_table(self, bundle: PdfBundle, normal_style, block: dict | None = None):
        from reportlab.lib import colors
        from reportlab.lib.units import mm
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.platypus import Paragraph, Table, TableStyle

        try:
            width_mm = max(120, min(180, float((block or {}).get("width_mm", 174))))
        except (TypeError, ValueError):
            width_mm = 174
        proportions = [84, 17, 16, 22, 15, 20]
        total = sum(proportions)
        col_widths = [(width_mm * part / total) * mm for part in proportions]
        table_data = [["Bezeichnung", "Menge", "Einheit", "Preis", "Rabatt", "Total"]]
        heading_style = ParagraphStyle("PositionHeading", parent=normal_style, fontName="Helvetica-Bold")
        heading_commands = []
        for index, position in enumerate(bundle.positions):
            if position.position_type == "heading":
                row = len(table_data)
                table_data.append([Paragraph(self._html(position.description), heading_style), "", "", "", "", ""])
                heading_commands.append(("SPAN", (0, row), (-1, row)))
                if index + 1 < len(bundle.positions):
                    heading_commands.append(("NOSPLIT", (0, row), (-1, row + 1)))
                continue
            table_data.append(
                [
                    Paragraph(self._html(position.description), normal_style),
                    format_decimal(position.quantity, 2).rstrip("0").rstrip("."),
                    position.unit,
                    format_chf(position.unit_price).replace("CHF ", ""),
                    f"{format_decimal(position.discount_percent, 1).rstrip('0').rstrip('.')}%",
                    format_chf(position.line_total_excl_vat).replace("CHF ", ""),
                ]
            )
        table = Table(
            table_data,
            colWidths=col_widths,
            repeatRows=1,
            hAlign="LEFT",
        )
        table.setStyle(
            TableStyle(
                [
                    ("LINEABOVE", (0, 0), (-1, 0), 0.5, colors.HexColor("#404040")),
                    ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.HexColor("#404040")),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 8.0),
                    ("TEXTCOLOR", (0, 0), (-1, -1), colors.HexColor("#303030")),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
                    ("ALIGN", (1, 0), (-1, 0), "RIGHT"),
                    ("TOPPADDING", (0, 0), (-1, -1), 2),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ] + heading_commands
            )
        )
        return table

    def _totals_table(self, bundle: PdfBundle, block: dict | None = None):
        from reportlab.lib import colors
        from reportlab.lib.units import mm
        from reportlab.platypus import Table, TableStyle

        document = bundle.document
        try:
            width_mm = max(75, min(150, float((block or {}).get("width_mm", 150))))
        except (TypeError, ValueError):
            width_mm = 150
        rows = [["Total exkl. MwSt", format_chf(document.subtotal_excl_vat)]]
        for group in bundle.vat_groups:
            rows.append(
                [
                    f"Zuzüglich MwSt {format_decimal(group.rate, 1).rstrip('0').rstrip('.')}% auf {format_chf(group.base)}",
                    format_chf(group.vat),
                ]
            )
        rows.append(["Total inkl. MwSt", format_chf(document.total_incl_vat)])
        table = Table(rows, colWidths=[width_mm * 0.72 * mm, width_mm * 0.28 * mm], hAlign="LEFT")
        table.setStyle(
            TableStyle(
                [
                    ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
                    ("LINEABOVE", (0, 0), (-1, 0), 0.5, colors.HexColor("#404040")),
                    ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.HexColor("#404040")),
                    ("LINEBELOW", (0, -1), (-1, -1), 0.7, colors.HexColor("#404040")),
                    ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 8.7),
                    ("TOPPADDING", (0, 0), (-1, -1), 3),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ]
            )
        )
        return table

    def _draw_fixed_page_areas(self, canvas, bundle: PdfBundle, template: dict, layout: dict, page_width: float, page_height: float) -> None:
        canvas.setFillColorRGB(1, 1, 1)
        canvas.rect(0, 0, page_width, page_height, stroke=0, fill=1)
        self._draw_company_header(canvas, bundle.settings, template, layout, page_width)
        self._draw_extra_images(canvas, template, layout)
        self._draw_recipient_address(canvas, bundle.customer, layout)
        self._draw_document_title_and_references(canvas, bundle, layout)
        self._draw_footer(canvas, bundle, template, layout, page_width)

    def _draw_company_header(self, canvas, settings: dict[str, str], template: dict, layout: dict, page_width: float) -> None:
        logo = template.get("logo", {})
        logo_block = self._block_rect(layout, "logo")
        logo_data = block_by_id(template, "logo") or {}
        logo_visible = logo.get("logo_visible") or bool(logo_data.get("visible", False))
        logo_path = str(logo_data.get("image_path") or logo.get("logo_path", ""))
        if logo_visible and logo_path:
            if logo_block:
                self._draw_image_rect(canvas, logo_path, logo_block)
            else:
                logo_width = self._image_width(logo)
                logo_x = self._aligned_x(layout, page_width, logo_width, str(logo.get("logo_alignment", "links")))
                self._draw_image(canvas, logo_path, logo_x, layout["header_y"] - 20 * PdfLayout.MM, logo)
        lines = [
            settings.get("company_name", ""),
            settings.get("company_extra", ""),
            settings.get("company_street", ""),
            settings.get("company_postal_city", ""),
            settings.get("company_phone", ""),
            settings.get("company_email", ""),
            settings.get("company_website", ""),
            settings.get("company_uid", ""),
        ]
        canvas.setFillColorRGB(0.18, 0.18, 0.18)
        canvas.setFont("Helvetica-Bold", 10)
        first = True
        header_rect = self._block_rect(layout, "header")
        y = header_rect["top"] if header_rect else layout["header_y"]
        logo_is_left = str(logo.get("logo_alignment", "links")) == "links"
        x = (header_rect["x"] if header_rect else layout["left_margin"]) + (42 * PdfLayout.MM if logo_visible and logo.get("logo_path") and logo_is_left else 0)
        for line in [line for line in lines if line]:
            canvas.setFont("Helvetica-Bold" if first else "Helvetica", 9 if first else 7.5)
            canvas.drawString(x, y, line)
            y -= 10
            first = False

    def _draw_recipient_address(self, canvas, customer: Customer | None, layout: dict) -> None:
        address = customer.address_block.splitlines() if customer else ["Kunde nicht zugeordnet"]
        canvas.setFillColorRGB(0.12, 0.12, 0.12)
        canvas.setFont("Helvetica", 10)
        recipient_rect = self._block_rect(layout, "recipient")
        y = recipient_rect["top"] if recipient_rect else layout["recipient_y"]
        x = recipient_rect["x"] if recipient_rect else layout["recipient_x"]
        for line in address:
            canvas.drawString(x, y, line)
            y -= 12

    def _draw_document_title_and_references(self, canvas, bundle: PdfBundle, layout: dict) -> None:
        document = bundle.document
        customer = bundle.customer
        canvas.setFillColorRGB(0.15, 0.15, 0.15)
        canvas.setFont("Helvetica-Bold", 18)
        title_rect = self._block_rect(layout, "title")
        title_x = title_rect["x"] if title_rect else layout["title_x"]
        title_y = title_rect["top"] if title_rect else layout["title_y"]
        canvas.drawString(title_x, title_y, f"{document.german_type} {document.number}")

        canvas.setFont("Helvetica", 9)
        date_rect = self._block_rect(layout, "date_location")
        canvas.drawString(
            date_rect["x"] if date_rect else title_x,
            date_rect["top"] if date_rect else layout["date_y"],
            f"{self._company_location(bundle.settings)}, {self._format_date(document.date)}",
        )

        rows = [
            ("Ihre Referenz", document.your_reference),
            ("Unsere Referenz", document.our_reference),
            ("Kundennummer", customer.customer_number if customer else ""),
            ("Projekt / Objekt", document.project),
        ]
        references_rect = self._block_rect(layout, "references")
        reference_x = references_rect["x"] if references_rect else layout["reference_x"]
        y = references_rect["top"] if references_rect else layout["reference_y"]
        canvas.setFont("Helvetica", 8.8)
        for label, value in [(label, value) for label, value in rows if value]:
            canvas.drawString(reference_x, y, label)
            canvas.drawString(reference_x + 32 * PdfLayout.MM, y, f": {value}")
            y -= 12

    def _draw_footer(self, canvas, bundle: PdfBundle, template: dict, layout: dict, page_width: float) -> None:
        settings = bundle.settings
        logo = template.get("logo", {})
        image_block = self._block_rect(layout, "images")
        optional_data = block_by_id(template, "images") or {}
        optional_path = str(optional_data.get("image_path") or logo.get("optional_image_path", ""))
        optional_visible = logo.get("optional_image_visible") or bool(optional_data.get("visible", False))
        if optional_visible and optional_path:
            if image_block:
                self._draw_image_rect(canvas, optional_path, image_block)
            else:
                image_width = self._image_width(logo, optional=True)
                image_x = self._aligned_x(layout, page_width, image_width, str(logo.get("optional_image_alignment", "rechts")))
                self._draw_image(canvas, optional_path, image_x, layout["footer_y"] + 2 * PdfLayout.MM, logo, optional=True)
        footer_text = self._template_text(template, "footer", bundle, settings.get("footer_text", ""))
        footer_lines = [
            settings.get("company_name", ""),
            " | ".join(
                line
                for line in [
                    settings.get("company_street", ""),
                    settings.get("company_postal_city", ""),
                    settings.get("company_phone", ""),
                    settings.get("company_email", ""),
                ]
                if line
            ),
            " | ".join(
                line
                for line in [
                    settings.get("bank_name", ""),
                    settings.get("iban", ""),
                    settings.get("company_uid", ""),
                ]
                if line
            ),
        ]
        footer_lines.extend(line.strip() for line in footer_text.splitlines() if line.strip())
        footer_lines.append(settings.get("slogan", ""))
        footer_rect = self._block_rect(layout, "footer")
        y = footer_rect["top"] if footer_rect else layout["footer_y"] + 18 * PdfLayout.MM
        center_x = footer_rect["x"] + footer_rect["width"] / 2 if footer_rect else page_width / 2
        canvas.setFont("Helvetica", 7)
        canvas.setFillColorRGB(0.25, 0.25, 0.25)
        for line in [line for line in footer_lines if line]:
            canvas.drawCentredString(center_x, y, line)
            y -= 8

    def _draw_extra_images(self, canvas, template: dict, layout: dict) -> None:
        for block in template.get("blocks", []):
            block_id = str(block.get("id", ""))
            if block_id in {"logo", "images"}:
                continue
            if not block.get("visible", True):
                continue
            if not (block.get("image_role") or block_id.startswith("image_")):
                continue
            path = str(block.get("image_path", ""))
            rect = self._block_rect(layout, block_id)
            if path and rect:
                self._draw_image_rect(canvas, path, rect)

    def _draw_image(self, canvas, image_path: str, x: float, y: float, config: dict, optional: bool = False) -> None:
        path = Path(image_path)
        if not path.exists():
            logging.warning("Gespeichertes PDF-Bild nicht gefunden: %s", image_path)
            return
        width_key = "optional_image_width" if optional else "logo_width"
        height_key = "optional_image_height" if optional else "logo_height"
        try:
            width = float(config.get(width_key, 35)) * PdfLayout.MM
            height = float(config.get(height_key, 20)) * PdfLayout.MM
            canvas.drawImage(str(path), x, y, width=width, height=height, preserveAspectRatio=True, mask="auto")
        except Exception:
            logging.exception("PDF-Bild konnte nicht gezeichnet werden.")

    def _draw_image_rect(self, canvas, image_path: str, rect: dict[str, float]) -> None:
        path = Path(image_path)
        if not path.exists():
            logging.warning("Gespeichertes PDF-Bild nicht gefunden: %s", image_path)
            return
        try:
            canvas.drawImage(
                str(path),
                rect["x"],
                rect["bottom"],
                width=rect["width"],
                height=rect["height"],
                preserveAspectRatio=True,
                mask="auto",
            )
        except Exception:
            logging.exception("PDF-Bild konnte nicht gezeichnet werden.")

    def _section_style(self, base_style, section: dict, block: dict | None = None, layout: dict | None = None):
        from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
        from reportlab.lib.styles import ParagraphStyle

        alignments = {
            "links": TA_LEFT,
            "zentriert": TA_CENTER,
            "rechts": TA_RIGHT,
        }
        try:
            font_size = float(section.get("font_size", base_style.fontSize))
        except (TypeError, ValueError):
            font_size = base_style.fontSize
        font_size = max(6.0, min(font_size, 16.0))
        left_indent = 0
        right_indent = 0
        if block and layout:
            try:
                left_delta = (float(block.get("x_mm", layout.get("left_margin_mm", 18))) - float(layout.get("left_margin_mm", 18))) * PdfLayout.MM
                width = float(block.get("width_mm", 174)) * PdfLayout.MM
                content_width = float(layout.get("content_width", 0))
                left_indent = max(0, left_delta)
                right_indent = max(0, content_width - left_indent - width)
            except (TypeError, ValueError):
                left_indent = 0
                right_indent = 0
        return ParagraphStyle(
            f"Section_{section.get('id', 'text')}",
            parent=base_style,
            fontSize=font_size,
            leading=max(font_size + 1.5, font_size * 1.18),
            alignment=alignments.get(str(section.get("alignment", "links")), TA_LEFT),
            leftIndent=left_indent,
            rightIndent=right_indent,
        )

    def _template_text(self, template: dict, section_id: str, bundle: PdfBundle, fallback: str = "") -> str:
        section = section_by_id(template, section_id)
        if section and not section.get("visible", True) and not section.get("protected", False):
            return ""
        block_id = section.get("text_block_id", "") if section else ""
        text = self._text_block_content(bundle.settings, block_id, fallback)
        return render_placeholders(text, bundle.document, bundle.customer, bundle.settings)

    @staticmethod
    def _text_block_content(settings: dict[str, str], block_id: str, fallback: str = "") -> str:
        if not block_id:
            return fallback
        try:
            blocks = json.loads(settings.get(TEXT_BLOCKS_KEY, "") or "[]")
        except json.JSONDecodeError:
            return fallback
        for block in blocks:
            if block.get("id") == block_id:
                if not block.get("active", True):
                    return fallback
                return str(block.get("content", fallback))
        return fallback

    @staticmethod
    def _image_width(config: dict, optional: bool = False) -> float:
        width_key = "optional_image_width" if optional else "logo_width"
        try:
            return float(config.get(width_key, 35)) * PdfLayout.MM
        except (TypeError, ValueError):
            return 35 * PdfLayout.MM

    @staticmethod
    def _aligned_x(layout: dict, page_width: float, width: float, alignment: str) -> float:
        if alignment == "zentriert":
            return max(layout["left_margin"], (page_width - width) / 2)
        if alignment == "rechts":
            return max(layout["left_margin"], page_width - layout["right_margin"] - width)
        return layout["left_margin"]

    def _template_for(self, bundle: PdfBundle) -> dict:
        key = "invoice" if bundle.document.type == DOCUMENT_TYPE_INVOICE else "offer"
        try:
            templates = json.loads(bundle.settings.get(PDF_TEMPLATES_KEY, "") or "{}")
        except json.JSONDecodeError:
            templates = {}
        defaults = default_templates()
        template = defaults[key]
        if isinstance(templates.get(key), dict):
            template.update(templates[key])
        ensure_overlay_items(template, key)
        self._repair_overlay_background_cache(key, template, templates)
        ensure_visual_blocks(template, key)
        if template.get("mode") != TEMPLATE_MODE_PDF_BACKGROUND:
            sync_layout_from_blocks(template)
        return template

    def _repair_overlay_background_cache(self, template_key: str, template: dict, templates: dict) -> None:
        if template.get("mode") != TEMPLATE_MODE_PDF_BACKGROUND:
            return
        cache_path = Path(str(template.get("background_cache_image_path", "")).strip())
        cache_ok = self._is_valid_background_cache(cache_path, reject_dark=template_key == "invoice")
        if cache_ok:
            return
        pdf_path = Path(str(template.get("background_pdf_path", "")).strip())
        rendered = self._render_opaque_pdf_background(pdf_path, template_key) if pdf_path.is_file() else None
        if rendered:
            template["background_cache_image_path"] = str(rendered)
            return
        if template_key != "invoice":
            return
        offer_template = default_templates()["offer"]
        if isinstance(templates.get("offer"), dict):
            offer_template.update(templates["offer"])
        ensure_overlay_items(offer_template, "offer")
        offer_cache = Path(str(offer_template.get("background_cache_image_path", "")).strip())
        offer_pdf = Path(str(offer_template.get("background_pdf_path", "")).strip())
        if offer_pdf.is_file():
            rendered = self._render_opaque_pdf_background(offer_pdf, "invoice")
            if rendered:
                template["background_pdf_path"] = str(offer_pdf)
                template["background_cache_image_path"] = str(rendered)
                return
        if self._is_valid_background_cache(offer_cache, reject_dark=False):
            template["background_pdf_path"] = str(offer_pdf) if offer_pdf.is_file() else template.get("background_pdf_path", "")
            template["background_cache_image_path"] = str(offer_cache)

    @staticmethod
    def _is_valid_background_cache(path: Path, reject_dark: bool = False) -> bool:
        if not path.is_file():
            return False
        if not reject_dark:
            return True
        try:
            from PySide6.QtGui import QImage
        except Exception:
            return True
        image = QImage(str(path))
        if image.isNull():
            return False
        width = image.width()
        height = image.height()
        if width <= 0 or height <= 0:
            return False
        step_x = max(1, width // 24)
        step_y = max(1, height // 24)
        total = 0
        count = 0
        for x in range(0, width, step_x):
            for y in range(0, height, step_y):
                color = image.pixelColor(x, y)
                total += color.red() + color.green() + color.blue()
                count += 3
        return count == 0 or (total / count) > 45

    @staticmethod
    def _render_opaque_pdf_background(pdf_path: Path, template_key: str) -> Path | None:
        if not pdf_path.is_file():
            return None
        try:
            from PySide6.QtCore import QCoreApplication, QSize, Qt
            from PySide6.QtGui import QImage, QPainter
            from PySide6.QtPdf import QPdfDocument, QPdfDocumentRenderOptions
        except Exception:
            return None
        if QCoreApplication.instance() is None:
            return None
        document = QPdfDocument()
        if document.load(str(pdf_path)) != QPdfDocument.Error.None_ or document.pageCount() < 1:
            return None
        page_size = document.pagePointSize(0)
        width_px = max(1, int(page_size.width() / 72 * 300))
        height_px = max(1, int(page_size.height() / 72 * 300))
        rendered = document.render(0, QSize(width_px, height_px), QPdfDocumentRenderOptions())
        if rendered.isNull():
            return None
        image = QImage(rendered.size(), QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.white)
        painter = QPainter(image)
        painter.drawImage(0, 0, rendered)
        painter.end()
        cache_dir = DATA_DIR / "template_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_path = cache_dir / f"pdf_vorlage_{template_key}_{uuid4().hex[:10]}.png"
        return cache_path if image.save(str(cache_path), "PNG") else None

    def _layout(self, template: dict) -> dict[str, float]:
        raw = template.get("layout", {})
        try:
            header_y = float(raw.get("header_y", 297 - float(raw.get("top_margin", 16))))
        except (TypeError, ValueError):
            header_y = 281
        mm_fields = {
            "left_margin": raw.get("left_margin", 18),
            "right_margin": raw.get("right_margin", 18),
            "bottom_margin": raw.get("bottom_margin", 35),
            "header_y": header_y,
            "recipient_x": raw.get("recipient_x", 112),
            "recipient_y": raw.get("recipient_y", 238),
            "title_x": raw.get("title_x", 18),
            "title_y": raw.get("title_y", 207),
            "date_y": raw.get("date_y", 192),
            "reference_x": raw.get("reference_x", 18),
            "reference_y": raw.get("reference_y", 178),
            "table_y": raw.get("table_y", 155),
            "footer_y": raw.get("footer_y", 14),
        }
        layout = {key: float(value) * PdfLayout.MM for key, value in mm_fields.items()}
        layout["left_margin_mm"] = float(raw.get("left_margin", 18))
        layout["right_margin_mm"] = float(raw.get("right_margin", 18))
        layout["blocks"] = self._block_rects(template)
        body_blocks = [
            block
            for block in template.get("blocks", [])
            if block.get("id") in {"intro", "positions", "totals", "payment_terms", "closing"} and block.get("visible", True)
        ]
        if body_blocks:
            top_mm = min(float(block.get("y_mm", A4_HEIGHT_MM - float(raw.get("table_y", 155)))) for block in body_blocks)
            layout["body_top_y"] = (A4_HEIGHT_MM - top_mm) * PdfLayout.MM
        return layout

    def _block_rects(self, template: dict) -> dict[str, dict[str, float]]:
        rects = {}
        for block in template.get("blocks", []):
            try:
                x = float(block.get("x_mm", 0)) * PdfLayout.MM
                y_top = (A4_HEIGHT_MM - float(block.get("y_mm", 0))) * PdfLayout.MM
                width = float(block.get("width_mm", 10)) * PdfLayout.MM
                height = float(block.get("height_mm", 8)) * PdfLayout.MM
            except (TypeError, ValueError):
                continue
            rects[str(block.get("id"))] = {
                "x": x,
                "top": y_top,
                "bottom": y_top - height,
                "width": width,
                "height": height,
            }
        return rects

    @staticmethod
    def _block_rect(layout: dict, block_id: str) -> dict[str, float] | None:
        return layout.get("blocks", {}).get(block_id)

    @staticmethod
    def _html(value: str) -> str:
        return escape(value).replace("\n", "<br/>")

    @staticmethod
    def _company_location(settings: dict[str, str]) -> str:
        value = settings.get("company_postal_city", "").strip()
        parts = value.split(maxsplit=1)
        if len(parts) == 2 and parts[0].isdigit():
            return parts[1]
        return value or "Musterstadt"

    @staticmethod
    def _format_date(value) -> str:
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
