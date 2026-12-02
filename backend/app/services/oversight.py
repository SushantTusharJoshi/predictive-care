"""Admin oversight of follow-up approvals.

Three questions for the admin Oversight view, plus the decision rules every route uses:

- decisions_against_model: rejected or modified recommendations whose model probability
  is at or above that target's decision threshold (the model flagged it, a person said no)
- overdue_high_risk: flagged recommendations still pending after more than 3 days
- flag_for_physician_review: records a flag in approval_flags; it reopens and changes nothing

Admin rows identify the patient by medical record number (patients.mrn, "PC-0000001")
only: never patient_id, name, date of birth, contact details or email. Rows are built
from an allowlist. The clinician's free-text reason never reaches the admin: rows carry
its reason_category (REASON_CATEGORIES) instead; caregivers still read the text. Until the mrn column exists, mrn is None. The pure parts
(validate_decision, is_against_model, is_overdue, admin_row) need no database.
"""
from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, literal_column, null, select, text

import app.data.database_pg as db
from app.data.models_approvals import ApprovalFlag
from app.data.models_pg import Patient, SchedulingRecommendation

DECISIONS = ("approved", "rejected", "modified")
REASON_REQUIRED = frozenset({"rejected", "modified"})
VERB = {"approved": "approve", "rejected": "reject", "modified": "modify"}   # for the 422 messages
MIN_REASON_CHARS = 5
# Every reject or modify names one of these with its free text. The admin sees only the category.
REASON_CATEGORIES = ("clinical_judgement", "patient_preference", "already_scheduled", "other")
OVERDUE_DAYS = 3
DEFAULT_THRESHOLD = 0.5


class DecisionError(ValueError):
    """A decision or flag that must not be recorded (bad verb, no actor, missing reason)."""


# ━━━ Admin rows ━━━

def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def admin_row(rec: Mapping, thresholds: Mapping[str, float], now: datetime | None = None,
              open_flags: Iterable[str] = ()) -> dict:
    """One recommendation as the admin sees it. Built from an allowlist, so a patient_id,
    name, DOB or contact field in the input never reaches the output."""
    created = rec.get("created_at")
    days_pending = None
    if now is not None and created is not None and rec.get("status") == "pending":
        days_pending = round((now - created).total_seconds() / 86400, 1)
    rid = str(rec["recommendation_id"])
    return {
        "recommendation_id": rid,
        "mrn": rec.get("mrn"),
        "prediction_type": rec.get("prediction_type"),
        "predicted_probability": rec.get("predicted_probability"),
        "threshold": _threshold(rec.get("prediction_type"), thresholds),
        "visit_type": rec.get("recommended_visit_type"),
        "window_start": _iso(rec.get("recommended_window_start")),
        "window_end": _iso(rec.get("recommended_window_end")),
        "status": rec.get("status"),
        "decided_by": rec.get("actioned_by"),
        "decided_at": _iso(rec.get("actioned_at")),
        "reason_category": rec.get("reason_category"),
        "created_at": _iso(created),
        "days_pending": days_pending,
        "flagged_for_review": rid in set(open_flags),
    }


# ━━━ Decisions ━━━

def validate_decision(action: str, actor: str, reason: str | None = "") -> str:
    """Return the cleaned reason, or raise DecisionError.

    Every decision names who made it; reject and modify also need a reason."""
    if action not in DECISIONS:
        raise DecisionError(f"action must be one of {', '.join(DECISIONS)}")
    if not (actor or "").strip():
        raise DecisionError("a decision must record who made it")
    reason = (reason or "").strip()
    if action in REASON_REQUIRED and len(reason) < MIN_REASON_CHARS:
        raise DecisionError(f"a reason of at least {MIN_REASON_CHARS} characters is required to {VERB[action]}")
    return reason


def validate_category(action: str, reason_category: str | None) -> str | None:
    """The reason category for reject and modify (required, one of REASON_CATEGORIES); None to approve."""
    if action not in REASON_REQUIRED:
        return None
    category = (reason_category or "").strip()
    if category not in REASON_CATEGORIES:
        raise DecisionError(f"reason_category must be one of {', '.join(REASON_CATEGORIES)} to {VERB[action]}")
    return category


async def record_decision(rec_id: str, action: str, actor: str, reason: str = "",
                          reason_category: str | None = None) -> dict:
    """Validate, then record through the existing database_pg.action_scheduling_recommendation."""
    reason = validate_decision(action, actor, reason)
    category = validate_category(action, reason_category)
    try:
        uuid.UUID(str(rec_id))
    except ValueError:
        return {"error": "Recommendation not found"}
    return await db.action_scheduling_recommendation(rec_id, action, actor.strip(), reason,
                                                     reason_category=category)


# ━━━ Oversight predicates (pure) ━━━

def model_thresholds(models: Mapping) -> dict[str, float]:
    """{target: threshold} from the loaded bundle's models ({target: {"model": RiskModel}})."""
    out = {}
    for name, data in models.items():
        model = data.get("model") if isinstance(data, Mapping) else data
        if model is not None:
            out[name] = float(getattr(model, "threshold", DEFAULT_THRESHOLD))
    return out


def _threshold(target, thresholds: Mapping[str, float]) -> float:
    return float(thresholds.get(target, DEFAULT_THRESHOLD))


def model_flagged(rec: Mapping, thresholds: Mapping[str, float]) -> bool:
    """Same rule as the predict path: probability at or above the target's threshold."""
    p = rec.get("predicted_probability")
    return p is not None and float(p) >= _threshold(rec.get("prediction_type"), thresholds)


def is_against_model(rec: Mapping, thresholds: Mapping[str, float]) -> bool:
    return rec.get("status") in REASON_REQUIRED and model_flagged(rec, thresholds)


def is_overdue(rec: Mapping, thresholds: Mapping[str, float], now: datetime, days: int = OVERDUE_DAYS) -> bool:
    created = rec.get("created_at")
    return (rec.get("status") == "pending" and created is not None
            and now - created > timedelta(days=days) and model_flagged(rec, thresholds))


# ━━━ Queries ━━━

_COLUMNS = ("recommendation_id", "prediction_type", "predicted_probability",
            "recommended_visit_type", "recommended_window_start", "recommended_window_end", "status",
            "actioned_by", "actioned_at", "reason_category", "created_at")


async def _db_now() -> datetime:
    """The database's own clock, the one created_at was stamped with (naive)."""
    async with db.get_session() as session:
        return (await session.execute(select(func.localtimestamp()))).scalar()


_MRN_EXISTS_SQL = text("""
    SELECT EXISTS (SELECT 1 FROM information_schema.columns
                   WHERE table_name = 'patients' AND column_name = 'mrn'
                     AND table_schema = ANY (current_schemas(false)))
""")


async def _mrn_column(session):
    """patients.mrn when the column exists (added by the patient-accounts work), else NULL."""
    has_mrn = (await session.execute(_MRN_EXISTS_SQL)).scalar()
    return (literal_column("patients.mrn") if has_mrn else null()).label("mrn")


async def _fetch_recommendations(statuses: Iterable[str], created_before: datetime | None = None) -> list[dict]:
    async with db.get_session() as session:
        q = (select(*[getattr(SchedulingRecommendation, c) for c in _COLUMNS], await _mrn_column(session))
             .join(Patient, Patient.patient_id == SchedulingRecommendation.patient_id)
             .where(SchedulingRecommendation.status.in_(list(statuses))))
        if created_before is not None:
            q = q.where(SchedulingRecommendation.created_at < created_before)
        return [dict(r) for r in (await session.execute(q)).mappings()]


async def _open_flag_ids() -> set[str]:
    async with db.get_session() as session:
        rows = await session.execute(select(ApprovalFlag.recommendation_id).where(ApprovalFlag.resolved_at.is_(None)))
        return {str(r[0]) for r in rows}


async def decisions_against_model(thresholds: Mapping[str, float], limit: int = 200) -> list[dict]:
    """Rejected or modified while the model had it at or above threshold; latest decision first."""
    recs = [r for r in await _fetch_recommendations(REASON_REQUIRED) if is_against_model(r, thresholds)]
    recs.sort(key=lambda r: (r.get("actioned_at") or datetime.min, str(r["recommendation_id"])), reverse=True)
    flags = await _open_flag_ids()
    return [admin_row(r, thresholds, open_flags=flags) for r in recs[:limit]]


async def overdue_high_risk(thresholds: Mapping[str, float], now: datetime | None = None,
                            days: int = OVERDUE_DAYS, limit: int = 200) -> list[dict]:
    """Flagged by the model and still pending after more than `days` days; oldest first.

    now defaults to the database clock (created_at is stamped by it); tests pass a fixed one."""
    now = now or await _db_now()
    recs = await _fetch_recommendations(["pending"], created_before=now - timedelta(days=days))
    recs = [r for r in recs if is_overdue(r, thresholds, now, days)]
    recs.sort(key=lambda r: (r["created_at"], str(r["recommendation_id"])))
    flags = await _open_flag_ids()
    return [admin_row(r, thresholds, now=now, open_flags=flags) for r in recs[:limit]]


def validate_flag(flagged_by: str, reason: str | None) -> str:
    if not (flagged_by or "").strip():
        raise DecisionError("a flag must record who raised it")
    reason = (reason or "").strip()
    if len(reason) < MIN_REASON_CHARS:
        raise DecisionError(f"a reason of at least {MIN_REASON_CHARS} characters is required to flag")
    return reason


async def flag_for_physician_review(rec_id: str, flagged_by: str, reason: str) -> dict:
    """Record a request for physician review. The recommendation's status is left as it is."""
    reason = validate_flag(flagged_by, reason)
    try:
        rid = uuid.UUID(str(rec_id))
    except ValueError:
        return {"error": "Recommendation not found"}
    async with db.get_session() as session:
        exists = (await session.execute(select(SchedulingRecommendation.recommendation_id).where(
            SchedulingRecommendation.recommendation_id == rid))).scalar_one_or_none()
        if exists is None:
            return {"error": "Recommendation not found"}
        flag = ApprovalFlag(recommendation_id=rid, flagged_by=flagged_by.strip(), reason=reason)
        session.add(flag)
        await session.flush()
        return {"flag_id": flag.id, "recommendation_id": str(rid), "flagged_by": flag.flagged_by,
                "status": "flagged"}


async def resolve_flag(flag_id: int) -> dict:
    async with db.get_session() as session:
        flag = (await session.execute(select(ApprovalFlag).where(ApprovalFlag.id == int(flag_id)))).scalar_one_or_none()
        if flag is None:
            return {"error": "Flag not found"}
        if flag.resolved_at is None:
            flag.resolved_at = datetime.now(UTC).replace(tzinfo=None)  # naive column, as in database_pg
        return {"flag_id": flag.id, "resolved_at": flag.resolved_at.isoformat()}


async def list_flags(open_only: bool = True, limit: int = 200) -> list[dict]:
    """Flags for the Oversight view, newest first, with the patient as an MRN only."""
    async with db.get_session() as session:
        q = (select(ApprovalFlag, await _mrn_column(session), SchedulingRecommendation.prediction_type,
                    SchedulingRecommendation.status)
             .join(SchedulingRecommendation,
                   SchedulingRecommendation.recommendation_id == ApprovalFlag.recommendation_id)
             .join(Patient, Patient.patient_id == SchedulingRecommendation.patient_id))
        if open_only:
            q = q.where(ApprovalFlag.resolved_at.is_(None))
        q = q.order_by(ApprovalFlag.created_at.desc(), ApprovalFlag.id.desc()).limit(limit)
        return [{"flag_id": f.id, "recommendation_id": str(f.recommendation_id),
                 "mrn": mrn, "prediction_type": ptype, "recommendation_status": status,
                 "flagged_by": f.flagged_by, "reason": f.reason, "created_at": _iso(f.created_at),
                 "resolved_at": _iso(f.resolved_at)}
                for f, mrn, ptype, status in await session.execute(q)]


async def ensure_tables() -> None:
    """Create approval_flags if it is missing (init_db also does once this module is imported)."""
    engine = db.get_async_engine()
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: ApprovalFlag.__table__.create(c, checkfirst=True))
