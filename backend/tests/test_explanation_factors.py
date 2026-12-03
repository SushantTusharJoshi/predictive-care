"""FR-3.4.4: the top 5 factors in plain language with a percent contribution, on every scored target."""
from unittest.mock import patch

import pytest

from app.ml import explain
from app.ml import train as tr
from app.services import visibility as vis


class TestTopFactors:
    def test_top_five_largest_first_with_shares_adding_to_100(self):
        feats = ["age", "bmi", "avg_hr", "smoker", "n_diagnoses", "avg_sbp", "n_active_meds"]
        shap = [0.10, -0.40, 0.25, 0.05, -0.15, 0.30, 0.01]
        out = explain.top_factors(feats, shap, {"AGE": 70, "bmi": 31.0})
        f = out["factors"]
        assert [x["feature"] for x in f] == ["bmi", "avg_sbp", "avg_hr", "n_diagnoses", "age"]
        assert sum(x["contribution_pct"] for x in f) == 100
        # 0.40 of the top-5 total 1.20 is 33.3%
        assert f[0]["contribution_pct"] == 33
        assert [x["direction"] for x in f] == ["lowers", "raises", "raises", "lowers", "raises"]
        assert f[0]["label"] == "Body mass index (BMI)" and f[0]["value"] == 31.0
        assert f[4]["value"] == 70   # values are matched case-insensitively
        assert out["basis"] == explain.CONTRIBUTION_BASIS
        assert out["top5_share_of_all_pct"] == round(1.20 / 1.26 * 100, 1)

    def test_shares_round_to_exactly_100(self):
        out = explain.top_factors(["a", "b", "c"], [1.0, 1.0, 1.0], {})
        assert [x["contribution_pct"] for x in out["factors"]] == [34, 33, 33]

    def test_all_zero_shap_gives_zero_shares(self):
        out = explain.top_factors(["age", "bmi"], [0.0, 0.0], {})
        assert [x["contribution_pct"] for x in out["factors"]] == [0, 0]
        assert out["top5_share_of_all_pct"] == 0.0
        assert {x["direction"] for x in out["factors"]} == {"none"}

    def test_every_live_feature_has_a_plain_label(self):
        assert set(tr.FEATURE_COLS) <= set(explain.FEATURE_LABELS)
        for f in tr.FEATURE_COLS:
            label = explain.feature_label(f)
            assert "_" not in label and label[0].isupper()


@pytest.fixture(scope="module")
def model():
    df, _ = tr.load_memory(n=600, seed=3)
    train, cal, test = tr.time_split(df)
    m, _ = tr.train_target("care_need_90d", train, cal, test)
    return m, test


def test_predict_returns_the_explanation_matching_the_shap_ranking(model):
    import app.main as m
    mdl, test = model
    with patch.dict(m.MODELS, {"care_need_90d": {"model": mdl, "explainer": mdl}}, clear=True), \
            patch.object(m, "FEATURE_COLS", tr.FEATURE_COLS):
        for _, row in test.head(10).iterrows():
            pred = m._predict_with_shap(row[tr.FEATURE_COLS].to_dict())["care_need_90d"]
            factors = pred["explanation"]["factors"]
            assert len(factors) == 5
            assert [x["feature"] for x in factors] == [x["feature"] for x in pred["top_features"][:5]]
            assert sum(x["contribution_pct"] for x in factors) == 100
            assert all(x["label"] == explain.FEATURE_LABELS[x["feature"]] for x in factors)
            assert 0 < pred["explanation"]["top5_share_of_all_pct"] <= 100


def test_deidentified_admin_gets_no_explanation():
    preds = {"er_visit_30d": {"probability": 0.2, "top_features": [{"feature": "avg_sbp"}],
                              "explanation": {"factors": [{"feature": "avg_sbp", "value": 150}]}}}
    assert vis.redact_predictions(preds, "admin") == {"er_visit_30d": {"probability": 0.2}}
    assert vis.redact_predictions(preds, "physician") == preds
