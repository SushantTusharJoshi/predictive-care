"""Patient allergies (app/routers/allergies.py, app/data/allergies_store.py) on the mocked database.

Who may record and correct is in the role matrix (tests/test_role_matrix.py WRITES and CORRECTIONS); here: the
body rules, the source of an entry, ids-only audit rows, the admin never getting the field, the sign-up field,
the recorded-allergy prescription rule and lab reference ranges in the patient record.
"""
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from starlette.testclient import TestClient

import app.data.database_pg as db
from app.data import allergies_store as store
from app.ml.rx.rules import classify_rules, with_recorded_allergies
from app.services import visibility as vis
from app.services.signup_profile import validate_profile
from tests.conftest import auth_header

PID = "00000000-0000-0000-0000-0000000000a1"


@pytest.fixture()
def fakes(monkeypatch):
    monkeypatch.setattr(db, "account_patient_id", AsyncMock(return_value=PID))
    monkeypatch.setattr(db, "care_team_has", AsyncMock(return_value=True))
    audit = AsyncMock()
    monkeypatch.setattr(db, "log_audit", audit)
    add = AsyncMock(return_value={"allergy_id": 5})
    monkeypatch.setattr(store, "add", add)
    monkeypatch.setattr(store, "mark_entered_in_error", AsyncMock(return_value=False))
    return audit, add


def _post(http, role_user: str, body: dict, path=f"/patients/{PID}/allergies"):
    token = http.post("/auth/login", json={"username": role_user, "password": role_user}).json()["token"]
    return http.post(path, json=body, headers=auth_header(token))


def test_clinician_entry_is_clinician_sourced_and_audited_by_id(client, fakes):
    audit, add = fakes
    resp = _post(client, "nurse", {"substance": "  Penicillin ", "reaction": "Hives", "severity": "severe"})
    assert resp.status_code == 201 and resp.json() == {"allergy_id": 5, "status": "recorded"}
    assert add.await_args.kwargs == {"source": "clinician", "role": "nurse", "substance": "Penicillin",
                                     "reaction": "Hives", "severity": "severe", "no_known_allergies": False}
    assert audit.await_args.kwargs["details"] == {"allergy_id": 5, "status": "recorded"}
    assert "Penicillin" not in repr(audit.await_args) and "Hives" not in repr(audit.await_args)


def test_patient_entry_is_patient_sourced(client, fakes):
    _, add = fakes
    assert _post(client, "patient1", {"substance": "Latex"}).status_code == 201
    assert add.await_args.kwargs["source"] == "patient"


@pytest.mark.parametrize("body", [{}, {"substance": "   "}, {"substance": "<script>"}, {"substance": "x" * 101},
                                  {"substance": "Latex", "severity": "fatal"},
                                  {"no_known_allergies": True, "substance": "Latex"}])
def test_invalid_bodies_are_refused(client, fakes, body):
    assert _post(client, "physician", body).status_code == 422
    fakes[1].assert_not_awaited()


def test_no_known_allergies_conflicts_with_a_recorded_allergy(client, fakes, monkeypatch):
    monkeypatch.setattr(store, "add", AsyncMock(side_effect=store.Conflict()))
    assert _post(client, "pharmacist", {"no_known_allergies": True}).status_code == 409


def test_entered_in_error_of_an_unknown_entry_is_404(client, fakes):
    assert _post(client, "physician", {}, path=f"/patients/{PID}/allergies/99/entered-in-error").status_code == 404


def test_admin_and_coordinator_never_get_the_allergies_field():
    record = {"patient_id": PID, "mrn": "PC-0000101", "allergies": [{"substance": "Penicillin"}]}
    for role in ("admin", "coordinator"):
        assert "allergies" not in vis.redact_record(record, role)
    for role in ("physician", "nurse", "pharmacist", "patient"):
        assert vis.redact_record(record, role)["allergies"] == record["allergies"]


# ---------- sign-up ----------

def test_signup_allergies_are_optional_split_and_validated():
    assert validate_profile({})[0].allergies is None
    clean, errors = validate_profile({"allergies": " penicillin,  latex , ,penicillin"})
    assert not errors and clean.allergies == ("penicillin", "latex")
    assert "allergies" in validate_profile({"allergies": "peanut; <b>"})[1]
    assert "allergies" in validate_profile({"allergies": ",".join(f"a{i}" for i in range(11))})[1]


def test_signup_route_saves_allergies_as_patient_entries(monkeypatch):
    from fastapi import FastAPI

    from app.routers import onboarding as routes

    service = SimpleNamespace(complete_signup=AsyncMock(return_value=SimpleNamespace(
        ok=True, username="new@example.org", patient_id=PID, mrn="PC-0000009", verification_id="v1",
        audit=lambda: {})))
    add_many = AsyncMock(return_value=[1, 2])
    monkeypatch.setattr(store, "add_many", add_many)
    audit = AsyncMock()
    monkeypatch.setattr(db, "log_audit", audit)
    api = FastAPI()
    api.include_router(routes.router)
    routes.set_onboarding_service(service)
    try:
        r = TestClient(api).post("/onboarding/complete", json={"token": "A" * 43, "password": "correct-horse-battery",
                                                               "allergies": "Penicillin, Latex"})
    finally:
        routes.set_onboarding_service(None)
    assert r.status_code == 200 and r.json()["allergies_saved"] is True
    assert add_many.await_args.args == (PID, ["Penicillin", "Latex"])
    assert add_many.await_args.kwargs == {"source": "patient", "role": "patient"}
    assert "Penicillin" not in repr(audit.await_args_list)


# ---------- prescription rules ----------

FIELDS = {"drug_name": "atorvastatin", "strength": "20 mg", "dose": "1 tablet", "frequency": "once_daily",
          "date": "2026-11-01", "allergies": "none known"}


def test_recorded_allergy_conflicts_with_the_drug():
    label, reasons = with_recorded_allergies("valid", ["all checks passed"], "atorvastatin", ["Latex", "Statins"])
    assert label == "needs_clarification"
    assert reasons == ["recorded allergy 'Statins' conflicts with atorvastatin (statin)"]
    # a higher-priority label stays, with the reason added
    assert with_recorded_allergies("expired", ["old"], "atorvastatin", ["statin"])[0] == "expired"
    assert with_recorded_allergies("valid", ["all checks passed"], "atorvastatin", ["Latex"]) == (
        "valid", ["all checks passed"])


def test_classify_rules_reads_recorded_allergies_too():
    ref = date(2026, 11, 15)
    assert classify_rules(FIELDS, ref)[0] == "valid"
    label, reasons = classify_rules(FIELDS, ref, recorded_allergies=["statins"])
    assert label == "needs_clarification" and any("recorded allergy 'statins'" in r for r in reasons)


# ---------- lab reference ranges ----------

def test_lab_rows_carry_their_stored_reference_range():
    lab = SimpleNamespace(lab_id=1, test_name="HbA1c", value=7.2, unit="%", flag=None, lab_date=date(2026, 11, 1),
                          reference_low=4.0, reference_high=5.6)
    row = db._lab_dict(lab)
    assert (row["reference_low"], row["reference_high"]) == (4.0, 5.6)
    none = db._lab_dict(SimpleNamespace(**{**vars(lab), "reference_low": None, "reference_high": None}))
    assert (none["reference_low"], none["reference_high"]) == (None, None)   # the page says "Not supplied"
