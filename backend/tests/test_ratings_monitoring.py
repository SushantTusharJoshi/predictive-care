"""FR-3.4.3: clinician ratings (correct / partially correct / incorrect) in the monitoring report, with counts and
rates per target and model version. Reporting only: no flag, issue or retrain comes from them."""
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.ml import ratings
from tests.conftest import auth_header, login

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "monitor.yml"


def row(target, version, rating):
    return {"prediction_type": target, "model_version": version, "feedback_rating": rating}


class TestSummary:
    def test_counts_and_rates_per_target_and_version(self):
        rows = [row("er_visit_30d", "v2", "correct"), row("er_visit_30d", "v2", "correct"),
                row("er_visit_30d", "v2", "incorrect"), row("er_visit_30d", "v2", "partially_correct"),
                row("er_visit_30d", "v1", "incorrect"), row("care_need_90d", "v2", "partially_correct")]
        out = ratings.summarize(rows)
        assert out["total"] == 6 and out["skipped"] == 0
        assert list(out["targets"]) == ["care_need_90d", "er_visit_30d"]
        assert out["targets"]["er_visit_30d"]["v2"] == {
            "correct": 2, "partially_correct": 1, "incorrect": 1, "total": 4,
            "correct_rate": 0.5, "partially_correct_rate": 0.25, "incorrect_rate": 0.25}
        assert out["targets"]["er_visit_30d"]["v1"]["incorrect_rate"] == 1.0
        assert out["targets"]["care_need_90d"]["v2"]["partially_correct"] == 1

    def test_rows_without_a_version_count_as_unknown(self):
        out = ratings.summarize([row("er_visit_30d", None, "correct"), row("er_visit_30d", "", "incorrect")])
        assert out["targets"]["er_visit_30d"]["unknown"]["total"] == 2

    def test_bad_rows_are_skipped_and_counted(self):
        out = ratings.summarize([row("er_visit_30d", "v1", "maybe"), row(None, "v1", "correct"),
                                 row("er_visit_30d", "v1", "correct")])
        assert out["total"] == 1 and out["skipped"] == 2

    def test_no_ratings(self):
        assert ratings.summarize([]) == {"total": 0, "skipped": 0, "targets": {}}


class TestRatingStoresTheModelVersion:
    def test_feedback_route_passes_the_served_version(self, client):
        import app.main as m
        token = login(client, "physician").json()["token"]
        with patch.dict(m.MODEL_INFO, {"version": "20261204T000000Z-abc"}), \
                patch("app.main.log_hitl_action", new=AsyncMock()) as hitl, \
                patch("app.main.log_audit", new=AsyncMock()):
            r = client.post("/patients/00000000-0000-0000-0000-000000000001/feedback", headers=auth_header(token),
                            json={"prediction_type": "er_visit_30d", "rating": "incorrect", "reason": "x"})
        assert r.status_code == 200
        assert hitl.await_args.kwargs["model_version"] == "20261204T000000Z-abc"
        assert hitl.await_args.kwargs["feedback_rating"] == "incorrect"


class TestDriftReport:
    def test_ratings_section_in_the_report(self):
        import app.main as m
        rows = [row("er_visit_30d", "v1", "correct"), row("er_visit_30d", "v1", "incorrect")]
        with patch.object(ratings, "load_ratings", return_value=rows):
            out = m._ratings_section()
        assert out["status"] == "ok" and out["total"] == 2
        assert out["targets"]["er_visit_30d"]["v1"]["correct_rate"] == 0.5

    def test_a_load_failure_never_fails_the_report(self):
        import app.main as m
        with patch.object(ratings, "load_ratings", side_effect=ConnectionError("down")):
            out = m._ratings_section()
        assert out["status"] == "unknown" and "ConnectionError" in out["reason"]


# ━━━ monitor.yml writes the ratings table to the job summary ━━━

def _summary(tmp_path, report: dict) -> str:
    text = WORKFLOW.read_text()
    body = text.split("python3 - <<'PY'\n", 1)[1].split("          PY\n", 1)[0]
    script = "\n".join(line[10:] if line.startswith("          ") else line for line in body.split("\n"))
    (tmp_path / "drift.json").write_text(json.dumps(report))
    env = {**os.environ, "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"), "GITHUB_OUTPUT": str(tmp_path / "out"),
           "GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": "o/r", "GITHUB_RUN_ID": "1"}
    subprocess.run([sys.executable, "-c", script], cwd=tmp_path, env=env, check=True)
    return (tmp_path / "summary.md").read_text()


BASE = {"status": "ok", "flags": [], "alert": False, "model_version": "v1", "n_live": 1, "features": {},
        "scores": {}, "auc_check": {"status": "not_enough_labels"}, "overrides": {}, "storage": None}


@pytest.mark.parametrize("section, expected", [
    ({"status": "ok", **ratings.summarize([row("er_visit_30d", "v1", "correct"), row("er_visit_30d", "v1",
                                                                                     "incorrect")])},
     "| er_visit_30d | v1 | 1 | 0 | 1 | 2 | 50.0% | 0.0% | 50.0% |"),
    ({"status": "ok", "total": 0, "skipped": 0, "targets": {}}, "Clinician ratings: none yet."),
    ({"status": "unknown", "reason": "ratings could not be loaded (ConnectionError)"},
     "Clinician ratings: not available (ratings could not be loaded (ConnectionError))."),
])
def test_monitor_summary_shows_the_ratings(tmp_path, section, expected):
    summary = _summary(tmp_path, {**BASE, "ratings": section})
    assert expected in summary
    out = (tmp_path / "out").read_text()
    assert "alert=false" in out   # ratings never raise the alert


def test_monitor_summary_without_a_ratings_section(tmp_path):
    assert "Clinician ratings" not in _summary(tmp_path, BASE)


@pytest.mark.postgres
def test_ratings_round_trip_on_postgres(pg_db):
    """The model_version column exists on the startup schema (init_db twice), a rating stores it, and the report's
    loader reads ratings only (not overrides)."""
    import uuid

    from sqlalchemy import text

    import app.data.database_pg as db

    pg_db.init_db()
    pid = uuid.uuid4()
    with pg_db.sync.begin() as conn:
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, age) "
                          "VALUES (:p, 'Rate', 'Test', 60)"), {"p": pid})

    async def write():
        await db.log_hitl_action(str(pid), "dr.test", "feedback", prediction_type="er_visit_30d",
                                 feedback_rating="correct", model_version="v7")
        await db.log_hitl_action(str(pid), "dr.test", "feedback", prediction_type="er_visit_30d",
                                 feedback_rating="incorrect")
        await db.log_hitl_action(str(pid), "dr.test", "override_prediction", prediction_type="er_visit_30d",
                                 original_value=0.2, overridden_value=0.6, reason="looks higher")

    pg_db.run(write())
    out = ratings.summarize(ratings.load_ratings(pg_db.sync))
    assert out["total"] == 2
    assert out["targets"]["er_visit_30d"]["v7"]["correct"] == 1
    assert out["targets"]["er_visit_30d"]["unknown"]["incorrect"] == 1
