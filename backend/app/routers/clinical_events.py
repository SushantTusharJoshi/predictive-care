"""Record a dispensed refill (pharmacist) or a visit (physician, nurse) for a patient in scope.

    POST /patients/{ref}/refills      pharmacist, record_refills: medicine, date dispensed, days of supply
    POST /patients/{ref}/encounters   physician and nurse, record_encounters: date, type, reason for the visit

Each writes its source row and updates the patient's claim reliability in the same transaction, so a clinician who
opens the record next sees the effect. Audit rows carry ids and status only, never the medicine or the reason.
"""
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, field_validator

from app.data import clinical_events_store as store
from app.data import database_pg as db
from app.services import visibility as vis
from app.services.auth import require_role, roles_with
from app.services.rate_limit import WRITE, limiter

router = APIRouter(tags=["clinical-events"])


def _not_future(v: date) -> date:
    if v > date.today():
        raise ValueError("The date cannot be in the future")
    return v


class RefillBody(BaseModel):
    medication_name: str = Field(min_length=1, max_length=200)
    refill_date: date
    supply_days: int = Field(ge=1, le=365)
    _date = field_validator("refill_date")(_not_future)


class EncounterBody(BaseModel):
    encounter_date: date
    encounter_type: Literal["er", "urgent_care", "office_visit", "telehealth"]
    reason: str = Field(min_length=1, max_length=200)
    _date = field_validator("encounter_date")(_not_future)


@router.post("/patients/{patient_id}/refills", status_code=201)
@limiter.limit(WRITE)
async def record_refill(request: Request, patient_id: str, body: RefillBody,
                        user=Depends(require_role(roles_with("record_refills"), permission="record_refills"))):
    patient_id = await vis.authorize_patient(user, patient_id)
    result = await store.record_refill(patient_id, body.medication_name.strip(), body.refill_date, body.supply_days)
    await db.log_audit(user["username"], user["role"], "record_refill", patient_id, patient_id=patient_id,
                       details={"refill_id": result["refill_id"], "status": "recorded"})
    return result


@router.post("/patients/{patient_id}/encounters", status_code=201)
@limiter.limit(WRITE)
async def record_encounter(request: Request, patient_id: str, body: EncounterBody,
                           user=Depends(require_role(roles_with("record_encounters"), permission="record_encounters"))):
    patient_id = await vis.authorize_patient(user, patient_id)
    result = await store.record_encounter(patient_id, body.encounter_date, body.encounter_type, body.reason.strip())
    await db.log_audit(user["username"], user["role"], "record_encounter", patient_id, patient_id=patient_id,
                       details={"encounter_id": result["encounter_id"], "status": "recorded"})
    return result
