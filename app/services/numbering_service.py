from __future__ import annotations

from datetime import date

from app.models.entities import NumberSequence
from app.models.repositories import NumberSequenceRepository


class NumberingService:
    def __init__(self, sequence_repository: NumberSequenceRepository) -> None:
        self.sequence_repository = sequence_repository

    def preview_next(self, name: str, today: date | None = None) -> str:
        sequence = self._normalized_sequence(self.sequence_repository.get(name), today or date.today())
        return self._format(sequence)

    def generate(self, name: str, today: date | None = None) -> str:
        today = today or date.today()
        sequence = self._normalized_sequence(self.sequence_repository.get(name), today)
        number = self._format(sequence)
        sequence.next_number += 1
        self.sequence_repository.save(sequence)
        return number

    def update_sequence(
        self,
        name: str,
        prefix: str,
        start_number: int,
        next_number: int,
        year_reset: bool,
        format_template: str,
    ) -> None:
        sequence = self.sequence_repository.get(name)
        sequence.prefix = prefix
        sequence.start_number = max(1, start_number)
        sequence.next_number = max(1, next_number)
        sequence.year_reset = year_reset
        sequence.format_template = format_template.strip() or "{prefix}{year}-{number:04d}"
        self.sequence_repository.save(sequence)

    def _normalized_sequence(self, sequence: NumberSequence, today: date) -> NumberSequence:
        if sequence.year_reset and sequence.last_year != today.year:
            sequence.next_number = sequence.start_number
            sequence.last_year = today.year
            self.sequence_repository.save(sequence)
        return sequence

    @staticmethod
    def _format(sequence: NumberSequence) -> str:
        year = date.today().year if not sequence.last_year else sequence.last_year
        return sequence.format_template.format(
            prefix=sequence.prefix,
            year=year,
            short_year=str(year)[-2:],
            number=sequence.next_number,
        )
