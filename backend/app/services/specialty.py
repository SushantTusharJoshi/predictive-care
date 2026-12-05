"""FR-3.3.2: the specialty a follow-up points to, from the patient's diagnoses ("cardiology follow-up").

Pure: diagnoses in, one specialty (or None) out. Only the condition name is read, never the ICD-10 code (the
synthetic data's codes are placeholders). Resolved diagnoses are left out. Among the rest, the most severe wins;
ties go to the order of SPECIALTY_RULES below (the more acute condition first). A patient with no matching
diagnosis gets None, and the follow-up stays with the visit type alone.

The specialty is advice for the clinician who reviews the pending recommendation; it never books anything.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

# (condition pattern, specialty), most acute first; matched on the lower-case name with "_" read as a space
SPECIALTY_RULES: tuple[tuple[str, str], ...] = (
    (r"heart failure|\bchf\b", "cardiology"),
    (r"atrial fibrillation|\bafib\b", "cardiology"),
    (r"coronary|myocardial", "cardiology"),
    (r"\bckd\b|kidney|renal", "nephrology"),
    (r"\bcopd\b|pulmonary", "pulmonology"),
    (r"diabet", "endocrinology"),
    (r"hypertensi", "cardiology"),
    (r"asthma", "pulmonology"),
    (r"depress|anxiety", "behavioral_health"),
    (r"arthritis", "rheumatology"),
)
SEVERITY_RANK = {"severe": 0, "moderate": 1, "mild": 2}


def _rule_index(condition: str) -> int | None:
    name = str(condition or "").lower().replace("_", " ")
    for i, (pattern, _) in enumerate(SPECIALTY_RULES):
        if re.search(pattern, name):
            return i
    return None


def specialty_for(diagnoses: Iterable[Mapping]) -> dict | None:
    """{"specialty", "condition"} for the deciding diagnosis, or None when no unresolved diagnosis matches."""
    best = None
    for d in diagnoses or ():
        if str(d.get("status") or "active").lower() == "resolved":
            continue
        i = _rule_index(d.get("condition"))
        if i is None:
            continue
        key = (SEVERITY_RANK.get(str(d.get("severity") or "").lower(), len(SEVERITY_RANK)), i)
        if best is None or key < best[0]:
            best = (key, d)
    if best is None:
        return None
    (_, i), d = best
    return {"specialty": SPECIALTY_RULES[i][1], "condition": d.get("condition")}
