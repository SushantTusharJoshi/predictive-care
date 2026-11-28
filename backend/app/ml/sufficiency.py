"""Per-patient data sufficiency: may this patient be scored?

The rule is evaluated on one row of database_pg.serving_features_sql, so it looks at exactly
the feature window the model sees (everything strictly before the serving index date). It is
never a rule about a group: a signup patient with data is scored like anyone else, and a
synthetic patient without data is not.

A patient has enough data when both hold:

  1. Activity in the window: at least one adherence event in the model's 365 day adherence
     window, or at least one encounter, before the index date.
  2. Measured inputs: the numeric features that carry real measurements are not all missing.
     Those are age, the adherence rates (present when there is an adherence event in the
     window) and the vitals averages (present when there is a vitals row before the index).
     Without any of them every numeric input would be a training default, not the patient.

Anything else (BMI, diagnosis and medication counts, insurance) may be missing; the model
uses the training defaults for those, as it does in training.
"""
from __future__ import annotations

from collections.abc import Mapping

INSUFFICIENT = "insufficient_data"

NO_ACTIVITY = "No medication doses or visits recorded yet."
NO_MEASUREMENTS = "No age, dose or vital sign values recorded yet."


def _count(row: Mapping, key: str) -> int:
    return int(row.get(key) or 0)


def insufficiency_reason(row: Mapping) -> str | None:
    """None when the patient can be scored, else a short reason a caregiver can read.

    `row` is one serving_features_sql row: n_adherence_window, n_encounters_before and
    n_vitals_before are counts before the index date; age is the raw column (None when unknown).
    """
    adherence, encounters = _count(row, "n_adherence_window"), _count(row, "n_encounters_before")
    if adherence + encounters == 0:
        return NO_ACTIVITY
    if row.get("age") is None and adherence == 0 and _count(row, "n_vitals_before") == 0:
        return NO_MEASUREMENTS
    return None


def insufficient(reason: str) -> dict:
    """The predictions payload for a patient who fails the rule."""
    return {"status": INSUFFICIENT, "reason": reason}
