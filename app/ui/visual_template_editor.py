from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any
from uuid import uuid4

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QAction, QColor, QBrush, QFont, QFontMetricsF, QImage, QKeyEvent, QPainter, QPen, QPixmap, QTextOption
from PySide6.QtPdf import QPdfDocument, QPdfDocumentRenderOptions
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGraphicsItem,
    QGraphicsPixmapItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsTextItem,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from app.config import DATA_DIR
from app.models.entities import DOCUMENT_TYPE_INVOICE, DOCUMENT_TYPE_OFFER
from app.services.template_service import (
    A4_HEIGHT_MM,
    A4_WIDTH_MM,
    OVERLAY_DEFAULT_SAFE_MARGIN_LEFT_MM,
    OVERLAY_DEFAULT_SAFE_MARGIN_RIGHT_MM,
    OVERLAY_DEFAULT_SAFE_MARGIN_BOTTOM_MM,
    OVERLAY_DEFAULT_SAFE_MARGIN_TOP_MM,
    OVERLAY_DEFAULT_ITEM_PADDING_MM,
    OVERLAY_DEFAULT_SPACING_AFTER_TOTALS_MM,
    OVERLAY_DEFAULT_SPACING_BETWEEN_TEXT_BLOCKS_MM,
    TEMPLATE_MODE_PDF_BACKGROUND,
    TextBlock,
    DOCUMENT_FIELD_BINDINGS,
    default_overlay_items,
    default_templates,
    ensure_overlay_items,
    is_forced_safe_margin_binding,
    overlay_item,
    overlay_item_padding_mm,
    plan_projected_overlay_items,
    project_overlay_item_geometry,
)
from app.ui.table_utils import style_dropdown_button
from app.ui.widgets import confirm, scrollable_panel, show_error


SCENE_SCALE = 2.65
GRID_MM = 5.0
BACKGROUND_DPI = 300

FIELD_BINDINGS: list[tuple[str, str]] = DOCUMENT_FIELD_BINDINGS
FIELD_LABELS = dict(FIELD_BINDINGS)
from app.services.reminder_template import REMINDER_FIELDS, default_reminder_template
REMINDER_FIELD_LABELS = dict(REMINDER_FIELDS)
STANDARD_TEXT_BINDINGS = {"intro_text", "closing_payment_text", "footer_text", "positions_table"}
STANDARD_TEXT_BLOCK_IDS = {
    "invoice_intro",
    "invoice_closing_payment",
    "invoice_footer",
    "offer_intro",
    "offer_closing_payment",
    "offer_footer",
}
MULTILINE_FIELD_BINDINGS = {"customer_address", "company_address", "references", "intro_text", "closing_payment_text", "footer_text", "reminder_text", "payment_details"}

TEXT_TYPE_OPTIONS: list[tuple[str, str]] = [
    ("", "-"),
    ("intro", "Einleitung"),
    ("closing_payment", "Schlusstext / Zahlungskonditionen"),
    ("footer", "Fusszeile"),
    ("free", "Freier Text"),
]

def mm_to_scene(value: float) -> float:
    return float(value) * SCENE_SCALE


def scene_to_mm(value: float) -> float:
    return float(value) / SCENE_SCALE


def mm_to_points(value: float) -> float:
    return float(value) * 72 / 25.4


def points_to_mm(value: float) -> float:
    return float(value) * 25.4 / 72


class TemplatePageView(QGraphicsView):
    def __init__(self, editor: VisualTemplateEditor) -> None:
        super().__init__()
        self.editor = editor
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.BoundingRectViewportUpdate)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Delete:
            self.editor.delete_selected_item()
            event.accept()
            return
        if event.key() in {Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down}:
            selected = [item for item in self.scene().selectedItems() if isinstance(item, OverlayTemplateItem)]
            if selected:
                step = 5.0 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1.0
                dx = -step if event.key() == Qt.Key.Key_Left else step if event.key() == Qt.Key.Key_Right else 0.0
                dy = -step if event.key() == Qt.Key.Key_Up else step if event.key() == Qt.Key.Key_Down else 0.0
                for item in selected:
                    item.nudge(dx, dy)
                event.accept()
                return
        super().keyPressEvent(event)


class OverlayTemplateItem(QGraphicsRectItem):
    HANDLE_SIZE = 9.0
    TEXT_PADDING = 4.0

    def __init__(self, item_data: dict[str, Any], editor: VisualTemplateEditor) -> None:
        display_geometry = editor.display_geometry_for_item(item_data)
        super().__init__(0, 0, mm_to_scene(display_geometry["width_mm"]), mm_to_scene(display_geometry["height_mm"]))
        self.item_data = item_data
        self.editor = editor
        self._resizing = False
        self._updating = False
        self.setPos(mm_to_scene(display_geometry["x_mm"]), mm_to_scene(display_geometry["y_mm"]))
        self.setZValue(float(item_data.get("z_index", 10)))
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, True)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges, True)
        self.setAcceptHoverEvents(True)
        self.pixmap_item = QGraphicsPixmapItem(self)
        self.pixmap_item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.preview_text = ""
        self.preview_truncated = False
        self.setToolTip("Ziehen zum Verschieben, Ecke ziehen zum Grössen ändern.")
        self.refresh_visual_content()

    def paint(self, painter: QPainter, option, widget=None) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        is_bound = self.editor.is_bound_field_item(self.item_data)
        selected_color = QColor("#d82727") if is_bound else QColor("#1464d2")
        normal_color = QColor("#b85b5b") if is_bound else QColor("#4d8fe8")
        pen = QPen(selected_color, 2.4) if self.isSelected() else QPen(normal_color, 1.1)
        if not self.item_data.get("visible", True):
            pen.setStyle(Qt.PenStyle.DashLine)
            brush = QBrush(QColor(255, 255, 255, 120))
        else:
            brush = QBrush(QColor(255, 255, 255, 205))
        painter.setPen(pen)
        painter.setBrush(brush)
        painter.drawRoundedRect(self.rect(), 3, 3)
        if self.editor.is_positions_table_item(self.item_data):
            self._paint_table_preview(painter)
        elif not self.editor.is_image_item(self.item_data):
            self._paint_text_preview(painter)
        if self.isSelected():
            painter.setBrush(QBrush(selected_color))
            painter.setPen(Qt.PenStyle.NoPen)
            handle = QRectF(
                self.rect().right() - self.HANDLE_SIZE,
                self.rect().bottom() - self.HANDLE_SIZE,
                self.HANDLE_SIZE,
                self.HANDLE_SIZE,
            )
            painter.drawRect(handle)

    def hoverMoveEvent(self, event) -> None:
        self.setCursor(Qt.CursorShape.SizeFDiagCursor if self._hit_resize_handle(event.pos()) else Qt.CursorShape.SizeAllCursor)
        super().hoverMoveEvent(event)

    def mousePressEvent(self, event) -> None:
        if self._hit_resize_handle(event.pos()):
            self._resizing = True
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._resizing:
            self._resize_to(event.pos())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._resizing:
            self._resizing = False
            self.editor.item_geometry_changed(self)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def itemChange(self, change: QGraphicsItem.GraphicsItemChange, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionChange and not self._updating:
            return self._clamped_scene_pos(value)
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged and not self._updating:
            self._write_geometry_to_item()
            self.editor.item_geometry_changed(self)
        return super().itemChange(change, value)

    def nudge(self, dx_mm: float, dy_mm: float) -> None:
        self.setPos(self.pos() + QPointF(mm_to_scene(dx_mm), mm_to_scene(dy_mm)))

    def set_from_item(self) -> None:
        display_geometry = self.editor.display_geometry_for_item(self.item_data)
        self._updating = True
        self.setRect(0, 0, mm_to_scene(display_geometry["width_mm"]), mm_to_scene(display_geometry["height_mm"]))
        self.setPos(mm_to_scene(display_geometry["x_mm"]), mm_to_scene(display_geometry["y_mm"]))
        self.setZValue(float(self.item_data.get("z_index", 10)))
        self.refresh_visual_content()
        self.update()
        self._updating = False

    def refresh_visual_content(self) -> None:
        self.preview_text = ""
        self.preview_truncated = False
        if self.editor.is_image_item(self.item_data):
            path = str(self.item_data.get("image_path", ""))
            if path and Path(path).exists():
                pixmap = QPixmap(path)
                if not pixmap.isNull():
                    image_rect = self._content_rect()
                    scaled = pixmap.scaled(
                        max(1, int(image_rect.width())),
                        max(1, int(image_rect.height())),
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    self.pixmap_item.setPixmap(scaled)
                    self.pixmap_item.setPos(
                        image_rect.left() + max(0, (image_rect.width() - scaled.width()) / 2),
                        image_rect.top() + max(0, (image_rect.height() - scaled.height()) / 2),
                    )
                    self.pixmap_item.setVisible(True)
                    self.setToolTip("Ziehen zum Verschieben, Ecke ziehen zum Gr?ssen ?ndern.")
                    return
                self.preview_text = "Bild nicht gefunden"
            elif path:
                self.preview_text = "Bild nicht gefunden"
            else:
                self.preview_text = "Kein Bild ausgew?hlt"
            self.pixmap_item.setVisible(False)
            self.setToolTip(self.preview_text)
            return
        suffix = "\n(ausgeblendet)" if not self.item_data.get("visible", True) else ""
        prefix = "Feld: " if self.editor.is_bound_field_item(self.item_data) else "Frei: "
        self.preview_text = f"{prefix}{self.editor.preview_text_for_item(self.item_data)}{suffix}"
        self.pixmap_item.setVisible(False)
        self.setToolTip(self.preview_text)

    def _preview_font(self) -> QFont:
        font = QFont("Arial")
        font.setPointSizeF(max(5.5, min(10.5, float(self.item_data.get("font_size", 8.0)))))
        font.setBold(bool(self.item_data.get("bold", False)))
        return font

    def _content_rect(self) -> QRectF:
        padding = min(
            mm_to_scene(overlay_item_padding_mm(self.item_data)),
            max(0.0, self.rect().width() / 2 - 1),
            max(0.0, self.rect().height() / 2 - 1),
        )
        return self.rect().adjusted(padding, padding, -padding, -padding)

    def _paint_text_preview(self, painter: QPainter) -> None:
        text_rect = self._content_rect()
        if text_rect.width() <= 2 or text_rect.height() <= 2 or not self.preview_text:
            return
        font = self._preview_font()
        painter.save()
        painter.setClipRect(text_rect)
        painter.setPen(QColor("#2a1717"))
        painter.setFont(font)
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WordWrap)
        painter.drawText(text_rect, self.preview_text, option)
        painter.restore()

        metrics = QFontMetricsF(font)
        bounding = metrics.boundingRect(text_rect, Qt.TextFlag.TextWordWrap, self.preview_text)
        self.preview_truncated = bounding.height() > text_rect.height() + 1
        if self.preview_truncated:
            painter.save()
            painter.setPen(QColor("#7f4d4d"))
            painter.setFont(QFont("Arial", 7))
            painter.drawText(self.rect().adjusted(0, 0, -4, -2), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom, "...")
            painter.restore()

    def _paint_table_preview(self, painter: QPainter) -> None:
        rect = self._content_rect()
        if rect.width() <= 20 or rect.height() <= 10:
            return
        painter.save()
        painter.setClipRect(rect)
        font_size = max(5.5, min(9.0, float(self.item_data.get("font_size", 8.0))))
        header_font = QFont("Arial")
        header_font.setPointSizeF(font_size)
        header_font.setBold(True)
        row_font = QFont("Arial")
        row_font.setPointSizeF(font_size)
        line_color = QColor("#4c4c4c")
        text_color = QColor("#303030")
        row_h = max(9.0, font_size + 4.0)
        y = rect.top()
        painter.setPen(QPen(line_color, 0.8))
        painter.drawLine(rect.left(), y, rect.right(), y)
        painter.setFont(header_font)
        painter.setPen(text_color)
        columns = [0.0, 0.54, 0.68, 0.78, 0.9, 1.0]
        headers = ["Bezeichnung", "Menge", "Einheit", "Preis", "Rabatt", "Total"]
        self._draw_table_preview_row(painter, rect, y + 1, row_h, columns, headers)
        y += row_h
        painter.setPen(QPen(line_color, 0.8))
        painter.drawLine(rect.left(), y, rect.right(), y)
        painter.setFont(row_font)
        rows = [
            ["Montagearbeit", "2.5", "Std.", "72.00", "0%", "180.00"],
            ["Material", "1", "Stk.", "120.00", "0%", "120.00"],
            ["Auto", "30", "km", "0.80", "0%", "24.00"],
        ]
        for row in rows:
            if y + row_h > rect.bottom():
                break
            self._draw_table_preview_row(painter, rect, y + 1, row_h, columns, row)
            y += row_h
        painter.restore()

        if self.isSelected() and self.rect().height() > (y + self.TEXT_PADDING + 8):
            painter.save()
            painter.setPen(QPen(QColor("#bca0a0"), 0.8, Qt.PenStyle.DashLine))
            painter.drawLine(self.rect().left() + 4, y + 3, self.rect().right() - 4, y + 3)
            painter.restore()

    def _draw_table_preview_row(self, painter: QPainter, rect: QRectF, y: float, row_h: float, columns: list[float], values: list[str]) -> None:
        for index, value in enumerate(values):
            left = rect.left() + rect.width() * (columns[index - 1] if index else 0.0)
            right = rect.left() + rect.width() * columns[index]
            cell = QRectF(left, y, max(1.0, right - left - 3), row_h)
            alignment = Qt.AlignmentFlag.AlignVCenter | (Qt.AlignmentFlag.AlignLeft if index == 0 else Qt.AlignmentFlag.AlignRight)
            painter.drawText(cell, alignment, value)

    def _hit_resize_handle(self, pos: QPointF) -> bool:
        return pos.x() >= self.rect().right() - self.HANDLE_SIZE and pos.y() >= self.rect().bottom() - self.HANDLE_SIZE

    def _resize_to(self, pos: QPointF) -> None:
        width = max(mm_to_scene(4), min(pos.x(), mm_to_scene(A4_WIDTH_MM) - self.pos().x()))
        height = max(mm_to_scene(3), min(pos.y(), mm_to_scene(A4_HEIGHT_MM) - self.pos().y()))
        if self.editor.snap_enabled():
            width = mm_to_scene(max(4.0, round(scene_to_mm(width) / GRID_MM) * GRID_MM))
            height = mm_to_scene(max(3.0, round(scene_to_mm(height) / GRID_MM) * GRID_MM))
        self.prepareGeometryChange()
        self.setRect(0, 0, width, height)
        self._write_geometry_to_item()
        self.refresh_visual_content()
        self.editor.item_geometry_changed(self)

    def _clamped_scene_pos(self, value: QPointF) -> QPointF:
        x_mm = scene_to_mm(value.x())
        y_mm = scene_to_mm(value.y())
        if self.editor.snap_enabled():
            x_mm = round(x_mm / GRID_MM) * GRID_MM
            y_mm = round(y_mm / GRID_MM) * GRID_MM
        width_mm = scene_to_mm(self.rect().width())
        height_mm = scene_to_mm(self.rect().height())
        x_mm = max(0.0, min(x_mm, A4_WIDTH_MM - width_mm))
        y_mm = max(0.0, min(y_mm, A4_HEIGHT_MM - height_mm))
        return QPointF(mm_to_scene(x_mm), mm_to_scene(y_mm))

    def _write_geometry_to_item(self) -> None:
        self.item_data["x_mm"] = round(scene_to_mm(self.pos().x()), 1)
        self.item_data["y_mm"] = round(scene_to_mm(self.pos().y()), 1)
        self.item_data["width_mm"] = round(scene_to_mm(self.rect().width()), 1)
        self.item_data["height_mm"] = round(scene_to_mm(self.rect().height()), 1)


class VisualTemplateEditor(QWidget):
    preview_requested = Signal(str)
    save_requested = Signal()

    def __init__(
        self,
        templates: dict[str, Any],
        template_service,
        parent: QWidget | None = None,
        template_key: str | None = None,
    ) -> None:
        super().__init__(parent)
        self.templates = templates
        self.template_service = template_service
        self.fixed_template_key = template_key
        self.items_by_id: dict[str, OverlayTemplateItem] = {}
        self._display_geometry_by_id: dict[str, dict[str, float]] = {}
        self.current_item: OverlayTemplateItem | None = None
        self.dirty = False
        self._updating_properties = False
        self._updating_template_settings = False
        self._background_repair_attempted: set[str] = set()
        self._setup_ui()
        self.load_scene()

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)

        toolbar = QHBoxLayout()
        self.template_combo = QComboBox()
        self.template_combo.addItem("Rechnung", "invoice")
        self.template_combo.addItem("Offerte", "offer")
        if self.fixed_template_key:
            self.template_combo.setCurrentIndex(max(0, self.template_combo.findData(self.fixed_template_key)))
            self.template_combo.setVisible(False)
        self.template_combo.currentIndexChanged.connect(self.load_scene)

        import_pdf = QPushButton("PDF-Vorlage importieren")
        import_pdf.clicked.connect(self.import_pdf_background)
        preview = QPushButton("Vorschau")
        preview.clicked.connect(self._request_preview)
        save = QPushButton("Speichern")
        save.setObjectName("primaryButton")
        save.clicked.connect(self.save_requested.emit)
        for button in [import_pdf, preview, save]:
            button.setAutoDefault(False)
            button.setDefault(False)

        free_insert_button = self._tool_menu("Freies Element einfügen")
        free_insert_button.setToolTip("Fügt freien Text oder ein Bild hinzu, das nicht an ein Dokumentfeld gebunden ist.")
        for label, slot in [
            ("Textfeld", self.add_text_item),
            ("Bild/Icon", self.add_image_item),
        ]:
            action = QAction(label, self)
            action.triggered.connect(slot)
            free_insert_button.menu().addAction(action)
        field_insert_button = self._tool_menu("Dokumentfeld einfügen")
        field_insert_button.setToolTip("Fügt ein Feld hinzu, das seinen Inhalt aus dem Dokument oder den Firmendaten bezieht.")
        for binding, label in (REMINDER_FIELDS if self.current_key() == "reminder" else FIELD_BINDINGS):
            action = QAction(label, self)
            action.triggered.connect(lambda checked=False, b=binding, l=label: self.add_bound_field_item(b, l))
            field_insert_button.menu().addAction(action)
        actions_button = self._tool_menu("Aktionen")
        for label, slot in [
            ("Duplizieren", self.duplicate_selected_item),
            ("Löschen", self.delete_selected_item),
            ("Nach vorne", self.bring_selected_forward),
            ("Nach hinten", self.send_selected_backward),
            ("Auf Standard zurücksetzen", self.reset_current_template),
            ("Hintergrund entfernen", self.remove_background),
        ]:
            action = QAction(label, self)
            action.triggered.connect(slot)
            actions_button.menu().addAction(action)

        self.snap_check = QCheckBox("Am Raster ausrichten")
        self.snap_check.setChecked(True)
        self.grid_check = QCheckBox("Raster anzeigen")
        self.grid_check.setChecked(True)
        self.grid_check.toggled.connect(self.load_scene)
        self.safe_area_guides_check = QCheckBox("Sicherer Seitenbereich anzeigen")
        self.safe_area_guides_check.setChecked(True)
        self.safe_area_guides_check.toggled.connect(self._apply_template_settings)
        toolbar.addWidget(self.template_combo)
        toolbar.addWidget(import_pdf)
        toolbar.addWidget(preview)
        if self.current_key() == "reminder":
            from app.services.reminder_service import STAGES
            self.reminder_preview_stage_combo = QComboBox()
            self.reminder_preview_stage_combo.addItems(STAGES)
            self.reminder_preview_stage_combo.setToolTip("Mahnstufe für die Vorlagevorschau")
            self.reminder_preview_stage_combo.currentIndexChanged.connect(self.load_scene)
            toolbar.addWidget(self.reminder_preview_stage_combo)
        toolbar.addWidget(save)
        toolbar.addWidget(free_insert_button)
        toolbar.addWidget(field_insert_button)
        toolbar.addWidget(actions_button)
        toolbar.addSpacing(12)
        toolbar.addWidget(self.snap_check)
        toolbar.addWidget(self.grid_check)
        toolbar.addWidget(self.safe_area_guides_check)
        toolbar.addStretch()
        root.addLayout(toolbar)

        self.warning_label = QLabel("")
        self.warning_label.setObjectName("mutedLabel")
        root.addWidget(self.warning_label)

        splitter = QSplitter()
        splitter.setChildrenCollapsible(False)
        self.scene = QGraphicsScene(self)
        self.scene.selectionChanged.connect(self._selection_changed)
        self.view = TemplatePageView(self)
        self.view.setScene(self.scene)
        splitter.addWidget(self.view)
        splitter.addWidget(scrollable_panel(self._properties_panel(), minimum_width=360))
        splitter.setStretchFactor(0, 4)
        splitter.setStretchFactor(1, 1)
        root.addWidget(splitter, 1)

    def _tool_menu(self, text: str) -> QToolButton:
        button = QToolButton()
        style_dropdown_button(button, text)
        button.setMenu(button.menu() or self._new_menu(button))
        return button

    @staticmethod
    def _new_menu(button: QToolButton):
        from PySide6.QtWidgets import QMenu

        menu = QMenu(button)
        button.setMenu(menu)
        return menu

    def _properties_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("card")
        layout = QVBoxLayout(panel)
        title = QLabel("Eigenschaften")
        title.setObjectName("cardTitle")
        layout.addWidget(title)
        template_form = QFormLayout()
        self.safe_margin_top_spin = self._mm_spin(A4_HEIGHT_MM)
        self.safe_margin_top_spin.setToolTip("Schützt den oberen Seitenbereich vor überlappendem Inhalt.")
        self.safe_margin_bottom_spin = self._mm_spin(A4_HEIGHT_MM)
        self.safe_margin_bottom_spin.setToolTip("Schützt den unteren Seitenbereich und die Fusszeile vor überlappendem Inhalt.")
        self.safe_margin_left_spin = self._mm_spin(A4_WIDTH_MM)
        self.safe_margin_left_spin.setToolTip("Schützt den linken Seitenbereich vor überlappendem Inhalt.")
        self.safe_margin_right_spin = self._mm_spin(A4_WIDTH_MM)
        self.safe_margin_right_spin.setToolTip("Schützt den rechten Seitenbereich vor überlappendem Inhalt.")
        self.spacing_after_totals_spin = self._mm_spin(60)
        self.spacing_after_totals_spin.setToolTip("Standardabstand zwischen Totalblock und Schlusstext, sofern kein individueller Abstand danach gesetzt ist.")
        self.spacing_between_text_blocks_spin = self._mm_spin(60)
        self.spacing_between_text_blocks_spin.setToolTip("Standardabstand zwischen Tabelle und Totalblock, sofern keine individuellen Abstände gesetzt sind.")
        for label, widget in [
            ("Mindestabstand oben", self.safe_margin_top_spin),
            ("Mindestabstand unten", self.safe_margin_bottom_spin),
            ("Mindestabstand links", self.safe_margin_left_spin),
            ("Mindestabstand rechts", self.safe_margin_right_spin),
            ("Abstand nach Totalblock", self.spacing_after_totals_spin),
            ("Abstand zwischen Textblöcken", self.spacing_between_text_blocks_spin),
        ]:
            template_form.addRow(label, widget)
        layout.addLayout(template_form)
        form = QFormLayout()
        self.label_edit = QLineEdit()
        self.type_label = QLabel("-")
        self.document_field_label = QLabel("-")
        self.visible_check = QCheckBox("Anzeigen")
        self.respect_safe_margins_check = QCheckBox("Mindestabstände einhalten")
        self.respect_safe_margins_check.setToolTip("Wenn aktiv, wird dieses Element im PDF innerhalb des sicheren Seitenbereichs gehalten.")
        self.repeat_on_pages_check = QCheckBox("Auf Folgeseiten wiederholen")
        self.repeat_on_pages_check.setToolTip("Zeigt dieses Element auf jeder Folgeseite an derselben Position.")
        self.text_type_combo = QComboBox()
        for value, label in TEXT_TYPE_OPTIONS:
            self.text_type_combo.addItem(label, value)
        self.x_spin = self._mm_spin(A4_WIDTH_MM)
        self.y_spin = self._mm_spin(A4_HEIGHT_MM)
        self.width_spin = self._mm_spin(A4_WIDTH_MM)
        self.height_spin = self._mm_spin(A4_HEIGHT_MM)
        self.spacing_before_spin = self._mm_spin(80)
        self.spacing_before_spin.setToolTip("Mindestabstand vor diesem Element im PDF-Fluss; der grössere benachbarte Abstand gilt.")
        self.spacing_after_spin = self._mm_spin(80)
        self.spacing_after_spin.setToolTip("Mindestabstand nach diesem Element im PDF-Fluss; der grössere benachbarte Abstand gilt.")
        self.padding_spin = self._mm_spin(20)
        self.padding_spin.setToolTip("Innenabstand innerhalb der Elementbox. Verschiebt den Inhalt, nicht die Box.")
        self.font_spin = QDoubleSpinBox()
        self.font_spin.setRange(5, 48)
        self.font_spin.setDecimals(1)
        self.font_spin.setSuffix(" pt")
        self.color_edit = QLineEdit("#222222")
        color_button = QPushButton("Farbe wählen")
        color_button.clicked.connect(self.choose_color)
        color_row = QHBoxLayout()
        color_row.addWidget(self.color_edit)
        color_row.addWidget(color_button)
        self.align_combo = QComboBox()
        self.align_combo.addItems(["links", "zentriert", "rechts"])
        self.bold_check = QCheckBox("Fett")
        self.show_intro_in_table_check = QCheckBox("Einleitung in Tabelle anzeigen")
        self.show_intro_in_table_check.setToolTip("Zeigt die Einleitung im Tabellenbereich. Ein separates Einleitungsfeld wird dann nicht zusätzlich ausgegeben.")
        self.continuation_table_y_spin = self._mm_spin(A4_HEIGHT_MM)
        self.continuation_table_y_spin.setToolTip("Bevorzugte Startposition der Tabelle auf Folgeseiten. Der obere Mindestabstand wird berücksichtigt.")
        self.field_combo = QComboBox()
        self.field_combo.addItem("-", "")
        for binding, label in (REMINDER_FIELDS if self.current_key() == "reminder" else FIELD_BINDINGS):
            self.field_combo.addItem(label, binding)
        self.static_text_edit = QPlainTextEdit()
        self.static_text_edit.setMinimumHeight(90)
        self.image_path_edit = QLineEdit()
        self.image_path_edit.setReadOnly(True)
        choose_image = QPushButton("Bild auswählen")
        choose_image.clicked.connect(self.choose_selected_image)
        clear_image = QPushButton("Bild entfernen")
        clear_image.clicked.connect(self.clear_selected_image)
        image_row = QHBoxLayout()
        image_row.addWidget(self.image_path_edit)
        image_row.addWidget(choose_image)
        image_row.addWidget(clear_image)
        for label, widget in [
            ("Bereich", self.label_edit),
            ("Typ", self.type_label),
            ("Dokumentfeld", self.document_field_label),
            ("Anzeigen", self.visible_check),
            ("Mindestabstände", self.respect_safe_margins_check),
            ("Wiederholung", self.repeat_on_pages_check),
            ("X-Position", self.x_spin),
            ("Y-Position", self.y_spin),
            ("Breite", self.width_spin),
            ("Höhe", self.height_spin),
            ("Abstand davor", self.spacing_before_spin),
            ("Abstand danach", self.spacing_after_spin),
            ("Innenabstand", self.padding_spin),
            ("Schriftgrösse", self.font_spin),
            ("Fett", self.bold_check),
            ("Schriftfarbe", color_row),
            ("Ausrichtung", self.align_combo),
            ("Tabellenoption", self.show_intro_in_table_check),
            ("Tabellenbeginn Folgeseiten", self.continuation_table_y_spin),
            ("Standardtext", self.static_text_edit),
            ("Bilddatei", image_row),
        ]:
            form.addRow(label, widget)
        layout.addLayout(form)
        help_label = QLabel("Alle Elemente können frei verschoben und über die Ecke vergrössert oder verkleinert werden.")
        help_label.setWordWrap(True)
        help_label.setObjectName("mutedLabel")
        layout.addWidget(help_label)
        layout.addStretch()

        self.image_widgets = [self.image_path_edit, choose_image, clear_image]
        self.table_widgets = [self.show_intro_in_table_check, self.continuation_table_y_spin]
        for widget in [
            self.safe_margin_top_spin,
            self.safe_margin_bottom_spin,
            self.safe_margin_left_spin,
            self.safe_margin_right_spin,
            self.spacing_after_totals_spin,
            self.spacing_between_text_blocks_spin,
        ]:
            widget.valueChanged.connect(self._apply_template_settings)
        for widget in [self.label_edit, self.color_edit]:
            widget.textChanged.connect(self._apply_property_changes)
        self.static_text_edit.textChanged.connect(self._apply_property_changes)
        for widget in [
            self.visible_check,
            self.x_spin,
            self.y_spin,
            self.width_spin,
            self.height_spin,
            self.spacing_before_spin,
            self.spacing_after_spin,
            self.padding_spin,
            self.font_spin,
            self.align_combo,
            self.field_combo,
            self.text_type_combo,
            self.bold_check,
            self.respect_safe_margins_check,
            self.repeat_on_pages_check,
            self.show_intro_in_table_check,
            self.continuation_table_y_spin,
        ]:
            if isinstance(widget, QCheckBox):
                widget.toggled.connect(self._apply_property_changes)
            elif isinstance(widget, QComboBox):
                widget.currentIndexChanged.connect(self._apply_property_changes)
            else:
                widget.valueChanged.connect(self._apply_property_changes)
        return panel

    def _mm_spin(self, maximum: float) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(0, maximum)
        spin.setDecimals(1)
        spin.setSuffix(" mm")
        return spin

    def current_key(self) -> str:
        return self.fixed_template_key or str(self.template_combo.currentData() or "invoice")

    def current_template(self) -> dict[str, Any]:
        key = self.current_key()
        template = self.templates[key]
        ensure_overlay_items(template, key)
        template["mode"] = TEMPLATE_MODE_PDF_BACKGROUND
        self._repair_template_background_if_needed(key, template)
        return template

    def snap_enabled(self) -> bool:
        return self.snap_check.isChecked()

    def is_image_item(self, item_data: dict[str, Any]) -> bool:
        return str(item_data.get("type", "")) == "image"

    @staticmethod
    def is_bound_field_item(item_data: dict[str, Any]) -> bool:
        return bool(str(item_data.get("field_binding", "")).strip())

    def is_free_item(self, item_data: dict[str, Any]) -> bool:
        return not self.is_bound_field_item(item_data)

    @staticmethod
    def field_category_for_item(item_data: dict[str, Any]) -> str:
        return "Dokumentfeld" if str(item_data.get("field_binding", "")).strip() else "Freies Element"

    @staticmethod
    def is_positions_table_item(item_data: dict[str, Any]) -> bool:
        return str(item_data.get("type", "")) == "table" or str(item_data.get("field_binding", "")) == "positions_table"

    @staticmethod
    def is_forced_safe_margin_item(item_data: dict[str, Any]) -> bool:
        return is_forced_safe_margin_binding(str(item_data.get("field_binding", "")))

    def item_respects_safe_margins(self, item_data: dict[str, Any]) -> bool:
        if self.is_forced_safe_margin_item(item_data):
            return True
        return bool(item_data.get("respect_safe_margins", True))

    def _refresh_display_projection(self, template: dict[str, Any]) -> None:
        visible_items = [item for item in template.get("items", []) if isinstance(item, dict) and item.get("visible", True)]
        planned = plan_projected_overlay_items(visible_items, template, allow_page_breaks=False)
        self._display_geometry_by_id = {
            str(item.get("id", "")): {
                "x_mm": float(item.get("x_mm", 0)),
                "y_mm": float(item.get("y_mm", 0)),
                "width_mm": float(item.get("width_mm", 10)),
                "height_mm": float(item.get("height_mm", 8)),
            }
            for item in planned
            if item.get("id")
        }

    def display_geometry_for_item(self, item_data: dict[str, Any]) -> dict[str, float]:
        item_id = str(item_data.get("id", ""))
        if item_id in self._display_geometry_by_id:
            return self._display_geometry_by_id[item_id]
        return project_overlay_item_geometry(item_data, self.current_template())

    def load_scene(self) -> None:
        template = self.current_template()
        self._load_template_settings(template)
        self.scene.clear()
        self.items_by_id.clear()
        self._refresh_display_projection(template)
        self.current_item = None
        scene_margin = 18
        page_rect = QRectF(0, 0, mm_to_scene(A4_WIDTH_MM), mm_to_scene(A4_HEIGHT_MM))
        self.scene.setSceneRect(page_rect.adjusted(-scene_margin, -scene_margin, scene_margin, scene_margin))
        self.scene.addRect(page_rect, QPen(QColor("#c8b6b6"), 1.2), QBrush(QColor("#ffffff"))).setZValue(-1000)
        self._draw_background(template, page_rect)
        if self.grid_check.isChecked():
            self._draw_grid()
        if template.get("show_safe_area_guides", True):
            self._draw_safe_area_guides(template)
        for item_data in sorted(template.get("items", []), key=lambda item: float(item.get("z_index", 10))):
            item = OverlayTemplateItem(item_data, self)
            self.scene.addItem(item)
            self.items_by_id[item_data["id"]] = item
        self.view.fitInView(self.scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
        self._set_properties_enabled(False)
        self._update_warning()

    def _load_template_settings(self, template: dict[str, Any]) -> None:
        self._updating_template_settings = True
        self.safe_margin_top_spin.setValue(float(template.get("safe_margin_top_mm", OVERLAY_DEFAULT_SAFE_MARGIN_TOP_MM)))
        self.safe_margin_bottom_spin.setValue(float(template.get("safe_margin_bottom_mm", OVERLAY_DEFAULT_SAFE_MARGIN_BOTTOM_MM)))
        self.safe_margin_left_spin.setValue(float(template.get("safe_margin_left_mm", OVERLAY_DEFAULT_SAFE_MARGIN_LEFT_MM)))
        self.safe_margin_right_spin.setValue(float(template.get("safe_margin_right_mm", OVERLAY_DEFAULT_SAFE_MARGIN_RIGHT_MM)))
        self.spacing_after_totals_spin.setValue(float(template.get("spacing_after_totals_mm", OVERLAY_DEFAULT_SPACING_AFTER_TOTALS_MM)))
        self.spacing_between_text_blocks_spin.setValue(float(template.get("spacing_between_text_blocks_mm", OVERLAY_DEFAULT_SPACING_BETWEEN_TEXT_BLOCKS_MM)))
        self.safe_area_guides_check.setChecked(bool(template.get("show_safe_area_guides", True)))
        self._updating_template_settings = False

    def _apply_template_settings(self) -> None:
        if self._updating_template_settings:
            return
        template = self.current_template()
        template["safe_margin_top_mm"] = self.safe_margin_top_spin.value()
        template["safe_margin_bottom_mm"] = self.safe_margin_bottom_spin.value()
        template["safe_margin_left_mm"] = self.safe_margin_left_spin.value()
        template["safe_margin_right_mm"] = self.safe_margin_right_spin.value()
        template["spacing_after_totals_mm"] = self.spacing_after_totals_spin.value()
        template["spacing_between_text_blocks_mm"] = self.spacing_between_text_blocks_spin.value()
        template["show_safe_area_guides"] = self.safe_area_guides_check.isChecked()
        self.dirty = True
        self.load_scene()

    def _draw_safe_area_guides(self, template: dict[str, Any]) -> None:
        try:
            top_mm = float(template.get("safe_margin_top_mm", OVERLAY_DEFAULT_SAFE_MARGIN_TOP_MM))
            bottom_mm = A4_HEIGHT_MM - float(template.get("safe_margin_bottom_mm", OVERLAY_DEFAULT_SAFE_MARGIN_BOTTOM_MM))
        except (TypeError, ValueError):
            return
        pen = QPen(QColor("#d98b8b"), 0.9, Qt.PenStyle.DashLine)
        text_color = QColor("#9a5454")
        for y_mm, label in [(top_mm, "Mindestabstand oben"), (bottom_mm, "Mindestabstand unten")]:
            line = self.scene.addLine(0, mm_to_scene(y_mm), mm_to_scene(A4_WIDTH_MM), mm_to_scene(y_mm), pen)
            line.setZValue(-820)
            text = QGraphicsTextItem(label)
            text.setDefaultTextColor(text_color)
            text.setFont(QFont("Arial", 7))
            text.setPos(mm_to_scene(2), mm_to_scene(y_mm) - 15)
            text.setZValue(-819)
            self.scene.addItem(text)
        try:
            left_mm = float(template.get("safe_margin_left_mm", OVERLAY_DEFAULT_SAFE_MARGIN_LEFT_MM))
            right_mm = A4_WIDTH_MM - float(template.get("safe_margin_right_mm", OVERLAY_DEFAULT_SAFE_MARGIN_RIGHT_MM))
        except (TypeError, ValueError):
            return
        for x_mm, label in [(left_mm, "Mindestabstand links"), (right_mm, "Mindestabstand rechts")]:
            line = self.scene.addLine(mm_to_scene(x_mm), 0, mm_to_scene(x_mm), mm_to_scene(A4_HEIGHT_MM), pen)
            line.setZValue(-820)
            text = QGraphicsTextItem(label)
            text.setDefaultTextColor(text_color)
            text.setFont(QFont("Arial", 7))
            text.setRotation(-90)
            text.setPos(mm_to_scene(x_mm) + 3, mm_to_scene(42))
            text.setZValue(-819)
            self.scene.addItem(text)

    def _draw_background(self, template: dict[str, Any], page_rect: QRectF) -> None:
        cache_path = Path(str(template.get("background_cache_image_path", "")))
        if cache_path.exists():
            pixmap = QPixmap(str(cache_path))
            if not pixmap.isNull():
                item = self.scene.addPixmap(pixmap.scaled(
                    int(page_rect.width()),
                    int(page_rect.height()),
                    Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                ))
                item.setPos(0, 0)
                item.setZValue(-950)
                return
        prompt = QGraphicsTextItem("Keine PDF-Vorlage importiert\nPDF-Vorlage importieren, dann Elemente darüber platzieren.")
        prompt.setDefaultTextColor(QColor("#8d6565"))
        prompt.setFont(QFont("Arial", 10))
        prompt.setTextWidth(mm_to_scene(120))
        prompt.setPos(mm_to_scene(45), mm_to_scene(125))
        prompt.setZValue(-900)
        self.scene.addItem(prompt)

    def _draw_grid(self) -> None:
        minor_pen = QPen(QColor("#f1e8e8"), 0.35)
        major_pen = QPen(QColor("#eadada"), 0.75)
        for x in range(0, int(A4_WIDTH_MM) + 1, int(GRID_MM)):
            line = self.scene.addLine(mm_to_scene(x), 0, mm_to_scene(x), mm_to_scene(A4_HEIGHT_MM), major_pen if x % 20 == 0 else minor_pen)
            line.setZValue(-850)
        for y in range(0, int(A4_HEIGHT_MM) + 1, int(GRID_MM)):
            line = self.scene.addLine(0, mm_to_scene(y), mm_to_scene(A4_WIDTH_MM), mm_to_scene(y), major_pen if y % 20 == 0 else minor_pen)
            line.setZValue(-850)

    def preview_text_for_item(self, item_data: dict[str, Any]) -> str:
        binding = str(item_data.get("field_binding", ""))
        if self.current_key() == "reminder":
            from app.services.reminder_service import DEFAULT_TEXTS, STAGES
            stage = self.reminder_preview_stage_combo.currentIndex()
            examples = {
                "document_title": STAGES[stage], "date_location": "22.05.2026",
                "document_number": "Rechnung: 425.235", "invoice_date": "Rechnungsdatum: 22.05.2026",
                "original_due_date": "Ursprünglich fällig: 06.06.2026", "outstanding_amount": "Offener Betrag: CHF 3’203.85",
                "reminder_due_date": "Zahlbar bis: 20.06.2026", "reminder_text": self.template_service.settings_repository.get(f"reminder_text_{stage}", DEFAULT_TEXTS[stage]),
                "payment_details": "Schweizer Musterbank | CH00 0000 0000 0000 0000 0",
            }
            if binding in examples:
                return examples[binding]
        title = "Rechnung 425.235" if self.current_key() == "invoice" else "Offerte OFF-2026-0001"
        if binding == "positions_table":
            return (
                "Bezeichnung | Menge | Einheit | Preis | Rabatt | Total\n"
                "Montagearbeit | 2.5 | Std. | 72.00 | 0% | 180.00\n"
                "Material | 1 | Stk. | 120.00 | 0% | 120.00\n"
                "Auto | 30 | km | 0.80 | 0% | 24.00"
            )
        static_text = str(item_data.get("static_text", ""))
        if static_text.strip():
            return static_text
        block_id = str(item_data.get("standard_text_id", ""))
        if block_id:
            text = self.template_service.text_content(block_id, "")
            if text.strip():
                return text
        examples = {
            "document_title": title,
            "document_number": "425.235" if self.current_key() == "invoice" else "OFF-2026-0001",
            "date_location": "Musterstadt, 22. Mai 2026",
            "customer_address": "Musterkunde AG\nBeispielstrasse 1\n8000 Musterstadt",
            "customer_name": "Musterkunde AG",
            "customer_number": "K-0001",
            "your_reference": "Ihre Referenz: Beispiel",
            "our_reference": "Unsere Referenz: Werkstatt",
            "project": "Projekt / Objekt: Musterprojekt",
            "references": "Ihre Referenz: Beispiel\nKundennummer: K-0001\nProjekt / Objekt: Musterprojekt",
            "intro_text": "Sehr geehrte Damen und Herren\nWir erlauben uns, Ihnen wie folgt in Rechnung zu stellen:",
            "closing_payment_text": "Zahlungskonditionen: Zahlbar rein netto innerhalb von 15 Tagen.\nBei Fragen stehen wir Ihnen gerne zur Verfügung.\n\nIch grüsse Sie freundlich",
            "footer_text": "Musterbetrieb Holz & Ausbau | Beispielweg 12 | 8000 Musterstadt\nSchweizer Musterbank | CH00 0000 0000 0000 0000 0",
            "company_name": "Musterbetrieb Holz & Ausbau",
            "company_address": "Musterbetrieb Holz & Ausbau\nInnenausbau und Reparaturen\nBeispielweg 12\n8000 Musterstadt\n+41 44 000 00 00\ninfo@example.invalid",
            "positions_table": "Bezeichnung | Menge | Einheit | Preis | Rabatt | Total\nMontagearbeit | 2.5 | Std. | 72.00 | 0% | 180.00\nMaterial | 1 | Stk. | 120.00 | 0% | 120.00\nAuto | 30 | km | 0.80 | 0% | 24.00",
            "totals_block": "Total exkl. MwSt  CHF 324.00\nZuzüglich MwSt 8.1%  CHF 26.25\nTotal inkl. MwSt  CHF 350.25",
        }
        return examples.get(binding, str(item_data.get("label", "Element")))

    def import_pdf_background(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, "PDF-Vorlage importieren", "", "PDF-Dateien (*.pdf)")
        if not filename:
            return
        path = Path(filename)
        if not path.exists():
            show_error(self, "Die ausgewählte PDF-Vorlage wurde nicht gefunden.")
            return
        cache_path = self._render_pdf_to_cache(path)
        if not cache_path:
            return
        template = self.current_template()
        template["background_pdf_path"] = str(path)
        template["background_cache_image_path"] = str(cache_path)
        template["background_page_index"] = 0
        template["mode"] = TEMPLATE_MODE_PDF_BACKGROUND
        self.dirty = True
        self.load_scene()

    def _render_pdf_to_cache(self, pdf_path: Path) -> Path | None:
        return self._render_pdf_to_cache_file(pdf_path, self.current_key(), show_errors=True)

    def _render_pdf_to_cache_file(self, pdf_path: Path, template_key: str, show_errors: bool) -> Path | None:
        document = QPdfDocument(self)
        error = document.load(str(pdf_path))
        if error != QPdfDocument.Error.None_:
            if show_errors:
                show_error(self, "Die PDF-Vorlage konnte nicht geladen werden.")
            return None
        if document.pageCount() < 1:
            if show_errors:
                show_error(self, "Die PDF-Vorlage enthält keine Seite.")
            return None
        page_size = document.pagePointSize(0)
        width_px = max(1, int(page_size.width() / 72 * BACKGROUND_DPI))
        height_px = max(1, int(page_size.height() / 72 * BACKGROUND_DPI))
        rendered = document.render(0, QSize(width_px, height_px), QPdfDocumentRenderOptions())
        if rendered.isNull():
            if show_errors:
                show_error(self, "Die PDF-Vorlage konnte nicht gerendert werden.")
            return None
        image = QImage(rendered.size(), QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.white)
        painter = QPainter(image)
        painter.drawImage(0, 0, rendered)
        painter.end()
        cache_dir = DATA_DIR / "template_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_path = cache_dir / f"pdf_vorlage_{template_key}_{uuid4().hex[:10]}.png"
        if not image.save(str(cache_path), "PNG"):
            if show_errors:
                show_error(self, "Die PDF-Vorlage konnte nicht gespeichert werden.")
            return None
        return cache_path

    def _repair_template_background_if_needed(self, key: str, template: dict[str, Any]) -> None:
        if key in self._background_repair_attempted:
            return
        cache_path = Path(str(template.get("background_cache_image_path", "")).strip())
        if self._background_cache_ok(cache_path, reject_dark=key == "invoice"):
            return
        self._background_repair_attempted.add(key)
        pdf_path = Path(str(template.get("background_pdf_path", "")).strip())
        rendered = self._render_pdf_to_cache_file(pdf_path, key, show_errors=False) if pdf_path.is_file() else None
        if rendered:
            template["background_cache_image_path"] = str(rendered)
            self.dirty = True
            return
        if key != "invoice":
            return
        offer = self.templates.get("offer")
        if not isinstance(offer, dict):
            return
        ensure_overlay_items(offer, "offer")
        offer_pdf = Path(str(offer.get("background_pdf_path", "")).strip())
        if offer_pdf.is_file():
            rendered = self._render_pdf_to_cache_file(offer_pdf, "invoice", show_errors=False)
            if rendered:
                template["background_pdf_path"] = str(offer_pdf)
                template["background_cache_image_path"] = str(rendered)
                self.dirty = True
                return
        offer_cache = Path(str(offer.get("background_cache_image_path", "")).strip())
        if self._background_cache_ok(offer_cache, reject_dark=False):
            template["background_pdf_path"] = str(offer_pdf) if offer_pdf.is_file() else str(template.get("background_pdf_path", ""))
            template["background_cache_image_path"] = str(offer_cache)
            self.dirty = True

    @staticmethod
    def _background_cache_ok(path: Path, reject_dark: bool) -> bool:
        if not path.is_file():
            return False
        if not reject_dark:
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

    def remove_background(self) -> None:
        if not confirm(self, "PDF-Hintergrund wirklich entfernen? Die platzierten Elemente bleiben erhalten."):
            return
        template = self.current_template()
        template["background_pdf_path"] = ""
        template["background_cache_image_path"] = ""
        self.dirty = True
        self.load_scene()

    def add_text_item(self) -> None:
        self._append_item(
            overlay_item(
                f"text_{uuid4().hex[:8]}",
                "Textfeld",
                "text",
                22,
                70,
                60,
                12,
                static_text="Neuer Text",
                z_index=self._next_z_index(),
                respect_safe_margins=False,
            )
        )

    def add_field_item(self) -> None:
        self.add_bound_field_item("document_title", FIELD_LABELS.get("document_title", "Dokumenttitel"))

    def add_bound_field_item(self, binding: str, label: str) -> None:
        if binding == "positions_table":
            self.add_table_item()
            return
        if binding == "totals_block":
            self.add_totals_item()
            return
        if self.select_existing_field(binding):
            return
        self._append_item(
            overlay_item(
                f"{binding}_{uuid4().hex[:8]}",
                label,
                "multiline_field" if binding in MULTILINE_FIELD_BINDINGS else "field",
                22,
                80,
                70,
                14,
                binding,
                standard_text_id=self._standard_text_id_for_binding(binding),
                z_index=self._next_z_index(),
                respect_safe_margins=True,
            )
        )

    def add_table_item(self) -> None:
        if self.select_existing_field("positions_table"):
            return
        self._append_item(
            overlay_item(
                f"table_{uuid4().hex[:8]}",
                "Positionstabelle",
                "table",
                18,
                155,
                174,
                66,
                "positions_table",
                font_size=8.0,
                show_intro_in_table=False,
                continuation_table_y_mm=22,
                z_index=self._next_z_index(),
                respect_safe_margins=True,
            )
        )

    def add_totals_item(self) -> None:
        if self.select_existing_field("totals_block"):
            return
        self._append_item(
            overlay_item(
                f"totals_{uuid4().hex[:8]}",
                "Totalblock",
                "totals",
                92,
                225,
                100,
                28,
                "totals_block",
                font_size=8.7,
                z_index=self._next_z_index(),
                respect_safe_margins=True,
            )
        )

    def select_existing_field(self, binding: str) -> bool:
        for item_data in self.current_template().get("items", []):
            if str(item_data.get("field_binding", "")) != binding:
                continue
            item = self.items_by_id.get(str(item_data.get("id", "")))
            if item:
                self.scene.clearSelection()
                item.setSelected(True)
                self.view.centerOn(item)
            self.warning_label.setText("Dieses Dokumentfeld ist bereits vorhanden.")
            self.warning_label.setStyleSheet("color: #ffb0b0;")
            return True
        return False

    def add_image_item(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, "Bild/Icon hinzufügen", "", "Bilder (*.png *.jpg *.jpeg)")
        if not filename:
            return
        if not Path(filename).exists():
            show_error(self, "Das ausgewählte Bild konnte nicht geladen werden.")
            return
        self._append_item(
            overlay_item(
                f"image_{uuid4().hex[:8]}",
                "Bild/Icon",
                "image",
                18,
                238,
                32,
                22,
                image_path=filename,
                z_index=self._next_z_index(),
                respect_safe_margins=False,
            )
        )

    def _append_item(self, item_data: dict[str, Any]) -> None:
        self.current_template().setdefault("items", []).append(item_data)
        self.dirty = True
        self.load_scene()
        item = self.items_by_id.get(item_data["id"])
        if item:
            item.setSelected(True)

    def delete_selected_item(self) -> None:
        if not self.current_item:
            show_error(self, "Bitte wählen Sie zuerst ein Element aus.")
            return
        if not confirm(self, "Möchten Sie das ausgewählte Element wirklich löschen?"):
            return
        item_id = str(self.current_item.item_data.get("id", ""))
        template = self.current_template()
        template["items"] = [item for item in template.get("items", []) if item.get("id") != item_id]
        self.dirty = True
        self.load_scene()

    def duplicate_selected_item(self) -> None:
        if not self.current_item:
            show_error(self, "Bitte wählen Sie zuerst ein Element aus.")
            return
        if self.is_bound_field_item(self.current_item.item_data):
            show_error(self, "Dokumentfelder können nicht dupliziert werden, weil jedes Dokumentfeld nur einmal vorkommen soll.")
            return
        copy = deepcopy(self.current_item.item_data)
        copy["id"] = f"{copy.get('type', 'item')}_{uuid4().hex[:8]}"
        copy["label"] = f"{copy.get('label', 'Element')} Kopie"
        copy["x_mm"] = min(A4_WIDTH_MM - float(copy.get("width_mm", 30)), float(copy.get("x_mm", 0)) + 5)
        copy["y_mm"] = min(A4_HEIGHT_MM - float(copy.get("height_mm", 8)), float(copy.get("y_mm", 0)) + 5)
        copy["z_index"] = self._next_z_index()
        self._append_item(copy)

    def bring_selected_forward(self) -> None:
        self._change_selected_z(self._next_z_index())

    def send_selected_backward(self) -> None:
        if not self.current_item:
            show_error(self, "Bitte wählen Sie zuerst ein Element aus.")
            return
        z_values = [int(item.get("z_index", 10)) for item in self.current_template().get("items", [])]
        self._change_selected_z((min(z_values) if z_values else 10) - 1)

    def _change_selected_z(self, z_index: int) -> None:
        if not self.current_item:
            show_error(self, "Bitte wählen Sie zuerst ein Element aus.")
            return
        self.current_item.item_data["z_index"] = int(z_index)
        self.current_item.setZValue(float(z_index))
        self.dirty = True

    def copy_template(self, source_key: str, target_key: str) -> None:
        if not confirm(self, "Möchten Sie die grafische Vorlage wirklich übernehmen? Die Zielvorlage wird ersetzt."):
            return
        self.templates[target_key] = deepcopy(self.templates[source_key])
        self.templates[target_key]["name"] = "Rechnungsvorlage" if target_key == "invoice" else "Offertenvorlage"
        ensure_overlay_items(self.templates[target_key], target_key)
        self.dirty = True
        self.load_scene()

    def choose_selected_image(self) -> None:
        if not self.current_item or not self.is_image_item(self.current_item.item_data):
            show_error(self, "Bitte wählen Sie zuerst ein Bild/Icon aus.")
            return
        filename, _ = QFileDialog.getOpenFileName(self, "Bild auswählen", "", "Bilder (*.png *.jpg *.jpeg)")
        if not filename:
            return
        if not Path(filename).exists():
            show_error(self, "Das ausgewählte Bild konnte nicht geladen werden.")
            return
        self.current_item.item_data["image_path"] = filename
        self.current_item.item_data["visible"] = True
        self.dirty = True
        self.current_item.set_from_item()
        self._load_properties()

    def clear_selected_image(self) -> None:
        if not self.current_item or not self.is_image_item(self.current_item.item_data):
            show_error(self, "Bitte wählen Sie zuerst ein Bild/Icon aus.")
            return
        self.current_item.item_data["image_path"] = ""
        self.dirty = True
        self.current_item.set_from_item()
        self._load_properties()

    def choose_color(self) -> None:
        current = QColor(self.color_edit.text().strip() or "#222222")
        color = QColorDialog.getColor(current, self, "Schriftfarbe wählen")
        if color.isValid():
            self.color_edit.setText(color.name())

    def _next_z_index(self) -> int:
        values = [int(item.get("z_index", 10)) for item in self.current_template().get("items", [])]
        return (max(values) if values else 10) + 1

    def _selection_changed(self) -> None:
        selected = [item for item in self.scene.selectedItems() if isinstance(item, OverlayTemplateItem)]
        self.current_item = selected[0] if selected else None
        self._load_properties()

    @staticmethod
    def _set_combo_value(combo: QComboBox, value: str) -> None:
        index = combo.findData(value)
        combo.setCurrentIndex(index if index >= 0 else 0)

    @staticmethod
    def _type_label(item: dict[str, Any]) -> str:
        item_type = str(item.get("type", "field"))
        labels = {
            "text": "Textfeld",
            "field": "Datenfeld",
            "multiline_field": "Mehrzeiliges Datenfeld",
            "table": "Positionstabelle",
            "totals": "Totalblock",
            "image": "Bild/Icon",
        }
        return labels.get(item_type, item_type)

    def _text_type_for_item(self, item: dict[str, Any]) -> str:
        block_id = str(item.get("standard_text_id", ""))
        binding = str(item.get("field_binding", ""))
        key = self.current_key()
        if block_id == f"{key}_intro" or binding == "intro_text":
            return "intro"
        if block_id == f"{key}_closing_payment" or binding == "closing_payment_text":
            return "closing_payment"
        if block_id == f"{key}_footer" or binding == "footer_text":
            return "footer"
        return "free" if item.get("type") == "text" else ""

    def _editable_text_for_item(self, item: dict[str, Any]) -> str:
        block_id = str(item.get("standard_text_id", ""))
        if block_id:
            return self.template_service.text_content(block_id, str(item.get("static_text", "")))
        return str(item.get("static_text", ""))

    def _apply_text_type_to_item(self, item: dict[str, Any], text_type: str) -> None:
        key = self.current_key()
        mapping = {
            "intro": ("intro_text", f"{key}_intro", "Einleitungstext"),
            "closing_payment": ("closing_payment_text", f"{key}_closing_payment", "Schlusstext / Zahlungskonditionen"),
            "footer": ("footer_text", f"{key}_footer", "Fusszeilentext"),
        }
        if text_type in mapping:
            binding, block_id, label = mapping[text_type]
            item["field_binding"] = binding
            item["standard_text_id"] = block_id
            if not str(item.get("label", "")).strip() or item.get("label") == "Textfeld":
                item["label"] = label
            if item.get("type") == "text":
                item["type"] = "multiline_field"
        elif text_type == "free":
            item["standard_text_id"] = ""

    def _standard_text_id_for_binding(self, binding: str) -> str:
        key = self.current_key()
        if key == "reminder":
            return ""
        if binding == "intro_text":
            return f"{key}_intro"
        if binding == "closing_payment_text":
            return f"{key}_closing_payment"
        if binding == "footer_text":
            return f"{key}_footer"
        return ""

    def _load_properties(self) -> None:
        self._updating_properties = True
        if not self.current_item:
            self._set_properties_enabled(False)
            self._updating_properties = False
            return
        item = self.current_item.item_data
        binding = str(item.get("field_binding", ""))
        self._set_properties_enabled(True)
        self.label_edit.setText(str(item.get("label", "")))
        self.type_label.setText(self._type_label(item))
        labels = REMINDER_FIELD_LABELS if self.current_key() == "reminder" else FIELD_LABELS
        self.document_field_label.setText(labels.get(binding, "-") if binding else "Freies Element")
        self.visible_check.setChecked(bool(item.get("visible", True)))
        forced_safe = self.is_forced_safe_margin_item(item)
        self.respect_safe_margins_check.setChecked(forced_safe or bool(item.get("respect_safe_margins", True)))
        self.respect_safe_margins_check.setEnabled(not forced_safe)
        self.respect_safe_margins_check.setToolTip(
            "Flow-Bereiche halten Mindestabstände immer ein."
            if forced_safe
            else "Wenn aktiv, wird dieses Element im PDF innerhalb des sicheren Seitenbereichs gehalten."
        )
        repeat_value = str(item.get("repeat_on_pages", "first") or "first")
        repeat_locked = binding in {"positions_table", "totals_block", "closing_payment_text"}
        self.repeat_on_pages_check.setChecked(repeat_value == "all")
        self.repeat_on_pages_check.setEnabled(not repeat_locked)
        self.repeat_on_pages_check.setToolTip(
            "Dieser Bereich wird vom PDF-Fluss automatisch behandelt."
            if repeat_locked
            else "Zeigt dieses Element auf jeder Folgeseite an derselben Position."
        )
        self.x_spin.setValue(float(item.get("x_mm", 0)))
        self.y_spin.setValue(float(item.get("y_mm", 0)))
        self.width_spin.setValue(float(item.get("width_mm", 10)))
        self.height_spin.setValue(float(item.get("height_mm", 8)))
        self.spacing_before_spin.setValue(float(item.get("spacing_before_mm", 0)))
        self.spacing_after_spin.setValue(float(item.get("spacing_after_mm", 0)))
        self.padding_spin.setValue(float(item.get("padding_mm", OVERLAY_DEFAULT_ITEM_PADDING_MM)))
        self.font_spin.setValue(float(item.get("font_size", 9)))
        self.color_edit.setText(str(item.get("color", "#222222")))
        self.align_combo.setCurrentText(str(item.get("alignment", "links")))
        self.bold_check.setChecked(bool(item.get("bold", False)))
        self._set_combo_value(self.text_type_combo, self._text_type_for_item(item))
        index = self.field_combo.findData(str(item.get("field_binding", "")))
        self.field_combo.setCurrentIndex(index if index >= 0 else 0)
        self.show_intro_in_table_check.setChecked(bool(item.get("show_intro_in_table", False)))
        self.continuation_table_y_spin.setValue(float(item.get("continuation_table_y_mm", 22.0)))
        self.static_text_edit.setPlainText(self._editable_text_for_item(item))
        self.image_path_edit.setText(str(item.get("image_path", "")))
        is_table = self.is_positions_table_item(item)
        is_image = self.is_image_item(item)
        can_edit_text = str(item.get("type", "")) == "text" or binding in STANDARD_TEXT_BINDINGS
        for widget in self.image_widgets:
            widget.setEnabled(is_image)
        for widget in self.table_widgets:
            widget.setEnabled(is_table)
        self.static_text_edit.setEnabled(can_edit_text and not is_image)
        for widget in [self.font_spin, self.color_edit, self.align_combo, self.bold_check]:
            widget.setEnabled(not is_image)
        self.text_type_combo.setEnabled(False)
        self.field_combo.setEnabled(False)
        self._updating_properties = False

    def _set_properties_enabled(self, enabled: bool) -> None:
        for widget in [
            self.label_edit,
            self.visible_check,
            self.x_spin,
            self.y_spin,
            self.width_spin,
            self.height_spin,
            self.spacing_before_spin,
            self.spacing_after_spin,
            self.padding_spin,
            self.font_spin,
            self.color_edit,
            self.align_combo,
            self.field_combo,
            self.static_text_edit,
            self.text_type_combo,
            self.bold_check,
            self.respect_safe_margins_check,
            self.repeat_on_pages_check,
            self.show_intro_in_table_check,
            self.continuation_table_y_spin,
        ]:
            widget.setEnabled(enabled)
        for widget in getattr(self, "image_widgets", []):
            widget.setEnabled(False)
        for widget in getattr(self, "table_widgets", []):
            widget.setEnabled(False)
        if not enabled:
            self.label_edit.clear()
            self.type_label.setText("-")
            self.document_field_label.setText("-")
            self.image_path_edit.clear()
            self.static_text_edit.clear()

    def _apply_property_changes(self) -> None:
        if self._updating_properties or not self.current_item:
            return
        item = self.current_item.item_data
        item["label"] = self.label_edit.text().strip() or "Element"
        item["visible"] = self.visible_check.isChecked()
        item["x_mm"] = self.x_spin.value()
        item["y_mm"] = self.y_spin.value()
        item["width_mm"] = max(4.0, self.width_spin.value())
        item["height_mm"] = max(3.0, self.height_spin.value())
        item["spacing_before_mm"] = self.spacing_before_spin.value()
        item["spacing_after_mm"] = self.spacing_after_spin.value()
        item["padding_mm"] = self.padding_spin.value()
        item["font_size"] = self.font_spin.value()
        item["bold"] = self.bold_check.isChecked()
        item["color"] = self.color_edit.text().strip() or "#222222"
        item["alignment"] = self.align_combo.currentText()
        binding = str(item.get("field_binding", ""))
        if self.is_forced_safe_margin_item(item):
            item["respect_safe_margins"] = True
        else:
            item["respect_safe_margins"] = self.respect_safe_margins_check.isChecked()
        if binding in {"positions_table", "totals_block", "closing_payment_text"}:
            item["repeat_on_pages"] = "all" if binding == "positions_table" else "last"
        elif self.repeat_on_pages_check.isChecked():
            item["repeat_on_pages"] = "all"
        else:
            item["repeat_on_pages"] = "first"
        if self.is_positions_table_item(item):
            item["field_binding"] = "positions_table"
            item["standard_text_id"] = ""
            item["show_intro_in_table"] = self.show_intro_in_table_check.isChecked()
            item["continuation_table_y_mm"] = self.continuation_table_y_spin.value()
        elif self.is_bound_field_item(item):
            binding = str(item.get("field_binding", ""))
            if binding in STANDARD_TEXT_BINDINGS:
                item["standard_text_id"] = self._standard_text_id_for_binding(binding)
        else:
            item["field_binding"] = ""
            item["standard_text_id"] = ""
        item["static_text"] = self.static_text_edit.toPlainText()
        self._refresh_display_projection(self.current_template())
        self.current_item.set_from_item()
        self.dirty = True
        self._update_warning()

    def item_geometry_changed(self, item: OverlayTemplateItem) -> None:
        if self._updating_properties:
            return
        self.dirty = True
        if item is self.current_item:
            self._load_properties()
        self._update_warning()

    def _update_warning(self) -> None:
        template = self.current_template()
        if self.current_key() == "reminder":
            bindings = {str(item.get("field_binding", "")) for item in template.get("items", []) if item.get("visible", True)}
            required = [("customer_address", "Empfängeradresse"), ("document_number", "Rechnungsnummer"),
                        ("outstanding_amount", "Offener Betrag"), ("reminder_text", "Mahntext")]
            missing = [label for binding, label in required if binding not in bindings]
            if missing:
                self.warning_label.setText("Hinweis: Diese wichtigen Bereiche fehlen: " + ", ".join(missing))
                self.warning_label.setStyleSheet("color: #ffd3a3;")
                return
        if not template.get("background_cache_image_path"):
            self.warning_label.setText("Hinweis: Es ist noch keine PDF-Hintergrundvorlage importiert.")
            self.warning_label.setStyleSheet("color: #ffd3a3;")
            return
        duplicate_labels = self._duplicate_bound_field_labels(template)
        if duplicate_labels:
            self.warning_label.setText("Hinweis: Einige Dokumentfelder sind mehrfach vorhanden. Bitte prüfen Sie die Vorlage.")
            self.warning_label.setStyleSheet("color: #ffd3a3;")
            return
        bindings = {str(item.get("field_binding", "")) for item in template.get("items", []) if item.get("visible", True)}
        required = [("customer_address", "Empfängeradresse"), ("document_number", "Rechnungsnummer"), ("outstanding_amount", "Offener Betrag"), ("reminder_text", "Mahntext")] if self.current_key() == "reminder" else [("customer_address", "Empfängeradresse"), ("positions_table", "Positionstabelle"), ("totals_block", "Totalblock")]
        missing = [label for binding, label in required if binding not in bindings]
        if missing:
            self.warning_label.setText("Hinweis: Diese wichtigen Bereiche fehlen: " + ", ".join(missing))
            self.warning_label.setStyleSheet("color: #ffd3a3;")
        elif self._has_safe_area_warning(template):
            self.warning_label.setText("Ein oder mehrere Elemente liegen ausserhalb des sicheren Seitenbereichs.")
            self.warning_label.setStyleSheet("color: #ffd3a3;")
        else:
            self.warning_label.clear()
            self.warning_label.setStyleSheet("")

    @staticmethod
    def _duplicate_bound_field_labels(template: dict[str, Any]) -> list[str]:
        counts: dict[str, int] = {}
        for item in template.get("items", []):
            if not isinstance(item, dict):
                continue
            binding = str(item.get("field_binding", "")).strip()
            if not binding:
                continue
            counts[binding] = counts.get(binding, 0) + 1
        return [FIELD_LABELS.get(binding, binding) for binding, count in counts.items() if count > 1]

    @staticmethod
    def _has_safe_area_warning(template: dict[str, Any]) -> bool:
        try:
            safe_top = float(template.get("safe_margin_top_mm", OVERLAY_DEFAULT_SAFE_MARGIN_TOP_MM))
            safe_bottom = A4_HEIGHT_MM - float(template.get("safe_margin_bottom_mm", OVERLAY_DEFAULT_SAFE_MARGIN_BOTTOM_MM))
            safe_left = float(template.get("safe_margin_left_mm", OVERLAY_DEFAULT_SAFE_MARGIN_LEFT_MM))
            safe_right = A4_WIDTH_MM - float(template.get("safe_margin_right_mm", OVERLAY_DEFAULT_SAFE_MARGIN_RIGHT_MM))
        except (TypeError, ValueError):
            return True
        for item in template.get("items", []):
            if not isinstance(item, dict) or not item.get("visible", True):
                continue
            if not bool(item.get("respect_safe_margins", True)) and not is_forced_safe_margin_binding(str(item.get("field_binding", ""))):
                continue
            if str(item.get("field_binding", "")) in {"footer_text", "company_address", "company_name"}:
                continue
            try:
                y = float(item.get("y_mm", 0))
                height = float(item.get("height_mm", 0))
                x = float(item.get("x_mm", 0))
                width = float(item.get("width_mm", 0))
            except (TypeError, ValueError):
                return True
            if y < safe_top or y + height > safe_bottom or x < safe_left or x + width > safe_right:
                return True
        return False

    def apply_to_templates(self) -> None:
        for key, template in self.templates.items():
            ensure_overlay_items(template, key)
            template["mode"] = TEMPLATE_MODE_PDF_BACKGROUND
            for item in template.get("items", []):
                block_id = str(item.get("standard_text_id", ""))
                if block_id not in STANDARD_TEXT_BLOCK_IDS:
                    continue
                content = str(item.get("static_text", ""))
                if not content.strip():
                    continue
                name, category = self._text_block_metadata(block_id)
                self.template_service.save_text_block(TextBlock(block_id, name, category, content))
                item["static_text"] = ""
        self.refresh_standard_text_previews()

    def refresh_standard_text_previews(self) -> None:
        for template in self.templates.values():
            for item in template.get("items", []):
                if not isinstance(item, dict):
                    continue
                if str(item.get("standard_text_id", "")) in STANDARD_TEXT_BLOCK_IDS:
                    item["static_text"] = ""
        self._refresh_display_projection(self.current_template())
        for item in self.items_by_id.values():
            if str(item.item_data.get("standard_text_id", "")) in STANDARD_TEXT_BLOCK_IDS:
                item.set_from_item()
        if self.current_item and str(self.current_item.item_data.get("standard_text_id", "")) in STANDARD_TEXT_BLOCK_IDS:
            self._load_properties()

    @staticmethod
    def _text_block_metadata(block_id: str) -> tuple[str, str]:
        mapping = {
            "invoice_intro": ("Rechnung Einleitung", "Rechnung"),
            "invoice_closing_payment": ("Rechnung Schlusstext / Zahlungskonditionen", "Rechnung"),
            "invoice_footer": ("Rechnung Fusszeilentext", "Rechnung"),
            "offer_intro": ("Offerte Einleitung", "Offerte"),
            "offer_closing_payment": ("Offerte Schlusstext / Zahlungskonditionen", "Offerte"),
            "offer_footer": ("Offerte Fusszeilentext", "Offerte"),
        }
        return mapping.get(block_id, (block_id, "Allgemein"))

    def reset_current_template(self) -> None:
        if not confirm(self, "Diese Vorlage wirklich auf das Standardlayout zurücksetzen?"):
            return
        key = self.current_key()
        current = self.current_template()
        self.templates[key] = default_reminder_template(self.template_service.templates()["invoice"]) if key == "reminder" else deepcopy(default_templates()[key])
        self.templates[key]["background_pdf_path"] = current.get("background_pdf_path", "")
        self.templates[key]["background_cache_image_path"] = current.get("background_cache_image_path", "")
        if key != "reminder":
            self.templates[key]["items"] = default_overlay_items(key)
        self.dirty = True
        self.load_scene()

    def _request_preview(self) -> None:
        document_type = "reminder" if self.current_key() == "reminder" else DOCUMENT_TYPE_INVOICE if self.current_key() == "invoice" else DOCUMENT_TYPE_OFFER
        self.preview_requested.emit(document_type)
