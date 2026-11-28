"""Follow-up rules: every visit type is reachable, and the same input gives the same output."""
from datetime import date, timedelta

import pytest

from app.services import recommendation_rules as rules

TODAY = date(2026, 11, 28)
TH = {"er_visit_30d": 0.30, "care_need_30d": 0.40, "care_need_90d": 0.50}


def d(feature, shap, value=0.0):
    return {"feature": feature, "shap_value": shap, "value": value}


CLINICAL = [d("n_diagnoses", 0.6, 5), d("avg_sbp", 0.3, 150), d("adherence_rate_90d", 0.1, 88)]
ADHERENCE = [d("adherence_rate_90d", 0.9, 55), d("adherence_trend", 0.4, -20), d("age", 0.3, 60)]


def test_high_er_risk_is_urgent_clinic_within_48_hours():
    rec = rules.recommend({"er_visit_30d": 0.45, "care_need_30d": 0.9, "care_need_90d": 0.9}, TH,
                          ADHERENCE, TODAY, features={"adherence_rate_90d": 40, "n_sdoh_risks": 3})
    assert (rec.visit_type, rec.prediction_type) == (rules.URGENT_CLINIC, "er_visit_30d")
    assert rec.window_start == TODAY and rec.window_end == TODAY + timedelta(days=2)
    assert rec.predicted_probability == 0.45


def test_low_adherence_with_sdoh_risk_is_home_nurse():
    rec = rules.recommend({"er_visit_30d": 0.1, "care_need_30d": 0.5, "care_need_90d": 0.3}, TH,
                          CLINICAL, TODAY, features={"adherence_rate_90d": 50, "n_sdoh_risks": 2})
    assert rec.visit_type == rules.HOME_NURSE
    assert rec.prediction_type == "care_need_30d"   # furthest above its threshold
    assert rec.window_end == TODAY + timedelta(days=7)


def test_adherence_drivers_dominate_is_pharmacist_review():
    rec = rules.recommend({"er_visit_30d": 0.1, "care_need_30d": 0.5, "care_need_90d": 0.3}, TH,
                          ADHERENCE, TODAY, features={"adherence_rate_90d": 55, "n_sdoh_risks": 0})
    assert rec.visit_type == rules.PHARMACIST_REVIEW
    assert rec.rule == "adherence_drivers_dominate"


def test_flagged_30d_care_need_is_primary_care_within_7_days():
    rec = rules.recommend({"er_visit_30d": 0.1, "care_need_30d": 0.5, "care_need_90d": 0.3}, TH,
                          CLINICAL, TODAY, features={"adherence_rate_90d": 88, "n_sdoh_risks": 3})
    assert (rec.visit_type, rec.prediction_type) == (rules.PRIMARY_CARE, "care_need_30d")
    assert rec.window_end == TODAY + timedelta(days=7)


def test_nothing_flagged_is_telehealth_within_14_days():
    rec = rules.recommend({"er_visit_30d": 0.05, "care_need_30d": 0.1, "care_need_90d": 0.4}, TH,
                          CLINICAL, TODAY, features={"adherence_rate_90d": 92, "n_sdoh_risks": 0})
    assert rec.visit_type == rules.TELEHEALTH
    assert rec.prediction_type == "care_need_90d"   # 0.4/0.5 is the highest ratio
    assert rec.window_end == TODAY + timedelta(days=14)


def test_drivers_may_be_per_target_and_carry_the_values():
    per_target = {"care_need_30d": [d("adherence_rate_90d", 1.0, 45), d("n_sdoh_risks", 0.5, 3)],
                  "er_visit_30d": CLINICAL, "care_need_90d": CLINICAL}
    rec = rules.recommend({"er_visit_30d": 0.1, "care_need_30d": 0.5, "care_need_90d": 0.3}, TH, per_target, TODAY)
    assert rec.visit_type == rules.HOME_NURSE


def test_at_threshold_counts_as_flagged_like_the_predict_path():
    rec = rules.recommend({"er_visit_30d": 0.30, "care_need_30d": 0.0, "care_need_90d": 0.0}, TH, [], TODAY)
    assert rec.visit_type == rules.URGENT_CLINIC


def test_deterministic_and_ties_break_on_target_name():
    scores = {"care_need_90d": 0.25, "care_need_30d": 0.20}
    th = {"care_need_90d": 0.5, "care_need_30d": 0.4}   # both at ratio 0.5
    first = rules.recommend(scores, th, CLINICAL, TODAY)
    assert all(rules.recommend(scores, th, CLINICAL, TODAY) == first for _ in range(5))
    assert first.prediction_type == "care_need_30d"


def test_adherence_share_ignores_protective_drivers():
    assert rules.adherence_share([d("adherence_rate_90d", -2.0), d("age", 1.0)]) == 0.0
    assert rules.adherence_share([d("adherence_rate_90d", 3.0), d("age", 1.0)]) == pytest.approx(0.75)
    assert rules.adherence_share([]) == 0.0


def test_every_visit_type_has_a_window_and_no_scores_is_an_error():
    assert set(rules.WINDOW_DAYS) == set(rules.VISIT_TYPES)
    with pytest.raises(ValueError):
        rules.recommend({}, TH, [], TODAY)
