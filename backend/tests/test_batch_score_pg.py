"""NFR-4.4.2 storage on a real Postgres (PC_TEST_DATABASE_URL, see tests/conftest.py): init_db creates the two score
tables, a run stores the latest score per patient and target with its model version and run, every run's time and
outcome stays in score_runs, and a failed run leaves the previous scores in place."""
import uuid
from unittest.mock import patch

import pandas as pd
import pytest
from sqlalchemy import text

import app.main as m
from app.data import models_scores as store
from app.ml import batch_score
from tests.test_list_risk import AgeModel

pytestmark = pytest.mark.postgres
P1, P2 = (str(uuid.UUID(int=i)) for i in (1, 2))


@pytest.fixture()
def models():
    saved_models, saved_cols, saved_info = dict(m.MODELS), list(m.FEATURE_COLS), dict(m.MODEL_INFO)
    m.MODELS.clear()
    m.MODELS.update({"er_visit_30d": {"model": AgeModel()}, "care_need_90d": {"model": AgeModel(calibrator=None)}})
    m.FEATURE_COLS[:] = ["age"]
    m.MODEL_INFO["version"] = "v1"
    yield
    m.MODELS.clear()
    m.MODELS.update(saved_models)
    m.FEATURE_COLS[:] = saved_cols
    m.MODEL_INFO.update(saved_info)


def _seed(pg_db):
    with pg_db.sync.begin() as conn:
        for pid in (P1, P2):
            conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name) VALUES (:p, 'F', 'L')"),
                         {"p": pid})


def _live(ages):
    return pd.DataFrame({"patient_id": list(ages), "age": list(ages.values())})


def _scores(pg_db):
    with pg_db.sync.connect() as conn:
        rows = conn.execute(text("SELECT patient_id, target, score, calibrated, model_version, run_id "
                                 "FROM patient_scores ORDER BY patient_id, target")).all()
    return [(str(r[0]), r[1], round(r[2], 4), r[3], r[4], str(r[5])) for r in rows]


def test_runs_store_the_latest_score_per_patient_and_target(pg_db, models):
    _seed(pg_db)
    with patch("app.ml.drift.load_live", return_value=_live({P1: 30, P2: 80})):
        first = batch_score.run("cli")
    assert first["status"] == "succeeded" and first["patients"] == 2 and first["rows"] == 4
    assert first["seconds"] is not None and first["finished_at"] >= first["started_at"]
    r1 = first["run_id"]
    assert _scores(pg_db) == [(P1, "care_need_90d", 0.3, False, "v1", r1), (P1, "er_visit_30d", 0.3, True, "v1", r1),
                              (P2, "care_need_90d", 0.8, False, "v1", r1), (P2, "er_visit_30d", 0.8, True, "v1", r1)]

    m.MODEL_INFO["version"] = "v2"
    with patch("app.ml.drift.load_live", return_value=_live({P1: 40, P2: 90})):
        second = batch_score.run("ops")
    r2 = second["run_id"]
    assert _scores(pg_db) == [(P1, "care_need_90d", 0.4, False, "v2", r2), (P1, "er_visit_30d", 0.4, True, "v2", r2),
                              (P2, "care_need_90d", 0.9, False, "v2", r2), (P2, "er_visit_30d", 0.9, True, "v2", r2)]
    with pg_db.sync.connect() as conn:
        runs = conn.execute(text("SELECT trigger, status, model_version, rows FROM score_runs ORDER BY started_at")).all()
    assert [tuple(r) for r in runs] == [("cli", "succeeded", "v1", 4), ("ops", "succeeded", "v2", 4)]


def test_a_failed_run_keeps_the_previous_scores(pg_db, models):
    _seed(pg_db)
    with patch("app.ml.drift.load_live", return_value=_live({P1: 30, P2: 80})):
        good = batch_score.run("cli")
    before = _scores(pg_db)
    # a patient id that is not in patients: the write fails inside the transaction
    stranger = str(uuid.UUID(int=99))
    with patch("app.ml.drift.load_live", return_value=_live({P1: 50, stranger: 60})):
        with pytest.raises(batch_score.BatchScoreFailed) as err:
            batch_score.run("cli")
    assert err.value.run["status"] == "failed" and err.value.run["error"] == "IntegrityError"
    assert err.value.run["finished_at"] and err.value.run["rows"] is None
    assert _scores(pg_db) == before and before[0][5] == good["run_id"]


def test_reads_for_the_list(pg_db, models):
    _seed(pg_db)
    with patch("app.ml.drift.load_live", return_value=_live({P1: 75})):
        batch_score.run("cli")
    got = pg_db.run(store.stored_scores_for([P1, P2, "not-a-uuid"]))
    assert set(got) == {P1}
    assert got[P1]["er_visit_30d"]["score"] == 0.75 and got[P1]["er_visit_30d"]["calibrated"] is True
    assert got[P1]["care_need_90d"]["model_version"] == "v1" and got[P1]["care_need_90d"]["scored_at"] is not None
    assert pg_db.run(store.stored_scores_for([])) == {}


def test_init_db_twice_keeps_the_scores(pg_db, models):
    _seed(pg_db)
    with patch("app.ml.drift.load_live", return_value=_live({P1: 30})):
        batch_score.run("cli")
    pg_db.init_db()
    store.ensure_tables(pg_db.sync)
    assert len(_scores(pg_db)) == 2
