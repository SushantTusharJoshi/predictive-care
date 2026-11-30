"""Record a patient's allergies, or mark one entered in error.

    POST /patients/{ref}/allergies                        record_allergies: physician, nurse (care team),
                                                          pharmacist (shared pharmacy scope), patient (own record)
    POST /patients/{ref}/allergies/{id}/entered-in-error  correct_allergies: physician, nurse, pharmacist

The active entries reach clinicians, the pharmacist and the patient as the "allergies" field of the patient record
(app.services.visibility, field group "allergies"); the de-identified admin never gets the field. Nothing is ever
deleted: a wrong entry is marked entered in error. Audit rows carry ids and status only, never the substance.
"""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator, model_validator

from app.data import allergies_store as store
from app.data import database_pg as db
from app.data.models_allergies import SEVERITIES, SUBSTANCE_MAX, clean_text
from app.services import visibility as vis
from app.services.auth import require_role, roles_with
from app.services.rate_limit import WRITE, limiter

router = APIRouter(tags=["allergies"])

class AllergyBody(BaseModel):
    substance: str | None = Field(None, max_length=SUBSTANCE_MAX)
    reaction: str | None = Field(None, max_length=200)
    severity: str | None = None
    no_known_allergies: bool = False

    @field_validator("substance")
    @classmethod
    def _substance(cls, v):
        return clean_text(v, "The substance")

    @field_validator("reaction")
    @classmethod
    def _reaction(cls, v):
        return clean_text(v, "The reaction")

    @field_validator("severity")
    @classmethod
    def _severity(cls, v):
        if v in (None, ""):
            return None
        if v not in SEVERITIES:
            raise ValueError("Choose mild, moderate or severe")
        return v

    @model_validator(mode="after")
    def _one_kind(self):
        if self.no_known_allergies and (self.substance or self.reaction or self.severity):
            raise ValueError("No known drug allergies takes no substance, reaction or severity")
        if not self.no_known_allergies and not self.substance:
            raise ValueError("Enter the substance")
        return self


@router.post("/patients/{patient_id}/allergies", status_code=201)
@limiter.limit(WRITE)
async def add_allergy(request: Request, patient_id: str, body: AllergyBody,
                      user=Depends(require_role(roles_with("record_allergies"), permission="record_allergies"))):
    patient_id = await vis.authorize_patient(user, patient_id)
    source = "patient" if user["role"] == "patient" else "clinician"
    try:
        row = await store.add(patient_id, source=source, role=user["role"], substance=body.substance,
                              reaction=body.reaction, severity=body.severity,
                              no_known_allergies=body.no_known_allergies)
    except store.Conflict:
        raise HTTPException(409, "Allergies are recorded for this patient. Mark them entered in error first.") from None
    await db.log_audit(user["username"], user["role"], "record_allergy", patient_id, patient_id=patient_id,
                       details={"allergy_id": row["allergy_id"], "status": "recorded"})
    return {"allergy_id": row["allergy_id"], "status": "recorded"}


@router.post("/patients/{patient_id}/allergies/{allergy_id}/entered-in-error")
@limiter.limit(WRITE)
async def allergy_entered_in_error(request: Request, patient_id: str, allergy_id: int,
                                   user=Depends(require_role(roles_with("correct_allergies"),
                                                             permission="correct_allergies"))):
    patient_id = await vis.authorize_patient(user, patient_id)
    if not await store.mark_entered_in_error(patient_id, allergy_id, user["role"]):
        raise HTTPException(404, "No active allergy entry with this id for this patient")
    await db.log_audit(user["username"], user["role"], "allergy_entered_in_error", patient_id, patient_id=patient_id,
                       details={"allergy_id": allergy_id, "status": "entered_in_error"})
    return {"allergy_id": allergy_id, "status": "entered_in_error"}
