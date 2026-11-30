"""patient_allergies: allergies recorded for a patient by a clinician or by the patient.

One row per entry. A row is never deleted: a wrong entry is marked entered_in_error and stays for the record.
An explicit "no known drug allergies" is its own row (no_known_allergies true, no substance), so a patient with no
rows reads "Not recorded", never "No known allergies".
Uses the shared Base, so init_db() creates the table once this module is imported (app.data.allergies_store does).
"""
import re

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Index, Integer, String, func
from sqlalchemy.dialects.postgresql import UUID

from app.data.models_pg import Base

SOURCES = ("clinician", "patient")
SEVERITIES = ("mild", "moderate", "severe")
SUBSTANCE_MAX = 100
# letters, digits, spaces and - ' ( ) / . , so "ACE inhibitors" and "penicillin (amoxicillin)" both fit
TEXT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 '\-()/.,]*$")


def clean_text(v: str | None, label: str) -> str | None:
    """Collapsed whitespace; None when blank. Raises ValueError with a message a form can show.
    Mirrored by frontend/components/clinical/Allergies.tsx (checkAllergyText)."""
    if v is None or not v.strip():
        return None
    value = " ".join(v.split())
    if not TEXT.match(value):
        raise ValueError(f"{label} can use letters, numbers, spaces and - ' ( ) / . , only")
    return value


class PatientAllergy(Base):
    __tablename__ = "patient_allergies"
    id = Column(Integer, primary_key=True, autoincrement=True)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False)
    substance = Column(String(100))                     # None only for a no_known_allergies row
    reaction = Column(String(200))
    severity = Column(String(20))                       # mild, moderate, severe or None
    no_known_allergies = Column(Boolean, nullable=False, default=False)
    source = Column(String(20), nullable=False)         # clinician or patient
    recorded_by_role = Column(String(30), nullable=False)
    recorded_at = Column(DateTime, server_default=func.now(), nullable=False)
    status = Column(String(20), nullable=False, default="active")   # active, entered_in_error
    entered_in_error_by_role = Column(String(30))
    entered_in_error_at = Column(DateTime)
    __table_args__ = (Index("ix_patient_allergies_patient", "patient_id"),)
