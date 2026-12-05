"""NFR-4.1.5: the quarterly bias audit. GET /ops/bias-audit runs the training bias audit on live labelled outcomes
(machine token only), and .github/workflows/bias-audit.yml calls it once a quarter and flags a gap above 0.05."""
import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, patch

import numpy as np
import pandas as pd
import pytest

from app.ml.live_bias_audit import live_bias_audit
from tests.conftest import auth_header

TOKEN = "ops-test-token-0123456789"
AS_OF = "2026-06-01"
LATEST = date(2026, 11, 1)   # every window (30 and 90 days) has closed
WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "bias-audit.yml"


class ScoreModel:
    """Returns the frame's `score` column as the probability."""
    threshold = 0.5

    def predict_proba(self, X):
        s = X["score"].to_numpy(dtype=float)
        return np.column_stack([1 - s, s])


def frame(gap: bool, n: int = 400) -> pd.DataFrame:
    """Two gender groups of 200, half positive each. Men are ranked perfectly; women perfectly too, or at random
    when gap is true, so their AUC gap is about 0.5 (above 0.05)."""
    rng = np.random.default_rng(0)
    y = np.tile([1, 0], n // 2)
    male = np.repeat([1, 0], n // 2)
    score = np.where(y == 1, 0.8, 0.2).astype(float)
    if gap:
        score[male == 0] = rng.uniform(0, 1, (male == 0).sum())
    return pd.DataFrame({"score": score, "gender_m": male, "age": 60, "er_visit_30d": y, "care_need_90d": y})


def run(df, latest=LATEST, source="postgres", models=None):
    return live_bias_audit(models or {"er_visit_30d": ScoreModel()}, ["score"], AS_OF, source,
                           load=lambda as_of: (df, latest))


class TestLiveAudit:
    def test_a_gap_above_0_05_sets_review_needed(self):
        out = run(frame(gap=True))
        assert out["status"] == "review_needed" and out["review_needed"] is True
        assert out["max_auc_gap"] == 0.05
        assert any(f.startswith("er_visit_30d: gender") for f in out["review_flags"]), out["review_flags"]
        assert out["targets"]["er_visit_30d"]["n"] == 400

    def test_no_gap_is_ok(self):
        out = run(frame(gap=False))
        assert out["status"] == "ok" and out["review_needed"] is False and out["review_flags"] == []
        assert out["targets"]["er_visit_30d"]["dimensions"]["gender"]["flagged"] == []

    def test_open_window_is_not_audited(self):
        models = {"er_visit_30d": ScoreModel(), "care_need_90d": ScoreModel()}
        out = run(frame(gap=True), latest=date(2026, 7, 15), models=models)   # 44 days: 30-day closed, 90 open
        assert out["targets"]["care_need_90d"]["status"] == "not_enough_labels"
        assert out["targets"]["er_visit_30d"]["status"] == "review_needed"
        only_open = run(frame(gap=True), latest=date(2026, 6, 10))
        assert only_open["status"] == "not_enough_labels" and only_open["review_needed"] is False

    def test_a_model_not_trained_on_the_database_is_unknown(self):
        out = run(frame(gap=True), source="memory")
        assert out["status"] == "unknown" and "not trained on the database" in out["reason"]

    def test_a_load_failure_is_reported_not_raised(self):
        def broken(as_of):
            raise ConnectionError("down")
        out = live_bias_audit({"er_visit_30d": ScoreModel()}, ["score"], AS_OF, "postgres", load=broken)
        assert out["status"] == "unknown" and "ConnectionError" in out["reason"]


class TestRoute:
    def test_machine_token_only(self, client, admin_token):
        import app.main as m
        with patch.object(m.settings, "ops_token", TOKEN):
            assert client.get("/ops/bias-audit").status_code == 401
            assert client.get("/ops/bias-audit", headers=auth_header(admin_token)).status_code == 401

    def test_report_and_audit_row(self, client):
        import app.main as m
        from app.ml import drift
        with (patch.object(m.settings, "ops_token", TOKEN),
              patch.dict(m.MODELS, {"er_visit_30d": {"model": ScoreModel()}}, clear=True),
              patch.object(m, "FEATURE_COLS", ["score"]),
              patch.dict(m.MODEL_INFO, {"version": "v9", "as_of": AS_OF, "source": "postgres"}),
              patch.object(drift, "load_labelled", return_value=(frame(gap=True), LATEST)),
              patch.object(m, "log_audit", new_callable=AsyncMock) as audit):
            r = client.get("/ops/bias-audit", headers=auth_header(TOKEN))
        assert r.status_code == 200
        body = r.json()
        assert body["model_version"] == "v9" and body["status"] == "review_needed"
        assert audit.await_args.args[:3] == ("ops-token", "machine", "view_bias_audit")
        assert audit.await_args.kwargs["details"] == {"status": "review_needed", "model_version": "v9",
                                                      "review_needed": True}

    def test_503_without_models(self, client):
        import app.main as m
        with patch.object(m.settings, "ops_token", TOKEN), patch.dict(m.MODELS, {}, clear=True):
            assert client.get("/ops/bias-audit", headers=auth_header(TOKEN)).status_code == 503


# ━━━ the workflow ━━━

def _summary_script() -> str:
    body = WORKFLOW.read_text().split("python3 - <<'PY'\n", 1)[1].split("          PY\n", 1)[0]
    return "\n".join(line[10:] if line.startswith("          ") else line for line in body.split("\n"))


def _outputs(tmp_path, report: dict) -> dict:
    (tmp_path / "bias.json").write_text(json.dumps(report))
    env = {**os.environ, "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"), "GITHUB_OUTPUT": str(tmp_path / "out"),
           "GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": "o/r", "GITHUB_RUN_ID": "1"}
    done = subprocess.run([sys.executable, "-c", _summary_script()], cwd=tmp_path, env=env, check=True,
                          capture_output=True, text=True)
    return {**dict(line.split("=", 1) for line in (tmp_path / "out").read_text().split()), "stdout": done.stdout}


class TestWorkflow:
    def test_quarterly_schedule_calls_the_audit_with_the_machine_token(self):
        text = WORKFLOW.read_text()
        assert 'cron: "41 7 1 1,4,7,10 *"' in text and "workflow_dispatch:" in text
        assert 'Authorization: Bearer $OPS_TOKEN" "${API_BASE%/}/ops/bias-audit"' in text
        assert "secrets.OPS_TOKEN" in text and "uses:" not in text   # no third-party actions
        issue = text.split("- name: Open or update the bias review issue", 1)[1].split("run:", 1)[0]
        assert "steps.report.outputs.review == 'true'" in issue

    @pytest.mark.parametrize("gap", [True, False])
    def test_summary_flags_review_only_above_the_limit(self, tmp_path, gap):
        report = {"model_version": "v9", **run(frame(gap=gap))}
        out = _outputs(tmp_path, json.loads(json.dumps(report, default=float)))
        summary = (tmp_path / "summary.md").read_text()
        assert out["review"] == ("true" if gap else "false")
        assert ("::warning::Bias audit" in out["stdout"]) is gap
        assert f"## Bias audit: `{'review_needed' if gap else 'ok'}`" in summary
        assert ("### Review needed" in summary) is gap

    def test_unknown_report_writes_the_reason(self, tmp_path):
        out = _outputs(tmp_path, run(frame(gap=True), source="memory"))
        assert out["review"] == "false" and "Reason: the loaded model" in (tmp_path / "summary.md").read_text()
