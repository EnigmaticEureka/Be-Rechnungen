from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any
from typing import TypeAlias

from PySide6.QtCore import QEvent, QObject, QRect, Qt
from PySide6.QtGui import QAction, QColor, QPainter
from PySide6.QtWidgets import QHeaderView, QMenu, QTableWidget, QTableWidgetItem, QToolButton


ID_ROLE = Qt.ItemDataRole.UserRole
SORT_ROLE = Qt.ItemDataRole.UserRole + 1
ActionSpec: TypeAlias = tuple[str, Callable[[], None], bool] | None


class SortableTableWidgetItem(QTableWidgetItem):
    def __lt__(self, other) -> bool:
        left = self.data(SORT_ROLE)
        right = other.data(SORT_ROLE) if other is not None else None
        if left is not None and right is not None:
            return left < right
        return super().__lt__(other)


class HoverSortHeader(QHeaderView):
    def __init__(self, orientation: Qt.Orientation, parent: QTableWidget) -> None:
        super().__init__(orientation, parent)
        self.hover_section = -1
        self.sort_column = -1
        self.sort_order = Qt.SortOrder.AscendingOrder
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setSectionsClickable(True)
        self.setSortIndicatorShown(False)

    def mouseMoveEvent(self, event) -> None:
        section = self.logicalIndexAt(event.position().toPoint())
        if section != self.hover_section:
            self.hover_section = section
            self.viewport().update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self.hover_section = -1
        self.viewport().update()
        super().leaveEvent(event)

    def set_sort_state(self, column: int, order: Qt.SortOrder) -> None:
        self.sort_column = column
        self.sort_order = order
        self.viewport().update()

    def paintSection(self, painter: QPainter, rect: QRect, logical_index: int) -> None:
        super().paintSection(painter, rect, logical_index)
        active = logical_index == self.sort_column
        hovered = logical_index == self.hover_section
        if not active and not hovered:
            return
        order = self.sort_order if active else Qt.SortOrder.AscendingOrder
        arrow = "▲" if order == Qt.SortOrder.AscendingOrder else "▼"
        painter.save()
        painter.setPen(QColor("#ffffff" if active else "#f0d7d7"))
        painter.drawText(rect.adjusted(0, 0, -8, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, arrow)
        painter.restore()


class _EnterKeyFilter(QObject):
    def __init__(self, callback: Callable[[], None]) -> None:
        super().__init__()
        self.callback = callback

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.KeyPress and event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            self.callback()
            return True
        return super().eventFilter(watched, event)


def set_row_id(table: QTableWidget, row: int, row_id: int | None, column: int = 0) -> None:
    item = table.item(row, column)
    if item is not None:
        item.setData(ID_ROLE, row_id)


def set_sort_value(item: SortableTableWidgetItem | None, value: Any) -> None:
    if item is not None:
        item.setData(SORT_ROLE, value)


def row_id(table: QTableWidget, row: int) -> int | None:
    if row < 0:
        return None
    for column in range(table.columnCount()):
        item = table.item(row, column)
        if item is None:
            continue
        value = item.data(ID_ROLE)
        if value is not None:
            return int(value)
    return None


def selected_row_id(table: QTableWidget) -> int | None:
    if not table.selectedItems():
        return None
    return row_id(table, table.currentRow())


def select_row_by_id(table: QTableWidget, wanted_id: int | None) -> bool:
    if wanted_id is None:
        return False
    for row in range(table.rowCount()):
        if row_id(table, row) == wanted_id:
            table.selectRow(row)
            return True
    return False


def configure_table(
    table: QTableWidget,
    stretch_columns: Sequence[int] = (),
    resize_columns: Sequence[int] = (),
    sortable: bool = False,
    adjustable: bool = False,
) -> None:
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    table.setAlternatingRowColors(True)
    table.verticalHeader().setVisible(False)
    if sortable and not isinstance(table.horizontalHeader(), HoverSortHeader):
        header = HoverSortHeader(Qt.Orientation.Horizontal, table)
        table.setHorizontalHeader(header)
        header.sectionClicked.connect(lambda column, current_table=table: sort_table_by_column(current_table, column))
    header = table.horizontalHeader()
    header.setStretchLastSection(False)
    for column in range(table.columnCount()):
        mode = QHeaderView.ResizeMode.Interactive if sortable or adjustable else QHeaderView.ResizeMode.Stretch if column in stretch_columns else QHeaderView.ResizeMode.ResizeToContents
        if not sortable and not adjustable and resize_columns and column not in stretch_columns and column not in resize_columns:
            mode = QHeaderView.ResizeMode.Interactive
        header.setSectionResizeMode(column, mode)


def configure_document_table(table: QTableWidget, sortable: bool = False, adjustable: bool = False) -> None:
    if table.columnCount() >= 7:
        configure_table(table, stretch_columns=(3,), resize_columns=(0, 1, 2, 4, 5, 6), sortable=sortable, adjustable=adjustable)
    elif table.columnCount() == 5:
        configure_table(table, stretch_columns=(1,), resize_columns=(0, 2, 3, 4), sortable=sortable, adjustable=adjustable)
    else:
        configure_table(table, sortable=sortable, adjustable=adjustable)
    table.setToolTip("Doppelklick öffnet das Dokument.")


def sort_table_by_column(table: QTableWidget, column: int) -> None:
    header = table.horizontalHeader()
    previous_column = getattr(table, "_sort_column", -1)
    previous_order = getattr(table, "_sort_order", Qt.SortOrder.DescendingOrder)
    order = Qt.SortOrder.DescendingOrder if previous_column == column and previous_order == Qt.SortOrder.AscendingOrder else Qt.SortOrder.AscendingOrder
    selected_id = selected_row_id(table)
    table._sort_column = column  # type: ignore[attr-defined]
    table._sort_order = order  # type: ignore[attr-defined]
    table.sortItems(column, order)
    if isinstance(header, HoverSortHeader):
        header.set_sort_state(column, order)
    select_row_by_id(table, selected_id)


def apply_current_sort(table: QTableWidget) -> None:
    column = getattr(table, "_sort_column", -1)
    order = getattr(table, "_sort_order", Qt.SortOrder.AscendingOrder)
    if column is None or column < 0:
        return
    table.sortItems(column, order)
    header = table.horizontalHeader()
    if isinstance(header, HoverSortHeader):
        header.set_sort_state(column, order)


def resize_columns_to_contents_once(table: QTableWidget) -> None:
    if getattr(table, "_initial_columns_sized", False):
        return
    table.resizeColumnsToContents()
    table._initial_columns_sized = True  # type: ignore[attr-defined]


def install_enter_to_open(table: QTableWidget, callback: Callable[[], None]) -> None:
    event_filter = _EnterKeyFilter(callback)
    table.installEventFilter(event_filter)
    table._enter_key_filter = event_filter  # type: ignore[attr-defined]


def install_table_context_menu(table: QTableWidget, actions_provider: Callable[[], Sequence[ActionSpec]]) -> None:
    table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

    def show_menu(position) -> None:
        index = table.indexAt(position)
        if index.isValid():
            table.selectRow(index.row())
        menu = QMenu(table)
        has_actions = False
        for spec in actions_provider():
            if spec is None:
                menu.addSeparator()
                continue
            label, callback, enabled = spec
            action = QAction(label, menu)
            action.setEnabled(enabled)
            action.triggered.connect(lambda checked=False, cb=callback: cb())
            menu.addAction(action)
            has_actions = True
        if has_actions:
            menu.exec(table.viewport().mapToGlobal(position))

    table.customContextMenuRequested.connect(show_menu)


def make_dropdown_button(label: str, actions: Sequence[tuple[str, Callable[[], None], str]]) -> QToolButton:
    button = QToolButton()
    button.setObjectName("dropdownButton")
    button.setText(f"{label} ▼")
    button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    button.setToolTip("Weitere Aktionen")
    button.setMinimumHeight(32)
    button.setMinimumWidth(104)
    button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
    button.setArrowType(Qt.ArrowType.NoArrow)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    menu = QMenu(button)
    for action_label, callback, tooltip in actions:
        action = QAction(action_label, menu)
        if tooltip:
            action.setToolTip(tooltip)
        action.triggered.connect(lambda checked=False, cb=callback: cb())
        menu.addAction(action)
    button.setMenu(menu)
    button.setStyleSheet("QToolButton::menu-indicator { image: none; width: 0px; }")
    return button


def style_dropdown_button(button: QToolButton, label: str) -> QToolButton:
    button.setObjectName("dropdownButton")
    button.setText(f"{label} ▼")
    button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    button.setMinimumHeight(32)
    button.setMinimumWidth(104)
    button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
    button.setArrowType(Qt.ArrowType.NoArrow)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setStyleSheet("QToolButton::menu-indicator { image: none; width: 0px; }")
    button.style().unpolish(button)
    button.style().polish(button)
    return button
