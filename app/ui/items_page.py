from __future__ import annotations

import logging
from decimal import Decimal

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from app.models.entities import CATEGORIES, UNITS, Item
from app.ui.table_utils import (
    apply_current_sort,
    configure_table,
    install_enter_to_open,
    install_table_context_menu,
    make_dropdown_button,
    resize_columns_to_contents_once,
    selected_row_id,
    select_row_by_id,
    set_row_id,
    set_sort_value,
)
from app.ui.widgets import AppContext, confirm, make_page_title, readonly_item, scrollable_panel, show_error
from app.utils.money import DecimalParseError, format_chf, parse_decimal
from app.utils.validators import validate_required


class ItemsPage(QWidget):
    status_message = Signal(str)
    data_changed = Signal()

    def __init__(self, context: AppContext) -> None:
        super().__init__()
        self.context = context
        self.current_item_id: int | None = None
        self._setup_ui()
        self.refresh()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 24)
        layout.addWidget(make_page_title("Artikel / Leistungen", "Standardpositionen für Arbeit, Material, Fahrt und Fremdkosten."))

        toolbar = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Suche nach Bezeichnung oder Kategorie")
        self.search_edit.textChanged.connect(self.refresh)
        toolbar.addWidget(self.search_edit, 1)
        new_button = QPushButton("Neu")
        new_button.clicked.connect(self.new_item)
        toolbar.addWidget(new_button)
        save_button = QPushButton("Speichern")
        save_button.setObjectName("primaryButton")
        save_button.clicked.connect(self.save_item)
        toolbar.addWidget(save_button)
        actions_button = make_dropdown_button(
            "Aktionen",
            [
                ("Leistung löschen", self.delete_item, "Ausgewählte Leistung sicher löschen."),
                ("Leistung deaktivieren", self.deactivate_item, "Leistung für neue Dokumente ausblenden."),
            ],
        )
        toolbar.addWidget(actions_button)
        layout.addLayout(toolbar)

        splitter = QSplitter()
        splitter.setChildrenCollapsible(False)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Bezeichnung", "Einheit", "Preis", "MwSt %", "Kategorie", "Aktiv"])
        configure_table(self.table, stretch_columns=(0,), resize_columns=(1, 2, 3, 4, 5), sortable=True)
        self.table.itemSelectionChanged.connect(self._load_selected_item)
        self.table.doubleClicked.connect(lambda *_: self.description_edit.setFocus())
        install_enter_to_open(self.table, lambda: self.description_edit.setFocus())
        install_table_context_menu(self.table, self._context_actions)
        self.table.setMinimumWidth(520)
        splitter.addWidget(self.table)

        detail = QWidget()
        detail.setMinimumWidth(340)
        form = QFormLayout(detail)
        self.description_edit = QLineEdit()
        self.unit_combo = QComboBox()
        self.unit_combo.addItems(UNITS)
        self.price_edit = QLineEdit()
        self.vat_edit = QLineEdit()
        self.vat_edit.setText("8.1")
        self.category_combo = QComboBox()
        self.category_combo.addItems(CATEGORIES)
        self.active_check = QCheckBox("Aktiv")
        self.active_check.setChecked(True)
        for label, widget in [
            ("Bezeichnung", self.description_edit),
            ("Einheit", self.unit_combo),
            ("Standardpreis", self.price_edit),
            ("MwSt-Satz", self.vat_edit),
            ("Kategorie", self.category_combo),
            ("Status", self.active_check),
        ]:
            form.addRow(label, widget)
        splitter.addWidget(scrollable_panel(detail, minimum_width=340))
        splitter.setSizes([760, 360])
        layout.addWidget(splitter, 1)

    def refresh(self) -> None:
        selected_id = self.current_item_id or selected_row_id(self.table)
        items = self.context.items.list(self.search_edit.text())
        self.table.setRowCount(len(items))
        for row, item in enumerate(items):
            values = [
                (item.description, item.description.casefold()),
                (item.unit, item.unit.casefold()),
                (format_chf(item.standard_price), float(item.standard_price)),
                (str(item.vat_rate), float(item.vat_rate)),
                (item.category, item.category.casefold()),
                ("Ja" if item.active else "Nein", 0 if item.active else 1),
            ]
            for column, (text, sort_value) in enumerate(values):
                table_item = readonly_item(text)
                set_sort_value(table_item, sort_value)
                self.table.setItem(row, column, table_item)
            set_row_id(self.table, row, item.id)
        resize_columns_to_contents_once(self.table)
        apply_current_sort(self.table)
        if not select_row_by_id(self.table, selected_id) and items:
            self.table.selectRow(0)
        elif not items:
            self.new_item()

    def new_item(self) -> None:
        self.current_item_id = None
        self.description_edit.clear()
        self.unit_combo.setCurrentText("Std.")
        self.price_edit.setText("0.00")
        self.vat_edit.setText("8.1")
        self.category_combo.setCurrentText("Arbeit")
        self.active_check.setChecked(True)
        self.description_edit.setFocus()

    def _load_selected_item(self) -> None:
        if not self.table.selectedItems():
            return
        item_id = selected_row_id(self.table)
        item = self.context.items.get(item_id)
        if not item:
            return
        self.current_item_id = item.id
        self.description_edit.setText(item.description)
        self.unit_combo.setCurrentText(item.unit)
        self.price_edit.setText(str(item.standard_price))
        self.vat_edit.setText(str(item.vat_rate))
        self.category_combo.setCurrentText(item.category)
        self.active_check.setChecked(item.active)

    def _context_actions(self):
        has_selection = selected_row_id(self.table) is not None
        return [
            ("Bearbeiten", self.description_edit.setFocus, has_selection),
            None,
            ("Leistung löschen", self.delete_item, has_selection),
            ("Leistung deaktivieren", self.deactivate_item, has_selection),
        ]

    def save_item(self) -> None:
        ok, message = validate_required(self.description_edit.text(), "Bezeichnung")
        if not ok:
            show_error(self, message)
            return
        try:
            price = parse_decimal(self.price_edit.text())
            vat_rate = parse_decimal(self.vat_edit.text())
        except DecimalParseError as exc:
            show_error(self, str(exc))
            return
        if price < Decimal("0"):
            show_error(self, "Der Standardpreis darf nicht negativ sein.")
            return
        item = Item(
            id=self.current_item_id,
            description=self.description_edit.text().strip(),
            unit=self.unit_combo.currentText(),
            standard_price=price,
            vat_rate=vat_rate,
            category=self.category_combo.currentText(),
            active=self.active_check.isChecked(),
        )
        try:
            self.current_item_id = self.context.items.save(item)
            self.status_message.emit("Artikel / Leistung gespeichert.")
            self.data_changed.emit()
            self.refresh()
        except Exception as exc:
            logging.exception("Artikel konnte nicht gespeichert werden.")
            show_error(self, f"Der Artikel konnte nicht gespeichert werden.\n\n{exc}")

    def delete_item(self) -> None:
        if not self.current_item_id:
            show_error(self, "Bitte wählen Sie zuerst einen Eintrag aus.")
            return
        try:
            item = self.context.items.get(self.current_item_id)
            if not item:
                show_error(self, "Diese Leistung wurde nicht gefunden.")
                return
            usage_count = self.context.items.usage_count(item)
            if usage_count > 0:
                if not confirm(
                    self,
                    "Diese Leistung wird bereits in Dokumenten verwendet. Möchten Sie sie deaktivieren? Bestehende Dokumente bleiben unverändert.",
                ):
                    return
                self.context.items.deactivate(self.current_item_id)
                self.status_message.emit("Leistung wurde deaktiviert. Bestehende Dokumente bleiben unverändert.")
            else:
                if not confirm(self, "Möchten Sie diese Leistung wirklich löschen?"):
                    return
                self.context.items.delete(self.current_item_id)
                self.status_message.emit("Leistung wurde gelöscht.")
            self.current_item_id = None
            self.data_changed.emit()
            self.refresh()
        except Exception as exc:
            logging.exception("Artikel konnte nicht gelöscht werden.")
            show_error(self, f"Der Artikel konnte nicht gelöscht werden.\n\n{exc}")

    def deactivate_item(self) -> None:
        if not self.current_item_id:
            show_error(self, "Bitte wählen Sie zuerst einen Eintrag aus.")
            return
        try:
            item = self.context.items.get(self.current_item_id)
            if not item:
                show_error(self, "Diese Leistung wurde nicht gefunden.")
                return
            if not item.active:
                show_error(self, "Diese Leistung ist bereits deaktiviert.")
                return
            usage_count = self.context.items.usage_count(item)
            message = (
                "Diese Leistung wird bereits in Dokumenten verwendet. Möchten Sie sie deaktivieren? Bestehende Dokumente bleiben unverändert."
                if usage_count > 0
                else "Möchten Sie diese Leistung deaktivieren? Sie erscheint danach nicht mehr in der Artikelauswahl."
            )
            if not confirm(self, message):
                return
            self.context.items.deactivate(self.current_item_id)
            self.status_message.emit("Leistung wurde deaktiviert.")
            self.data_changed.emit()
            self.refresh()
        except Exception as exc:
            logging.exception("Artikel konnte nicht deaktiviert werden.")
            show_error(self, f"Die Leistung konnte nicht deaktiviert werden.\n\n{exc}")
