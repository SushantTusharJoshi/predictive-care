"""Candidate artifacts from scripts/retrain_candidates_experiment.py store what live training stores: the bias audit
with its parity rates, the Venn-Abers calibration slice and the CBPE reference. finish_candidate must give exactly
what app.ml.train.train_target gives for the same model, and the API's readers (metrics_view, the fairness note, the
calibrated range) must find those fields in a candidate bundle once it is loaded."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import retrain_candidates_experiment as rc  # noqa: E402

from app.ml import artifacts  # noqa: E402
from app.ml import train as tr  # noqa: E402
from app.ml.fairness_note import fairness_note  # noqa: E402
from app.ml.venn_abers import calibrated_range  # noqa: E402

TARGET = "care_need_90d"


@pytest.fixture(scope="module")
def finished():
    df, _ = tr.load_memory(n=2000, seed=3)
    df[tr.FEATURE_COLS] = df[tr.FEATURE_COLS].astype(float)
    train, cal, test = tr.time_split(df)
    live_model, live_info = tr.train_target(TARGET, train, cal, test)
    fitted = rc.fit_all(train[tr.FEATURE_COLS], train[TARGET].astype(int))
    table = rc.candidate_table(fitted, cal[tr.FEATURE_COLS], cal[TARGET].astype(int), test[tr.FEATURE_COLS],
                               test[TARGET].astype(int))
    picked = rc.select_on_calibration({k: v for k, v in table.items() if k != "stacked"})
    model, info = rc.finish_candidate(fitted[picked], TARGET, train, cal, test, table, "test")
    stacked, stacked_info = rc.finish_candidate(fitted["stacked"], TARGET, train, cal, test, table, "test")
    return live_model, live_info, picked, fitted, model, info, stacked, stacked_info, test, cal


def test_finish_candidate_matches_live_training_for_the_same_model(finished):
    live_model, live_info, picked, _, model, info, *_ = finished
    assert picked == live_info["selected"]          # the live rule picks the same model from the same four
    for key in ("positives", "positive_rate", "calibration", "calibrated", "threshold", "test", "fairness",
                "bias_audit", "feature_importances"):
        assert info[key] == live_info[key], key
    for name in ("logreg", "xgboost"):                # LightGBM refits need not be bit-identical (PR #126)
        assert info["candidates"][name] == live_info["candidates"][name]
    assert set(live_info["candidates"]) < set(info["candidates"])
    assert model.threshold == live_model.threshold
    assert (model.score_quantiles == live_model.score_quantiles).all()


def test_finish_candidate_leaves_the_fitted_model_untouched(finished):
    _, _, picked, fitted, model, *_ = finished
    assert model is not fitted[picked] and fitted[picked].calibrator is None


def test_every_stored_field_is_there_for_the_stacked_candidate(finished):
    *_, stacked, info, test, cal = finished
    audit = info["bias_audit"]
    assert set(audit["dimensions"]) >= {"adherence_archetype", "age_band", "gender", "insurance_type"}
    assert all("parity" in audit["dimensions"][d] for d in ("age_band", "gender", "insurance_type"))
    assert "parity_flags" in audit
    assert info["calibrated"] and len(stacked.venn_abers["scores"]) == len(cal)     # the Venn-Abers slice
    assert 0 <= info["test"]["calibrated_range"]["mean_width"] <= 1
    ref = info["test"]["cbpe_reference"]                 # stored only when calibration lowered test ECE, as in training
    assert (ref is not None) == info["test"]["calibrated_metrics_valid"]
    if ref is not None:
        assert {"estimated_auc", "estimated_f1", "test_auc", "bias"} <= set(ref)
    s = rc.stored_summary(info, test, TARGET)
    assert s["algorithm"] == "stacked" and s["bias_audit"]["parity_gaps"]["age_band"]["selection_rate"] is not None
    assert sum(n for k, n in s["group_positives"].items() if k.startswith("gender: ")) == int(test[TARGET].sum())


def test_a_loaded_candidate_bundle_fills_the_api_fields(finished, tmp_path):
    from app.main import metrics_view
    *_, stacked, info, test, _ = finished
    version = "candidate-test-stacked"
    artifacts.save_bundle(tmp_path, version, {"version": version, "feature_cols": tr.FEATURE_COLS,
                                              "models": {TARGET: {"model": stacked, "explainer": stacked}}},
                          {"version": version, "targets": {TARGET: info}}, make_current=False)
    assert not (tmp_path / artifacts.MANIFEST).exists()       # a candidate never becomes current here
    bundle, metrics, _ = artifacts.load_bundle(tmp_path, version)
    view = metrics_view(metrics)[TARGET]
    assert view["bias_audit"] is not None and view["best_algorithm"] == "stacked"
    row = test.iloc[[0]]
    groups = {"age_band": "65 to 79", "gender": "M", "insurance_type": "private"}
    assert fairness_note(view["bias_audit"], view["auc"], groups)["status"] == "audited"
    m = bundle["models"][TARGET]["model"]
    assert calibrated_range(m.venn_abers, float(m.raw_proba(row[tr.FEATURE_COLS])[0]), m.calibrated)["available"]
    assert metrics["targets"][TARGET]["test"]["cbpe_reference"] == info["test"]["cbpe_reference"]
