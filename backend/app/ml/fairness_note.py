"""Research seed: a fairness note for the clinician risk card, from the model version's own bias audit.

For each target, the patient's group in each audit dimension (age band, gender, insurance type and, when the record
has them, race and ethnicity) is looked up in that target's bias audit (app.ml.train.bias_audit, in metrics.json).
A group with a stable AUC more than 0.05 (NFR-4.1.5) below the target's overall test AUC gets a note in words. A model
whose metrics have no bias audit says "Not audited for this model version". Groups with too few cases for a stable AUC
give no note. Read only: nothing here changes a score, a threshold or the model.
"""
import pandas as pd

from app.ml.train import AUDIT_ONLY_COLS, BIAS_AUC_GAP, INSURANCE_COLS, audit_only_groups, demographic_groups

NOTE_DIMENSIONS = ("age_band", "gender", "insurance_type", "race", "ethnicity")
DIMENSION_WORDS = {"age_band": "age band", "gender": "gender", "insurance_type": "insurance type", "race": "race",
                   "ethnicity": "ethnicity"}
GENDER_WORDS = {"M": "male patients", "not M (female or not recorded)": "patients not recorded as male"}
NOT_AUDITED = "Not audited for this model version"


def patient_groups(features: dict, record: dict | None = None) -> dict[str, str]:
    """The patient's group per audit dimension, built with the audit's own grouping functions so the labels match.

    `features` are the model inputs (age, gender_m, the insurance one-hots; keys matched case-insensitively);
    `record` is the patient record, read only for race and ethnicity when it has those keys."""
    lower = {k.lower(): v for k, v in (features or {}).items()}
    cols = {c: [lower[c]] for c in ("age", "gender_m", *INSURANCE_COLS) if c in lower}
    groups = {k: str(v.iloc[0]) for k, v in demographic_groups(pd.DataFrame(cols)).items()} if cols else {}
    extra = {c: [(record or {}).get(c)] for c in AUDIT_ONLY_COLS if c in (record or {})}
    if extra:
        groups.update({k: str(v.iloc[0]) for k, v in audit_only_groups(pd.DataFrame(extra)).items()})
    return {k: v for k, v in groups.items() if k in NOTE_DIMENSIONS}


def fairness_note(audit: dict | None, overall_auc, groups: dict[str, str]) -> dict:
    """{"status": "not_audited", "text": ...} without a bias audit; otherwise {"status": "audited", "below": [...]},
    one entry per dimension where the patient's group has a stable AUC more than BIAS_AUC_GAP below overall."""
    if not audit or not audit.get("dimensions"):
        return {"status": "not_audited", "text": NOT_AUDITED, "below": []}
    below = []
    if overall_auc is not None:
        for dim in NOTE_DIMENSIONS:
            rows = (audit["dimensions"].get(dim) or {}).get("groups") or []
            row = next((r for r in rows if r.get("group") == groups.get(dim)), None)
            if not row or not row.get("auc_stable") or row.get("roc_auc") is None:
                continue
            if round(overall_auc - row["roc_auc"], 4) > BIAS_AUC_GAP:   # AUCs are stored to 4 places
                who = GENDER_WORDS.get(row["group"]) or f"{DIMENSION_WORDS[dim]} {row['group']}"
                below.append({"dimension": dim, "group": row["group"], "auc": row["roc_auc"], "overall_auc": overall_auc,
                              "text": f"This model is less accurate for {who} (AUC {row['roc_auc']:.2f} vs "
                                      f"{overall_auc:.2f} overall). Weigh this prediction with care."})
    return {"status": "audited", "below": below}
