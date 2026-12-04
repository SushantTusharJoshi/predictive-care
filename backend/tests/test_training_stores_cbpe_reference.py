"""What #131 and #132 need, stored at training time: the CBPE reference (the estimate on the test slice's own
calibrated scores, the realized values and the estimate's bias) next to the Venn-Abers calibration slice. Reporting
only: the model, its calibration, threshold, selection and the live CBPE check are unchanged."""
import numpy as np
import pytest
from sklearn.metrics import f1_score, roc_auc_score

from app.ml import drift
from app.ml import train as tr


def test_the_reference_is_the_estimate_on_the_given_scores_and_its_bias():
    rng = np.random.default_rng(3)
    p = rng.uniform(size=5000)
    y = (rng.uniform(size=5000) < p).astype(int)
    ref = drift.cbpe_reference(p, 0.5, y)
    assert ref["estimated_auc"] == drift.expected_auc(p) and ref["estimated_f1"] == drift.expected_f1(p, 0.5)
    assert ref["test_auc"] == round(roc_auc_score(y, p), 4)
    assert ref["test_f1"] == round(f1_score(y, (p >= 0.5).astype(int)), 4)
    assert ref["bias"]["auc"] == pytest.approx(ref["estimated_auc"] - ref["test_auc"], abs=1e-4)
    assert abs(ref["bias"]["auc"]) < 0.02 and ref["n"] == 5000 and ref["threshold"] == 0.5


def test_one_class_gives_no_realized_auc():
    ref = drift.cbpe_reference(np.array([0.2, 0.4, 0.6]), 0.5, np.array([0, 0, 0]))
    assert ref["test_auc"] is None and ref["bias"]["auc"] is None and ref["test_f1"] == 0.0


@pytest.fixture(scope="module")
def trained(tmp_path_factory):
    df, info = tr.load_memory(n=1500, seed=7)
    return tr.run(df, info, tmp_path_factory.mktemp("models"), version="cbpe-reference-v1")


def test_training_stores_the_reference_only_for_trusted_calibrated_scores(trained):
    seen = 0
    for info in trained["targets"].values():
        ref, test = info["test"]["cbpe_reference"], info["test"]
        if info.get("calibrated") and test["calibrated_metrics_valid"]:
            seen += 1
            # the same scores, threshold and outcomes as the test report
            assert ref["threshold"] == test["threshold"] and ref["test_f1"] == test["f1"]
            assert ref["test_auc"] == test["roc_auc"] and ref["n"] == trained["split"]["test"]["n"]
            assert 0 <= ref["estimated_auc"] <= 1
        else:
            assert ref is None
    assert seen   # the check above is not empty

