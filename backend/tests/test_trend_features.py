"""FR-3.1.2 / NFR-4.2.2 candidate inputs: same-condition-group visits, seasonality, days since surgery, HbA1c and
creatinine slopes, rolling 30/60/90-day vitals. The leakage check rebuilds the features after adding rows on and
after the index date; a feature that reads them changes and fails it (a deliberately leaky builder proves the check
can fail)."""
from datetime import date, timedelta

import pandas as pd
import pytest

from app.ml import train as tr

IDX = date(2026, 5, 23)
PATIENTS = ["p1", "p2", "p3"]
ENC_COLS = ["patient_id", "encounter_date", "encounter_type", "chief_complaint"]


def _d(days: int) -> str:
    return str(IDX + timedelta(days=days))


def _rows():
    enc = pd.DataFrame([
        ("p1", _d(-10), "office_visit", "shortness_of_breath"),   # copd: respiratory, counts
        ("p1", _d(-300), "er", "shortness_of_breath"),            # counts, and in last year's season window
        ("p1", _d(-364), "urgent_care", "chest_pain"),            # p1 has no cardiovascular diagnosis
        ("p1", _d(-366), "office_visit", "shortness_of_breath"),  # older than 12 months
        ("p1", _d(-40), "office_visit", "post-op check"),         # surgical, 40 days ago
        ("p2", _d(-20), "office_visit", "lab_review"),            # ckd: metabolic_renal, counts
        ("p2", _d(-280), "er", "acute_illness"),                  # acute, in [idx-365, idx-275)
        ("p2", _d(-270), "er", "acute_illness"),                  # acute, after that window
        ("p2", _d(-900), "surgery", "knee"),                      # surgical, past the cap
    ], columns=ENC_COLS)
    dx = pd.DataFrame([("p1", "copd", _d(-900)), ("p2", "ckd", None), ("p2", "hypertension", _d(5))],
                      columns=["patient_id", "condition", "onset_date"])
    labs = pd.DataFrame([
        ("p1", "hba1c", 7.0, _d(-400)),                                       # not among the last 3
        ("p1", "hba1c", 6.0, _d(-120)), ("p1", "hba1c", 6.5, _d(-60)), ("p1", "hba1c", 7.0, _d(-1)),
        ("p2", "creatinine", 1.2, _d(-30)),                                   # one result: slope 0
        ("p1", "glucose", 300.0, _d(-5)),
    ], columns=["patient_id", "test_name", "value", "lab_date"])
    vit = pd.DataFrame([
        ("p1", _d(-10), 140, 80), ("p1", _d(-50), 120, 70), ("p1", _d(-80), 100, 60), ("p1", _d(-200), 160, 90),
        ("p2", _d(-200), 150, 100),                                           # nothing in 90 days: own mean
    ], columns=["patient_id", "vital_date", "systolic_bp", "heart_rate"])
    return enc, dx, labs, vit


def _future_rows(enc, dx, labs, vit):
    """Rows on and after the index date only: the label window and beyond."""
    days = (0, 1, 29, 89, 400)
    enc2 = pd.concat([enc, pd.DataFrame([(p, _d(k), t, c) for p in PATIENTS for k in days
                                         for t, c in (("er", "shortness_of_breath"), ("surgery", "post-op"),
                                                      ("urgent_care", "lab_review"))], columns=ENC_COLS)],
                     ignore_index=True)
    dx2 = pd.concat([dx, pd.DataFrame([(p, c, _d(k)) for p in PATIENTS for k in (0, 5)
                                       for c in ("copd", "heart_failure", "ckd")], columns=dx.columns)],
                    ignore_index=True)
    labs2 = pd.concat([labs, pd.DataFrame([(p, t, 50.0 + k, _d(k)) for p in PATIENTS for k in days
                                           for t in ("hba1c", "creatinine")], columns=labs.columns)],
                      ignore_index=True)
    vit2 = pd.concat([vit, pd.DataFrame([(p, _d(k), 220, 180) for p in PATIENTS for k in days],
                                        columns=vit.columns)], ignore_index=True)
    return enc2, dx2, labs2, vit2


def assert_uses_only_pre_index(builder):
    rows = _rows()
    before = builder(PATIENTS, *rows, IDX)
    after = builder(PATIENTS, *_future_rows(*rows), IDX)
    pd.testing.assert_frame_equal(before, after, obj="features after adding rows on or after the index date")


def _leaky_builder(patient_ids, enc, dx, labs, vit, index_date):
    """Averages systolic BP through index + 30 days, i.e. inside the label window."""
    out = tr.trend_features(patient_ids, enc, dx, labs, vit, index_date)
    v = vit.assign(vital_date=pd.to_datetime(vit["vital_date"]))
    v = v[(v["vital_date"] >= pd.Timestamp(index_date) - pd.Timedelta(days=30))
          & (v["vital_date"] < pd.Timestamp(index_date) + pd.Timedelta(days=30))]
    out["sbp_30d"] = v.groupby("patient_id")["systolic_bp"].mean().reindex(out.index).fillna(out["sbp_30d"])
    return out


class TestTrendFeatures:
    def test_columns_are_candidates_only(self):
        assert list(tr.trend_features(PATIENTS, *_rows(), IDX).columns) == tr.TREND_FEATURE_COLS
        assert not set(tr.TREND_FEATURE_COLS) & set(tr.FEATURE_COLS)
        assert not set(tr.TREND_FEATURE_COLS) & tr.LEAKY_FEATURES

    def test_same_group_visits_count_complaints_of_a_held_group_in_12_months(self):
        f = tr.trend_features(PATIENTS, *_rows(), IDX)
        assert f.loc["p1", "same_group_visits_12m"] == 2   # two shortness of breath visits; chest pain is not held
        assert f.loc["p2", "same_group_visits_12m"] == 1   # ckd lab review; hypertension starts after the index
        assert f.loc["p3", "same_group_visits_12m"] == 0

    def test_season_and_last_years_season_window(self):
        f = tr.trend_features(PATIENTS, *_rows(), IDX)
        assert (f["index_season"] == 1).all()               # 23 May: spring
        assert [tr.season_of(date(2026, m, 1)) for m in (12, 1, 3, 6, 9)] == [0, 0, 1, 2, 3]
        assert f.loc["p1", "acute_same_season_last_year"] == 2   # ER 300 and urgent care 364 days back
        assert f.loc["p2", "acute_same_season_last_year"] == 1   # 280 days back in, 270 days back out

    def test_days_since_surgery_capped(self):
        f = tr.trend_features(PATIENTS, *_rows(), IDX)
        assert f.loc["p1", "days_since_surgery"] == 40
        assert f.loc["p2", "days_since_surgery"] == tr.SURGERY_CAP_DAYS   # 900 days back
        assert f.loc["p3", "days_since_surgery"] == tr.SURGERY_CAP_DAYS   # none

    def test_lab_slope_over_the_last_three_results(self):
        f = tr.trend_features(PATIENTS, *_rows(), IDX)
        # last three p1 HbA1c: 6.0 at -120, 6.5 at -60, 7.0 at -1 days
        assert f.loc["p1", "hba1c_slope"] == pytest.approx(0.2516, abs=1e-3)
        assert f.loc["p2", "creatinine_slope"] == 0.0 and f.loc["p3", "hba1c_slope"] == 0.0

    def test_rolling_vitals_fall_back_to_the_patients_own_mean_then_defaults(self):
        f = tr.trend_features(PATIENTS, *_rows(), IDX)
        assert f.loc["p1", ["sbp_30d", "sbp_60d", "sbp_90d"]].tolist() == [140, 130, 120]
        assert f.loc["p1", ["hr_30d", "hr_60d", "hr_90d"]].tolist() == [80, 75, 70]
        assert f.loc["p2", ["sbp_90d", "hr_30d"]].tolist() == [150, 100]
        assert f.loc["p3", ["sbp_30d", "hr_90d"]].tolist() == [120, 75]

    def test_rows_on_or_after_the_index_date_do_not_change_any_feature(self):
        assert_uses_only_pre_index(tr.trend_features)

    def test_the_leakage_check_fails_a_feature_computed_after_the_index_date(self):
        with pytest.raises(AssertionError):
            assert_uses_only_pre_index(_leaky_builder)

    def test_no_rows_at_all(self):
        empty = (pd.DataFrame(columns=ENC_COLS), pd.DataFrame(columns=["patient_id", "condition", "onset_date"]),
                 pd.DataFrame(columns=["patient_id", "test_name", "value", "lab_date"]),
                 pd.DataFrame(columns=["patient_id", "vital_date", "systolic_bp", "heart_rate"]))
        f = tr.trend_features(["p9"], *empty, IDX)
        assert f.loc["p9"].tolist() == [0, 1, 0, tr.SURGERY_CAP_DAYS, 0, 0, 120, 120, 120, 75, 75, 75]
