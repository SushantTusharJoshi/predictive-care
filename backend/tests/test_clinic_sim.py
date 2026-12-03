"""The simulated clinic (app/sim): seeded draws, the drift schedule, the ground truth and its independence from the
model, and how the drift report and the monitor summary show it. No database here; tests/test_clinic_sim_pg.py runs
the simulator on Postgres."""
import ast
import subprocess
import sys
import uuid
from datetime import date
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from app.data import rearrange_outcomes as ro
from app.sim import clinic, draws, truth

SIM_DIR = Path(__file__).resolve().parents[1] / "app" / "sim"


class TestDraws:
    def test_a_patients_draw_does_not_depend_on_the_other_patients(self):
        ids = [uuid.UUID(int=i * 7919 + 1) for i in range(50)]
        keys = draws.patient_keys(ids)
        everyone = draws.uniform(1, "dose", date(2026, 9, 1), keys)
        some = draws.uniform(1, "dose", date(2026, 9, 1), keys[[40, 3, 17]])
        assert np.array_equal(some, everyone[[40, 3, 17]])
        assert np.array_equal(everyone, draws.uniform(1, "dose", date(2026, 9, 1), keys))   # same day again
        assert not np.array_equal(everyone, draws.uniform(1, "dose", date(2026, 9, 2), keys))
        assert not np.array_equal(everyone, draws.uniform(2, "dose", date(2026, 9, 1), keys))
        assert not np.array_equal(everyone, draws.uniform(1, "latency", date(2026, 9, 1), keys))

    def test_ranges(self):
        keys = draws.patient_keys([uuid.UUID(int=i + 1) for i in range(20000)])
        u = draws.uniform(3, "u", date(2026, 9, 1), keys)
        assert u.min() >= 0 and u.max() < 1 and abs(u.mean() - 0.5) < 0.01
        z = draws.normal(3, "z", date(2026, 9, 1), keys)
        assert abs(z.mean()) < 0.03 and abs(z.std() - 1) < 0.03
        k = draws.integers(3, "k", date(2026, 9, 1), keys, -3, 10)
        assert k.min() == -3 and k.max() == 10

    def test_row_ids_are_stable_version_8_uuids(self):
        keys = draws.patient_keys([uuid.UUID(int=5), uuid.UUID(int=6)])
        a = draws.row_ids(1, "encounter", date(2026, 9, 1), keys)
        assert a == draws.row_ids(1, "encounter", date(2026, 9, 1), keys)
        assert a != draws.row_ids(1, "encounter", date(2026, 9, 2), keys)
        assert all(i.version == 8 and i.variant == uuid.RFC_4122 for i in a)


class TestDriftSchedule:
    def test_the_id_scheme_is_frozen(self):
        """app.sim.provenance recognises seeded-ids days by recomputing ids: these values must never change
        (a change needs a new draws.ID_SCHEME)."""
        assert draws.ID_SCHEME == 1
        assert draws.ID_STREAM == {"adherence_events": "adherence", "encounters": "encounter", "vitals": "vital",
                                   "pharmacy_refills": "refill"}
        keys = draws.patient_keys(["0f6c1a2e-3b4d-4c5e-8f60-718293a4b5c6"])
        assert int(keys[0]) == 9226868125887756696
        assert int(clinic._name_key("metformin")) == 16729873783553670341
        refill_keys = keys ^ clinic._name_key("metformin")
        day = date(2026, 9, 1)
        expected = {"adherence_events": "a4cdecf6-d659-8d1b-ba2e-ee033e4fbb62",
                    "encounters": "630de3d6-7e29-886f-aabc-6f9c5da077c4",
                    "vitals": "b8f78b16-5c60-8c9a-a245-591aff17f5c6",
                    "pharmacy_refills": "dd889c9e-5706-8a7f-95b8-02b686847a0b"}
        for table, stream in draws.ID_STREAM.items():
            k = refill_keys if table == "pharmacy_refills" else keys
            got = draws.row_ids(20261202, stream, day, k, 1 if table == "adherence_events" else 0)[0]
            assert str(got) == expected[table], table

    def test_seasonal_dip_is_zero_at_the_data_end_and_deepest_at_the_low(self):
        d = clinic.Drift()
        assert clinic.seasonal_dip(date(2026, 8, 22), d) == 0.0           # 125 days before 25 December
        assert clinic.seasonal_dip(date(2026, 12, 25), d) == pytest.approx(0.10)
        assert 0 < clinic.seasonal_dip(date(2026, 12, 2), d) < 0.10
        assert clinic.seasonal_dip(date(2027, 1, 10), d) == pytest.approx(clinic.seasonal_dip(date(2026, 12, 9), d))

    def test_scale_zero_turns_every_drift_term_off(self):
        off = clinic.Drift(scale=0)
        assert clinic.seasonal_dip(date(2026, 12, 25), off) == 0.0
        assert clinic.decline(date(2027, 8, 22), date(2026, 8, 22), off) == 0.0
        assert clinic.decline(date(2027, 8, 22), date(2026, 8, 22), clinic.Drift()) == pytest.approx(0.03)
        assert clinic.decline(date(2026, 8, 22), date(2026, 8, 22), clinic.Drift()) == 0.0


def _risk_frame(n=400, seed=3):
    rng = np.random.default_rng(seed)
    conds = list(ro.CONDITION_WEIGHTS)
    return pd.DataFrame({
        "patient_id": [str(uuid.UUID(int=i + 1)) for i in range(n)],
        "age": rng.integers(18, 90, n), "bmi": rng.normal(27, 5, n), "smoker": rng.integers(0, 2, n),
        "n_sdoh_risks": rng.integers(0, 4, n), "adherence_rate_90d": rng.uniform(20, 100, n),
        "adherence_rate_1y_ago": rng.uniform(20, 100, n),
        "conditions": [list(rng.choice(conds, rng.integers(0, 3), replace=False)) for _ in range(n)]})


class TestTruth:
    def test_hidden_risk_is_the_planted_rule_plus_the_new_sdoh_factors(self):
        f = _risk_frame()
        planted = ro.planted_risk(f).to_numpy()
        assert np.allclose(truth.hidden_risk(f, np.zeros(len(f))), planted)
        assert np.allclose(truth.hidden_risk(f, np.full(len(f), 2)), planted + 2 * ro.SDOH_WEIGHT)

    def test_tau_reproduces_the_acute_share_and_risk_raises_the_chance(self):
        risk = truth.hidden_risk(_risk_frame(), np.zeros(400))
        w = np.random.default_rng(1).uniform(0.002, 0.02, len(risk))
        tau = truth.solve_tau(risk, w, 1 / 3)
        q = truth.threshold_probability(risk, tau)
        assert np.average(q, weights=w) == pytest.approx(1 / 3, abs=1e-4)
        order = np.argsort(risk)
        assert np.all(np.diff(q[order]) >= 0) and q[order[-1]] > q[order[0]]

    def test_the_draw_matches_the_rearrangements_gumbel_threshold(self):
        # P(strength x r + Gumbel > tau), checked by sampling the Gumbel noise rearrange_outcomes uses
        rng = np.random.default_rng(0)
        g = ro._gumbel(rng, 400_000)
        for r, tau in ((1.0, 2.0), (3.0, 4.5)):
            assert np.mean(ro.STRENGTH * r + g > tau) == pytest.approx(
                float(truth.threshold_probability(np.array([r]), tau)[0]), abs=3e-3)


class TestIndependentOfTheModel:
    def test_app_sim_imports_nothing_from_the_model_or_the_api(self):
        for path in SIM_DIR.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                         else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
                for name in names:
                    assert not name.startswith(("app.ml", "app.main", "app.routers")), f"{path.name}: {name}"

    def test_running_the_simulator_loads_no_model_code(self):
        code = ("import sys, app.sim.clinic, app.sim.truth; "
                "print(sorted(m for m in sys.modules if m.startswith(('app.ml', 'app.main'))))")
        out = subprocess.run([sys.executable, "-c", code], cwd=SIM_DIR.parents[1], capture_output=True, text=True,
                             check=True)
        assert out.stdout.strip() == "[]"


class TestReported:
    def test_the_drift_report_says_which_rows_are_simulated(self):
        import app.main as m
        from app.ml import drift, feedback

        sim = {"active": True, "origin": "2026-08-22", "first_day": "2026-08-22", "last_day": "2026-12-02",
               "days": 103, "drift": {"scale": 1.0}, "rows": {"encounters": 10}}
        with (patch.object(clinic, "status", return_value=sim),
              patch.object(feedback, "load_overrides", return_value=pd.DataFrame(columns=feedback.COLUMNS)),
              patch.object(drift, "storage_section", return_value={"storage": None}),
              patch.dict(m.DRIFT_BASELINE, clear=True)):    # no baseline: the report stops before the live load
            report = m._drift_report()
        assert report["simulation"] == sim

    def test_a_failed_status_query_never_breaks_the_report(self):
        with patch.object(clinic, "status", side_effect=RuntimeError("refused")):
            assert clinic.status_section(engine=object()) == {
                "simulation": None, "simulation_reason": "status query failed (RuntimeError)"}

    def test_the_monitor_summary_names_the_simulated_days(self, tmp_path):
        from tests.test_monitor_workflow import _outputs, _report

        report = {**_report("ok", [], False), "simulation": {
            "active": True, "origin": "2026-08-22", "first_day": "2026-08-22", "last_day": "2026-12-02", "days": 103,
            "drift": {"scale": 1.0}}}
        assert _outputs(tmp_path, report)["status"] == "ok"
        summary = (tmp_path / "summary.md").read_text()
        assert "Simulated clinic (app/sim/clinic.py): 103 days simulated, 2026-08-22 to 2026-12-02" in summary
        assert "Live rows dated from 2026-08-22 on are simulated" in summary

    def test_no_simulation_no_line(self, tmp_path):
        from tests.test_monitor_workflow import _outputs, _report

        _outputs(tmp_path, _report("ok", [], False))
        assert "Simulated clinic" not in (tmp_path / "summary.md").read_text()


class _Engine:
    def __init__(self, url):
        from sqlalchemy import make_url
        self.url = make_url(url)


LOCAL_DB, REMOTE_DB = "postgresql://ci@localhost:5432/ci", "postgresql://u@db.example.test:5432/pc"


@pytest.mark.parametrize("env,railway,url", [
    ("production", "", LOCAL_DB), ("Production", "", LOCAL_DB), ("prod", "", LOCAL_DB), ("PROD", "", LOCAL_DB),
    ("test", "production", LOCAL_DB), ("test", "Production", LOCAL_DB), ("", "", REMOTE_DB),
    ("development", "", REMOTE_DB)])
def test_production_or_a_remote_database_needs_the_explicit_switch(monkeypatch, env, railway, url):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "environment", env or "development")
    monkeypatch.setenv("ENVIRONMENT", env) if env else monkeypatch.delenv("ENVIRONMENT", raising=False)
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_NAME", railway)
    monkeypatch.delenv("CLINIC_SIM_ENABLED", raising=False)
    with pytest.raises(SystemExit, match="CLINIC_SIM_ENABLED=true"):
        clinic._production_guard(_Engine(url))
    monkeypatch.setenv("CLINIC_SIM_ENABLED", "true")
    clinic._production_guard(_Engine(url))


@pytest.mark.parametrize("url", [LOCAL_DB, "postgresql://ci@127.0.0.1/ci", "postgresql://ci@[::1]/ci",
                                 "postgresql:///ci"])
def test_a_local_database_outside_production_needs_nothing(monkeypatch, url):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "environment", "test")
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.delenv("RAILWAY_ENVIRONMENT_NAME", raising=False)
    monkeypatch.delenv("CLINIC_SIM_ENABLED", raising=False)
    clinic._production_guard(_Engine(url))


def test_the_command_line_runs_the_guard_before_writing(monkeypatch):
    monkeypatch.delenv("CLINIC_SIM_ENABLED", raising=False)
    with (patch.object(clinic, "advance") as advance, pytest.raises(SystemExit, match="not this machine")):
        clinic.main(["daily"], engine=_Engine(REMOTE_DB))
    advance.assert_not_called()


def test_the_default_end_is_yesterday_and_today_is_refused():
    with pytest.raises(SystemExit, match="only days before today"):
        clinic.advance(object(), to=date(2026, 12, 2), today=date(2026, 12, 2))
    with patch.object(clinic, "ensure_schema", side_effect=RuntimeError("reached the database")), \
            pytest.raises(RuntimeError):
        clinic.advance(object(), today=date(2026, 12, 2))    # the default end (yesterday) is accepted
