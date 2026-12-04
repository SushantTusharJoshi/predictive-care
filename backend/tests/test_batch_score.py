"""NFR-4.4.2: the nightly batch scores every live patient for every loaded target through the risk sort's own
scoring path (app.main._population_scores), stores the scores with the model version, records the run and fails
loudly. The storage itself is checked on Postgres in tests/test_batch_score_pg.py."""
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pandas as pd
import pytest

import app.main as m
from app.ml import batch_score
from tests.conftest import auth_header
from tests.test_list_risk import AgeModel

TOKEN = "ops-test-token-0123456789"
A, B, C = (f"00000000-0000-0000-0000-00000000000{x}" for x in "abc")
LIVE = pd.DataFrame({"patient_id": [A, B, C], "age": [30, 80, 55], "adherence_rate_90d": [0.5, 0.6, 0.7]})
WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "batch-score.yml"


class FakeStore:
    """app.data.models_scores' job functions, in memory."""

    def __init__(self):
        self.runs, self.stored = {}, None

    def start_run(self, trigger, model_version):
        rid = f"run-{len(self.runs) + 1}"
        self.runs[rid] = {"run_id": rid, "trigger": trigger, "status": "running", "model_version": model_version}
        return rid

    def store_scores(self, run_id, model_version, scored_at, scores, calibrated):
        self.stored = {"model_version": model_version, "scores": scores, "calibrated": calibrated}
        self.runs[run_id].update(status="succeeded", patients=len(scores),
                                 rows=sum(len(s) for s in scores.values()))
        return self.runs[run_id]["rows"]

    def fail_run(self, run_id, error):
        self.runs[run_id].update(status="failed", error=error)

    def get_run(self, run_id):
        return dict(self.runs[run_id])


@pytest.fixture()
def world(monkeypatch):
    saved_models, saved_cols, saved_info = dict(m.MODELS), list(m.FEATURE_COLS), dict(m.MODEL_INFO)
    m.MODELS.clear()
    m.MODELS.update({"er_visit_30d": {"model": AgeModel()}, "care_need_90d": {"model": AgeModel(calibrator=None)}})
    m.FEATURE_COLS[:] = ["age", "adherence_rate_90d"]
    m.MODEL_INFO["version"] = "v1"
    store = FakeStore()
    from app.data import models_scores
    for name in ("start_run", "store_scores", "fail_run", "get_run"):
        monkeypatch.setattr(models_scores, name, getattr(store, name))
    load_live = patch("app.ml.drift.load_live", return_value=LIVE).start()
    m._BATCH_SCORE["thread"] = None
    yield type("World", (), {"store": store, "load_live": load_live})
    _wait_for_the_run()
    m._BATCH_SCORE["thread"] = None
    patch.stopall()
    m.MODELS.clear()
    m.MODELS.update(saved_models)
    m.FEATURE_COLS[:] = saved_cols
    m.MODEL_INFO.update(saved_info)


def test_scores_every_patient_for_every_target_with_the_sort_path(world):
    run = batch_score.run("cli")
    assert run["status"] == "succeeded" and run["patients"] == 3 and run["rows"] == 6
    # every patient: the risk sort's path without its DRIFT_MAX_PATIENTS cap
    assert world.load_live.call_args.kwargs == {"limit": None}
    stored = world.store.stored
    assert stored["model_version"] == "v1"
    assert stored["scores"] == {A: {"care_need_90d": 0.3, "er_visit_30d": 0.3},
                                B: {"care_need_90d": 0.8, "er_visit_30d": 0.8},
                                C: {"care_need_90d": 0.55, "er_visit_30d": 0.55}}
    # the same numbers the list's risk sort computes (one scoring implementation)
    assert stored["scores"] == {p: {t: v for t, v in s.items() if t in m.MODELS}
                                for p, s in m._population_scores().items()}
    assert stored["calibrated"] == {"er_visit_30d": True, "care_need_90d": False}


def test_the_list_sort_keeps_its_sample_cap(world):
    m._population_scores()
    assert world.load_live.call_args.kwargs == {"limit": m.settings.drift_max_patients}


@pytest.mark.parametrize("setup, reason", [
    (lambda: m.MODELS.clear(), "models not loaded"),
    (lambda: patch("app.ml.drift.load_live", return_value=LIVE.iloc[0:0]).start(), "no live patients to score"),
    (lambda: patch("app.ml.drift.load_live", side_effect=ConnectionError("db down")).start(), "ConnectionError"),
])
def test_a_failed_run_is_recorded_and_raises(world, setup, reason):
    setup()
    with pytest.raises(batch_score.BatchScoreFailed) as err:
        batch_score.run("cli")
    assert err.value.run["status"] == "failed" and err.value.run["error"] == reason
    assert world.store.stored is None   # nothing stored: the previous scores stay


def test_a_model_swap_during_the_run_fails_it(world):
    real = m._population_scores

    def swap(**kw):
        out = real(**kw)
        m.MODEL_INFO["version"] = "v2"   # a verified retrain hot-swapped while the run scored
        return out

    with patch.object(m, "_population_scores", side_effect=swap), pytest.raises(batch_score.BatchScoreFailed) as err:
        batch_score.run("ops")
    assert err.value.run["error"] == "the model changed during the run" and world.store.stored is None


@pytest.mark.parametrize("outcome, code", [("succeeded", 0), ("failed", 1)])
def test_cli_exit_code(monkeypatch, capsys, outcome, code):
    from app.data import models_scores

    def fake_run(trigger):
        row = {"run_id": "r1", "trigger": trigger, "status": outcome}
        if outcome == "failed":
            raise batch_score.BatchScoreFailed(row)
        return row

    monkeypatch.setattr(models_scores, "ensure_tables", lambda engine: None)
    monkeypatch.setattr("app.data.database_pg.get_sync_engine", lambda: None)
    monkeypatch.setattr(m, "load_models", lambda: None)
    monkeypatch.setattr(batch_score, "run", fake_run)
    assert batch_score.main([]) == code
    assert f'"status": "{outcome}"' in capsys.readouterr().out


def _wait_for_the_run():
    thread = m._BATCH_SCORE["thread"]
    if thread is not None:
        thread.join(timeout=30)
        assert not thread.is_alive()


def test_a_run_that_cannot_be_recorded_fails_loudly(world, monkeypatch):
    from app.data import models_scores
    monkeypatch.setattr(models_scores, "start_run", lambda *a: (_ for _ in ()).throw(ConnectionError("db down")))
    with pytest.raises(batch_score.BatchScoreFailed) as err:
        batch_score.run("cli")
    assert err.value.run["status"] == "failed" and err.value.run["run_id"] is None
    assert err.value.run["error"] == "the run could not be recorded (ConnectionError)"


def test_a_stored_run_stays_succeeded_when_its_row_cannot_be_read(world, monkeypatch):
    from app.data import models_scores
    monkeypatch.setattr(models_scores, "get_run", lambda rid: (_ for _ in ()).throw(ConnectionError("db down")))
    run = batch_score.run("cli")
    assert run["status"] == "succeeded" and run["rows"] == 6 and world.store.stored is not None


class TestOpsRoute:
    def test_needs_the_ops_token(self, client, world):
        with patch.object(m.settings, "ops_token", TOKEN):
            assert client.post("/ops/scores/run").status_code == 401
            assert client.post("/ops/scores/run", headers=auth_header("wrong")).status_code == 401
            assert client.get("/ops/scores/run/run-1").status_code == 401
        assert world.store.runs == {}

    def test_starts_in_the_background_and_reports_the_outcome(self, client, world, monkeypatch):
        from app.data import models_scores
        monkeypatch.setattr(models_scores, "get_run", lambda rid: world.store.runs.get(rid))
        with patch.object(m.settings, "ops_token", TOKEN), patch.object(m, "log_audit", new_callable=AsyncMock) as au:
            resp = client.post("/ops/scores/run", headers=auth_header(TOKEN))
            _wait_for_the_run()
            assert resp.status_code == 202
            assert resp.json() == {"run_id": "run-1", "trigger": "ops", "status": "running", "model_version": "v1"}
            [call] = [c for c in au.await_args_list if c.args[2] == "batch_score"]
            assert call.kwargs["details"] == {"run_id": "run-1", "status": "running", "model_version": "v1"}
            assert world.store.runs["run-1"]["status"] == "succeeded" and world.store.runs["run-1"]["rows"] == 6

    def test_the_status_route(self, client, world, monkeypatch):
        from app.data import models_scores
        rid = "00000000-0000-0000-0000-0000000000aa"
        monkeypatch.setattr(models_scores, "get_run", lambda r: {"run_id": r, "status": "failed"} if r == rid else None)
        with patch.object(m.settings, "ops_token", TOKEN):
            assert client.get(f"/ops/scores/run/{rid}", headers=auth_header(TOKEN)).json()["status"] == "failed"
            assert client.get("/ops/scores/run/00000000-0000-0000-0000-0000000000bb",
                              headers=auth_header(TOKEN)).status_code == 404
            assert client.get("/ops/scores/run/not-a-uuid", headers=auth_header(TOKEN)).status_code == 404

    def test_a_failed_run_is_recorded_failed(self, client, world):
        world.load_live.side_effect = ConnectionError("db down")
        with patch.object(m.settings, "ops_token", TOKEN), patch.object(m, "log_audit", new_callable=AsyncMock):
            assert client.post("/ops/scores/run", headers=auth_header(TOKEN)).status_code == 202
            _wait_for_the_run()
        assert world.store.runs["run-1"]["status"] == "failed" and world.store.runs["run-1"]["error"] == "ConnectionError"

    def test_a_run_that_cannot_be_recorded_is_500(self, client, world, monkeypatch):
        from app.data import models_scores
        monkeypatch.setattr(models_scores, "start_run", lambda *a: (_ for _ in ()).throw(ConnectionError("db down")))
        with patch.object(m.settings, "ops_token", TOKEN), patch.object(m, "log_audit", new_callable=AsyncMock) as au:
            resp = client.post("/ops/scores/run", headers=auth_header(TOKEN))
        assert resp.status_code == 500 and resp.json()["status"] == "failed" and resp.json()["run_id"] is None
        assert [c for c in au.await_args_list if c.args[2] == "batch_score"]

    def test_without_models_it_refuses(self, client, world):
        m.MODELS.clear()
        with patch.object(m.settings, "ops_token", TOKEN):
            assert client.post("/ops/scores/run", headers=auth_header(TOKEN)).status_code == 503
        assert world.store.runs == {}

    def test_one_run_at_a_time(self, client, world):
        import threading
        release = threading.Event()
        running = threading.Thread(target=release.wait, daemon=True)
        running.start()
        m._BATCH_SCORE["thread"] = running
        try:
            with patch.object(m.settings, "ops_token", TOKEN):
                assert client.post("/ops/scores/run", headers=auth_header(TOKEN)).status_code == 409
        finally:
            release.set()
            running.join(timeout=5)
            m._BATCH_SCORE["thread"] = None
        assert world.store.runs == {}


def test_the_nightly_workflow_calls_the_route_and_fails_on_error():
    text = WORKFLOW.read_text()
    assert "schedule:" in text and "workflow_dispatch:" in text
    assert "secrets.OPS_TOKEN" in text and "vars.API_BASE" in text
    assert '"${API_BASE%/}/ops/scores/run"' in text and "-X POST" in text
    assert '"${API_BASE%/}/ops/scores/run/$RUN_ID"' in text   # polls the run it started
    assert "--fail-with-body" in text
    assert 'test "$STATUS" = "succeeded"' in text              # a failed (or unfinished) run fails the job
    assert "pull_request" not in text and "secrets.OPS_TOKEN }}" in text
