from pathlib import Path

from PySide6.QtCore import QLockFile


def acquire_database_lock(database_path: Path) -> QLockFile | None:
    path = database_path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(path.with_name(f"{path.name}.lock")))
    lock.setStaleLockTime(0)
    return lock if lock.tryLock(0) else None
