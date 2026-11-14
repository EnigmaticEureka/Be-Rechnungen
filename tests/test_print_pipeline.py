import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSize
from PySide6.QtPdf import QPdfDocument
from PySide6.QtPrintSupport import QPrinter
from PySide6.QtWidgets import QApplication

from app.models.database import Database
from app.ui.pdf_actions import _print_pdf_file
from app.ui.widgets import AppContext


@pytest.mark.parametrize("document_type", ["invoice", "offer"])
def test_document_pdf_can_be_rendered_through_qt_print_pipeline(tmp_path: Path, document_type: str):
    app = QApplication.instance() or QApplication([])
    if os.name == "nt" and app.platformName().lower() == "offscreen":
        pytest.skip("QPrinter wird unter Windows nur mit dem nativen Qt-Plattformplugin geprüft.")
    database = Database(tmp_path / "test.sqlite3")
    database.initialize(seed_demo=True)
    context = AppContext.create(database)
    document = context.documents.list(document_type=document_type)[0][0]
    source = tmp_path / "source.pdf"
    printed = tmp_path / "printed.pdf"
    context.pdf_service.create_pdf(context.make_pdf_bundle(document.id), source)

    printer = QPrinter(QPrinter.PrinterMode.ScreenResolution)
    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    printer.setOutputFileName(str(printed))
    _print_pdf_file(source, printer)

    original = QPdfDocument()
    output = QPdfDocument()
    assert original.load(str(source)) == QPdfDocument.Error.None_
    assert output.load(str(printed)) == QPdfDocument.Error.None_
    assert output.pageCount() == original.pageCount() > 0
    image = output.render(0, QSize(160, 226))
    assert not image.isNull()
    assert any(image.pixelColor(x, y).lightness() < 200 for x in range(0, 160, 2) for y in range(0, 226, 2))
    output.close()
    original.close()
