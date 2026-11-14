from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app.models.entities import NumberSequence
from app.models.database_backup import BackupError
from app.ui.template_dialogs import PdfTemplateDialog, TextBlocksDialog
from app.ui.widgets import AppContext, confirm, make_page_title, section_frame, show_error, show_info


class SettingsPage(QWidget):
    status_message = Signal(str)

    def __init__(self, context: AppContext) -> None:
        super().__init__()
        self.context = context
        self.fields: dict[str, QLineEdit] = {}
        self.sequence_widgets: dict[str, dict[str, object]] = {}
        self._setup_ui()
        self.refresh()

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 24)
        root.addWidget(make_page_title("Einstellungen", "Firma, Standardtexte, Nummernkreise, MwSt und Datensicherung."))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setSpacing(14)

        company_frame, company_layout = section_frame("Firmendaten")
        company_form = QFormLayout()
        for key, label in [
            ("company_name", "Firmenname"),
            ("company_extra", "Zusatz / Branche"),
            ("company_street", "Strasse"),
            ("company_postal_city", "PLZ / Ort"),
            ("company_phone", "Telefon"),
            ("company_email", "E-Mail"),
            ("company_website", "Website"),
            ("company_uid", "UID / MwSt-Nr."),
            ("bank_name", "Bank"),
            ("iban", "IBAN"),
            ("qr_iban", "QR-IBAN"),
            ("default_payment_days", "Zahlungsfrist Standard"),
            ("default_hourly_rate", "Stundenansatz Standard"),
            ("default_kilometer_rate", "Kilometeransatz Standard"),
            ("default_vat_rate", "MwSt Standard"),
            ("footer_text", "Fusstext"),
            ("slogan", "Slogan"),
        ]:
            edit = QLineEdit()
            self.fields[key] = edit
            company_form.addRow(label, edit)
        self.rounding_combo = QComboBox()
        self.rounding_combo.addItems(["0.01", "0.05"])
        company_form.addRow("Rundung", self.rounding_combo)
        self.qr_enabled_check = QCheckBox("QR-Rechnung aktivieren")
        self.qr_enabled_check.setEnabled(False)
        self.qr_enabled_check.setToolTip("Noch nicht implementiert: Es fehlen vollständige QR-Bill-Spezifikation, QR-Code und formale Validierung.")
        company_form.addRow("QR-Rechnung", self.qr_enabled_check)
        company_layout.addLayout(company_form)
        layout.addWidget(company_frame)

        texts_frame, texts_layout = section_frame("Vorlagen & Standardtexte")
        texts_hint = QLabel(
            "Bearbeiten Sie Rechnung und Offerte direkt in der grafischen PDF-Vorlage. "
            "Standardtexte werden dort in den beweglichen Textfeldern gepflegt."
        )
        texts_hint.setObjectName("mutedLabel")
        texts_layout.addWidget(texts_hint)
        placeholder_hint = QLabel(
            "Verfügbare Platzhalter: {kunde}, {ansprechpartner}, {dokumentnummer}, {datum}, {projekt}, "
            "{kundennummer}, {ihre_referenz}, {unsere_referenz}, {zahlungsfrist}, {firma}"
        )
        placeholder_hint.setObjectName("mutedLabel")
        texts_layout.addWidget(placeholder_hint)
        text_buttons = QHBoxLayout()
        edit_templates_button = QPushButton("Vorlagen & Standardtexte bearbeiten")
        edit_templates_button.clicked.connect(self.open_pdf_templates)
        text_buttons.addWidget(edit_templates_button)
        edit_texts_button = QPushButton("Erweiterte Textbausteine")
        edit_texts_button.clicked.connect(self.open_text_blocks)
        text_buttons.addWidget(edit_texts_button)
        reminder_texts_button = QPushButton("Mahntexte bearbeiten")
        reminder_texts_button.clicked.connect(self.open_reminder_texts)
        text_buttons.addWidget(reminder_texts_button)
        text_buttons.addStretch()
        texts_layout.addLayout(text_buttons)
        layout.addWidget(texts_frame)

        numbers_frame, numbers_layout = section_frame("Nummernkreise")
        grid = QGridLayout()
        headers = ["Bereich", "Prefix", "Start", "Nächste Nr.", "Jahresreset", "Format", "Vorschau"]
        for column, header in enumerate(headers):
            label = QLabel(header)
            label.setObjectName("cardTitle")
            grid.addWidget(label, 0, column)
        for row, (name, label) in enumerate([("invoice", "Rechnungen"), ("offer", "Offerten"), ("customer", "Kunden")], start=1):
            prefix = QLineEdit()
            start = QSpinBox()
            start.setRange(1, 999999)
            next_number = QSpinBox()
            next_number.setRange(1, 999999)
            year_reset = QCheckBox()
            format_template = QLineEdit()
            preview = QLabel("-")
            self.sequence_widgets[name] = {
                "prefix": prefix,
                "start": start,
                "next": next_number,
                "year_reset": year_reset,
                "format": format_template,
                "preview": preview,
            }
            grid.addWidget(QLabel(label), row, 0)
            grid.addWidget(prefix, row, 1)
            grid.addWidget(start, row, 2)
            grid.addWidget(next_number, row, 3)
            grid.addWidget(year_reset, row, 4)
            grid.addWidget(format_template, row, 5)
            grid.addWidget(preview, row, 6)
        numbers_layout.addLayout(grid)
        hint = QLabel("Formatfelder: {prefix}, {year}, {short_year}, {number:04d}. Beispiel: {prefix}{year}-{number:04d}")
        hint.setObjectName("mutedLabel")
        numbers_layout.addWidget(hint)
        layout.addWidget(numbers_frame)

        backup_frame, backup_layout = section_frame("Import, Export und Datensicherung")
        backup_buttons = QHBoxLayout()
        backup_button = QPushButton("Datenbank sichern")
        backup_button.setToolTip("Erstellt eine geprüfte Sicherung der Datenbank. PDF-Briefpapier und Bilder müssen separat gesichert werden.")
        backup_button.clicked.connect(self.backup_database)
        restore_button = QPushButton("Datenbank wiederherstellen")
        restore_button.setToolTip("Bereitet den Ersatz der aktuellen Datenbank für den nächsten Start vor. Zuvor wird eine Sicherheitskopie erstellt; Daten werden nicht zusammengeführt.")
        restore_button.clicked.connect(self.restore_database)
        customers_button = QPushButton("Kunden als CSV")
        customers_button.clicked.connect(self.export_customers)
        documents_button = QPushButton("Dokumente als CSV")
        documents_button.clicked.connect(self.export_documents)
        for button in [backup_button, restore_button, customers_button, documents_button]:
            backup_buttons.addWidget(button)
        backup_buttons.addStretch()
        backup_layout.addLayout(backup_buttons)
        layout.addWidget(backup_frame)

        actions = QHBoxLayout()
        actions.addStretch()
        save_button = QPushButton("Einstellungen speichern")
        save_button.setObjectName("primaryButton")
        save_button.clicked.connect(self.save)
        actions.addWidget(save_button)
        layout.addLayout(actions)

        scroll.setWidget(content)
        root.addWidget(scroll, 1)

    def refresh(self) -> None:
        settings = self.context.settings.get_all()
        for key, edit in self.fields.items():
            edit.setText(settings.get(key, ""))
        self.rounding_combo.setCurrentText(settings.get("rounding_mode", "0.01"))
        self.qr_enabled_check.setChecked(settings.get("qr_bill_enabled", "0") == "1")
        for sequence in self.context.sequences.all():
            self._load_sequence(sequence)

    def _load_sequence(self, sequence: NumberSequence) -> None:
        widgets = self.sequence_widgets.get(sequence.name)
        if not widgets:
            return
        widgets["prefix"].setText(sequence.prefix)
        widgets["start"].setValue(sequence.start_number)
        widgets["next"].setValue(sequence.next_number)
        widgets["year_reset"].setChecked(sequence.year_reset)
        widgets["format"].setText(sequence.format_template)
        try:
            widgets["preview"].setText(self.context.numbering.preview_next(sequence.name))
        except Exception:
            widgets["preview"].setText("Format prüfen")

    def save(self) -> None:
        values = {key: edit.text().strip() for key, edit in self.fields.items()}
        values["rounding_mode"] = self.rounding_combo.currentText()
        values["qr_bill_enabled"] = "0"
        try:
            self.context.settings.set_many(values)
            for name, widgets in self.sequence_widgets.items():
                self.context.numbering.update_sequence(
                    name=name,
                    prefix=widgets["prefix"].text().strip(),
                    start_number=widgets["start"].value(),
                    next_number=widgets["next"].value(),
                    year_reset=widgets["year_reset"].isChecked(),
                    format_template=widgets["format"].text().strip(),
                )
            self.status_message.emit("Einstellungen gespeichert.")
            show_info(self, "Einstellungen wurden gespeichert.")
            self.refresh()
        except Exception as exc:
            logging.exception("Einstellungen konnten nicht gespeichert werden.")
            show_error(self, f"Die Einstellungen konnten nicht gespeichert werden.\n\n{exc}")

    def open_text_blocks(self) -> None:
        dialog = TextBlocksDialog(self.context.template_service, self)
        dialog.exec()
        self.refresh()

    def open_reminder_texts(self) -> None:
        from app.ui.reminders_page import ReminderTextsDialog
        ReminderTextsDialog(self.context, self).exec()

    def open_pdf_templates(self) -> None:
        dialog = PdfTemplateDialog(self.context.template_service, self.context.settings.get_all(), self)
        dialog.exec()
        self.refresh()

    def backup_database(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Zielordner für Datensicherung wählen")
        if not folder:
            return
        try:
            path = self.context.backup_service.backup_database(Path(folder))
            show_info(self, f"Datensicherung wurde geprüft und erstellt:\n{path}\n\nPDF-Briefpapier und Bilder sind nicht enthalten und müssen separat gesichert werden.")
        except Exception as exc:
            logging.exception("Datensicherung fehlgeschlagen.")
            show_error(self, "Die Datensicherung ist fehlgeschlagen. Bitte prüfen Sie Speicherplatz und Zugriffsrechte.")

    def restore_database(self) -> None:
        filename, _ = QFileDialog.getOpenFileName(self, "Datensicherung auswählen", "", "SQLite-Datenbank (*.sqlite3 *.db)")
        if not filename:
            return
        try:
            self.context.backup_service.validate_restore(Path(filename))
            if not confirm(self, "Beim nächsten Start wird die aktuelle Datenbank ersetzt, nicht ergänzt. Zuvor wird eine Sicherheitskopie erstellt. Bitte schliessen Sie andere Instanzen und Programme, die auf die Datenbank zugreifen. Fortfahren?"):
                return
            self.context.backup_service.restore_database(Path(filename))
            show_info(self, "Die Wiederherstellung wurde vorbereitet. Bitte schliessen Sie Be-Rechungen und starten Sie die App neu. PDF-Briefpapier und Bilder müssen separat übertragen werden.")
        except BackupError as exc:
            show_error(self, str(exc))
        except Exception:
            logging.exception("Wiederherstellung fehlgeschlagen.")
            show_error(self, "Die Wiederherstellung konnte nicht vorbereitet werden. Die aktuelle Datenbank wurde nicht verändert.")

    def export_customers(self) -> None:
        filename, _ = QFileDialog.getSaveFileName(self, "Kunden als CSV exportieren", "kunden.csv", "CSV-Dateien (*.csv)")
        if not filename:
            return
        try:
            path = self.context.backup_service.export_customers_csv(Path(filename))
            show_info(self, f"Kunden wurden exportiert:\n{path}")
        except Exception as exc:
            logging.exception("Kundenexport fehlgeschlagen.")
            show_error(self, f"Der Export ist fehlgeschlagen.\n\n{exc}")

    def export_documents(self) -> None:
        filename, _ = QFileDialog.getSaveFileName(self, "Dokumente als CSV exportieren", "dokumente.csv", "CSV-Dateien (*.csv)")
        if not filename:
            return
        try:
            path = self.context.backup_service.export_documents_csv(Path(filename))
            show_info(self, f"Dokumente wurden exportiert:\n{path}")
        except Exception as exc:
            logging.exception("Dokumentenexport fehlgeschlagen.")
            show_error(self, f"Der Export ist fehlgeschlagen.\n\n{exc}")
