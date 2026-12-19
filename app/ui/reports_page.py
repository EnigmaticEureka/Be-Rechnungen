from __future__ import annotations

import csv
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from PySide6.QtCharts import QBarCategoryAxis, QBarSeries, QBarSet, QChart, QChartView, QPieSeries, QStackedBarSeries, QValueAxis
from PySide6.QtCore import QDate, QMargins, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QPainter
from PySide6.QtWidgets import QToolTip
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTabWidget,
    QTableWidget,
    QVBoxLayout,
    QSizePolicy,
    QWidget,
)

from app.models.entities import DOCUMENT_TYPE_INVOICE, DOCUMENT_TYPE_OFFER
from app.services.reporting_service import ReportDocumentRow, ReportFilters, ReportResult
from app.ui.icons import apply_window_icon
from app.ui.pdf_actions import show_pdf_saved_actions
from app.ui.table_utils import (
    apply_current_sort,
    configure_table,
    install_enter_to_open,
    install_table_context_menu,
    resize_columns_to_contents_once,
    selected_row_id,
    select_row_by_id,
    set_row_id,
    set_sort_value,
)
from app.ui.widgets import AppContext, make_page_title, money_item, readonly_item, scrollable_panel, show_error, show_info
from app.utils.money import format_chf


class ReportChartView(QChartView):
    def __init__(self, owner: ReportsPage | None = None) -> None:
        super().__init__()
        self._reports_owner = owner
        self._generic_tooltip = ""
        self._bar_tooltip_active = False

    def set_generic_tooltip(self, text: str) -> None:
        self._generic_tooltip = text
        if not self._bar_tooltip_active:
            self.setToolTip(text)

    def set_bar_tooltip_active(self, active: bool) -> None:
        self._bar_tooltip_active = active
        self.setToolTip("" if active else self._generic_tooltip)

    def mouseDoubleClickEvent(self, event) -> None:  # type: ignore[override]
        if self._reports_owner is not None:
            self._reports_owner.open_chart_popout(self)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class ReportsPage(QWidget):
    status_message = Signal(str)
    open_document_requested = Signal(int)

    def __init__(self, context: AppContext) -> None:
        super().__init__()
        self.context = context
        self.result: ReportResult | None = None
        self.metric_labels: dict[str, QLabel] = {}
        self._setup_ui()
        self.range_combo.setCurrentIndex(max(0, self.range_combo.findData("year")))

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 24)
        root.addWidget(make_page_title("Auswertungen", "Umsatz, offene Rechnungen, bezahlte Rechnungen und Offerten im Überblick."))

        filters = QHBoxLayout()
        self.from_date = QDateEdit()
        self.from_date.setCalendarPopup(True)
        self.from_date.setToolTip("Zeigt Dokumente ab diesem Dokumentdatum einschliesslich an.")
        self.from_date.setAccessibleName("Auswertung ab Datum")
        self.to_date = QDateEdit()
        self.to_date.setCalendarPopup(True)
        self.to_date.setToolTip("Zeigt Dokumente bis zu diesem Dokumentdatum einschliesslich an.")
        self.to_date.setAccessibleName("Auswertung bis Datum")
        for widget in [self.from_date, self.to_date]:
            widget.dateChanged.connect(self.refresh)
        filters.addWidget(QLabel("Von"))
        filters.addWidget(self.from_date)
        filters.addWidget(QLabel("Bis"))
        filters.addWidget(self.to_date)

        self.range_combo = QComboBox()
        self.range_combo.setToolTip("Wählt einen vordefinierten Zeitraum für das Dokumentdatum.")
        self.range_combo.setAccessibleName("Zeitraum auswählen")
        self.range_combo.addItem("Dieser Monat", "month")
        self.range_combo.addItem("Dieses Quartal", "quarter")
        self.range_combo.addItem("Dieses Jahr", "year")
        self.range_combo.addItem("Letzte 12 Monate", "12m")
        self.range_combo.currentIndexChanged.connect(lambda: self._set_quick_range(self.range_combo.currentData()))
        filters.addWidget(self.range_combo)

        self.type_combo = QComboBox()
        self.type_combo.setToolTip("Filtert nach Rechnungen, Offerten oder allen Dokumenten.")
        self.type_combo.setAccessibleName("Dokumenttyp filtern")
        self.type_combo.addItem("Alle Dokumente", "all")
        self.type_combo.addItem("Rechnungen", DOCUMENT_TYPE_INVOICE)
        self.type_combo.addItem("Offerten", DOCUMENT_TYPE_OFFER)
        self.type_combo.currentIndexChanged.connect(self.refresh)
        filters.addWidget(self.type_combo)

        self.status_combo = QComboBox()
        self.status_combo.setToolTip("Filtert Dokumente nach Status. Die Rechnungsfilter Offen, Bezahlt und Überfällig gelten für Rechnungen.")
        self.status_combo.setAccessibleName("Status filtern")
        self.status_combo.addItem("Alle Status", "all")
        self.status_combo.addItem("Offen", "open")
        self.status_combo.addItem("Bezahlt", "paid")
        self.status_combo.addItem("Überfällig", "overdue")
        self.status_combo.addItem("Entwurf", "draft")
        self.status_combo.currentIndexChanged.connect(self.refresh)
        filters.addWidget(self.status_combo)

        self.customer_combo = QComboBox()
        self.customer_combo.setToolTip("Filtert die Auswertung nach einem Kunden oder zeigt alle Kunden.")
        self.customer_combo.setAccessibleName("Kunde filtern")
        self.customer_combo.currentIndexChanged.connect(self.refresh)
        filters.addWidget(self.customer_combo, 1)

        self.archived_check = QCheckBox("Archivierte einbeziehen")
        self.archived_check.setToolTip("Bezieht archivierte Dokumente in die Auswertung ein.")
        self.archived_check.toggled.connect(self.refresh)
        filters.addWidget(self.archived_check)
        root.addLayout(filters)

        actions = QHBoxLayout()
        csv_button = QPushButton("CSV exportieren")
        csv_button.clicked.connect(self.export_csv)
        pdf_button = QPushButton("PDF-Bericht exportieren")
        pdf_button.setObjectName("primaryButton")
        pdf_button.clicked.connect(self.export_pdf_report)
        actions.addStretch()
        actions.addWidget(csv_button)
        actions.addWidget(pdf_button)
        root.addLayout(actions)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(14)

        metrics = QGridLayout()
        metrics.setSpacing(10)
        metric_specs = [
            ("revenue_excl", "Umsatz exkl. MwSt"),
            ("revenue_incl", "Umsatz inkl. MwSt"),
            ("vat", "MwSt"),
            ("open", "Offene Rechnungen"),
            ("paid", "Bezahlte Rechnungen"),
            ("overdue", "Überfällige Rechnungen"),
            ("offer_value", "Offertenwert"),
            ("accepted_offers", "Angenommene Offerten"),
        ]
        for index, (key, label) in enumerate(metric_specs):
            metrics.addWidget(self._metric_card(key, label), index // 4, index % 4)
        content_layout.addLayout(metrics)

        charts = QGridLayout()
        charts.setSpacing(12)
        self.revenue_chart = self._chart_view()
        self.customer_chart = self._chart_view()
        self.invoice_status_chart = self._chart_view()
        self.offer_status_chart = self._chart_view()
        charts.addWidget(self.revenue_chart, 0, 0)
        charts.addWidget(self.customer_chart, 0, 1)
        charts.addWidget(self.invoice_status_chart, 1, 0)
        charts.addWidget(self.offer_status_chart, 1, 1)
        content_layout.addLayout(charts)

        self.empty_label = QLabel("Für diesen Zeitraum wurden keine passenden Daten gefunden.")
        self.empty_label.setObjectName("mutedLabel")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        content_layout.addWidget(self.empty_label)

        self.tabs = QTabWidget()
        self.customer_table = self._table(["Kunde", "Rechnungen", "Umsatz exkl. MwSt", "Umsatz inkl. MwSt"], document_table=False)
        self.open_table = self._table(["Nummer", "Datum", "Fällig", "Kunde", "Status", "Total exkl.", "Total inkl."])
        self.paid_table = self._table(["Nummer", "Datum", "Fällig", "Kunde", "Status", "Total exkl.", "Total inkl."])
        self.overdue_table = self._table(["Nummer", "Datum", "Fällig", "Kunde", "Status", "Total exkl.", "Total inkl."])
        self.offers_table = self._table(["Nummer", "Datum", "Kunde", "Status", "Projekt", "Wert exkl.", "Wert inkl."])
        self.tabs.addTab(self.customer_table, "Umsatz pro Kunde")
        self.tabs.addTab(self.open_table, "Offene Rechnungen")
        self.tabs.addTab(self.paid_table, "Bezahlte Rechnungen")
        self.tabs.addTab(self.overdue_table, "Überfällige Rechnungen")
        self.tabs.addTab(self.offers_table, "Offertenübersicht")
        self.tabs.setMinimumHeight(330)
        self.tabs.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        content_layout.addWidget(self.tabs, 1)
        root.addWidget(scrollable_panel(content), 1)

    def _metric_card(self, key: str, title: str) -> QWidget:
        frame = QFrame()
        frame.setObjectName("sectionFrame")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(12, 10, 12, 12)
        title_label = QLabel(title)
        title_label.setObjectName("subtleLabel")
        value_label = QLabel("-")
        value_label.setObjectName("sectionHeading")
        tooltips = {
            "revenue_excl": "Summe der berücksichtigten Rechnungen ohne MwSt. Entwürfe und stornierte Rechnungen sind ausgeschlossen; Zahlungen werden nicht ausgewertet.",
            "revenue_incl": "Summe der berücksichtigten Rechnungen inklusive MwSt. Entwürfe und stornierte Rechnungen sind ausgeschlossen; Zahlungen werden nicht ausgewertet.",
            "vat": "MwSt der berücksichtigten Rechnungen; keine Auswertung der Zahlungseingänge.",
            "open": "Anzahl Rechnungen mit Status Offen, Teilbezahlt oder Überfällig; kein ausstehender Restbetrag.",
            "paid": "Anzahl Rechnungen mit Status Bezahlt; kein separat berechneter Zahlungseingang.",
            "overdue": "Anzahl überfälliger Rechnungen aufgrund ihres Status oder eines vergangenen Fälligkeitsdatums; bezahlte, stornierte und Entwurfsrechnungen sind ausgeschlossen.",
            "offer_value": "Gesamtwert der berücksichtigten Offerten ausser Entwürfen, inklusive MwSt.",
            "accepted_offers": "Anzahl Offerten mit Status Angenommen.",
        }
        if key in tooltips:
            for widget in (frame, title_label, value_label):
                widget.setToolTip(tooltips[key])
            value_label.setAccessibleName(title)
            value_label.setAccessibleDescription(tooltips[key])
        layout.addWidget(title_label)
        layout.addWidget(value_label)
        self.metric_labels[key] = value_label
        return frame

    def _chart_view(self) -> QChartView:
        view = ReportChartView(self)
        view.setRenderHint(QPainter.RenderHint.Antialiasing)
        view.setMinimumHeight(240)
        view.set_generic_tooltip("Doppelklick öffnet das Diagramm vergrössert.")
        view.setChart(QChart())
        return view

    def _table(self, headers: list[str], document_table: bool = True) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        for column, title in enumerate(headers):
            if title.startswith(("Total ", "Wert ")):
                table.horizontalHeaderItem(column).setToolTip("Gesamtbetrag des Dokuments; bereits geleistete Zahlungen sind nicht abgezogen.")
            elif title.startswith("Umsatz "):
                table.horizontalHeaderItem(column).setToolTip("Summe der berücksichtigten Rechnungsbeträge, nicht der Zahlungseingänge.")
        table.setMinimumHeight(280)
        table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        configure_table(table, stretch_columns=(3 if document_table else 0,), sortable=True, adjustable=True)
        if document_table:
            table.doubleClicked.connect(self.open_selected_document)
            install_enter_to_open(table, self.open_selected_document)
            install_table_context_menu(table, lambda current_table=table: self._context_actions(current_table))
        return table

    def _set_quick_range(self, mode: str) -> None:
        today = date.today()
        if mode == "month":
            start = date(today.year, today.month, 1)
        elif mode == "quarter":
            start = date(today.year, ((today.month - 1) // 3) * 3 + 1, 1)
        elif mode == "12m":
            start = today - timedelta(days=365)
        else:
            start = date(today.year, 1, 1)
        from_blocker = QSignalBlocker(self.from_date)
        to_blocker = QSignalBlocker(self.to_date)
        self.from_date.setDate(QDate(start.year, start.month, start.day))
        self.to_date.setDate(QDate(today.year, today.month, today.day))
        del from_blocker
        del to_blocker
        self.refresh()

    def refresh(self) -> None:
        self._refresh_customer_filter()
        filters = self._filters()
        if filters.start_date > filters.end_date:
            self.status_message.emit("Der Zeitraum ist ungültig.")
            return
        self.result = self.context.reporting_service.build_report(filters)
        self._update_metrics(self.result)
        self._update_charts(self.result)
        self._update_tables(self.result)
        has_data = any(
            [
                self.result.revenue_by_customer,
                self.result.open_invoices,
                self.result.paid_invoices,
                self.result.overdue_invoices,
                self.result.offers,
            ]
        )
        self.empty_label.setVisible(not has_data)
        self.status_message.emit("Auswertungen aktualisiert.")

    def _refresh_customer_filter(self) -> None:
        current = self.customer_combo.currentData()
        blocker = QSignalBlocker(self.customer_combo)
        self.customer_combo.clear()
        self.customer_combo.addItem("Alle Kunden", None)
        selected_index = 0
        for index, customer in enumerate(self.context.customers.list(), start=1):
            self.customer_combo.addItem(" ".join(customer.display_name.splitlines()), customer.id)
            if customer.id == current:
                selected_index = index
        self.customer_combo.setCurrentIndex(selected_index)
        del blocker

    def _filters(self) -> ReportFilters:
        return ReportFilters(
            start_date=self.from_date.date().toPython(),
            end_date=self.to_date.date().toPython(),
            document_type=self.type_combo.currentData() or "all",
            status=self.status_combo.currentData() or "all",
            customer_id=self.customer_combo.currentData(),
            include_archived=self.archived_check.isChecked(),
        )

    def _update_metrics(self, result: ReportResult) -> None:
        summary = result.summary
        values = {
            "revenue_excl": format_chf(summary.revenue_excl_vat),
            "revenue_incl": format_chf(summary.revenue_incl_vat),
            "vat": format_chf(summary.vat_total),
            "open": str(summary.open_invoices),
            "paid": str(summary.paid_invoices),
            "overdue": str(summary.overdue_invoices),
            "offer_value": format_chf(summary.offer_value),
            "accepted_offers": str(summary.accepted_offers),
        }
        for key, value in values.items():
            self.metric_labels[key].setText(value)

    def _update_charts(self, result: ReportResult) -> None:
        self._set_bar_chart(
            self.revenue_chart,
            "Umsatz pro Zeitraum",
            [point.label for point in result.revenue_trend],
            [point.amount for point in result.revenue_trend],
            multi_color=False,
        )
        top_customers = result.revenue_by_customer[:8]
        self._set_bar_chart(
            self.customer_chart,
            "Umsatz nach Kunde",
            [item.customer_name for item in top_customers],
            [item.subtotal_excl_vat for item in top_customers],
            multi_color=True,
        )
        self._set_pie_chart(self.invoice_status_chart, "Rechnungsstatus", result.invoice_status_counts)
        self._set_pie_chart(self.offer_status_chart, "Offerten-Pipeline", result.offer_status_counts)

    def _set_bar_chart(self, view: QChartView, title: str, categories: list[str], values: list[Decimal], multi_color: bool = False) -> None:
        chart = QChart()
        chart.setTitle(title)
        chart.setAnimationOptions(QChart.AnimationOption.SeriesAnimations)
        chart.setDropShadowEnabled(True)
        chart.setMargins(QMargins(10, 10, 10, 34))
        if not categories:
            categories = ["Keine Daten"]
            values = [Decimal("0.00")]
        tooltip_values = list(zip(categories, values))
        colors = self._chart_colors()
        if multi_color:
            series = QStackedBarSeries()
            for index, (category, value) in enumerate(zip(categories, values)):
                bar_set = QBarSet(self._short_label(category))
                for value_index in range(len(values)):
                    bar_set.append(float(value) if value_index == index else 0.0)
                bar_set.setColor(colors[index % len(colors)])
                series.append(bar_set)
                bar_set.hovered.connect(
                    lambda hovered, value_index, label=category, amount=value, chart_view=view: self._show_bar_tooltip(
                        chart_view, hovered, label, amount
                    )
                )
            chart.legend().hide()
        else:
            series = QBarSeries()
            bar_set = QBarSet(title)
            bar_set.setColor(QColor("#B72A2A"))
            for value in values:
                bar_set.append(float(value))
            series.append(bar_set)
            series.hovered.connect(
                lambda hovered, index, _, chart_view=view: self._show_indexed_bar_tooltip(chart_view, hovered, index, tooltip_values)
            )
            chart.legend().hide()
        chart.addSeries(series)
        axis_x = QBarCategoryAxis()
        axis_x.append([self._short_label(category) for category in categories])
        axis_x.setLabelsAngle(-35)
        axis_x.setTruncateLabels(False)
        axis_y = QValueAxis()
        maximum = max([float(value) for value in values] + [1.0])
        axis_y.setRange(0, maximum * 1.15)
        axis_y.setLabelFormat("%.0f")
        chart.addAxis(axis_x, Qt.AlignmentFlag.AlignBottom)
        chart.addAxis(axis_y, Qt.AlignmentFlag.AlignLeft)
        series.attachAxis(axis_x)
        series.attachAxis(axis_y)
        self._set_chart_metadata(view, "bar", title, categories, values, multi_color)
        self._set_view_generic_tooltip(view, self._chart_tooltip(tooltip_values, include_popout_hint=self._supports_chart_popout(view)))
        view.setChart(chart)

    def _set_pie_chart(self, view: QChartView, title: str, values: dict[str, int]) -> None:
        chart = QChart()
        chart.setTitle(title)
        chart.setDropShadowEnabled(True)
        chart.setAnimationOptions(QChart.AnimationOption.SeriesAnimations)
        series = QPieSeries()
        if not values:
            series.append("Keine Daten", 1)
        else:
            for label, value in values.items():
                series.append(label, value)
        colors = self._chart_colors()
        for index, slice_item in enumerate(series.slices()):
            slice_item.setBrush(QColor(colors[index % len(colors)]))
            slice_item.setLabelVisible(True)
        chart.addSeries(series)
        chart.legend().setAlignment(Qt.AlignmentFlag.AlignBottom)
        self._set_chart_metadata(view, "pie", title, [], [], False, values)
        self._set_view_generic_tooltip(view, self._pie_tooltip(values, include_popout_hint=self._supports_chart_popout(view)))
        view.setChart(chart)

    @staticmethod
    def _short_label(value: str) -> str:
        return value if len(value) <= 12 else value[:12] + ".."

    def _set_chart_metadata(
        self,
        view: QChartView,
        kind: str,
        title: str,
        categories: list[str],
        values: list[Decimal],
        multi_color: bool,
        pie_values: dict[str, int] | None = None,
    ) -> None:
        view._report_chart_kind = kind  # type: ignore[attr-defined]
        view._report_chart_title = title  # type: ignore[attr-defined]
        view._report_chart_categories = list(categories)  # type: ignore[attr-defined]
        view._report_chart_values = list(values)  # type: ignore[attr-defined]
        view._report_chart_multi_color = multi_color  # type: ignore[attr-defined]
        view._report_chart_pie_values = dict(pie_values or {})  # type: ignore[attr-defined]

    def _supports_chart_popout(self, view: QChartView) -> bool:
        return isinstance(view, ReportChartView) and view._reports_owner is not None

    def _set_view_generic_tooltip(self, view: QChartView, text: str) -> None:
        if isinstance(view, ReportChartView):
            view.set_generic_tooltip(text)
        else:
            view.setToolTip(text)

    def _chart_tooltip(self, values: list[tuple[str, Decimal]], include_popout_hint: bool) -> str:
        lines = ["Doppelklick öffnet das Diagramm vergrössert."] if include_popout_hint else []
        if values:
            if lines:
                lines.append("")
            lines.extend(f"{label}: {format_chf(amount)}" for label, amount in values)
        return "\n".join(lines) if lines else "Keine Daten"

    def _pie_tooltip(self, values: dict[str, int], include_popout_hint: bool) -> str:
        lines = ["Doppelklick öffnet das Diagramm vergrössert."] if include_popout_hint else []
        if values:
            if lines:
                lines.append("")
            lines.extend(f"{label}: {value}" for label, value in values.items())
        return "\n".join(lines) if lines else "Keine Daten"

    def open_chart_popout(self, source_view: QChartView) -> None:
        kind = getattr(source_view, "_report_chart_kind", None)
        title = getattr(source_view, "_report_chart_title", "Diagramm")
        if not kind:
            return
        dialog = QDialog(self)
        apply_window_icon(dialog)
        dialog.setWindowTitle(title)
        dialog.resize(920, 640)
        layout = QVBoxLayout(dialog)
        chart_view = ReportChartView()
        chart_view.setRenderHint(QPainter.RenderHint.Antialiasing)
        chart_view.setMinimumSize(820, 520)
        if kind == "bar":
            self._set_bar_chart(
                chart_view,
                title,
                list(getattr(source_view, "_report_chart_categories", [])),
                list(getattr(source_view, "_report_chart_values", [])),
                bool(getattr(source_view, "_report_chart_multi_color", False)),
            )
        else:
            self._set_pie_chart(chart_view, title, dict(getattr(source_view, "_report_chart_pie_values", {})))
        layout.addWidget(chart_view, 1)
        buttons = QHBoxLayout()
        close_button = QPushButton("Schliessen")
        close_button.clicked.connect(dialog.accept)
        buttons.addStretch()
        buttons.addWidget(close_button)
        layout.addLayout(buttons)
        dialog.exec()

    def _show_indexed_bar_tooltip(self, view: QChartView, hovered: bool, index: int, values: list[tuple[str, Decimal]]) -> None:
        if not hovered or index < 0 or index >= len(values):
            self._show_bar_tooltip(view, False, "", Decimal("0.00"))
            return
        label, amount = values[index]
        self._show_bar_tooltip(view, True, label, amount)

    def _show_bar_tooltip(self, view: QChartView, hovered: bool, label: str, amount: Decimal) -> None:
        if isinstance(view, ReportChartView):
            view.set_bar_tooltip_active(hovered)
        if hovered:
            QToolTip.showText(QCursor.pos(), f"{label}\n{format_chf(amount)}", view)
        else:
            QToolTip.hideText()

    @staticmethod
    def _chart_colors() -> list[QColor]:
        return [
            QColor("#B72A2A"),
            QColor("#7A3034"),
            QColor("#D23A32"),
            QColor("#5B171B"),
            QColor("#A85B61"),
            QColor("#C8796F"),
            QColor("#6E4B4D"),
            QColor("#E09A93"),
        ]

    def _update_tables(self, result: ReportResult) -> None:
        self._fill_customer_table(result.revenue_by_customer)
        self._fill_document_table(self.open_table, result.open_invoices, offer=False)
        self._fill_document_table(self.paid_table, result.paid_invoices, offer=False)
        self._fill_document_table(self.overdue_table, result.overdue_invoices, offer=False)
        self._fill_document_table(self.offers_table, result.offers, offer=True)

    def _fill_customer_table(self, rows) -> None:
        self.customer_table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            values = [
                (row.customer_name, row.customer_name.casefold()),
                (str(row.invoice_count), row.invoice_count),
            ]
            for column, (text, sort_value) in enumerate(values):
                item = readonly_item(text)
                set_sort_value(item, sort_value)
                self.customer_table.setItem(row_index, column, item)
            self.customer_table.setItem(row_index, 2, money_item(row.subtotal_excl_vat))
            self.customer_table.setItem(row_index, 3, money_item(row.total_incl_vat))
        resize_columns_to_contents_once(self.customer_table)
        apply_current_sort(self.customer_table)

    def _fill_document_table(self, table: QTableWidget, rows: list[ReportDocumentRow], offer: bool) -> None:
        selected_id = selected_row_id(table)
        table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            if offer:
                values = [
                    (row.number, row.number.casefold()),
                    (row.date.strftime("%d.%m.%Y"), row.date.toordinal()),
                    (row.customer_name, row.customer_name.casefold()),
                    (row.status, row.status.casefold()),
                    (row.project, row.project.casefold()),
                ]
            else:
                values = [
                    (row.number, row.number.casefold()),
                    (row.date.strftime("%d.%m.%Y"), row.date.toordinal()),
                    (row.due_date.strftime("%d.%m.%Y") if row.due_date else "-", row.due_date.toordinal() if row.due_date else 0),
                    (row.customer_name, row.customer_name.casefold()),
                    (row.status, row.status.casefold()),
                ]
            for column, (text, sort_value) in enumerate(values):
                item = readonly_item(text)
                set_sort_value(item, sort_value)
                table.setItem(row_index, column, item)
            set_row_id(table, row_index, row.document_id)
            table.setItem(row_index, table.columnCount() - 2, money_item(row.subtotal_excl_vat))
            table.setItem(row_index, table.columnCount() - 1, money_item(row.total_incl_vat))
        resize_columns_to_contents_once(table)
        apply_current_sort(table)
        if not select_row_by_id(table, selected_id) and rows:
            table.selectRow(0)

    def open_selected_document(self) -> None:
        table = self.sender() if isinstance(self.sender(), QTableWidget) else self.tabs.currentWidget()
        if isinstance(table, QTableWidget):
            document_id = selected_row_id(table)
            if document_id:
                self.open_document_requested.emit(document_id)

    def _context_actions(self, table: QTableWidget):
        has_selection = selected_row_id(table) is not None
        return [("Dokument öffnen", lambda current_table=table: self._open_from_table(current_table), has_selection)]

    def _open_from_table(self, table: QTableWidget) -> None:
        document_id = selected_row_id(table)
        if document_id:
            self.open_document_requested.emit(document_id)

    def export_csv(self) -> None:
        table = self.tabs.currentWidget()
        if not isinstance(table, QTableWidget):
            return
        filename, _ = QFileDialog.getSaveFileName(self, "Auswertung als CSV exportieren", "auswertung.csv", "CSV-Dateien (*.csv)")
        if not filename:
            return
        path = Path(filename)
        if path.suffix.lower() != ".csv":
            path = path.with_suffix(".csv")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("w", newline="", encoding="utf-8-sig") as handle:
                writer = csv.writer(handle, delimiter=";")
                writer.writerow([table.horizontalHeaderItem(column).text() for column in range(table.columnCount())])
                for row in range(table.rowCount()):
                    writer.writerow([table.item(row, column).text() if table.item(row, column) else "" for column in range(table.columnCount())])
            show_info(self, f"CSV wurde gespeichert.\n\n{path}")
        except Exception as exc:
            show_error(self, f"CSV konnte nicht gespeichert werden.\n\n{exc}", "CSV-Export")

    def export_pdf_report(self) -> None:
        if not self.result:
            self.refresh()
        filename, _ = QFileDialog.getSaveFileName(self, "PDF-Bericht speichern", "auswertungen.pdf", "PDF-Dateien (*.pdf)")
        if not filename:
            return
        path = Path(filename)
        if path.suffix.lower() != ".pdf":
            path = path.with_suffix(".pdf")
        try:
            self._write_pdf_report(path)
            show_pdf_saved_actions(self, path, "PDF-Bericht gespeichert")
        except Exception as exc:
            show_error(self, f"PDF-Bericht konnte nicht gespeichert werden.\n\n{exc}", "PDF-Bericht")

    def _write_pdf_report(self, path: Path) -> None:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

        if not self.result:
            raise RuntimeError("Keine Auswertung vorhanden.")
        path.parent.mkdir(parents=True, exist_ok=True)
        styles = getSampleStyleSheet()
        document = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=16 * mm, bottomMargin=16 * mm)
        elements = [
            Paragraph("Auswertungen", styles["Title"]),
            Paragraph(self._filter_summary(), styles["Normal"]),
            Spacer(1, 6 * mm),
            self._pdf_table(
                ["Kennzahl", "Wert"],
                [
                    ["Umsatz exkl. MwSt", self._pdf_money(self.result.summary.revenue_excl_vat)],
                    ["Umsatz inkl. MwSt", self._pdf_money(self.result.summary.revenue_incl_vat)],
                    ["MwSt", self._pdf_money(self.result.summary.vat_total)],
                    ["Offene Rechnungen", str(self.result.summary.open_invoices)],
                    ["Bezahlte Rechnungen", str(self.result.summary.paid_invoices)],
                    ["Überfällige Rechnungen", str(self.result.summary.overdue_invoices)],
                    ["Offertenwert", self._pdf_money(self.result.summary.offer_value)],
                    ["Angenommene Offerten", str(self.result.summary.accepted_offers)],
                ],
                TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#5B171B")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#D7B9B6")),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ]),
            ),
            Spacer(1, 6 * mm),
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            for name, chart in [
                ("umsatz", self.revenue_chart),
                ("kunden", self.customer_chart),
                ("rechnungen", self.invoice_status_chart),
                ("offerten", self.offer_status_chart),
            ]:
                chart_path = Path(temp_dir) / f"{name}.png"
                chart.grab().save(str(chart_path))
                elements.append(Image(str(chart_path), width=170 * mm, height=75 * mm))
                elements.append(Spacer(1, 4 * mm))
            elements.extend(self._pdf_table_sections(styles))
            document.build(elements)

    def _pdf_table_sections(self, styles) -> list:
        from reportlab.lib.units import mm
        from reportlab.platypus import Paragraph, Spacer

        sections = [
            ("Umsatz pro Kunde", ["Kunde", "Rechnungen", "Exkl.", "Inkl."], [
                [row.customer_name, str(row.invoice_count), self._pdf_money(row.subtotal_excl_vat), self._pdf_money(row.total_incl_vat)]
                for row in (self.result.revenue_by_customer if self.result else [])[:25]
            ]),
            ("Offene Rechnungen", ["Nummer", "Datum", "Kunde", "Status", "Total"], [
                [row.number, row.date.isoformat(), row.customer_name, row.status, self._pdf_money(row.total_incl_vat)]
                for row in (self.result.open_invoices if self.result else [])[:25]
            ]),
            ("Überfällige Rechnungen", ["Nummer", "Fällig", "Kunde", "Status", "Total"], [
                [row.number, row.due_date.isoformat() if row.due_date else "-", row.customer_name, row.status, self._pdf_money(row.total_incl_vat)]
                for row in (self.result.overdue_invoices if self.result else [])[:25]
            ]),
            ("Offertenübersicht", ["Nummer", "Datum", "Kunde", "Status", "Wert"], [
                [row.number, row.date.isoformat(), row.customer_name, row.status, self._pdf_money(row.total_incl_vat)]
                for row in (self.result.offers if self.result else [])[:25]
            ]),
        ]
        elements = []
        for title, headers, rows in sections:
            elements.append(Paragraph(title, styles["Heading2"]))
            elements.append(self._pdf_table(headers, rows or [["Keine Daten", "", "", "", ""][: len(headers)]]))
            elements.append(Spacer(1, 5 * mm))
        return elements

    def _pdf_table(self, headers: list[str], rows: list[list[str]], style=None):
        from reportlab.lib import colors
        from reportlab.platypus import Table, TableStyle

        table = Table([headers, *rows], repeatRows=1, hAlign="LEFT")
        table.setStyle(
            style
            or TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#5B171B")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#D7B9B6")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
            ])
        )
        return table

    def _filter_summary(self) -> str:
        filters = self._filters()
        customer = self.customer_combo.currentText()
        return (
            f"Zeitraum: {filters.start_date.isoformat()} bis {filters.end_date.isoformat()} | "
            f"Kunde: {customer} | Archivierte: {'Ja' if filters.include_archived else 'Nein'}"
        )

    @staticmethod
    def _pdf_money(value: Decimal) -> str:
        return format_chf(value).replace("’", "'")
