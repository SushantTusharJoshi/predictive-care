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

from pydantic import BaseModel, Field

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
