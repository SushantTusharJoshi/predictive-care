"""FR-3.3.2: the visit type and window of a clinician-requested follow-up, from its target and risk band.

Pure: target, calibrated probability and today in, visit type and window out. The band is the app's one set of
risk bands (app.services.risk_bands: high above 0.7, moderate above 0.4, low otherwise). Days count from today.

    target          high                      moderate                  low
    er_visit_30d    urgent clinic, 1-3 days   primary care, 3-7 days    primary care, 7-14 days
    care_need_30d   primary care, 1-7 days    primary care, 3-14 days   telehealth check-in, 7-30 days
    care_need_90d   primary care, 7-30 days   primary care, 30-60 days  telehealth check-in, 30-90 days

A recommendation is only a suggestion: it waits as pending until a clinician approves, changes or rejects it.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, timedelta

from app.services.recommendation_rules import PRIMARY_CARE, TELEHEALTH, URGENT_CLINIC
from app.services.risk_bands import band_for

WINDOWS: dict[tuple[str, str], tuple[str, int, int]] = {
    ("er_visit_30d", "high"): (URGENT_CLINIC, 1, 3),
    ("er_visit_30d", "moderate"): (PRIMARY_CARE, 3, 7),
    ("er_visit_30d", "low"): (PRIMARY_CARE, 7, 14),
    ("care_need_30d", "high"): (PRIMARY_CARE, 1, 7),
    ("care_need_30d", "moderate"): (PRIMARY_CARE, 3, 14),
    ("care_need_30d", "low"): (TELEHEALTH, 7, 30),
    ("care_need_90d", "high"): (PRIMARY_CARE, 7, 30),
    ("care_need_90d", "moderate"): (PRIMARY_CARE, 30, 60),
    ("care_need_90d", "low"): (TELEHEALTH, 30, 90),
}


@dataclass(frozen=True)
class VisitWindow:
    prediction_type: str
    predicted_probability: float
    risk_band: str
    visit_type: str
    window_start: date
    window_end: date
    rule: str

    def as_dict(self) -> dict:
        out = asdict(self)
        out["window_start"], out["window_end"] = str(self.window_start), str(self.window_end)
        return out


def visit_window(target: str, probability: float, today: date) -> VisitWindow:
    band = band_for(probability)
    if (target, band) not in WINDOWS:
        raise ValueError(f"no visit window for {target}")
    visit_type, start, end = WINDOWS[(target, band)]
    return VisitWindow(target, round(float(probability), 4), band, visit_type, today + timedelta(days=start),
                       today + timedelta(days=end),
                       f"{target.replace('_', ' ')} {band} risk ({probability:.1%}): "
                       f"{visit_type.replace('_', ' ')} in {start} to {end} days")
