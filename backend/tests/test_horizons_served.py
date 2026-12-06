"""FR-3.1.1 / FR-3.1.3: the 7 and 14-day targets trained and served behind TRAIN_HORIZON_TARGETS (off by default).

On, training adds care_need_7d, care_need_14d, er_visit_7d and er_visit_14d (app/ml/horizons.py) through the live
targets' own selection, calibration, threshold, interval and promotion gate; /predict, the risk card and the nightly
batch scores show them. Alerts, drift, follow-up suggestions and the patient list keep the three live targets. Off,
training and serving are unchanged (tests/test_training_settings_off.py holds the byte-for-byte check).
"""
import pandas as pd
import pytest

import app.main as m
from app.config import Settings
from app.ml import batch_score, horizons
from app.ml import train as tr
from tests.test_batch_score import FakeStore
from tests.test_unservable_inputs import restore_served_globals as _restore  # noqa: F401  (fixture)

ALL = tr.TARGETS + horizons.CANDIDATE_TARGETS


def _frame(n=1500, seed=7):
    df, info = tr.load_memory(n=n, seed=seed)
    return horizons.with_labels(df, horizons.memory_horizon_labels(df)), info


@pytest.fixture(scope="module")
def trained(tmp_path_factory):
    df, info = _frame()
    model_dir = tmp_path_factory.mktemp("horizon-models")
    metrics = tr.run(df, info, model_dir, version="horizons-v1", targets=ALL)
    from app.ml import artifacts
    bundle, stored, manifest = artifacts.load_bundle(model_dir)
    return df, info, metrics, bundle, stored, manifest


def _settings(monkeypatch, **values):
    import app.config
    monkeypatch.setattr(app.config, "get_settings", lambda: Settings(**values))


class TestSetting:
    def test_off_by_default(self):
        assert Settings.model_fields["train_horizon_targets"].default is False

    def test_main_off_trains_the_live_targets_only(self, monkeypatch, tmp_path):
        _settings(monkeypatch)
        metrics = tr.main(["--source", "memory", "--n", "600", "--model-dir", str(tmp_path)])
        assert list(metrics["targets"]) == tr.TARGETS
        assert "label_windows" not in metrics["data"]

    def test_main_on_trains_the_7_and_14_day_targets_too(self, monkeypatch, tmp_path):
        _settings(monkeypatch, train_horizon_targets=True)
        metrics = tr.main(["--source", "memory", "--n", "600", "--model-dir", str(tmp_path)])
        assert list(metrics["targets"]) == ALL
        assert metrics["data"]["label_windows"]["care_need_7d"] == "ER, inpatient or urgent care in [index, index+7d)"
        assert metrics["data"]["label_windows"]["er_visit_14d"] == "ER visit in [index, index+14d)"
        from app.ml import artifacts
        assert set(artifacts.load_bundle(tmp_path)[0]["models"]) == set(ALL)

    def test_main_on_reads_postgres_labels_at_the_training_index_date(self, monkeypatch, tmp_path):
        from app.ml import drift, feedback

        df, info = tr.load_memory(n=600, seed=3)
        info = {**info, "index_date": "2026-05-23", "label_windows": {t: "live" for t in tr.TARGETS}}
        seen = {}

        def labels(ids, index_date, engine=None):
            seen["index_date"] = index_date
            return horizons.memory_horizon_labels(df)

        monkeypatch.setattr(tr, "load_postgres", lambda as_of=None, limit=None: (df.copy(), info))
        monkeypatch.setattr(horizons, "load_horizon_labels", labels)
        monkeypatch.setattr(drift, "load_live", lambda **k: df.copy())
        monkeypatch.setattr(feedback, "load_overrides", lambda: pd.DataFrame(columns=feedback.COLUMNS))
        _settings(monkeypatch, train_horizon_targets=True)
        metrics = tr.main(["--source", "postgres", "--no-knn", "--model-dir", str(tmp_path)])
        assert seen["index_date"] == "2026-05-23" and list(metrics["targets"]) == ALL
        assert set(metrics["data"]["label_windows"]) == set(ALL)
        assert all(metrics["data"]["label_windows"][t] == "live" for t in tr.TARGETS)


class TestSamePipeline:
    def test_every_horizon_has_the_live_targets_selection_calibration_threshold_and_interval(self, trained):
        _, _, metrics, bundle, stored, _ = trained
        assert list(metrics["targets"]) == ALL and set(bundle["models"]) == set(ALL)
        for target in horizons.CANDIDATE_TARGETS:
            info = metrics["targets"][target]
            assert set(info["candidates"]) == {"logreg", "xgboost", "lightgbm", "ensemble"}
            assert info["selected_by"] == "ROC-AUC on the calibration slice"
            assert info["threshold"]["chosen_on"] == "calibration slice" and info["threshold"]["rule"] == "max F1"
            assert info["calibration"]["status"] in ("applied", "skipped")
            assert "reliability" in info["test"] and "calibrated_range" in info["test"]
            assert "bias_audit" in info
            model = bundle["models"][target]["model"]
            assert model.threshold == info["threshold"]["value"]
        # the interval comes from the stored test reliability, as for the live targets
        assert set(stored["targets"]) == set(ALL)

    def test_live_targets_are_trained_as_without_the_horizons(self, trained):
        df, info, metrics, *_ = trained
        alone = tr.run(df.drop(columns=horizons.CANDIDATE_TARGETS), info, None, version="horizons-v1")
        for target in tr.TARGETS:
            a, b = dict(metrics["targets"][target]), dict(alone["targets"][target])
            assert a == b


class TestGate:
    def test_a_first_horizon_model_is_noted_not_compared(self, trained):
        df, info, _, bundle, _, _ = trained
        live_only = {t: e for t, e in bundle["models"].items() if t in tr.TARGETS}
        metrics = tr.run(df, info, None, version="v2", targets=ALL, incumbent=live_only)
        gate = metrics["promotion"]
        for target in horizons.CANDIDATE_TARGETS:
            assert gate["targets"][target] == {"note": "no current model for this target"}
        assert "horizons_not_trained" not in gate

    def test_a_current_horizon_model_is_compared_like_a_live_one(self, trained):
        df, info, _, bundle, _, _ = trained
        metrics = tr.run(df, info, None, version="v2", targets=ALL, incumbent=bundle["models"])
        gate = metrics["promotion"]
        for target in ALL:
            entry = gate["targets"][target]
            assert entry["candidate_roc_auc"] == entry["current_roc_auc"]   # same data, same seed: the same model
        assert gate["promote"] is True

    def test_turning_the_setting_off_leaves_the_horizons_out_of_the_comparison(self, trained):
        df, info, _, bundle, _, _ = trained
        metrics = tr.run(df, info, None, version="v3", incumbent=bundle["models"])
        gate = metrics["promotion"]
        assert set(gate["targets"]) == set(tr.TARGETS)
        assert gate["horizons_not_trained"] == sorted(horizons.CANDIDATE_TARGETS)
        assert not any("has no model" in r for r in gate["reasons"]) and gate["promote"] is True

    def test_a_horizon_this_run_trains_but_cannot_fit_still_blocks(self, trained):
        df, info, _, bundle, _, _ = trained
        broken = df.assign(care_need_7d=0)
        metrics = tr.run(broken, info, None, version="v4", targets=ALL, incumbent=bundle["models"])
        gate = metrics["promotion"]
        assert "care_need_7d: the candidate has no model and the current one does" in gate["reasons"]
        assert gate["promote"] is False


@pytest.fixture()
def served(trained, request):
    request.getfixturevalue("_restore")   # the served globals are put back after each test
    df, _, _, bundle, stored, manifest = trained
    m.apply_bundle(bundle, stored, manifest)
    return df


def _features(df, i=0) -> dict:
    return {c: float(df.iloc[i][c]) for c in tr.FEATURE_COLS}


class TestServing:
    def test_predict_and_the_risk_card_show_every_target(self, served):
        out = m._predict_with_shap(_features(served))
        assert list(out) == ALL
        for target in horizons.CANDIDATE_TARGETS:
            p = out[target]
            assert {"probability", "calibrated", "interval", "calibrated_range", "threshold", "flagged",
                    "explanation", "model_version"} <= set(p)
            assert p["model_version"] == "horizons-v1"

    def test_follow_up_suggestions_read_the_live_targets_only(self, served):
        assert list(m._predict(_features(served))) == tr.TARGETS

    def test_alerts_read_the_live_targets_only(self, served, monkeypatch):
        seen = []
        monkeypatch.setattr("app.ml.drift.load_live", lambda limit=None: served.head(5))
        monkeypatch.setattr("app.services.care_alerts.assess", lambda scores, calibrated, thresholds:
                            seen.append((set(scores), set(calibrated), set(thresholds))) or {})
        m._alert_assessments()
        assert seen and all(s == (set(tr.TARGETS),) * 3 for s in seen)

    def test_drift_reads_the_live_targets_only(self, served, monkeypatch):
        from app.ml import drift, feedback
        from app.sim import clinic

        monkeypatch.setattr(drift, "load_live", lambda limit=None: served.head(200))
        monkeypatch.setattr(drift, "storage_section", lambda limit: {})
        monkeypatch.setattr(clinic, "status_section", lambda: {})
        monkeypatch.setattr(feedback, "load_overrides", lambda: pd.DataFrame(columns=feedback.COLUMNS))
        report = m._drift_report()
        assert set(report["scores"]) == set(tr.TARGETS)
        assert set(report["overrides"]["by_target"]) == set(tr.TARGETS)
        assert set(report["cbpe"]["targets"]) == set(tr.TARGETS)

    def test_the_quarterly_bias_audit_reads_the_live_targets_only(self, served, monkeypatch):
        from app.routers import bias_audit_ops

        seen = {}
        monkeypatch.setattr("app.ml.live_bias_audit.live_bias_audit",
                            lambda models, *a, **k: seen.update(models=set(models)) or {"status": "ok"})
        bias_audit_ops._audit()
        assert seen["models"] == set(tr.TARGETS)

    def test_the_nightly_batch_stores_every_target(self, served, monkeypatch):
        store = FakeStore()
        from app.data import models_scores
        for name in ("start_run", "store_scores", "fail_run", "get_run"):
            monkeypatch.setattr(models_scores, name, getattr(store, name))
        monkeypatch.setattr("app.ml.drift.load_live", lambda limit=None: served.head(10))
        run = batch_score.run("cli")
        assert run["status"] == "succeeded" and run["patients"] == 10 and run["rows"] == 10 * len(ALL)
        assert all(set(s) == set(ALL) for s in store.stored["scores"].values())

    @pytest.mark.asyncio
    async def test_the_patient_list_keeps_the_live_targets(self, served, monkeypatch):
        pid = str(served.iloc[0]["patient_id"])

        async def features(_pid):
            return _features(served)

        async def stored(_ids):
            return {pid: {t: {"score": 0.2, "calibrated": True, "model_version": "horizons-v1",
                              "scored_at": pd.Timestamp("2026-12-06", tz="UTC")} for t in ALL}}

        monkeypatch.setattr(m, "get_patient_features", features)
        monkeypatch.setattr(m, "stored_scores_for", stored)
        rows = [{"patient_id": pid}]
        await m._attach_list_risk(rows)
        assert await m._attach_stored_risk(rows) == "ok"
        assert set(rows[0]["risk_scores"]) == set(tr.TARGETS)
        assert set(rows[0]["stored_risk"]) == set(tr.TARGETS)
