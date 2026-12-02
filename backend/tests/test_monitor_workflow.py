"""monitor.yml (NFR-4.1.4): any flag opens the drift issue, only PSI drift starts the retrain. The job summary
script is run here on sample reports, the way the workflow runs it."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "monitor.yml"


def _summary_script() -> str:
    text = WORKFLOW.read_text()
    body = text.split("python3 - <<'PY'\n", 1)[1].split("          PY\n", 1)[0]
    return "\n".join(line[10:] if line.startswith("          ") else line for line in body.split("\n"))


def _outputs(tmp_path, report: dict) -> dict:
    import json
    (tmp_path / "drift.json").write_text(json.dumps(report))
    env = {**os.environ, "GITHUB_STEP_SUMMARY": str(tmp_path / "summary.md"), "GITHUB_OUTPUT": str(tmp_path / "out"),
           "GITHUB_SERVER_URL": "https://github.com", "GITHUB_REPOSITORY": "o/r", "GITHUB_RUN_ID": "1"}
    subprocess.run([sys.executable, "-c", _summary_script()], cwd=tmp_path, env=env, check=True)
    return dict(line.split("=", 1) for line in (tmp_path / "out").read_text().split())


def _report(status, flags, alert):
    return {"status": status, "flags": flags, "alert": alert, "model_version": "v1", "n_live": 10,
            "features": {"age": {"psi": 0.01, "status": "ok", "ks": {"statistic": 0.2, "p_value": 1e-9,
                                                                     "status": "drift"}}},
            "scores": {}, "ks": {"alpha": 0.01, "min_statistic": 0.1, "method": "m", "flagged": ["age"]},
            "auc_check": {"status": "not_enough_labels", "targets": {}}, "overrides": {}, "storage": None}


def test_the_retrain_job_still_runs_on_psi_drift_only():
    text = WORKFLOW.read_text()
    retrain = text.split("  retrain:", 1)[1]
    assert "if: needs.drift.outputs.status == 'drift'" in retrain
    issue_step = text.split("- name: Open or update the drift issue", 1)[1].split("run:", 1)[0]
    assert "steps.report.outputs.alert == 'true'" in issue_step


@pytest.mark.parametrize("flags", [["ks"], ["auc_drop"], ["ks", "auc_drop"]])
def test_a_ks_flag_or_an_auc_drop_opens_the_issue_without_a_retrain(tmp_path, flags):
    out = _outputs(tmp_path, _report("ok", flags, True))
    assert out["alert"] == "true" and out["status"] == "ok"
    summary = (tmp_path / "summary.md").read_text()
    assert "| age | 0.0100 | ok | 0.2000 | 1e-09 | drift |" in summary   # the KS numbers stay visible


def test_psi_drift_opens_the_issue_and_retrains(tmp_path):
    out = _outputs(tmp_path, _report("drift", ["psi"], True))
    assert out["alert"] == "true" and out["status"] == "drift"


def test_nothing_flagged_opens_nothing(tmp_path):
    out = _outputs(tmp_path, _report("ok", [], False))
    assert out["alert"] == "false"
