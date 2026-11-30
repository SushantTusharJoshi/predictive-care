"""Validation for the optional profile fields on /onboarding/complete.

Every field is optional. validate_profile() returns the cleaned values and a dict of field name -> message;
the router answers 422 with that dict when it is not empty. The frontend form mirrors these rules
(frontend/app/signup/complete/validation.ts). Values are never logged.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from app.data.models_allergies import SUBSTANCE_MAX, clean_text

NAME_MAX = 50
MAX_AGE = 120
VISIT_DAYS_AHEAD = 365
VISIT_TYPES = ("primary_care", "specialist", "telehealth", "urgent_care", "other")
ALLERGIES_MAX = 10   # substances in the sign-up allergies field, separated by commas

_NAME = re.compile(r"^[A-Za-z][A-Za-z '\-]*$")
_PHONE = re.compile(r"^\+?\d{7,15}$")


@dataclass(frozen=True)
class CleanProfile:
    first_name: str | None = None
    last_name: str | None = None
    date_of_birth: date | None = None
    phone: str | None = None
    visit_type: str | None = None
    visit_date: date | None = None
    allergies: tuple[str, ...] | None = None   # substances the patient typed; None means nothing recorded


def _blank(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def _name(v: str | None, label: str, errors: dict, key: str) -> str | None:
    if _blank(v):
        return None
    value = " ".join(str(v).split())
    if len(value) > NAME_MAX:
        errors[key] = f"{label} must be 1 to {NAME_MAX} characters."
    elif not _NAME.match(value):
        errors[key] = f"{label} can use letters, spaces, hyphens and apostrophes only."
    return value


def _date(v: str | None) -> date | None:
    try:
        return date.fromisoformat(str(v).strip())
    except ValueError:
        return None


def age_on(dob: date, today: date) -> int:
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def validate_profile(raw: dict, today: date | None = None) -> tuple[CleanProfile, dict[str, str]]:
    today = today or date.today()
    errors: dict[str, str] = {}
    first = _name(raw.get("first_name"), "First name", errors, "first_name")
    last = _name(raw.get("last_name"), "Last name", errors, "last_name")

    dob = None
    if not _blank(raw.get("date_of_birth")):
        dob = _date(raw["date_of_birth"])
        if dob is None:
            errors["date_of_birth"] = "Enter a real date (YYYY-MM-DD)."
        elif dob > today:
            errors["date_of_birth"] = "Date of birth cannot be in the future."
        elif age_on(dob, today) > MAX_AGE:
            errors["date_of_birth"] = f"Age must be 0 to {MAX_AGE} years."

    phone = None
    if not _blank(raw.get("phone")):
        phone = str(raw["phone"]).strip()
        if not _PHONE.match(phone):
            errors["phone"] = "Use 7 to 15 digits, with an optional leading +."

    visit_type = None if _blank(raw.get("visit_type")) else str(raw["visit_type"]).strip()
    if visit_type is not None and visit_type not in VISIT_TYPES:
        errors["visit_type"] = "Choose a visit type from the list."
    visit_date = None
    if not _blank(raw.get("visit_date")):
        visit_date = _date(raw["visit_date"])
        if visit_date is None:
            errors["visit_date"] = "Enter a real date (YYYY-MM-DD)."
        elif visit_date < today:
            errors["visit_date"] = "The visit date cannot be in the past."
        elif visit_date > today + timedelta(days=VISIT_DAYS_AHEAD):
            errors["visit_date"] = f"The visit date must be within {VISIT_DAYS_AHEAD} days."
    if visit_date is not None and visit_type is None and "visit_date" not in errors:
        errors["visit_type"] = "Choose a visit type for this date."
    if visit_type is not None and visit_date is None and "visit_date" not in errors:
        errors["visit_date"] = "Enter the visit date for this visit type."

    allergies: list[str] = []
    if not _blank(raw.get("allergies")):
        parts = [p for p in (" ".join(x.split()) for x in str(raw["allergies"]).split(",")) if p]
        try:
            allergies = [clean_text(p, "Allergies") for p in parts]
        except ValueError:
            errors["allergies"] = "Allergies can use letters, numbers, spaces and - ' ( ) / . only."
        if "allergies" not in errors and len(parts) > ALLERGIES_MAX:
            errors["allergies"] = f"List at most {ALLERGIES_MAX} allergies, separated by commas."
        elif "allergies" not in errors and any(len(p) > SUBSTANCE_MAX for p in parts):
            errors["allergies"] = f"Each allergy must be at most {SUBSTANCE_MAX} characters."

    clean = CleanProfile(first_name=first, last_name=last, date_of_birth=dob, phone=phone,
                         visit_type=visit_type, visit_date=visit_date,
                         allergies=tuple(dict.fromkeys(allergies)) if allergies and "allergies" not in errors else None)
    return clean, errors
