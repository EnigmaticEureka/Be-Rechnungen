from __future__ import annotations

import csv
from pathlib import Path

from app.models.entities import DOCUMENT_TYPE_INVOICE
from app.models.repositories import BackupRepository, CustomerRepository, DocumentRepository
from app.utils.money import format_chf


class BackupService:
    def __init__(
        self,
        backup_repository: BackupRepository,
        customer_repository: CustomerRepository,
        document_repository: DocumentRepository,
    ) -> None:
        self.backup_repository = backup_repository
        self.customer_repository = customer_repository
        self.document_repository = document_repository

    def backup_database(self, target_folder: Path) -> Path:
        return self.backup_repository.backup_to(target_folder)

    def restore_database(self, backup_file: Path) -> Path:
        return self.backup_repository.restore_from(backup_file)

    def validate_restore(self, backup_file: Path) -> None:
        self.backup_repository.validate_restore(backup_file)

    def export_customers_csv(self, target_file: Path) -> Path:
        customers = self.customer_repository.list()
        target_file.parent.mkdir(parents=True, exist_ok=True)
        with target_file.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.writer(handle, delimiter=";")
            writer.writerow(["Kundennummer", "Firma / Name", "Ansprechpartner", "Strasse", "PLZ", "Ort", "Telefon", "E-Mail"])
            for customer in customers:
                writer.writerow(
                    [
                        customer.customer_number,
                        customer.company_name,
                        customer.contact_person,
                        customer.street,
                        customer.postal_code,
                        customer.city,
                        customer.phone,
                        customer.email,
                    ]
                )
        return target_file

    def export_documents_csv(self, target_file: Path) -> Path:
        documents = self.document_repository.list(include_archived=True)
        target_file.parent.mkdir(parents=True, exist_ok=True)
        with target_file.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.writer(handle, delimiter=";")
            writer.writerow(["Typ", "Nummer", "Datum", "Kunde", "Status", "Betrag", "Bezahlt / Offen"])
            for document, customer_name in documents:
                paid_state = "Bezahlt" if document.type == DOCUMENT_TYPE_INVOICE and document.status == "Bezahlt" else "Offen"
                writer.writerow(
                    [
                        document.german_type,
                        document.number,
                        document.date.isoformat(),
                        customer_name,
                        document.status,
                        format_chf(document.total_incl_vat),
                        paid_state,
                    ]
                )
        return target_file
