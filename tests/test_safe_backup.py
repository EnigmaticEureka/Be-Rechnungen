import os
import sqlite3
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.models.database import Database, SCHEMA_VERSION
from app.models.database_backup import BackupError, SafeDatabaseBackup, validate_database
from app.services.instance_lock import acquire_database_lock


def create_database(path: Path, *, seed=True) -> Database:
    database = Database(path)
    database.initialize(seed_demo=seed)
    return database


def table_contents(database: Database) -> dict:
    tables = ("customers", "items", "documents", "document_positions", "payments", "settings", "number_sequences", "reminder_history")
    with database.connect() as connection:
        return {table: [tuple(row) for row in connection.execute(f'SELECT * FROM "{table}" ORDER BY rowid')] for table in tables}


def test_snapshot_and_staged_restore_preserve_all_data(tmp_path):
    source = create_database(tmp_path / "source.sqlite3")
    with source.connect() as connection:
        document_id = connection.execute("SELECT id FROM documents WHERE type='invoice' LIMIT 1").fetchone()[0]
        connection.execute("""INSERT INTO reminder_history
            (document_id, stage, letter_date, sent_date, due_date, amount, letter_text, invoice_number, customer_name, pdf_bytes, created_at)
            VALUES (?, 0, '2026-01-01', '2026-01-02', '2026-01-15', '42.00', 'Mahnung', 'R-1', 'Kunde', ?, '2026-01-02')""",
            (document_id, b"%PDF-original-snapshot"))
    expected = table_contents(source)
    source_backups = SafeDatabaseBackup(source)
    first = source_backups.backup_to(tmp_path / "backups")
    second = source_backups.backup_to(tmp_path / "backups")
    assert first != second and first.exists() and second.exists()
    validate_database(first)
    assert table_contents(Database(first)) == expected

    destination = create_database(tmp_path / "destination.sqlite3", seed=False)
    before = table_contents(destination)
    restore = SafeDatabaseBackup(destination)
    restore.prepare_restore(first)
    assert table_contents(destination) == before
    safety = restore.apply_pending_restore()
    assert safety and safety.exists()
    assert table_contents(Database(safety)) == before
    assert table_contents(destination) == expected
    assert not restore.pending_path.exists()
    destination.initialize(seed_demo=True)
    assert table_contents(destination) == expected


def test_online_backup_includes_committed_wal_data(tmp_path):
    database = create_database(tmp_path / "wal.sqlite3", seed=False)
    with database.connect() as connection:
        assert connection.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        connection.execute("INSERT INTO settings(key, value) VALUES ('wal_test', 'committed')")
        connection.commit()
        backup = SafeDatabaseBackup(database).backup_to(tmp_path / "backups")
        with sqlite3.connect(backup) as check:
            assert check.execute("SELECT value FROM settings WHERE key='wal_test'").fetchone()[0] == "committed"


def test_older_backup_restores_and_migrates(tmp_path):
    old = create_database(tmp_path / "old.sqlite3")
    with old.connect() as connection:
        connection.execute("DROP TABLE reminder_history")
        connection.execute("ALTER TABLE document_positions DROP COLUMN position_type")
        connection.execute("PRAGMA user_version=1")
        before = connection.execute("SELECT COUNT(*) FROM document_positions").fetchone()[0]
    validate_database(old.path)
    target = create_database(tmp_path / "target.sqlite3", seed=False)
    restore = SafeDatabaseBackup(target)
    restore.prepare_restore(old.path)
    restore.apply_pending_restore()
    target.initialize(seed_demo=True)
    with target.connect() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        assert connection.execute("SELECT COUNT(*) FROM document_positions").fetchone()[0] == before
        assert connection.execute("SELECT COUNT(*) FROM reminder_history").fetchone()[0] == 0
    assert list(tmp_path.glob("target_vor_mahnwesen_*.sqlite3"))


def test_restoring_empty_database_never_seeds_demo_data(tmp_path):
    empty = create_database(tmp_path / "empty.sqlite3", seed=False)
    target = create_database(tmp_path / "target.sqlite3")
    restore = SafeDatabaseBackup(target)
    restore.prepare_restore(empty.path)
    restore.apply_pending_restore()
    target.initialize(seed_demo=True)
    target.initialize(seed_demo=True)
    with target.connect() as connection:
        assert connection.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 0


def test_rejects_invalid_incomplete_future_and_active_database(tmp_path):
    target = create_database(tmp_path / "target.sqlite3")
    original = table_contents(target)
    restore = SafeDatabaseBackup(target)
    corrupt = tmp_path / "corrupt.sqlite3"
    corrupt.write_bytes(b"not a database")
    incomplete = tmp_path / "incomplete.sqlite3"
    with sqlite3.connect(incomplete) as connection:
        connection.execute("CREATE TABLE customers (id INTEGER)")
    future = create_database(tmp_path / "future.sqlite3", seed=False)
    with future.connect() as connection:
        connection.execute(f"PRAGMA user_version={SCHEMA_VERSION + 1}")
    for path in (corrupt, incomplete, future.path, target.path):
        with pytest.raises(BackupError):
            restore.prepare_restore(path)
        assert not restore.pending_path.exists()
        assert table_contents(target) == original


def test_incomplete_legacy_reminder_table_is_not_accepted(tmp_path):
    old = create_database(tmp_path / "old.sqlite3", seed=False)
    with old.connect() as connection:
        connection.execute("DROP TABLE reminder_history")
        connection.execute("CREATE TABLE reminder_history (id INTEGER)")
        connection.execute("PRAGMA user_version=1")
    with pytest.raises(BackupError, match="vollständige"):
        validate_database(old.path)


def test_snapshot_never_overwrites_existing_file(tmp_path):
    from app.models.database_backup import _snapshot

    source = create_database(tmp_path / "source.sqlite3")
    destination = tmp_path / "existing.sqlite3"
    destination.write_bytes(b"existing user data")
    with pytest.raises(FileExistsError):
        _snapshot(source.path, destination)
    assert destination.read_bytes() == b"existing user data"


def test_failed_safety_backup_and_replace_leave_live_data(tmp_path, monkeypatch):
    import app.models.database_backup as module

    source = create_database(tmp_path / "source.sqlite3")
    target = create_database(tmp_path / "target.sqlite3", seed=False)
    restore = SafeDatabaseBackup(target)
    restore.prepare_restore(source.path)
    before = table_contents(target)
    snapshot = module._snapshot
    monkeypatch.setattr(module, "_snapshot", lambda *args: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        restore.apply_pending_restore()
    assert table_contents(target) == before
    assert restore.pending_path.exists()
    monkeypatch.setattr(module, "_snapshot", snapshot)
    monkeypatch.setattr(module.os, "replace", lambda *args: (_ for _ in ()).throw(OSError("replace failed")))
    with pytest.raises(OSError):
        restore.apply_pending_restore()
    assert table_contents(target) == before
    backups = list(tmp_path.glob("be_rechungen_vor_wiederherstellung_*.sqlite3"))
    assert len(backups) == 1 and table_contents(Database(backups[0])) == before
    assert restore.pending_path.exists()


def test_active_wal_prevents_replacement_and_preserves_safety_backup(tmp_path):
    source = create_database(tmp_path / "source.sqlite3")
    target = create_database(tmp_path / "target.sqlite3", seed=False)
    restore = SafeDatabaseBackup(target)
    restore.prepare_restore(source.path)
    with target.connect() as connection:
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("INSERT INTO settings(key, value) VALUES ('active', 'kept')")
        connection.commit()
        with pytest.raises(BackupError, match="geöffnet"):
            restore.apply_pending_restore()
        assert connection.execute("SELECT value FROM settings WHERE key='active'").fetchone()[0] == "kept"
    assert list(tmp_path.glob("be_rechungen_vor_wiederherstellung_*.sqlite3"))
    assert restore.pending_path.exists()


def test_only_one_updated_instance_can_lock_database(tmp_path):
    path = tmp_path / "db.sqlite3"
    first = acquire_database_lock(path)
    assert first is not None
    try:
        assert acquire_database_lock(path) is None
    finally:
        first.unlock()
    second = acquire_database_lock(path)
    assert second is not None
    second.unlock()


def test_startup_applies_pending_restore_before_initialization(tmp_path, monkeypatch):
    import app.main as main_module

    source = create_database(tmp_path / "source.sqlite3")
    target = create_database(tmp_path / "target.sqlite3", seed=False)
    expected = table_contents(source)
    SafeDatabaseBackup(target).prepare_restore(source.path)
    messages = []

    class FakeApplication:
        def __init__(self, args):
            pass

        def setApplicationName(self, name):
            pass

        def setOrganizationName(self, name):
            pass

        def exec(self):
            return 0

    class FakeWindow:
        def __init__(self, database):
            assert table_contents(database) == expected

        def show(self):
            pass

    monkeypatch.setattr(main_module, "configure_logging", lambda: None)
    monkeypatch.setattr(main_module, "QApplication", FakeApplication)
    monkeypatch.setattr(main_module, "configure_application_appearance", lambda app: None)
    monkeypatch.setattr(main_module, "Database", lambda: target)
    monkeypatch.setattr(main_module, "MainWindow", FakeWindow)
    monkeypatch.setattr(main_module.QMessageBox, "information", lambda parent, title, text: messages.append(text))
    assert main_module.main() == 0
    assert messages and "Sicherheitskopie" in messages[0]
    assert list(tmp_path.glob("be_rechungen_vor_wiederherstellung_*.sqlite3"))
    lock = acquire_database_lock(target.path)
    assert lock is not None
    lock.unlock()


def test_invalid_pending_restore_is_preserved_without_changing_live_database(tmp_path, monkeypatch):
    import app.main as main_module

    target = create_database(tmp_path / "target.sqlite3")
    before = table_contents(target)
    restore = SafeDatabaseBackup(target)
    restore.pending_path.write_bytes(b"invalid pending database")
    errors = []

    class FakeApplication:
        def __init__(self, args):
            pass

        def setApplicationName(self, name):
            pass

        def setOrganizationName(self, name):
            pass

    monkeypatch.setattr(main_module, "configure_logging", lambda: None)
    monkeypatch.setattr(main_module, "QApplication", FakeApplication)
    monkeypatch.setattr(main_module, "configure_application_appearance", lambda app: None)
    monkeypatch.setattr(main_module, "Database", lambda: target)
    monkeypatch.setattr(main_module, "_show_start_error", errors.append)
    assert main_module.main() == 1
    assert "nicht ersetzt" in errors[0]
    assert table_contents(target) == before
    assert not restore.pending_path.exists()
    preserved = list(tmp_path.glob("be_rechungen_abgebrochene_wiederherstellung_*.sqlite3"))
    assert len(preserved) == 1 and preserved[0].read_bytes() == b"invalid pending database"
    lock = acquire_database_lock(target.path)
    assert lock is not None
    lock.unlock()


def test_second_instance_cannot_apply_pending_restore(tmp_path, monkeypatch):
    import app.main as main_module

    source = create_database(tmp_path / "source.sqlite3")
    target = create_database(tmp_path / "target.sqlite3", seed=False)
    before = table_contents(target)
    restore = SafeDatabaseBackup(target)
    restore.prepare_restore(source.path)
    first = acquire_database_lock(target.path)
    assert first is not None
    errors = []

    class FakeApplication:
        def __init__(self, args):
            pass

        def setApplicationName(self, name):
            pass

        def setOrganizationName(self, name):
            pass

    monkeypatch.setattr(main_module, "configure_logging", lambda: None)
    monkeypatch.setattr(main_module, "QApplication", FakeApplication)
    monkeypatch.setattr(main_module, "configure_application_appearance", lambda app: None)
    monkeypatch.setattr(main_module, "Database", lambda: target)
    monkeypatch.setattr(main_module, "_show_start_error", errors.append)
    try:
        assert main_module.main() == 1
        assert errors and "andere Instanzen" in errors[0]
        assert restore.pending_path.exists()
        assert table_contents(target) == before
    finally:
        first.unlock()
