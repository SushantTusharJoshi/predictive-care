"""FR-3.1.3: a 95% interval per calibrated prediction, from the model's stored test-slice reliability table."""
from unittest.mock import patch

import pytest

from app.ml import intervals as iv
from app.ml import train as tr

REL = [{"bin": "0.0-0.1", "n": 250, "mean_predicted": 0.04, "observed_rate": 0.044},
       {"bin": "0.1-0.2", "n": 30, "mean_predicted": 0.14, "observed_rate": 0.4}]


def test_wilson_matches_the_textbook_values():
    lo, hi = iv.wilson(0.5, 100)
    assert (round(lo, 4), round(hi, 4)) == (0.4038, 0.5962)
    lo, hi = iv.wilson(0.0, 50)
    assert lo == 0.0 and round(hi, 4) == 0.0713


def test_bin_labels_match_the_reliability_table():
    assert iv.bin_label(0.0) == "0.0-0.1" and iv.bin_label(0.0999) == "0.0-0.1"
    assert iv.bin_label(0.1) == "0.1-0.2" and iv.bin_label(1.0) == "0.9-1.0"
    # the same labels app.ml.train.reliability writes
    rows, _ = tr.reliability([0, 1, 0, 1], [0.05, 0.15, 0.55, 0.95])
    assert [r["bin"] for r in rows] == ["0.0-0.1", "0.1-0.2", "0.5-0.6", "0.9-1.0"]


def test_interval_contains_the_prediction_and_narrows_with_more_patients():
    small = iv.prediction_interval(0.15, REL)
    big = iv.prediction_interval(0.05, REL)
    for out, p in ((small, 0.15), (big, 0.05)):
        assert out["available"] and out["level"] == 0.95 and out["low"] <= p <= out["high"]
    assert (small["bin"], small["bin_n"], big["bin_n"]) == ("0.1-0.2", 30, 250)
    assert small["high"] - small["low"] > big["high"] - big["low"]
    assert small["observed_in_interval"] is False and big["observed_in_interval"] is True
    assert "Wilson" in big["method"]


def test_a_sparse_bin_is_widened_by_its_neighbours():
    # nobody scored 0.5-0.6 on the test slice: the window grows down to the 0.1-0.2 bin (30 patients)
    out = iv.prediction_interval(0.55, REL)
    assert out["available"] and out["bin"] == "0.1-0.6" and out["bin_n"] == 30
    assert out["low"] <= 0.55 <= out["high"]
    sparse = [{"bin": "0.0-0.1", "n": 5, "observed_rate": 0.0}, {"bin": "0.1-0.2", "n": 40, "observed_rate": 0.1}]
    out = iv.prediction_interval(0.05, sparse)
    assert out["bin"] == "0.0-0.2" and out["bin_n"] == 45
    assert out["bin_observed_rate"] == round(4 / 45, 4)


def test_no_interval_without_calibration_data_or_for_an_uncalibrated_score():
    assert iv.prediction_interval(0.5, [{"bin": "0.0-0.1", "n": 10, "observed_rate": 0.1}])["available"] is False
    assert iv.prediction_interval(0.05, None)["available"] is False
    out = iv.prediction_interval(0.05, REL, calibrated=False)
    assert out["available"] is False and "uncalibrated" in out["reason"]


@pytest.fixture(scope="module")
def trained(tmp_path_factory):
    model_dir = tmp_path_factory.mktemp("models")
    df, info = tr.load_memory(n=1500, seed=7)
    metrics = tr.run(df, info, model_dir, version="interval-v1")
    return metrics, model_dir


def test_predict_returns_the_interval_and_leaves_the_model_alone(trained):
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
            if pred["calibrated"]:
                assert out["available"], (t, out, pred["probability"])
                assert out["low"] <= pred["probability"] <= out["high"]
                lo, hi = (float(x) for x in out["bin"].split("-"))
                rel = metrics["targets"][t]["test"]["reliability"]
                assert out["bin_n"] == sum(r["n"] for r in rel if lo <= float(r["bin"].split("-")[0]) < hi)
                assert out["bin_n"] >= iv.MIN_BIN_N
            else:
                assert out["available"] is False
            assert pred["threshold"] == round(m.MODELS[t]["model"].threshold, 4)
    finally:
        m.MODELS.clear()
