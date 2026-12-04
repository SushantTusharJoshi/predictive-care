"""NFR-4.2.1: the simulated wearables feed, read only (app/routers/wearables.py), on the mocked database.

Same people as vitals: physician and nurse (care team), the patient's own record, the admin de-identified (MRN,
summary only); every other role 403. Every reading is labelled simulated and names its device source.
"""
from unittest.mock import AsyncMock

import pytest

import app.data.database_pg as db
from app.routers import wearables
from tests.conftest import auth_header, login

PID = "00000000-0000-0000-0000-0000000000b1"
OTHER = "00000000-0000-0000-0000-0000000000b2"
MRN = "PC-0000042"
ROWS = [{"day": "2026-12-01", "steps": 4000, "resting_hr": 70, "sleep_hours": 6.5, "source": "simulated",
         "simulated": True},
        {"day": "2026-12-02", "steps": 6000, "resting_hr": 66, "sleep_hours": 7.5, "source": "simulated",
         "simulated": True}]


@pytest.fixture()
def fakes(monkeypatch):
    monkeypatch.setattr(db, "account_patient_id", AsyncMock(return_value=PID))
    monkeypatch.setattr(db, "patient_id_for_mrn", AsyncMock(side_effect=lambda m: PID if m == MRN else None))
    monkeypatch.setattr(db, "patient_mrn", AsyncMock(return_value=MRN))
    audit = AsyncMock()
    monkeypatch.setattr(db, "log_audit", audit)
    read = AsyncMock(return_value=[dict(r) for r in ROWS])
    monkeypatch.setattr(wearables, "readings", read)
    return audit, read


def _get(http, user: str, ref: str = PID, days: int | None = None):
    token = login(http, user).json()["token"]
    query = f"?days={days}" if days is not None else ""
    return http.get(f"/patients/{ref}/wearables{query}", headers=auth_header(token))


@pytest.mark.parametrize("user", ["physician", "nurse", "patient1"])
def test_clinicians_and_the_patient_get_every_reading_labelled_simulated(client, fakes, user):
    audit, read = fakes
    resp = _get(client, user)
    assert resp.status_code == 200
    body = resp.json()
    assert body["label"] == "Simulated wearable data" and body["simulated"] is True and body["days"] == 30
    assert body["patient_id"] == PID and body["readings"] == ROWS
    assert all(r["simulated"] is True and r["source"] == "simulated" for r in body["readings"])
    assert body["sources"] == [{"source": "simulated", "device": "Simulated wearable feed (no real device is connected)"}]
    assert body["summary"] == {"days_with_data": 2, "mean_steps": 5000, "mean_resting_hr": 68.0,
                               "mean_sleep_hours": 7.0}
    assert read.await_args.args == (PID, 30)
    assert audit.await_args.args[2] == "view_wearables"
    assert audit.await_args.kwargs["details"] == {"days": 30, "rows": 2}


def test_the_90_day_window(client, fakes):
    _, read = fakes
    assert _get(client, "physician", days=90).json()["days"] == 90
    assert read.await_args.args == (PID, 90)


@pytest.mark.parametrize("days", [0, 7, 31, 365])
def test_other_windows_are_refused(client, fakes, days):
    _, read = fakes
    assert _get(client, "physician", days=days).status_code == 422
    read.assert_not_awaited()


def test_admin_is_de_identified_summary_only(client, fakes):
    resp = _get(client, "admin", ref=MRN)
    assert resp.status_code == 200
    body = resp.json()
    assert body["mrn"] == MRN and "patient_id" not in body and "readings" not in body
    assert PID not in resp.text and "2026-12-0" not in resp.text     # no internal id, no dates
    assert body["summary"]["days_with_data"] == 2 and body["label"] == "Simulated wearable data"


def test_admin_by_uuid_is_refused(client, fakes):
    _, read = fakes
    assert _get(client, "admin", ref=PID).status_code == 403
    read.assert_not_awaited()


@pytest.mark.parametrize("user", ["pharmacist", "coordinator"])
def test_other_roles_are_refused(client, fakes, user):
    _, read = fakes
    assert _get(client, user).status_code == 403
    read.assert_not_awaited()


def test_a_patient_cannot_read_another_patient(client, fakes):
    _, read = fakes
    assert _get(client, "patient1", ref=OTHER).status_code == 403
    read.assert_not_awaited()


def test_off_team_clinician_is_refused(client, fakes, monkeypatch):
    _, read = fakes
    monkeypatch.setattr(db, "care_team_has", AsyncMock(return_value=False))
    assert _get(client, "nurse").status_code == 403
    read.assert_not_awaited()


def test_no_token_is_401(client, fakes):
    assert client.get(f"/patients/{PID}/wearables").status_code == 401


def test_only_listed_roles_open_the_route():
    # an explicit list, so a role added later (a caregiver, say) is refused until someone adds it here
    assert wearables.WEARABLE_ROLES == ["physician", "nurse", "patient", "admin"]


def test_no_rows_is_an_empty_labelled_answer(client, fakes):
    _, read = fakes
    read.return_value = []
    body = _get(client, "physician").json()
    assert body["readings"] == [] and body["summary"]["days_with_data"] == 0 and body["summary"]["mean_steps"] is None
    assert body["label"] == "Simulated wearable data" and body["sources"][0]["source"] == "simulated"


def test_there_is_no_ingest_route():
    # README: a real device feed is out of scope, so the API reads wearable_daily and never writes it
    from app.main import app
    routes = [r for r in app.routes if "wearable" in getattr(r, "path", "")]
    assert [(r.path, sorted(r.methods)) for r in routes] == [("/patients/{patient_id}/wearables", ["GET"])]
