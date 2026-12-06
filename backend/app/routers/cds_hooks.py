"""CDS Hooks (NFR-4.5.3): the model's risk bands as cards inside an EHR's patient view. Read only.

    GET  /cds-services                  discovery: one service, patient-risk, on the patient-view hook (no sign-in;
                                        it holds no patient data)
    POST /cds-services/patient-risk     the hook call: context.patientId -> one card per model target

A card gives the risk band (the patient page's risk_label: a probability band when calibrated, a rank when not), the
top factors behind the score in the narrative's words (narrative_label from app/ml/explain.py, as on the clinician
risk card and in the template narrative; "raises" or "lowers the score") and
"Clinician decision required". Cards never carry suggestions or actions, and the text never schedules, orders or
advises treatment (FR-3.4.1).

Access is that of POST /predict/{patient_id}: the view_predictions roles (physician, admin), the care-team scope (an
off-team or unknown patient is a 403) and the admin's redaction (MRN only, no factors, since they carry clinical
values). The token is the PredictiveCare sign-in token, not an EHR-signed CDS Hooks JWT. Each call writes an audit
row; refused and failed calls a refusal row (routers/fhir.RefusalAuditedRoute).
"""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.data.database_pg import log_audit
from app.routers.fhir import RefusalAuditedRoute, _short_ref
from app.services import visibility as vis
from app.services.auth import require_role, roles_with
from app.services.rate_limit import READ, limiter


class CdsRoute(RefusalAuditedRoute):
    async def patient_ref(self, request: Request) -> str | None:
        """The patient is context.patientId in the body (already read and cached by the handler)."""
        try:
            body = await request.json()
        except Exception:
            return None
        context = body.get("context") if isinstance(body, dict) else None
        return _short_ref(context.get("patientId")) if isinstance(context, dict) else None


router = APIRouter(tags=["cds-hooks"], route_class=CdsRoute)

SERVICE_ID = "patient-risk"
SERVICE = {
    "hook": "patient-view",
    "id": SERVICE_ID,
    "title": "PredictiveCare patient risk",
    "description": "Risk band for each model target, with the top factors behind each score, for clinician "
                   "review. Read only: it never schedules, orders or changes treatment.",
}
SOURCE = {"label": "PredictiveCare risk model"}

# The same names as the care-team alerts (frontend/lib/careAlerts.ts)
TARGET_LABELS = {"er_visit_30d": "ER visit, 30 days", "care_need_30d": "Care need, 30 days",
                 "care_need_90d": "Care need, 90 days"}
DECISION = ("Clinician decision required. This score supports review only: it does not schedule visits, change "
            "treatment or contact the patient.")
FACTORS_HEADING = "Top factors behind the model's score (they describe the score, not the outcome):"
WARN_LEVELS = {"high", "above_typical"}
VERBS = {"raises": "raises the score", "lowers": "lowers the score"}


def _target_label(target: str) -> str:
    return TARGET_LABELS.get(target, target.replace("_", " "))


def _card(summary: str, detail: str, indicator: str = "info") -> dict:
    return {"uuid": str(uuid.uuid4()), "summary": summary[:140], "detail": detail, "indicator": indicator,
            "source": dict(SOURCE)}


def risk_cards(predictions: dict) -> list[dict]:
    """Cards from main._predictions_or_reason output, already redacted for the caller's role."""
    if predictions.get("status") == "insufficient_data":
        return [_card("Not enough data for a risk score. Clinician decision required",
                      f"{predictions.get('reason') or 'Not enough recorded data for this patient.'}\n\n{DECISION}")]
    cards = []
    for target in sorted(predictions):
        p = predictions[target]
        label = _target_label(target)
        if not isinstance(p, dict) or "error" in p:
            cards.append(_card(f"{label}: risk score unavailable", DECISION))
            continue
        risk = p.get("risk_label") or "not ranked"
        band = f"Model risk band: **{risk}**"
        if p.get("calibrated") and p.get("probability") is not None:
            band += f" (probability {p['probability']:.0%})"
        parts = [band + "."]
        factors = (p.get("explanation") or {}).get("factors") or []
        if factors:
            parts.append("\n".join([FACTORS_HEADING] + [
                f"- {f['narrative_label']}: {VERBS.get(f.get('direction'), 'does not move the score')} "
                f"({f.get('contribution_pct', 0)}% of the top factors)" for f in factors]))
        parts.append(DECISION)
        if p.get("model_version"):
            parts.append(f"Model version {p['model_version']}.")
        cards.append(_card(f"{label}: {risk}. Clinician decision required", "\n\n".join(parts),
                           "warning" if p.get("risk_level") in WARN_LEVELS else "info"))
    return cards


class HookRequest(BaseModel):
    hook: str
    hookInstance: str
    context: dict


@router.get("/cds-services")
@limiter.limit(READ)
async def discovery(request: Request):
    return {"services": [SERVICE]}


@router.post(f"/cds-services/{SERVICE_ID}")
@limiter.limit("30/minute")   # the limit of POST /predict/{patient_id}
async def patient_risk(request: Request, body: HookRequest,
                       user=Depends(require_role(roles_with("view_predictions")))):
    if body.hook != "patient-view":
        raise HTTPException(400, "This service answers the patient-view hook")
    ref = body.context.get("patientId")
    if not isinstance(ref, str) or not ref.strip():
        raise HTTPException(400, "context.patientId is required")
    patient_id = await vis.authorize_patient(user, ref.strip())
    from app import main  # the served models live in main; imported late to avoid a cycle

    if not main.MODELS or not main.FEATURE_COLS:
        raise HTTPException(503, "Models not loaded")
    predictions = vis.redact_predictions(await main._predictions_or_reason(patient_id), user["role"])
    cards = risk_cards(predictions)
    await log_audit(user["username"], user["role"], "cds_patient_risk", patient_id, patient_id=patient_id,
                    details={"hook": "patient-view", "cards": len(cards)})
    return {"cards": cards}
