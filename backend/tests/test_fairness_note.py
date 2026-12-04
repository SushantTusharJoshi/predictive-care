"""Research seed: the risk card's fairness note (app/ml/fairness_note.py, `fairness_note` on each prediction).

A patient's group with a stable AUC more than 0.05 below the target's overall test AUC in the model version's bias
audit gets "This model is less accurate for <group> (AUC x vs y overall). Weigh this prediction with care."; a model
with no bias audit says "Not audited for this model version". Same role rules as the rest of the prediction."""
from unittest.mock import patch

import pytest

from app.ml import fairness_note as fn
from app.ml import train as tr
from app.services import visibility as vis


def _g(group, auc, stable=True):
    return {"group": group, "n": 300, "positives": 60, "roc_auc": auc, "auc_stable": stable}


AUDIT = {"dimensions": {
    "age_band": {"groups": [_g("under 45", 0.74), _g("65 to 79", 0.62), _g("80 and over", 0.40, stable=False)]},
    "gender": {"groups": [_g("M", 0.70), _g("not M (female or not recorded)", 0.69)]},
    "race": {"groups": [_g("black", 0.63), _g("white", 0.71)]},
}}


class TestGroups:
    def test_groups_use_the_audit_labels(self):
        feats = {"age": 70, "gender_M": 1, "insurance_medicaid": 0, "insurance_medicare": 1, "insurance_private": 0,
                 "insurance_uninsured": 0}
        assert fn.patient_groups(feats, {"race": "black", "ethnicity": ""}) == {
            "age_band": "65 to 79", "gender": "M", "insurance_type": "medicare", "race": "black",
            "ethnicity": "not recorded"}

    def test_without_a_record_there_is_no_race_or_ethnicity(self):
        assert set(fn.patient_groups({"age": 30, "gender_m": 0})) == {"age_band", "gender"}


class TestNote:
    def test_a_group_more_than_005_below_overall_gets_the_note(self):
        out = fn.fairness_note(AUDIT, 0.70, {"age_band": "65 to 79", "gender": "M"})
        assert out["status"] == "audited" and len(out["below"]) == 1
        assert out["below"][0]["text"] == ("This model is less accurate for age band 65 to 79 (AUC 0.62 vs 0.70 "
                                           "overall). Weigh this prediction with care.")

    def test_gender_reads_in_words(self):
        audit = {"dimensions": {"gender": {"groups": [_g("not M (female or not recorded)", 0.60)]}}}
        assert fn.fairness_note(audit, 0.70, {"gender": "not M (female or not recorded)"})["below"][0]["text"] == (
            "This model is less accurate for patients not recorded as male (AUC 0.60 vs 0.70 overall). Weigh this "
            "prediction with care.")

    def test_race_counts_as_a_group(self):
        out = fn.fairness_note(AUDIT, 0.70, {"race": "black"})
        assert [b["dimension"] for b in out["below"]] == ["race"]

    def test_exactly_005_below_or_better_gives_no_note(self):
        out = fn.fairness_note(AUDIT, 0.67, {"age_band": "65 to 79", "gender": "M"})   # 0.67 - 0.62 = 0.05
        assert out == {"status": "audited", "below": []}

    def test_an_unstable_group_gives_no_note(self):
        assert fn.fairness_note(AUDIT, 0.70, {"age_band": "80 and over"})["below"] == []

    def test_no_bias_audit_says_not_audited(self):
        for audit in (None, {}, {"dimensions": {}}):
            assert fn.fairness_note(audit, 0.70, {"age_band": "65 to 79"}) == {
                "status": "not_audited", "text": "Not audited for this model version", "below": []}


@pytest.fixture(scope="module")
def model_dir(tmp_path_factory):
    d = tmp_path_factory.mktemp("models")
    df, info = tr.load_memory(n=900, seed=11)
    tr.run(df, info, d, version="fairness-note-v1")
    return d


class TestOnThePrediction:
    def test_every_prediction_carries_the_note_and_the_score_is_unchanged(self, model_dir):
        import app.main as m
        # load_models sets every served global; all of them go back afterwards, or later tests see this model
        saved = [(g, g.copy()) for g in (m.MODELS, m.MODEL_INFO, m.METRICS, m.DRIFT_BASELINE, m.RELIABILITY)]
        saved_cols, saved_knn = list(m.FEATURE_COLS), m.KNN_INDEX
        with patch.object(m.settings, "model_dir", str(model_dir)):
            m.MODELS.clear()
            m.load_models()
        try:
            row = {"gender_m": 1, "age": 70, "adherence_rate_90d": 40, "n_diagnoses": 3}
            before = {t: m.MODELS[t]["model"].predict_proba(m._feature_row(row))[0, 1] for t in m.MODELS}
            preds = m._predict_with_shap(row, {"race": "white"})
            for t, pred in preds.items():
                assert pred["probability"] == round(before[t], 4)
                assert pred["fairness_note"]["status"] == "audited"   # the fresh model has a bias audit
            # a model version whose metrics have no bias audit
            t = next(iter(m.METRICS))
            with patch.dict(m.METRICS, {t: {k: v for k, v in m.METRICS[t].items() if k != "bias_audit"}}):
                assert m._predict_with_shap(row)[t]["fairness_note"]["text"] == "Not audited for this model version"
            # a broken audit leaves the prediction intact
            for broken in ("fairness_note", "patient_groups"):
                with patch.object(m, broken, side_effect=ValueError):
                    pred = m._predict_with_shap(row)[t]
                    assert pred["fairness_note"] is None and pred["probability"] == round(before[t], 4)
        finally:
            for live, before in saved:
                live.clear()
                live.update(before)
            m.FEATURE_COLS[:] = saved_cols
            m.KNN_INDEX = saved_knn


class TestRoles:
    PRED = {"care_need_90d": {"probability": 0.3, "top_features": [{"feature": "age", "value": 70}],
                              "explanation": {"factors": []},
                              "fairness_note": {"status": "not_audited", "text": fn.NOT_AUDITED, "below": []}}}

    def test_the_admin_keeps_the_note_and_loses_the_shap_detail(self):
        out = vis.redact_predictions(self.PRED, "admin")["care_need_90d"]
        assert out["fairness_note"]["text"] == fn.NOT_AUDITED
        assert "top_features" not in out and "explanation" not in out

    def test_roles_without_predictions_never_see_it(self):
        for role in ("coordinator", "pharmacist", "patient"):
            assert "predictions" not in vis.redact_record({"predictions": self.PRED, "mrn": "1"}, role)
