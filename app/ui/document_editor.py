from __future__ import annotations

import logging
import weakref
from copy import deepcopy
from datetime import date
from decimal import Decimal

from PySide6.QtCore import QDate, QEvent, QMimeData, QModelIndex, QPersistentModelIndex, QRect, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QAction, QDrag, QKeySequence
from PySide6.QtWidgets import (
    QComboBox,
    QAbstractItemDelegate,
    QAbstractItemView,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QPlainTextEdit,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.models.entities import (
    DOCUMENT_TYPE_INVOICE,
    DOCUMENT_TYPE_OFFER,
    INVOICE_STATUSES,
    OFFER_STATUSES,
    UNITS,
    Document,
    DocumentPosition,
    Item,
)
from app.services.document_service import DocumentValidationError
from app.ui.icons import apply_window_icon
from app.ui.pdf_actions import ask_pdf_output_path, preview_pdf_bundle, print_pdf_bundle, show_pdf_saved_actions
from app.ui.table_utils import make_dropdown_button
from app.ui.widgets import (
    AppContext,
    PdfExportThread,
    color_invalid,
    confirm,
    money_item,
    parse_table_decimal,
    readonly_item,
    show_error,
    show_info,
)
from app.utils.money import DecimalParseError, format_chf, format_decimal, parse_decimal


HANDLE_COLUMN = 0
POSITION_COLUMN = 1
DESCRIPTION_COLUMN = 2
QUANTITY_COLUMN = 3
UNIT_COLUMN = 4
UNIT_PRICE_COLUMN = 5
DISCOUNT_COLUMN = 6
VAT_COLUMN = 7
LINE_TOTAL_COLUMN = 8
NOTES_COLUMN = 9
POSITION_ID_ROLE = Qt.ItemDataRole.UserRole + 1
DOCUMENT_ID_ROLE = Qt.ItemDataRole.UserRole + 2
POSITION_TYPE_ROLE = Qt.ItemDataRole.UserRole + 3


class PositionDelegate(QStyledItemDelegate):
    editor_created = Signal(object, object)

    def createEditor(self, parent, option, index):
        editor = super().createEditor(parent, option, index)
        if editor is not None:
            self.editor_created.emit(editor, index)
        return editor


class MultilinePositionDelegate(PositionDelegate):
    """Edit position text without changing the underlying table model."""

    def createEditor(self, parent, option, index):
        editor = QPlainTextEdit(parent)
        editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        editor.setTabChangesFocus(True)
        editor.setToolTip("Enter: neue Zeile. Strg+Enter: Eingabe übernehmen.")
        self.editor_created.emit(editor, index)
        return editor

    def setEditorData(self, editor, index) -> None:
        editor.setPlainText(str(index.data(Qt.ItemDataRole.EditRole) or ""))

    def setModelData(self, editor, model, index) -> None:
        model.setData(index, editor.toPlainText().strip("\r\n"), Qt.ItemDataRole.EditRole)

    def updateEditorGeometry(self, editor, option, index) -> None:
        rect = option.rect
        viewport = editor.parentWidget()
        if viewport:
            width = min(max(rect.width(), 260), viewport.width())
            height = min(max(rect.height(), 110), viewport.height())
            x = max(0, min(rect.x(), viewport.width() - width))
            y = max(0, min(rect.y(), viewport.height() - height))
            rect = QRect(x, y, width, height)
        editor.setGeometry(rect)

    def eventFilter(self, editor, event) -> bool:
        if isinstance(editor, QPlainTextEdit) and event.type() == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                    self.commitData.emit(editor)
                    self.closeEditor.emit(editor)
                    return True
                return False
        return super().eventFilter(editor, event)


class PositionTableWidget(QTableWidget):
    row_move_requested = Signal(int, int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._drag_start_row: int | None = None
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setDragDropMode(QTableWidget.DragDropMode.DropOnly)
        self.setToolTip(
            "Positionen können per Drag & Drop sortiert werden. Alternativ können Sie die Schaltflächen "
            "„Nach oben“ und „Nach unten“ verwenden."
        )

    def mousePressEvent(self, event) -> None:
        index = self.indexAt(event.position().toPoint())
        self._drag_start_row = index.row() if index.isValid() and index.column() == HANDLE_COLUMN else None
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_start_row is None or not (event.buttons() & Qt.MouseButton.LeftButton):
            super().mouseMoveEvent(event)
            return
        mime = QMimeData()
        mime.setData("application/x-be-rechungen-position-row", str(self._drag_start_row).encode("ascii"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.exec(Qt.DropAction.MoveAction)
        self._drag_start_row = None

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasFormat("application/x-be-rechungen-position-row"):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasFormat("application/x-be-rechungen-position-row"):
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:
        if not event.mimeData().hasFormat("application/x-be-rechungen-position-row"):
            super().dropEvent(event)
            return
        try:
            source_row = int(bytes(event.mimeData().data("application/x-be-rechungen-position-row")).decode("ascii"))
        except ValueError:
            event.ignore()
            return
        index = self.indexAt(event.position().toPoint())
        target_row = index.row() if index.isValid() else self.rowCount()
        if self.dropIndicatorPosition() == QTableWidget.DropIndicatorPosition.BelowItem:
            target_row += 1
        elif self.dropIndicatorPosition() == QTableWidget.DropIndicatorPosition.OnViewport:
            target_row = self.rowCount()
        self.row_move_requested.emit(source_row, target_row)
        event.acceptProposedAction()


class ArticleSelectionDialog(QDialog):
    def __init__(self, context: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        apply_window_icon(self)
        self.setWindowFlags(
            self.windowFlags()
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setSizeGripEnabled(True)
        self.context = context
        self.selected_items: list[Item] = []
        self.setWindowTitle("Artikel / Leistungen auswählen")
        self.resize(720, 420)
        self.setMinimumSize(620, 360)
        layout = QVBoxLayout(self)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Suche nach Bezeichnung oder Kategorie")
        self.search_edit.textChanged.connect(self.refresh)
        layout.addWidget(self.search_edit)
        hint = QLabel("Mehrere Leistungen können mit Strg oder Umschalt ausgewählt werden.")
        hint.setObjectName("mutedLabel")
        layout.addWidget(hint)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Bezeichnung", "Einheit", "Preis", "MwSt %", "Kategorie"])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.table.doubleClicked.connect(self.accept_selected)
        layout.addWidget(self.table, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Übernehmen")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Abbrechen")
        buttons.accepted.connect(self.accept_selected)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.refresh()

    def refresh(self) -> None:
        items = self.context.items.list(self.search_edit.text(), active_only=True)
        self.table.setRowCount(len(items))
        for row, item in enumerate(items):
            values = [item.description, item.unit, format_chf(item.standard_price), str(item.vat_rate), item.category]
            for column, value in enumerate(values):
                self.table.setItem(row, column, readonly_item(value))
            self.table.item(row, 0).setData(Qt.ItemDataRole.UserRole, item.id)
        self.table.resizeColumnsToContents()
        if items:
            self.table.selectRow(0)

    def accept_selected(self) -> None:
        if not self.table.selectedItems():
            return
        self.selected_items = []
        for row in sorted({index.row() for index in self.table.selectedIndexes()}):
            item_id = self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
            item = self.context.items.get(item_id)
            if item:
                self.selected_items.append(item)
        if self.selected_items:
            self.accept()


class DocumentEditorDialog(QDialog):
    saved = Signal()

    def __init__(
        self,
        context: AppContext,
        document_id: int | None = None,
        document_type: str = DOCUMENT_TYPE_INVOICE,
        document: Document | None = None,
        positions: list[DocumentPosition] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        apply_window_icon(self)
        self.setWindowFlags(
            self.windowFlags()
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setSizeGripEnabled(True)
        self.context = context
        self.pdf_thread: PdfExportThread | None = None
        self._clean_snapshot = None
        self._suspend_change_tracking = False
        self._active_editor_ref = None
        self._active_editor_token = None
        self._active_editor_index = QPersistentModelIndex()
        self._closing_approved = False
        self._prefilled_unsaved = not document_id and (document is not None or bool(positions))
        if document_id:
            loaded_document = self.context.documents.get(document_id)
            if not loaded_document:
                raise ValueError("Dokument wurde nicht gefunden.")
            self.document = loaded_document
            self.positions = self.context.documents.get_positions(document_id)
        else:
            self.document = document or self.context.document_service.new_document(document_type)
            self.positions = positions or []
        self.setWindowTitle(f"{self.document.german_type} bearbeiten")
        self.resize(1180, 820)
        self.setMinimumSize(980, 680)
        self._setup_ui()
        self._setup_shortcuts()
        self._load_document()
        self.recalculate()
        self._clean_snapshot = self._editor_snapshot()
        self._connect_change_tracking()
        self._update_save_state()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 16)
        header = QHBoxLayout()
        title = QLabel(f"{self.document.german_type} {self.document.number}")
        title.setObjectName("dialogTitle")
        header.addWidget(title)
        header.addStretch()
        self.save_state_label = QLabel()
        self.save_state_label.setObjectName("mutedLabel")
        self.save_state_label.setAccessibleName("Speicherstatus")
        header.addWidget(self.save_state_label)
        self.status_label = QLabel("Bereit")
        self.status_label.setObjectName("mutedLabel")
        header.addWidget(self.status_label)
        layout.addLayout(header)

        form_grid = QGridLayout()
        left_form = QFormLayout()
        self.type_label = QLabel(self.document.german_type)
        self.number_edit = QLineEdit()
        self.date_edit = QDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.due_date_edit = QDateEdit()
        self.due_date_edit.setCalendarPopup(True)
        self.customer_combo = QComboBox()
        self.customer_combo.setToolTip("Kundenauswahl; die Kundennummer dient der eindeutigen Zuordnung des Kunden.")
        self.customer_combo.currentIndexChanged.connect(self._update_customer_preview)
        self.customer_preview = QPlainTextEdit()
        self.customer_preview.setToolTip("Kundenadresse für das PDF und den Druck.")
        self.customer_preview.setReadOnly(True)
        self.customer_preview.setMaximumHeight(86)
        for label, widget in [
            ("Dokumenttyp", self.type_label),
            ("Dokumentnummer", self.number_edit),
            ("Datum", self.date_edit),
            ("Fälligkeitsdatum", self.due_date_edit),
            ("Kunde", self.customer_combo),
            ("Kundenadresse", self.customer_preview),
        ]:
            left_form.addRow(label, widget)
        form_grid.addLayout(left_form, 0, 0)

        right_form = QFormLayout()
        self.your_reference_edit = QLineEdit()
        self.your_reference_edit.setToolTip("Referenzangabe des Kunden, z.B. Kontaktperson, Bestellnummer oder Projektname.")
        self.our_reference_edit = QLineEdit()
        self.our_reference_edit.setToolTip("Interne Referenz Ihrer Firma, z.B. Sachbearbeiter, Mitarbeiter oder interne Projektnummer.")
        self.project_edit = QLineEdit()
        self.project_edit.setToolTip("Baustelle, Objekt, Auftrag oder kurzer Projektname.")
        self.intro_edit = QPlainTextEdit()
        self.intro_edit.setMaximumHeight(70)
        self.closing_payment_edit = QPlainTextEdit()
        self.closing_payment_edit.setToolTip("Kombinierter Text für Zahlungsfrist, Hinweise und freundlichen Abschluss.")
        self.closing_payment_edit.setMaximumHeight(96)
        self.status_combo = QComboBox()
        right_form.addRow("Status", self.status_combo)
        right_form.addRow("Ihre Referenz", self.your_reference_edit)
        right_form.addRow("Unsere Referenz", self.our_reference_edit)
        right_form.addRow("Projekt / Baustelle / Objekt", self.project_edit)
        right_form.addRow("Einleitungstext", self.intro_edit)
        right_form.addRow("Schlusstext / Zahlungskonditionen", self.closing_payment_edit)
        form_grid.addLayout(right_form, 0, 1)
        form_grid.setColumnStretch(0, 1)
        form_grid.setColumnStretch(1, 1)
        layout.addLayout(form_grid)

        toolbar = QHBoxLayout()
        actions = [
            ("Leere Position", self.add_empty_row),
            ("Abschnitt einfügen", self.add_heading_row),
            ("Aus Artikeln", self.add_article_row),
            ("Duplizieren", self.duplicate_row),
            ("Position löschen", self.delete_row),
            ("Nach oben", self.move_row_up),
            ("Nach unten", self.move_row_down),
        ]
        for label, slot in actions:
            button = QPushButton(label)
            if label == "Abschnitt einfügen":
                button.setToolTip("Fügt nach der ausgewählten Zeile eine Überschrift ein. Sie erscheint im PDF und beeinflusst weder Preise noch Totale. Ohne Auswahl wird sie am Ende eingefügt.")
            button.clicked.connect(slot)
            toolbar.addWidget(button)
        toolbar.addStretch()
        layout.addLayout(toolbar)

        self.table = PositionTableWidget()
        self.table.setColumnCount(10)
        self.table.setHorizontalHeaderLabels(
            [
                "",
                "Pos.",
                "Bezeichnung",
                "Menge",
                "Einheit",
                "Einzelpreis CHF",
                "Rabatt %",
                "MwSt %",
                "Total exkl. MwSt",
                "Bemerkung",
            ]
        )
        self._set_table_tooltips()
        self.table.row_move_requested.connect(self.reorder_row)
        self.position_delegate = PositionDelegate(self.table)
        self.position_delegate.editor_created.connect(self._position_editor_created)
        self.table.setItemDelegate(self.position_delegate)
        self.position_delegate.closeEditor.connect(self._position_editor_closed)
        self.multiline_delegate = MultilinePositionDelegate(self.table)
        self.multiline_delegate.editor_created.connect(self._position_editor_created)
        self.table.setItemDelegateForColumn(DESCRIPTION_COLUMN, self.multiline_delegate)
        self.table.setItemDelegateForColumn(NOTES_COLUMN, self.multiline_delegate)
        self.multiline_delegate.closeEditor.connect(self._position_editor_closed)
        self.table.setWordWrap(True)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.cellChanged.connect(self.recalculate)
        self.table.cellChanged.connect(self._position_text_changed)
        self.table.setColumnWidth(HANDLE_COLUMN, 34)
        self.table.horizontalHeader().setMinimumSectionSize(28)
        layout.addWidget(self.table, 1)

        totals = QHBoxLayout()
        totals.addStretch()
        self.subtotal_label = QLabel("Total exkl. MwSt: CHF 0.00")
        self.vat_label = QLabel("MwSt: CHF 0.00")
        self.total_label = QLabel("Total inkl. MwSt: CHF 0.00")
        self.total_label.setObjectName("totalLabel")
        for label in [self.subtotal_label, self.vat_label, self.total_label]:
            totals.addWidget(label)
        layout.addLayout(totals)

        footer = QHBoxLayout()
        self.save_button = QPushButton("Entwurf speichern")
        self.save_button.setObjectName("primaryButton")
        self.save_button.clicked.connect(self.save)
        reload_texts_button = QPushButton("Standardtexte neu laden")
        reload_texts_button.clicked.connect(self.reload_standard_texts)
        self.pdf_button = QPushButton("PDF exportieren")
        self.pdf_button.setToolTip("Speichert das Dokument vor der Auswahl des PDF-Speicherorts.")
        self.pdf_button.clicked.connect(self.export_pdf)
        self.print_button = make_dropdown_button(
            "Drucken",
            [
                ("Druckvorschau", self.preview_print, "Dokument vor dem Drucken anzeigen."),
                ("Drucken", self.print_document, "Dokument über den Druckdialog drucken."),
            ],
        )
        self.print_button.setToolTip("Speichert das Dokument vor Druckvorschau oder Drucken.")
        self.preview_button = self.print_button
        close_button = QPushButton("Schliessen")
        close_button.clicked.connect(self.reject)
        footer.addStretch()
        footer.addWidget(self.save_button)
        footer.addWidget(reload_texts_button)
        if self.document.type == DOCUMENT_TYPE_INVOICE and self.document.id:
            history_button = QPushButton("Mahnhistorie")
            history_button.clicked.connect(self.open_reminder_history)
            footer.addWidget(history_button)
        footer.addWidget(self.pdf_button)
        footer.addWidget(self.print_button)
        footer.addWidget(close_button)
        layout.addLayout(footer)

    def open_reminder_history(self) -> None:
        from app.ui.reminders_page import ReminderHistoryDialog
        if self.document.id:
            ReminderHistoryDialog(self.context, self.document.id, self).exec()

    def _set_table_tooltips(self) -> None:
        tooltips = {
            HANDLE_COLUMN: "Zum Verschieben ziehen",
            DESCRIPTION_COLUMN: "Mehrzeilig bearbeiten: Enter für einen Zeilenumbruch, Strg+Enter zum Übernehmen.",
            NOTES_COLUMN: "Interne Bemerkung; erscheint nicht im PDF. Enter für einen Zeilenumbruch, Strg+Enter zum Übernehmen.",
            QUANTITY_COLUMN: "Anzahl, Stunden, Kilometer oder Materialmenge.",
            UNIT_COLUMN: "Einheit der Position, z.B. Std., Stk., km, m² oder Pauschal.",
            UNIT_PRICE_COLUMN: "Preis pro Einheit exklusive MwSt.",
            DISCOUNT_COLUMN: "Prozentualer Rabatt auf diese einzelne Position.",
            VAT_COLUMN: "Mehrwertsteuersatz für diese Position.",
        }
        for column, tooltip in tooltips.items():
            item = self.table.horizontalHeaderItem(column)
            if item:
                item.setToolTip(tooltip)

    def _setup_shortcuts(self) -> None:
        save_action = QAction("Speichern", self)
        save_action.setShortcut(QKeySequence("Ctrl+S"))
        save_action.triggered.connect(self.save)
        self.addAction(save_action)

        pdf_action = QAction("PDF exportieren", self)
        pdf_action.setShortcut(QKeySequence("Ctrl+P"))
        pdf_action.triggered.connect(self.export_pdf)
        self.addAction(pdf_action)

        add_row_action = QAction("Neue Position", self)
        add_row_action.setShortcut(QKeySequence("Ctrl+N"))
        add_row_action.triggered.connect(self.add_empty_row)
        self.addAction(add_row_action)

    def _load_document(self) -> None:
        self.number_edit.setText(self.document.number)
        self.date_edit.setDate(self._qdate(self.document.date))
        self.due_date_edit.setEnabled(self.document.type == DOCUMENT_TYPE_INVOICE)
        self.due_date_edit.setDate(self._qdate(self.document.due_date or self.document.date))
        self.status_combo.addItems(INVOICE_STATUSES if self.document.type == DOCUMENT_TYPE_INVOICE else OFFER_STATUSES)
        self.status_combo.setCurrentText(self.document.status)
        self.your_reference_edit.setText(self.document.your_reference)
        self.our_reference_edit.setText(self.document.our_reference)
        self.project_edit.setText(self.document.project)
        self.intro_edit.setPlainText(self.document.intro_text)
        self.closing_payment_edit.setPlainText(self._combined_closing_payment_text())
        self._load_customers()
        for position in self.positions:
            self._append_position(position)
        if not self.positions:
            self.add_empty_row()

    def _load_customers(self) -> None:
        blocker = QSignalBlocker(self.customer_combo)
        self.customer_combo.clear()
        self.customer_combo.addItem("Kunde auswählen", None)
        selected_index = 0
        for index, customer in enumerate(self.context.customers.list(), start=1):
            name = " ".join(customer.display_name.splitlines())
            label = f"{customer.customer_number} - {name}" if customer.customer_number else name
            self.customer_combo.addItem(label, customer.id)
            if customer.id == self.document.customer_id:
                selected_index = index
        self.customer_combo.setCurrentIndex(selected_index)
        del blocker
        self._update_customer_preview()

    def _connect_change_tracking(self) -> None:
        for edit in (self.number_edit, self.your_reference_edit, self.our_reference_edit, self.project_edit):
            edit.textChanged.connect(self._update_save_state)
        for edit in (self.intro_edit, self.closing_payment_edit):
            edit.textChanged.connect(self._update_save_state)
        for edit in (self.date_edit, self.due_date_edit):
            edit.dateChanged.connect(self._update_save_state)
        for combo in (self.customer_combo, self.status_combo):
            combo.currentIndexChanged.connect(self._update_save_state)
        self.table.cellChanged.connect(self._update_save_state)
        self.table.model().rowsInserted.connect(self._update_save_state)
        self.table.model().rowsRemoved.connect(self._update_save_state)

    def _position_editor_created(self, editor, index) -> None:
        self._active_editor_ref = weakref.ref(editor)
        self._active_editor_token = id(editor)
        self._active_editor_index = QPersistentModelIndex(index)
        if isinstance(editor, (QLineEdit, QPlainTextEdit)):
            editor.textChanged.connect(self._update_save_state)

    def _position_editor_closed(self, editor, *args) -> None:
        if self._active_editor_token != id(editor):
            return
        self._active_editor_ref = None
        self._active_editor_token = None
        self._active_editor_index = QPersistentModelIndex()
        try:
            self._update_save_state()
        except RuntimeError:
            pass

    def _active_position_editor(self):
        if self._active_editor_ref is None or not self._active_editor_index.isValid():
            return None
        editor = self._active_editor_ref()
        try:
            if editor is not None and editor.isVisible() and self.table.state() == QAbstractItemView.State.EditingState:
                return editor
        except RuntimeError:
            pass
        return None

    def _commit_active_position_editor(self) -> None:
        editor = self._active_position_editor()
        if editor is None:
            return
        index = QModelIndex(self._active_editor_index)
        delegate = self.table.itemDelegateForIndex(index)
        delegate.commitData.emit(editor)
        delegate.closeEditor.emit(editor, QAbstractItemDelegate.EndEditHint.NoHint)

    def _editor_snapshot(self) -> tuple:
        columns = (DESCRIPTION_COLUMN, QUANTITY_COLUMN, UNIT_COLUMN, UNIT_PRICE_COLUMN, DISCOUNT_COLUMN, VAT_COLUMN, NOTES_COLUMN)
        editor = self._active_position_editor()
        editing_row = self._active_editor_index.row() if editor is not None else -1
        editing_column = self._active_editor_index.column() if editor is not None else -1
        rows = []
        for row in range(self.table.rowCount()):
            handle = self.table.item(row, HANDLE_COLUMN)
            values = []
            for column in columns:
                value = self._text(row, column)
                if row == editing_row and column == editing_column:
                    if isinstance(editor, QPlainTextEdit):
                        value = editor.toPlainText()
                    elif isinstance(editor, QLineEdit):
                        value = editor.text()
                values.append(value)
            rows.append((handle.data(POSITION_ID_ROLE) if handle else None,
                         handle.data(POSITION_TYPE_ROLE) if handle else None, tuple(values)))
        return (
            self.number_edit.text(), self.date_edit.date().toString(Qt.DateFormat.ISODate),
            self.due_date_edit.date().toString(Qt.DateFormat.ISODate) if self.document.type == DOCUMENT_TYPE_INVOICE else None,
            self.customer_combo.currentData(), self.status_combo.currentText(),
            self.your_reference_edit.text(), self.our_reference_edit.text(), self.project_edit.text(),
            self.intro_edit.toPlainText(), self.closing_payment_edit.toPlainText(), tuple(rows),
        )

    def _has_unsaved_changes(self) -> bool:
        return self._prefilled_unsaved or (self._clean_snapshot is not None and self._editor_snapshot() != self._clean_snapshot)

    def _update_save_state(self, *args) -> None:
        if self._clean_snapshot is None or self._suspend_change_tracking:
            return
        if self._has_unsaved_changes():
            self.save_state_label.setText("Ungespeicherte Änderungen")
        elif self.document.id is None:
            self.save_state_label.setText("Neuer Entwurf")
        else:
            self.save_state_label.setText("Gespeichert")

    def _mark_saved(self) -> None:
        self._prefilled_unsaved = False
        self._clean_snapshot = self._editor_snapshot()
        self._update_save_state()

    def _update_customer_preview(self) -> None:
        customer = self.context.customers.get(self.customer_combo.currentData())
        self.customer_preview.setPlainText(customer.address_block if customer else "")

    def add_empty_row(self) -> None:
        position = DocumentPosition(position_index=self.table.rowCount() + 1)
        self._append_position(position)
        self.recalculate()

    def add_heading_row(self) -> None:
        positions = self._collect_positions(strict=False)
        selected_rows = self._selected_rows()
        row = self.table.currentRow()
        insert_at = (row if row in selected_rows else selected_rows[-1]) + 1 if selected_rows else len(positions)
        positions.insert(insert_at, DocumentPosition(position_type="heading", quantity=Decimal("0")))
        self._replace_positions(positions)
        self.table.setCurrentCell(insert_at, DESCRIPTION_COLUMN)
        self.table.editItem(self.table.item(insert_at, DESCRIPTION_COLUMN))

    def add_article_row(self) -> None:
        dialog = ArticleSelectionDialog(self.context, self)
        if dialog.exec() != QDialog.DialogCode.Accepted or not dialog.selected_items:
            return
        for item in dialog.selected_items:
            position = DocumentPosition(
                position_index=self.table.rowCount() + 1,
                description=item.description,
                quantity=Decimal("1"),
                unit=item.unit,
                unit_price=item.standard_price,
                vat_rate=item.vat_rate,
            )
            self._append_position(position)
        self.recalculate()

    def duplicate_row(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            show_error(self, "Bitte wählen Sie zuerst eine Position aus.")
            return
        positions = self._collect_positions(strict=False)
        copied = deepcopy(positions[row])
        copied.id = None
        positions.insert(row + 1, copied)
        self._replace_positions(positions)

    def delete_row(self) -> None:
        rows = self._selected_rows()
        if not rows:
            show_error(self, "Bitte wählen Sie zuerst eine Position aus.")
            return
        message = (
            "Möchten Sie die ausgewählten Positionen wirklich löschen?"
            if len(rows) > 1
            else "Möchten Sie die ausgewählte Position wirklich löschen?"
        )
        if not confirm(self, message):
            return
        positions = self._collect_positions(strict=False)
        for row in sorted(rows, reverse=True):
            if 0 <= row < len(positions):
                del positions[row]
        self._replace_positions(positions)

    def move_row_up(self) -> None:
        self._move_current_row(-1)

    def move_row_down(self) -> None:
        self._move_current_row(1)

    def _move_current_row(self, direction: int) -> None:
        row = self.table.currentRow()
        target = row + direction
        if row < 0:
            show_error(self, "Bitte wählen Sie zuerst eine Position aus.")
            return
        if target < 0 or target >= self.table.rowCount():
            return
        insertion_row = target if direction < 0 else target + 1
        self.reorder_row(row, insertion_row)

    def reorder_row(self, source_row: int, target_row: int) -> None:
        positions = self._collect_positions(strict=False)
        if source_row < 0 or source_row >= len(positions):
            return
        target_row = max(0, min(target_row, len(positions)))
        if target_row > source_row:
            target_row -= 1
        if target_row == source_row:
            return
        moved = positions.pop(source_row)
        positions.insert(target_row, moved)
        self._replace_positions(positions)
        self.table.selectRow(target_row)

    def _selected_rows(self) -> list[int]:
        return sorted({index.row() for index in self.table.selectedIndexes()})

    def _append_position(self, position: DocumentPosition) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        self._set_row(row, position)

    def _replace_positions(self, positions: list[DocumentPosition]) -> None:
        previous_tracking = self._suspend_change_tracking
        self._suspend_change_tracking = True
        blocker = QSignalBlocker(self.table)
        try:
            self.table.setRowCount(0)
            for index, position in enumerate(positions, start=1):
                position.position_index = index
                self._append_position(position)
        finally:
            del blocker
            self._suspend_change_tracking = previous_tracking
        self.recalculate()

    def _set_row(self, row: int, position: DocumentPosition) -> None:
        blocker = QSignalBlocker(self.table)
        is_heading = position.position_type == "heading"
        values = [
            "☰",
            "Abschnitt" if is_heading else str(row + 1),
            position.description,
            "" if is_heading else format_decimal(position.quantity, 2).rstrip("0").rstrip("."),
            "" if is_heading else position.unit,
            "" if is_heading else format_decimal(position.unit_price, 2),
            "" if is_heading else format_decimal(position.discount_percent, 2).rstrip("0").rstrip("."),
            "" if is_heading else format_decimal(position.vat_rate, 2).rstrip("0").rstrip("."),
            "" if is_heading else format_chf(position.line_total_excl_vat),
            position.notes,
        ]
        for column, value in enumerate(values):
            item = QTableWidgetItem(value)
            if column == HANDLE_COLUMN:
                item.setToolTip("Zum Verschieben ziehen")
                item.setData(POSITION_ID_ROLE, position.id)
                item.setData(DOCUMENT_ID_ROLE, position.document_id)
                item.setData(POSITION_TYPE_ROLE, position.position_type)
                item.setFlags((item.flags() & ~Qt.ItemFlag.ItemIsEditable) | Qt.ItemFlag.ItemIsDragEnabled)
            if column in [HANDLE_COLUMN, POSITION_COLUMN, LINE_TOTAL_COLUMN]:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            if is_heading and column in (QUANTITY_COLUMN, UNIT_COLUMN, UNIT_PRICE_COLUMN, DISCOUNT_COLUMN, VAT_COLUMN, LINE_TOTAL_COLUMN):
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                item.setToolTip("Abschnittsüberschriften werden nicht berechnet.")
                item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, "Abschnittsüberschriften werden nicht berechnet.")
            if is_heading and column in (POSITION_COLUMN, DESCRIPTION_COLUMN):
                font = item.font()
                font.setBold(True)
                item.setFont(font)
            if column == HANDLE_COLUMN:
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            elif column in [POSITION_COLUMN, QUANTITY_COLUMN, UNIT_PRICE_COLUMN, DISCOUNT_COLUMN, VAT_COLUMN, LINE_TOTAL_COLUMN]:
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(row, column, item)
        del blocker
        self.table.resizeColumnsToContents()
        self.table.setColumnWidth(HANDLE_COLUMN, 34)
        self.table.setColumnWidth(DESCRIPTION_COLUMN, max(330, min(self.table.columnWidth(DESCRIPTION_COLUMN), 500)))
        self.table.setColumnWidth(NOTES_COLUMN, min(max(self.table.columnWidth(NOTES_COLUMN), 160), 260))
        self._resize_position_row(row)

    def _position_text_changed(self, row: int, column: int) -> None:
        if column in (DESCRIPTION_COLUMN, NOTES_COLUMN):
            self._resize_position_row(row)

    def _resize_position_row(self, row: int) -> None:
        if row < 0 or row >= self.table.rowCount():
            return
        blocker = QSignalBlocker(self.table)
        for column in (DESCRIPTION_COLUMN, NOTES_COLUMN):
            item = self.table.item(row, column)
            if item:
                item.setToolTip(item.text())
        self.table.resizeRowToContents(row)
        self.table.setRowHeight(row, min(max(self.table.rowHeight(row), 28), 120))
        del blocker

    def _renumber_rows(self) -> None:
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item:
                pos_item = self.table.item(row, POSITION_COLUMN)
                if pos_item:
                    pos_item.setText("Abschnitt" if item.data(POSITION_TYPE_ROLE) == "heading" else str(row + 1))

    def _collect_positions(self, strict: bool = True) -> list[DocumentPosition]:
        positions: list[DocumentPosition] = []
        first_error = ""
        for row in range(self.table.rowCount()):
            description = self._text(row, DESCRIPTION_COLUMN).strip()
            handle_item = self.table.item(row, HANDLE_COLUMN)
            position_type = (handle_item.data(POSITION_TYPE_ROLE) if handle_item else None) or "position"
            invalid_columns: list[int] = []
            try:
                quantity = parse_table_decimal(self._text(row, QUANTITY_COLUMN) if position_type != "heading" else "0", f"Position {row + 1} Menge")
                unit_price = parse_table_decimal(self._text(row, UNIT_PRICE_COLUMN) if position_type != "heading" else "0", f"Position {row + 1} Einzelpreis")
                discount = parse_table_decimal(self._text(row, DISCOUNT_COLUMN) or "0", f"Position {row + 1} Rabatt")
                vat_rate = parse_table_decimal(self._text(row, VAT_COLUMN) or "0", f"Position {row + 1} MwSt")
            except ValueError as exc:
                first_error = first_error or str(exc)
                quantity = Decimal("0")
                unit_price = Decimal("0")
                discount = Decimal("0")
                vat_rate = Decimal("0")
                invalid_columns = [QUANTITY_COLUMN, UNIT_PRICE_COLUMN, DISCOUNT_COLUMN, VAT_COLUMN]
            for column in [QUANTITY_COLUMN, UNIT_PRICE_COLUMN, DISCOUNT_COLUMN, VAT_COLUMN]:
                color_invalid(self.table.item(row, column), column in invalid_columns)
            positions.append(
                DocumentPosition(
                    id=handle_item.data(POSITION_ID_ROLE) if handle_item else None,
                    document_id=handle_item.data(DOCUMENT_ID_ROLE) if handle_item else None,
                    position_index=row + 1,
                    description=description,
                    quantity=quantity,
                    unit=self._text(row, UNIT_COLUMN).strip() or "Std.",
                    unit_price=unit_price,
                    discount_percent=discount,
                    vat_rate=vat_rate,
                    notes=self._text(row, NOTES_COLUMN).strip(),
                    position_type=position_type,
                )
            )
        if first_error and strict:
            raise DecimalParseError(first_error)
        if first_error:
            self.status_label.setText(first_error)
        return positions

    def recalculate(self, *args) -> None:
        try:
            positions = self._collect_positions(strict=False)
            self._apply_form_to_document()
            totals = self.context.document_service.recalculate(self.document, positions)
            blocker = QSignalBlocker(self.table)
            for row, position in enumerate(positions):
                total_item = self.table.item(row, LINE_TOTAL_COLUMN)
                if total_item:
                    total_item.setText("" if position.position_type == "heading" else format_chf(position.line_total_excl_vat))
            del blocker
            self.subtotal_label.setText(f"Total exkl. MwSt: {format_chf(totals.subtotal_excl_vat)}")
            vat_parts = ", ".join(
                f"{format_decimal(group.rate, 1).rstrip('0').rstrip('.')}%: {format_chf(group.vat)}"
                for group in totals.vat_groups
            )
            self.vat_label.setText(f"MwSt: {vat_parts or format_chf(Decimal('0'))}")
            self.total_label.setText(f"Total inkl. MwSt: {format_chf(totals.total_incl_vat)}")
            if self.status_label.text().startswith("Position"):
                self.status_label.setText("Bereit")
        except Exception as exc:
            self.status_label.setText(str(exc))
        finally:
            self._update_save_state()

    def _ask_unsaved_changes(self) -> str:
        message = QMessageBox(self)
        apply_window_icon(message)
        message.setWindowTitle("Ungespeicherte Änderungen")
        message.setIcon(QMessageBox.Icon.Question)
        message.setText("Möchten Sie die Änderungen vor dem Schliessen speichern?")
        save_button = message.addButton("Speichern", QMessageBox.ButtonRole.AcceptRole)
        discard_button = message.addButton("Nicht speichern", QMessageBox.ButtonRole.DestructiveRole)
        cancel_button = message.addButton("Abbrechen", QMessageBox.ButtonRole.RejectRole)
        message.setDefaultButton(cancel_button)
        message.setEscapeButton(cancel_button)
        message.exec()
        if message.clickedButton() == save_button:
            return "save"
        if message.clickedButton() == discard_button:
            return "discard"
        return "cancel"

    def _can_close(self) -> bool:
        if self.pdf_thread is not None and self.pdf_thread.isRunning():
            show_info(self, "Das PDF wird noch erstellt. Bitte warten Sie, bevor Sie das Dokument schliessen.")
            return False
        self._commit_active_position_editor()
        if not self._has_unsaved_changes():
            return True
        choice = self._ask_unsaved_changes()
        if choice == "save":
            return self._save_document(show_message=False)
        return choice == "discard"

    def reject(self) -> None:
        if self._closing_approved:
            super().reject()
        elif self._can_close():
            self._closing_approved = True
            try:
                super().reject()
            finally:
                self._closing_approved = False

    def closeEvent(self, event) -> None:
        if self._closing_approved:
            super().closeEvent(event)
        elif self._can_close():
            self._closing_approved = True
            try:
                super().closeEvent(event)
            finally:
                self._closing_approved = False
        else:
            event.ignore()

    def save(self) -> bool:
        return self._save_document(show_message=True)

    def _save_document(self, *, show_message: bool) -> bool:
        try:
            self._commit_active_position_editor()
            positions = self._collect_positions(strict=True)
            self._apply_form_to_document()
            document_id = self.context.document_service.save_document(self.document, positions)
            self.document.id = document_id
            self._mark_saved()
            self.status_label.setText("Bereit")
            self.saved.emit()
            if show_message:
                show_info(self, "Dokument wurde gespeichert.")
            return True
        except (DocumentValidationError, DecimalParseError, ValueError) as exc:
            show_error(self, str(exc))
        except Exception as exc:
            logging.exception("Dokument konnte nicht gespeichert werden.")
            show_error(self, f"Das Dokument konnte nicht gespeichert werden.\n\n{exc}")
        return False

    def reload_standard_texts(self) -> None:
        if not confirm(
            self,
            "Möchten Sie die aktuellen Standardtexte übernehmen? Manuell bearbeitete Texte in diesem Dokument werden dadurch ersetzt.",
        ):
            return
        intro_text, payment_terms, closing_text = self.context.template_service.document_defaults(self.document.type)
        self.intro_edit.setPlainText(intro_text)
        self.closing_payment_edit.setPlainText("\n\n".join(part for part in [payment_terms, closing_text] if part.strip()))
        self.status_label.setText("Standardtexte wurden übernommen.")
        show_info(self, "Standardtexte wurden übernommen.")

    def export_pdf(self) -> None:
        try:
            document_id = self._save_current_document_for_output()
            bundle = self.context.make_pdf_bundle(document_id)
            output_path = ask_pdf_output_path(self, bundle)
            if output_path is None:
                return
            self.pdf_button.setEnabled(False)
            self.status_label.setText("PDF wird erstellt ...")
            self.pdf_thread = PdfExportThread(self.context.pdf_service, bundle, output_path)
            self.pdf_thread.exported.connect(self._pdf_exported)
            self.pdf_thread.failed.connect(self._pdf_failed)
            self.pdf_thread.start()
        except (DocumentValidationError, DecimalParseError, ValueError) as exc:
            show_error(self, str(exc))
        except Exception as exc:
            logging.exception("PDF-Export konnte nicht gestartet werden.")
            show_error(self, f"Der PDF-Export konnte nicht gestartet werden.\n\n{exc}")

    def _pdf_exported(self, path: str) -> None:
        self.pdf_button.setEnabled(True)
        self.status_label.setText("PDF exportiert")
        show_pdf_saved_actions(self, path)

    def _pdf_failed(self, message: str) -> None:
        self.pdf_button.setEnabled(True)
        self.status_label.setText("PDF-Export fehlgeschlagen")
        show_error(self, f"PDF konnte nicht gespeichert werden.\n\n{message}", "PDF-Export fehlgeschlagen")

    def print_document(self) -> None:
        try:
            document_id = self._save_current_document_for_output()
            bundle = self.context.make_pdf_bundle(document_id)
            self.print_button.setEnabled(False)
            self.status_label.setText("Druck wird vorbereitet ...")
            printed = print_pdf_bundle(self, self.context.pdf_service, bundle)
            if printed:
                self.status_label.setText("Druckauftrag gesendet")
                show_info(self, "Dokument wurde an den Drucker gesendet.")
            else:
                self.status_label.setText("Druck abgebrochen")
        except (DocumentValidationError, DecimalParseError, ValueError) as exc:
            show_error(self, str(exc))
        except Exception as exc:
            logging.exception("Dokument konnte nicht gedruckt werden.")
            show_error(self, f"Dokument konnte nicht gedruckt werden.\n\n{exc}", "Druckfehler")
        finally:
            self.print_button.setEnabled(True)

    def preview_print(self) -> None:
        try:
            document_id = self._save_current_document_for_output()
            bundle = self.context.make_pdf_bundle(document_id)
            self.preview_button.setEnabled(False)
            self.status_label.setText("Druckvorschau wird vorbereitet ...")
            preview_pdf_bundle(self, self.context.pdf_service, bundle)
            self.status_label.setText("Druckvorschau geschlossen")
        except (DocumentValidationError, DecimalParseError, ValueError) as exc:
            show_error(self, str(exc))
        except Exception as exc:
            logging.exception("Druckvorschau konnte nicht erstellt werden.")
            show_error(self, f"Druckvorschau konnte nicht erstellt werden.\n\n{exc}", "Druckvorschau")
        finally:
            self.preview_button.setEnabled(True)

    def _save_current_document_for_output(self) -> int:
        self._commit_active_position_editor()
        positions = self._collect_positions(strict=True)
        self._apply_form_to_document()
        document_id = self.context.document_service.save_document(self.document, positions)
        self.document.id = document_id
        self._mark_saved()
        self.saved.emit()
        return document_id

    def _apply_form_to_document(self) -> None:
        self.document.number = self.number_edit.text().strip()
        self.document.date = self._date(self.date_edit.date())
        self.document.due_date = self._date(self.due_date_edit.date()) if self.document.type == DOCUMENT_TYPE_INVOICE else None
        self.document.customer_id = self.customer_combo.currentData()
        self.document.status = self.status_combo.currentText()
        self.document.your_reference = self.your_reference_edit.text().strip()
        self.document.our_reference = self.our_reference_edit.text().strip()
        self.document.project = self.project_edit.text().strip()
        self.document.intro_text = self.intro_edit.toPlainText().strip()
        self.document.payment_terms = ""
        self.document.closing_text = self.closing_payment_edit.toPlainText().strip()

    def _combined_closing_payment_text(self) -> str:
        return "\n\n".join(part.strip() for part in [self.document.payment_terms, self.document.closing_text] if part and part.strip())

    def _text(self, row: int, column: int) -> str:
        item = self.table.item(row, column)
        return item.text() if item else ""

    @staticmethod
    def _qdate(value: date) -> QDate:
        return QDate(value.year, value.month, value.day)

    @staticmethod
    def _date(value: QDate) -> date:
        return date(value.year(), value.month(), value.day())
