from __future__ import annotations

import logging
import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from app import APP_NAME
from app.models.database import Database
from app.models.database_backup import SafeDatabaseBackup
from app.services.instance_lock import acquire_database_lock
from app.ui.icons import apply_window_icon
from app.ui.main_window import MainWindow
from app.ui.theme import configure_application_appearance
from app.utils.logging_config import configure_logging


def main() -> int:
    configure_logging()
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("Be-Rechungen")
    configure_application_appearance(app)
    database = Database()
    lock = None
    try:
        lock = acquire_database_lock(database.path)
        if lock is None:
            raise RuntimeError("Die Datenbank wird bereits von Be-Rechungen verwendet. Bitte schliessen Sie die andere Instanz.")
    except Exception:
        logging.exception("Datenbanksperre konnte nicht eingerichtet werden.")
        _show_start_error("Be-Rechungen konnte nicht gestartet werden. Bitte schliessen Sie andere Instanzen und prüfen Sie die Zugriffsrechte.")
        return 1

    restore = SafeDatabaseBackup(database)
    safety_backup = None
    try:
        try:
            safety_backup = restore.apply_pending_restore()
        except Exception:
            logging.exception("Vorbereitete Wiederherstellung konnte nicht ausgeführt werden.")
            try:
                restore.preserve_failed_restore()
            except Exception:
                logging.exception("Vorbereitete Wiederherstellung konnte nicht beiseitegelegt werden.")
            _show_start_error("Die Wiederherstellung konnte nicht ausgeführt werden. Die aktuelle Datenbank wurde nicht ersetzt. Bitte prüfen Sie Speicherplatz, Zugriffsrechte und andere geöffnete Programme.")
            return 1
        try:
            database.initialize(seed_demo=True)
        except Exception:  # pragma: no cover - GUI startup guard
            logging.exception("Datenbank konnte nicht initialisiert werden.")
            message = "Die Datenbank konnte nicht vorbereitet werden. Technische Details wurden in app.log gespeichert."
            if safety_backup:
                message += f"\n\nDie Sicherheitskopie vor der Wiederherstellung befindet sich hier:\n{safety_backup}"
            _show_start_error(message)
            return 1
        window = MainWindow(database)
        window.show()
        if safety_backup:
            QMessageBox.information(window, "Wiederherstellung", f"Die Datenbank wurde wiederhergestellt.\n\nDie Sicherheitskopie der vorherigen Datenbank befindet sich hier:\n{safety_backup}")
        return app.exec()
    finally:
        lock.unlock()


def _show_start_error(message: str) -> None:
    message_box = QMessageBox()
    apply_window_icon(message_box)
    message_box.setIcon(QMessageBox.Icon.Critical)
    message_box.setWindowTitle("Startfehler")
    message_box.setText(message)
    message_box.exec()
