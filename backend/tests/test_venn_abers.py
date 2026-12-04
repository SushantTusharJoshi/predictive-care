"""FR-3.1.3 and FR-3.3.1: the calibrated range (p0, p1) per prediction, by inductive Venn-Abers on the calibration
slice. Validity on a synthetic case, the safe null block, and /predict on a freshly trained model."""
from unittest.mock import patch

import numpy as np
import pytest

from app.ml import train as tr
from app.ml import venn_abers as va


def _draw(rng, n):
    s = rng.uniform(size=n)
    y = (rng.uniform(size=n) < 1 / (1 + np.exp(-(6 * s - 4)))).astype(int)
    return s, y


def test_one_of_p0_p1_is_calibrated_on_a_synthetic_case():
    """Validity (Vovk and Petej 2014): the probability for the outcome that happens, p1 when it is 1 and p0 when
    it is 0, is calibrated. Checked over 2,000 seeded draws of 100 calibration patients and one new patient: the
    outcome rate matches that probability overall and in both halves of its range."""
    rng = np.random.default_rng(1)
    p_true_label, outcome = [], []
    for _ in range(2000):
        s, y = _draw(rng, 101)
        p0, p1 = va.p0_p1(va.fit(s[:100], y[:100]), s[100])
        assert 0.0 <= p0 <= p1 <= 1.0
        p_true_label.append(p1 if y[100] else p0)
        outcome.append(y[100])
    p, y = np.array(p_true_label), np.array(outcome)
    low = p < 0.5
    # the overall check alone would also pass plain isotonic or swapped p0 and p1; the per-half checks catch those
    assert abs(y.mean() - p.mean()) < 0.02
    assert abs(y[low].mean() - p[low].mean()) < 0.03 and abs(y[~low].mean() - p[~low].mean()) < 0.03


def test_the_range_narrows_with_a_larger_calibration_slice():
    rng = np.random.default_rng(2)
    queries = rng.uniform(size=200)
    widths = []
    for n in (100, 2000):
        s, y = _draw(rng, n)
        widths.append(va.mean_width(va.fit(s, y), queries))
    assert widths[1] < widths[0]


def test_the_block_is_null_with_a_reason_without_a_stored_calibrator():
    for store in (None, {}, {"scores": np.array([]), "labels": np.array([])}):
        out = va.calibrated_range(store, 0.3)
        assert out["available"] is False and out["p0"] is None and out["p1"] is None
        assert out["reason"] == va.NOT_STORED
    out = va.calibrated_range(va.fit([0.1, 0.9], [0, 1]), 0.3, calibrated=False)
    assert out["available"] is False and out["p0"] is None and "uncalibrated" in out["reason"]


def test_fit_refuses_mismatched_inputs():
    with pytest.raises(ValueError):
        va.fit([0.1, 0.2], [1])


@pytest.fixture(scope="module")
def trained(tmp_path_factory):
    model_dir = tmp_path_factory.mktemp("models")
    df, info = tr.load_memory(n=1500, seed=7)
    metrics = tr.run(df, info, model_dir, version="venn-abers-v1")
    return metrics, model_dir


def test_training_stores_the_calibration_slice_and_reports_the_width(trained):
    metrics, _ = trained
    assert any(info.get("calibrated") for info in metrics["targets"].values())   # the check below is not empty
    for info in metrics["targets"].values():
        cr = info["test"].get("calibrated_range")
        if info.get("calibrated"):
            assert cr["n"] > 0 and 0.0 <= cr["mean_width"] <= 1.0
        else:
            assert cr is None


def test_predict_returns_p0_p1_next_to_the_interval_and_leaves_the_model_alone(trained):
    import app.main as m
    _, model_dir = trained
    with patch.object(m.settings, "model_dir", str(model_dir)):
        m.MODELS.clear()
        m.load_models()
    try:
        row = {"gender_m": 1, "age": 70, "adherence_rate_90d": 40, "n_diagnoses": 3}
        before = {t: m.MODELS[t]["model"].predict_proba(m._feature_row(row))[0, 1] for t in m.MODELS}
        preds = m._predict_with_shap(row)
        assert any(pred["calibrated"] for pred in preds.values())
        for t, pred in preds.items():
            assert pred["probability"] == round(before[t], 4)
            assert "interval" in pred
            out = pred["calibrated_range"]
            if pred["calibrated"]:
                assert out["available"] is True and 0.0 <= out["p0"] <= out["p1"] <= 1.0
                assert out["n_calibration"] == len(m.MODELS[t]["model"].venn_abers["scores"])
            else:
                assert out["available"] is False and out["p0"] is None
        # a model pickled before the range was stored: the block is null with the reason, the score unchanged
        t = next(iter(m.MODELS))
        del m.MODELS[t]["model"].venn_abers
        pred = m._predict_with_shap(row)[t]
        assert pred["probability"] == round(before[t], 4)
        if pred["calibrated"]:
            assert pred["calibrated_range"] == {"available": False, "p0": None, "p1": None, "reason": va.NOT_STORED}
    finally:
        m.MODELS.clear()


def test_the_width_reads_at_most_the_sample_size_and_a_tie_is_a_tie():
    s = np.linspace(0, 1, 50)
    store = va.fit(s, (s > 0.5).astype(int))
    assert va.mean_width(store, np.linspace(0, 1, 5000), max_n=100) == va.mean_width(
        store, np.linspace(0, 1, 5000)[np.linspace(0, 4999, 100).round().astype(int)], max_n=100)
    # a query equal to a stored (rounded) score up to float noise gives the same pair as the stored value itself
    assert va.p0_p1(store, float(store["scores"][10]) + 1e-9) == va.p0_p1(store, float(store["scores"][10]))


def test_a_failing_range_leaves_the_prediction_intact(monkeypatch):
    import app.main as m

    class Broken:
        venn_abers = {"scores": np.array([0.1]), "labels": np.array([1])}

        def raw_proba(self, row):
            raise RuntimeError("boom")

    out = m._calibrated_range(Broken(), None, True)
    assert out["available"] is False and out["p0"] is None and "could not be computed" in out["reason"]
