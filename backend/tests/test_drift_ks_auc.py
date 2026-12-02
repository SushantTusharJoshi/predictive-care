"""NFR-4.1.4: the KS test next to PSI and the AUC-drop check in /ops/drift (app/ml/drift.py, app/main.py)."""
from datetime import date
from unittest.mock import AsyncMock, patch

import numpy as np
import pandas as pd
import pytest
from scipy.stats import ks_2samp

from app.ml import artifacts, drift, feedback
from app.ml import train as tr
from tests.conftest import auth_header

TOKEN = "ops-test-token-0123456789"


# ── KS ────────────────────────────────────────────────────────────────────────

class TestKs:
    def test_same_population_is_ok(self):
        rng = np.random.default_rng(1)
        base = drift._histogram(rng.normal(0, 1, 20000))
        ks = drift.ks_binned(base, rng.normal(0, 1, 20000))
        assert ks["status"] == "ok" and ks["statistic"] < 0.02 and ks["p_value"] > 0.01

    def test_shift_is_flagged(self):
        rng = np.random.default_rng(2)
        base = drift._histogram(rng.normal(0, 1, 20000))
        ks = drift.ks_binned(base, rng.normal(0.5, 1, 20000))
        assert ks["status"] == "drift" and ks["statistic"] >= 0.1 and ks["p_value"] < 0.01

    def test_binned_statistic_is_a_lower_bound_of_the_exact_one(self):
        rng = np.random.default_rng(3)
        ref, live = rng.normal(0, 1, 5000), rng.normal(0.2, 1.3, 5000)
        binned = drift.ks_binned(drift._histogram(ref), live)["statistic"]
        exact = ks_2samp(ref, live).statistic
        assert binned <= exact + 1e-6 and binned > 0.5 * exact

    def test_a_significant_but_tiny_shift_is_not_flagged(self):
        rng = np.random.default_rng(4)
        base = drift._histogram(rng.normal(0, 1, 200000))
        ks = drift.ks_binned(base, rng.normal(0.05, 1, 200000))
        assert ks["p_value"] < 0.01 and ks["statistic"] < 0.1 and ks["status"] == "ok"

    def test_a_binary_column_has_no_ks(self):
        assert drift.ks_binned(drift._histogram([0] * 70 + [1] * 30), [0] * 50 + [1] * 50) is None

    def test_a_ks_flag_is_listed_but_status_stays_the_psi_answer(self):
        rng = np.random.default_rng(5)
        base = drift.build_baseline(pd.DataFrame({"x": rng.normal(0, 1, 20000)}), {"t": rng.uniform(0, 1, 20000)})
        report = drift.drift_report(base, pd.DataFrame({"x": rng.normal(0.3, 1, 20000)}),
                                    {"t": rng.uniform(0, 1, 20000)})
        assert report["features"]["x"]["status"] != "drift" and report["status"] != "drift"
        assert report["features"]["x"]["ks"]["status"] == "drift"
        assert report["ks"]["flagged"] == ["x"]
        assert report["scores"]["t"]["ks"]["status"] == "ok"


# ── AUC drop ──────────────────────────────────────────────────────────────────

def _labelled(n, auc_like, seed=0):
    """Labels with a 20% positive rate and scores that separate them well (auc_like=True) or not at all."""
    rng = np.random.default_rng(seed)
    y = (rng.random(n) < 0.2).astype(int)
    p = rng.random(n) + (0.8 * y if auc_like else 0)
    return y, p


class TestAucCheck:
    def test_window_not_closed_reports_no_number(self):
        out = drift.auc_check({"er_visit_30d": 0.66}, {}, {}, {"er_visit_30d": False})
        r = out["er_visit_30d"]
        assert r["status"] == "not_enough_labels" and r["n_labelled"] == 0 and "live_auc" not in r

    def test_too_few_labels_report_the_count(self):
        y, p = _labelled(150, True)
        r = drift.auc_check({"er_visit_30d": 0.66}, {"er_visit_30d": y}, {"er_visit_30d": p},
                            {"er_visit_30d": True})["er_visit_30d"]
        assert r["status"] == "not_enough_labels" and r["n_labelled"] == 150 and "live_auc" not in r
        assert r["required"] == {"labelled": 200, "positive": 50, "negative": 50}

    def test_too_few_positives_report_the_count(self):
        y = np.zeros(500, dtype=int)
        y[:49] = 1
        r = drift.auc_check({"care_need_90d": 0.66}, {"care_need_90d": y}, {"care_need_90d": np.random.rand(500)},
                            {"care_need_90d": True})["care_need_90d"]
        assert r["status"] == "not_enough_labels" and r["n_positive"] == 49

    def test_holding_up_is_ok_and_a_drop_above_003_is_flagged(self):
        y, good = _labelled(2000, True, seed=1)
        _, bad = _labelled(2000, False, seed=1)
        ok = drift.auc_check({"t": 0.70}, {"t": y}, {"t": good}, {"t": True})["t"]
        assert ok["status"] == "ok" and ok["live_auc"] > 0.7 and ok["drop"] < 0
        drop = drift.auc_check({"t": 0.70}, {"t": y}, {"t": bad}, {"t": True})["t"]
        assert drop["status"] == "drop" and drop["drop"] > 0.03 and drop["test_auc"] == 0.7
        assert drop["live_minus_test_95ci"][1] < 0

    def test_a_drop_whose_interval_includes_zero_is_not_flagged(self):
        y, p = _labelled(260, True, seed=4)
        y[:60] = 1                                      # enough of each class, but a small, noisy sample
        from sklearn.metrics import roc_auc_score
        live = float(roc_auc_score(y, p))
        r = drift.auc_check({"t": live + 0.04}, {"t": y}, {"t": p}, {"t": True})["t"]
        assert r["drop"] > 0.03 and r["live_minus_test_95ci"][1] >= 0 and r["status"] == "ok"

    def test_the_interval_is_seeded(self):
        y, p = _labelled(2000, True, seed=5)
        assert drift.auc_difference_interval(y, p, 0.7) == drift.auc_difference_interval(y, p, 0.7)

    def test_a_drop_of_exactly_003_is_not_flagged(self):
        y, p = _labelled(2000, True, seed=2)
        from sklearn.metrics import roc_auc_score
        live = round(float(roc_auc_score(y, p)), 4)
        r = drift.auc_check({"t": live + 0.03}, {"t": y}, {"t": p}, {"t": True})["t"]
        assert r["status"] == "ok"

    def test_label_window(self):
        as_of = date(2026, 8, 21)
        assert not drift.label_window_closed("er_visit_30d", as_of, date(2026, 9, 19))
        assert drift.label_window_closed("er_visit_30d", as_of, date(2026, 9, 20))
        assert not drift.label_window_closed("care_need_90d", as_of, date(2026, 10, 1))
        assert not drift.label_window_closed("er_visit_30d", as_of, None)


# ── /ops/drift ────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def trained(tmp_path_factory):
    model_dir = tmp_path_factory.mktemp("ks-auc-models")
    df, info = tr.load_memory(n=1500, seed=7)
    tr.run(df, info, model_dir, version="v1")
    return model_dir, df


@pytest.fixture()
def served(client, trained):
    import app.main as m
    model_dir, df = trained
    m.apply_bundle(*artifacts.load_bundle(model_dir))
    yield m, df
    m.MODELS.clear()
    m.DRIFT_BASELINE.clear()
    m.MODEL_INFO.update(as_of=None, source=None)


def _drift(client, m, live, labelled, latest):
    with (patch.object(m.settings, "ops_token", TOKEN), patch.object(drift, "load_live", return_value=live),
          patch.object(drift, "load_labelled", return_value=(labelled, latest)),
          patch.object(feedback, "load_overrides", return_value=pd.DataFrame(columns=feedback.COLUMNS)),
          patch.object(m, "log_audit", new_callable=AsyncMock)):
        return client.get("/ops/drift", headers=auth_header(TOKEN)).json()


class TestDriftEndpoint:
    def test_memory_model_reports_unknown_not_a_number(self, client, served):
        m, df = served
        body = _drift(client, m, df, pd.DataFrame(), None)
        assert body["auc_check"]["status"] == "unknown" and "targets" not in body["auc_check"]
        assert "ks" in body and "flags" in body

    def test_window_not_closed_reports_not_enough_labels(self, client, served):
        m, df = served
        m.MODEL_INFO.update(as_of="2026-08-21", source="postgres")
        body = _drift(client, m, df, pd.DataFrame(), date(2026, 8, 21))
        auc = body["auc_check"]
        assert auc["status"] == "not_enough_labels"
        assert all(t["n_labelled"] == 0 and "live_auc" not in t for t in auc["targets"].values())
        assert "auc_drop" not in body["flags"] and body["alert"] is False

    def test_auc_drop_opens_the_issue_but_never_starts_a_retrain(self, client, served):
        m, df = served
        m.MODEL_INFO.update(as_of="2026-08-21", source="postgres")
        bad = df.copy()
        for t in tr.TARGETS:  # outcomes unrelated to the features: the live AUC falls to about 0.5
            bad[t] = np.random.default_rng(9).permutation(bad[t].to_numpy())
        body = _drift(client, m, df, bad, date(2026, 12, 31))
        auc = body["auc_check"]
        dropped = [t for t, v in auc["targets"].items() if v["status"] == "drop"]
        assert dropped and auc["status"] == "drop"
        assert body["alert"] is True and "auc_drop" in body["flags"]
        assert body["status"] != "drift"             # status (what starts a retrain) stays the PSI answer


@pytest.mark.postgres
def test_load_labelled_waits_for_the_window_on_postgres(pg_db):
    """Real SQL: no encounters, or none past the window, gives no labelled frame (and so no AUC)."""
    from sqlalchemy import text
    df, latest = drift.load_labelled(date(2026, 8, 21), engine=pg_db.sync)
    assert df.empty and latest is None
    with pg_db.sync.begin() as conn:
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name) "
                          "VALUES ('00000000-0000-0000-0000-000000000001', 'F', 'L')"))
        conn.execute(text("INSERT INTO encounters (encounter_id, patient_id, encounter_date, encounter_type) VALUES "
                          "(gen_random_uuid(), '00000000-0000-0000-0000-000000000001', '2026-09-10', 'er')"))
    df, latest = drift.load_labelled(date(2026, 8, 21), engine=pg_db.sync)
    assert df.empty and latest == date(2026, 9, 10)
    # once the data runs past the 30-day window, the patient comes back with the outcome after the model's data end
    with pg_db.sync.begin() as conn:
        for day, kind in (("2026-07-01", "office"), ("2026-10-01", "office")):
            conn.execute(text("INSERT INTO encounters (encounter_id, patient_id, encounter_date, encounter_type) "
                              "VALUES (gen_random_uuid(), '00000000-0000-0000-0000-000000000001', :d, :k)"),
                         {"d": day, "k": kind})
    df, latest = drift.load_labelled(date(2026, 8, 21), engine=pg_db.sync)
    assert latest == date(2026, 10, 1) and len(df) == 1 and int(df["er_visit_30d"].iloc[0]) == 1
    assert drift.label_window_closed("er_visit_30d", date(2026, 8, 21), latest)
    assert not drift.label_window_closed("care_need_90d", date(2026, 8, 21), latest)
