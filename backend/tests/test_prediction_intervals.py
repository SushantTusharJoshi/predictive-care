"""FR-3.1.3: per calibrated prediction, the observed outcome rate of held-out patients with similar scores and its
Wilson 95% interval, from the model's stored test-slice reliability table."""
from unittest.mock import patch

import numpy as np
import pytest

from app.ml import intervals as iv
from app.ml import train as tr


def _rel(**bins):
    """Reliability rows: bin label -> (n, observed_rate)."""
    return [{"bin": b, "n": n, "observed_rate": r} for b, (n, r) in bins.items()]


def test_wilson_matches_the_textbook_values():
    lo, hi = iv.wilson(50, 100)
    assert (round(lo, 4), round(hi, 4)) == (0.4038, 0.5962)
    lo, hi = iv.wilson(0, 50)
    assert lo == 0.0 and round(hi, 4) == 0.0713


def test_bins_match_train_reliability_including_the_exact_edges():
    probs = [0.0, 0.0999, 0.1, 0.3, 0.7, 0.95, 1.0]
    rows, _ = tr.reliability([0] * len(probs), probs)
    expected = sorted({r["bin"] for r in rows})
    assert sorted({iv.bin_label(iv.bin_index(p)) for p in probs}) == expected
    # 0.3 and 0.7 sit on float edges (linspace gives 0.30000000000000004): each lands where training puts it
    for p in (0.3, 0.7):
        [row], _ = tr.reliability([0], [p])
        assert iv.bin_label(iv.bin_index(p)) == row["bin"]
    edges = np.linspace(0, 1, 11)
    for p in (0.3, 0.7, 0.5, 0.0, 1.0):
        assert iv.bin_index(p) == int(np.clip(np.digitize(p, edges[1:-1]), 0, 9))


def test_the_block_is_the_bins_observed_rate_with_its_interval():
    rel = _rel(**{"0.0-0.1": (1830, 0.03), "0.3-0.4": (180, 0.3111)})
    low = iv.prediction_interval(0.005, rel)
    assert low["available"] and low["n"] == 1830 and low["observed_rate"] == round(55 / 1830, 4)
    assert low["low"] <= low["observed_rate"] <= low["high"]
    # two patients in the same bin get the same block, whatever their own score
    assert iv.prediction_interval(0.09, rel) == low
    mid = iv.prediction_interval(0.33, rel)
    assert (mid["n"], mid["bin"], mid["observed_rate"]) == (180, "0.3-0.4", round(56 / 180, 4))
    assert (round(mid["low"], 2), round(mid["high"], 2)) == (0.25, 0.38)
    assert "observed_in_interval" not in mid and "Wilson" in mid["method"]


def test_a_sparse_bin_joins_its_adjacent_bins_only():
    rel = _rel(**{"0.1-0.2": (40, 0.1), "0.2-0.3": (5, 0.2), "0.3-0.4": (10, 0.3)})
    out = iv.prediction_interval(0.25, rel)
    assert out["bin"] == "0.1-0.4" and out["n"] == 55 and out["observed_rate"] == round((4 + 1 + 3) / 55, 4)
    # far bins are never pooled: a high score with only far-away neighbours gets no block
    far = _rel(**{"0.1-0.2": (40, 0.1), "0.9-1.0": (8, 0.9)})
    out = iv.prediction_interval(0.95, far)
    assert out["available"] is False and out["reason"].startswith("too few similar patients")


def test_no_block_without_calibration_data_or_for_an_uncalibrated_score():
    assert iv.prediction_interval(0.05, None)["available"] is False
    out = iv.prediction_interval(0.05, _rel(**{"0.0-0.1": (300, 0.04)}), calibrated=False)
    assert out["available"] is False and "uncalibrated" in out["reason"]


@pytest.fixture(scope="module")
def trained(tmp_path_factory):
    model_dir = tmp_path_factory.mktemp("models")
    df, info = tr.load_memory(n=1500, seed=7)
    metrics = tr.run(df, info, model_dir, version="interval-v1")
    return metrics, model_dir


def test_predict_returns_the_block_and_leaves_the_model_alone(trained):
    import app.main as m
    metrics, model_dir = trained
    with patch.object(m.settings, "model_dir", str(model_dir)):
        m.MODELS.clear()
        m.load_models()
    try:
        row = {"gender_m": 1, "age": 70, "adherence_rate_90d": 40, "n_diagnoses": 3}
        before = {t: m.MODELS[t]["model"].predict_proba(m._feature_row(row))[0, 1] for t in m.MODELS}
        preds = m._predict_with_shap(row)
        for t, pred in preds.items():
            assert pred["probability"] == round(before[t], 4)   # the score is the model's, unchanged
            out = pred["interval"]
            if pred["calibrated"] and out["available"]:
                lo, hi = (float(x) for x in out["bin"].split("-"))
                assert lo <= pred["probability"] <= hi
                rel = metrics["targets"][t]["test"]["reliability"]
                assert out["n"] == sum(r["n"] for r in rel if lo <= float(r["bin"].split("-")[0]) < hi)
                assert out["n"] >= iv.MIN_BIN_N and out["low"] <= out["observed_rate"] <= out["high"]
            elif pred["calibrated"]:
                assert out["reason"].startswith("too few similar patients")
            else:
                assert out["available"] is False
            assert pred["threshold"] == round(m.MODELS[t]["model"].threshold, 4)
    finally:
        m.MODELS.clear()
