"""NFR-4.1.4: the live CBPE check reads the loaded model's stored `cbpe_reference` (the estimate training made on its
own test slice) when there is one, and compares the live estimate with that stored estimate, so the method's own bias
cancels. Without a stored reference it compares with the test values, exactly as before."""
import numpy as np
import pytest

from app.ml import drift

# estimates 5/6 ROC-AUC and 0.75 F1 at 0.5 (test_cbpe.py)
P = (np.arange(10_000) + 0.5) / 10_000
OLD_KEYS = {"status", "estimated_f1", "test_f1", "estimated_auc", "test_auc", "drop", "flagged_metrics", "threshold",
            "n_live"}


def _ref(f1=0.75, auc=0.8333, threshold=0.5):
    return {"estimated_f1": f1, "estimated_auc": auc, "test_f1": 0.8, "test_auc": 0.9,
            "bias": {"f1": -0.05, "auc": -0.0667}, "threshold": threshold, "n": 2000, "method": drift.CBPE_METHOD}


def _check(reference=None, f1=0.8, auc=0.9, threshold=0.5):
    tv = {"f1": f1, "auc": auc, "calibrated": True, "calibrated_metrics_valid": True}
    if reference is not None:
        tv["reference"] = reference
    return drift.cbpe_check({"t": P}, {"t": threshold}, {"t": tv})["t"]


def test_without_a_reference_the_check_is_todays():
    out = _check()
    assert set(out) == OLD_KEYS
    assert out["status"] == "possible_quality_drop" and out["flagged_metrics"] == ["auc", "f1"]
    assert out["drop"] == {"f1": 0.05, "auc": pytest.approx(0.0667, abs=1e-4)}


def test_a_reference_whose_estimate_matches_the_live_one_cancels_the_bias():
    """Same live scores and test values as above: the estimate sits 0.05 under the test F1 on the test slice too,
    so compared with the stored estimate nothing dropped."""
    out = _check(_ref())
    assert out["status"] == "ok" and out["flagged_metrics"] == []
    assert out["drop"] == {"f1": 0.0, "auc": pytest.approx(0.0, abs=1e-4)}
    assert out["compared_with"] == {"f1": "stored_estimate", "auc": "stored_estimate"}
    assert (out["reference_f1"], out["reference_auc"]) == (0.75, 0.8333)
    assert (out["test_f1"], out["test_auc"]) == (0.8, 0.9)            # the test values stay reported


def test_a_drop_below_the_stored_estimate_is_still_flagged():
    out = _check(_ref(f1=0.79, auc=0.87))
    assert out["status"] == "possible_quality_drop" and out["flagged_metrics"] == ["auc", "f1"]
    assert out["drop"]["f1"] == pytest.approx(0.04)


def test_a_metric_the_reference_has_no_estimate_for_uses_the_test_value():
    out = _check(_ref(auc=None))
    assert out["compared_with"] == {"f1": "stored_estimate", "auc": "test_value"}
    assert out["flagged_metrics"] == ["auc"]


def test_an_f1_estimate_stored_at_another_threshold_is_not_used_for_f1():
    out = _check(_ref(threshold=0.4))
    assert out["compared_with"] == {"f1": "test_value", "auc": "stored_estimate"}
    assert out["flagged_metrics"] == ["f1"]


def test_a_reference_from_other_test_values_is_not_used():
    """The reference stores the realized test values it was taken with; when they differ from the model's test
    values (a reference that does not describe this model's test slice), that metric uses the test value."""
    out = _check(_ref(), auc=0.95)
    assert out["compared_with"] == {"f1": "stored_estimate", "auc": "test_value"}
    assert out["flagged_metrics"] == ["auc"] and out["drop"]["f1"] == 0.0


@pytest.mark.parametrize("bad", [None, {}, "x", []])
def test_an_absent_or_unusable_reference_falls_back_to_today(bad):
    tv = {"f1": 0.8, "auc": 0.9, "calibrated": True, "calibrated_metrics_valid": True, "reference": bad}
    out = drift.cbpe_check({"t": P}, {"t": 0.5}, {"t": tv})["t"]
    assert out == _check()


def test_an_uncalibrated_score_still_gets_no_estimate_with_a_reference():
    tv = {"f1": 0.8, "auc": 0.9, "calibrated": False, "reference": _ref()}
    assert drift.cbpe_check({"t": P}, {"t": 0.5}, {"t": tv})["t"]["status"] == "unknown"


# ── /ops/drift reads the loaded model's own stored reference ─────────────────────────────────────────────────────

def test_the_drift_report_reads_the_loaded_models_stored_reference(client, tmp_path):
    from unittest.mock import AsyncMock, patch

    import pandas as pd

    import app.main as m
    from app.ml import artifacts, feedback
    from app.ml import train as tr
    from tests.conftest import auth_header

    df, info = tr.load_memory(n=1500, seed=7)
    tr.run(df, info, tmp_path, version="cbpe-ref-v1")
    bundle, metrics, manifest = artifacts.load_bundle(tmp_path)
    stored = {t: (i.get("test") or {}).get("cbpe_reference") for t, i in metrics["targets"].items()}
    assert any(stored.values())                      # the checks below are not empty
    m.apply_bundle(bundle, metrics, manifest)
    try:
        assert stored == m.CBPE_REFERENCE

        def drift_json():
            with (patch.object(m.settings, "ops_token", "t0ken"), patch.object(drift, "load_live", return_value=df),
                  patch.object(feedback, "load_overrides", return_value=pd.DataFrame(columns=feedback.COLUMNS)),
                  patch.object(m, "log_audit", new_callable=AsyncMock)):
                return client.get("/ops/drift", headers=auth_header("t0ken")).json()

        with_ref = drift_json()["cbpe"]["targets"]
        for t, ref in stored.items():
            if ref:
                assert with_ref[t]["compared_with"]["auc"] == "stored_estimate"
                assert with_ref[t]["reference_auc"] == ref["estimated_auc"]
            else:
                assert "compared_with" not in with_ref[t]
        # the same model with no stored reference (a model trained before it existed): today's comparison
        m.CBPE_REFERENCE.clear()
        without = drift_json()["cbpe"]["targets"]
        for t, v in without.items():
            assert "compared_with" not in v
            if v["status"] != "unknown":
                assert set(v) == OLD_KEYS and v["test_auc"] == m.METRICS[t]["auc"]
    finally:
        m.MODELS.clear()
        m.DRIFT_BASELINE.clear()
        m.CBPE_REFERENCE.clear()
        m.MODEL_INFO.update(version=None, sha256=None, as_of=None, source=None)


def test_the_monitor_summary_says_when_the_stored_estimate_was_used(tmp_path):
    from tests.test_monitor_workflow import _outputs, _report
    report = _report("ok", [], False)
    report["cbpe"] = {"status": "ok", "drop_threshold": 0.03, "limits": "blind to concept drift",
                      "targets": {"er_visit_30d": {"status": "ok", "estimated_f1": 0.18, "test_f1": 0.212,
                                                   "estimated_auc": 0.61, "test_auc": 0.652,
                                                   "compared_with": {"f1": "stored_estimate", "auc": "stored_estimate"},
                                                   "reference_f1": 0.19, "reference_auc": 0.62},
                                  "care_need_30d": {"status": "ok", "estimated_f1": 0.3, "test_f1": 0.31,
                                                    "estimated_auc": 0.7, "test_auc": 0.71}}}
    _outputs(tmp_path, report)
    summary = (tmp_path / "summary.md").read_text()
    assert "| er_visit_30d | ok | 0.18 | 0.212 | 0.61 | 0.652 |" in summary
    assert ("er_visit_30d: F1 compared with the estimate stored at training (0.19), ROC-AUC compared with the "
            "estimate stored at training (0.62)") in summary
    assert "care_need_30d: " not in summary.split("### Label-free estimate")[1]
