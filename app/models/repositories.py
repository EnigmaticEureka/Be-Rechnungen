from __future__ import annotations

import sqlite3
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.models.database import Database
from app.models.database_backup import SafeDatabaseBackup
from app.models.entities import (
    Customer,
    Document,
    DocumentPosition,
    Item,
    NumberSequence,
    Payment,
)
from app.utils.money import decimal_to_db


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _date_from_db(value: str | None) -> date | None:
    if not value:
        return None
    return date.fromisoformat(value)


def _decimal(value: Any) -> Decimal:
    return Decimal(str(value or "0"))


class SettingsRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    def get(self, key: str, default: str = "") -> str:
        with self.database.connect() as connection:
            row = connection.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else default

    def get_all(self) -> dict[str, str]:
        with self.database.connect() as connection:
            rows = connection.execute("SELECT key, value FROM settings ORDER BY key").fetchall()
        return {row["key"]: row["value"] for row in rows}

    def set(self, key: str, value: str) -> None:
        with self.database.connect() as connection:
            connection.execute(
                """
                INSERT INTO settings(key, value) VALUES(?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )

    def set_many(self, values: dict[str, str]) -> None:
        with self.database.connect() as connection:
            connection.executemany(
                """
                INSERT INTO settings(key, value) VALUES(?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                values.items(),
            )


class NumberSequenceRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    def get(self, name: str) -> NumberSequence:
        with self.database.connect() as connection:
            row = connection.execute("SELECT * FROM number_sequences WHERE name = ?", (name,)).fetchone()
        if not row:
            raise KeyError(f"Nummernkreis nicht gefunden: {name}")
        return self._from_row(row)

    def save(self, sequence: NumberSequence) -> None:
        with self.database.connect() as connection:
            connection.execute(
                """
                INSERT INTO number_sequences
                    (name, prefix, next_number, start_number, year_reset, last_year, format_template)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    prefix = excluded.prefix,
                    next_number = excluded.next_number,
                    start_number = excluded.start_number,
                    year_reset = excluded.year_reset,
                    last_year = excluded.last_year,
                    format_template = excluded.format_template
                """,
                (
                    sequence.name,
                    sequence.prefix,
                    sequence.next_number,
                    sequence.start_number,
                    int(sequence.year_reset),
                    sequence.last_year,
                    sequence.format_template,
                ),
            )

    def all(self) -> list[NumberSequence]:
        with self.database.connect() as connection:
            rows = connection.execute("SELECT * FROM number_sequences ORDER BY name").fetchall()
        return [self._from_row(row) for row in rows]

    @staticmethod
    def _from_row(row: sqlite3.Row) -> NumberSequence:
        return NumberSequence(
            name=row["name"],
            prefix=row["prefix"],
            next_number=int(row["next_number"]),
            start_number=int(row["start_number"]),
            year_reset=bool(row["year_reset"]),
            last_year=int(row["last_year"]),
            format_template=row["format_template"],
        )


class CustomerRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    def list(self, search: str = "") -> list[Customer]:
        query = "SELECT * FROM customers"
        params: list[str] = []
        if search.strip():
            like = f"%{search.strip()}%"
            query += """
                WHERE company_name LIKE ?
                   OR contact_person LIKE ?
                   OR city LIKE ?
                   OR postal_code LIKE ?
                   OR customer_number LIKE ?
            """
            params = [like, like, like, like, like]
        query += " ORDER BY company_name COLLATE NOCASE"
        with self.database.connect() as connection:
            rows = connection.execute(query, params).fetchall()
        return [self._from_row(row) for row in rows]

    def get(self, customer_id: int | None) -> Customer | None:
        if customer_id is None:
            return None
        with self.database.connect() as connection:
            row = connection.execute("SELECT * FROM customers WHERE id = ?", (customer_id,)).fetchone()
        return self._from_row(row) if row else None

    def save(self, customer: Customer) -> int:
        timestamp = _now()
        with self.database.connect() as connection:
            if customer.id:
                connection.execute(
                    """
                    UPDATE customers SET
                        company_name = ?, contact_person = ?, street = ?, postal_code = ?,
                        city = ?, phone = ?, email = ?, customer_number = ?, reference = ?,
                        notes = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        customer.company_name,
                        customer.contact_person,
                        customer.street,
                        customer.postal_code,
                        customer.city,
                        customer.phone,
                        customer.email,
                        customer.customer_number,
                        customer.reference,
                        customer.notes,
                        timestamp,
                        customer.id,
                    ),
                )
                return customer.id
            cursor = connection.execute(
                """
                INSERT INTO customers
                    (company_name, contact_person, street, postal_code, city, phone, email,
                     customer_number, reference, notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    customer.company_name,
                    customer.contact_person,
                    customer.street,
                    customer.postal_code,
                    customer.city,
                    customer.phone,
                    customer.email,
                    customer.customer_number,
                    customer.reference,
                    customer.notes,
                    timestamp,
                    timestamp,
                ),
            )
            return int(cursor.lastrowid)

    def delete(self, customer_id: int) -> None:
        with self.database.connect() as connection:
            connection.execute("DELETE FROM customers WHERE id = ?", (customer_id,))

    def document_count(self, customer_id: int) -> int:
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS count FROM documents WHERE customer_id = ?",
                (customer_id,),
            ).fetchone()
        return int(row["count"])

    @staticmethod
    def _from_row(row: sqlite3.Row) -> Customer:
        return Customer(
            id=row["id"],
            company_name=row["company_name"],
            contact_person=row["contact_person"],
            street=row["street"],
            postal_code=row["postal_code"],
            city=row["city"],
            phone=row["phone"],
            email=row["email"],
            customer_number=row["customer_number"],
            reference=row["reference"],
            notes=row["notes"],
        )


class ItemRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    def list(self, search: str = "", active_only: bool = False) -> list[Item]:
        query = "SELECT * FROM items WHERE 1=1"
        params: list[Any] = []
        if active_only:
            query += " AND active = 1"
        if search.strip():
            like = f"%{search.strip()}%"
            query += " AND (description LIKE ? OR unit LIKE ? OR category LIKE ?)"
            params.extend([like, like, like])
        query += " ORDER BY active DESC, category, description COLLATE NOCASE"
        with self.database.connect() as connection:
            rows = connection.execute(query, params).fetchall()
        return [self._from_row(row) for row in rows]

    def get(self, item_id: int | None) -> Item | None:
        if item_id is None:
            return None
        with self.database.connect() as connection:
            row = connection.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        return self._from_row(row) if row else None

    def save(self, item: Item) -> int:
        timestamp = _now()
        with self.database.connect() as connection:
            if item.id:
                connection.execute(
                    """
                    UPDATE items SET
                        description = ?, unit = ?, standard_price = ?, vat_rate = ?,
                        category = ?, active = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        item.description,
                        item.unit,
                        decimal_to_db(item.standard_price),
                        decimal_to_db(item.vat_rate),
                        item.category,
                        int(item.active),
                        timestamp,
                        item.id,
                    ),
                )
                return item.id
            cursor = connection.execute(
                """
                INSERT INTO items
                    (description, unit, standard_price, vat_rate, category, active, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item.description,
                    item.unit,
                    decimal_to_db(item.standard_price),
                    decimal_to_db(item.vat_rate),
                    item.category,
                    int(item.active),
                    timestamp,
                    timestamp,
                ),
            )
            return int(cursor.lastrowid)

    def delete(self, item_id: int) -> None:
        with self.database.connect() as connection:
            connection.execute("DELETE FROM items WHERE id = ?", (item_id,))

    def deactivate(self, item_id: int) -> None:
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE items SET active = 0, updated_at = ? WHERE id = ?",
                (_now(), item_id),
            )

    def usage_count(self, item: Item) -> int:
        with self.database.connect() as connection:
            row = connection.execute(
                """
                SELECT COUNT(*) AS count
                FROM document_positions
                WHERE description = ? AND unit = ? AND position_type = 'position'
                """,
                (item.description, item.unit),
            ).fetchone()
        return int(row["count"])

    @staticmethod
    def _from_row(row: sqlite3.Row) -> Item:
        return Item(
            id=row["id"],
            description=row["description"],
            unit=row["unit"],
            standard_price=_decimal(row["standard_price"]),
            vat_rate=_decimal(row["vat_rate"]),
            category=row["category"],
            active=bool(row["active"]),
        )


class DocumentRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    def list(
        self,
        document_type: str | None = None,
        search: str = "",
        status: str = "",
        customer_id: int | None = None,
        include_archived: bool = False,
    ) -> list[tuple[Document, str]]:
        query = """
            SELECT d.*, COALESCE(c.company_name, '') AS customer_name
            FROM documents d
            LEFT JOIN customers c ON c.id = d.customer_id
            WHERE 1=1
        """
        params: list[Any] = []
        if not include_archived:
            query += " AND d.archived = 0"
        if document_type:
            query += " AND d.type = ?"
            params.append(document_type)
        if status:
            query += " AND d.status = ?"
            params.append(status)
        if customer_id:
            query += " AND d.customer_id = ?"
            params.append(customer_id)
        if search.strip():
            like = f"%{search.strip()}%"
            query += """
                AND (d.number LIKE ? OR d.project LIKE ? OR d.your_reference LIKE ?
                     OR d.our_reference LIKE ? OR c.company_name LIKE ?)
            """
            params.extend([like, like, like, like, like])
        query += " ORDER BY d.date DESC, d.id DESC"
        with self.database.connect() as connection:
            rows = connection.execute(query, params).fetchall()
        return [(self._document_from_row(row), row["customer_name"]) for row in rows]

    def recent(self, limit: int = 8) -> list[tuple[Document, str]]:
        with self.database.connect() as connection:
            rows = connection.execute(
                """
                SELECT d.*, COALESCE(c.company_name, '') AS customer_name
                FROM documents d
                LEFT JOIN customers c ON c.id = d.customer_id
                WHERE d.archived = 0
                ORDER BY d.updated_at DESC, d.id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [(self._document_from_row(row), row["customer_name"]) for row in rows]

    def by_customer(self, customer_id: int) -> list[Document]:
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM documents WHERE customer_id = ? ORDER BY date DESC, id DESC",
                (customer_id,),
            ).fetchall()
        return [self._document_from_row(row) for row in rows]

    def get(self, document_id: int | None) -> Document | None:
        if document_id is None:
            return None
        with self.database.connect() as connection:
            row = connection.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
        return self._document_from_row(row) if row else None

    def get_positions(self, document_id: int) -> list[DocumentPosition]:
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM document_positions WHERE document_id = ? ORDER BY position_index",
                (document_id,),
            ).fetchall()
        return [self._position_from_row(row) for row in rows]

    def save(self, document: Document, positions: list[DocumentPosition]) -> int:
        timestamp = _now()
        with self.database.connect() as connection:
            if document.id:
                connection.execute(
                    """
                    UPDATE documents SET
                        type = ?, number = ?, date = ?, due_date = ?, customer_id = ?, status = ?,
                        project = ?, your_reference = ?, our_reference = ?, intro_text = ?,
                        closing_text = ?, payment_terms = ?, subtotal_excl_vat = ?, vat_total = ?,
                        total_incl_vat = ?, source_offer_id = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    self._document_values(document, timestamp, update=True),
                )
                document_id = document.id
            else:
                cursor = connection.execute(
                    """
                    INSERT INTO documents
                        (type, number, date, due_date, customer_id, status, project, your_reference,
                         our_reference, intro_text, closing_text, payment_terms, subtotal_excl_vat,
                         vat_total, total_incl_vat, source_offer_id, archived, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                    """,
                    self._document_values(document, timestamp, update=False),
                )
                document_id = int(cursor.lastrowid)
            self._save_positions(connection, document_id, positions)
            return document_id

    def update_status(self, document_id: int, status: str) -> None:
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE documents SET status = ?, updated_at = ? WHERE id = ?",
                (status, _now(), document_id),
            )

    def archive(self, document_id: int) -> None:
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE documents SET archived = 1, updated_at = ? WHERE id = ?",
                (_now(), document_id),
            )

    def delete(self, document_id: int) -> None:
        with self.database.connect() as connection:
            connection.execute("DELETE FROM documents WHERE id = ?", (document_id,))

    def add_payment(self, payment: Payment) -> int:
        with self.database.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO payments(document_id, payment_date, amount, note, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    payment.document_id,
                    payment.payment_date.isoformat(),
                    decimal_to_db(payment.amount),
                    payment.note,
                    _now(),
                ),
            )
            return int(cursor.lastrowid)

    def payments_for_document(self, document_id: int) -> list[Payment]:
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM payments WHERE document_id = ? ORDER BY payment_date",
                (document_id,),
            ).fetchall()
        return [
            Payment(
                id=row["id"],
                document_id=row["document_id"],
                payment_date=date.fromisoformat(row["payment_date"]),
                amount=_decimal(row["amount"]),
                note=row["note"],
            )
            for row in rows
        ]

    def _document_values(self, document: Document, timestamp: str, update: bool) -> tuple[Any, ...]:
        values: tuple[Any, ...] = (
            document.type,
            document.number,
            document.date.isoformat(),
            document.due_date.isoformat() if document.due_date else None,
            document.customer_id,
            document.status,
            document.project,
            document.your_reference,
            document.our_reference,
            document.intro_text,
            document.closing_text,
            document.payment_terms,
            decimal_to_db(document.subtotal_excl_vat),
            decimal_to_db(document.vat_total),
            decimal_to_db(document.total_incl_vat),
            document.source_offer_id,
        )
        if update:
            return (*values, timestamp, document.id)
        return (*values, timestamp, timestamp)

    def _save_positions(
        self,
        connection: sqlite3.Connection,
        document_id: int,
        positions: list[DocumentPosition],
    ) -> None:
        saved_ids: list[int] = []
        for index, position in enumerate(positions, start=1):
            values = (
                index,
                position.description,
                decimal_to_db(position.quantity),
                position.unit,
                decimal_to_db(position.unit_price),
                decimal_to_db(position.discount_percent),
                decimal_to_db(position.vat_rate),
                decimal_to_db(position.line_total_excl_vat),
                position.notes,
                position.position_type,
            )
            if position.id:
                cursor = connection.execute(
                    """
                    UPDATE document_positions SET
                        position_index = ?, description = ?, quantity = ?, unit = ?,
                        unit_price = ?, discount_percent = ?, vat_rate = ?,
                        line_total_excl_vat = ?, notes = ?, position_type = ?
                    WHERE id = ? AND document_id = ?
                    """,
                    (*values, position.id, document_id),
                )
                if cursor.rowcount:
                    saved_ids.append(position.id)
                    continue
            cursor = connection.execute(
                """
                INSERT INTO document_positions
                    (document_id, position_index, description, quantity, unit, unit_price,
                     discount_percent, vat_rate, line_total_excl_vat, notes, position_type)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (document_id, *values),
            )
            saved_ids.append(int(cursor.lastrowid))

        if saved_ids:
            placeholders = ",".join("?" for _ in saved_ids)
            connection.execute(
                f"DELETE FROM document_positions WHERE document_id = ? AND id NOT IN ({placeholders})",
                (document_id, *saved_ids),
            )
        else:
            connection.execute("DELETE FROM document_positions WHERE document_id = ?", (document_id,))

    @staticmethod
    def _document_from_row(row: sqlite3.Row) -> Document:
        return Document(
            id=row["id"],
            type=row["type"],
            number=row["number"],
            date=date.fromisoformat(row["date"]),
            due_date=_date_from_db(row["due_date"]),
            customer_id=row["customer_id"],
            status=row["status"],
            project=row["project"],
            your_reference=row["your_reference"],
            our_reference=row["our_reference"],
            intro_text=row["intro_text"],
            closing_text=row["closing_text"],
            payment_terms=row["payment_terms"],
            subtotal_excl_vat=_decimal(row["subtotal_excl_vat"]),
            vat_total=_decimal(row["vat_total"]),
            total_incl_vat=_decimal(row["total_incl_vat"]),
            source_offer_id=row["source_offer_id"],
        )

    @staticmethod
    def _position_from_row(row: sqlite3.Row) -> DocumentPosition:
        return DocumentPosition(
            id=row["id"],
            document_id=row["document_id"],
            position_index=row["position_index"],
            description=row["description"],
            quantity=_decimal(row["quantity"]),
            unit=row["unit"],
            unit_price=_decimal(row["unit_price"]),
            discount_percent=_decimal(row["discount_percent"]),
            vat_rate=_decimal(row["vat_rate"]),
            line_total_excl_vat=_decimal(row["line_total_excl_vat"]),
            notes=row["notes"],
            position_type=row["position_type"],
        )


class BackupRepository:
    def __init__(self, database: Database) -> None:
        self.backup = SafeDatabaseBackup(database)

    def backup_to(self, target_folder: Path) -> Path:
        return self.backup.backup_to(target_folder)

    def restore_from(self, backup_file: Path) -> Path:
        return self.backup.prepare_restore(backup_file)

    def validate_restore(self, backup_file: Path) -> None:
        self.backup.validate_restore(backup_file)
