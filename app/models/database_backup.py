from __future__ import annotations

import logging
import os
import sqlite3
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from app.models.database import SCHEMA_VERSION, Database


class BackupError(ValueError):
    """A backup or restore cannot be safely completed."""


_REQUIRED_COLUMNS = {
    "customers": {"id", "company_name", "contact_person", "street", "postal_code", "city", "phone", "email", "customer_number", "reference", "notes", "created_at", "updated_at"},
    "items": {"id", "description", "unit", "standard_price", "vat_rate", "category", "active", "created_at", "updated_at"},
    "documents": {"id", "type", "number", "date", "due_date", "customer_id", "status", "project", "your_reference", "our_reference", "intro_text", "closing_text", "payment_terms", "subtotal_excl_vat", "vat_total", "total_incl_vat", "source_offer_id", "archived", "created_at", "updated_at"},
    "document_positions": {"id", "document_id", "position_index", "description", "quantity", "unit", "unit_price", "discount_percent", "vat_rate", "line_total_excl_vat", "notes"},
    "payments": {"id", "document_id", "payment_date", "amount", "note", "created_at"},
    "settings": {"key", "value"},
    "number_sequences": {"name", "prefix", "next_number", "start_number", "year_reset", "last_year", "format_template"},
}
_REMINDER_COLUMNS = {"id", "document_id", "stage", "letter_date", "sent_date", "due_date", "amount", "letter_text", "invoice_number", "customer_name", "pdf_bytes", "created_at"}


def _readonly_connection(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise BackupError("Die ausgewählte Datenbank wurde nicht gefunden.")
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)


def validate_database(path: Path) -> None:
    try:
        with closing(_readonly_connection(path)) as connection:
            if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise BackupError("Die ausgewählte Datenbank ist beschädigt.")
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise BackupError("Die Datensicherung stammt aus einer neueren Programmversion.")
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            required = dict(_REQUIRED_COLUMNS)
            if version >= 2 or "reminder_history" in tables:
                required["reminder_history"] = _REMINDER_COLUMNS
            if version >= 3:
                required["document_positions"] = required["document_positions"] | {"position_type"}
            for table, expected in required.items():
                if table not in tables:
                    raise BackupError("Die ausgewählte Datei ist keine vollständige Be-Rechungen-Datensicherung.")
                columns = {row[1] for row in connection.execute(f'PRAGMA table_info("{table}")')}
                if not expected.issubset(columns):
                    raise BackupError("Die ausgewählte Datei ist keine vollständige Be-Rechungen-Datensicherung.")
    except BackupError:
        raise
    except (OSError, sqlite3.Error) as exc:
        raise BackupError("Die ausgewählte Datenbank konnte nicht geprüft werden.") from exc


def _unique_path(folder: Path, prefix: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    return folder / f"{prefix}_{stamp}_{uuid4().hex[:8]}.sqlite3"


def _snapshot(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    created = False
    try:
        with destination.open("xb"):
            created = True
        deadline = time.monotonic() + 15

        def progress(status: int, remaining: int, total: int) -> None:
            if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) and time.monotonic() >= deadline:
                raise BackupError("Die Datenbank ist belegt. Bitte schliessen Sie andere Programme und versuchen Sie es erneut.")

        with closing(_readonly_connection(source)) as src, closing(sqlite3.connect(destination, timeout=5)) as dst:
            src.backup(dst, pages=128, progress=progress, sleep=0.1)
            # A standalone snapshot must not depend on a WAL sidecar file.
            if dst.execute("PRAGMA journal_mode=DELETE").fetchone()[0].lower() != "delete":
                raise BackupError("Die Datensicherung konnte nicht vorbereitet werden.")
        validate_database(destination)
    except Exception:
        if created:
            try:
                destination.unlink(missing_ok=True)
            except OSError:
                logging.exception("Unvollständige Datensicherung konnte nicht entfernt werden.")
        raise


class SafeDatabaseBackup:
    def __init__(self, database: Database) -> None:
        self.database = database

    @property
    def pending_path(self) -> Path:
        return self.database.path.with_name(f"{self.database.path.name}.wiederherstellung.sqlite3")

    def backup_to(self, folder: Path) -> Path:
        target = _unique_path(folder, "be_rechungen_backup")
        _snapshot(self.database.path, target)
        return target

    def validate_restore(self, source: Path) -> None:
        if self.pending_path.exists():
            raise BackupError("Eine Wiederherstellung ist bereits vorbereitet. Bitte starten Sie Be-Rechungen zuerst neu.")
        try:
            if self.database.path.exists() and source.samefile(self.database.path):
                raise BackupError("Die aktuelle Datenbank kann nicht als eigene Datensicherung wiederhergestellt werden.")
        except FileNotFoundError:
            pass
        validate_database(source)

    def prepare_restore(self, source: Path) -> Path:
        self.validate_restore(source)
        temporary = _unique_path(self.database.path.parent, ".wiederherstellung_vorbereitung")
        _snapshot(source, temporary)
        try:
            os.replace(temporary, self.pending_path)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
        return self.pending_path

    def apply_pending_restore(self) -> Path | None:
        pending = self.pending_path
        if not pending.exists():
            return None
        if any(Path(str(pending) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
            raise BackupError("Die vorbereitete Datensicherung ist möglicherweise noch geöffnet.")
        validate_database(pending)
        if not self.database.path.is_file():
            raise BackupError("Die aktuelle Datenbank wurde nicht gefunden; die Wiederherstellung wurde nicht ausgeführt.")
        safety = _unique_path(self.database.path.parent, "be_rechungen_vor_wiederherstellung")
        _snapshot(self.database.path, safety)
        # Do not replace a database while another SQLite connection may hold a journal.
        for suffix in ("-wal", "-shm", "-journal"):
            if Path(str(self.database.path) + suffix).exists():
                raise BackupError("Die Datenbank ist möglicherweise noch geöffnet. Bitte schliessen Sie andere Programme und versuchen Sie es erneut.")
        os.replace(pending, self.database.path)
        return safety

    def preserve_failed_restore(self) -> Path | None:
        if not self.pending_path.exists():
            return None
        preserved = _unique_path(self.database.path.parent, "be_rechungen_abgebrochene_wiederherstellung")
        os.replace(self.pending_path, preserved)
        return preserved
