"""Care-team alerts by severity (FR-3.3.4): the rules, with no database access.

In-app only: an alert is a row in care_alerts that the routed care-team member sees on the Care-team alerts page.
Nothing is sent outside the app, and nothing acts on its own: an alert informs, a person decides.

Severity of a patient, from the live model scores (the same models and thresholds as the patient page):

    high       any calibrated score above 0.7 (the app's high band, services/narratives.risk_label), or the
               er_visit_30d score at or above that model's own decision threshold (metrics.json, chosen on the
               calibration slice; it applies to uncalibrated scores too, since it is on the score's own scale)
    moderate   otherwise, any calibrated score above 0.4
    low        otherwise

Routing (only the patient's care team sees an alert, and only the routed role; the admin sees every alert by MRN):

    risk_change, low        coordinator   only when the level drops to low from a higher level
    risk_change, moderate   nurse         when the level becomes moderate (first time seen, or a change)
    risk_change, high       physician     when the level becomes high; marked immediate
    missed_doses            nurse         3 or more consecutive missed doses of a high-risk medication: an
                                          outreach work item (the nurse sees medications; the coordinator does not)

Idempotent: a risk alert is keyed by the patient and the number of level changes so far (patient_alert_state.seq),
so a second sweep over an unchanged level writes nothing; an outreach item is keyed by the patient, the medication
and the date of the first missed dose of the run, so a run that grows from 3 to 5 misses stays one item.
"""
from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date

HIGH_BAND, MODERATE_BAND = 0.7, 0.4   # the app's risk bands (services/narratives.risk_label)
ER_TARGET = "er_visit_30d"
LEVELS = ("low", "moderate", "high")
ROUTE = {"low": "coordinator", "moderate": "nurse", "high": "physician"}
OUTREACH_ROLE = "nurse"
ALERT_ROLES = ("physician", "nurse", "coordinator")
MISSED_DOSE_RUN = 3

# Medicines in the synthetic catalogue (med_knowledge.INDICATIONS) whose missed doses count toward an outreach item.
# A demo list for clinical review, not clinical guidance: the heart-failure diuretic, the blood-pressure and kidney
# medicines, and the diabetes medicine, i.e. the conditions the planted risk rule weighs most.
HIGH_RISK_MEDICATIONS = frozenset({"furosemide", "lisinopril", "losartan", "amlodipine", "metformin"})


def is_high_risk_medication(name: str | None) -> bool:
    """Matches on the first word of the stored name, lower case ("Lisinopril 10 MG Oral Tablet" -> lisinopril)."""
    words = (name or "").strip().lower().split()
    return bool(words) and words[0] in HIGH_RISK_MEDICATIONS


@dataclass
class Assessment:
    level: str
    reasons: list[dict] = field(default_factory=list)


def assess(scores: Mapping[str, float], calibrated: Mapping[str, bool], thresholds: Mapping[str, float]) -> Assessment:
    """The patient's severity and the rules that set it. `scores` holds one probability per target."""
    high, moderate = [], []
    for target, p in sorted(scores.items()):
        p = float(p)
        if target == ER_TARGET and target in thresholds and p >= float(thresholds[target]):
            high.append({"target": target, "probability": round(p, 4), "rule": "er_threshold",
                         "threshold": round(float(thresholds[target]), 4)})
        elif calibrated.get(target) and p > HIGH_BAND:
            high.append({"target": target, "probability": round(p, 4), "rule": "high_band"})
        elif calibrated.get(target) and p > MODERATE_BAND:
            moderate.append({"target": target, "probability": round(p, 4), "rule": "moderate_band"})
    if high:
        return Assessment("high", high)
    if moderate:
        return Assessment("moderate", moderate)
    return Assessment("low", [])


def risk_alert_due(previous: str | None, level: str) -> bool:
    """A level change that alerts: into moderate or high (also the first time seen), or down to low from above."""
    if previous == level:
        return False
    if level == "low":
        return previous in ("moderate", "high")
    return True


def risk_dedupe_key(patient_id: str, seq: int) -> str:
    return hashlib.sha256(f"risk_change|{patient_id}|{seq}".encode()).hexdigest()


def outreach_dedupe_key(patient_id: str, medication: str, first_missed: date) -> str:
    return hashlib.sha256(f"missed_doses|{patient_id}|{medication.lower()}|{first_missed.isoformat()}".encode()
                          ).hexdigest()


def trailing_misses(events: Iterable[Mapping]) -> tuple[int, date | None]:
    """Consecutive missed doses at the end of a medication's history, and the date of the first of them.

    `events` are adherence events of one medication, oldest first, each with `taken` and `event_date`.
    """
    count, first = 0, None
    for e in events:
        if e["taken"]:
            count, first = 0, None
        else:
            count += 1
            if first is None:
                first = e["event_date"]
    return count, first


def outreach_due(events: Iterable[Mapping]) -> tuple[int, date] | None:
    count, first = trailing_misses(events)
    return (count, first) if count >= MISSED_DOSE_RUN and first is not None else None


def risk_alert(patient_id: str, previous: Mapping | None, assessment: Assessment,
               model_version: str | None) -> dict | None:
    """The risk_change alert row for a level change, or None. `previous` is {level, seq} or None."""
    prev_level = previous["level"] if previous else None
    if not risk_alert_due(prev_level, assessment.level):
        return None
    seq = (previous["seq"] if previous else 0) + 1
    return {"kind": "risk_change", "severity": assessment.level, "route_role": ROUTE[assessment.level],
            "dedupe_key": risk_dedupe_key(patient_id, seq), "model_version": model_version,
            "details": {"from_level": prev_level, "to_level": assessment.level, "reasons": assessment.reasons,
                        "immediate": assessment.level == "high"}}


def outreach_alert(patient_id: str, medication: str, count: int, first_missed: date) -> dict:
    return {"kind": "missed_doses", "severity": "high", "route_role": OUTREACH_ROLE,
            "dedupe_key": outreach_dedupe_key(patient_id, medication, first_missed), "model_version": None,
            "details": {"medication": medication, "missed_in_a_row": count, "first_missed": first_missed.isoformat()}}


def sweep(store, assessments: Mapping[str, Assessment], model_version: str | None) -> dict:
    """Apply every patient's assessment and the missed-dose rule through `store` (SqlAlertStore or a fake).

    Only patients with a care team are considered: nobody else could see their alerts. Returns the counts and the
    alerts created, for the audit trail.
    """
    team = store.care_team_patients()
    states = store.states()
    created, changed = [], 0
    for pid, assessment in assessments.items():
        if pid not in team:
            continue
        previous = states.get(pid)
        if previous and previous["level"] == assessment.level:
            continue
        alert = risk_alert(pid, previous, assessment, model_version)
        if store.apply_level(pid, previous, assessment.level, model_version, alert):
            changed += 1
            if alert:
                created.append({"patient_id": pid, **alert})
    by_med: dict[tuple[str, str], list[dict]] = {}
    for e in store.recent_doses(sorted(team)):
        by_med.setdefault((e["patient_id"], e["medication_name"]), []).append(e)
    for (pid, med), events in sorted(by_med.items()):
        if pid not in team or not is_high_risk_medication(med):
            continue
        due = outreach_due(events)
        if due:
            alert = outreach_alert(pid, med, *due)
            if store.add_alert(pid, alert):
                created.append({"patient_id": pid, **alert})
    return {"assessed": sum(1 for p in assessments if p in team), "level_changes": changed,
            "created": created}
