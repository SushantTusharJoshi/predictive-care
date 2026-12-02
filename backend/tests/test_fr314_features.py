"""FR-3.1.4 inputs: prior ER and acute visits in the last 12 months, the Charlson-style severity index, and the UCI
Charlson index. The leakage check rebuilds the features after adding rows on and after the index date; a feature
that reads them changes and fails it (a deliberately leaky builder proves the check can fail)."""
import uuid
from datetime import date, timedelta

import pandas as pd
import pytest
from sqlalchemy import text

from app.ml import train as tr
from app.ml.benchmark import uci_diabetes as uci

IDX = date(2026, 5, 23)
PATIENTS = ["p1", "p2", "p3"]


def _d(days: int) -> str:
    return str(IDX + timedelta(days=days))


def _history():
    enc = pd.DataFrame([
        ("p1", _d(-1), "er"), ("p1", _d(-200), "er"), ("p1", _d(-365), "urgent_care"),   # 365 days back is in
        ("p1", _d(-366), "er"),                                                          # 366 days back is out
        ("p2", _d(-30), "inpatient"), ("p2", _d(-10), "office_visit"),
    ], columns=["patient_id", "encounter_date", "encounter_type"])
    dx = pd.DataFrame([
        ("p1", "copd", _d(-900)), ("p1", "asthma", None),                     # one pulmonary group, counted once
        ("p1", "heart_failure", _d(-1)), ("p2", "ckd", _d(-400)), ("p2", "hypertension", _d(-400)),
    ], columns=["patient_id", "condition", "onset_date"])
    return enc, dx


def _future_rows(enc, dx):
    """Rows on and after the index date only: the label window and beyond."""
    enc2 = pd.concat([enc, pd.DataFrame([(p, _d(k), t) for p in PATIENTS for k in (0, 1, 29, 89, 400)
                                         for t in ("er", "inpatient", "urgent_care")],
                                        columns=enc.columns)], ignore_index=True)
    dx2 = pd.concat([dx, pd.DataFrame([(p, c, _d(k)) for p in PATIENTS for k in (0, 5)
                                       for c in ("heart_failure", "ckd", "diabetes_type2", "copd")],
                                      columns=dx.columns)], ignore_index=True)
    return enc2, dx2


def assert_uses_only_pre_index(builder):
    enc, dx = _history()
    before = builder(PATIENTS, enc, dx, IDX)
    after = builder(PATIENTS, *_future_rows(enc, dx), IDX)
    pd.testing.assert_frame_equal(before, after, obj="features after adding rows on or after the index date")


def _leaky_builder(patient_ids, enc, dx, index_date):
    """Counts ER visits through index + 30 days, i.e. inside the label window."""
    out = tr.history_features(patient_ids, enc, dx, index_date)
    e = enc.assign(encounter_date=pd.to_datetime(enc["encounter_date"]))
    e = e[(e["encounter_type"] == "er") & (e["encounter_date"] < pd.Timestamp(index_date) + pd.Timedelta(days=30))]
    out["prior_er_12m"] = e.groupby("patient_id").size().reindex(out.index, fill_value=0).astype(int)
    return out


class TestHistoryFeatures:
    def test_counts_only_the_12_months_before_the_index_date(self):
        f = tr.history_features(PATIENTS, *_history(), IDX)
        assert f.loc["p1", "prior_er_12m"] == 2 and f.loc["p1", "prior_acute_12m"] == 3
        assert f.loc["p2", "prior_er_12m"] == 0 and f.loc["p2", "prior_acute_12m"] == 1
        assert f.loc["p3"].tolist() == [0, 0, 0.0]

    def test_severity_index_is_a_charlson_style_weight_sum_scaled_to_0_1(self):
        f = tr.history_features(PATIENTS, *_history(), IDX)
        assert f.loc["p1", "severity_index"] == pytest.approx((1 + 1) / tr.CHARLSON_MAX)   # pulmonary once + CHF
        assert f.loc["p2", "severity_index"] == pytest.approx(2 / tr.CHARLSON_MAX)         # CKD; hypertension is 0
        every = pd.DataFrame({"patient_id": "p1", "condition": list(tr.CHARLSON_GROUPS) + ["anxiety"],
                              "onset_date": _d(-5)})
        top = tr.history_features(["p1"], pd.DataFrame(columns=["patient_id", "encounter_date", "encounter_type"]),
                                  every, IDX)
        assert top.loc["p1", "severity_index"] == pytest.approx(1.0)

    def test_rows_on_or_after_the_index_date_do_not_change_any_feature(self):
        assert_uses_only_pre_index(tr.history_features)

    def test_a_feature_computed_after_the_index_date_fails_the_leakage_check(self):
        with pytest.raises(AssertionError):
            assert_uses_only_pre_index(_leaky_builder)

    def test_the_live_feature_set_is_unchanged(self):
        assert not set(tr.HISTORY_FEATURE_COLS) & set(tr.FEATURE_COLS)
        assert not set(tr.HISTORY_FEATURE_COLS) & tr.LEAKY_FEATURES
        assert len(tr.FEATURE_COLS) == 17


@pytest.mark.postgres
def test_load_history_reads_only_rows_before_the_index_date(pg_db):
    pid = str(uuid.uuid4())
    with pg_db.sync.begin() as conn:
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, mrn) VALUES (:p, 'F', 'L', 'T1')"),
                     {"p": pid})
        for days, kind in ((-3, "er"), (-100, "urgent_care"), (-400, "er"), (0, "er"), (10, "inpatient")):
            conn.execute(text("INSERT INTO encounters (encounter_id, patient_id, encounter_date, encounter_type) "
                              "VALUES (gen_random_uuid(), :p, :d, :t)"), {"p": pid, "d": IDX + timedelta(days), "t": kind})
        for cond, days in (("ckd", -50), ("heart_failure", 3)):
            conn.execute(text("INSERT INTO diagnoses (diagnosis_id, patient_id, condition, onset_date) "
                              "VALUES (gen_random_uuid(), :p, :c, :d)"), {"p": pid, "c": cond, "d": IDX + timedelta(days)})
    f = tr.load_history([pid], IDX, engine=pg_db.sync)
    assert f.loc[pid].tolist() == [1, 2, pytest.approx(2 / tr.CHARLSON_MAX)]


class TestUciCharlson:
    @pytest.mark.parametrize("code,groups", [
        ("428", {"chf"}), ("428.0", {"chf"}), ("42", {"hiv_aids"}), ("250.01", {"diabetes"}),
        ("250.42", {"diabetes_complications"}), ("250.8", set()), ("V43.4", {"peripheral_vascular"}),
        ("197.7", {"metastatic"}), ("585", {"renal"}), ("496", {"pulmonary"}), ("4", set()), ("?", set()),
        ("E909", set()), ("414", set()),
        # the file drops trailing zeros: 250 is 250.00, 456 is 456.0, 199 is 199.0, 456.2 is 456.20
        ("250", {"diabetes"}), ("456", {"severe_liver"}), ("199", {"metastatic"}), ("456.2", {"severe_liver"}),
        ("583", {"renal"}), ("714.8", set()), ("4280", set()), ("531", set()), ("531.4", {"peptic_ulcer"}),
    ])
    def test_icd9_groups(self, code, groups):
        assert uci.charlson_groups(code) == groups

    def test_each_group_once_and_the_heavier_of_a_hierarchy_pair(self):
        assert uci.charlson_index(("250.01", "250.42", "428")) == 3      # complicated diabetes 2 + CHF 1
        assert uci.charlson_index(("153", "197", "?")) == 6               # metastatic replaces malignancy
        assert uci.charlson_index(("428", "428.0", "401")) == 1

    def test_severity_reads_only_the_rows_own_diagnoses(self):
        rows = pd.DataFrame({"diag_1": ["428", "401"], "diag_2": ["585", "?"], "diag_3": ["?", "?"]}, index=[7, 9])
        assert uci.severity_features(rows)["charlson_index"].to_dict() == {7: 3, 9: 0}

    def test_not_in_either_published_track(self):
        assert not set(uci.SEVERITY_COLS) & set(uci.FULL_FEATURE_COLS)
