from datetime import date, timedelta
from contextlib import closing
from decimal import Decimal
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from app.models.database import Database
from app.models.entities import Customer, Document, Payment
from app.models.repositories import CustomerRepository, DocumentRepository
from app.services.reminder_service import ReminderDraft, ReminderService


class ReminderTests(unittest.TestCase):
    def test_failed_backup_leaves_old_database_unchanged(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "old.sqlite3"
            db = Database(path)
            with db.connect() as conn:
                db._create_schema(conn)
                conn.execute("PRAGMA user_version = 1")
                conn.execute("INSERT INTO settings(key, value) VALUES ('important', 'unchanged')")
            with patch.object(db, "_backup_before_reminder_migration", side_effect=OSError("backup failed")):
                with self.assertRaises(OSError):
                    db.initialize(seed_demo=False)
            with closing(sqlite3.connect(path)) as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 1)
                self.assertEqual(conn.execute("SELECT value FROM settings WHERE key='important'").fetchone()[0], "unchanged")
                self.assertIsNone(conn.execute("SELECT name FROM sqlite_master WHERE name='reminder_history'").fetchone())

    def test_migration_backs_up_existing_data_and_is_repeatable(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "old.sqlite3"
            db = Database(path)
            with db.connect() as conn:
                db._create_schema(conn)
                conn.execute("PRAGMA user_version = 1")
                db._seed_demo_data(conn)
                conn.execute("INSERT INTO settings(key, value) VALUES ('important', 'unchanged')")
            tables = ("customers", "documents", "document_positions", "payments", "settings", "number_sequences")
            with closing(sqlite3.connect(path)) as conn:
                before = {table: conn.execute(f"SELECT * FROM {table}").fetchall() for table in tables}
            db.initialize(seed_demo=False)
            db.initialize(seed_demo=False)
            backups = list(path.parent.glob("old_vor_mahnwesen_*.sqlite3"))
            self.assertEqual(len(backups), 1)
            for check in (path, backups[0]):
                with closing(sqlite3.connect(check)) as conn:
                    self.assertEqual(conn.execute("SELECT value FROM settings WHERE key='important'").fetchone()[0], "unchanged")
                    self.assertEqual({table: conn.execute(f"SELECT * FROM {table}").fetchall() for table in tables}, before)
            with closing(sqlite3.connect(backups[0])) as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 1)
                self.assertIsNone(conn.execute("SELECT name FROM sqlite_master WHERE name='reminder_history'").fetchone())

    def test_reminder_snapshot_and_partial_payment_confirmation(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Database(Path(folder) / "test.sqlite3")
            db.initialize(seed_demo=False)
            customers, documents = CustomerRepository(db), DocumentRepository(db)
            customer = Customer(company_name="Muster AG", street="Weg 1", city="Musterstadt")
            customer.id = customers.save(customer)
            document = Document(number="R-1", customer_id=customer.id, status="Teilbezahlt", total_incl_vat=Decimal("100.00"))
            document.id = documents.save(document, [])
            service = ReminderService(db)
            draft = ReminderDraft(document.id, 0, date.today(), date.today() + timedelta(days=14), Decimal("40.00"), "Bitte bezahlen.")
            with self.assertRaisesRegex(ValueError, "bestätigen"):
                service.create_pdf(draft, document, customer, {})
            draft = ReminderDraft(document.id, 0, date.today(), date.today() + timedelta(days=14), Decimal("40.00"), "Bitte bezahlen.", True)
            pdf = service.create_pdf(draft, document, customer, {})
            self.assertTrue(pdf.startswith(b"%PDF"))
            self.assertEqual(service.history(document.id), [])
            reminder_id = service.record(draft, date.today(), pdf, document, customer)
            self.assertEqual(service.pdf_for_history(reminder_id), pdf)
            self.assertEqual(documents.get(document.id).status, "Teilbezahlt")
            self.assertEqual(documents.get(document.id).total_incl_vat, Decimal("100.00"))
            with self.assertRaises(sqlite3.IntegrityError):
                documents.delete(document.id)
            self.assertEqual(len(service.history(document.id)), 1)

    def test_payments_require_confirmation_and_paid_invoices_are_excluded(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Database(Path(folder) / "test.sqlite3")
            db.initialize(seed_demo=False)
            documents = DocumentRepository(db)
            document = Document(number="R-2", status="Offen", total_incl_vat=Decimal("100"))
            document.id = documents.save(document, [])
            documents.add_payment(Payment(document_id=document.id, amount=Decimal("10")))
            draft = ReminderDraft(document.id, 0, date.today(), date.today(), Decimal("90"), "Bitte bezahlen.")
            service = ReminderService(db)
            with self.assertRaisesRegex(ValueError, "bestätigen"):
                service.validate(draft, document)
            document.status = "Bezahlt"
            with self.assertRaisesRegex(ValueError, "Rechnungsstatus"):
                service.validate(draft, document)


if __name__ == "__main__":
    unittest.main()
