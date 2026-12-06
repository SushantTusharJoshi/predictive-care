"""FR-3.4.4: the top 5 factors behind a score, in plain language, with a percent contribution.

contribution_pct is each factor's share of the summed absolute SHAP values of the top 5 factors
(CONTRIBUTION_BASIS), so the five shares add up to 100. top5_share_of_all_pct says how much of the
absolute SHAP over every model feature those five carry. SHAP values are in log-odds of the model's
score: they describe what moved the score, not what causes the outcome.
"""
from __future__ import annotations

TOP_K = 5
CONTRIBUTION_BASIS = "share of the absolute SHAP values of the top 5 factors"

# One plain label per live model feature (app.ml.train.FEATURE_COLS)
FEATURE_LABELS: dict[str, str] = {
    "age": "Age",
    "gender_m": "Sex recorded as male",
    "bmi": "Body mass index (BMI)",
    "smoker": "Smoker",
    "n_sdoh_risks": "Number of social risk factors",
    "insurance_medicaid": "Medicaid insurance",
    "insurance_medicare": "Medicare insurance",
    "insurance_private": "Private insurance",
    "insurance_uninsured": "No insurance",
    "n_diagnoses": "Number of active diagnoses",
    "n_active_meds": "Number of active medications",
    "adherence_rate_90d": "Doses taken in the last 90 days",
    "adherence_rate_1y_ago": "Doses taken a year ago",
    "adherence_trend": "Change in doses taken over the year",
    "avg_response_latency": "Average time to answer a dose reminder",
    "avg_sbp": "Average systolic blood pressure",
    "avg_hr": "Average heart rate",
}


def feature_label(feature: str) -> str:
    """The plain label, or the column name in words for a feature without one."""
    return FEATURE_LABELS.get(feature.lower(), feature.replace("_", " ").capitalize())


# The words the template narrative (app.services.narratives), the clinician risk card and the CDS Hooks card
# (app.routers.cds_hooks) use for a factor: the plain label above, except where it would trip the narrative rules
# ("dose" reads as dosing advice, "risk factors" as a direction word) or would name a whole family ("insurance" alone
# could mean any insurance feature). Those few use the wording the SHAP check recognises for that one feature. One
# source, so the cards and the narrative never name the same input differently (FR-3.4.4).
NARRATIVE_LABELS = {
    "insurance_medicaid": "Medicaid",
    "insurance_medicare": "Medicare",
    "insurance_uninsured": "Uninsured",
    "adherence_rate_90d": "Recent adherence (last 90 days)",
    "adherence_rate_1y_ago": "Adherence a year ago",
    "adherence_trend": "Adherence trend over the year",
    "avg_response_latency": "Average response time to reminders",
    "n_sdoh_risks": "Number of social risks",
}


def narrative_label(feature: str) -> str:
    return NARRATIVE_LABELS.get(feature.lower(), feature_label(feature))


def _shares(weights: list[float]) -> list[int]:
    """Whole percents that add up to exactly 100 (largest remainder); all 0 when every weight is 0."""
    total = sum(weights)
    if total <= 0:
        return [0] * len(weights)
    raw = [w / total * 100 for w in weights]
    out = [int(r) for r in raw]
    order = sorted(range(len(raw)), key=lambda i: (raw[i] - out[i], weights[i]), reverse=True)
    for i in order[:100 - sum(out)]:
        out[i] += 1
    return out


def top_factors(features: list[str], shap_values, values: dict, k: int = TOP_K) -> dict:
    """The k largest absolute SHAP factors, largest first, with label, narrative_label, direction and
    contribution_pct.

    features and shap_values are aligned; values maps a feature (any case) to the patient's input value.
    """
    lower = {str(f).lower(): v for f, v in (values or {}).items()}
    pairs = [(f, float(v)) for f, v in zip(features, shap_values, strict=False)]
    ranked = sorted(pairs, key=lambda p: abs(p[1]), reverse=True)[:k]
    abs_all = sum(abs(v) for _, v in pairs)
    abs_top = sum(abs(v) for _, v in ranked)
    pcts = _shares([abs(v) for _, v in ranked])
    factors = [{
        "feature": f,
        "label": feature_label(f),
        "narrative_label": narrative_label(f),
        "value": lower.get(f.lower(), 0),
        "shap_value": round(v, 4),
        "direction": "raises" if v > 0 else "lowers" if v < 0 else "none",
        "contribution_pct": pct,
    } for (f, v), pct in zip(ranked, pcts, strict=True)]
    return {
        "factors": factors,
        "basis": CONTRIBUTION_BASIS,
        "top5_share_of_all_pct": round(abs_top / abs_all * 100, 1) if abs_all > 0 else 0.0,
    }
