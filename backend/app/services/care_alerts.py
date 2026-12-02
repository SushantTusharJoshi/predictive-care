"""Care-team alerts by severity (FR-3.3.4): the rules, with no database access.

In-app only: an alert is a row in care_alerts that the routed care-team member sees on the Care-team alerts page.
Nothing is sent outside the app, and nothing acts on its own: an alert informs, a person decides.

Severity of a patient, from the live model scores (the same models and thresholds as the patient page):

    high       any calibrated score above 0.7 (the app's high band, services/narratives.risk_label, and the
               requirement's "ER probability above 0.7"); marked immediate for the physician
    moderate   otherwise, any calibrated score above 0.4, or the er_visit_30d score at or above that model's own
               decision threshold (metrics.json; 0.061 on the live model), which alone is never more than moderate
    low        otherwise

Routing (only the patient's care team sees an alert, and only the routed role; the admin sees every alert by MRN):

    risk_change, low        coordinator   the level drops to low from moderate or high
    risk_change, moderate   nurse         the level changes to moderate
    risk_change, high       physician     the level changes to high; marked immediate
    missed_doses            nurse         3 or more consecutive missed doses of a high-risk medication, the latest
                                          within 7 days of the data's date anchor: an outreach work item (the nurse
                                          sees medications; the coordinator does not)

Alerts are about changes. The first time the sweep sees a patient it only stores the level, and a run of missed doses
that already needs outreach is recorded as seen (its key stored, no alert), so the first run over the whole
population raises nothing. From then on each real level change raises one alert, and so does each new run of misses
that reaches outreach (a run that started before the first sweep but only reaches 3 misses after it counts as new).

Idempotent: a risk alert is keyed by the patient and the number of level changes so far (patient_alert_state.seq),
so a second sweep over an unchanged level writes nothing; an outreach item is keyed by the patient, the medication
and the date the current run of misses started (from the whole run, not a window), so a run that grows from 3 to 30
misses stays one item.
"""
from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta

HIGH_BAND, MODERATE_BAND = 0.7, 0.4   # the app's risk bands (services/narratives.risk_label)
ER_TARGET = "er_visit_30d"
LEVELS = ("low", "moderate", "high")
ROUTE = {"low": "coordinator", "moderate": "nurse", "high": "physician"}
OUTREACH_ROLE = "nurse"
ALERT_ROLES = ("physician", "nurse", "coordinator")
MISSED_DOSE_RUN = 3
MISSED_DOSE_RECENT_DAYS = 7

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
        if calibrated.get(target) and p > HIGH_BAND:
            high.append({"target": target, "probability": round(p, 4), "rule": "high_band"})
        elif calibrated.get(target) and p > MODERATE_BAND:
            moderate.append({"target": target, "probability": round(p, 4), "rule": "moderate_band"})
        elif target == ER_TARGET and target in thresholds and p >= float(thresholds[target]):
            moderate.append({"target": target, "probability": round(p, 4), "rule": "er_threshold",
                             "threshold": round(float(thresholds[target]), 4)})
    if high:
        return Assessment("high", high)
    if moderate:
        return Assessment("moderate", moderate)
    return Assessment("low", [])


def risk_alert_due(previous: str | None, level: str) -> bool:
    """A level change that alerts. First sight (no stored level) never alerts: it only sets the baseline."""
    if previous is None or previous == level:
        return False
    if level == "low":
        return previous in ("moderate", "high")
    return True


def risk_dedupe_key(patient_id: str, seq: int) -> str:
    return hashlib.sha256(f"risk_change|{patient_id}|{seq}".encode()).hexdigest()


def outreach_dedupe_key(patient_id: str, medication: str, run_start: date) -> str:
    return hashlib.sha256(f"missed_doses|{patient_id}|{medication.lower()}|{run_start.isoformat()}".encode()
                          ).hexdigest()


def outreach_due(run: Mapping, anchor: date) -> bool:
    """A run of misses (count, run_start, last_miss: the misses after the last dose taken) that needs outreach:
    at least MISSED_DOSE_RUN long, with the latest miss within MISSED_DOSE_RECENT_DAYS of the data's anchor."""
    return (int(run["missed"]) >= MISSED_DOSE_RUN and run.get("last_miss") is not None
            and run["last_miss"] >= anchor - timedelta(days=MISSED_DOSE_RECENT_DAYS))


def risk_alert(patient_id: str, previous: Mapping | None, assessment: Assessment,
               model_version: str | None) -> dict | None:
    """The risk_change alert row for a level change, or None. `previous` is {level, seq} or None."""
    prev_level = previous["level"] if previous else None
    if not risk_alert_due(prev_level, assessment.level):
        return None
    seq = previous["seq"] + 1
    return {"kind": "risk_change", "severity": assessment.level, "route_role": ROUTE[assessment.level],
            "dedupe_key": risk_dedupe_key(patient_id, seq), "model_version": model_version,
            "details": {"from_level": prev_level, "to_level": assessment.level, "reasons": assessment.reasons,
                        "immediate": assessment.level == "high"}}


def outreach_alert(patient_id: str, run: Mapping) -> dict:
    return {"kind": "missed_doses", "severity": "high", "route_role": OUTREACH_ROLE,
            "dedupe_key": outreach_dedupe_key(patient_id, run["medication_name"], run["run_start"]),
            "model_version": None,
            "details": {"medication": run["medication_name"], "missed_in_a_row": int(run["missed"]),
                        "first_missed": run["run_start"].isoformat(), "last_missed": run["last_miss"].isoformat()}}


def sweep(store, assessments: Mapping[str, Assessment], model_version: str | None) -> dict:
    """Apply every patient's assessment and the missed-dose rule through `store` (SqlAlertStore or a fake).

    Only patients with a care team are considered: nobody else could see their alerts. Returns counts for the one
    audit row the route writes per sweep, and the alerts created.
    """
    team = store.care_team_patients()
    states = store.states()
    created, changed, first_seen = [], 0, 0
    levels = {lvl: 0 for lvl in LEVELS}
    for pid, assessment in assessments.items():
        if pid not in team:
            continue
        levels[assessment.level] = levels.get(assessment.level, 0) + 1
        previous = states.get(pid)
        if previous and previous["level"] == assessment.level:
            continue
        alert = risk_alert(pid, previous, assessment, model_version)
        if store.apply_level(pid, previous, assessment.level, model_version, alert):
            changed += 1 if previous else 0
            first_seen += 0 if previous else 1
            if alert:
                created.append({"patient_id": pid, **alert})
    anchor = store.data_anchor()
    baselined = store.outreach_baselined()
    silent = 0
    if anchor is not None:
        for run in store.missed_runs(sorted(team)):
            pid = run["patient_id"]
            if pid not in team or not is_high_risk_medication(run["medication_name"]):
                continue
            if outreach_due(run, anchor):
                alert = outreach_alert(pid, run)
                if pid not in baselined:
                    # the patient's first sweep: a run that already needs outreach is recorded as seen, not raised
                    store.mark_seen(pid, alert["dedupe_key"])
                    silent += 1
                elif store.add_alert(pid, alert):
                    created.append({"patient_id": pid, **alert})
    store.mark_baselined(sorted(team - baselined))
    return {"assessed": sum(levels.values()), "levels": levels, "level_changes": changed,
            "first_seen": first_seen, "outreach_recorded_silently": silent, "created": created}
