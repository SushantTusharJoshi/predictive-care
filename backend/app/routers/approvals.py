"""Approval queue and admin oversight routes (PC-F5, PC-R1).

    GET  /approvals/queue                  physician, nurse, coordinator (care-team patients only)
    POST /approvals/{rec_id}/decision      physician, nurse on the patient's care team (approve_recommendations)
    POST /approvals/flags/{flag_id}/resolve  the patient's physician marks an admin flag reviewed
    GET  /oversight                        admin (flag_decisions): against-model, overdue, open flags
    POST /oversight/{rec_id}/flag          admin: ask the patient's physician to look again

Who sees what:
- physician and nurse: every field, including the risk score, band and the free-text reason. Open admin
  flags are shown to physicians only, and a physician may re-decide a flagged recommendation.
- coordinator: name, MRN, visit and window, status, reason category and booking. No prediction type, risk
  score, band or reason text. Cannot decide; books approved or modified visits through
  POST /schedule/{rec_id}/visit-date (app/routers/portal.py), which the queue shows.
- admin: never decides. May read GET /schedule/pending de-identified (MRN and risk only, for oversight),
  never the approvals queue. Oversight rows carry the MRN only and the reason category, never the
  clinician's text (app.services.oversight.admin_row).

Every action writes one audit row (_audit); refused calls are written by the audit middleware in main.py.
Audit details hold the verb and category only, never the reason text.
"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

import app.data.database_pg as db
from app.services import approvals as svc
from app.services import oversight
from app.services import visibility as vis
from app.services.auth import effective_permissions, require_role, roles_with
from app.services.rate_limit import READ, WRITE, limiter
from app.services.recommendation_rules import VISIT_TYPES
from app.services.reliance import DecisionTiming, timing_details

router = APIRouter(tags=["approvals"])

QUEUE_ROLES = sorted(set(roles_with("approve_recommendations")) | set(roles_with("schedule_visits")))
FLAG_REVIEWER = "physician"   # flags go to the patient's physician
VISIT_FILTERS = (*VISIT_TYPES, "follow_up")   # follow_up: the "Suggest follow-up" button's rows

# The coordinator's view of a queue row: contact and scheduling, nothing clinical
COORDINATOR_FIELDS = ("recommendation_id", "patient_id", "mrn", "patient_name", "visit_type", "window_start",
                      "window_end", "status", "created_at", "decided_by", "decided_at", "reason_category",
                      "scheduled_for", "scheduled_by")


class DecisionRequest(DecisionTiming):
    # DecisionTiming: optional rationale_viewed and decision_seconds, kept in the audit row only (app.services.reliance)
    action: Literal["approved", "rejected", "modified"]
    reason_category: str | None = Field(None, max_length=30)
    reason: str = Field("", max_length=2000)


class FlagRequest(BaseModel):
    reason: str = Field(..., max_length=1000)


async def _audit(user: dict, action: str, resource: str, patient_id: str | None = None,
                 details: dict | None = None) -> None:
    await db.log_audit(user["username"], user["role"], action, resource, patient_id=patient_id,
                       details={"outcome": "allowed", **(details or {})})


def _thresholds() -> dict[str, float]:
    from app import main  # the served bundle lives in main; imported late to avoid a cycle
    return oversight.model_thresholds(dict(main.MODELS))


def _calibration() -> dict[str, bool | None]:
    """{target: calibrated} for the served models; None when the bundle does not say (treated as calibrated)."""
    from app import main
    return {name: main._is_calibrated(data) for name, data in dict(main.MODELS).items()}


def _present(row: dict, role: str, thresholds, flag: dict | None, calibrated=None) -> dict:
    if not vis.sees(role, "predictions"):
        return vis.redact_recommendation({k: row.get(k) for k in COORDINATOR_FIELDS}, role)
    out = dict(row)
    if not vis.sees(role, "diagnoses"):
        out.pop("specialty", None)   # FR-3.3.2: it comes from the diagnoses, which the admin does not see
    out["risk_band"] = svc.risk_band(row.get("prediction_type"), row.get("predicted_probability"), calibrated)
    out["threshold"] = oversight._threshold(row.get("prediction_type"), thresholds)
    if role == FLAG_REVIEWER:
        out["flag"] = flag
    return out


# ━━━ Queue ━━━

@router.get("/approvals/queue")
@limiter.limit(READ)
async def approval_queue(
    request: Request,
    status: Literal["pending", "approved", "modified", "rejected", "decided", "all"] = "pending",
    visit_type: str = "", prediction_type: str = Query("", max_length=50),
    risk_band: Literal["", "high", "medium", "low"] = "", flagged: bool = False,
    user=Depends(require_role(QUEUE_ROLES)),
):
    role = user["role"]
    clinical = vis.sees(role, "predictions")
    if not clinical and (prediction_type or risk_band):
        raise HTTPException(403, "Your role cannot filter by model risk")
    if flagged and role != FLAG_REVIEWER:
        raise HTTPException(403, "Review flags are shown to the patient's physician only")
    if visit_type and visit_type not in VISIT_FILTERS:
        raise HTTPException(422, f"visit_type must be one of {', '.join(VISIT_FILTERS)}")
    # a flag can sit on a decided recommendation, so the physician's flagged view spans every status
    statuses = svc.STATUSES if flagged else svc.STATUS_FILTERS[status]
    rows = await svc.list_queue(statuses, **vis.scope_filter(user), visit_type=visit_type,
                                prediction_type=prediction_type)
    thresholds = _thresholds()
    flags = await svc.open_flags_for([r["recommendation_id"] for r in rows]) if role == FLAG_REVIEWER else {}
    calibrated = _calibration()
    items = [_present(r, role, thresholds, flags.get(r["recommendation_id"]), calibrated) for r in rows]
    if risk_band:
        items = [i for i in items if i.get("risk_band") == risk_band]
    if flagged:
        items = [i for i in items if i.get("flag")]
    items.sort(key=lambda i: not i.get("flag"))   # stable: flagged first, then newest first
    perms = effective_permissions(role, user["demo"])
    await _audit(user, "view_approval_queue", "schedule/approvals",
                 details={"status": status, "flagged": flagged, "rows_returned": len(items)})
    return {"items": items, "count": len(items), "clinical": clinical,
            "can_decide": "approve_recommendations" in perms, "can_schedule": "schedule_visits" in perms,
            "flags_visible": role == FLAG_REVIEWER, "flagged_count": sum(1 for i in items if i.get("flag")),
            "reason_categories": list(oversight.REASON_CATEGORIES), "visit_types": list(VISIT_FILTERS)}


# ━━━ Decide ━━━

async def apply_decision(user: dict, rec_id: str, action: str, reason: str = "",
                         reason_category: str | None = None) -> tuple[dict, str]:
    """Shared by POST /approvals/{rec_id}/decision and the older POST /schedule/{rec_id}/action.

    Care team first (403), then the decision rules (422), then the state (409). Returns (result, patient_id);
    the caller writes the audit row."""
    patient_id = await vis.authorize_recommendation(user, rec_id)
    try:
        oversight.validate_decision(action, user["username"], reason)
        oversight.validate_category(action, reason_category)
    except oversight.DecisionError as e:
        raise HTTPException(422, str(e)) from e
    rec = await svc.get_recommendation(rec_id)
    if rec is None:
        raise HTTPException(404, "Recommendation not found")
    flags = await svc.open_flags_for([rec_id]) if user["role"] == FLAG_REVIEWER else {}
    if rec["status"] != "pending" and not flags:
        raise HTTPException(409, f"This recommendation is already {rec['status']}")
    try:
        result = await oversight.record_decision(rec_id, action, user["username"], reason, reason_category)
    except oversight.DecisionError as e:
        raise HTTPException(422, str(e)) from e
    if "error" in result:
        raise HTTPException(404, "Recommendation not found")
    result["reason_category"] = oversight.validate_category(action, reason_category)
    result["resolved_flags"] = await svc.resolve_open_flags(rec_id) if flags else 0
    return result, patient_id


@router.post("/approvals/{rec_id}/decision")
@limiter.limit(WRITE)
async def decide(request: Request, rec_id: str, body: DecisionRequest,
                 user=Depends(require_role(roles_with("approve_recommendations"),
                                           permission="approve_recommendations"))):
    result, patient_id = await apply_decision(user, rec_id, body.action, body.reason, body.reason_category)
    await _audit(user, "decide_recommendation", rec_id, patient_id=patient_id,
                 details={"action": body.action, "reason_category": result["reason_category"],
                          "resolved_flags": result["resolved_flags"], **timing_details(body)})
    return result


@router.post("/approvals/flags/{flag_id}/resolve")
@limiter.limit(WRITE)
async def resolve_flag(request: Request, flag_id: int,
                       user=Depends(require_role([FLAG_REVIEWER], permission="approve_recommendations"))):
    rec_id = await svc.flag_recommendation_id(flag_id)
    if rec_id is None:
        raise HTTPException(403, "This patient is not visible to your account")
    patient_id = await vis.authorize_recommendation(user, rec_id)
    result = await oversight.resolve_flag(flag_id)
    await _audit(user, "resolve_review_flag", rec_id, patient_id=patient_id, details={"flag_id": flag_id})
    return result


# ━━━ Oversight (admin) ━━━

@router.get("/oversight")
@limiter.limit(READ)
async def oversight_view(request: Request, user=Depends(require_role(roles_with("flag_decisions")))):
    thresholds = _thresholds()
    against = await oversight.decisions_against_model(thresholds)
    overdue = await oversight.overdue_high_risk(thresholds)
    flags = await oversight.list_flags()
    await _audit(user, "view_oversight", "oversight",
                 details={"against_model": len(against), "overdue": len(overdue), "open_flags": len(flags)})
    return {"against_model": against, "overdue": overdue, "flags": flags, "overdue_days": oversight.OVERDUE_DAYS,
            "reason_categories": list(oversight.REASON_CATEGORIES),
            "can_flag": "flag_decisions" in effective_permissions(user["role"], user["demo"])}


@router.post("/oversight/{rec_id}/flag")
@limiter.limit(WRITE)
async def flag(request: Request, rec_id: str, body: FlagRequest,
               user=Depends(require_role(roles_with("flag_decisions"), permission="flag_decisions"))):
    try:
        result = await oversight.flag_for_physician_review(rec_id, user["username"], body.reason)
    except oversight.DecisionError as e:
        raise HTTPException(422, str(e)) from e
    if "error" in result:
        raise HTTPException(404, "Recommendation not found")
    # the admin's own note is not written to the audit row either
    await _audit(user, "flag_for_physician_review", rec_id, details={"flag_id": result["flag_id"]})
    return result
