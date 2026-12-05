"""Approval queue reads and flags for the patient's physician (PC-F5).

The routes in app/routers/approvals.py decide who may call these; this module only reads and writes.
Rows come back with every field; the router builds each role's view from an allowlist. The coordinator
books approved visits through POST /schedule/{rec_id}/visit-date (app/routers/portal.py, scheduled_visits);
the queue shows that booking.
"""
from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime

from sqlalchemy import desc, select

import app.data.database_pg as db
from app.data.models_approvals import ApprovalFlag
from app.data.models_pg import Patient, SchedulingRecommendation
from app.data.models_portal import ScheduledVisit
from app.services.risk_bands import band_for

STATUSES = ("pending", "approved", "modified", "rejected")
STATUS_FILTERS = {"pending": ("pending",), "approved": ("approved",), "modified": ("modified",),
                  "rejected": ("rejected",), "decided": ("approved", "modified", "rejected"), "all": STATUSES}
RISK_BANDS = ("high", "medium", "low")
QUEUE_BAND = {"high": "high", "moderate": "medium", "low": "low"}
QUEUE_LIMIT = 500


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def _uuid(value) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def risk_band(prediction_type: str | None, probability: float | None,
              calibrated: Mapping[str, bool | None] | None = None) -> str | None:
    """The patient page's band for the score (services/risk_bands.py), as high, medium or low; "medium" is the
    queue's word for moderate. None for no score, or for a target whose score is flagged uncalibrated: such a score
    is not a probability, and the patient page shows it as a rank, not a band."""
    if probability is None or not prediction_type:
        return None
    if (calibrated or {}).get(prediction_type) is False:
        return None
    return QUEUE_BAND[band_for(probability)]


def queue_row(r, first: str | None, last: str | None, mrn: str | None, visit_date=None,
              scheduled_by: str | None = None) -> dict:
    return {
        "recommendation_id": str(r.recommendation_id), "patient_id": str(r.patient_id), "mrn": mrn,
        "patient_name": f"{first or ''} {last or ''}".strip(), "prediction_type": r.prediction_type,
        "predicted_probability": r.predicted_probability, "visit_type": r.recommended_visit_type,
        "window_start": _iso(r.recommended_window_start), "window_end": _iso(r.recommended_window_end),
        "specialty": r.recommended_specialty,
        "status": r.status, "created_at": _iso(r.created_at), "decided_by": r.actioned_by,
        "decided_at": _iso(r.actioned_at), "reason_category": r.reason_category, "reason": r.modification_reason,
        "scheduled_for": _iso(visit_date), "scheduled_by": scheduled_by,
    }


async def list_queue(statuses: Iterable[str], care_team_of: str | None, visit_type: str = "",
                     prediction_type: str = "", limit: int = QUEUE_LIMIT) -> list[dict]:
    """Recommendations in the given statuses, newest first. care_team_of limits them to that account's patients."""
    async with db.get_session() as session:
        q = (select(SchedulingRecommendation, Patient.first_name, Patient.last_name, Patient.mrn,
                    ScheduledVisit.visit_date, ScheduledVisit.scheduled_by)
             .join(Patient, Patient.patient_id == SchedulingRecommendation.patient_id)
             .outerjoin(ScheduledVisit, ScheduledVisit.recommendation_id == SchedulingRecommendation.recommendation_id)
             .where(SchedulingRecommendation.status.in_(list(statuses))))
        if care_team_of is not None:
            q = q.where(SchedulingRecommendation.patient_id.in_(db._care_team_ids(care_team_of)))
        if visit_type:
            q = q.where(SchedulingRecommendation.recommended_visit_type == visit_type)
        if prediction_type:
            q = q.where(SchedulingRecommendation.prediction_type == prediction_type)
        q = q.order_by(desc(SchedulingRecommendation.created_at)).limit(limit)
        return [queue_row(*row) for row in await session.execute(q)]


async def get_recommendation(rec_id: str) -> dict | None:
    rid = _uuid(rec_id)
    if rid is None:
        return None
    async with db.get_session() as session:
        r = (await session.execute(select(SchedulingRecommendation).where(
            SchedulingRecommendation.recommendation_id == rid))).scalar_one_or_none()
        return None if r is None else {"recommendation_id": str(r.recommendation_id), "status": r.status,
                                       "patient_id": str(r.patient_id)}


async def open_flags_for(rec_ids: Iterable[str]) -> dict[str, dict]:
    """The newest open flag per recommendation: {recommendation_id: {flag_id, reason, flagged_at}}."""
    ids = [u for u in (_uuid(r) for r in rec_ids) if u is not None]
    if not ids:
        return {}
    async with db.get_session() as session:
        rows = await session.execute(select(ApprovalFlag).where(
            ApprovalFlag.recommendation_id.in_(ids), ApprovalFlag.resolved_at.is_(None))
            .order_by(ApprovalFlag.created_at, ApprovalFlag.id))
        out = {}
        for f in rows.scalars():
            out[str(f.recommendation_id)] = {"flag_id": f.id, "reason": f.reason, "flagged_at": _iso(f.created_at)}
        return out


async def flag_recommendation_id(flag_id: int) -> str | None:
    async with db.get_session() as session:
        rid = (await session.execute(select(ApprovalFlag.recommendation_id).where(
            ApprovalFlag.id == int(flag_id)))).scalar()
        return str(rid) if rid else None


async def resolve_open_flags(rec_id: str) -> int:
    """Close every open flag on a recommendation (the physician has looked again). Returns how many."""
    rid = _uuid(rec_id)
    if rid is None:
        return 0
    async with db.get_session() as session:
        flags = (await session.execute(select(ApprovalFlag).where(
            ApprovalFlag.recommendation_id == rid, ApprovalFlag.resolved_at.is_(None)))).scalars().all()
        now = datetime.now(UTC).replace(tzinfo=None)  # naive column
        for f in flags:
            f.resolved_at = now
        return len(flags)

