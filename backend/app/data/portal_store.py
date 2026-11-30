"""Queries behind app.routers.portal: refill flags, the coordinator's contact list, and booking visit dates.

Callers authorize first (app.services.visibility); these functions do not check access themselves.
"""
import uuid as uuid_mod
from datetime import date

from sqlalchemy import select

from app.data.database_pg import _care_team_ids, get_session, signup_visits_for
from app.data.models_pg import Medication, Patient, PatientAccount, SchedulingRecommendation
from app.data.models_portal import RefillFlag, ScheduledVisit

UPCOMING_STATUSES = ("approved", "modified", "pending")
SCHEDULABLE_STATUSES = ("approved", "modified")


class NotSchedulable(Exception):
    """The recommendation is not approved, so no visit date can be booked for it."""


async def patient_has_medication(patient_id: str, medication_name: str) -> bool:
    async with get_session() as session:
        row = await session.execute(select(Medication.medication_id).where(
            Medication.patient_id == uuid_mod.UUID(patient_id),
            Medication.medication_name == medication_name).limit(1))
        return row.first() is not None


async def active_medication_names(patient_id: str) -> list[str]:
    """Names of the patient's active medications, for the drug label interaction check."""
    async with get_session() as session:
        rows = await session.execute(select(Medication.medication_name).where(
            Medication.patient_id == uuid_mod.UUID(patient_id), Medication.active))
        return [r[0] for r in rows if r[0]]


async def create_refill_flag(patient_id: str, medication_name: str, issue: str, note: str, flagged_by: str) -> dict:
    async with get_session() as session:
        flag = RefillFlag(patient_id=uuid_mod.UUID(patient_id), medication_name=medication_name, issue=issue,
                          note=note or None, flagged_by=flagged_by)
        session.add(flag)
        await session.flush()
        return {"flag_id": flag.id, "medication_name": medication_name, "issue": issue, "status": "open"}


async def visits_for(patient_ids: list) -> dict[str, list[dict]]:
    """Upcoming follow-ups per patient, with the booked visit date when there is one."""
    if not patient_ids:
        return {}
    async with get_session() as session:
        result = await session.execute(
            select(SchedulingRecommendation, ScheduledVisit.visit_date)
            .outerjoin(ScheduledVisit,
                       ScheduledVisit.recommendation_id == SchedulingRecommendation.recommendation_id)
            .where(SchedulingRecommendation.patient_id.in_(patient_ids),
                   SchedulingRecommendation.status.in_(UPCOMING_STATUSES))
            .order_by(SchedulingRecommendation.recommended_window_start))
        out: dict[str, list[dict]] = await signup_visits_for(patient_ids)
        for r, visit_date in result:
            out.setdefault(str(r.patient_id), []).append({
                "recommendation_id": str(r.recommendation_id), "visit_type": r.recommended_visit_type,
                "window_start": str(r.recommended_window_start), "window_end": str(r.recommended_window_end),
                "status": r.status, "visit_date": str(visit_date) if visit_date else None})
        return out


async def care_team_contacts(care_team_of: str | None = None, limit: int = 200) -> list[dict]:
    """Name, contact and upcoming visits for the patients in scope. Nothing clinical is selected."""
    async with get_session() as session:
        query = (select(Patient.patient_id, Patient.mrn, Patient.first_name, Patient.last_name, Patient.age,
                        Patient.gender, Patient.address_city, Patient.address_state, Patient.address_zip,
                        PatientAccount.email)
                 .outerjoin(PatientAccount, PatientAccount.patient_id == Patient.patient_id))
        if care_team_of is not None:
            query = query.where(Patient.patient_id.in_(_care_team_ids(care_team_of)))
        rows = (await session.execute(query.order_by(Patient.mrn).limit(limit))).all()
    visits = await visits_for([r.patient_id for r in rows])
    return [{"patient_id": str(r.patient_id), "mrn": r.mrn, "first_name": r.first_name, "last_name": r.last_name,
             "age": r.age, "gender": r.gender, "address_city": r.address_city, "address_state": r.address_state,
             "address_zip": r.address_zip, "email": r.email,
             "upcoming_visits": visits.get(str(r.patient_id), [])} for r in rows]


async def schedule_visit(rec_id: str, visit_date: date, scheduled_by: str) -> dict:
    """Book (or move) the visit date of an approved recommendation. NotSchedulable for any other status."""
    rid = uuid_mod.UUID(rec_id)
    async with get_session() as session:
        rec = (await session.execute(select(SchedulingRecommendation)
                                     .where(SchedulingRecommendation.recommendation_id == rid))).scalar_one_or_none()
        if rec is None or rec.status not in SCHEDULABLE_STATUSES:
            raise NotSchedulable()
        row = await session.get(ScheduledVisit, rid)
        if row is None:
            session.add(ScheduledVisit(recommendation_id=rid, visit_date=visit_date, scheduled_by=scheduled_by))
        else:
            row.visit_date, row.scheduled_by = visit_date, scheduled_by
        return {"recommendation_id": rec_id, "status": rec.status, "visit_date": str(visit_date)}
