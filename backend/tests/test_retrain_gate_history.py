"""Repeated promotion gate rejections are called out (app/ml/retrain.py `history` and `gate_rejections`): when the
last 3 retrains were all kept out by the gate, GET /ops/retrain, the drift report (GET /ops/drift `retrain_gate`)
and the monitor workflow's job summary say so plainly. Training itself is replaced by a stub here; the gate and the
verified swap are tested in tests/test_override_labels.py and tests/test_ops.py."""
import json
from unittest.mock import MagicMock, patch

from app.ml import artifacts
from app.ml.retrain import REPEATED_REJECTIONS, STATUS_FILE, Retrainer, gate_rejections
from tests.test_monitor_workflow import _outputs, _report

REASON = "er_visit_30d: test ROC-AUC 0.8012 is below the current model's 0.8150"


class StubRetrainer(Retrainer):
    """A Retrainer whose files and hash check are stubbed: what each run returns decides its outcome."""

    def _snapshot(self):
        return {}

    def _restore(self, saved):
        pass

    def _verify(self, metrics, version=None):
        v = metrics["artifact"]["version"]
        return {"models": {"er_visit_30d": object()}}, {}, {"version": v, "sha256": "h"}


def _metrics(n: int, promote: bool | None) -> dict:
    out = {"artifact": {"version": f"v{n}", "sha256": "h"}}
    if promote is not None:
        out["promotion"] = {"promote": promote, "reasons": [] if promote else [REASON]}
    return out


def _run(r: Retrainer, outcomes: list) -> dict:
    """One run per entry: True promoted, False kept out by the gate, "fail" training raised."""
    for n, what in enumerate(outcomes):
        def train(n=n, what=what):
            if what == "fail":
                raise RuntimeError("training stopped")
            return _metrics(n, what)
        r.train_fn = train
        assert r.start(trigger="schedule") is not None
        r.thread.join(timeout=30)
    return r.status()


def _retrainer(tmp_path):
    return StubRetrainer(tmp_path, MagicMock(), MagicMock(), lambda: "v0")


def test_three_rejections_in_a_row_are_called_out(tmp_path):
    with patch.object(artifacts, "upload"):
        status = _run(_retrainer(tmp_path), [True, False, False, False])
    gate = status["gate_rejections"]
    assert gate["in_a_row"] == 3 and gate["repeated"] is True and gate["threshold"] == REPEATED_REJECTIONS
    assert gate["message"].startswith("The promotion gate kept out the last 3 retrains in a row")
    assert "the live model has not changed" in gate["message"] and REASON in gate["message"]
    assert [h["outcome"] for h in status["history"]] == ["promoted", "kept_out", "kept_out", "kept_out"]
    for h in status["history"][-3:]:
        assert h["run_id"] in gate["message"]


def test_two_rejections_are_not_yet_repeated(tmp_path):
    status = _run(_retrainer(tmp_path), [False, False])
    assert status["gate_rejections"] == {"in_a_row": 2, "repeated": False, "threshold": 3}


def test_a_promotion_or_a_failure_ends_the_streak(tmp_path):
    with patch.object(artifacts, "upload"):
        assert _run(_retrainer(tmp_path), [False, False, False, True])["gate_rejections"]["in_a_row"] == 0
    status = _run(_retrainer(tmp_path / "b"), [False, False, False, "fail"])
    assert status["gate_rejections"]["in_a_row"] == 0 and status["history"][-1]["outcome"] == "failed"


def test_the_history_survives_a_restart_and_stays_short(tmp_path):
    _run(_retrainer(tmp_path), [False] * 12)
    on_disk = json.loads((tmp_path / STATUS_FILE).read_text())
    assert len(on_disk["history"]) == 10
    again = _retrainer(tmp_path).status()
    assert again["gate_rejections"]["repeated"] is True and again["gate_rejections"]["in_a_row"] == 10


def test_a_run_cut_off_by_a_restart_counts_as_failed(tmp_path):
    _run(_retrainer(tmp_path), [False, False, False])
    on_disk = json.loads((tmp_path / STATUS_FILE).read_text())
    (tmp_path / STATUS_FILE).write_text(json.dumps({**on_disk, "state": "running", "run_id": "cut"}))
    status = _retrainer(tmp_path).status()
    assert status["state"] == "failed" and status["history"][-1] == {
        "run_id": "cut", "trigger": "schedule", "finished_at": None, "outcome": "failed"}
    assert status["gate_rejections"]["repeated"] is False


def test_an_old_status_file_without_history_reads_as_none(tmp_path):
    (tmp_path / STATUS_FILE).write_text(json.dumps({"state": "succeeded", "run_id": "old", "swapped": False}))
    assert _retrainer(tmp_path).status()["gate_rejections"] == {"in_a_row": 0, "repeated": False, "threshold": 3}
    assert gate_rejections([]) == {"in_a_row": 0, "repeated": False, "threshold": 3}


def test_ops_retrain_and_the_drift_report_carry_it(client, tmp_path):
    import app.main as m

    r = _retrainer(tmp_path)
    _run(r, [False, False, False])
    with patch.object(m, "RETRAINER", r):
        gate = m._retrain_gate()
    assert gate["repeated"] is True
    with patch.object(m, "RETRAINER", MagicMock(status=MagicMock(side_effect=OSError("volume gone")))):
        assert m._retrain_gate() is None   # never breaks the drift report


def test_the_monitor_summary_says_so_plainly(tmp_path):
    gate = gate_rejections([{"run_id": f"r{i}", "outcome": "kept_out", "reasons": [REASON]} for i in range(3)])
    out = _outputs(tmp_path, {**_report("ok", [], False), "retrain_gate": gate})
    summary = (tmp_path / "summary.md").read_text()
    assert "### Retrains kept out by the promotion gate: 3 in a row" in summary
    assert gate["message"] in summary and "The live model is not being replaced." in summary
    assert out["alert"] == "false"   # a notice in the summary, not a new alert or retrain


def test_the_monitor_summary_is_quiet_without_repeated_rejections(tmp_path):
    _outputs(tmp_path, {**_report("ok", [], False), "retrain_gate": {"in_a_row": 2, "repeated": False}})
    assert "kept out" not in (tmp_path / "summary.md").read_text()
    _outputs(tmp_path, _report("ok", [], False))   # a report from an older API, without the field
