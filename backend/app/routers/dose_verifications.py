"""Low-trust "Yes" answers waiting for a clinician (FR-3.2.4; storage in app/data/models_adherence.py).

    GET  /care-alerts/unverified-doses                         physician, nurse: unverified answers for patients on
                                                                the caller's care team (status pending by default)
    GET  /patients/{patient_id}/unverified-doses               the same for one patient
    POST /patients/{patient_id}/unverified-doses/{id}/decision  confirm (the dose becomes taken) or reject (it stays
                                                                not taken); once only, with an audit row

Each item carries its evidence: the trust score at the time of the answer and the threshold it fell below. Until a
clinician confirms it, the answer counts as not taken in every adherence rate. Nothing here contacts the patient.
"""
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from pydantic import BaseModel, Field

from app.data import models_adherence as store
from app.data.database_pg import log_audit
from app.services import visibility as vis
from app.services.auth import require_role, roles_with
from app.services.rate_limit import READ, WRITE, limiter

router = APIRouter(tags=["dose-verifications"])

Status = Literal["pending", "confirmed", "rejected", "all"]


class DoseDecision(BaseModel):
    decision: Literal["confirm", "reject"]
    note: str = Field("", max_length=500)


def _same_patient(a, b) -> bool:
    try:
        return a is not None and uuid.UUID(str(a)) == uuid.UUID(str(b))
    except ValueError:
        return False


def _with_evidence(item: dict) -> dict:
    score, threshold = item.get("trust_score"), item.get("trust_threshold")
    if score is not None and threshold is not None:
        item["evidence"] = f"trust score {score:.2f}, below the {threshold:.2f} threshold"
    return item


@router.get("/care-alerts/unverified-doses")
@limiter.limit(READ)
async def unverified_queue(request: Request, status: Status = "pending",
                           user=Depends(require_role(roles_with("verify_doses")))):
    items = await store.list_verifications(status, **vis.scope_filter(user))
    await log_audit(user["username"], user["role"], "view_unverified_doses", "care-alerts/unverified-doses",
                    details={"outcome": "allowed", "status": status, "rows_returned": len(items)})
    return {"items": [_with_evidence(i) for i in items], "count": len(items)}


@router.get("/patients/{patient_id}/unverified-doses")
@limiter.limit(READ)
async def unverified_for_patient(request: Request, patient_id: str, status: Status = "pending",
                                 user=Depends(require_role(roles_with("verify_doses")))):
    patient_id = await vis.authorize_patient(user, patient_id)
    items = await store.list_verifications(status, patient_id=patient_id)
    await log_audit(user["username"], user["role"], "view_unverified_doses", patient_id, patient_id=patient_id,
                    details={"outcome": "allowed", "status": status, "rows_returned": len(items)})
    return {"items": [_with_evidence(i) for i in items], "count": len(items)}


@router.post("/patients/{patient_id}/unverified-doses/{verification_id}/decision")
@limiter.limit(WRITE)
async def decide(request: Request, patient_id: str, body: DoseDecision,
                 verification_id: int = Path(ge=1, le=2**31 - 1),
                 user=Depends(require_role(roles_with("verify_doses"), permission="verify_doses"))):
    patient_id = await vis.authorize_patient(user, patient_id)
    # an id that belongs to another patient gets the same answer as an unknown one
    if not _same_patient(await store.verification_patient_id(verification_id), patient_id):
        raise HTTPException(404, "Unverified dose answer not found")
    result = await store.decide_verification(verification_id, body.decision, user["username"], body.note.strip())
    if result is None:
        raise HTTPException(409, "This dose answer has already been reviewed")
    await log_audit(user["username"], user["role"], "review_unverified_dose", f"dose_verification/{verification_id}",
                    patient_id=patient_id, details={"outcome": "allowed", "decision": body.decision,
                                                    "verification_source": result["verification_source"]})
    return result
