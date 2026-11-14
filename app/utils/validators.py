from __future__ import annotations

import re


EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def validate_required(value: str, field_name: str) -> tuple[bool, str]:
    if not value.strip():
        return False, f"{field_name} ist erforderlich."
    return True, ""


def validate_email(value: str) -> tuple[bool, str]:
    if value.strip() and not EMAIL_PATTERN.match(value.strip()):
        return False, "Bitte geben Sie eine gültige E-Mail-Adresse ein."
    return True, ""
