"""FR-3.1.1 candidate 7 and 14-day labels (app/ml/horizons.py): windows, leakage, label rates on the in-memory
cohort, and the candidate training pipeline, which trains them without touching the live model."""
import json
import uuid
from datetime import date, timedelta

import pandas as pd
import pytest
from sqlalchemy import text

from app.ml import horizons as hz
from app.ml import train as tr

IDX = date(2026, 9, 1)
PATIENTS = ["p1", "p2", "p3", "p4"]
COLS = ["patient_id", "encounter_date", "encounter_type"]


def _d(days: int) -> str:
    return str(IDX + timedelta(days=days))


def _encounters() -> pd.DataFrame:
    return pd.DataFrame([
        ("p1", _d(0), "er"),                 # the index day is inside every window
        ("p2", _d(6), "urgent_care"),        # day 6: inside 7 days
        ("p2", _d(13), "er"),                # day 13: inside 14 days, not 7
        ("p3", _d(7), "inpatient"),          # day 7: outside 7 days, inside 14
        ("p3", _d(14), "er"),                # day 14: outside 14 days
        ("p4", _d(3), "office_visit"),       # not a care need
    ], columns=COLS)


class TestWindows:
    def test_each_window_is_index_to_index_plus_horizon(self):
        f = hz.horizon_labels(PATIENTS, _encounters(), IDX)
        assert f.to_dict("index") == {
            "p1": {"care_need_7d": 1, "care_need_14d": 1, "er_visit_7d": 1, "er_visit_14d": 1},
            "p2": {"care_need_7d": 1, "care_need_14d": 1, "er_visit_7d": 0, "er_visit_14d": 1},
            "p3": {"care_need_7d": 0, "care_need_14d": 1, "er_visit_7d": 0, "er_visit_14d": 0},
            "p4": {"care_need_7d": 0, "care_need_14d": 0, "er_visit_7d": 0, "er_visit_14d": 0},
        }

    def test_same_definitions_as_the_live_labels(self):
        assert hz.CARE_NEED_TYPES == ("er", "inpatient", "urgent_care")
        assert "encounter_type IN ('er', 'inpatient', 'urgent_care')" in tr.POSTGRES_SQL


class TestLeakage:
    def test_rows_before_the_index_date_or_after_the_window_do_not_change_a_label(self):
        before = hz.horizon_labels(PATIENTS, _encounters(), IDX)
        noise = pd.DataFrame([(p, _d(k), t) for p in PATIENTS for k in (-1, -30, -365, 14, 15, 30, 90)
                              for t in ("er", "inpatient", "urgent_care")], columns=COLS)
        after = hz.horizon_labels(PATIENTS, pd.concat([_encounters(), noise], ignore_index=True), IDX)
        pd.testing.assert_frame_equal(before, after)

    def test_no_candidate_label_is_a_feature_or_a_live_target(self):
        assert not set(hz.CANDIDATE_TARGETS) & set(tr.FEATURE_COLS)
        assert not set(hz.CANDIDATE_TARGETS) & set(tr.TARGETS)
        assert len(tr.FEATURE_COLS) == 17 and tr.TARGETS == ["er_visit_30d", "care_need_90d", "care_need_30d"]

    def test_the_features_do_not_change_when_the_labels_are_added(self):
        df, _ = tr.load_memory(500)
        joined = hz.with_labels(df, hz.memory_horizon_labels(df))
        pd.testing.assert_frame_equal(joined[df.columns].reset_index(drop=True), df.reset_index(drop=True))


class TestMemoryCohort:
    def test_nested_and_rates_scale_with_the_window(self):
        df, _ = tr.load_memory(20000)
        lab = hz.memory_horizon_labels(df)
        for kind, base in (("care_need", "care_need_30d"), ("er_visit", "er_visit_30d")):
            d7, d14, d30 = lab[f"{kind}_7d"], lab[f"{kind}_14d"], df[base].to_numpy()
            assert (d7 <= d14).all() and (d14.to_numpy() <= d30).all()
            assert d7.mean() == pytest.approx(d30.mean() * 7 / 30, rel=0.15)
            assert d14.mean() == pytest.approx(d30.mean() * 14 / 30, rel=0.1)
        rates = hz.label_rates(lab)
        assert 0 < rates["er_visit_7d"]["rate"] < rates["care_need_14d"]["rate"] < df["care_need_30d"].mean()

    def test_the_same_seed_gives_the_same_labels(self):
        df, _ = tr.load_memory(300)
        pd.testing.assert_frame_equal(hz.memory_horizon_labels(df), hz.memory_horizon_labels(df))


class TestPipeline:
    def test_trains_every_candidate_and_writes_no_model(self, tmp_path):
        report = hz.main(["--source", "memory", "--n", "4000", "--out", str(tmp_path)])
        assert set(report["targets"]) == set(hz.CANDIDATE_TARGETS)
        for target in ("care_need_7d", "care_need_14d"):
            t = report["targets"][target]
            assert t["selected"] in ("logreg", "xgboost", "lightgbm", "ensemble") and t["test"]["roc_auc"] > 0.5
        assert report["feature_cols"] == tr.FEATURE_COLS
        assert [p.name for p in tmp_path.iterdir()] == ["horizons-memory.json"]
        assert json.loads((tmp_path / "horizons-memory.json").read_text())["label_rates"] == report["label_rates"]

    def test_the_live_run_is_unchanged(self, tmp_path):
        df, info = tr.load_memory(1500)
        live = tr.run(df, info)
        with_candidates = tr.run(hz.with_labels(df, hz.memory_horizon_labels(df)), info)
        assert set(with_candidates["targets"]) == set(tr.TARGETS)
        for t in tr.TARGETS:
            assert with_candidates["targets"][t]["test"] == live["targets"][t]["test"]


@pytest.mark.postgres
def test_load_horizon_labels_reads_only_the_window(pg_db):
    pid = str(uuid.uuid4())
    with pg_db.sync.begin() as conn:
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, mrn) VALUES (:p, 'F', 'L', 'H1')"),
                     {"p": pid})
        for days, kind in ((-1, "er"), (5, "office_visit"), (9, "er"), (14, "inpatient"), (40, "er")):
            conn.execute(text("INSERT INTO encounters (encounter_id, patient_id, encounter_date, encounter_type) "
                              "VALUES (gen_random_uuid(), :p, :d, :t)"), {"p": pid, "d": IDX + timedelta(days), "t": kind})
    f = hz.load_horizon_labels([pid, "nobody"], IDX, engine=pg_db.sync)
    assert f.loc[pid].to_dict() == {"care_need_7d": 0, "care_need_14d": 1, "er_visit_7d": 0, "er_visit_14d": 1}
    assert f.loc["nobody"].tolist() == [0, 0, 0, 0]


@pytest.mark.postgres
def test_the_postgres_loader_gives_nested_labels_next_to_the_live_ones(cohort_db):
    """The path the training job takes (horizons.load "postgres"): a generated cohort, the live features and labels
    from load_postgres, and the candidate labels, which nest inside the live 30-day labels."""
    from tests.test_sim_labels_pg import _generate

    _generate(300, date(2026, 8, 21))
    df, info = hz.load("postgres")
    assert len(df) > 0 and info["candidate_label_windows"]["care_need_14d"] == "[index, index+14d)"
    for kind, base in (("care_need", "care_need_30d"), ("er_visit", "er_visit_30d")):
        assert (df[f"{kind}_7d"] <= df[f"{kind}_14d"]).all() and (df[f"{kind}_14d"] <= df[base]).all()
    assert (df["er_visit_14d"] <= df["care_need_14d"]).all()
    assert df["care_need_14d"].sum() > 0
