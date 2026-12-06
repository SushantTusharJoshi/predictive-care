"""NFR-4.1.3: the stacked meta-learner (PR #142) as a live candidate behind TRAIN_STACKED_CANDIDATE (off by default).

On, fit_candidates adds `stacked` after the four live candidates; selection is unchanged (best ROC-AUC on the
calibration slice, a tie to the simpler candidate), so it is served only when it wins, and then it goes through the
same calibration, threshold, artifact and serving path as any candidate. Off, the four candidates are as before
(tests/test_stacked_model.py::test_live_candidate_set_and_selection_are_unchanged).
"""
import numpy as np
import pandas as pd
import pytest

import app.main as m
from app.config import Settings
from app.ml import artifacts
from app.ml import train as tr
from tests.test_unservable_inputs import restore_served_globals as _restore  # noqa: F401  (fixture)

BASE = ["logreg", "xgboost", "lightgbm", "ensemble"]


@pytest.fixture(scope="module")
def data():
    df, info = tr.load_memory(n=1500, seed=4)
    df[tr.FEATURE_COLS] = df[tr.FEATURE_COLS].astype(float)
    train, cal, test = tr.time_split(df)
    return df, info, train, cal, test


def _settings(monkeypatch, **values):
    import app.config
    monkeypatch.setattr(app.config, "get_settings", lambda: Settings(**values))


def test_off_by_default():
    assert Settings.model_fields["train_stacked_candidate"].default is False


def test_fit_candidates_adds_stacked_last_over_its_own_fits(data):
    _, _, train, _, _ = data
    X, y = train[tr.FEATURE_COLS], train["care_need_90d"].astype(int)
    out = tr.fit_candidates(X, y, stacked=True)
    assert list(out) == [*BASE, "stacked"]
    plain = tr.fit_candidates(X, y)
    assert out["stacked"].stack == tr.fit_stacked(X, y, plain).stack
    # the members are this call's own full-slice fits
    assert out["stacked"].xgb is out["xgboost"].xgb and out["stacked"].lgb is out["lightgbm"].lgb
    assert out["stacked"].logreg is out["logreg"].logreg


def test_a_slice_too_small_for_folds_keeps_the_four(data):
    _, _, train, _, _ = data
    X = train[tr.FEATURE_COLS]
    y = pd.Series(0, index=X.index)
    y.iloc[:1] = 1   # one positive: no two folds can each hold one
    assert list(tr.fit_candidates(X, y, stacked=True)) == BASE


def test_override_weights_reach_the_out_of_fold_fits_and_the_meta_learner(data):
    _, _, train, _, _ = data
    X, y = train[tr.FEATURE_COLS], train["care_need_90d"].astype(int)
    unweighted = tr.fit_candidates(X, y, stacked=True)["stacked"].stack["weights"]
    ones = tr.fit_candidates(X, y, sample_weight=np.ones(len(y)), stacked=True)["stacked"].stack["weights"]
    w = np.where(np.arange(len(y)) % 2 == 0, 1.0, 0.05)
    weighted = tr.fit_candidates(X, y, sample_weight=w, stacked=True)["stacked"].stack["weights"]
    assert ones == pytest.approx(unweighted, abs=1e-4)
    assert weighted != pytest.approx(unweighted, abs=1e-4)


def test_train_target_keeps_the_selection_rule(data):
    _, _, train, cal, test = data
    for target in tr.TARGETS:
        _, info = tr.train_target(target, train, cal, test, stacked=True)
        assert list(info["candidates"]) == [*BASE, "stacked"]
        aucs = {n: (v["calibration"]["roc_auc"] if v["calibration"]["roc_auc"] is not None else -1)
                for n, v in info["candidates"].items()}
        assert info["selected"] == next(n for n in aucs if aucs[n] == max(aucs.values()))
        assert info["selected_by"] == "ROC-AUC on the calibration slice"


def test_a_winning_stacked_model_is_calibrated_saved_and_served(data, monkeypatch, tmp_path, request):
    """The four live candidates replaced by fits on shuffled outcomes, so the stacked one wins on calibration."""
    df, info, *_ = data
    real = tr.fit_candidates

    def noisy(X, y, sample_weight=None, stacked=False):
        monkeypatch.setattr(tr, "fit_candidates", real)   # fit_stacked's own out-of-fold refits stay real
        try:
            out = real(X, y, sample_weight, stacked=stacked)
            noise = real(X, pd.Series(np.random.default_rng(0).permutation(np.asarray(y)), index=X.index))
        finally:
            monkeypatch.setattr(tr, "fit_candidates", noisy)
        return {**noise, **({"stacked": out["stacked"]} if stacked else {})}

    monkeypatch.setattr(tr, "fit_candidates", noisy)
    metrics = tr.run(df, info, tmp_path, version="stacked-v1", stacked=True)
    winners = [t for t in tr.TARGETS if metrics["targets"][t]["selected"] == "stacked"]
    assert winners
    bundle, stored, manifest = artifacts.load_bundle(tmp_path)
    for target in winners:
        model = bundle["models"][target]["model"]
        assert model.algorithm == "stacked" and model.threshold == metrics["targets"][target]["threshold"]["value"]
    request.getfixturevalue("_restore")
    m.apply_bundle(bundle, stored, manifest)
    out = m._predict_with_shap({c: float(df.iloc[0][c]) for c in tr.FEATURE_COLS})
    for target in winners:
        assert 0 <= out[target]["probability"] <= 1 and out[target]["explanation"]["factors"]


def test_main_on_adds_stacked_to_every_target(monkeypatch, tmp_path):
    _settings(monkeypatch, train_stacked_candidate=True)
    metrics = tr.main(["--source", "memory", "--n", "600", "--model-dir", str(tmp_path)])
    assert all(list(metrics["targets"][t]["candidates"]) == [*BASE, "stacked"] for t in tr.TARGETS)


def test_main_off_keeps_four_candidates(monkeypatch, tmp_path):
    _settings(monkeypatch)
    metrics = tr.main(["--source", "memory", "--n", "600", "--model-dir", str(tmp_path)])
    assert all(list(metrics["targets"][t]["candidates"]) == BASE for t in tr.TARGETS)
