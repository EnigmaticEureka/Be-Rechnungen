from __future__ import annotations

import logging
import os
import re
import subprocess
import tempfile
from pathlib import Path

from PySide6.QtCore import QSettings, QSize, QStandardPaths, QUrl
from PySide6.QtGui import QDesktopServices, QPainter
from PySide6.QtPdf import QPdfDocument, QPdfDocumentRenderOptions
from PySide6.QtPrintSupport import QPrintDialog, QPrintPreviewDialog, QPrinter
from PySide6.QtWidgets import QFileDialog, QMessageBox, QWidget

from app.services.pdf_service import PdfBundle, PdfService
from app.ui.icons import apply_window_icon
from app.ui.widgets import confirm


INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
WHITESPACE = re.compile(r"\s+")
LAST_EXPORT_DIR_KEY = "pdf/last_export_dir"


def ask_pdf_output_path(parent: QWidget, bundle: PdfBundle) -> Path | None:
    start_dir = _last_export_dir()
    suggested_path = start_dir / suggested_pdf_filename(bundle)
    filename, _ = QFileDialog.getSaveFileName(
        parent,
        "PDF speichern",
        str(suggested_path),
        "PDF-Dateien (*.pdf)",
        options=QFileDialog.Option.DontConfirmOverwrite,
    )
    if not filename:
        return None
    output_path = Path(filename)
    if output_path.suffix.lower() != ".pdf":
        output_path = output_path.with_suffix(".pdf")
    if output_path.exists() and not confirm(
        parent,
        f"Die Datei existiert bereits:\n{output_path}\n\nMöchten Sie sie überschreiben?",
        "Datei überschreiben",
    ):
        return None
    QSettings().setValue(LAST_EXPORT_DIR_KEY, str(output_path.parent))
    return output_path


def suggested_pdf_filename(bundle: PdfBundle) -> str:
    document = bundle.document
    customer_name = bundle.customer.display_name if bundle.customer else "Kunde"
    number = sanitize_filename_part(document.number.replace(".", "-"))
    customer = sanitize_filename_part(customer_name)
    parts = [document.german_type, number, customer]
    return "_".join(part for part in parts if part) + ".pdf"


def sanitize_filename_part(value: str) -> str:
    cleaned = INVALID_FILENAME_CHARS.sub("-", value.strip())
    cleaned = WHITESPACE.sub("_", cleaned)
    cleaned = cleaned.strip(" ._-")
    return cleaned or "Dokument"


def print_pdf_bundle(parent: QWidget, pdf_service: PdfService, bundle: PdfBundle) -> bool:
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    dialog = QPrintDialog(printer, parent)
    apply_window_icon(dialog)
    dialog.setWindowTitle("Dokument drucken")
    if dialog.exec() != QPrintDialog.DialogCode.Accepted:
        return False

    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(prefix="be_rechungen_", suffix=".pdf", delete=False) as handle:
            temp_path = Path(handle.name)
        pdf_service.create_pdf(bundle, temp_path)
        _print_pdf_file(temp_path, printer)
        return True
    finally:
        if temp_path and temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass


def preview_pdf_bundle(parent: QWidget, pdf_service: PdfService, bundle: PdfBundle) -> bool:
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(prefix="be_rechungen_vorschau_", suffix=".pdf", delete=False) as handle:
            temp_path = Path(handle.name)
        pdf_service.create_pdf(bundle, temp_path)
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        dialog = QPrintPreviewDialog(printer, parent)
        apply_window_icon(dialog)
        dialog.setWindowTitle("Druckvorschau")
        dialog.paintRequested.connect(lambda preview_printer: _print_pdf_file(temp_path, preview_printer))
        dialog.exec()
        return True
    finally:
        if temp_path and temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass


def reveal_pdf_location(path: str | Path) -> bool:
    pdf_path = Path(path)
    try:
        if pdf_path.exists():
            absolute_path = pdf_path.resolve()
            if _is_windows():
                subprocess.Popen(["explorer.exe", f"/select,{absolute_path}"])
                return True
            return QDesktopServices.openUrl(QUrl.fromLocalFile(str(absolute_path.parent)))
    except Exception:
        logging.exception("PDF-Speicherort konnte nicht direkt angezeigt werden.")
    folder = pdf_path.parent if pdf_path.parent.exists() else Path.home()
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))


def open_pdf_file(path: str | Path) -> bool:
    pdf_path = Path(path)
    if not pdf_path.exists():
        return False
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(pdf_path.resolve())))


def show_pdf_saved_actions(parent: QWidget, path: str | Path, title: str = "PDF gespeichert") -> None:
    box = QMessageBox(parent)
    apply_window_icon(box)
    box.setIcon(QMessageBox.Icon.Information)
    box.setWindowTitle(title)
    box.setText(f"PDF wurde erfolgreich gespeichert.\n\n{path}")
    folder_button = box.addButton("Ordner anzeigen", QMessageBox.ButtonRole.ActionRole)
    open_button = box.addButton("PDF öffnen", QMessageBox.ButtonRole.ActionRole)
    close_button = box.addButton("Schliessen", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(close_button)
    box.exec()
    clicked = box.clickedButton()
    if clicked == folder_button:
        reveal_pdf_location(path)
    elif clicked == open_button:
        open_pdf_file(path)


def _is_windows() -> bool:
    return os.name == "nt"


def _print_pdf_file(pdf_path: Path, printer: QPrinter) -> None:
    document = QPdfDocument()
    error = document.load(str(pdf_path))
    if error != QPdfDocument.Error.None_:
        raise RuntimeError("Die PDF-Datei konnte nicht für den Druck geladen werden.")

    painter = QPainter()
    if not painter.begin(printer):
        raise RuntimeError("Der Drucker konnte nicht vorbereitet werden.")
    try:
        page_rect = printer.pageRect(QPrinter.Unit.DevicePixel)
        page_size = QSize(max(1, int(page_rect.width())), max(1, int(page_rect.height())))
        render_options = QPdfDocumentRenderOptions()
        for page in range(document.pageCount()):
            if page > 0 and not printer.newPage():
                raise RuntimeError("Eine neue Druckseite konnte nicht erstellt werden.")
            image = document.render(page, page_size, render_options)
            if image.isNull():
                raise RuntimeError("Eine PDF-Seite konnte nicht gerendert werden.")
            painter.drawImage(page_rect, image)
    finally:
        painter.end()


def _last_export_dir() -> Path:
    settings = QSettings()
    saved = settings.value(LAST_EXPORT_DIR_KEY, "", str)
    if saved:
        saved_path = Path(saved)
        if saved_path.exists():
            return saved_path
    documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
    if documents:
        return Path(documents)
    fallback = Path.home() / "Documents"
    return fallback if fallback.exists() else Path.home()
