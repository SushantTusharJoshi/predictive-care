"""Per-patient data sufficiency (app.ml.sufficiency).

"Not enough data" is only for a patient who truly lacks data in the model's feature window,
never a rule for a group: signup patients are scored once they have data. The database is a
small in-memory fake that answers the three serving queries from per-patient event dates, so
get_patient_feature_status, the rule and the prediction payload all run for real.
"""
import asyncio
import uuid
from contextlib import asynccontextmanager
from datetime import date, timedelta
from unittest.mock import patch

import pytest

import app.data.database_pg as db
from app.ml import sufficiency as suff
from app.ml import train as tr

DATA_AS_OF = date(2026, 3, 31)   # the synthetic data's latest encounter
TODAY = date(2026, 11, 28)


class FakeDb:
    """patients: pid -> {source, age}; events: pid -> {"adherence"|"encounters"|"vitals": [dates]}."""

    def __init__(self):
        self.patients: dict[str, dict] = {}
        self.events: dict[str, dict[str, list[date]]] = {}

    def add(self, *, source="synthetic", age=None, **events) -> str:
        pid = str(uuid.uuid4())
        self.patients[pid] = {"source": source, "age": age}
        self.events[pid] = {k: list(events.get(k, [])) for k in ("adherence", "encounters", "vitals")}
        return pid

    def _row(self, pid: str, idx: date) -> dict | None:
        if pid not in self.patients:
            return None
        ev = self.events[pid]
        adh = [d for d in ev["adherence"] if idx - timedelta(days=365) <= d < idx]
        row = {c: 0 for c in tr.FEATURE_COLS if c != "adherence_trend"}
        row.update(age=self.patients[pid]["age"], bmi=25.0, avg_response_latency=30, avg_sbp=120, avg_hr=75,
                   adherence_rate_90d=100.0 if adh else 0, adherence_archetype="unknown",
                   er_visits_1y=0, refills_6m=0, n_adherence_window=len(adh),
                   n_encounters_before=sum(d < idx for d in ev["encounters"]),
                   n_vitals_before=sum(d < idx for d in ev["vitals"]))
        return row

    def session(self):
        fake = self

        class Result:
            def __init__(self, scalar=None, row=None):
                self._scalar, self._row = scalar, row

            def scalar(self):
                return self._scalar

            def mappings(self):
                return self

            def first(self):
                return self._row

        class Session:
            async def execute(self, stmt, params=None):
                sql = str(stmt)
                if sql == db._DATA_AS_OF_SQL:
                    return Result(scalar=DATA_AS_OF)
                if sql == db._OWN_LATEST_SQL:
                    p = fake.patients.get(params["pid"])
                    if not p or p["source"] != "signup":
                        return Result(scalar=None)
                    ev = fake.events[params["pid"]]
                    return Result(scalar=max(ev["adherence"] + ev["encounters"], default=None))
                assert sql == db.serving_features_sql()
                return Result(row=fake._row(params["pid"], params["idx"]))

        @asynccontextmanager
        async def factory():
            yield Session()
        return factory


@pytest.fixture
def fake(monkeypatch):
    f = FakeDb()
    monkeypatch.setattr(db, "get_session", f.session())
    return f


SCORE = {"er_visit_30d": {"probability": 0.31, "risk_level": "low"}}


def _predictions(pid: str) -> dict:
    import app.main as m
    with patch("app.main._predict_with_shap", return_value=SCORE) as predict:
        out = asyncio.run(m._predictions_or_reason(pid))
    return {"out": out, "features": predict.call_args.args[0] if predict.called else None}


# --- the rule ---

class TestRule:
    def test_activity_and_measurement_is_enough(self):
        assert suff.insufficiency_reason({"n_adherence_window": 3, "age": None}) is None
        assert suff.insufficiency_reason({"n_encounters_before": 1, "age": 70}) is None
        assert suff.insufficiency_reason({"n_encounters_before": 1, "n_vitals_before": 2}) is None

    def test_no_adherence_and_no_encounter_is_not_enough(self):
        assert suff.insufficiency_reason({"age": 70, "n_vitals_before": 5}) == suff.NO_ACTIVITY
        assert suff.insufficiency_reason({}) == suff.NO_ACTIVITY

    def test_all_measured_inputs_missing_is_not_enough(self):
        # one encounter but no age, no doses and no vitals: every numeric input would be a default
        assert suff.insufficiency_reason({"n_encounters_before": 1, "age": None}) == suff.NO_MEASUREMENTS

    def test_rule_does_not_look_at_source(self):
        row = {"n_adherence_window": 2, "age": 50}
        assert suff.insufficiency_reason({**row, "source": "signup"}) is None


# --- end to end through the serving path ---

def test_synthetic_patient_with_data_gets_a_score(fake):
    pid = fake.add(age=67, adherence=[DATA_AS_OF - timedelta(days=d) for d in range(1, 30)],
                   encounters=[DATA_AS_OF], vitals=[DATA_AS_OF - timedelta(days=10)])
    res = _predictions(pid)
    assert res["out"] == SCORE
    assert res["features"]["adherence_rate_90d"] == 100.0


def test_synthetic_patient_without_data_is_insufficient_too(fake):
    pid = fake.add(age=67)
    assert _predictions(pid)["out"] == {"status": "insufficient_data", "reason": suff.NO_ACTIVITY}


def test_signup_patient_without_data_is_insufficient(fake):
    pid = fake.add(source="signup", age=None)
    res = _predictions(pid)
    assert res["out"] == {"status": "insufficient_data", "reason": suff.NO_ACTIVITY}
    assert res["features"] is None


def test_signup_patient_given_adherence_events_gets_a_score(fake):
    # doses logged this month, long after the synthetic data's latest encounter
    pid = fake.add(source="signup", age=None, adherence=[TODAY - timedelta(days=d) for d in range(1, 8)])
    res = _predictions(pid)
    assert res["out"] == SCORE
    assert res["features"]["adherence_rate_90d"] == 100.0


def test_unknown_patient_is_404(fake):
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as err:
        _predictions(str(uuid.uuid4()))
    assert err.value.status_code == 404


def test_get_patient_features_is_none_for_insufficient(fake):
    pid = fake.add(source="signup")
    assert asyncio.run(db.get_patient_features(pid)) is None
    assert asyncio.run(db.get_patient_feature_status(pid)) == (None, suff.NO_ACTIVITY)


def test_training_still_excludes_signup_patients():
    assert tr.SIGNUP_EXCLUSION in tr.POSTGRES_SQL
