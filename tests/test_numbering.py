from __future__ import annotations

import tempfile
import unittest
from datetime import date
from pathlib import Path

from app.models.database import Database
from app.models.entities import NumberSequence
from app.models.repositories import NumberSequenceRepository
from app.services.numbering_service import NumberingService


class NumberingTests(unittest.TestCase):
    def test_year_reset_and_preview(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Database(Path(temp_dir) / "test.sqlite3")
            database.initialize(seed_demo=False)
            repository = NumberSequenceRepository(database)
            repository.save(
                NumberSequence(
                    name="invoice",
                    prefix="",
                    next_number=42,
                    start_number=1,
                    year_reset=True,
                    last_year=2025,
                    format_template="{year}-{number:04d}",
                )
            )
            service = NumberingService(repository)

            self.assertEqual(service.preview_next("invoice", date(2026, 1, 2)), "2026-0001")
            self.assertEqual(service.generate("invoice", date(2026, 1, 2)), "2026-0001")
            self.assertEqual(service.generate("invoice", date(2026, 1, 3)), "2026-0002")

    def test_customer_number_format(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            database = Database(Path(temp_dir) / "test.sqlite3")
            database.initialize(seed_demo=False)
            repository = NumberSequenceRepository(database)
            repository.save(
                NumberSequence(
                    name="customer",
                    prefix="K-",
                    next_number=7,
                    start_number=1,
                    year_reset=False,
                    last_year=2026,
                    format_template="{prefix}{number:04d}",
                )
            )
            service = NumberingService(repository)

            self.assertEqual(service.generate("customer", date(2026, 5, 31)), "K-0007")


if __name__ == "__main__":
    unittest.main()
