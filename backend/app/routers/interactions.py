"""Drug label interaction check for one patient (pharmacist, physician).

    GET /patients/{patient_id}/interaction-check   check_interactions: each pair of the patient's active
                                                   medicines against the other's FDA label text (openFDA)

Only generic drug names go to openFDA (app/services/fda_labels.py), never the patient id, MRN or name. The answer
says whether a label's drug interactions section mentions the other medicine, with the sentence and the label's
DailyMed link. It grades nothing and never says a pair is safe; a pharmacist confirms. The path is under
/patients, so the audit middleware in main.py records refused and failed calls; the success is logged here with
counts only, never the drug names.
"""
from fastapi import APIRouter, Depends, HTTPException, Request

from app.data import database_pg as db
from app.data import portal_store as store
from app.services import fda_labels
from app.services import visibility as vis
from app.services.auth import require_role, roles_with
from app.services.rate_limit import READ, limiter

router = APIRouter(tags=["interactions"])

NOTE = ("From FDA drug label text via openFDA. Not graded by severity and not a safety clearance; "
        "a pharmacist confirms.")
UNAVAILABLE = "Label check unavailable, try again or use Drugs.com."


@router.get("/patients/{patient_id}/interaction-check")
@limiter.limit(READ)
async def interaction_check(request: Request, patient_id: str,
                            user=Depends(require_role(roles_with("check_interactions")))):
    patient_id = await vis.authorize_patient(user, patient_id)
    names = await store.active_medication_names(patient_id)
    try:
        result = await fda_labels.interaction_check(names)
    except fda_labels.LabelsUnavailable:
        raise HTTPException(503, UNAVAILABLE) from None
    await db.log_audit(user["username"], user["role"], "view_interaction_check", patient_id, patient_id=patient_id,
                       details={"medicines": len(result["medicines"]), "pairs": len(result["pairs"]),
                                "pairs_found": sum(p["found"] for p in result["pairs"])})
    return {**result, "source": "openFDA drug label API (api.fda.gov/drug/label.json)", "note": NOTE}
