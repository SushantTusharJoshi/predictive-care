"""Queries behind app.routers.patient_prescriptions: patient uploads, the pharmacist queue and the decision.

Callers authorize first (app.services.visibility); these functions do not check access themselves.
confirm() writes the medication, its reminder times and the decision in one transaction, so the reminder schedule
(app.services.reminders reads medications.reminder_time_1/2) has the new doses as soon as the row is confirmed.
"""
import uuid as uuid_mod
from datetime import datetime

from sqlalchemy import select

from app.data.database_pg import _care_team_ids, get_session
from app.data.models_patient_rx import PatientPrescription
from app.data.models_pg import Medication, Patient

# Dose times per frequency the reader can read (app.ml.rx.extract.parse_frequency)
REMINDER_TIMES = {"once_daily": ("08:00",), "twice_daily": ("08:00", "20:00")}
# A row with one of these labels, or one the reader sent to review, is confirmed only with checked_flags
FLAGGED_LABELS = ("unsafe_dose", "expired", "needs_clarification")


class NotPending(Exception):
    """The upload was already confirmed or rejected."""


def is_flagged(row: dict) -> bool:
    return row["label"] in FLAGGED_LABELS or bool(row["needs_review"])


def _row(r: PatientPrescription, med: Medication | None = None) -> dict:
    out = {"id": r.id, "patient_id": str(r.patient_id), "fields": r.fields, "label": r.label,
           "confidence": r.confidence, "needs_review": r.needs_review, "status": r.status,
           "reject_reason": r.reject_reason, "created_at": r.created_at.isoformat() if r.created_at else None,
           "decided_at": r.decided_at.isoformat() if r.decided_at else None}
    out["reminder_times"] = [t for t in (med.reminder_time_1, med.reminder_time_2) if t] if med else []
    return out


async def create_pending(patient_id: str, fields: dict, label: str, confidence: float, needs_review: bool,
                         uploaded_by: str) -> dict:
    async with get_session() as session:
        row = PatientPrescription(patient_id=uuid_mod.UUID(patient_id), fields=fields, label=label,
                                  confidence=confidence, needs_review=needs_review, status="pending",
                                  uploaded_by=uploaded_by)
        session.add(row)
        await session.flush()
        await session.refresh(row)
        return _row(row)


async def list_for_patient(patient_id: str, limit: int = 20) -> list[dict]:
    """The patient's own uploads, newest first, with the reminder times of a confirmed one."""
    async with get_session() as session:
        result = await session.execute(
            select(PatientPrescription, Medication)
            .outerjoin(Medication, Medication.medication_id == PatientPrescription.medication_id)
            .where(PatientPrescription.patient_id == uuid_mod.UUID(patient_id))
            .order_by(PatientPrescription.id.desc()).limit(limit))
        return [_row(r, med) for r, med in result]


async def list_pending(care_team_of: str | None = None, limit: int = 100) -> list[dict]:
    """Pending uploads in scope, oldest first, with the patient's MRN and name."""
    async with get_session() as session:
        query = (select(PatientPrescription, Patient.mrn, Patient.first_name, Patient.last_name)
                 .join(Patient, Patient.patient_id == PatientPrescription.patient_id)
                 .where(PatientPrescription.status == "pending"))
        if care_team_of is not None:
            query = query.where(PatientPrescription.patient_id.in_(_care_team_ids(care_team_of)))
        result = await session.execute(query.order_by(PatientPrescription.id).limit(limit))
        return [{**_row(r), "mrn": mrn, "patient_name": f"{first or ''} {last or ''}".strip()}
                for r, mrn, first, last in result]


async def get(upload_id: int) -> dict | None:
    async with get_session() as session:
        row = await session.get(PatientPrescription, upload_id)
        return _row(row) if row else None


async def confirm(upload_id: int, fields: dict, decided_by: str) -> dict:
    """Add the medication with its reminder times and mark the upload confirmed, in one transaction."""
    async with get_session() as session:
        row = (await session.execute(select(PatientPrescription).where(PatientPrescription.id == upload_id)
                                     .with_for_update())).scalar_one()
        if row.status != "pending":
            raise NotPending()
        times = REMINDER_TIMES[fields["frequency"]]
        dosage = ", ".join(v for v in (fields.get("strength"), fields.get("dose")) if v) or None
        med = Medication(patient_id=row.patient_id, medication_name=fields["drug_name"], dosage=dosage,
                         frequency=fields["frequency"], route=fields.get("route"),
                         start_date=datetime.now().date(), active=True, reminder_time_1=times[0],
                         reminder_time_2=times[1] if len(times) > 1 else None)
        session.add(med)
        await session.flush()
        row.fields = fields
        row.status, row.medication_id = "confirmed", med.medication_id
        row.decided_by, row.decided_at = decided_by, datetime.now()
        await session.flush()
        # the new medicine joins the patient's claim reliability state in this same transaction
        from app.services.claim_reliability import record_event
        await record_event(str(row.patient_id), {"kind": "medication", "date": med.start_date.isoformat(),
                                                 "med": med.medication_name}, session=session)
        return {**_row(row, med), "medication_id": str(med.medication_id)}


async def reject(upload_id: int, reason: str, decided_by: str) -> dict:
    async with get_session() as session:
        row = (await session.execute(select(PatientPrescription).where(PatientPrescription.id == upload_id)
                                     .with_for_update())).scalar_one()
        if row.status != "pending":
            raise NotPending()
        row.status, row.reject_reason = "rejected", reason
        row.decided_by, row.decided_at = decided_by, datetime.now()
        await session.flush()
        return _row(row)
