"""Shared fixtures for integration tests."""

from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from starlette.testclient import TestClient

import app.data.database_pg as _db_mod

ALL_DEMO_ACCOUNTS = ("admin,physician,dr.patel,nurse,rn.williams,coordinator,pharmacist,ph.chen,"
                     "patient1,patient2,patient3")


@pytest.fixture(autouse=True)
def _demo_accounts_act_as_their_role(monkeypatch):
    """Most tests use the demo logins as stand-ins for each role, so they act with their full role here.

    Tests of the demo restriction itself set DEMO_FULL_ROLE to the accounts they need.
    """
    import app.services.auth as auth
    monkeypatch.setattr(auth.settings, "demo_full_role", ALL_DEMO_ACCOUNTS)


@pytest.fixture(autouse=True)
def _care_team_lookups(monkeypatch):
    """The database is mocked, so the PC-R1 lookups are too: by default every staff account is on every
    patient's care team and recommendations belong to patient ...001. tests/test_visibility.py replaces
    these with a real care-team map to check scoping."""
    monkeypatch.setattr(_db_mod, "care_team_has", AsyncMock(return_value=True))
    monkeypatch.setattr(_db_mod, "account_patient_id", AsyncMock(return_value=None))
    monkeypatch.setattr(_db_mod, "recommendation_patient_id",
                        AsyncMock(return_value="00000000-0000-0000-0000-000000000001"))
    monkeypatch.setattr(_db_mod, "patient_id_for_mrn", AsyncMock(return_value=None))
    monkeypatch.setattr("app.main.patient_mrn", AsyncMock(return_value=None))
    monkeypatch.setattr("app.main.get_upcoming_visits", AsyncMock(return_value=[]))
    monkeypatch.setattr("app.main.get_patient_refills", AsyncMock(return_value=[]))
    monkeypatch.setattr("app.main.ensure_care_team", AsyncMock())


@pytest.fixture()
def client():
    """TestClient with mocked database and model loading."""
    _db_mod._async_engine = None
    _db_mod._async_session_factory = None
    _db_mod._sync_engine = None
    _db_mod._sync_session_factory = None

    with (
        patch("app.main.init_db", new_callable=AsyncMock),
        patch("app.main.close_db", new_callable=AsyncMock),
        patch("app.main.load_models"),
        patch.object(_db_mod, "get_async_engine", return_value=MagicMock()),
        patch.object(_db_mod, "get_async_session_factory", return_value=MagicMock()),
    ):
        from app.main import app

        app.state.limiter.reset()
        with TestClient(app) as c:
            yield c

    _db_mod._async_engine = None
    _db_mod._async_session_factory = None


@pytest.fixture()
def admin_token(client):
    """JWT token for admin user."""
    resp = client.post("/auth/login", json={"username": "admin", "password": "admin"})
    return resp.json()["token"]


@pytest.fixture()
def physician_token(client):
    """JWT token for physician user."""
    resp = client.post("/auth/login", json={"username": "physician", "password": "physician"})
    return resp.json()["token"]


@pytest.fixture()
def nurse_token(client):
    """JWT token for nurse user."""
    resp = client.post("/auth/login", json={"username": "nurse", "password": "nurse"})
    return resp.json()["token"]


def auth_header(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@contextmanager
def decision_store(status: str = "pending", result: dict | None = None, flags: dict | None = None):
    """A decision on the mocked database: one recommendation in `status`, these open flags, and the write.

    Yields the mocked database_pg.action_scheduling_recommendation."""
    action = AsyncMock(return_value=result or {"recommendation_id": "r", "status": "approved"})
    with patch("app.services.approvals.get_recommendation", new=AsyncMock(return_value={"status": status})), \
            patch("app.services.approvals.open_flags_for", new=AsyncMock(return_value=flags or {})), \
            patch("app.services.approvals.resolve_open_flags", new=AsyncMock(return_value=len(flags or {}))), \
            patch.object(_db_mod, "action_scheduling_recommendation", new=action):
        yield action
