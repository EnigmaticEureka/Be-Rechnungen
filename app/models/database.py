from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Iterable

from app.config import DATA_DIR, DEFAULT_DB_PATH
from app.models.entities import DOCUMENT_TYPE_INVOICE, DOCUMENT_TYPE_OFFER


SCHEMA_VERSION = 3


class ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_value, traceback) -> None:
        super().__exit__(exc_type, exc_value, traceback)
        self.close()


class Database:
    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else DEFAULT_DB_PATH

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, factory=ClosingConnection)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def initialize(self, seed_demo: bool = True) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        is_new_database = not self.path.exists()
        with self.connect() as connection:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise RuntimeError("Die Datenbank wurde mit einer neueren Programmversion erstellt.")
            existing = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='documents'"
            ).fetchone()
            has_reminders = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='reminder_history'"
            ).fetchone()
            positions_exist = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='document_positions'"
            ).fetchone()
            position_columns = {row["name"] for row in connection.execute("PRAGMA table_info(document_positions)")}
            needs_position_type = bool(positions_exist and "position_type" not in position_columns)
            if existing and not has_reminders:
                self._backup_before_reminder_migration(connection)
            if needs_position_type:
                self._backup_before_migration(connection, "abschnitte")
            self._create_schema(connection)
            connection.execute("BEGIN IMMEDIATE")
            if needs_position_type:
                connection.execute("ALTER TABLE document_positions ADD COLUMN position_type TEXT NOT NULL DEFAULT 'position'")
            connection.execute("""
                CREATE TABLE IF NOT EXISTS reminder_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    document_id INTEGER NOT NULL,
                    stage INTEGER NOT NULL CHECK(stage BETWEEN 0 AND 2),
                    letter_date TEXT NOT NULL,
                    sent_date TEXT NOT NULL,
                    due_date TEXT NOT NULL,
                    amount TEXT NOT NULL,
                    letter_text TEXT NOT NULL,
                    invoice_number TEXT NOT NULL,
                    customer_name TEXT NOT NULL,
                    pdf_bytes BLOB NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE RESTRICT
                )
            """)
            self._set_schema_version(connection)
            if seed_demo and is_new_database and self._is_empty(connection):
                self._seed_demo_data(connection)

    def _backup_before_reminder_migration(self, connection: sqlite3.Connection) -> Path:
        return self._backup_before_migration(connection, "mahnwesen")

    def _backup_before_migration(self, connection: sqlite3.Connection, purpose: str) -> Path:
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        backup_path = self.path.with_name(f"{self.path.stem}_vor_{purpose}_{stamp}{self.path.suffix}")
        with backup_path.open("xb"):
            pass
        try:
            with closing(sqlite3.connect(backup_path)) as target:
                connection.backup(target)
                if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise RuntimeError("Die Datensicherung konnte nicht geprüft werden.")
        except Exception:
            backup_path.unlink(missing_ok=True)
            raise
        return backup_path

    def _create_schema(self, connection: sqlite3.Connection) -> None:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS customers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_name TEXT NOT NULL,
                contact_person TEXT DEFAULT '',
                street TEXT DEFAULT '',
                postal_code TEXT DEFAULT '',
                city TEXT DEFAULT '',
                phone TEXT DEFAULT '',
                email TEXT DEFAULT '',
                customer_number TEXT DEFAULT '',
                reference TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_customers_customer_number
                ON customers(customer_number)
                WHERE customer_number <> '';

            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                description TEXT NOT NULL,
                unit TEXT NOT NULL,
                standard_price TEXT NOT NULL,
                vat_rate TEXT NOT NULL,
                category TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                type TEXT NOT NULL CHECK(type IN ('offer', 'invoice')),
                number TEXT NOT NULL UNIQUE,
                date TEXT NOT NULL,
                due_date TEXT,
                customer_id INTEGER,
                status TEXT NOT NULL,
                project TEXT DEFAULT '',
                your_reference TEXT DEFAULT '',
                our_reference TEXT DEFAULT '',
                intro_text TEXT DEFAULT '',
                closing_text TEXT DEFAULT '',
                payment_terms TEXT DEFAULT '',
                subtotal_excl_vat TEXT NOT NULL DEFAULT '0.00',
                vat_total TEXT NOT NULL DEFAULT '0.00',
                total_incl_vat TEXT NOT NULL DEFAULT '0.00',
                source_offer_id INTEGER,
                archived INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(customer_id) REFERENCES customers(id) ON DELETE SET NULL,
                FOREIGN KEY(source_offer_id) REFERENCES documents(id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS document_positions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id INTEGER NOT NULL,
                position_index INTEGER NOT NULL,
                description TEXT NOT NULL,
                quantity TEXT NOT NULL,
                unit TEXT NOT NULL,
                unit_price TEXT NOT NULL,
                discount_percent TEXT NOT NULL DEFAULT '0',
                vat_rate TEXT NOT NULL DEFAULT '8.1',
                line_total_excl_vat TEXT NOT NULL DEFAULT '0.00',
                notes TEXT DEFAULT '',
                position_type TEXT NOT NULL DEFAULT 'position',
                FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_document_positions_document
                ON document_positions(document_id, position_index);

            CREATE TABLE IF NOT EXISTS payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id INTEGER NOT NULL,
                payment_date TEXT NOT NULL,
                amount TEXT NOT NULL,
                note TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS number_sequences (
                name TEXT PRIMARY KEY,
                prefix TEXT NOT NULL DEFAULT '',
                next_number INTEGER NOT NULL DEFAULT 1,
                start_number INTEGER NOT NULL DEFAULT 1,
                year_reset INTEGER NOT NULL DEFAULT 1,
                last_year INTEGER NOT NULL DEFAULT 0,
                format_template TEXT NOT NULL
            );
            """
        )

    def _set_schema_version(self, connection: sqlite3.Connection) -> None:
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def _is_empty(self, connection: sqlite3.Connection) -> bool:
        row = connection.execute("SELECT COUNT(*) AS count FROM customers").fetchone()
        return int(row["count"]) == 0

    def _seed_demo_data(self, connection: sqlite3.Connection) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        settings = {
            "company_name": "Musterbetrieb Holz & Ausbau",
            "company_extra": "Innenausbau und Reparaturen",
            "company_street": "Beispielweg 12",
            "company_postal_city": "8000 Musterstadt",
            "company_phone": "+41 44 000 00 00",
            "company_email": "info@example.invalid",
            "company_website": "www.example.invalid",
            "company_uid": "CHE-000.000.000 MWST",
            "bank_name": "Schweizer Musterbank",
            "iban": "CH00 0000 0000 0000 0000 0",
            "qr_iban": "",
            "default_payment_days": "15",
            "default_hourly_rate": "72.00",
            "default_kilometer_rate": "0.80",
            "default_vat_rate": "8.1",
            "rounding_mode": "0.05",
            "footer_text": "Bei Fragen stehen wir Ihnen gerne zur Verfügung.",
            "slogan": "Saubere Schreinerarbeit aus der Region.",
            "invoice_intro": "",
            "invoice_closing": "Ich grüsse Sie freundlich",
            "invoice_terms": "Zahlbar rein netto innerhalb von 15 Tagen.",
            "offer_intro": "Besten Dank für Ihre Anfrage. Gerne unterbreiten wir Ihnen folgende Offerte.",
            "offer_closing": "Diese Offerte ist 30 Tage gültig.",
            "qr_bill_enabled": "0",
            "auto_backup_on_start": "0",
            "auto_backup_on_close": "0",
        }
        connection.executemany(
            "INSERT INTO settings(key, value) VALUES(?, ?)",
            settings.items(),
        )

        sequences = [
            ("invoice", "", 1, 1, 1, date.today().year, "{prefix}{year}-{number:04d}"),
            ("offer", "OFF-", 2, 1, 1, date.today().year, "{prefix}{year}-{number:04d}"),
            ("customer", "K-", 4, 1, 0, date.today().year, "{prefix}{number:04d}"),
        ]
        connection.executemany(
            """
            INSERT INTO number_sequences
                (name, prefix, next_number, start_number, year_reset, last_year, format_template)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            sequences,
        )

        customers = [
            (
                "Musterkunde AG",
                "",
                "Beispielstrasse 1",
                "8000",
                "Musterstadt",
                "",
                "",
                "K-0001",
                "Beispiel",
                "Demo-Kunde aus Musterrechnung",
            ),
            (
                "Privatkunde Beispiel",
                "Alex Beispiel",
                "Musterweg 8",
                "8001",
                "Musterstadt",
                "+41 44 000 00 01",
                "kunde@example.invalid",
                "K-0002",
                "",
                "Privatkunde für Reparaturen und Einbauten",
            ),
            (
                "Musterbetrieb Gastronomie",
                "Sam Beispiel",
                "Beispielplatz 4",
                "8002",
                "Musterstadt",
                "+41 44 000 00 02",
                "kontakt@example.invalid",
                "K-0003",
                "",
                "Wiederkehrende Montagearbeiten",
            ),
        ]
        connection.executemany(
            """
            INSERT INTO customers
                (company_name, contact_person, street, postal_code, city, phone, email,
                 customer_number, reference, notes, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [(*customer, now, now) for customer in customers],
        )

        items = [
            ("Arbeitsstunde Schreiner", "Std.", "72.00", "8.1", "Arbeit", 1),
            ("Montagearbeit", "Std.", "72.00", "8.1", "Arbeit", 1),
            ("Reparaturarbeit", "Std.", "72.00", "8.1", "Arbeit", 1),
            ("Planung / Besprechung", "Std.", "72.00", "8.1", "Arbeit", 1),
            ("Anhänger", "Stk.", "40.00", "8.1", "Fahrt", 1),
            ("Auto / Kilometer", "km", "0.80", "8.1", "Fahrt", 1),
            ("Sperrholzplatte", "Stk.", "15.80", "8.1", "Material", 1),
            ("Massivholz", "m²", "95.00", "8.1", "Material", 1),
            ("Beschläge", "Stk.", "18.00", "8.1", "Material", 1),
            ("Schrauben / Kleinmaterial", "Pauschal", "12.00", "8.1", "Material", 1),
            ("Glas messen / Montage", "Std.", "72.00", "8.1", "Arbeit", 1),
            ("Schrank Reparatur", "Std.", "72.00", "8.1", "Arbeit", 1),
        ]
        connection.executemany(
            """
            INSERT INTO items
                (description, unit, standard_price, vat_rate, category, active, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [(*item, now, now) for item in items],
        )

        self._seed_offer(connection, now)
        self._seed_invoice(connection, now)

    def _seed_offer(self, connection: sqlite3.Connection, now: str) -> None:
        customer_id = 2
        connection.execute(
            """
            INSERT INTO documents
                (type, number, date, due_date, customer_id, status, project,
                 your_reference, our_reference, intro_text, closing_text, payment_terms,
                 subtotal_excl_vat, vat_total, total_incl_vat, source_offer_id, archived,
                 created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                DOCUMENT_TYPE_OFFER,
                "OFF-2026-0001",
                "2026-05-20",
                None,
                customer_id,
                "Angenommen",
                "Einbauschrank Gang",
                "Beispiel",
                "V. Beispiel",
                "Besten Dank für Ihre Anfrage. Gerne unterbreiten wir Ihnen folgende Offerte.",
                "Diese Offerte ist 30 Tage gültig.",
                "",
                "1440.40",
                "116.65",
                "1557.05",
                None,
                0,
                now,
                now,
            ),
        )
        document_id = int(connection.execute("SELECT last_insert_rowid() AS id").fetchone()["id"])
        positions = [
            (document_id, 1, "Planung und Besprechung Einbauschrank", "2", "Std.", "72.00", "0", "8.1", "144.00", ""),
            (document_id, 2, "Massivholz und Plattenmaterial", "1", "Pauschal", "850.00", "0", "8.1", "850.00", ""),
            (document_id, 3, "Montagearbeit Werkstatt und vor Ort", "6.2", "Std.", "72.00", "0", "8.1", "446.40", ""),
        ]
        connection.executemany(
            """
            INSERT INTO document_positions
                (document_id, position_index, description, quantity, unit, unit_price,
                 discount_percent, vat_rate, line_total_excl_vat, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            positions,
        )

    def _seed_invoice(self, connection: sqlite3.Connection, now: str) -> None:
        invoice_date = date(2026, 5, 22)
        due_date = invoice_date + timedelta(days=15)
        connection.execute(
            """
            INSERT INTO documents
                (type, number, date, due_date, customer_id, status, project,
                 your_reference, our_reference, intro_text, closing_text, payment_terms,
                 subtotal_excl_vat, vat_total, total_incl_vat, source_offer_id, archived,
                 created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                DOCUMENT_TYPE_INVOICE,
                "425.235",
                invoice_date.isoformat(),
                due_date.isoformat(),
                1,
                "Offen",
                "",
                "Beispiel",
                "",
                "",
                "Ich grüsse Sie freundlich",
                "Zahlbar rein netto innerhalb von 15 Tagen.",
                "2963.80",
                "240.05",
                "3203.85",
                None,
                0,
                now,
                now,
            ),
        )
        document_id = int(connection.execute("SELECT last_insert_rowid() AS id").fetchone()["id"])
        positions: Iterable[tuple[object, ...]] = [
            (document_id, 1, "Tag 18.5.2026 Werkstatt Muster", "11.5", "Std.", "72.00", "0", "8.1", "828.00", ""),
            (document_id, 2, "Anhänger", "1", "Stk.", "40.00", "0", "8.1", "40.00", ""),
            (document_id, 3, "Tag 19.5.2026 Baustelle Nord", "9.5", "Std.", "72.00", "0", "8.1", "684.00", ""),
            (document_id, 4, "Auto", "30", "km", "0.80", "0", "8.1", "24.00", ""),
            (document_id, 5, "Tag 20.5.2026 Baustelle Nord", "9", "Std.", "72.00", "0", "8.1", "648.00", ""),
            (document_id, 6, "Auto", "30", "km", "0.80", "0", "8.1", "24.00", ""),
            (document_id, 7, "Tag 21.5.2026 Montage West", "1", "Std.", "72.00", "0", "8.1", "72.00", ""),
            (document_id, 8, "Tag 21.5.2026 Reparatur Schränke", "2", "Std.", "72.00", "0", "8.1", "144.00", ""),
            (document_id, 9, "Sperrholzplatten", "1", "Stk.", "15.80", "0", "8.1", "15.80", ""),
            (document_id, 10, "Tag 22.5.2026 Ausmass und Besprechung", "4", "Std.", "72.00", "0", "8.1", "288.00", ""),
            (document_id, 11, "Tag 22.5.2026 Glas messen", "2", "Std.", "72.00", "0", "8.1", "144.00", ""),
            (document_id, 12, "Auto", "65", "km", "0.80", "0", "8.1", "52.00", ""),
        ]
        connection.executemany(
            """
            INSERT INTO document_positions
                (document_id, position_index, description, quantity, unit, unit_price,
                 discount_percent, vat_rate, line_total_excl_vat, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            positions,
        )
