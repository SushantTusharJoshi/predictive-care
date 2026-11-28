"""Follow-up rules: three risk scores, their thresholds and the SHAP drivers in, one visit out.

Pure and deterministic: no database, no model, no clock (the caller passes today).
The rules run in a fixed order and the first match wins:

1. ER risk at or above its threshold          -> urgent clinic visit within 48 hours
2. low adherence plus social risk (SDOH)      -> home nurse visit within 7 days
3. adherence drivers dominate the explanation -> pharmacist medication review within 7 days
4. 30-day care need at or above its threshold -> primary care visit within 7 days
5. anything else                              -> telehealth check-in within 14 days
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date, timedelta

ER_TARGET = "er_visit_30d"
CARE_30D_TARGET = "care_need_30d"
CARE_90D_TARGET = "care_need_90d"

URGENT_CLINIC = "urgent_clinic"
PRIMARY_CARE = "primary_care"
TELEHEALTH = "telehealth_checkin"
PHARMACIST_REVIEW = "pharmacist_med_review"
HOME_NURSE = "home_nurse_visit"

VISIT_TYPES = (URGENT_CLINIC, PRIMARY_CARE, TELEHEALTH, PHARMACIST_REVIEW, HOME_NURSE)
WINDOW_DAYS = {URGENT_CLINIC: 2, HOME_NURSE: 7, PHARMACIST_REVIEW: 7, PRIMARY_CARE: 7, TELEHEALTH: 14}

# Drivers that describe how the patient takes their medication
ADHERENCE_FEATURES = frozenset({"adherence_rate_90d", "adherence_rate_1y_ago", "adherence_trend",
                                "avg_response_latency"})
LOW_ADHERENCE_PCT = 70.0       # adherence_rate_90d below this is low adherence
SDOH_RISK_MIN = 2              # n_sdoh_risks at or above this is social risk
ADHERENCE_DOMINANT_SHARE = 0.5  # share of the risk-raising SHAP mass


@dataclass(frozen=True)
class Recommendation:
    prediction_type: str
    predicted_probability: float
    visit_type: str
    window_start: date
    window_end: date
    rule: str

    def as_dict(self) -> dict:
        return asdict(self)


def _ratio(scores: Mapping[str, float], thresholds: Mapping[str, float], target: str) -> float:
    t = float(thresholds.get(target, 0.5)) or 0.5
    return float(scores.get(target, 0.0)) / t


def flagged(scores: Mapping[str, float], thresholds: Mapping[str, float], target: str) -> bool:
    """Same rule as the predict path: probability at or above the model's threshold."""
    return target in scores and float(scores[target]) >= float(thresholds.get(target, 0.5))


def primary_target(scores: Mapping[str, float], thresholds: Mapping[str, float]) -> str:
    """The target furthest above (or least below) its threshold; ties go to the name, so it is stable."""
    if not scores:
        raise ValueError("no risk scores")
    return min(scores, key=lambda t: (-_ratio(scores, thresholds, t), t))


def adherence_share(drivers: Sequence[Mapping]) -> float:
    """Share of the risk-raising SHAP mass (positive values) that comes from adherence features."""
    up = [(d["feature"], float(d["shap_value"])) for d in drivers if float(d.get("shap_value", 0)) > 0]
    total = sum(v for _, v in up)
    if total <= 0:
        return 0.0
    return sum(v for f, v in up if f in ADHERENCE_FEATURES) / total


def _value(name: str, drivers: Sequence[Mapping], features: Mapping | None):
    if features and name in features:
        return features[name]
    for d in drivers:
        if d.get("feature") == name and d.get("value") is not None:
            return d["value"]
    return None


def _drivers_for(drivers, target: str) -> Sequence[Mapping]:
    if isinstance(drivers, Mapping):
        return drivers.get(target) or []
    return drivers or []


def recommend(scores: Mapping[str, float], thresholds: Mapping[str, float],
              drivers: Mapping[str, Sequence[Mapping]] | Sequence[Mapping],
              today: date, features: Mapping | None = None) -> Recommendation:
    """One recommendation for one patient.

    scores: {target: calibrated probability}; thresholds: {target: decision threshold}.
    drivers: top SHAP drivers ({"feature", "shap_value", "value"}, the predict path's
    top_features), either per target or one list. features: optional model inputs, used
    for adherence_rate_90d and n_sdoh_risks when the drivers do not carry them.
    """
    top = primary_target(scores, thresholds)
    top_drivers = _drivers_for(drivers, top)

    def make(target: str, visit: str, rule: str) -> Recommendation:
        return Recommendation(target, round(float(scores.get(target, 0.0)), 4), visit,
                              today, today + timedelta(days=WINDOW_DAYS[visit]), rule)

    if flagged(scores, thresholds, ER_TARGET):
        return make(ER_TARGET, URGENT_CLINIC, "er_risk_at_or_above_threshold")

    adherence = _value("adherence_rate_90d", top_drivers, features)
    sdoh = _value("n_sdoh_risks", top_drivers, features)
    if adherence is not None and sdoh is not None \
            and float(adherence) < LOW_ADHERENCE_PCT and float(sdoh) >= SDOH_RISK_MIN:
        return make(top, HOME_NURSE, "low_adherence_with_sdoh_risk")

    if adherence_share(top_drivers) >= ADHERENCE_DOMINANT_SHARE:
        return make(top, PHARMACIST_REVIEW, "adherence_drivers_dominate")

    if flagged(scores, thresholds, CARE_30D_TARGET):
        return make(CARE_30D_TARGET, PRIMARY_CARE, "care_need_30d_at_or_above_threshold")

    return make(top, TELEHEALTH, "default_check_in")
