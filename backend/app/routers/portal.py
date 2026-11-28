"""Portal actions for the pharmacist and the coordinator (PC-R1 screens).

    POST /patients/{patient_id}/refill-flags   pharmacist, flag_refills: record a refill problem (refill_flags)
    GET  /schedule/care-team                   coordinator: care-team patients with name, contact, upcoming visits
    POST /schedule/{rec_id}/visit-date         coordinator, schedule_visits: book the date of an approved visit

Every path is under /patients or /schedule, so the audit middleware in main.py logs refused and failed calls;
each route logs its own success. Access goes through app.services.visibility like every other patient route.
"""
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.data import database_pg as db
from app.data import portal_store as store
from app.services import visibility as vis
from app.services.auth import require_role, roles_with
from app.services.rate_limit import READ, WRITE, limiter

router = APIRouter(tags=["portal"])


class RefillFlagBody(BaseModel):
    medication_name: str = Field(min_length=1, max_length=200)
    issue: Literal["late_refill", "missed_pickup", "supply_gap", "other"]
    note: str = Field("", max_length=500)


class VisitDateBody(BaseModel):
    visit_date: date


@router.post("/patients/{patient_id}/refill-flags", status_code=201)
@limiter.limit(WRITE)
async def flag_refill(request: Request, patient_id: str, body: RefillFlagBody,
                      user=Depends(require_role(roles_with("flag_refills"), permission="flag_refills"))):
    """Record a refill problem for one of the patient's medications. It changes nothing else."""
    patient_id = await vis.authorize_patient(user, patient_id)
    if not await store.patient_has_medication(patient_id, body.medication_name):
        raise HTTPException(422, "This patient has no such medication")
    flag = await store.create_refill_flag(patient_id, body.medication_name, body.issue, body.note, user["username"])
    # only the fixed issue code goes to the audit row, never the free-text note
    await db.log_audit(user["username"], user["role"], "flag_refill", patient_id, patient_id=patient_id,
                       details={"issue": body.issue})
    return flag


@router.get("/schedule/care-team")
@limiter.limit(READ)
async def care_team_contacts(request: Request, user=Depends(require_role(roles_with("view_contact")))):
    """The coordinator's patients: MRN, name, contact and upcoming visits, redacted to the role's view."""
    rows = await store.care_team_contacts(**vis.scope_filter(user))
    await db.log_audit(user["username"], user["role"], "view_care_team_contacts", "schedule",
                       details={"rows_returned": len(rows)})
    return {"patients": vis.redact_rows(rows, user["role"])}


@router.post("/schedule/{rec_id}/visit-date")
@limiter.limit(WRITE)
async def schedule_visit(request: Request, rec_id: str, body: VisitDateBody,
                         user=Depends(require_role(roles_with("schedule_visits"), permission="schedule_visits"))):
    """Set the visit date on an approved recommendation; 409 while it is pending or after a rejection."""
    patient_id = await vis.authorize_recommendation(user, rec_id)
    try:
        result = await store.schedule_visit(rec_id, body.visit_date, user["username"])
    except store.NotSchedulable:
        raise HTTPException(409, "Only approved recommendations can be scheduled") from None
    await db.log_audit(user["username"], user["role"], "schedule_visit", rec_id, patient_id=patient_id)
    return result
