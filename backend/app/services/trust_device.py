"""FR-3.2.3 device signal for the trust score, behind TRUST_DEVICE_SIGNAL (off by default).

With the setting off nothing here runs: no query, no new component, and every trust score is exactly as before.

With it on, the wearables feed (`wearable_daily`) can corroborate the patient's "Yes" reports, and only raise the score:
  - a Yes day is a day in the last 90 days with a Yes for this medication (the same claim the rates read)
  - a covered Yes day is a Yes day with a wearable row; an active one has at least DEVICE_ACTIVE_STEPS steps
  - corroboration = active Yes days / covered Yes days
  - bonus = DEVICE_MAX_BONUS x corroboration, added after the streak penalty, the score clipped to 1.0
  - fewer than DEVICE_MIN_COVERED covered Yes days (no wearable, or too little overlap): bonus 0, the score unchanged

Assumptions, named because they are weak: the feed is daily, so "near the dose time" can only mean "the same day";
movement on a dose day says the patient was up and about, not that the dose was taken. A day with no movement is
not counted against the patient (people take pills sitting down), so the signal never lowers a score. The bonus is
at most 0.05, so it can move a score across a band edge (0.60, 0.85) only from within 0.05 below it.
The constants were fixed before any cohort was read; nothing was tuned on it. Today every wearable row is simulated
(app/sim/clinic.py), and the simulator draws steps without reference to doses, so on the seeded cohort this signal
carries no information about adherence by construction (README, "Simulated wearables feed").
"""
from __future__ import annotations

from sqlalchemy import text

DEVICE_ACTIVE_STEPS = 1000
DEVICE_MAX_BONUS = 0.05
DEVICE_MIN_COVERED = 14
WINDOW_DAYS = 90

_SQL = f"""
    SELECT COUNT(w.day) AS covered,
           COUNT(*) FILTER (WHERE w.steps >= :active) AS active
    FROM (SELECT DISTINCT event_date FROM adherence_events
          WHERE patient_id = CAST(:pid AS uuid) AND medication_name = :med
            AND event_date >= CURRENT_DATE - {WINDOW_DAYS}
            AND COALESCE(patient_response = 'YES', taken)) y
    LEFT JOIN wearable_daily w ON w.patient_id = CAST(:pid AS uuid) AND w.day = y.event_date
"""


def bonus(covered: int, active: int) -> float:
    """The amount added to the trust score: 0 below the coverage minimum, else at most DEVICE_MAX_BONUS."""
    if covered < DEVICE_MIN_COVERED:
        return 0.0
    return DEVICE_MAX_BONUS * min(active, covered) / covered


def apply(score: float, device: dict) -> float:
    """The trust score with the device bonus (unrounded), clipped to 1.0."""
    return min(1.0, score + bonus(device["device_yes_days_covered"], device["device_yes_days_active"]))


async def device_signal(session, patient_id: str, medication_name: str) -> dict:
    """The device components of one patient-medication pair (added to the trust score's components)."""
    row = (await session.execute(text(_SQL), {"pid": patient_id, "med": medication_name,
                                              "active": DEVICE_ACTIVE_STEPS})).first()
    covered, active = (int(row.covered or 0), int(row.active or 0)) if row else (0, 0)
    return {"device_yes_days_covered": covered, "device_yes_days_active": active,
            "device_bonus": round(bonus(covered, active), 3)}
