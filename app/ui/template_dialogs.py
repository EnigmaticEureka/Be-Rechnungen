from __future__ import annotations

import logging
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QDoubleSpinBox,
    QPlainTextEdit,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.models.entities import Customer, DOCUMENT_TYPE_INVOICE, DOCUMENT_TYPE_OFFER, Document, DocumentPosition
from app.services.calculation_service import CalculationService
from app.services.pdf_service import PdfBundle, PdfService
from app.services.reminder_template import load_reminder_template, save_reminder_template, render_reminder_overlay
from app.services.template_service import PLACEHOLDER_HELP, TemplateService, TextBlock, default_templates, sync_blocks_from_layout
from app.ui.icons import apply_window_icon
from app.ui.visual_template_editor import VisualTemplateEditor
from app.ui.widgets import confirm, readonly_item, show_error, show_info


PLACEHOLDERS = [
    "{kunde}",
    "{ansprechpartner}",
    "{dokumentnummer}",
    "{datum}",
    "{projekt}",
    "{kundennummer}",
    "{ihre_referenz}",
    "{unsere_referenz}",
    "{zahlungsfrist}",
    "{firma}",
]


class TextBlocksDialog(QDialog):
    def __init__(self, template_service: TemplateService, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        apply_window_icon(self)
        self.template_service = template_service
        self.current_id: str | None = None
        self.setWindowTitle("Standardtexte / Textbausteine")
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowMaximizeButtonHint | Qt.WindowType.WindowMinimizeButtonHint)
        self.setSizeGripEnabled(True)
        self.resize(980, 680)
        self._setup_ui()
        self.refresh()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        help_label = QLabel(PLACEHOLDER_HELP)
        help_label.setObjectName("mutedLabel")
        layout.addWidget(help_label)

        body = QHBoxLayout()
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Name", "Kategorie", "Aktiv", "Hinweis"])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self.load_selected)
        body.addWidget(self.table, 1)

        form_widget = QWidget()
        form_layout = QVBoxLayout(form_widget)
        form = QFormLayout()
        self.name_edit = QLineEdit()
        self.category_combo = QComboBox()
        self.category_combo.addItems(["Rechnung", "Offerte", "Allgemein"])
        self.active_check = QCheckBox("Aktiv")
        self.description_edit = QLineEdit()
        self.content_edit = QPlainTextEdit()
        self.content_edit.setMinimumHeight(220)
        form.addRow("Name / Titel", self.name_edit)
        form.addRow("Kategorie", self.category_combo)
        form.addRow("Status", self.active_check)
        form.addRow("Beschreibung", self.description_edit)
        form.addRow("Inhalt", self.content_edit)
        form_layout.addLayout(form)

        placeholder_row = QHBoxLayout()
        self.placeholder_combo = QComboBox()
        self.placeholder_combo.addItems(PLACEHOLDERS)
        insert_button = QPushButton("Platzhalter einfügen")
        insert_button.clicked.connect(self.insert_placeholder)
        placeholder_row.addWidget(self.placeholder_combo)
        placeholder_row.addWidget(insert_button)
        form_layout.addLayout(placeholder_row)

        body.addWidget(form_widget, 1)
        layout.addLayout(body, 1)

        actions = QHBoxLayout()
        for text, slot in [
            ("Neuer Textbaustein", self.new_block),
            ("Speichern", self.save_block),
            ("Löschen", self.delete_block),
            ("Deaktivieren", self.deactivate_block),
            ("Auf Standard zurücksetzen", self.reset_defaults),
        ]:
            button = QPushButton(text)
            if text == "Speichern":
                button.setObjectName("primaryButton")
            button.clicked.connect(slot)
            actions.addWidget(button)
        actions.addStretch()
        close_button = QPushButton("Schliessen")
        close_button.clicked.connect(self.accept)
        actions.addWidget(close_button)
        layout.addLayout(actions)

    def refresh(self) -> None:
        blocks = self.template_service.text_blocks()
        self.table.setRowCount(len(blocks))
        for row, block in enumerate(blocks):
            for column, value in enumerate([block.name, block.category, "Ja" if block.active else "Nein", block.description]):
                self.table.setItem(row, column, readonly_item(value))
            self.table.item(row, 0).setData(Qt.ItemDataRole.UserRole, block.id)
        self.table.resizeColumnsToContents()
        if blocks and self.current_id is None:
            self.table.selectRow(0)

    def load_selected(self) -> None:
        if not self.table.selectedItems():
            return
        block_id = self.table.item(self.table.currentRow(), 0).data(Qt.ItemDataRole.UserRole)
        block = self.template_service.text_block(block_id)
        if not block:
            return
        self.current_id = block.id
        self.name_edit.setText(block.name)
        self.category_combo.setCurrentText(block.category)
        self.active_check.setChecked(block.active)
        self.description_edit.setText(block.description)
        self.content_edit.setPlainText(block.content)

    def new_block(self) -> None:
        self.current_id = f"text_{uuid4().hex[:10]}"
        self.name_edit.setText("Neuer Textbaustein")
        self.category_combo.setCurrentText("Allgemein")
        self.active_check.setChecked(True)
        self.description_edit.clear()
        self.content_edit.clear()
        self.name_edit.setFocus()

    def save_block(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            show_error(self, "Bitte geben Sie einen Namen für den Textbaustein ein.")
            return
        block = TextBlock(
            id=self.current_id or f"text_{uuid4().hex[:10]}",
            name=name,
            category=self.category_combo.currentText(),
            content=self.content_edit.toPlainText(),
            active=self.active_check.isChecked(),
            description=self.description_edit.text().strip(),
        )
        self.template_service.save_text_block(block)
        self.current_id = block.id
        show_info(self, "Textbaustein wurde gespeichert.")
        self.refresh()

    def delete_block(self) -> None:
        if not self.current_id:
            show_error(self, "Bitte wählen Sie zuerst einen Textbaustein aus.")
            return
        if not confirm(self, "Möchten Sie diesen Textbaustein wirklich löschen? Bestehende Dokumente bleiben unverändert."):
            return
        self.template_service.delete_text_block(self.current_id)
        self.current_id = None
        self.refresh()

    def deactivate_block(self) -> None:
        if not self.current_id:
            show_error(self, "Bitte wählen Sie zuerst einen Textbaustein aus.")
            return
        self.template_service.deactivate_text_block(self.current_id)
        self.refresh()

    def reset_defaults(self) -> None:
        if not confirm(self, "Standardtexte wirklich auf die Vorgaben zurücksetzen? Bestehende Dokumente bleiben unverändert."):
            return
        self.template_service.reset_text_blocks()
        self.current_id = None
        show_info(self, "Standardtexte wurden zurückgesetzt.")
        self.refresh()

    def insert_placeholder(self) -> None:
        self.content_edit.insertPlainText(self.placeholder_combo.currentText())


class PdfTemplateDialog(QDialog):
    def __init__(self, template_service: TemplateService, settings: dict[str, str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        apply_window_icon(self)
        self.template_service = template_service
        self.settings = settings
        self.templates = self.template_service.templates()
        self.section_tables: dict[str, QTableWidget] = {}
        self.layout_spins: dict[str, QDoubleSpinBox] = {}
        self.logo_fields: dict[str, QLineEdit | QCheckBox | QDoubleSpinBox | QComboBox] = {}
        self.visual_editor: VisualTemplateEditor | None = None
        self.invoice_visual_editor: VisualTemplateEditor | None = None
        self.offer_visual_editor: VisualTemplateEditor | None = None
        self.reminder_templates = {"reminder": load_reminder_template(self.template_service.settings_repository, self.templates["invoice"])}
        self.reminder_visual_editor: VisualTemplateEditor | None = None
        self.setWindowTitle("PDF-Vorlagen bearbeiten")
        self.setWindowFlags(self.windowFlags() | Qt.WindowType.WindowMaximizeButtonHint | Qt.WindowType.WindowMinimizeButtonHint)
        self.setSizeGripEnabled(True)
        self.resize(1100, 760)
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        info = QLabel(
            "Bearbeiten Sie Rechnung, Offerte und Mahnung direkt auf der A4-Seite. "
            "Standardtexte werden in den Textfeldern gepflegt und für neue Dokumente übernommen."
        )
        info.setObjectName("mutedLabel")
        info.setWordWrap(True)
        layout.addWidget(info)
        tabs = QTabWidget()
        self.tabs = tabs
        self.invoice_visual_editor = VisualTemplateEditor(self.templates, self.template_service, self, template_key="invoice")
        self.offer_visual_editor = VisualTemplateEditor(self.templates, self.template_service, self, template_key="offer")
        for editor in [self.invoice_visual_editor, self.offer_visual_editor]:
            editor.preview_requested.connect(self.create_preview)
            editor.save_requested.connect(self.save_templates)
        self.visual_editor = self.invoice_visual_editor
        tabs.addTab(self.invoice_visual_editor, "Rechnung")
        tabs.addTab(self.offer_visual_editor, "Offerte")
        self.reminder_visual_editor = VisualTemplateEditor(self.reminder_templates, self.template_service, self, template_key="reminder")
        self.reminder_visual_editor.preview_requested.connect(self.create_reminder_preview)
        self.reminder_visual_editor.save_requested.connect(self.save_reminder_template)
        tabs.addTab(self.reminder_visual_editor, "Mahnungen")
        layout.addWidget(tabs, 1)
        actions = QHBoxLayout()
        save_button = QPushButton("Vorlagen speichern")
        save_button.setObjectName("primaryButton")
        save_button.clicked.connect(self.save_all_templates)
        reset_button = QPushButton("Auf Standardlayout zurücksetzen")
        reset_button.clicked.connect(self.reset_layout)
        close_button = QPushButton("Schliessen")
        close_button.clicked.connect(self.accept)
        actions.addWidget(save_button)
        actions.addWidget(reset_button)
        actions.addStretch()
        actions.addWidget(close_button)
        layout.addLayout(actions)

    def _section_tab(self, key: str) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        table = QTableWidget(0, 8)
        table.setHorizontalHeaderLabels(["☰", "Bereich", "Anzeigen", "Textbaustein", "Abstand", "Schrift", "Ausrichtung", "Schutz"])
        self.section_tables[key] = table
        layout.addWidget(table, 1)
        buttons = QHBoxLayout()
        up = QPushButton("Nach oben")
        up.clicked.connect(lambda: self.move_section(key, -1))
        down = QPushButton("Nach unten")
        down.clicked.connect(lambda: self.move_section(key, 1))
        edit = QPushButton("Textbaustein bearbeiten")
        edit.clicked.connect(self.open_text_blocks)
        new = QPushButton("Neuen Textbaustein erstellen")
        new.clicked.connect(self.open_text_blocks)
        for button in [up, down, edit, new]:
            buttons.addWidget(button)
        buttons.addStretch()
        layout.addLayout(buttons)
        self._load_section_table(key)
        return widget

    def _visual_tab(self) -> QWidget:
        self.visual_editor = VisualTemplateEditor(self.templates, self.template_service, self, template_key="invoice")
        self.visual_editor.preview_requested.connect(self.create_preview)
        self.visual_editor.save_requested.connect(self.save_templates)
        return self.visual_editor

    def _layout_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        note = QLabel("Die Werte werden in Millimetern angegeben. Für freie PDF-Hintergrundvorlagen nutzen Sie den grafischen Editor.")
        note.setObjectName("mutedLabel")
        layout.addWidget(note)
        grid = QGridLayout()
        labels = [
            ("left_margin", "Linker Seitenrand"),
            ("right_margin", "Rechter Seitenrand"),
            ("top_margin", "Oberer Seitenrand"),
            ("bottom_margin", "Unterer Seitenrand"),
            ("recipient_x", "Adressblock horizontal"),
            ("recipient_y", "Adressblock vertikal"),
            ("title_x", "Titel horizontal"),
            ("title_y", "Titel vertikal"),
            ("reference_x", "Referenzblock horizontal"),
            ("reference_y", "Referenzblock vertikal"),
            ("table_y", "Tabellenbeginn"),
            ("footer_y", "Fusszeile"),
            ("section_spacing", "Abstand zwischen Abschnitten"),
        ]
        layout_values = self.templates["invoice"]["layout"]
        for index, (field, label) in enumerate(labels):
            spin = QDoubleSpinBox()
            spin.setRange(0, 300)
            spin.setDecimals(1)
            spin.setSuffix(" mm")
            spin.setValue(float(layout_values.get(field, 0)))
            self.layout_spins[field] = spin
            grid.addWidget(QLabel(label), index // 2, (index % 2) * 2)
            grid.addWidget(spin, index // 2, (index % 2) * 2 + 1)
        layout.addLayout(grid)
        layout.addStretch()
        return widget

    def _logo_tab(self) -> QWidget:
        widget = QWidget()
        layout = QFormLayout(widget)
        logo = self.templates["invoice"].get("logo", {})
        self.logo_visible = QCheckBox("Logo anzeigen")
        self.logo_visible.setChecked(bool(logo.get("logo_visible", False)))
        self.logo_path = QLineEdit(str(logo.get("logo_path", "")))
        logo_button = QPushButton("Logo auswählen")
        logo_button.clicked.connect(lambda: self.select_image(self.logo_path))
        logo_row = QHBoxLayout()
        logo_row.addWidget(self.logo_path)
        logo_row.addWidget(logo_button)
        self.logo_width = self._spin(logo.get("logo_width", 35))
        self.logo_height = self._spin(logo.get("logo_height", 20))
        self.logo_alignment = QComboBox()
        self.logo_alignment.addItems(["links", "zentriert", "rechts"])
        self.logo_alignment.setCurrentText(str(logo.get("logo_alignment", "links")))
        self.optional_visible = QCheckBox("Bild anzeigen")
        self.optional_visible.setChecked(bool(logo.get("optional_image_visible", False)))
        self.optional_path = QLineEdit(str(logo.get("optional_image_path", "")))
        optional_button = QPushButton("Bild/Icon hinzufügen")
        optional_button.clicked.connect(lambda: self.select_image(self.optional_path))
        remove_button = QPushButton("Bild entfernen")
        remove_button.clicked.connect(lambda: self.optional_path.clear())
        optional_row = QHBoxLayout()
        optional_row.addWidget(self.optional_path)
        optional_row.addWidget(optional_button)
        optional_row.addWidget(remove_button)
        self.optional_width = self._spin(logo.get("optional_image_width", 25))
        self.optional_height = self._spin(logo.get("optional_image_height", 18))
        self.optional_alignment = QComboBox()
        self.optional_alignment.addItems(["links", "zentriert", "rechts"])
        self.optional_alignment.setCurrentText(str(logo.get("optional_image_alignment", "rechts")))
        layout.addRow("Logo", self.logo_visible)
        layout.addRow("Logo-Datei", logo_row)
        layout.addRow("Breite", self.logo_width)
        layout.addRow("Höhe", self.logo_height)
        layout.addRow("Ausrichtung", self.logo_alignment)
        layout.addRow("Optionales Bild/Icon", self.optional_visible)
        layout.addRow("Bild-Datei", optional_row)
        layout.addRow("Bild Breite", self.optional_width)
        layout.addRow("Bild Höhe", self.optional_height)
        layout.addRow("Bild Ausrichtung", self.optional_alignment)
        return widget

    def _preview_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        info = QLabel("Erstellt eine temporäre Vorlage Vorschau mit Musterdaten. Es wird kein echtes Dokument gespeichert.")
        info.setObjectName("mutedLabel")
        layout.addWidget(info)
        invoice_button = QPushButton("Rechnung Vorschau erstellen")
        invoice_button.clicked.connect(lambda: self.create_preview(DOCUMENT_TYPE_INVOICE))
        offer_button = QPushButton("Offerte Vorschau erstellen")
        offer_button.clicked.connect(lambda: self.create_preview(DOCUMENT_TYPE_OFFER))
        layout.addWidget(invoice_button)
        layout.addWidget(offer_button)
        layout.addStretch()
        return widget

    def _spin(self, value) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(1, 200)
        spin.setDecimals(1)
        spin.setSuffix(" mm")
        spin.setValue(float(value or 1))
        return spin

    def _load_section_table(self, key: str) -> None:
        table = self.section_tables[key]
        blocks = self.template_service.text_blocks(include_inactive=False)
        sections = self.templates[key]["sections"]
        table.setRowCount(len(sections))
        for row, section in enumerate(sections):
            handle = readonly_item("☰" if section.get("movable") else "")
            handle.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            table.setItem(row, 0, handle)
            item = readonly_item(section["name"])
            item.setData(Qt.ItemDataRole.UserRole, section["id"])
            table.setItem(row, 1, item)
            visible = QTableWidgetItem("sichtbar")
            visible.setCheckState(Qt.CheckState.Checked if section.get("visible", True) else Qt.CheckState.Unchecked)
            if section.get("protected"):
                visible.setFlags(visible.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
            table.setItem(row, 2, visible)
            combo = QComboBox()
            combo.addItem("-", "")
            for block in blocks:
                combo.addItem(f"{block.category}: {block.name}", block.id)
            combo.setCurrentIndex(max(0, combo.findData(section.get("text_block_id", ""))))
            table.setCellWidget(row, 3, combo)
            spacing = QDoubleSpinBox()
            spacing.setRange(0, 30)
            spacing.setDecimals(1)
            spacing.setSuffix(" mm")
            spacing.setValue(float(section.get("spacing_after", 4)))
            table.setCellWidget(row, 4, spacing)
            font_size = QDoubleSpinBox()
            font_size.setRange(6, 16)
            font_size.setDecimals(1)
            font_size.setSuffix(" pt")
            font_size.setValue(float(section.get("font_size", 8.5)))
            table.setCellWidget(row, 5, font_size)
            alignment = QComboBox()
            alignment.addItems(["links", "zentriert", "rechts"])
            alignment.setCurrentText(str(section.get("alignment", "links")))
            table.setCellWidget(row, 6, alignment)
            table.setItem(row, 7, readonly_item("geschützt" if section.get("protected") else "beweglich" if section.get("movable") else "-"))
        table.resizeColumnsToContents()

    def move_section(self, key: str, direction: int) -> None:
        table = self.section_tables[key]
        row = table.currentRow()
        if row < 0:
            show_error(self, "Bitte wählen Sie zuerst einen Bereich aus.")
            return
        sections = self._sections_from_table(key)
        section = sections[row]
        if not section.get("movable"):
            show_error(self, "Diese Anordnung ist nicht möglich, weil wichtige Bereiche der Rechnung geschützt sind.")
            return
        target = row + direction
        if target < 0 or target >= len(sections):
            return
        if not sections[target].get("movable"):
            show_error(self, "Diese Anordnung ist nicht möglich, weil wichtige Bereiche der Rechnung geschützt sind.")
            return
        sections[row], sections[target] = sections[target], sections[row]
        self.templates[key]["sections"] = sections
        self._load_section_table(key)
        table.selectRow(target)

    def _sections_from_table(self, key: str) -> list[dict]:
        table = self.section_tables[key]
        source = {section["id"]: section for section in self.templates[key]["sections"]}
        sections = []
        for row in range(table.rowCount()):
            section_id = table.item(row, 1).data(Qt.ItemDataRole.UserRole)
            section = dict(source[section_id])
            section["visible"] = table.item(row, 2).checkState() == Qt.CheckState.Checked
            combo = table.cellWidget(row, 3)
            if isinstance(combo, QComboBox):
                section["text_block_id"] = combo.currentData() or ""
            spacing = table.cellWidget(row, 4)
            if isinstance(spacing, QDoubleSpinBox):
                section["spacing_after"] = spacing.value()
            font_size = table.cellWidget(row, 5)
            if isinstance(font_size, QDoubleSpinBox):
                section["font_size"] = font_size.value()
            alignment = table.cellWidget(row, 6)
            if isinstance(alignment, QComboBox):
                section["alignment"] = alignment.currentText()
            sections.append(section)
        return sections

    def save_templates(self) -> bool:
        return self._save_templates(show_message=True)

    def save_all_templates(self) -> bool:
        if self.tabs.currentWidget() is self.reminder_visual_editor:
            return self._save_reminder_template(show_message=True)
        return self._save_templates(show_message=True)

    def _save_templates(self, show_message: bool) -> bool:
        try:
            for editor in [self.invoice_visual_editor, self.offer_visual_editor]:
                if editor:
                    editor.apply_to_templates()
            for key in ["invoice", "offer"]:
                self._warn_missing_overlay_images(self.templates[key])
                valid, message = self.template_service.validate_template(self.templates[key])
                if not valid:
                    show_error(self, message)
                    return False
            self.template_service.save_templates(self.templates)
            for editor in [self.invoice_visual_editor, self.offer_visual_editor]:
                if editor:
                    editor.dirty = False
            if show_message:
                show_info(self, "PDF-Vorlage wurde gespeichert.")
            return True
        except Exception as exc:
            logging.exception("PDF-Vorlage konnte nicht gespeichert werden.")
            show_error(self, f"PDF-Vorlage konnte nicht gespeichert werden.\n\n{exc}")
            return False

    def save_reminder_template(self) -> bool:
        return self._save_reminder_template(show_message=True)

    def _save_reminder_template(self, show_message: bool) -> bool:
        try:
            self.reminder_visual_editor.apply_to_templates()
            save_reminder_template(self.template_service.settings_repository, self.reminder_templates["reminder"])
            self.reminder_visual_editor.dirty = False
            if show_message:
                show_info(self, "Mahnungsvorlage wurde gespeichert.")
            return True
        except ValueError as exc:
            show_error(self, str(exc))
            return False
        except Exception:
            logging.exception("Mahnungsvorlage konnte nicht gespeichert werden.")
            show_error(self, "Die Mahnungsvorlage konnte nicht gespeichert werden.")
            return False

    def create_reminder_preview(self, _document_type: str) -> None:
        from app.services.reminder_service import DEFAULT_TEXTS, ReminderDraft
        try:
            today = date.today()
            customer = Customer(company_name="Musterkunde AG", street="Beispielstrasse 1", postal_code="8000", city="Musterstadt")
            document = Document(id=1, type=DOCUMENT_TYPE_INVOICE, number="425.235", date=today, due_date=today, status="Offen", total_incl_vat=Decimal("3203.85"))
            stage = self.reminder_visual_editor.reminder_preview_stage_combo.currentIndex()
            text = self.template_service.settings_repository.get(f"reminder_text_{stage}", DEFAULT_TEXTS[stage])
            draft = ReminderDraft(1, stage, today, today + timedelta(days=14), document.total_incl_vat, text)
            settings = self.template_service.settings_repository.get_all()
            pdf = render_reminder_overlay(self.reminder_templates["reminder"], draft, document, customer, settings)
            path = Path(tempfile.gettempdir()) / f"be_mahnung_vorschau_{uuid4().hex}.pdf"
            path.write_bytes(pdf)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                raise OSError("Vorschau konnte nicht geöffnet werden.")
        except ValueError as exc:
            show_error(self, str(exc))
        except Exception:
            logging.exception("Mahnungsvorschau fehlgeschlagen.")
            show_error(self, "Die Vorschau konnte nicht erstellt werden.")

    def _warn_missing_overlay_images(self, template: dict) -> None:
        for item in template.get("items", []):
            if item.get("type") != "image" or not item.get("visible", True):
                continue
            path = str(item.get("image_path", ""))
            if path and not Path(path).exists():
                show_error(self, "Das gespeicherte Bild wurde nicht gefunden und wird übersprungen.")

    def _warn_missing_images(self, logo: dict) -> None:
        for visible_key, path_key in [("logo_visible", "logo_path"), ("optional_image_visible", "optional_image_path")]:
            path = logo.get(path_key, "")
            if logo.get(visible_key) and path and not Path(path).exists():
                show_error(self, "Das gespeicherte Bild wurde nicht gefunden und wird übersprungen.")

    def _layout_values(self) -> dict:
        return {key: spin.value() for key, spin in self.layout_spins.items()}

    def _logo_values(self) -> dict:
        return {
            "logo_path": self.logo_path.text().strip(),
            "logo_visible": self.logo_visible.isChecked(),
            "logo_width": self.logo_width.value(),
            "logo_height": self.logo_height.value(),
            "logo_alignment": self.logo_alignment.currentText(),
            "optional_image_path": self.optional_path.text().strip(),
            "optional_image_visible": self.optional_visible.isChecked(),
            "optional_image_width": self.optional_width.value(),
            "optional_image_height": self.optional_height.value(),
            "optional_image_alignment": self.optional_alignment.currentText(),
        }

    def reset_layout(self) -> None:
        if self.tabs.currentWidget() is self.reminder_visual_editor:
            self.reminder_visual_editor.reset_current_template()
            return
        if not confirm(self, "PDF-Vorlage wirklich auf das Standardlayout zurücksetzen?"):
            return
        self.templates = default_templates()
        self.template_service.save_templates(self.templates)
        show_info(self, "PDF-Vorlage wurde auf das Standardlayout zurückgesetzt.")
        self.accept()

    def select_image(self, target: QLineEdit) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, "Bild auswählen", "", "Bilder (*.png *.jpg *.jpeg)")
        if not filename:
            return
        if not Path(filename).exists():
            show_error(self, "Das ausgewählte Bild konnte nicht geladen werden.")
            return
        target.setText(filename)

    def open_text_blocks(self) -> None:
        for editor in [self.invoice_visual_editor, self.offer_visual_editor]:
            if editor:
                editor.apply_to_templates()
        dialog = TextBlocksDialog(self.template_service, self)
        dialog.exec()
        for key in ["invoice", "offer"]:
            self._load_section_table(key)
        for editor in [self.invoice_visual_editor, self.offer_visual_editor]:
            if editor:
                editor.refresh_standard_text_previews()

    def create_preview(self, document_type: str) -> None:
        try:
            if not self._save_templates(show_message=False):
                return
            customer = Customer(
                company_name="Musterkunde AG",
                street="Beispielstrasse 1",
                postal_code="8000",
                city="Musterstadt",
                customer_number="M-0001",
            )
            intro, payment_terms, closing = self.template_service.document_defaults(document_type)
            document = Document(
                type=document_type,
                number="Vorlage Vorschau",
                date=date.today(),
                due_date=date.today() + timedelta(days=15) if document_type == DOCUMENT_TYPE_INVOICE else None,
                customer_id=1,
                status="Entwurf",
                project="Musterprojekt",
                your_reference="Muster",
                intro_text=intro,
                payment_terms=payment_terms,
                closing_text=closing,
            )
            positions = [
                DocumentPosition(description="Montagearbeit", quantity=Decimal("2.5"), unit="Std.", unit_price=Decimal("72.00"), vat_rate=Decimal("8.1")),
                DocumentPosition(description="Material", quantity=Decimal("1"), unit="Stk.", unit_price=Decimal("120.00"), vat_rate=Decimal("8.1")),
                DocumentPosition(description="Auto", quantity=Decimal("30"), unit="km", unit_price=Decimal("0.80"), vat_rate=Decimal("8.1")),
            ]
            totals = CalculationService().calculate_document(positions, self.settings.get("rounding_mode", "0.05"))
            document.subtotal_excl_vat = totals.subtotal_excl_vat
            document.vat_total = totals.vat_total
            document.total_incl_vat = totals.total_incl_vat
            settings = dict(self.settings)
            settings.update(
                {
                    "text_blocks_json": self.template_service.settings_repository.get("text_blocks_json", ""),
                    "pdf_templates_json": self.template_service.settings_repository.get("pdf_templates_json", ""),
                }
            )
            path = Path(tempfile.gettempdir()) / f"be_rechungen_vorlage_vorschau_{document_type}.pdf"
            PdfService().create_pdf(PdfBundle(document, positions, customer, settings, totals.vat_groups), path)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        except Exception as exc:
            logging.exception("Vorlage Vorschau fehlgeschlagen.")
            show_error(self, f"Die Vorschau konnte nicht erstellt werden.\n\n{exc}")
