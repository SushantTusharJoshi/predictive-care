"""A model that names an input the serving row does not provide is refused, never scored on 0 for that input.

_feature_row fills an absent key with 0, so a bundle that needs an input serving does not compute used to be scored
as if that input were 0 for every patient. apply_bundle now flags such a model at load (UNSERVABLE_INPUTS, a logged
error) and every scoring path refuses it with a logged error. The live bundle (every input served) is unaffected:
its scores through the serving paths are bit-for-bit the model's own scores on the training rows.
"""
import logging
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

import app.main as m
from app.data import database_pg as db
from app.ml import artifacts
from app.ml import train as tr

UNKNOWN = "input_serving_never_computes"


class RecordingModel:
    """Fake model with its own feature_cols; records every call so a refused model is shown never to be scored."""

    def __init__(self, feature_cols):
        self.feature_cols = list(feature_cols)
        self.calls = 0

    def predict_proba(self, X):
        self.calls += 1
        p = np.full(len(X), 0.3)
        return np.column_stack([1 - p, p])


@pytest.fixture()
def restore_served_globals():
    saved = (dict(m.MODELS), list(m.FEATURE_COLS), dict(m.MODEL_INFO), dict(m.METRICS), dict(m.DRIFT_BASELINE),
             dict(m.RELIABILITY), dict(m.CBPE_REFERENCE), dict(m.UNSERVABLE_INPUTS), m.KNN_INDEX,
             db.candidate_inputs_served())
    yield
    for live, before in ((m.MODELS, saved[0]), (m.MODEL_INFO, saved[2]), (m.METRICS, saved[3]),
                         (m.DRIFT_BASELINE, saved[4]), (m.RELIABILITY, saved[5]), (m.CBPE_REFERENCE, saved[6]),
                         (m.UNSERVABLE_INPUTS, saved[7])):
        live.clear()
        live.update(before)
    m.FEATURE_COLS[:] = saved[1]
    m.KNN_INDEX = saved[8]
    db.serve_candidate_inputs(saved[9])


def _apply(models: dict, feature_cols: list[str]):
    m.apply_bundle({"models": models, "feature_cols": feature_cols}, {}, {"version": "v-test", "sha256": "x"})


def _features() -> dict:
    return {c: 1.0 for c in db.served_input_cols()}


def test_served_inputs_cover_the_live_feature_set():
    assert set(tr.FEATURE_COLS) <= set(db.served_input_cols())
    assert UNKNOWN not in db.served_input_cols()


class TestFlaggedAtLoad:
    def test_live_feature_set_is_servable(self):
        bundle = {"feature_cols": tr.FEATURE_COLS, "models": {"er_visit_30d": {"model": RecordingModel(tr.FEATURE_COLS)}}}
        assert m.unservable_inputs(bundle) == {}

    def test_model_naming_an_input_serving_does_not_compute(self):
        cols = [*tr.FEATURE_COLS, UNKNOWN]
        bundle = {"feature_cols": cols, "models": {"er_visit_30d": {"model": RecordingModel(cols)}}}
        assert m.unservable_inputs(bundle) == {"er_visit_30d": [UNKNOWN]}

    def test_bundle_row_naming_an_unserved_input_refuses_models_without_their_own_list(self):
        bundle = {"feature_cols": [*tr.FEATURE_COLS, UNKNOWN], "models": {"care_need_90d": {"model": object()}}}
        assert m.unservable_inputs(bundle) == {"care_need_90d": [UNKNOWN]}

    def test_model_input_left_out_of_the_bundle_row(self):
        # served by the database, but the row _feature_row builds (the bundle's feature_cols) does not carry it
        bundle = {"feature_cols": tr.FEATURE_COLS[:-1],
                  "models": {"er_visit_30d": {"model": RecordingModel(tr.FEATURE_COLS)}}}
        assert m.unservable_inputs(bundle) == {"er_visit_30d": [tr.FEATURE_COLS[-1]]}

    def test_apply_bundle_logs_an_error_and_records_it(self, restore_served_globals, caplog):
        cols = [*tr.FEATURE_COLS, UNKNOWN]
        with caplog.at_level(logging.ERROR, logger="app.main"):
            _apply({"er_visit_30d": {"model": RecordingModel(cols)},
                    "care_need_90d": {"model": RecordingModel(tr.FEATURE_COLS)}}, cols)
        assert m.UNSERVABLE_INPUTS == {"er_visit_30d": [UNKNOWN]}
        assert any("er_visit_30d" in r.getMessage() and UNKNOWN in r.getMessage() and r.levelno == logging.ERROR
                   for r in caplog.records)
        # a later servable bundle clears the flag
        _apply({"er_visit_30d": {"model": RecordingModel(tr.FEATURE_COLS)}}, tr.FEATURE_COLS)
        assert m.UNSERVABLE_INPUTS == {}


class TestRefusedWhenScoring:
    @pytest.fixture()
    def refused(self, restore_served_globals):
        cols = [*tr.FEATURE_COLS, UNKNOWN]
        bad, good = RecordingModel(cols), RecordingModel(tr.FEATURE_COLS)
        # the bundle row carries the unknown input too, so before the fix _feature_row filled it with 0 and scored
        _apply({"er_visit_30d": {"model": bad}, "care_need_90d": {"model": good}}, cols)
        return bad, good

    def test_single_patient_scores_refuse_instead_of_filling_zero(self, refused, caplog):
        bad, good = refused
        with caplog.at_level(logging.ERROR, logger="app.main"):
            scores = m._predict(_features())
            shap = m._predict_with_shap(_features())
        assert "er_visit_30d" not in scores and scores["care_need_90d"] == 0.3
        assert shap["er_visit_30d"] == {"error": m.REFUSED_PREDICTION}
        assert shap["care_need_90d"]["probability"] == 0.3
        assert bad.calls == 0 and good.calls == 2
        assert any("Refused to score er_visit_30d" in r.getMessage() for r in caplog.records)

    def test_population_paths_leave_the_refused_model_out(self, refused):
        bad, good = refused
        assert set(m.scorable_models()) == {"care_need_90d"}
        live = pd.DataFrame({"patient_id": ["p1", "p2"], **{c: [1.0, 2.0] for c in [*tr.FEATURE_COLS, UNKNOWN]}})
        with patch("app.ml.drift.load_live", return_value=live):
            scores = m._population_scores(every_patient=True)
        assert set(scores["p1"]) == {"care_need_90d", "adherence_rate_90d"} and bad.calls == 0

    def test_batch_scorer_fails_when_every_model_is_refused(self, restore_served_globals):
        from app.ml import batch_score

        cols = [*tr.FEATURE_COLS, UNKNOWN]
        _apply({"er_visit_30d": {"model": RecordingModel(cols)}}, cols)
        with patch("app.data.models_scores.fail_run") as fail, \
                patch("app.data.models_scores.get_run", return_value={"status": "failed"}), \
                pytest.raises(batch_score.BatchScoreFailed):
            batch_score.execute("run-1", "v-test")
        assert "inputs the serving row does not provide" in fail.call_args.args[1]


def test_live_bundle_scores_are_bit_identical_through_serving(restore_served_globals, tmp_path):
    """A real bundle trained on a fixed seeded cohort: nothing is refused, and the serving paths give exactly the
    model's own scores on the training rows (single patient and population), with every served input present."""
    df, info = tr.load_memory(n=800, seed=11)
    tr.run(df, info, tmp_path, version="parity-v1")
    m.apply_bundle(*artifacts.load_bundle(tmp_path))
    assert m.UNSERVABLE_INPUTS == {} and m.FEATURE_COLS == tr.FEATURE_COLS
    rows = df[tr.FEATURE_COLS].astype(float)
    expected = {t: e["model"].predict_proba(rows)[:, 1] for t, e in m.MODELS.items()}
    assert len(expected) == len(tr.TARGETS)
    # population path (batch scorer, risk sort, drift): extra served columns in the frame change nothing
    extra = {c: 7.0 for c in db.served_input_cols() if c not in tr.FEATURE_COLS}
    live = df.assign(**extra)
    with patch("app.ml.drift.load_live", return_value=live):
        pop = m._population_scores(every_patient=True)
    for t, exp in expected.items():
        got = np.array([pop[str(pid)][t] for pid in df["patient_id"]])
        assert got.tobytes() == exp.tobytes(), t
    # single patient path: the serving row gives the same bits as the patient's training row scored alone
    for i in range(5):
        feats = {**rows.iloc[i].to_dict(), **extra}
        row = m._feature_row(feats)
        alone = {t: e["model"].predict_proba(rows.iloc[[i]])[:, 1] for t, e in m.MODELS.items()}
        for t, e in m.MODELS.items():
            assert e["model"].predict_proba(row)[:, 1].tobytes() == alone[t].tobytes(), t
        assert m._predict(feats) == {t: round(float(alone[t][0]), 4) for t in alone}
