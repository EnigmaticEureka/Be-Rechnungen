from __future__ import annotations

import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from app.models.database import Database
from app.models.entities import Customer, DOCUMENT_TYPE_INVOICE, DOCUMENT_TYPE_OFFER, Document, DocumentPosition
from app.models.repositories import SettingsRepository
from app.services.calculation_service import CalculationService
from app.services.pdf_service import PdfBundle, PdfService
from app.services.template_service import (
    TemplateService,
    block_by_id,
    default_templates,
    ensure_overlay_items,
    overlay_item,
    overlay_item_padding_mm,
    project_overlay_item_geometry,
    render_placeholders,
    sync_layout_from_blocks,
    validate_visual_blocks,
)


class TemplateServiceTests(unittest.TestCase):
    def test_document_defaults_and_safe_placeholders(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Database(Path(temp_dir) / "test.sqlite3")
            database.initialize(seed_demo=False)
            settings = SettingsRepository(database)
            service = TemplateService(settings)

            intro, terms, closing = service.document_defaults(DOCUMENT_TYPE_INVOICE)

            self.assertIn("Sehr geehrte Damen und Herren", intro)
            self.assertEqual("", terms)
            self.assertIn("15 Tagen", closing)
            self.assertIn("Ich grüsse Sie freundlich", closing)

            document = Document(
                type=DOCUMENT_TYPE_INVOICE,
                number="2026-0001",
                date=date(2026, 5, 31),
                project="Musterprojekt",
                your_reference="Ziegler",
            )
            customer = Customer(company_name="Musterkunde AG", customer_number="K-100")
            rendered = render_placeholders(
                "{kunde} / {dokumentnummer} / {kundennummer} / {unbekannt}",
                document,
                customer,
                {"company_name": "Schreinerei Beispiel AG"},
            )

            self.assertEqual(rendered, "Musterkunde AG / 2026-0001 / K-100 / {unbekannt}")

    def test_deleted_default_text_block_uses_safe_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Database(Path(temp_dir) / "test.sqlite3")
            database.initialize(seed_demo=False)
            settings = SettingsRepository(database)
            service = TemplateService(settings)

            service.delete_text_block("invoice_intro")
            intro, _, _ = service.document_defaults(DOCUMENT_TYPE_INVOICE)

            self.assertIn("Sehr geehrte Damen und Herren", intro)

    def test_visual_block_coordinates_update_legacy_layout(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Database(Path(temp_dir) / "test.sqlite3")
            database.initialize(seed_demo=False)
            service = TemplateService(SettingsRepository(database))
            template = service.template_for(DOCUMENT_TYPE_INVOICE)

            title = block_by_id(template, "title")
            self.assertIsNotNone(title)
            title["x_mm"] = 30
            title["y_mm"] = 88
            sync_layout_from_blocks(template)

            self.assertEqual(template["layout"]["title_x"], 30)
            self.assertEqual(template["layout"]["title_y"], 209)

    def test_visual_validation_keeps_address_in_window_zone(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Database(Path(temp_dir) / "test.sqlite3")
            database.initialize(seed_demo=False)
            service = TemplateService(SettingsRepository(database))
            template = service.template_for(DOCUMENT_TYPE_INVOICE)

            recipient = block_by_id(template, "recipient")
            self.assertIsNotNone(recipient)
            recipient["x_mm"] = 30
            valid, message = validate_visual_blocks(template)

            self.assertFalse(valid)
            self.assertIn("Adressblock", message)

    def test_overlay_items_can_move_freely_and_persist(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Database(Path(temp_dir) / "test.sqlite3")
            database.initialize(seed_demo=False)
            settings = SettingsRepository(database)
            service = TemplateService(settings)
            template = service.template_for(DOCUMENT_TYPE_INVOICE)

            address = next(item for item in template["items"] if item["field_binding"] == "customer_address")
            address["x_mm"] = 25
            address["y_mm"] = 35
            valid, message = service.validate_template(template)
            service.save_template("invoice", template)
            reloaded = service.template_for(DOCUMENT_TYPE_INVOICE)
            reloaded_address = next(item for item in reloaded["items"] if item["field_binding"] == "customer_address")

            self.assertTrue(valid, message)
            self.assertEqual(reloaded_address["x_mm"], 25)
            self.assertEqual(reloaded_address["y_mm"], 35)

    def test_overlay_defaults_include_safe_margins_and_spacing(self) -> None:
        template = default_templates()["offer"]
        ensure_overlay_items(template, "offer")

        self.assertEqual(template["safe_margin_top_mm"], 15.0)
        self.assertEqual(template["safe_margin_bottom_mm"], 20.0)
        self.assertEqual(template["safe_margin_left_mm"], 18.0)
        self.assertEqual(template["safe_margin_right_mm"], 18.0)
        self.assertEqual(template["spacing_after_totals_mm"], 6.0)
        self.assertEqual(template["spacing_between_text_blocks_mm"], 4.0)
        self.assertTrue(template["show_safe_area_guides"])
        self.assertTrue(all("respect_safe_margins" in item for item in template["items"]))
        self.assertTrue(all("spacing_before_mm" in item for item in template["items"]))
        self.assertTrue(all("spacing_after_mm" in item for item in template["items"]))
        self.assertTrue(all("padding_mm" in item for item in template["items"]))
        self.assertTrue(all(overlay_item_padding_mm(item) == 2.0 for item in template["items"]))

    def test_overlay_validation_rejects_impossible_safe_margins(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Database(Path(temp_dir) / "test.sqlite3")
            database.initialize(seed_demo=False)
            service = TemplateService(SettingsRepository(database))
            template = service.template_for(DOCUMENT_TYPE_INVOICE)
            template["safe_margin_top_mm"] = 150
            template["safe_margin_bottom_mm"] = 150

            valid, message = service.validate_template(template)

            self.assertFalse(valid)
            self.assertIn("Mindestabstand", message)

    def test_safe_margin_changes_do_not_move_overlay_items(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Database(Path(temp_dir) / "test.sqlite3")
            database.initialize(seed_demo=False)
            settings = SettingsRepository(database)
            service = TemplateService(settings)
            template = service.template_for(DOCUMENT_TYPE_INVOICE)
            address = next(item for item in template["items"] if item["field_binding"] == "customer_address")
            address["x_mm"] = 112
            address["y_mm"] = 55
            original = (address["x_mm"], address["y_mm"])
            template["safe_margin_top_mm"] = 45
            template["safe_margin_bottom_mm"] = 28

            ensure_overlay_items(template, "invoice")
            service.save_template("invoice", template)
            reloaded = service.template_for(DOCUMENT_TYPE_INVOICE)
            reloaded_address = next(item for item in reloaded["items"] if item["field_binding"] == "customer_address")

            self.assertEqual((reloaded_address["x_mm"], reloaded_address["y_mm"]), original)

    def test_fixed_overlay_items_are_not_repeated_by_position_heuristics(self) -> None:
        table_item = {"field_binding": "positions_table", "y_mm": 145}

        self.assertFalse(PdfService._should_draw_overlay_item({"field_binding": "customer_address"}, table_item, 1, 3))
        self.assertFalse(PdfService._should_draw_overlay_item({"field_binding": "document_title"}, table_item, 1, 3))
        self.assertTrue(PdfService._should_draw_overlay_item({"field_binding": "footer_text", "repeat_on_pages": "all"}, table_item, 1, 3))

    def test_fixed_overlay_repeat_rules_are_coordinate_independent(self) -> None:
        address = {"field_binding": "customer_address", "repeat_on_pages": "all", "x_mm": 112, "y_mm": 55}
        first_only = {"field_binding": "customer_address", "repeat_on_pages": "first", "x_mm": 112, "y_mm": 55}

        self.assertTrue(PdfService._should_draw_fixed_overlay_item(address, 0, 2))
        self.assertTrue(PdfService._should_draw_fixed_overlay_item(address, 1, 2))
        self.assertTrue(PdfService._should_draw_fixed_overlay_item(first_only, 0, 2))
        self.assertFalse(PdfService._should_draw_fixed_overlay_item(first_only, 1, 2))

    def test_closing_flow_item_is_selected_by_binding_only(self) -> None:
        items = [
            {"id": "company_header", "type": "multiline_field", "field_binding": "company_address"},
            {"id": "customer_address", "type": "multiline_field", "field_binding": "customer_address"},
            {"id": "closing_payment_text", "type": "multiline_field", "field_binding": "closing_payment_text"},
        ]

        selected = PdfService._first_overlay_item_by_binding(items, "closing_payment_text")

        self.assertEqual(selected["id"], "closing_payment_text")

    def test_continuation_table_start_respects_top_safe_margin(self) -> None:
        table_item = {"field_binding": "positions_table", "y_mm": 145, "continuation_table_y_mm": 12}

        self.assertEqual(PdfService._overlay_table_start_y_mm(table_item, page_index=1, content_top_mm=35), 35)

    def test_page_top_shift_moves_table_with_topmost_editor_item(self) -> None:
        service = PdfService()
        fixed_items = [
            {"field_binding": "customer_address", "repeat_on_pages": "first", "x_mm": 112, "y_mm": 5, "height_mm": 20},
            {"field_binding": "document_title", "repeat_on_pages": "first", "x_mm": 18, "y_mm": 88, "height_mm": 12},
        ]
        table_item = {"field_binding": "positions_table", "y_mm": 145, "continuation_table_y_mm": 12}

        shift = service._overlay_page_top_shift(fixed_items, table_item, page_index=0, content_top_mm=15)

        self.assertEqual(shift, 10)
        self.assertEqual(PdfService._overlay_table_start_y_mm(table_item, page_index=0, content_top_mm=15, page_shift_mm=shift), 155)

    def test_fixed_overlay_plan_keeps_relative_y_when_table_anchor_shifts_page(self) -> None:
        service = PdfService()
        fixed_items = [
            {"id": "address", "field_binding": "customer_address", "repeat_on_pages": "first", "x_mm": 112, "y_mm": 55, "height_mm": 20},
            {"id": "title", "field_binding": "document_title", "repeat_on_pages": "first", "x_mm": 18, "y_mm": 88, "height_mm": 12},
        ]

        planned = service._plan_overlay_item_group(fixed_items, 0, 30, 260, anchor_y_mm=10)

        self.assertEqual([item.page_index for item in planned], [0, 0])
        self.assertEqual([item.item["y_mm"] for item in planned], [75, 108])

    def test_free_overlay_item_can_ignore_safe_margin_shift(self) -> None:
        service = PdfService()
        fixed_items = [
            {"id": "header_icon", "type": "image", "repeat_on_pages": "all", "x_mm": 10, "y_mm": 4, "height_mm": 12, "respect_safe_margins": False},
            {"id": "address", "field_binding": "customer_address", "repeat_on_pages": "first", "x_mm": 112, "y_mm": 40, "height_mm": 20},
        ]

        planned = service._plan_overlay_item_group(fixed_items, 0, 20, 260)

        planned_by_id = {item.item["id"]: item for item in planned}
        self.assertEqual(planned_by_id["header_icon"].item["y_mm"], 4)
        self.assertEqual(planned_by_id["address"].item["y_mm"], 40)

    def test_free_overlay_item_does_not_shift_table_start(self) -> None:
        service = PdfService()
        fixed_items = [
            {"id": "header_icon", "type": "image", "repeat_on_pages": "all", "x_mm": 10, "y_mm": 4, "height_mm": 12, "respect_safe_margins": False},
        ]
        table_item = {"field_binding": "positions_table", "y_mm": 145, "continuation_table_y_mm": 12}

        shift = service._overlay_page_top_shift(fixed_items, table_item, page_index=0, content_top_mm=20)

        self.assertEqual(shift, 0)

    def test_safe_overlay_item_projects_inside_left_and_right_margins(self) -> None:
        service = PdfService()
        template = default_templates()["invoice"]
        template["safe_margin_left_mm"] = 18
        template["safe_margin_right_mm"] = 18
        fixed_items = [
            {
                "id": "wide_title",
                "field_binding": "document_title",
                "repeat_on_pages": "first",
                "x_mm": 2,
                "y_mm": 40,
                "width_mm": 205,
                "height_mm": 10,
            }
        ]

        planned = service._plan_overlay_item_group(fixed_items, 0, 15, 260, template=template)

        self.assertEqual(planned[0].item["x_mm"], 18)
        self.assertEqual(planned[0].item["width_mm"], 174)

    def test_narrow_document_text_keeps_width_while_respecting_side_margins(self) -> None:
        template = default_templates()["invoice"]
        template["safe_margin_left_mm"] = 18
        template["safe_margin_right_mm"] = 18
        item = {
            "id": "closing_payment_text",
            "field_binding": "closing_payment_text",
            "x_mm": 170,
            "y_mm": 240,
            "width_mm": 42,
            "height_mm": 24,
            "respect_safe_margins": True,
        }

        projected = project_overlay_item_geometry(item, template)

        self.assertEqual(projected["width_mm"], 42)
        self.assertEqual(projected["x_mm"], 150)

    def test_padding_does_not_change_outer_projection(self) -> None:
        template = default_templates()["invoice"]
        template["safe_margin_top_mm"] = 15
        template["safe_margin_bottom_mm"] = 20
        item = {
            "id": "text",
            "field_binding": "intro_text",
            "x_mm": 2,
            "y_mm": 5,
            "width_mm": 40,
            "height_mm": 20,
            "padding_mm": 12,
            "respect_safe_margins": True,
        }

        projected = project_overlay_item_geometry(item, template)

        self.assertEqual(projected["x_mm"], 18)
        self.assertEqual(projected["y_mm"], 15)
        self.assertEqual(projected["width_mm"], 40)
        self.assertEqual(projected["height_mm"], 20)

    def test_padding_is_clamped_without_using_old_element_margins(self) -> None:
        item = {"padding_mm": 50, "element_margin_left_mm": 60}

        self.assertEqual(overlay_item_padding_mm(item), 20.0)

    def test_element_spacing_pushes_following_safe_item_down(self) -> None:
        service = PdfService()
        fixed_items = [
            {"id": "title", "field_binding": "document_title", "repeat_on_pages": "first", "x_mm": 18, "y_mm": 40, "width_mm": 80, "height_mm": 10, "spacing_after_mm": 12},
            {"id": "date", "field_binding": "date_location", "repeat_on_pages": "first", "x_mm": 18, "y_mm": 45, "width_mm": 80, "height_mm": 8},
        ]

        planned = service._plan_overlay_item_group(fixed_items, 0, 15, 260)

        planned_by_id = {item.item["id"]: item.item for item in planned}
        self.assertEqual(planned_by_id["date"]["y_mm"], 62)

    def test_fixed_overlay_plan_moves_bottom_overflow_to_next_page_without_mutating_source(self) -> None:
        service = PdfService()
        fixed_items = [
            {"id": "address", "field_binding": "customer_address", "repeat_on_pages": "first", "x_mm": 112, "y_mm": 40, "height_mm": 20},
            {"id": "note", "field_binding": "static_text", "repeat_on_pages": "first", "x_mm": 18, "y_mm": 250, "height_mm": 30},
        ]

        planned = service._plan_overlay_item_group(fixed_items, 0, 15, 260)

        self.assertEqual([item.page_index for item in planned], [0, 1])
        self.assertEqual(planned[1].item["y_mm"], 15)
        self.assertEqual(fixed_items[1]["y_mm"], 250)

    def test_tail_page_starts_at_top_safe_margin(self) -> None:
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfgen import canvas as canvas_module

        with tempfile.TemporaryDirectory() as temp_dir:
            service = PdfService()
            template = default_templates()["invoice"]
            template["safe_margin_top_mm"] = 35
            template["spacing_after_totals_mm"] = 6
            totals_item = next(item for item in template["items"] if item["field_binding"] == "totals_block")
            closing_item = next(item for item in template["items"] if item["field_binding"] == "closing_payment_text")
            document = Document(
                type=DOCUMENT_TYPE_INVOICE,
                number="425.235",
                customer_id=1,
                payment_terms="Zahlbar rein netto innerhalb von 15 Tagen.",
                closing_text="Ich grüsse Sie freundlich",
            )
            document.subtotal_excl_vat = Decimal("100.00")
            document.vat_total = Decimal("8.10")
            document.total_incl_vat = Decimal("108.10")
            bundle = PdfBundle(
                document,
                [],
                Customer(company_name="Musterkunde AG"),
                {},
                CalculationService().calculate_document(
                    [DocumentPosition(description="Test", quantity=Decimal("1"), unit="Stk.", unit_price=Decimal("100.00"), vat_rate=Decimal("8.1"))],
                    "0.05",
                ).vat_groups,
            )
            pdf_canvas = canvas_module.Canvas(str(Path(temp_dir) / "measure.pdf"), pagesize=A4)

            layout = service._overlay_tail_layout(pdf_canvas, bundle, None, totals_item, closing_item, 35, 260, template)

            self.assertEqual(layout["totals_y_mm"], 35)
            self.assertAlmostEqual(layout["closing_y_mm"], 35 + layout["totals_height_mm"] + 6, places=2)

    def test_overlay_pdf_generation_smoke(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Database(Path(temp_dir) / "test.sqlite3")
            database.initialize(seed_demo=False)
            settings = SettingsRepository(database)
            service = TemplateService(settings)
            template = service.template_for(DOCUMENT_TYPE_INVOICE)
            title = next(item for item in template["items"] if item["field_binding"] == "document_title")
            title["x_mm"] = 32
            service.save_template("invoice", template)

            customer = Customer(company_name="Musterkunde AG", street="Beispielstrasse 1", postal_code="8000", city="Musterstadt")
            document = Document(type=DOCUMENT_TYPE_INVOICE, number="425.235", customer_id=1, intro_text="Einleitung", payment_terms="Zahlbar innert 15 Tagen.", closing_text="Freundliche Grüsse")
            positions = [
                DocumentPosition(description="Montagearbeit", quantity=Decimal("2.5"), unit="Std.", unit_price=Decimal("72.00"), vat_rate=Decimal("8.1")),
                DocumentPosition(description="Material", quantity=Decimal("1"), unit="Stk.", unit_price=Decimal("120.00"), vat_rate=Decimal("8.1")),
            ]
            totals = CalculationService().calculate_document(positions, "0.05")
            document.subtotal_excl_vat = totals.subtotal_excl_vat
            document.vat_total = totals.vat_total
            document.total_incl_vat = totals.total_incl_vat
            app_settings = settings.get_all()
            output = Path(temp_dir) / "overlay.pdf"

            PdfService().create_pdf(PdfBundle(document, positions, customer, app_settings, totals.vat_groups), output)

            self.assertTrue(output.exists())
            self.assertGreater(output.stat().st_size, 500)

    def test_overlay_schema_v4_moves_intro_out_of_table(self) -> None:
        template = default_templates()["offer"]
        template["overlay_schema_version"] = 3
        table = next(item for item in template["items"] if item["field_binding"] == "positions_table")
        table["show_intro_in_table"] = True
        table["standard_text_id"] = "offer_intro"
        intro = next(item for item in template["items"] if item["field_binding"] == "intro_text")
        intro["visible"] = False

        ensure_overlay_items(template, "offer")

        self.assertFalse(table["show_intro_in_table"])
        self.assertEqual("", table["standard_text_id"])
        self.assertTrue(intro["visible"])
        self.assertEqual(template["overlay_schema_version"], 8)

    def test_overlay_schema_v4_adds_intro_field_when_missing(self) -> None:
        template = default_templates()["invoice"]
        template["overlay_schema_version"] = 3
        template["items"] = [
            item
            for item in template["items"]
            if item.get("field_binding") != "intro_text"
        ]
        table = next(item for item in template["items"] if item["field_binding"] == "positions_table")
        table["show_intro_in_table"] = True
        table["standard_text_id"] = "invoice_intro"

        ensure_overlay_items(template, "invoice")

        table = next(item for item in template["items"] if item["field_binding"] == "positions_table")
        intro_items = [item for item in template["items"] if item.get("field_binding") == "intro_text"]
        self.assertFalse(table["show_intro_in_table"])
        self.assertEqual("", table["standard_text_id"])
        self.assertEqual(1, len(intro_items))
        self.assertTrue(intro_items[0]["visible"])
        self.assertEqual("invoice_intro", intro_items[0]["standard_text_id"])

    def test_overlay_pdf_with_many_invoice_positions_spans_multiple_pages(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Database(Path(temp_dir) / "test.sqlite3")
            database.initialize(seed_demo=False)
            settings = SettingsRepository(database)
            TemplateService(settings)
            customer = Customer(company_name="Musterkunde AG", street="Beispielstrasse 1", postal_code="8000", city="Musterstadt")
            document = Document(
                type=DOCUMENT_TYPE_INVOICE,
                number="425.235",
                customer_id=1,
                intro_text="Sehr geehrte Damen und Herren\nWir erlauben uns, Ihnen wie folgt in Rechnung zu stellen:",
                payment_terms="Zahlbar rein netto innerhalb von 15 Tagen.",
                closing_text="Bei Fragen stehen wir Ihnen gerne zur Verfügung.\n\nIch grüsse Sie freundlich",
            )
            positions = [
                DocumentPosition(
                    description=f"Position {index:02d} Montagearbeit mit längerer Beschreibung",
                    quantity=Decimal("1.5"),
                    unit="Std.",
                    unit_price=Decimal("72.00"),
                    vat_rate=Decimal("8.1"),
                )
                for index in range(1, 70)
            ]
            totals = CalculationService().calculate_document(positions, "0.05")
            document.subtotal_excl_vat = totals.subtotal_excl_vat
            document.vat_total = totals.vat_total
            document.total_incl_vat = totals.total_incl_vat
            output = Path(temp_dir) / "multi_page_overlay.pdf"

            PdfService().create_pdf(PdfBundle(document, positions, customer, settings.get_all(), totals.vat_groups), output)

            self.assertTrue(output.exists())
            self.assertGreater(output.read_bytes().count(b"/Type /Page"), 2)

    def test_overlay_pdf_with_many_offer_positions_uses_same_flow(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Database(Path(temp_dir) / "test.sqlite3")
            database.initialize(seed_demo=False)
            settings = SettingsRepository(database)
            TemplateService(settings)
            customer = Customer(company_name="Musterkunde AG", street="Beispielstrasse 1", postal_code="8000", city="Musterstadt")
            document = Document(
                type=DOCUMENT_TYPE_OFFER,
                number="OFF-2026-0001",
                customer_id=1,
                intro_text="Sehr geehrte Damen und Herren\nGerne unterbreiten wir Ihnen folgende Offerte:",
                closing_text="Diese Offerte ist 30 Tage gültig.\nBei Fragen stehen wir Ihnen gerne zur Verfügung.\n\nIch grüsse Sie freundlich",
            )
            positions = [
                DocumentPosition(
                    description=f"Position {index:02d} Montagearbeit mit längerer Beschreibung",
                    quantity=Decimal("1.5"),
                    unit="Std.",
                    unit_price=Decimal("72.00"),
                    vat_rate=Decimal("8.1"),
                )
                for index in range(1, 70)
            ]
            totals = CalculationService().calculate_document(positions, "0.05")
            document.subtotal_excl_vat = totals.subtotal_excl_vat
            document.vat_total = totals.vat_total
            document.total_incl_vat = totals.total_incl_vat
            output = Path(temp_dir) / "multi_page_offer_overlay.pdf"

            PdfService().create_pdf(PdfBundle(document, positions, customer, settings.get_all(), totals.vat_groups), output)

            self.assertTrue(output.exists())
            self.assertGreater(output.read_bytes().count(b"/Type /Page"), 2)


if __name__ == "__main__":
    unittest.main()
