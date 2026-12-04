"""NFR-4.1.4: label-free performance estimate (CBPE). Estimated F1 at the live threshold and estimated ROC-AUC from
calibrated scores, checked on synthetic scores whose expected values are known, and its place in /ops/drift."""
import numpy as np
import pytest
from sklearn.metrics import f1_score, roc_auc_score

from app.ml import drift


def test_uniform_calibrated_scores_give_the_known_values():
    # p uniform on [0, 1] and outcome ~ Bernoulli(p): expected AUC = 5/6; at t = 0.5, TP = 3/8, FP = FN = 1/8,
    # so F1 = 0.75. A fine regular grid stands in for the uniform distribution.
    p = (np.arange(200_000) + 0.5) / 200_000
    assert drift.expected_auc(p) == pytest.approx(5 / 6, abs=1e-4)
    assert drift.expected_f1(p, 0.5) == pytest.approx(0.75, abs=1e-4)


def test_certain_scores_give_the_exact_metrics():
    p = np.array([0.0, 0.0, 1.0, 1.0, 0.0])
    assert drift.expected_auc(p) == 1.0 and drift.expected_f1(p, 0.5) == 1.0
    assert drift.expected_f1(np.zeros(4), 0.5) is None and drift.expected_auc(np.ones(3)) is None


def test_ties_count_half():
    # every score equal: no ordering information, AUC 0.5
    assert drift.expected_auc(np.full(1000, 0.3)) == pytest.approx(0.5)


def test_tied_groups_match_the_pairwise_definition():
    # isotonic calibration gives many tied scores: check against the definition, pair by pair, no self-pairs
    p = np.repeat([0.05, 0.2, 0.2, 0.5, 0.8], [7, 3, 4, 5, 2]).astype(float)
    num = den = 0.0
    for i in range(len(p)):
        for j in range(len(p)):
            if i != j:
                w = p[i] * (1 - p[j])
                den += w
                num += w * (1.0 if p[i] > p[j] else 0.5 if p[i] == p[j] else 0.0)
    assert drift.expected_auc(p) == pytest.approx(num / den, abs=1e-4)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_estimates_track_the_realized_metrics_on_calibrated_scores(seed):
    rng = np.random.default_rng(seed)
    p = rng.beta(1, 4, size=20_000)
    y = (rng.uniform(size=p.size) < p).astype(int)
    assert abs(drift.expected_auc(p) - roc_auc_score(y, p)) < 0.01
    assert abs(drift.expected_f1(p, 0.2) - f1_score(y, p >= 0.2)) < 0.015


def _test_values(f1, auc, calibrated=True):
    return {"t": {"f1": f1, "auc": auc, "calibrated": calibrated}}


def test_a_drop_of_more_than_003_is_flagged_and_a_smaller_one_is_not():
    p = (np.arange(10_000) + 0.5) / 10_000          # estimates 5/6 AUC and 0.75 F1 at 0.5
    ok = drift.cbpe_check({"t": p}, {"t": 0.5}, _test_values(0.77, 0.86))["t"]
    assert ok["status"] == "ok" and ok["flagged_metrics"] == []
    assert ok["estimated_auc"] == pytest.approx(0.8333, abs=1e-4) and ok["estimated_f1"] == pytest.approx(0.75)
    low = drift.cbpe_check({"t": p}, {"t": 0.5}, _test_values(0.79, 0.87))["t"]
    assert low["status"] == "possible_quality_drop" and low["flagged_metrics"] == ["auc", "f1"]
    assert low["drop"]["auc"] == pytest.approx(0.87 - 5 / 6, abs=2e-4)


def test_a_drop_of_exactly_003_is_not_flagged():
    p = np.array([0.0, 0.0, 1.0, 1.0])                 # estimates 1.0 and 1.0
    out = drift.cbpe_check({"t": p}, {"t": 0.5}, _test_values(1.03, 1.03))["t"]
    assert out["status"] == "ok" and out["drop"] == {"f1": 0.03, "auc": 0.03}


def test_an_uncalibrated_score_gets_no_estimate():
    out = drift.cbpe_check({"t": np.array([0.2, 0.4])}, {"t": 0.5}, _test_values(0.5, 0.7, calibrated=False))["t"]
    assert out["status"] == "unknown" and "estimated_auc" not in out


def test_calibration_that_did_not_help_or_one_expected_class_gives_unknown():
    tv = {"t": {"f1": 0.5, "auc": 0.7, "calibrated": True, "calibrated_metrics_valid": False}}
    out = drift.cbpe_check({"t": np.array([0.2, 0.4])}, {"t": 0.5}, tv)["t"]
    assert out["status"] == "unknown" and "ECE" in out["reason"]
    out = drift.cbpe_check({"t": np.zeros(5)}, {"t": 0.5}, _test_values(0.5, 0.7))["t"]
    assert out["status"] == "unknown" and "estimated_auc" not in out


# ── /ops/drift ────────────────────────────────────────────────────────────────

def test_the_drift_report_carries_cbpe_without_changing_flags(client, monkeypatch, tmp_path):
    """On the training population itself the estimate sits near the test values; a drop is listed under `cbpe`
    only: `flags`, `alert` and `status` stay what PSI, KS and the AUC check say."""
    from unittest.mock import AsyncMock, patch

    import pandas as pd

    import app.main as m
    from app.ml import artifacts, feedback
    from app.ml import train as tr
    from tests.conftest import auth_header

    model_dir = tmp_path
    df, info = tr.load_memory(n=1500, seed=7)
    tr.run(df, info, model_dir, version="cbpe-v1")
    m.apply_bundle(*artifacts.load_bundle(model_dir))
    try:
        def drift_json(metrics_override=None):
            with (patch.object(m.settings, "ops_token", "t0ken"), patch.object(drift, "load_live", return_value=df),
                  patch.object(feedback, "load_overrides", return_value=pd.DataFrame(columns=feedback.COLUMNS)),
                  patch.object(m, "log_audit", new_callable=AsyncMock)):
                if metrics_override:
                    monkeypatch.setitem(m.METRICS, *metrics_override)
                return client.get("/ops/drift", headers=auth_header("t0ken")).json()

        body = drift_json()
        cbpe = body["cbpe"]
        assert set(cbpe["targets"]) == set(m.MODELS) and cbpe["drop_threshold"] == 0.03
        def usable(t):
            return m.METRICS[t]["calibrated"] and m.METRICS[t]["calibrated_metrics_valid"]

        assert any(usable(t) for t in m.MODELS)   # the checks below are not empty
        for t, v in cbpe["targets"].items():
            if usable(t):
                assert 0.0 <= v["estimated_auc"] <= 1.0 and v["test_auc"] == m.METRICS[t]["auc"]
            else:
                assert v["status"] == "unknown"
        flags_before = (body["flags"], body["alert"], body["status"])
        # a test value well above anything the live scores support: flagged under cbpe, nothing else moves
        t = next(t for t in m.MODELS if usable(t))
        body = drift_json((t, {**m.METRICS[t], "auc": 0.99}))
        assert body["cbpe"]["targets"][t]["status"] == "possible_quality_drop" and t in body["cbpe"]["flagged"]
        assert (body["flags"], body["alert"], body["status"]) == flags_before
        assert "cbpe" not in body["flags"]
    finally:
        m.MODELS.clear()
        m.DRIFT_BASELINE.clear()
        m.MODEL_INFO.update(version=None, sha256=None, as_of=None, source=None)


def test_the_monitor_summary_shows_cbpe_and_a_drop_alone_opens_nothing(tmp_path):
    from tests.test_monitor_workflow import _outputs, _report
    report = _report("ok", [], False)
    report["cbpe"] = {"status": "possible_quality_drop", "drop_threshold": 0.03, "limits": "blind to concept drift",
                      "targets": {"er_visit_30d": {"status": "possible_quality_drop", "estimated_f1": 0.18,
                                                   "test_f1": 0.212, "estimated_auc": 0.61, "test_auc": 0.652},
                                  "care_need_30d": {"status": "unknown", "reason": "uncalibrated score"}}}
    out = _outputs(tmp_path, report)
    assert out["alert"] == "false" and out["status"] == "ok"
    summary = (tmp_path / "summary.md").read_text()
    assert "### Label-free estimate (CBPE): `possible_quality_drop`" in summary
    assert "| er_visit_30d | possible_quality_drop | 0.18 | 0.212 | 0.61 | 0.652 |" in summary
    assert "| care_need_30d | unknown | n/a | n/a | n/a | n/a |" in summary
