"""Read-only queries behind the FHIR R4 API (app/routers/fhir.py, NFR-4.5.1). No writes.

Each function takes a patient_id the caller has already authorized (services/visibility.authorize_patient) and
returns plain dicts; app/services/fhir_resources.py maps them to FHIR resources.
"""
from __future__ import annotations

import uuid as uuid_mod

from sqlalchemy import desc, select

from app.data.database_pg import get_session
from app.data.models_pg import Diagnosis, LabResult, Medication, Patient, PatientAccount, Vital

# Observation searches return the newest rows of each kind, without paging (README, FHIR section)
OBSERVATION_LIMIT = 100


def _iso(value) -> str | None:
    return value.isoformat() if value else None


async def patient(patient_id: str) -> dict | None:
    """The patient row with the keys services/visibility.FIELD_GROUPS knows, plus `source`; None when there is
    none (a reference that is not a UUID included)."""
    try:
        pid = uuid_mod.UUID(patient_id)
    except ValueError:
        return None
    async with get_session() as session:
        p = (await session.execute(select(Patient).where(Patient.patient_id == pid))).scalar_one_or_none()
        if p is None:
            return None
        email = (await session.execute(
            select(PatientAccount.email).where(PatientAccount.patient_id == pid))).scalar()
    return {"patient_id": str(p.patient_id), "mrn": p.mrn, "first_name": p.first_name, "last_name": p.last_name,
            "date_of_birth": _iso(p.date_of_birth), "gender": p.gender, "address_city": p.address_city,
            "address_state": p.address_state, "address_zip": p.address_zip, "phone": p.phone, "email": email,
            "source": p.source or "synthetic"}


async def conditions(patient_id: str) -> list[dict]:
    pid = uuid_mod.UUID(patient_id)
    async with get_session() as session:
        rows = (await session.execute(select(Diagnosis).where(Diagnosis.patient_id == pid)
                                      .order_by(Diagnosis.onset_date, Diagnosis.condition))).scalars().all()
    return [{"id": str(d.diagnosis_id), "condition": d.condition, "icd10_code": d.icd10_code,
             "severity": d.severity, "status": d.status, "onset_date": _iso(d.onset_date),
             "resolved_date": _iso(d.resolved_date)} for d in rows]


async def medications(patient_id: str) -> list[dict]:
    pid = uuid_mod.UUID(patient_id)
    async with get_session() as session:
        rows = (await session.execute(select(Medication).where(Medication.patient_id == pid)
                                      .order_by(Medication.medication_name))).scalars().all()
    return [{"id": str(m.medication_id), "medication_name": m.medication_name, "rxnorm_code": m.rxnorm_code,
             "dosage": m.dosage, "frequency": m.frequency, "route": m.route, "start_date": _iso(m.start_date),
             "end_date": _iso(m.end_date), "active": m.active} for m in rows]


async def labs(patient_id: str, limit: int = OBSERVATION_LIMIT) -> list[dict]:
    pid = uuid_mod.UUID(patient_id)
    async with get_session() as session:
        rows = (await session.execute(select(LabResult).where(LabResult.patient_id == pid)
                                      .order_by(desc(LabResult.lab_date)).limit(limit))).scalars().all()
    return [{"id": str(r.lab_id), "test_name": r.test_name, "loinc_code": r.loinc_code, "value": r.value,
             "unit": r.unit, "reference_low": r.reference_low, "reference_high": r.reference_high,
             "flag": r.flag, "date": _iso(r.lab_date)} for r in rows]


async def vitals(patient_id: str, limit: int = OBSERVATION_LIMIT) -> list[dict]:
    pid = uuid_mod.UUID(patient_id)
    async with get_session() as session:
        rows = (await session.execute(select(Vital).where(Vital.patient_id == pid)
                                      .order_by(desc(Vital.vital_date)).limit(limit))).scalars().all()
    return [{"id": str(v.vital_id), "date": _iso(v.vital_date), "systolic_bp": v.systolic_bp,
             "diastolic_bp": v.diastolic_bp, "heart_rate": v.heart_rate, "temperature": v.temperature,
             "spo2": v.spo2, "weight_lbs": v.weight_lbs, "height_inches": v.height_inches} for v in rows]
