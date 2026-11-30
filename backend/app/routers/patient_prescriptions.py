"""A patient uploads a new prescription; a pharmacist (or physician) confirms or rejects it.

    POST /patients/me/prescriptions                        patient, submit_prescriptions: upload a PNG or JPEG
    GET  /patients/me/prescriptions                        patient, submit_prescriptions: own uploads and status
    GET  /prescriptions/patient-uploads                    pharmacist, physician: pending uploads in scope
    POST /prescriptions/patient-uploads/{id}/confirm       pharmacist, physician, review_patient_prescriptions
    POST /prescriptions/patient-uploads/{id}/reject        pharmacist, physician, review_patient_prescriptions

The upload goes through the same checks and reader as /prescriptions/classify (app.routers.prescriptions) and the
image is never stored: only the fields read, the label, the confidence and the review flag are kept, as a pending
row. Nothing is added to the record until a person confirms it; no label confirms itself, and a row labelled
unsafe_dose, expired or needs_clarification, or sent to review by the reader, is confirmed only with checked_flags.
Confirm adds the medication with its reminder times in the same transaction (app.data.patient_rx_store.confirm).
The patient's recorded allergies (app.data.allergies_store) are checked against the drug read, as well as the allergy
line on the image (app.ml.rx.rules.with_recorded_allergies): a conflict holds the upload for review and is kept in
its fields as recorded_allergy_conflict. The admin holds neither permission.
Audit rows carry ids and status only, never the fields or a reason.
"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.data import allergies_store
from app.data import database_pg as db
from app.data import patient_rx_store as store
from app.ml.rx.rules import with_recorded_allergies
from app.routers import prescriptions as rx
from app.services import visibility as vis
from app.services.auth import require_role, roles_with
from app.services.rate_limit import READ, WRITE, limiter

router = APIRouter(tags=["patient-prescriptions"])

STATUS_TEXT = {"pending": "waiting for your pharmacist", "confirmed": "confirmed", "rejected": "not accepted"}
PATIENT_KEYS = ("id", "fields", "status", "reject_reason", "reminder_times", "created_at", "decided_at")


def _for_patient(row: dict) -> dict:
    return {**{k: row.get(k) for k in PATIENT_KEYS}, "status_text": STATUS_TEXT[row["status"]]}


class ConfirmBody(BaseModel):
    """Corrections to what the reader read; anything left out keeps the value read."""
    drug_name: str | None = Field(None, min_length=1, max_length=200)
    strength: str | None = Field(None, max_length=50)
    dose: str | None = Field(None, max_length=50)
    frequency: Literal["once_daily", "twice_daily"] | None = None
    checked_flags: bool = False


class RejectBody(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


@router.post("/patients/me/prescriptions", status_code=201)
@limiter.limit(WRITE)
async def upload_prescription(
    request: Request,
    user=Depends(require_role(roles_with("submit_prescriptions"), permission="submit_prescriptions")),
    classifier=Depends(rx.get_classifier),
):
    """Read the prescription image and keep what was read as a pending upload for the patient's pharmacist."""
    patient_id = await vis.own_patient_id(user)
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type not in rx.SIGNATURES:
        raise HTTPException(415, "Upload a PNG or JPEG image (Content-Type image/png or image/jpeg)")
    data = await rx.read_limited(request)
    rx.check_image(data, content_type)
    result = await run_in_threadpool(classifier.classify, data)
    del data   # the bytes go no further than the reader
    # the allergies on the patient's record count too, not only the allergy line the reader read
    fields, drug = dict(result.fields), result.fields.get("drug_name")
    label, reasons = with_recorded_allergies(result.label, result.reasons, drug,
                                             await allergies_store.active_substances(patient_id))
    conflict = reasons != result.reasons
    if conflict:
        fields["recorded_allergy_conflict"] = reasons[-1]
    row = await store.create_pending(patient_id, fields, label, result.confidence,
                                     result.needs_review or result.abstained or conflict, user["username"])
    await db.log_audit(user["username"], user["role"], "upload_prescription", patient_id, patient_id=patient_id,
                       details={"upload_id": row["id"], "status": "pending"})
    return _for_patient(row)


@router.get("/patients/me/prescriptions")
@limiter.limit(READ)
async def my_prescriptions(request: Request, user=Depends(require_role(roles_with("submit_prescriptions")))):
    """The patient's own uploads, newest first, in plain words."""
    patient_id = await vis.own_patient_id(user)
    rows = await store.list_for_patient(patient_id)
    await db.log_audit(user["username"], user["role"], "view_own_prescription_uploads", patient_id,
                       patient_id=patient_id, details={"rows_returned": len(rows)})
    return {"uploads": [_for_patient(r) for r in rows]}


@router.get("/prescriptions/patient-uploads")
@limiter.limit(READ)
async def pending_uploads(request: Request, user=Depends(require_role(roles_with("review_patient_prescriptions")))):
    """Pending uploads for the patients the caller may see (every patient for a pharmacist, the care team else)."""
    rows = await store.list_pending(**vis.scope_filter(user))
    await db.log_audit(user["username"], user["role"], "view_prescription_uploads", "prescriptions/patient-uploads",
                       details={"rows_returned": len(rows)})
    return {"uploads": [{**r, "flagged": store.is_flagged(r)} for r in rows]}


async def _pending_row(user: dict, upload_id: int) -> dict:
    row = await store.get(upload_id)
    if row is None:
        raise HTTPException(404, "No such upload")
    await vis.authorize_patient(user, row["patient_id"])
    if row["status"] != "pending":
        raise HTTPException(409, "This upload was already decided")
    return row


@router.post("/prescriptions/patient-uploads/{upload_id}/confirm")
@limiter.limit(WRITE)
async def confirm_upload(request: Request, upload_id: int, body: ConfirmBody,
                         user=Depends(require_role(roles_with("review_patient_prescriptions"),
                                                   permission="review_patient_prescriptions"))):
    """Add the medication and its dose reminders to the patient's record."""
    row = await _pending_row(user, upload_id)
    if store.is_flagged(row) and not body.checked_flags:
        raise HTTPException(409, "This prescription was flagged; check the flagged items before confirming")
    corrections = body.model_dump(exclude={"checked_flags"}, exclude_none=True)
    fields = {**row["fields"], **corrections}
    if not fields.get("drug_name") or fields.get("frequency") not in store.REMINDER_TIMES:
        raise HTTPException(422, "Add the medicine name and how often to take it (once or twice a day)")
    try:
        result = await store.confirm(upload_id, fields, user["username"])
    except store.NotPending:
        raise HTTPException(409, "This upload was already decided") from None
    await db.log_audit(user["username"], user["role"], "confirm_prescription_upload", str(upload_id),
                       patient_id=row["patient_id"],
                       details={"upload_id": upload_id, "status": "confirmed", "medication_id": result["medication_id"],
                                "corrected": bool(corrections)})
    return result


@router.post("/prescriptions/patient-uploads/{upload_id}/reject")
@limiter.limit(WRITE)
async def reject_upload(request: Request, upload_id: int, body: RejectBody,
                        user=Depends(require_role(roles_with("review_patient_prescriptions"),
                                                  permission="review_patient_prescriptions"))):
    """Close the upload with a reason the patient sees; nothing is added to the record."""
    row = await _pending_row(user, upload_id)
    try:
        result = await store.reject(upload_id, body.reason, user["username"])
    except store.NotPending:
        raise HTTPException(409, "This upload was already decided") from None
    # the reason is free text: only the id and status reach the audit row
    await db.log_audit(user["username"], user["role"], "reject_prescription_upload", str(upload_id),
                       patient_id=row["patient_id"], details={"upload_id": upload_id, "status": "rejected"})
    return result
