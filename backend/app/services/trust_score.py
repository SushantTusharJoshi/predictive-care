"""Trust Score computation engine (FR-3.2.3).
Computes a 0.0–1.0 score per patient-medication pair from:
  - Historical adherence rate (30/60/90-day rolling)
  - Current run of consecutive YES reports (a long unbroken run lowers trust)
  - Response latency pattern (sub-3s = auto-tapping flag)
  - Pharmacy refill alignment
  - Clinical outcome correlation
"""
import logging

from sqlalchemy import text

from app.config import get_settings
from app.data.database_pg import get_session
from app.data.models_pg import TrustScore
from app.services import trust_device

logger = logging.getLogger(__name__)

# Thresholds from FR-3.2.5
THRESHOLD_HIGH = 0.85   # Accept self-report at face value
THRESHOLD_LOW = 0.60    # Flag as Unverified, alert care team

# PC-F15: a run of this many consecutive YES reports with no miss is suspicious
STREAK_SUSPICIOUS = 30
STREAK_PENALTY = 0.15
STREAK_LOOKBACK = 60    # most recent events read for the streak


# What it does: length of the current unbroken run of YES reports, in one pass.
# Catch it: "29 yes, 1 no, 1 yes. Is that a 30-day streak? Count it in one pass."
# Card: docs/cards/yes-streak.md
def consecutive_yes_streak(taken_in_order) -> int:
    """Current run of consecutive YES reports, oldest event first.

    One pass: each YES extends the run, any miss resets it to zero. So
    29 yes, 1 no, 1 yes ends with a streak of 1, not 30.
    """
    # STEP: no run yet
    streak = 0
    # LOOP: each report, oldest first
    for taken in taken_in_order:
        # DECISION: yes extends the run, a miss resets it to zero
        streak = streak + 1 if taken else 0
    # RETURN: the run that is still going at the newest report
    return streak


def streak_penalty(streak: int) -> float:
    return STREAK_PENALTY if streak >= STREAK_SUSPICIOUS else 0.0


# FR-3.2.3 weights of the composite (they add up to 1.0, before the streak penalty). The three rolling rates share the
# 0.55 the 90-day and 30-day rates had before the 60-day rate was added (0.40 and 0.15), so a patient whose rates are
# equal keeps the same score; otherwise the score moves by 0.15 x (rate_60d - rate_90d), at most 0.15.
WEIGHTS = {"rate_90d": 0.25, "rate_60d": 0.15, "rate_30d": 0.15, "response_pattern": 0.20, "refill_alignment": 0.25}
assert abs(sum(WEIGHTS.values()) - 1.0) < 1e-9


def composite_score(rate_90d: float, rate_60d: float, rate_30d: float, response_pattern: float,
                    refill_alignment: float, penalty: float = 0.0) -> float:
    """The weighted trust score from its 0 to 1 components minus the yes-streak penalty, clipped to 0 to 1."""
    score = (WEIGHTS["rate_90d"] * rate_90d + WEIGHTS["rate_60d"] * rate_60d + WEIGHTS["rate_30d"] * rate_30d
             + WEIGHTS["response_pattern"] * response_pattern + WEIGHTS["refill_alignment"] * refill_alignment) - penalty
    return max(0.0, min(1.0, score))


def classify(score: float, latency_variance: float = 0) -> str:
    """FR-3.2.5 adherence archetypes."""
    if score >= THRESHOLD_HIGH:
        return "consistent_adherer"
    elif score >= THRESHOLD_LOW:
        if latency_variance < 1.0:  # suspiciously consistent timing
            return "unreliable_reporter"
        return "occasional_skipper"
    else:
        return "chronic_non_adherer"


# FR-3.2.5: the four named adherence archetypes, read from a trust score, its components and its classification.
# Deterministic, and it never changes the score: it only names it. The bands are the same as classify() above, so
# the two fields agree; the archetype only adds the refill check. In this order:
#   Unreliable Reporter   either signal: classify()'s latency rule (a score from 0.6 to 0.85 with very even response
#                         times, which it already calls unreliable_reporter), or the refill rule: the patient reports
#                         most doses taken (historical_rate_90d at least 0.85) but the pharmacy does not back it up
#                         (refill_ratio at least 1.25: refills come on average 25% or more later than the supply
#                         would last, so less medicine was picked up than the reports claim)
#   Consistent Adherer    trust score 0.85 or above (classify's THRESHOLD_HIGH)
#   Occasional Skipper    0.6 up to 0.85
#   Chronic Non-Adherer   below 0.6
# So the archetype equals the classification, except that the refill rule can also name an Unreliable Reporter
# that classify() (which does not read refills) puts in a score band. The trust score has no clinical-outcome
# component today (its docstring lists one; the computation above does not have it), so the refills are the only
# clinical cross-check. Without refills in the last 180 days refill_ratio is the neutral 1.0 and the refill rule
# does not fire.
ARCHETYPES = {
    "consistent_adherer": ("Consistent Adherer", "No intervention needed."),
    "occasional_skipper": ("Occasional Skipper", "Gentle nudge interventions."),
    "chronic_non_adherer": ("Chronic Non-Adherer", "Escalate to the care team."),
    "unreliable_reporter": ("Unreliable Reporter", "Needs a clinician conversation: reports and other signals disagree."),
}
SELF_REPORT_HIGH = 0.85
REFILL_LATE_RATIO = 1.25


def adherence_archetype(score: float, components: dict | None, classification: str | None = None) -> dict:
    """The FR-3.2.5 archetype of one patient-medication trust score: key, label, the rule that decided it, and the
    suggested next step. Reads only the score, its stored components and classify()'s classification."""
    c = components or {}
    self_report = float(c.get("historical_rate_90d") or 0.0)
    refill_ratio = float(c.get("refill_ratio") if c.get("refill_ratio") is not None else 1.0)
    if self_report >= SELF_REPORT_HIGH and refill_ratio >= REFILL_LATE_RATIO:
        key, rule = "unreliable_reporter", (f"reported taken {self_report:.0%} of doses in 90 days, refills "
                                            f"{refill_ratio:.2f} times the expected gap")
    elif classification == "unreliable_reporter":
        key, rule = "unreliable_reporter", f"trust score {score:.2f} with very even response times (auto-tapping)"
    elif score >= THRESHOLD_HIGH:
        key, rule = "consistent_adherer", f"trust score {score:.2f}, {THRESHOLD_HIGH} or above"
    elif score >= THRESHOLD_LOW:
        key, rule = "occasional_skipper", f"trust score {score:.2f}, from {THRESHOLD_LOW} up to {THRESHOLD_HIGH}"
    else:
        key, rule = "chronic_non_adherer", f"trust score {score:.2f}, below {THRESHOLD_LOW}"
    label, action = ARCHETYPES[key]
    return {"key": key, "label": label, "rule": rule, "action": action}


def with_archetype(result: dict) -> dict:
    """A trust score result with its archetype added; the score and its other fields are left as they are."""
    if "score" in result:
        result["archetype"] = adherence_archetype(float(result["score"]), result.get("components"),
                                                  result.get("classification"))
    return result


# FR-3.2.3 and FR-3.2.4, asymmetric evidence (TRUST_YES_REQUIRES_BACKING, off by default). Self-report is specific
# but not sensitive: a patient who says they missed a dose almost always did, while a "Yes" overstates adherence
# (Stirratt et al. 2015, https://doi.org/10.1007/s13142-015-0315-2). With the setting on, each dose in the 30, 60 and
# 90-day rates counts as:
#   a "No" or any other answer that is not a Yes (missed, no response)   0, at once, with no review
#   a "Yes" a clinician rejected in the review queue                      0, whatever backs it
#   a "Yes" backed by a pill-box record, a refill whose supply covers that day, or a clinician's confirmation   1
#   a "Yes" with none of these                                              left out: weak evidence, it moves the
#                                                                           rate neither way
# A window with no counted dose keeps the 0.5 default. Latency, the yes-streak and refill alignment read the claims
# as before. With the setting off the rates read every claim, exactly as before.
CLAIM_SQL = "COALESCE(patient_response = 'YES', taken)"
REJECTED_SQL = ("EXISTS (SELECT 1 FROM dose_verifications v WHERE v.event_id = e.event_id "
                "AND v.status = 'rejected')")
BACKED_SQL = """(e.source = 'smart_pillbox'
    OR EXISTS (SELECT 1 FROM dose_verifications v WHERE v.event_id = e.event_id AND v.status = 'confirmed')
    OR EXISTS (SELECT 1 FROM pharmacy_refills r WHERE r.patient_id = e.patient_id
               AND r.medication_name = e.medication_name
               AND e.event_date >= r.refill_date AND e.event_date < r.refill_date + r.supply_days))"""


def dose_value_sql(requires_backing: bool) -> str:
    """The SQL value of one dose in the rolling rates: 1 taken, 0 not taken, NULL left out of the average."""
    if not requires_backing:
        return f"(CASE WHEN {CLAIM_SQL} THEN 1.0 ELSE 0.0 END)"
    return f"(CASE WHEN NOT {CLAIM_SQL} THEN 0.0 WHEN {REJECTED_SQL} THEN 0.0 WHEN {BACKED_SQL} THEN 1.0 END)"


async def compute_trust_score(patient_id: str, medication_name: str) -> dict:
    """Compute and persist trust score for one patient-medication pair."""
    requires_backing = get_settings().trust_yes_requires_backing
    dose = dose_value_sql(requires_backing)
    async with get_session() as session:
        row = await session.execute(
            text(f"""
                -- the rates, latencies and streak read the patient's claim (a Yes), so a low-trust Yes that waits
                -- for review (taken false, FR-3.2.4) still counts as reported; on every other row claim = taken.
                -- With TRUST_YES_REQUIRES_BACKING on, a Yes counts in the rates only when backed (dose_value_sql).
                WITH adh AS (
                    SELECT
                        -- 30-day rate
                        COALESCE(AVG(CASE WHEN event_date >= CURRENT_DATE - 30
                            THEN {dose} END), 0.5) as rate_30d,
                        -- 60-day rate
                        COALESCE(AVG(CASE WHEN event_date >= CURRENT_DATE - 60
                            THEN {dose} END), 0.5) as rate_60d,
                        -- 90-day rate
                        COALESCE(AVG(CASE WHEN event_date >= CURRENT_DATE - 90
                            THEN {dose} END), 0.5) as rate_90d,
                        -- a Yes in the last 90 days with no backing (only read with the setting on)
                        COUNT(*) FILTER (WHERE event_date >= CURRENT_DATE - 90
                            AND {dose} IS NULL) as unbacked_yes_90d,
                        -- Response latency stats (sub-3-second = suspicious)
                        COALESCE(AVG(CASE WHEN COALESCE(patient_response = 'YES', taken) AND response_latency_min IS NOT NULL
                            THEN response_latency_min END), 15) as avg_latency,
                        COALESCE(STDDEV(CASE WHEN COALESCE(patient_response = 'YES', taken) AND response_latency_min IS NOT NULL
                            THEN response_latency_min END), 5) as latency_stddev,
                        COUNT(*) as total_events
                    FROM adherence_events e
                    WHERE patient_id = CAST(:pid AS uuid) AND medication_name = :med
                ),
                refills AS (
                    SELECT
                        COALESCE(AVG(actual_gap_days::float / NULLIF(expected_gap_days, 0)), 1.0) as refill_ratio,
                        COUNT(*) as refill_count
                    FROM pharmacy_refills
                    WHERE patient_id = CAST(:pid AS uuid) AND medication_name = :med
                    AND refill_date >= CURRENT_DATE - 180
                )
                SELECT a.*, r.refill_ratio, r.refill_count
                FROM adh a, refills r
            """),
            {"pid": patient_id, "med": medication_name}
        )
        r = row.first()
        if not r:
            return {"score": 0.5, "classification": "occasional_skipper"}

        recent = await session.execute(
            text("""
                SELECT COALESCE(patient_response = 'YES', taken) FROM adherence_events
                WHERE patient_id = CAST(:pid AS uuid) AND medication_name = :med
                ORDER BY event_date DESC, event_id DESC
                LIMIT :n
            """),
            {"pid": patient_id, "med": medication_name, "n": STREAK_LOOKBACK},
        )
        # newest first from SQL; the streak walks oldest first
        streak = consecutive_yes_streak(reversed([bool(t) for (t,) in recent]))

        # Component scores (each 0.0 – 1.0)
        historical_rate = float(r.rate_90d)

        # Response pattern: penalize if latency variance is very low (auto-tapping)
        latency_var = float(r.latency_stddev or 5)
        response_pattern = min(1.0, latency_var / 10.0)  # low variance = low score

        # Refill alignment: ratio near 1.0 is good, >1.3 means late refills
        refill_ratio = float(r.refill_ratio or 1.0)
        refill_alignment = max(0, 1.0 - abs(refill_ratio - 1.0) * 2)

        # Yes-streak penalty: a long unbroken run of YES is suspicious (auto-tapping)
        penalty = streak_penalty(streak)

        # Weighted composite (WEIGHTS)
        score = composite_score(historical_rate, float(r.rate_60d), float(r.rate_30d), response_pattern,
                                refill_alignment, penalty)
        # FR-3.2.3 device signal (TRUST_DEVICE_SIGNAL, off by default): off, no query and no change at all
        device = None
        if get_settings().trust_device_signal:
            device = await trust_device.device_signal(session, patient_id, medication_name)
            score = trust_device.apply(score, device)
        classification = classify(score, latency_var)

        components = {
            "historical_rate_90d": round(historical_rate, 3),
            "response_pattern": round(response_pattern, 3),
            "refill_alignment": round(refill_alignment, 3),
            "rate_30d": round(float(r.rate_30d), 3),
            "rate_60d": round(float(r.rate_60d), 3),
            "yes_streak": streak,
            "streak_penalty": round(penalty, 3),
            "refill_ratio": round(refill_ratio, 3),
        }
        if requires_backing:
            components["yes_requires_backing"] = True
            components["unbacked_yes_90d"] = int(r.unbacked_yes_90d or 0)
        if device is not None:
            components.update(device)

        # Persist
        ts = TrustScore(
            patient_id=patient_id,
            medication_name=medication_name,
            score=round(score, 3),
            classification=classification,
            components=components,
        )
        session.add(ts)

        return {
            "score": round(score, 3),
            "classification": classification,
            "components": components,
            "action": _recommend_action(score, classification),
        }


def _recommend_action(score: float, classification: str) -> str:
    if score >= THRESHOLD_HIGH:
        return "No intervention needed. Accept self-reports."
    elif score >= THRESHOLD_LOW:
        if classification == "unreliable_reporter":
            return "Schedule clinician conversation. Response pattern suggests auto-tapping."
        return "Gentle nudge interventions. Monitor weekly."
    else:
        return "Escalate to care team. Flag all self-reports as Unverified."


async def compute_all_trust_scores(patient_id: str) -> list[dict]:
    """Compute trust scores for all active medications of a patient."""
    async with get_session() as session:
        meds = await session.execute(
            text("""
                SELECT DISTINCT medication_name
                FROM adherence_events
                WHERE patient_id = CAST(:pid AS uuid)
                AND event_date >= CURRENT_DATE - 90
            """),
            {"pid": patient_id}
        )
        med_names = [r[0] for r in meds]

    results = []
    for med in med_names:
        result = await compute_trust_score(patient_id, med)
        result["medication_name"] = med
        results.append(result)
    return results
