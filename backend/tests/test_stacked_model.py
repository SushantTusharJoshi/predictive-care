"""NFR-4.1.3 stacked meta-learner, a candidate: weights from out-of-fold log-odds on the training slice, a score that is
the weighted sum of its members' log-odds, SHAP values that add up to it, and a bundle that loads through the verified
artifact path. The live candidate set and selection do not include it."""
import numpy as np
import pandas as pd
import pytest

from app.ml import artifacts
from app.ml import train as tr
from app.ml.risk_model import STACK_MEMBERS, RiskModel


@pytest.fixture(scope="module")
def fitted():
    df, _ = tr.load_memory(2000)
    df[tr.FEATURE_COLS] = df[tr.FEATURE_COLS].astype(float)
    train, cal, test = tr.time_split(df)
    X, y = train[tr.FEATURE_COLS], train["care_need_90d"].astype(int)
    candidates = tr.fit_candidates(X, y)
    return candidates, tr.fit_stacked(X, y, candidates), train, cal, test


def test_live_candidate_set_and_selection_are_unchanged(fitted):
    candidates, *_ = fitted
    assert list(candidates) == ["logreg", "xgboost", "lightgbm", "ensemble"]
    df, _ = tr.load_memory(1500)
    _, info = tr.train_target("care_need_90d", *tr.time_split(df.assign(**{c: df[c].astype(float)
                                                                            for c in tr.FEATURE_COLS})))
    assert list(info["candidates"]) == ["logreg", "xgboost", "lightgbm", "ensemble"]
    assert info["selected"] != "stacked"


def test_score_is_the_weighted_sum_of_member_log_odds(fitted):
    candidates, stacked, _, _, test = fitted
    X = test[tr.FEATURE_COLS]
    w = stacked.stack["weights"]
    expected = stacked.stack["intercept"] + sum(w[n] * candidates[n].margin(X) for n in STACK_MEMBERS)
    np.testing.assert_allclose(stacked.margin(X), expected, rtol=1e-9, atol=1e-9)
    assert set(w) == set(STACK_MEMBERS)
    assert stacked.stack["fitted_on"] == "5-fold out-of-fold log-odds on the training slice"


def test_weights_come_from_out_of_fold_log_odds_on_the_training_slice(fitted):
    candidates, stacked, train, _, _ = fitted
    X, y = train[tr.FEATURE_COLS], train["care_need_90d"].astype(int)
    again = tr.fit_stacked(X, y, candidates)
    assert again.stack == stacked.stack                     # seeded folds: the same weights every time
    # in-sample log-odds would give different weights: the meta-learner did not see the members' own fit rows
    from sklearn.linear_model import LogisticRegression
    in_sample = np.column_stack([candidates[n].margin(X) for n in STACK_MEMBERS])
    naive = LogisticRegression(max_iter=1000).fit(in_sample, y).coef_[0]
    assert not np.allclose(naive, [stacked.stack["weights"][n] for n in STACK_MEMBERS], atol=1e-3)


def test_shap_values_add_up_to_the_stacked_score(fitted):
    _, stacked, _, _, test = fitted
    X = test[tr.FEATURE_COLS]
    gap = stacked.shap_values(X).sum(axis=1) - stacked.margin(X)
    assert np.ptp(gap) < 1e-4                               # the same base value for every row


def test_calibration_and_threshold_work_as_for_any_candidate(fitted):
    _, stacked, _, cal, test = fitted
    info = tr.fit_calibration(stacked, cal[tr.FEATURE_COLS], cal["care_need_90d"])
    assert info["status"] == "applied" and stacked.calibrated
    p = stacked.predict_proba(test[tr.FEATURE_COLS])[:, 1]
    assert ((p >= 0) & (p <= 1)).all()


def test_bundle_loads_through_the_verified_path_without_becoming_current(fitted, tmp_path):
    _, stacked, _, _, test = fitted
    bundle = {"version": "candidate-stacked", "models": {"care_need_90d": {"model": stacked, "explainer": stacked}},
              "feature_cols": tr.FEATURE_COLS}
    artifacts.save_bundle(tmp_path, "candidate-stacked", bundle, {"targets": {}}, make_current=False)
    assert not (tmp_path / artifacts.MANIFEST).exists()
    loaded, _, _ = artifacts.load_bundle(tmp_path, "candidate-stacked")
    m = loaded["models"]["care_need_90d"]["model"]
    np.testing.assert_allclose(m.margin(test[tr.FEATURE_COLS]), stacked.margin(test[tr.FEATURE_COLS]))


def test_a_model_pickled_before_stacking_existed_still_scores():
    df, _ = tr.load_memory(600)
    X = df[tr.FEATURE_COLS].astype(float)
    m = tr.fit_candidates(X, df["er_visit_30d"])["logreg"]
    old = RiskModel.__new__(RiskModel)
    old.__dict__.update({k: v for k, v in m.__dict__.items() if k != "stack"})
    np.testing.assert_allclose(old.margin(X), m.margin(X))
    assert isinstance(old.shap_values(pd.DataFrame(X)), np.ndarray)
