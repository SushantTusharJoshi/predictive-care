"""Research seed: how clinicians rely on the model's advice (decision metadata).

Every clinician decision route accepts two optional fields:

    rationale_viewed  bool, the clinician opened the explanation (the plain-words SHAP narrative) before deciding
    decision_seconds  number from 0 to 3600, seconds from opening the patient's risk card or queue row to the decision

Both are stored in the decision's audit row (audit_log.details), next to the decision metadata the routes already
write there (action, reason_category, prediction_type). Nothing new is added to hitl_actions or
scheduling_recommendations, so the override-label path (app.ml.feedback, which reads hitl_actions) never sees them:
this is study data and never feeds retraining. A client that sends neither field works exactly as before, and its
audit row carries neither key.
"""
from __future__ import annotations

import contextlib
import uuid
from datetime import date, datetime, timedelta

from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select

import app.data.database_pg as db
from app.data.models_pg import AuditLog, Encounter, SchedulingRecommendation
from app.services import oversight

MAX_DECISION_SECONDS = 3600
TIMING_FIELDS = ("rationale_viewed", "decision_seconds")


class DecisionTiming(BaseModel):
    """Mixed into the decision request bodies. Both fields are optional; None means the client did not say."""
    rationale_viewed: bool | None = None
    decision_seconds: float | None = Field(None, ge=0, le=MAX_DECISION_SECONDS)


def timing_details(body: DecisionTiming) -> dict:
    """The audit details for the fields the client sent (none, one or both); seconds rounded to 0.1."""
    out: dict = {}
    if body.rationale_viewed is not None:
        out["rationale_viewed"] = bool(body.rationale_viewed)
    if body.decision_seconds is not None:
        out["decision_seconds"] = round(float(body.decision_seconds), 1)
    return out


# ━━━ The admin Reliance panel (GET /oversight/reliance, app/routers/reliance.py) ━━━
#
# Decisions: every audit row of the three decision routes. A decision overrides the model when it rejects or
# modifies a recommendation, or overrides a score; it follows the model when it approves a recommendation.
# Groups: the explanation viewed, not viewed, or not recorded (a client that did not send rationale_viewed).
#
# Right or wrong (recommendation decisions only, the ones that carry the model's probability): the model said yes
# when the recommendation's probability was at or above the target's live threshold (oversight.model_flagged, the
# predict path's rule). The outcome is observed when the patient had an encounter of the target's type (ER for
# er_visit_30d; ER, inpatient or urgent care for care_need_*, the training labels' types) on or after the day the
# recommendation was made and before that day plus the target's window (30 or 90 days). It is known only once that
# window has closed in the data (the latest encounter date is at or past its end). The model was right when its
# yes or no matches the outcome.
#
# Any count under MIN_DECISIONS shows "too few decisions" instead of a rate or a median.

MIN_DECISIONS = 10
DECISION_ACTIONS = ("decide_recommendation", "action_schedule_rec", "override_prediction")
RECOMMENDATION_ACTIONS = frozenset({"decide_recommendation", "action_schedule_rec"})
OVERRIDING_VERBS = frozenset({"rejected", "modified"})
GROUPS = ("viewed", "not_viewed", "not_recorded")
WINDOW_DAYS = {"er_visit_30d": 30, "care_need_30d": 30, "care_need_90d": 90}   # app.ml.drift.LABEL_WINDOW_DAYS
OUTCOME_TYPES = {"er_visit_30d": ("er",), "care_need_30d": ("er", "inpatient", "urgent_care"),
                 "care_need_90d": ("er", "inpatient", "urgent_care")}       # app.ml.train label types
RULES = {
    "override": "a rejected or modified recommendation, or an overridden score; an approval follows the model",
    "group": "rationale_viewed sent true, sent false, or not sent (not recorded)",
    "right": ("recommendation decisions only: the model said yes when the probability was at or above the target's "
              "live threshold; the outcome is an encounter of the target's type (ER for er_visit_30d; ER, inpatient "
              "or urgent care for care_need) from the recommendation's day to that day plus 30 or 90 days, known once "
              "that window has closed in the data; right when the two match"),
    "min_decisions": MIN_DECISIONS,
    "study_data": "never used for training or model selection",
}


def group_of(details: dict | None) -> str:
    viewed = (details or {}).get("rationale_viewed")
    return "not_recorded" if viewed is None else ("viewed" if viewed else "not_viewed")


def overrides_model(action: str, details: dict | None) -> bool:
    if action == "override_prediction":
        return True
    return (details or {}).get("action") in OVERRIDING_VERBS


def _rate(k: int, n: int) -> float | None:
    return round(k / n, 3) if n >= MIN_DECISIONS else None


def _median(values: list[float]) -> float | None:
    if len(values) < MIN_DECISIONS:
        return None
    v = sorted(values)
    mid = len(v) // 2
    return round(v[mid] if len(v) % 2 else (v[mid - 1] + v[mid]) / 2, 1)


def outcome_observed(rec: dict, encounters: list[tuple], data_latest) -> bool | None:
    """True or False once the target's window after the recommendation's day has closed in the data, else None.

    rec: prediction_type and created_at (a date or datetime). encounters: (encounter_date, encounter_type) of the
    recommendation's patient."""
    target, created = rec.get("prediction_type"), rec.get("created_at")
    if target not in WINDOW_DAYS or created is None or data_latest is None:
        return None
    start = created.date() if isinstance(created, datetime) else created
    if not isinstance(start, date):
        return None
    end = start + timedelta(days=WINDOW_DAYS[target])
    if data_latest < end:
        return None
    types = OUTCOME_TYPES[target]
    return any(start <= d < end and t in types for d, t in encounters)


def summarize(decisions: list[dict], recs: dict, encounters: dict, data_latest, thresholds: dict) -> dict:
    """The panel's numbers. decisions: {action, resource, details} audit rows. recs: {recommendation_id: rec row
    with patient_id, prediction_type, predicted_probability, created_at}. encounters: {patient_id: [(date, type)]}.
    Aggregates only: no patient id, MRN, name or username leaves this function."""
    groups = {g: {"decisions": 0, "overrides": 0, "seconds": []} for g in GROUPS}
    correctness = {k: {"decisions": 0, "followed": 0} for k in ("model_right", "model_wrong")}
    unknown_outcome = 0
    for d in decisions:
        details = d.get("details") or {}
        g = groups[group_of(details)]
        g["decisions"] += 1
        g["overrides"] += overrides_model(d["action"], details)
        if isinstance(details.get("decision_seconds"), int | float):
            g["seconds"].append(float(details["decision_seconds"]))
        if d["action"] not in RECOMMENDATION_ACTIONS:
            continue
        rec = recs.get(str(d.get("resource")))
        observed = None
        if rec is not None and rec.get("predicted_probability") is not None:
            observed = outcome_observed(rec, encounters.get(str(rec.get("patient_id")), []), data_latest)
        if observed is None:
            unknown_outcome += 1
            continue
        right = oversight.model_flagged(rec, thresholds) == observed
        c = correctness["model_right" if right else "model_wrong"]
        c["decisions"] += 1
        c["followed"] += not overrides_model(d["action"], details)

    out_groups = {}
    for name, g in groups.items():
        n, timed = g["decisions"], len(g["seconds"])
        out_groups[name] = {"decisions": n, "overrides": g["overrides"], "override_rate": _rate(g["overrides"], n),
                            "timed_decisions": timed, "median_seconds": _median(g["seconds"])}
    out_correct = {k: {**c, "follow_rate": _rate(c["followed"], c["decisions"])} for k, c in correctness.items()}
    return {"total_decisions": len(decisions), "groups": out_groups, "by_model_correctness": out_correct,
            "outcome_unknown": unknown_outcome, "data_latest": data_latest.isoformat() if data_latest else None,
            "rules": RULES}


async def load_reliance_inputs(limit: int = 20000) -> tuple[list[dict], dict, dict, object]:
    """The latest `limit` decision audit rows, their recommendations, those patients' outcome encounters and the
    data's latest encounter date."""
    async with db.get_session() as session:
        rows = (await session.execute(
            select(AuditLog.action, AuditLog.resource, AuditLog.details)
            .where(AuditLog.action.in_(DECISION_ACTIONS), AuditLog.aggregate_key.is_(None))
            .order_by(desc(AuditLog.id)).limit(limit))).all()
        decisions = [{"action": r.action, "resource": r.resource, "details": r.details} for r in rows]
        rec_ids = set()
        for d in decisions:
            if d["action"] in RECOMMENDATION_ACTIONS:
                with contextlib.suppress(ValueError):
                    rec_ids.add(uuid.UUID(str(d["resource"])))
        recs, encounters = {}, {}
        if rec_ids:
            for r in (await session.execute(select(
                    SchedulingRecommendation.recommendation_id, SchedulingRecommendation.patient_id,
                    SchedulingRecommendation.prediction_type, SchedulingRecommendation.predicted_probability,
                    SchedulingRecommendation.created_at)
                    .where(SchedulingRecommendation.recommendation_id.in_(rec_ids)))).all():
                recs[str(r.recommendation_id)] = {"patient_id": str(r.patient_id), "prediction_type": r.prediction_type,
                                                  "predicted_probability": r.predicted_probability,
                                                  "created_at": r.created_at}
            pids = {uuid.UUID(r["patient_id"]) for r in recs.values()}
            types = sorted({t for ts in OUTCOME_TYPES.values() for t in ts})
            if pids:
                for e in (await session.execute(select(Encounter.patient_id, Encounter.encounter_date,
                                                       Encounter.encounter_type)
                                                .where(Encounter.patient_id.in_(pids),
                                                       Encounter.encounter_type.in_(types)))).all():
                    encounters.setdefault(str(e.patient_id), []).append((e.encounter_date, e.encounter_type))
        data_latest = (await session.execute(select(func.max(Encounter.encounter_date)))).scalar()
    return decisions, recs, encounters, data_latest
