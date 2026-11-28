"""Sign-up profile: optional field validation (service and route), and signup patients kept out of model data."""
import asyncio
from datetime import date, timedelta
from unittest.mock import AsyncMock

import pandas as pd
import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from app.services.signup_profile import NAME_MAX, VISIT_TYPES, validate_profile

TODAY = date(2026, 11, 28)


def errors_for(**raw):
    return validate_profile(raw, today=TODAY)[1]


# --- every field is optional ---

def test_empty_profile_is_valid_and_all_null():
    clean, errors = validate_profile({}, today=TODAY)
    assert errors == {}
    assert all(v is None for v in clean.__dict__.values())
    assert validate_profile({"first_name": "  ", "phone": "", "visit_type": None}, today=TODAY)[1] == {}


# --- names ---

@pytest.mark.parametrize("name", ["Jo", "Mary Ann", "O'Neil", "Smith-Jones", "A" * NAME_MAX])
def test_valid_names(name):
    clean, errors = validate_profile({"first_name": f"  {name} ", "last_name": name}, today=TODAY)
    assert errors == {} and clean.first_name == name and clean.last_name == name


def test_name_too_long():
    assert set(errors_for(first_name="A" * (NAME_MAX + 1), last_name="B" * 51)) == {"first_name", "last_name"}


@pytest.mark.parametrize("name", ["J0rdan", "<script>", "Jo;", "Anna_", "-Anna", "Anné"])
def test_name_bad_characters(name):
    assert "first_name" in errors_for(first_name=name)


# --- date of birth ---

def test_dob_valid_and_age_limits():
    assert errors_for(date_of_birth="1960-02-29") == {}
    assert errors_for(date_of_birth=str(TODAY)) == {}
    assert errors_for(date_of_birth="1906-11-28") == {}  # exactly 120
    assert "date_of_birth" in errors_for(date_of_birth="1905-11-28")  # 121


@pytest.mark.parametrize("dob", ["2026-02-30", "not-a-date", "28/11/1990"])
def test_dob_not_a_real_date(dob):
    assert "date_of_birth" in errors_for(date_of_birth=dob)


def test_dob_in_the_future():
    assert "future" in errors_for(date_of_birth=str(TODAY + timedelta(days=1)))["date_of_birth"]


# --- phone ---

@pytest.mark.parametrize("phone", ["5551234", "+14155550100", "1" * 15])
def test_valid_phone(phone):
    assert errors_for(phone=phone) == {}


@pytest.mark.parametrize("phone", ["123456", "1" * 16, "555-1234", "+1 415 555 0100", "abc1234567", "++1234567"])
def test_bad_phone(phone):
    assert "phone" in errors_for(phone=phone)


# --- upcoming visit ---

def test_visit_valid_range():
    for vt in VISIT_TYPES:
        assert errors_for(visit_type=vt, visit_date=str(TODAY)) == {}
    assert errors_for(visit_type="specialist", visit_date=str(TODAY + timedelta(days=365))) == {}


def test_visit_date_in_the_past_or_too_far():
    assert "past" in errors_for(visit_type="telehealth", visit_date=str(TODAY - timedelta(days=1)))["visit_date"]
    assert "visit_date" in errors_for(visit_type="telehealth", visit_date=str(TODAY + timedelta(days=366)))


def test_visit_date_without_type_and_type_without_date():
    assert set(errors_for(visit_date=str(TODAY + timedelta(days=3)))) == {"visit_type"}
    assert set(errors_for(visit_type="primary_care")) == {"visit_date"}


def test_visit_type_outside_allowlist():
    assert "visit_type" in errors_for(visit_type="surgery", visit_date=str(TODAY))


# --- route: 422 with field names, nothing created ---

@pytest.fixture()
def api():
    from app.routers import onboarding as routes
    from app.services.email_sender import ConsoleEmailSender
    from tests.onboarding_fakes import make_service

    service, parts = make_service(sender=ConsoleEmailSender())
    app = FastAPI()
    app.include_router(routes.router)
    routes.set_onboarding_service(service)
    with TestClient(app) as c:
        yield c, parts
    routes.set_onboarding_service(None)


def _verified_token(c):
    r = c.post("/onboarding/start", json={"email": "new.person@example.org"})
    token = r.json()["verification_link"].split("token=", 1)[1]
    assert c.get("/onboarding/verify", params={"token": token}).status_code == 200
    return token


def test_route_returns_field_errors_and_creates_nothing(api):
    c, parts = api
    token = _verified_token(c)
    r = c.post("/onboarding/complete", json={"token": token, "password": "a-long-demo-password",
                                             "first_name": "J0", "phone": "12", "visit_date": "2000-01-01"})
    assert r.status_code == 422
    assert set(r.json()["errors"]) == {"first_name", "phone", "visit_date"}
    assert not parts["accounts"].by_email
    assert all(row["source"] == "synthetic" for row in parts["accounts"].patients.values())


def test_route_stores_valid_optional_fields(api):
    c, parts = api
    token = _verified_token(c)
    visit = str(date.today() + timedelta(days=7))
    r = c.post("/onboarding/complete", json={"token": token, "password": "a-long-demo-password",
                                             "first_name": "Ana", "last_name": "Diaz", "date_of_birth": "1990-05-01",
                                             "phone": "+14155550100", "visit_type": "telehealth",
                                             "visit_date": visit})
    assert r.status_code == 200, r.text
    (pid, row), = [(p, r) for p, r in parts["accounts"].patients.items() if r["source"] == "signup"]
    assert row["phone"] == "+14155550100" and row["date_of_birth"] == date(1990, 5, 1)
    assert parts["accounts"].visits == [{"patient_id": pid, "visit_type": "telehealth",
                                         "visit_date": date.fromisoformat(visit)}]


def test_profile_values_never_logged(api, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    c, _ = api
    token = _verified_token(c)
    c.post("/onboarding/complete", json={"token": token, "password": "a-long-demo-password", "first_name": "Zebulon",
                                         "last_name": "Quixote", "date_of_birth": "1971-03-04", "phone": "+19998887777"})
    text = caplog.text.lower()
    for value in ("zebulon", "quixote", "1971-03-04", "19998887777", "new.person@example.org"):
        assert value not in text


# --- signup patients are excluded from model data ---

def test_training_query_excludes_signup_patients():
    from app.ml import train as tr
    assert tr.SIGNUP_EXCLUSION in tr.POSTGRES_SQL
    assert "WHERE" in tr.POSTGRES_SQL.split(tr.SIGNUP_EXCLUSION)[0].rsplit("FROM patients p", 1)[1]


def test_serving_features_do_not_exclude_signup_patients():
    """The exclusion is about model data. Serving keeps signup patients and decides per patient
    (app.ml.sufficiency) whether there is enough data to score; see test_data_sufficiency."""
    import app.data.database_pg as db
    from app.ml import train as tr
    assert tr.SIGNUP_EXCLUSION not in db.serving_features_sql()
    assert "'signup'" not in db.serving_features_sql()


def test_drift_live_population_excludes_signup_patients(monkeypatch):
    from app.ml import drift
    from app.ml import train as tr

    seen = {}

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def execute(self, *a, **k):
            class R:
                def scalar(self):
                    return date(2026, 1, 1)
            return R()

    class Engine:
        def connect(self):
            return Conn()

    def fake_read_sql(sql, conn, params=None):
        seen["sql"] = str(sql)
        return pd.DataFrame({c: [0.0] for c in tr.FEATURE_COLS if c != "adherence_trend"}
                            | {"adherence_rate_90d": [0.0], "adherence_rate_1y_ago": [0.0], "patient_id": ["x"]})

    monkeypatch.setattr(tr.pd, "read_sql", fake_read_sql)
    drift.load_live(engine=Engine())
    assert tr.SIGNUP_EXCLUSION in seen["sql"]


def test_rearrangement_excludes_signup_patients():
    from app.data import rearrange_outcomes as ro
    assert "<> 'signup'" in ro._FEATURES_SQL and "<> 'signup'" in ro._ENCOUNTERS_SQL


def test_recommendation_seed_skips_signup_patients(monkeypatch):
    import app.data.database_pg as db
    from app.data import seed_recommendations as seed_mod

    class Model:
        threshold = 0.5

        def predict_proba(self, X):
            import numpy as np
            p = np.full(len(X), 0.9)
            return np.column_stack([1 - p, p])

        def shap_values(self, X):
            import numpy as np
            return np.zeros((len(X), X.shape[1]))

    frame = pd.DataFrame({"patient_id": ["synthetic-1", "signup-1"], "f": [1.0, 1.0],
                          "adherence_rate_90d": [50.0, 0.0], "n_sdoh_risks": [0.0, 0.0]})
    created = []
    monkeypatch.setattr(seed_mod, "signup_patient_ids", AsyncMock(return_value={"signup-1"}))
    monkeypatch.setattr(seed_mod, "pending_patient_ids", AsyncMock(return_value=set()))
    monkeypatch.setattr(db, "create_scheduling_recommendation", AsyncMock(side_effect=lambda pid, *a: created.append(pid)))
    out = asyncio.run(seed_mod.seed(10, frame=frame, models={"er_visit_30d": {"model": Model()}},
                                    feature_cols=["f"], today=TODAY))
    assert created == ["synthetic-1"] and out["candidates"] == 1


# --- an email that belongs to a staff account is treated as already linked ---

def test_staff_email_is_already_linked_and_start_sends_nothing(monkeypatch):
    from contextlib import asynccontextmanager

    import app.data.database_pg as db
    from app.data.patient_accounts import SqlPatientAccounts
    from app.services.email_sender import ConsoleEmailSender
    from tests.onboarding_fakes import RecordingSender, make_service

    staff = {"dr.new@example.org"}

    class Result:
        def __init__(self, hit):
            self.hit = hit

        def first(self):
            return ("x",) if self.hit else None

    class Session:
        async def execute(self, stmt):
            params = stmt.compile().params.values()
            return Result("staff_accounts" in str(stmt) and any(v in staff for v in params))

    @asynccontextmanager
    async def fake_session():
        yield Session()

    monkeypatch.setattr(db, "get_session", fake_session)
    accounts = SqlPatientAccounts()
    assert asyncio.run(accounts.is_email_linked("Dr.New@Example.org")) is True
    assert asyncio.run(accounts.is_email_linked("someone@example.org")) is False

    class StaffAware:
        async def is_email_linked(self, email):
            return await accounts.is_email_linked(email)

    sender = RecordingSender()
    service, parts = make_service(sender=sender, accounts=StaffAware())
    result = asyncio.run(service.start_signup("dr.new@example.org"))
    fresh = asyncio.run(make_service(sender=ConsoleEmailSender())[0].start_signup("fresh@example.org"))
    assert result.ok and result.status == "already_linked" and fresh.ok
    assert sender.sent == [] and parts["store"].rows == {}
