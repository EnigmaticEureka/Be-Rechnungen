from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.config import APP_ICON_PNG_PATH
from app.ui.widgets import make_page_title


@dataclass(slots=True)
class HelpCard:
    widget: QFrame
    search_text: str


class HelpPage(QWidget):
    new_invoice_requested = Signal()
    new_offer_requested = Signal()
    offers_requested = Signal()
    invoices_requested = Signal()
    customers_requested = Signal()
    items_requested = Signal()
    settings_requested = Signal()
    reminders_requested = Signal()
    reports_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.cards: list[HelpCard] = []
        self._setup_ui()

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 24)
        root.setSpacing(14)
        root.addWidget(make_page_title("Hilfe", "Kurze Anleitung für die wichtigsten Abläufe in Be-Rechungen."))

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Hilfe durchsuchen")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._filter_cards)
        root.addWidget(self.search_edit)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        self.content_layout = QVBoxLayout(content)
        self.content_layout.setSpacing(14)

        self._add_hero()
        self._add_cards()

        self.empty_label = QLabel("Keine passenden Hilfethemen gefunden.")
        self.empty_label.setObjectName("mutedLabel")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.hide()
        self.content_layout.addWidget(self.empty_label)
        self.content_layout.addStretch(1)

        scroll.setWidget(content)
        root.addWidget(scroll, 1)

    def _add_hero(self) -> None:
        hero = QFrame()
        hero.setObjectName("helpHero")
        layout = QHBoxLayout(hero)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(16)

        icon_label = QLabel()
        icon_label.setFixedSize(72, 72)
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if APP_ICON_PNG_PATH.exists():
            pixmap = QPixmap(str(APP_ICON_PNG_PATH)).scaled(
                64,
                64,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            icon_label.setPixmap(pixmap)
        else:
            icon_label.setText("CHF")
            icon_label.setObjectName("helpIconFallback")
        layout.addWidget(icon_label)

        text_col = QVBoxLayout()
        title = QLabel("Schnell sicher arbeiten")
        title.setObjectName("sectionHeading")
        body = QLabel(
            "Diese Hilfe zeigt die typischen Schritte: Stammdaten prüfen, Kunden und Leistungen pflegen, "
            "Offerten schreiben, Rechnungen erstellen, PDF prüfen und Daten sichern."
        )
        body.setObjectName("mutedLabel")
        body.setWordWrap(True)
        text_col.addWidget(title)
        text_col.addWidget(body)
        layout.addLayout(text_col, 1)

        self.content_layout.addWidget(hero)

    def _add_cards(self) -> None:
        grid = QGridLayout()
        grid.setSpacing(12)
        cards = [
            self._create_card(
                "Erste Schritte",
                [
                    "Firmendaten, UID, IBAN und Standard-Zahlungsfrist in den Einstellungen prüfen.",
                    "Nummernkreise für Rechnungen, Offerten und Kunden kontrollieren.",
                    "PDF-Vorlage importieren und mit der Vorschau testen.",
                ],
                "Einstellungen öffnen",
                self.settings_requested,
            ),
            self._create_card(
                "Kunden anlegen",
                [
                    "Kunde links in der Liste suchen oder mit „Neu“ erfassen.",
                    "Adresse, Kundennummer und Referenz speichern.",
                    "Frühere Offerten und Rechnungen per Doppelklick öffnen.",
                ],
                "Kunden öffnen",
                self.customers_requested,
            ),
            self._create_card(
                "Artikel / Leistungen",
                [
                    "Häufige Arbeiten, Material, Fahrten und Pauschalen als Standardpositionen pflegen.",
                    "Im Dokumenteditor können mehrere Leistungen gleichzeitig übernommen werden.",
                    "Nicht mehr benötigte Leistungen deaktivieren statt alte Dokumente zu verändern.",
                ],
                "Leistungen öffnen",
                self.items_requested,
            ),
            self._create_card(
                "Offerte erstellen",
                [
                    "Neue Offerte öffnen, Kunde wählen und Projekt / Objekt eintragen.",
                    "Positionen manuell oder aus den Standardleistungen übernehmen.",
                    "Vor dem Senden PDF-Vorschau prüfen und PDF exportieren.",
                ],
                "Neue Offerte öffnen",
                self.new_offer_requested,
            ),
            self._create_card(
                "Rechnung erstellen",
                [
                    "Rechnung direkt erstellen oder aus einer angenommenen Offerte erzeugen.",
                    "Status wie Offen, Bezahlt oder Storniert bewusst setzen.",
                    "Vor dem Druck die Druckvorschau verwenden.",
                ],
                "Neue Rechnung öffnen",
                self.new_invoice_requested,
            ),
            self._create_card(
                "Positionen und Abschnitte",
                [
                    "Mit „Abschnitt einfügen“ eine Überschrift nach der markierten Zeile einfügen. Sie erscheint im PDF, wird aber nicht berechnet.",
                    "Positionen und Abschnitte über den Griff oder die Pfeile verschieben; markierte Zeilen können dupliziert oder gelöscht werden.",
                    "Bezeichnung und Bemerkung mehrzeilig bearbeiten: Enter fügt eine Zeile ein, Strg+Enter übernimmt den Text. Die interne Bemerkung erscheint nicht im PDF.",
                ],
                "Rechnungen öffnen",
                self.invoices_requested,
            ),
            self._create_card(
                "Mahnwesen",
                [
                    "Unter „Mahnwesen“ eine offene Rechnung auswählen und „Mahnung erstellen“ öffnen. Mahnstufe, Datum, Zahlungsfrist und Mahntext prüfen oder ändern.",
                    "Bei Teilzahlungen den offenen Betrag eingeben und ausdrücklich bestätigen. Druckvorschau, PDF-Export und Drucken versenden das Schreiben nicht.",
                    "Nach dem tatsächlichen Versand „Als versendet erfassen“ wählen und das Versanddatum bestätigen. Erst dann wird das Schreiben mit seinem PDF-Stand in der Mahnhistorie gespeichert.",
                    "Unter „Mahntexte bearbeiten“ in den Einstellungen lassen sich die Texte für neue Schreiben pro Mahnstufe ändern; bestehende Einträge bleiben unverändert.",
                ],
                "Mahnwesen öffnen",
                self.reminders_requested,
            ),
            self._create_card(
                "Auswertungen",
                [
                    "Zeitraum, Dokumenttyp, Status und Kunde auswählen; archivierte Dokumente bei Bedarf einbeziehen.",
                    "Kennzahlen, Diagramme und Tabellen zu Umsatz, Rechnungen und Offerten prüfen. Ein Doppelklick vergrössert ein Diagramm oder öffnet ein Dokument in einer Dokumenttabelle.",
                    "Die ausgewählte Tabelle als CSV oder die Auswertung als PDF-Bericht exportieren.",
                ],
                "Auswertungen öffnen",
                self.reports_requested,
            ),
            self._create_card(
                "PDF-Vorlagen",
                [
                    "Unter „Vorlagen & Standardtexte bearbeiten“ die Vorlage für Rechnung, Offerte oder Mahnungen auswählen und bei Bedarf eine PDF-Briefvorlage als Hintergrund importieren.",
                    "Rot umrandete Elemente sind Dokumentfelder; blau umrandete Elemente sind freie Texte oder Bilder. Elemente können im grafischen Editor angepasst werden.",
                    "Standardtexte für Rechnungen und Offerten im passenden Feld bearbeiten; Mahntexte werden separat unter „Mahntexte bearbeiten“ gepflegt.",
                    "Änderungen speichern und mit der Vorschau prüfen. Bereits erfasste Mahnungen behalten ihr ursprüngliches PDF.",
                ],
                "Einstellungen öffnen",
                self.settings_requested,
            ),
            self._create_card(
                "Drucken & Export",
                [
                    "„PDF exportieren“ fragt nach dem Speicherort. Danach kann das PDF geöffnet, der Ordner angezeigt oder das Fenster geschlossen werden.",
                    "Im Menü „Drucken“ zeigt „Druckvorschau“ das Dokument vor dem Druck; „Drucken“ öffnet den Druckdialog mit Druckerauswahl.",
                ],
                "Rechnungen öffnen",
                self.invoices_requested,
            ),
            self._create_card(
                "Datensicherung",
                [
                    "Vor grösseren Änderungen in den Einstellungen eine geprüfte Datenbanksicherung erstellen und an einem gut auffindbaren Ort ablegen.",
                    "Windows und Mac synchronisieren ihre Daten nicht automatisch. Für einen Umzug eine Sicherung auf den anderen Computer übertragen.",
                    "PDF-Briefpapier und Bilder separat sichern und auf dem anderen Computer bei Bedarf in den Vorlagen neu auswählen.",
                    "Wiederherstellen ersetzt die vorhandene Datenbank beim nächsten App-Start; Daten werden nicht zusammengeführt. Die App erstellt vorher eine Sicherheitskopie der bisherigen Datenbank.",
                ],
                "Einstellungen öffnen",
                self.settings_requested,
            ),
        ]
        for index, card in enumerate(cards):
            grid.addWidget(card.widget, index // 2, index % 2)
            self.cards.append(card)
        self.content_layout.addLayout(grid)

    def _create_card(self, title: str, steps: list[str], action_text: str, signal: Signal) -> HelpCard:
        frame = QFrame()
        frame.setObjectName("helpCard")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(8)

        heading = QLabel(title)
        heading.setObjectName("cardTitle")
        layout.addWidget(heading)

        for index, step in enumerate(steps, start=1):
            row = QHBoxLayout()
            row.setSpacing(8)
            number = QLabel(str(index))
            number.setObjectName("helpStepNumber")
            number.setFixedSize(22, 22)
            number.setAlignment(Qt.AlignmentFlag.AlignCenter)
            row.addWidget(number)
            text = QLabel(step)
            text.setWordWrap(True)
            text.setObjectName("mutedLabel")
            row.addWidget(text, 1)
            layout.addLayout(row)

        layout.addStretch(1)
        button = QPushButton(action_text)
        button.clicked.connect(signal.emit)
        layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)

        search_text = " ".join([title, action_text, *steps]).casefold()
        return HelpCard(widget=frame, search_text=search_text)

    def _filter_cards(self, text: str) -> None:
        query = text.strip().casefold()
        visible_count = 0
        for card in self.cards:
            visible = not query or query in card.search_text
            card.widget.setVisible(visible)
            if visible:
                visible_count += 1
        self.empty_label.setVisible(visible_count == 0)
