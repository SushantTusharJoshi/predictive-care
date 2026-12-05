"""All 33 inputs are servable: the 17 live ones plus the history, missed-appointment and trend candidates.

Serving computes the 16 candidate inputs with training's own queries and builders (app.ml.train.CANDIDATE_INPUT_SQL,
candidate_inputs): for one patient in database_pg.candidate_inputs_for, for the population (nightly batch scorer,
drift check) in drift.load_live / load_labelled through train.with_candidate_inputs. Both add them whenever a served
model reads one (the live model does not, so its requests and batch runs are unchanged).
"""
import asyncio
import uuid
from contextlib import asynccontextmanager
from datetime import date, timedelta
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pandas as pd
import pytest

import app.data.database_pg as db
import app.main as m
from app.ml import train as tr
from tests.test_trend_features import IDX, PATIENTS, _rows
from tests.test_unservable_inputs import RecordingModel
from tests.test_unservable_inputs import restore_served_globals as _restore  # noqa: F401  (fixture)

APPT_COLS = ["patient_id", "appointment_date", "status"]


def _appointments():
    return pd.DataFrame([("p1", str(IDX - timedelta(days=10)), "missed"), ("p1", str(IDX - timedelta(days=95)), "missed"),
                         ("p2", str(IDX - timedelta(days=3)), "attended"), ("p2", str(IDX - timedelta(days=1)), "missed")],
                        columns=APPT_COLS)


def _frames():
    enc, dx, labs, vit = _rows()
    return {"encounters": enc, "diagnoses": dx, "appointments": _appointments(), "labs": labs, "vitals": vit}


class TestServingInputList:
    def test_thirty_three_inputs_in_a_fixed_order(self):
        assert tr.SERVING_INPUT_COLS == (tr.FEATURE_COLS + tr.HISTORY_FEATURE_COLS + tr.APPOINTMENT_FEATURE_COLS
                                         + tr.TREND_FEATURE_COLS)
        assert len(tr.SERVING_INPUT_COLS) == 33 and len(tr.CANDIDATE_INPUT_COLS) == 16
        assert db.served_input_cols() == tr.SERVING_INPUT_COLS
        assert not set(tr.SERVING_INPUT_COLS) & tr.LEAKY_FEATURES

    def test_live_model_inputs_are_unchanged(self):
        assert len(tr.FEATURE_COLS) == 17 and not set(tr.CANDIDATE_INPUT_COLS) & set(tr.FEATURE_COLS)


class TestSharedBuilders:
    def test_candidate_inputs_are_the_training_builders(self):
        f = _frames()
        got = tr.candidate_inputs(PATIENTS, index_date=IDX, **f)
        expected = pd.concat([tr.history_features(PATIENTS, f["encounters"], f["diagnoses"], IDX),
                              tr.appointment_features(PATIENTS, f["appointments"], IDX),
                              tr.trend_features(PATIENTS, f["encounters"], f["diagnoses"], f["labs"], f["vitals"], IDX)],
                             axis=1).astype(float)
        assert list(got.columns) == tr.CANDIDATE_INPUT_COLS
        pd.testing.assert_frame_equal(got, expected[tr.CANDIDATE_INPUT_COLS])
        assert got.loc["p1", "missed_appts_90d"] == 1 and got.loc["p2", "missed_appts_90d"] == 1

    def test_queries_are_trainings_own(self):
        assert tr.CANDIDATE_INPUT_SQL["encounters"][0] == tr._TREND_ENCOUNTERS_SQL
        assert tr.CANDIDATE_INPUT_SQL["diagnoses"][0] == tr._HISTORY_DIAGNOSES_SQL
        assert tr.CANDIDATE_INPUT_SQL["appointments"] == (tr._APPOINTMENTS_SQL, {"days": tr.MISSED_APPT_DAYS})
        assert tr.CANDIDATE_INPUT_SQL["labs"][0] == tr._TREND_LABS_SQL
        assert tr.CANDIDATE_INPUT_SQL["vitals"][0] == tr._TREND_VITALS_SQL
        # one encounter read reaches back far enough for both the 365-day history and the 730-day surgery cap
        assert tr.CANDIDATE_INPUT_SQL["encounters"][1]["days"] >= max(tr.HISTORY_DAYS, tr.SURGERY_CAP_DAYS)

    def test_one_encounter_read_gives_the_same_history_as_trainings_365_day_read(self):
        f = _frames()
        enc_365 = f["encounters"][pd.to_datetime(f["encounters"]["encounter_date"])
                                  >= pd.Timestamp(IDX) - pd.Timedelta(days=tr.HISTORY_DAYS)]
        pd.testing.assert_frame_equal(tr.history_features(PATIENTS, f["encounters"], f["diagnoses"], IDX),
                                      tr.history_features(PATIENTS, enc_365, f["diagnoses"], IDX))


class TestOnePatientSql:
    def test_patient_filter_keeps_the_query_conditions_whole(self):
        sql = db.one_patient_sql(tr._HISTORY_DIAGNOSES_SQL)
        # without the parentheses `AND` would bind to the onset condition only and read every patient's NULL onsets
        assert "WHERE patient_id = CAST(:pid AS uuid) AND (onset_date IS NULL OR onset_date < CAST(:idx AS date))" \
            in sql

    @pytest.mark.parametrize("name", sorted(tr.CANDIDATE_INPUT_SQL))
    def test_every_candidate_query_keeps_its_before_the_index_date_condition(self, name):
        sql = db.one_patient_sql(tr.CANDIDATE_INPUT_SQL[name][0])
        assert sql.count("WHERE") == 1 and "< CAST(:idx AS date)" in sql and ":pid" in sql

    def test_a_query_of_another_shape_is_refused(self):
        with pytest.raises(RuntimeError):
            db.one_patient_sql("SELECT 1")


class FakeSession:
    """Answers the candidate queries from in-memory frames, filtered as the SQL would (one patient)."""

    def __init__(self, frames, has_appointments=True):
        self.frames, self.has_appointments, self.calls = frames, has_appointments, []

    async def execute(self, stmt, params=None):
        sql = str(stmt)
        self.calls.append((sql, params))
        res = MagicMock()
        if "to_regclass" in sql:
            res.scalar.return_value = "appointment_history" if self.has_appointments else None
            return res
        name = next(n for n, (q, _) in tr.CANDIDATE_INPUT_SQL.items() if db.one_patient_sql(q) == sql)
        f = self.frames[name]
        f = f[f["patient_id"] == params["pid"]]
        res.fetchall.return_value = list(f.itertuples(index=False, name=None))
        res.keys.return_value = list(f.columns)
        return res


class TestCandidateInputsForOnePatient:
    def test_same_values_as_the_training_builders(self):
        session = FakeSession(_frames())
        got = asyncio.run(db.candidate_inputs_for(session, "p1", IDX))
        expected = tr.candidate_inputs(PATIENTS, index_date=IDX, **_frames()).loc["p1"].to_dict()
        assert list(got) == tr.CANDIDATE_INPUT_COLS and got == expected
        for _sql, params in session.calls[1:]:
            assert params["pid"] == "p1" and params["idx"] == IDX
        assert len(session.calls) == 1 + len(tr.CANDIDATE_INPUT_SQL)

    def test_no_appointment_table_gives_zero_without_querying_it(self):
        session = FakeSession(_frames(), has_appointments=False)
        got = asyncio.run(db.candidate_inputs_for(session, "p1", IDX))
        assert got["missed_appts_90d"] == 0.0
        assert all("appointment_history" not in sql or "to_regclass" in sql for sql, _ in session.calls)

    def test_patient_without_rows_gets_trainings_defaults(self):
        empty = {n: f.iloc[0:0] for n, f in _frames().items()}
        got = asyncio.run(db.candidate_inputs_for(FakeSession(empty), "p9", IDX))
        assert got["days_since_surgery"] == tr.SURGERY_CAP_DAYS and got["sbp_30d"] == 120 and got["hr_90d"] == 75
        assert got["prior_er_12m"] == 0 and got["missed_appts_90d"] == 0


def _status_session(frames):
    """get_patient_feature_status's three queries, then the candidate queries."""
    latest = IDX - timedelta(days=1)
    row = {c: 0 for c in tr.FEATURE_COLS if c != "adherence_trend"}
    row.update(age=60, n_adherence_window=50, n_encounters_before=3, n_vitals_before=2)
    candidates = FakeSession(frames)

    async def execute(stmt, params=None):
        sql = str(stmt)
        res = MagicMock()
        if sql == db._DATA_AS_OF_SQL:
            res.scalar.return_value = latest
        elif sql == db._OWN_LATEST_SQL:
            res.scalar.return_value = None
        elif sql == db.serving_features_sql():
            res.mappings.return_value.first.return_value = row
        else:
            return await candidates.execute(stmt, params)
        return res

    session = MagicMock()
    session.execute = AsyncMock(side_effect=execute)

    @asynccontextmanager
    async def fake_session():
        yield session

    return fake_session, session


class TestFeatureStatus:
    def test_candidates_added_on_request(self, monkeypatch):
        pid = str(uuid.uuid4())
        frames = {n: f.assign(patient_id=f["patient_id"].replace("p1", pid)) for n, f in _frames().items()}
        fake_session, _ = _status_session(frames)
        monkeypatch.setattr(db, "get_session", fake_session)
        feats, reason = asyncio.run(db.get_patient_feature_status(pid, candidates=True))
        assert reason is None and set(feats) >= set(tr.SERVING_INPUT_COLS)
        expected = tr.candidate_inputs([pid], index_date=IDX, **frames).iloc[0]   # index = day after latest
        assert {c: feats[c] for c in tr.CANDIDATE_INPUT_COLS} == expected.to_dict()

    def test_default_follows_the_served_bundle(self, monkeypatch):
        fake_session, session = _status_session({n: f.iloc[0:0] for n, f in _frames().items()})
        monkeypatch.setattr(db, "get_session", fake_session)
        monkeypatch.setattr(db, "_SERVE_CANDIDATE_INPUTS", False)
        feats = asyncio.run(db.get_patient_features(str(uuid.uuid4())))
        assert not set(tr.CANDIDATE_INPUT_COLS) & set(feats) and session.execute.await_count == 3
        monkeypatch.setattr(db, "_SERVE_CANDIDATE_INPUTS", True)
        feats = asyncio.run(db.get_patient_features(str(uuid.uuid4())))
        assert set(tr.CANDIDATE_INPUT_COLS) <= set(feats)


@pytest.mark.usefixtures("_restore")
class TestBundleSwitch:
    def test_a_model_reading_candidate_inputs_is_servable_and_turns_them_on(self, monkeypatch):
        monkeypatch.setattr(db, "_SERVE_CANDIDATE_INPUTS", False)
        cols = tr.SERVING_INPUT_COLS
        m.apply_bundle({"models": {"er_visit_30d": {"model": RecordingModel(cols)}}, "feature_cols": cols}, {},
                       {"version": "v33", "sha256": "x"})
        assert m.UNSERVABLE_INPUTS == {} and db._SERVE_CANDIDATE_INPUTS is True
        feats = {c: 1.0 for c in cols}
        assert m._predict(feats) == {"er_visit_30d": 0.3}
        assert list(m._feature_row(feats).columns) == cols

    def test_the_live_feature_set_leaves_them_off(self, monkeypatch):
        monkeypatch.setattr(db, "_SERVE_CANDIDATE_INPUTS", True)
        m.apply_bundle({"models": {"er_visit_30d": {"model": RecordingModel(tr.FEATURE_COLS)}},
                        "feature_cols": tr.FEATURE_COLS}, {}, {"version": "v17", "sha256": "x"})
        assert db._SERVE_CANDIDATE_INPUTS is False


class TestPopulation:
    def test_with_candidate_inputs_keeps_rows_and_columns(self, monkeypatch):
        df = pd.DataFrame({"patient_id": ["p2", "p1", "p3"], "age": [50.0, 60.0, 70.0]}, index=[5, 6, 7])
        f = _frames()
        monkeypatch.setattr(tr, "load_history", lambda ids, idx, engine=None:
                            tr.history_features(ids, f["encounters"], f["diagnoses"], idx))
        monkeypatch.setattr(tr, "load_appointments", lambda ids, idx, engine=None:
                            tr.appointment_features(ids, f["appointments"], idx))
        monkeypatch.setattr(tr, "load_trends", lambda ids, idx, engine=None:
                            tr.trend_features(ids, f["encounters"], f["diagnoses"], f["labs"], f["vitals"], idx))
        out = tr.with_candidate_inputs(df, IDX)
        assert list(out.index) == [5, 6, 7] and list(out["patient_id"]) == ["p2", "p1", "p3"]
        assert list(out["age"]) == [50.0, 60.0, 70.0]
        expected = tr.candidate_inputs(["p2", "p1", "p3"], index_date=IDX, **f)
        np.testing.assert_array_equal(out[tr.CANDIDATE_INPUT_COLS].to_numpy(), expected.to_numpy())

    def test_empty_population(self):
        out = tr.with_candidate_inputs(pd.DataFrame({"patient_id": [], "age": []}), date(2026, 1, 1))
        assert out.empty and set(tr.CANDIDATE_INPUT_COLS) <= set(out.columns)


@pytest.mark.usefixtures("_restore")
class TestNeverZeroFilled:
    def test_a_missing_candidate_input_is_refused_not_filled(self):
        cols = tr.SERVING_INPUT_COLS
        model = RecordingModel(cols)
        m.apply_bundle({"models": {"er_visit_30d": {"model": model, "explainer": None}}, "feature_cols": cols}, {},
                       {"version": "v33", "sha256": "x"})
        live_only = {c: 1.0 for c in tr.FEATURE_COLS}       # a row built without the candidate inputs
        with pytest.raises(m.MissingInputError, match="prior_er_12m"):
            m._feature_row(live_only)
        assert m._predict(live_only) == {}
        assert m._predict_with_shap(live_only)["er_visit_30d"] == {"error": "Prediction unavailable"}
        assert model.calls == 0

    def test_list_rows_without_them_get_no_score(self, monkeypatch):
        cols = tr.SERVING_INPUT_COLS
        m.apply_bundle({"models": {"er_visit_30d": {"model": RecordingModel(cols)}}, "feature_cols": cols}, {},
                       {"version": "v33", "sha256": "x"})
        monkeypatch.setattr(m, "get_patient_features", AsyncMock(return_value={c: 1.0 for c in tr.FEATURE_COLS}))
        patients = [{"patient_id": "p1"}]
        asyncio.run(m._attach_list_risk(patients))
        assert patients[0]["risk_scores"] is None

    def test_the_switch_turns_on_before_the_swap_and_off_after_it(self, monkeypatch):
        seen = []
        monkeypatch.setattr(m, "serve_candidate_inputs", lambda on: seen.append((on, dict(m.MODELS))))
        old, new = RecordingModel(tr.FEATURE_COLS), RecordingModel(tr.SERVING_INPUT_COLS)
        m.MODELS.clear()
        m.MODELS["er_visit_30d"] = {"model": old}
        m.apply_bundle({"models": {"er_visit_30d": {"model": new}}, "feature_cols": tr.SERVING_INPUT_COLS}, {},
                       {"version": "v33", "sha256": "x"})
        assert seen[0][0] is True and seen[0][1]["er_visit_30d"]["model"] is old   # on while the old model serves
        seen.clear()
        m.apply_bundle({"models": {"er_visit_30d": {"model": old}}, "feature_cols": tr.FEATURE_COLS}, {},
                       {"version": "v17", "sha256": "x"})
        assert [on for on, _ in seen] == [False] and seen[0][1]["er_visit_30d"]["model"] is old   # off after


class TestPopulationSwitch:
    @pytest.fixture()
    def loads(self, monkeypatch):
        calls = []
        frame = pd.DataFrame({"patient_id": ["p1"], **{c: [1.0] for c in tr.FEATURE_COLS}})
        monkeypatch.setattr(tr, "load_postgres", lambda engine=None, as_of=None, limit=None:
                            (frame.copy(), {"index_date": str(as_of - timedelta(days=90))}))
        monkeypatch.setattr(tr, "with_candidate_inputs", lambda df, idx, engine=None: calls.append(str(idx)) or df)
        engine = MagicMock()
        engine.connect.return_value.__enter__.return_value.execute.return_value.scalar.return_value = IDX
        return calls, engine

    def test_load_live_follows_the_switch(self, loads, monkeypatch):
        from app.ml import drift

        calls, engine = loads
        monkeypatch.setattr(db, "_SERVE_CANDIDATE_INPUTS", False)
        drift.load_live(engine)
        assert calls == []
        monkeypatch.setattr(db, "_SERVE_CANDIDATE_INPUTS", True)
        drift.load_live(engine)
        assert calls == [str(IDX + timedelta(days=1))]          # the serving anchor: the day after the latest
        drift.load_live(engine, candidates=False)
        assert len(calls) == 1

    def test_load_labelled_follows_the_switch(self, loads, monkeypatch):
        from app.ml import drift

        calls, engine = loads
        model_as_of = IDX - timedelta(days=60)                 # every label window has closed by IDX
        monkeypatch.setattr(db, "_SERVE_CANDIDATE_INPUTS", True)
        drift.load_labelled(model_as_of, engine)
        assert calls == [str(model_as_of)]                      # the model's data end
        monkeypatch.setattr(db, "_SERVE_CANDIDATE_INPUTS", False)
        drift.load_labelled(model_as_of, engine)
        assert len(calls) == 1


@pytest.mark.usefixtures("_restore")
class TestSwapAndRetrain:
    def test_a_refused_target_stays_refused_through_a_re_apply(self, monkeypatch):
        """apply_bundle never empties the refusal list mid-swap: a request between two steps still sees the flag."""
        from tests.test_unservable_inputs import UNKNOWN

        states = []

        class Recording(dict):
            def _note(self):
                states.append("er_visit_30d" in self)

            def clear(self):
                super().clear()
                self._note()

            def update(self, *a, **k):
                super().update(*a, **k)
                self._note()

            def __delitem__(self, key):
                super().__delitem__(key)
                self._note()

        cols = [*tr.FEATURE_COLS, UNKNOWN]
        flagged = Recording({"er_visit_30d": [UNKNOWN]})
        monkeypatch.setattr(m, "UNSERVABLE_INPUTS", flagged)
        m.MODELS.clear()
        m.MODELS["er_visit_30d"] = {"model": RecordingModel(cols)}
        m.apply_bundle({"models": {"er_visit_30d": {"model": RecordingModel(cols)}}, "feature_cols": cols}, {},
                       {"version": "again", "sha256": "x"})
        assert states and all(states) and m.UNSERVABLE_INPUTS == {"er_visit_30d": [UNKNOWN]}

    def test_retrain_reads_the_population_without_candidate_inputs(self, monkeypatch, tmp_path):
        """train.main's drift reference and override features read FEATURE_COLS only, whatever the served bundle."""
        from app.ml import drift, feedback

        df, info = tr.load_memory(n=600, seed=3)
        calls = []
        monkeypatch.setattr(tr, "load_postgres", lambda as_of=None, limit=None: (df.copy(), info))
        monkeypatch.setattr(drift, "load_live", lambda **k: calls.append(k) or df.copy())
        monkeypatch.setattr(feedback, "load_overrides",
                            lambda: pd.DataFrame([{c: None for c in feedback.COLUMNS}], columns=feedback.COLUMNS))
        monkeypatch.setattr(feedback, "model_agreement", lambda *a, **k: {})
        monkeypatch.setattr(db, "_SERVE_CANDIDATE_INPUTS", True)
        tr.main(["--source", "postgres", "--no-knn", "--model-dir", str(tmp_path)])
        assert len(calls) == 2 and all(k.get("candidates") is False for k in calls)
