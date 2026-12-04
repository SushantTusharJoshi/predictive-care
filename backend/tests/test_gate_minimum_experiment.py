"""scripts/gate_minimum_experiment.py: the four rules it compares, and what it stores per candidate (group
positives for the 30-positive minimum, the bias audit's parity gaps, and on a calibrated copy the Venn-Abers slice
and the CBPE reference), without touching the model the gate scores."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import gate_minimum_experiment as gm  # noqa: E402

from app.ml import retrain  # noqa: E402
from app.ml import train as tr  # noqa: E402


def test_the_four_rules():
    assert gm.RULES["pair (today)"] == {"rule": "pair"}
    assert gm.RULES["soft"] == {"rule": "max_gap_interval", "point_cap": 1.0, "min_positives": 1}
    assert gm.RULES["soft + cap"]["point_cap"] == retrain.BIAS_POINT_CAP == 0.03
    assert gm.RULES["soft + cap + minimum"]["min_positives"] == retrain.BIAS_MIN_POSITIVES == 30


@pytest.fixture(scope="module")
def fitted():
    df, _ = tr.load_memory(n=2000, seed=11)
    df[tr.FEATURE_COLS] = df[tr.FEATURE_COLS].astype(float)
    train, cal, test = tr.time_split(df)
    target = "care_need_90d"
    model = tr.fit_candidates(train[tr.FEATURE_COLS], train[target].astype(int))["logreg"]
    return model, train, cal, test, target


def test_stored_extras_keep_the_scored_model_as_fitted(fitted):
    model, train, cal, test, target = fitted
    stored, cal_model = gm.stored_extras(model, train, cal, test, target)
    assert model.calibrator is None and getattr(model, "venn_abers", None) is None   # the gate's model is untouched
    assert cal_model is not model and cal_model.calibrated and len(cal_model.venn_abers["scores"]) == len(cal)
    cc = stored["calibrated_copy"]
    assert 0 <= cc["calibrated_range"]["mean_width"] <= 1
    # the CBPE reference only for scores training would trust (calibration lowered test ECE), as in train_target
    assert (cc["cbpe_reference"]["n"] == len(test)) if cc["calibrated_metrics_valid"] else cc["cbpe_reference"] is None
    # positives per group add up to the target's test positives in every dimension
    by_dim = {}
    for key, n in stored["group_positives"].items():
        by_dim.setdefault(key.split(": ")[0], 0)
        by_dim[key.split(": ")[0]] += n
    assert by_dim and set(by_dim.values()) == {int(test[target].sum())}
    assert set(stored["parity_gaps"]) and all(set(v) == set(tr.PARITY_RATES) for v in stored["parity_gaps"].values())
