"""scripts/retrain_candidates_experiment.py: the input sets and targets it compares, the candidate set with the stacked
meta-learner, and selection on the calibration slice only (the test slice cannot move it)."""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import fr314_experiment as fx  # noqa: E402
import retrain_candidates_experiment as rc  # noqa: E402

from app.ml import horizons as hz  # noqa: E402
from app.ml import train as tr  # noqa: E402


def test_input_sets_and_targets():
    assert rc.INPUT_SETS["live"] == tr.FEATURE_COLS
    assert rc.INPUT_SETS["prior"] == tr.FEATURE_COLS + tr.HISTORY_FEATURE_COLS + tr.APPOINTMENT_FEATURE_COLS
    assert rc.INPUT_SETS["all"] == rc.INPUT_SETS["prior"] + tr.TREND_FEATURE_COLS
    for cols in rc.INPUT_SETS.values():
        assert len(cols) == len(set(cols))
        assert not set(cols) & (tr.LEAKY_FEATURES | set(rc.ALL_TARGETS))
    assert rc.ALL_TARGETS == ["er_visit_30d", "care_need_90d", "care_need_30d",
                              "care_need_7d", "care_need_14d", "er_visit_7d", "er_visit_14d"]
    assert rc.ALL_TARGETS[3:] == hz.CANDIDATE_TARGETS


@pytest.fixture(scope="module")
def split():
    df, _ = tr.load_memory(n=2000, seed=5)
    df[tr.FEATURE_COLS] = df[tr.FEATURE_COLS].astype(float)
    return tr.time_split(df)


def test_candidates_are_the_live_four_plus_stacked(split):
    train, _, _ = split
    models = rc.fit_all(train[tr.FEATURE_COLS], train["care_need_90d"].astype(int))
    assert tuple(models) == rc.ALGORITHMS == ("logreg", "xgboost", "lightgbm", "ensemble", "stacked")
    assert models["stacked"].algorithm == "stacked"


def test_selection_reads_the_calibration_slice_only(split):
    train, cal, test = split
    target = "care_need_90d"
    report, _ = fx.evaluate(train, cal, test, tr.FEATURE_COLS, target, rc.fit_all)
    scrambled = test.copy()
    scrambled[target] = np.random.default_rng(0).permutation(scrambled[target].to_numpy())
    again, _ = fx.evaluate(train, cal, scrambled, tr.FEATURE_COLS, target, rc.fit_all)
    assert again["selected"] == report["selected"]
    best = max(report["candidates"].values(), key=lambda r: r["calibration_roc_auc"])["calibration_roc_auc"]
    assert report["candidates"][report["selected"]]["calibration_roc_auc"] == best
    assert set(report["candidates"]) == set(rc.ALGORITHMS)
