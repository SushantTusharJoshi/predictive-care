"""Seeding: 250 rows spread across bands and visit types, idempotent, through the button's function."""
import asyncio
import uuid
from datetime import date

import numpy as np
import pandas as pd
import pytest

import app.data.database_pg as db
from app.data import seed_recommendations as seed_mod
from app.ml.train import FEATURE_COLS
from app.services import recommendation_rules as rules

TODAY = date(2026, 11, 28)


class FakeModel:
    """A stand-in for RiskModel: probability from one feature, SHAP from a few."""

    def __init__(self, column, scale, threshold):
        self.column, self.scale, self.threshold = column, scale, threshold

    def predict_proba(self, X):
        p = np.clip(X[self.column].to_numpy(float) / self.scale, 0, 1)
        return np.column_stack([1 - p, p])

    def shap_values(self, X):
        out = np.zeros((len(X), len(FEATURE_COLS)))
        out[:, FEATURE_COLS.index("adherence_rate_90d")] = (70 - X["adherence_rate_90d"].to_numpy(float)) / 10
        out[:, FEATURE_COLS.index("smoker")] = X["smoker"].to_numpy(float)
        out[:, FEATURE_COLS.index("age")] = X["age"].to_numpy(float) / 100
        return out


MODELS = {
    "er_visit_30d": {"model": FakeModel("age", 100, 0.8)},
    "care_need_30d": {"model": FakeModel("n_diagnoses", 10, 0.5)},
    "care_need_90d": {"model": FakeModel("n_active_meds", 10, 0.5)},
}


def population(n=1500, seed=7):
    rng = np.random.default_rng(seed)
    df = pd.DataFrame(0.0, index=range(n), columns=FEATURE_COLS)
    df["age"] = rng.integers(20, 96, n)
    df["adherence_rate_90d"] = rng.integers(30, 101, n)
    df["n_sdoh_risks"] = rng.integers(0, 4, n)
    df["n_diagnoses"] = rng.integers(0, 7, n)
    df["n_active_meds"] = rng.integers(0, 7, n)
    df["smoker"] = rng.integers(0, 2, n)
    df.insert(0, "patient_id", [str(uuid.UUID(int=i + 1)) for i in range(n)])
    return df


@pytest.fixture()
def store(monkeypatch):
    """In-memory scheduling_recommendations behind the real function names."""
    rows = []

    async def create(patient_id, prediction_type, probability, visit_type, window_start, window_end):
        rows.append({"patient_id": patient_id, "prediction_type": prediction_type, "probability": probability,
                     "visit_type": visit_type, "window_start": window_start, "window_end": window_end,
                     "status": "pending"})
        return {"recommendation_id": str(uuid.uuid4()), "status": "pending"}

    async def pending():
        return {r["patient_id"] for r in rows if r["status"] == "pending"}

    monkeypatch.setattr(db, "create_scheduling_recommendation", create)
    async def no_signups():
        return set()

    monkeypatch.setattr(seed_mod, "pending_patient_ids", pending)
    monkeypatch.setattr(seed_mod, "signup_patient_ids", no_signups)
    return rows


def run(n=250, frame=None, seed=seed_mod.SEED):
    return asyncio.run(seed_mod.seed(n, seed, frame=population() if frame is None else frame,
                                     models=MODELS, feature_cols=FEATURE_COLS, today=TODAY))


def test_seeds_250_spread_across_bands_and_visit_types(store):
    summary = run()
    assert summary["inserted"] == 250 == len(store)
    assert len({r["patient_id"] for r in store}) == 250
    assert set(summary["by_band"]) == {"high", "medium", "low"}
    assert min(summary["by_band"].values()) >= 60          # not only the top of the list
    assert set(summary["by_visit_type"]) == set(rules.VISIT_TYPES)
    assert set(summary["by_prediction_type"]) <= set(MODELS)
    assert sum(summary["by_visit_type"].values()) == 250


def test_rows_have_the_button_shape(store):
    run(20)
    for r in store:
        uuid.UUID(r["patient_id"])
        assert r["prediction_type"] in MODELS and r["visit_type"] in rules.VISIT_TYPES
        assert 0.0 <= r["probability"] <= 1.0
        assert r["window_start"] == TODAY and r["window_end"] > r["window_start"]


def test_rerun_inserts_nothing(store):
    first = run()
    second = run()
    assert first["inserted"] == 250
    assert second["inserted"] == 0 and second["skipped_pending"] == 250
    assert len(store) == 250


def test_patient_already_pending_from_the_button_is_skipped(store):
    run()
    picked = store[0]["patient_id"]
    store.clear()
    store.append({"patient_id": picked, "status": "pending", "visit_type": "follow_up"})  # the button's row
    summary = run()
    assert (summary["inserted"], summary["skipped_pending"]) == (249, 1)
    assert [r["patient_id"] for r in store].count(picked) == 1


def test_selection_is_seeded_and_deterministic():
    bands = {str(i): ("high", "medium", "low")[i % 3] for i in range(90)}
    a = seed_mod.select_spread(bands, 30, seed=1)
    assert a == seed_mod.select_spread(bands, 30, seed=1)
    assert a != seed_mod.select_spread(bands, 30, seed=2)
    assert [bands[i] for i in a].count("high") == 10


def test_selection_fills_from_other_bands_when_one_runs_out():
    bands = {"h1": "high", **{f"l{i}": "low" for i in range(10)}}
    assert len(seed_mod.select_spread(bands, 6)) == 6
    assert len(seed_mod.select_spread(bands, 50)) == 11


def test_risk_band():
    th = {"a": 0.4, "b": 0.5}
    assert seed_mod.risk_band({"a": 0.4, "b": 0.0}, th) == "high"
    assert seed_mod.risk_band({"a": 0.2, "b": 0.1}, th) == "medium"
    assert seed_mod.risk_band({"a": 0.1, "b": 0.1}, th) == "low"


def test_main_prints_counts(store, monkeypatch, capsys):
    monkeypatch.setattr(seed_mod, "load_live_model", lambda: (MODELS, FEATURE_COLS))
    monkeypatch.setattr(seed_mod, "load_live_frame", population)
    monkeypatch.setattr(db, "close_db", lambda: asyncio.sleep(0))
    summary = seed_mod.main(["--n", "30"])
    out = capsys.readouterr().out
    assert summary["inserted"] == 30
    assert "by visit type" in out and "by prediction type" in out


def test_seed_loads_candidate_inputs_for_a_bundle_that_reads_them(store, monkeypatch):
    # the CLI loads the bundle without apply_bundle, so it must ask for the 16 candidate inputs itself
    from app.ml.train import CANDIDATE_INPUT_COLS
    asked = []

    def frame_loader(candidates=False):
        asked.append(candidates)
        df = population()
        for c in CANDIDATE_INPUT_COLS:
            df[c] = 0.0
        return df

    class WideModel(FakeModel):   # SHAP over all the bundle's inputs, as a 33-input model gives
        def shap_values(self, X):
            return np.column_stack([super().shap_values(X), np.zeros((len(X), len(CANDIDATE_INPUT_COLS)))])

    wide = {t: {"model": WideModel(d["model"].column, d["model"].scale, d["model"].threshold)}
            for t, d in MODELS.items()}
    monkeypatch.setattr(seed_mod, "load_live_frame", frame_loader)
    cols = FEATURE_COLS + CANDIDATE_INPUT_COLS
    asyncio.run(seed_mod.seed(10, frame=None, models=wide, feature_cols=cols, today=TODAY))
    asyncio.run(seed_mod.seed(10, frame=None, models=MODELS, feature_cols=FEATURE_COLS, today=TODAY))
    assert asked == [True, False]
    assert seed_mod.reads_candidate_inputs(cols) and not seed_mod.reads_candidate_inputs(FEATURE_COLS)
