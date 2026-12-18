"""FR-3.1.4 / NFR-4.2.2: live training on the 33 servable inputs behind TRAIN_SERVING_INPUTS (off by default).

On, every model trains on app.ml.train.SERVING_INPUT_COLS (the 17 live inputs and the 16 candidate inputs serving
already computes, PR #144): the training frame, the drift reference and the override rows get them from the same
builders, and the bundle names all 33, so serving turns the candidate inputs on. The promotion gate scores the
current model on its own inputs, whichever set it reads. Off, training reads the 17 as before.
"""
from datetime import date
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd
import pytest

from app.config import Settings
from app.ml import artifacts, drift, feedback
from app.ml import train as tr

IDX = "2026-05-23"


def _with_candidates(df: pd.DataFrame, seed: int = 5) -> pd.DataFrame:
    """The 16 candidate inputs, seeded; prior_acute_12m follows the 90-day label so a model can use it."""
    rng = np.random.default_rng(seed)
    out = df.copy()
    for c in tr.CANDIDATE_INPUT_COLS:
        out[c] = rng.normal(0, 1, len(df)).round(3)
    out["prior_acute_12m"] = (2 * df["care_need_90d"] + rng.poisson(1, len(df))).astype(float)
    return out


def _add(df, index_date, engine=None, seen=None):
    if seen is not None:
        seen.append(index_date)
    return _with_candidates(df)


def _settings(monkeypatch, **values):
    import app.config
    monkeypatch.setattr(app.config, "get_settings", lambda: Settings(**values))


def _postgres(monkeypatch, df, info, live_calls):
    monkeypatch.setattr(tr, "load_postgres", lambda as_of=None, limit=None: (df.copy(), info))
    monkeypatch.setattr(drift, "load_live",
                        lambda **k: live_calls.append(k) or (_with_candidates(df) if k.get("candidates") else df.copy()))
    monkeypatch.setattr(feedback, "load_overrides", lambda: pd.DataFrame(columns=feedback.COLUMNS))


@pytest.fixture(scope="module")
def cohort():
    df, info = tr.load_memory(n=1200, seed=9)
    return df, {**info, "source": "postgres", "index_date": IDX}


def test_off_by_default():
    assert Settings.model_fields["train_serving_inputs"].default is False


def test_run_trains_every_model_on_the_33_inputs(cohort, tmp_path):
    df, info = cohort
    metrics = tr.run(_with_candidates(df), info, tmp_path, version="v33", feature_cols=tr.SERVING_INPUT_COLS)
    bundle = artifacts.load_bundle(tmp_path)[0]
    assert metrics["feature_cols"] == tr.SERVING_INPUT_COLS == bundle["feature_cols"]
    assert all(e["model"].feature_cols == tr.SERVING_INPUT_COLS for e in bundle["models"].values())
    assert set(metrics["drift_baseline"]["features"]) == set(tr.SERVING_INPUT_COLS)
    names = {f["feature"] for f in metrics["targets"]["care_need_90d"]["feature_importances"]}
    assert "prior_acute_12m" in names   # the planted candidate input is read and explained


class TestMain:
    def test_on_reads_the_candidate_inputs_from_the_same_builders(self, cohort, monkeypatch, tmp_path):
        df, info = cohort
        seen, live = [], []
        _postgres(monkeypatch, df, info, live)
        monkeypatch.setattr(tr, "with_candidate_inputs", lambda d, i, e=None: _add(d, i, e, seen))
        _settings(monkeypatch, train_serving_inputs=True)
        metrics = tr.main(["--source", "postgres", "--no-knn", "--model-dir", str(tmp_path)])
        assert seen == [IDX] and metrics["feature_cols"] == tr.SERVING_INPUT_COLS
        assert live and all(k.get("candidates") is True for k in live)
        assert artifacts.load_bundle(tmp_path)[0]["feature_cols"] == tr.SERVING_INPUT_COLS

    def test_off_reads_the_17_and_never_builds_candidate_inputs(self, cohort, monkeypatch, tmp_path):
        df, info = cohort
        live = []
        _postgres(monkeypatch, df, info, live)
        monkeypatch.setattr(tr, "with_candidate_inputs", MagicMock(side_effect=AssertionError("must not run")))
        _settings(monkeypatch)
        metrics = tr.main(["--source", "postgres", "--no-knn", "--model-dir", str(tmp_path)])
        assert metrics["feature_cols"] == tr.FEATURE_COLS
        assert live and all(k.get("candidates") is False for k in live)

    def test_on_with_the_memory_cohort_is_refused(self, monkeypatch, tmp_path):
        _settings(monkeypatch, train_serving_inputs=True)
        with pytest.raises(SystemExit, match="TRAIN_SERVING_INPUTS needs --source postgres"):
            tr.main(["--source", "memory", "--n", "300", "--model-dir", str(tmp_path)])


class TestGateOnTheCurrentModelsOwnInputs:
    def test_a_current_model_on_33_inputs_is_scored_on_them_when_training_goes_back_to_17(self, cohort, monkeypatch,
                                                                                         tmp_path):
        df, info = cohort
        tr.run(_with_candidates(df), info, tmp_path, version="v33", feature_cols=tr.SERVING_INPUT_COLS)
        seen, live = [], []
        _postgres(monkeypatch, df, info, live)
        monkeypatch.setattr(tr, "with_candidate_inputs", lambda d, i, e=None: _add(d, i, e, seen))
        _settings(monkeypatch)
        metrics = tr.main(["--source", "postgres", "--no-knn", "--model-dir", str(tmp_path)])
        assert seen == [IDX]   # added for the gate only
        assert metrics["feature_cols"] == tr.FEATURE_COLS
        gate = metrics["promotion"]
        for target in tr.TARGETS:
            assert gate["targets"][target]["current_roc_auc"] is not None

    def test_a_current_model_on_17_is_scored_on_its_17_when_training_moves_to_33(self, cohort, tmp_path):
        df, info = cohort
        tr.run(df, info, tmp_path, version="v17")
        current = artifacts.load_bundle(tmp_path)[0]["models"]
        metrics = tr.run(_with_candidates(df), info, None, version="v33", feature_cols=tr.SERVING_INPUT_COLS,
                         incumbent=current)
        alone = tr.run(df, info, None, version="v17b")
        for target in tr.TARGETS:
            entry = metrics["promotion"]["targets"][target]
            # the current model's test ROC-AUC is the one it gets on its own 17 inputs
            assert entry["current_roc_auc"] == alone["targets"][target]["test"]["roc_auc"]


def test_override_rows_carry_all_33_inputs(cohort):
    df, info = cohort
    engine = MagicMock()
    engine.connect.return_value.__enter__.return_value.execute.return_value.scalar.return_value = date(2027, 3, 1)
    ov = pd.DataFrame({"patient_id": df.patient_id.iloc[:250].to_numpy(), "prediction_type": "care_need_90d",
                       "original_value": 0.2, "overridden_value": 0.6, "created_at": pd.Timestamp("2027-02-20")})
    seen = []
    with (patch.object(tr, "load_postgres", return_value=(df, info)),
          patch.object(tr, "with_candidate_inputs", side_effect=lambda d, i, e=None: _add(d, i, e, seen))):
        rows, _ = feedback.load_override_labels(ov, engine=engine, candidates=True)
        plain, _ = feedback.load_override_labels(ov, engine=engine)
    assert len(rows) and set(tr.SERVING_INPUT_COLS) <= set(rows.columns) and seen
    assert not set(tr.CANDIDATE_INPUT_COLS) & set(plain.columns)
