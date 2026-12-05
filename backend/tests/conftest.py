"""Shared fixtures for integration tests.

Postgres tests: mark them `@pytest.mark.postgres` (or `pytestmark = pytest.mark.postgres`). They run only when
PC_TEST_DATABASE_URL points at a throwaway Postgres (any driver in the URL; for example
postgresql://postgres@localhost:5432/postgres), and are skipped otherwise. The role in that URL must be able to
create databases: `pg_db` and `pg_fresh_url` create one per test and drop it afterwards, so tests never share
tables. CI runs them in the test-postgres job:

    PC_TEST_DATABASE_URL=postgresql://... python -m pytest tests/ -m postgres
"""

import asyncio
import os
import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from starlette.testclient import TestClient

import app.data.database_pg as _db_mod

ALL_DEMO_ACCOUNTS = ("admin,physician,dr.patel,nurse,rn.williams,coordinator,pharmacist,ph.chen,"
                     "patient1,patient2,patient3,caregiver1")

PG_URL = os.getenv("PC_TEST_DATABASE_URL", "")


def pytest_configure(config):
    config.addinivalue_line("markers", "postgres: needs a real Postgres (PC_TEST_DATABASE_URL); skipped without one")
    config.addinivalue_line("markers", "mfa_gate: real staff without a two-factor record are not enrolled "
                                       "(see _staff_personas_have_two_factor)")


def pytest_collection_modifyitems(config, items):
    if PG_URL:
        return
    skip = pytest.mark.skip(reason="set PC_TEST_DATABASE_URL to a throwaway Postgres to run")
    for item in items:
        if item.get_closest_marker("postgres"):
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def _demo_accounts_act_as_their_role(monkeypatch):
    """Most tests use the demo logins as stand-ins for each role, so they act with their full role here.

    Tests of the demo restriction itself set DEMO_FULL_ROLE to the accounts they need.
    """
    import app.services.auth as auth
    monkeypatch.setattr(auth.settings, "demo_full_role", ALL_DEMO_ACCOUNTS)


@pytest.fixture(autouse=True)
def _fresh_rate_limits():
    """Every route shares one limiter, also when a test mounts a router on its own FastAPI app, so each test
    starts with empty counts. The same for the per-username login failure counts."""
    from app.services.auth import login_failures
    from app.services.rate_limit import limiter

    limiter.reset()
    login_failures.reset()


@pytest.fixture(autouse=True)
def _no_diagnoses_lookup(monkeypatch, request):
    """FR-3.3.2: the follow-up route reads the patient's diagnoses for a specialty; the database is mocked, so by
    default the patient has none. tests/test_follow_up_specialty.py sets its own. Postgres tests keep the real one."""
    if request.node.get_closest_marker("postgres"):
        return
    monkeypatch.setattr("app.main.patient_diagnoses", AsyncMock(return_value=[]))


@pytest.fixture(autouse=True)
def _care_team_lookups(monkeypatch, request):
    """The database is mocked, so the PC-R1 lookups are too: by default every staff account is on every
    patient's care team and recommendations belong to patient ...001. tests/test_visibility.py replaces
    these with a real care-team map to check scoping. Postgres tests keep the real lookups."""
    if request.node.get_closest_marker("postgres"):
        return
    monkeypatch.setattr(_db_mod, "care_team_has", AsyncMock(return_value=True))
    monkeypatch.setattr(_db_mod, "account_patient_id", AsyncMock(return_value=None))
    monkeypatch.setattr(_db_mod, "recommendation_patient_id",
                        AsyncMock(return_value="00000000-0000-0000-0000-000000000001"))
    monkeypatch.setattr(_db_mod, "patient_id_for_mrn", AsyncMock(return_value=None))
    monkeypatch.setattr("app.main.patient_mrn", AsyncMock(return_value=None))
    monkeypatch.setattr("app.main.get_upcoming_visits", AsyncMock(return_value=[]))
    monkeypatch.setattr("app.main.get_patient_refills", AsyncMock(return_value=[]))
    monkeypatch.setattr("app.data.allergies_store.list_active", AsyncMock(return_value=[]))   # nothing recorded
    monkeypatch.setattr("app.main.get_claim_reliability", AsyncMock(return_value=None))
    monkeypatch.setattr("app.main.record_claim_event", AsyncMock())
    monkeypatch.setattr("app.main.ensure_care_team", AsyncMock())


@pytest.fixture(autouse=True)
def refusals(monkeypatch, request):
    """The refused-request audit trail (app/data/audit_store.py) on an in-memory store, so its policy runs on the
    mocked database. Tests read `refusals.rows`. Postgres tests keep the real upserts (and get None)."""
    if request.node.get_closest_marker("postgres"):
        return None
    from tests.audit_fakes import FakeAuditStore

    return FakeAuditStore().install(monkeypatch)


def pg_urls(url: str) -> SimpleNamespace:
    """The same database as an async (asyncpg) and a sync (psycopg) SQLAlchemy URL."""
    from sqlalchemy import make_url

    base = make_url(url)
    return SimpleNamespace(async_url=base.set(drivername="postgresql+asyncpg"),
                           sync_url=base.set(drivername="postgresql+psycopg"))


@pytest.fixture()
def pg_fresh_url():
    """A new, empty database on the PC_TEST_DATABASE_URL server, dropped after the test. Yields its sync URL."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.pool import NullPool

    server = pg_urls(PG_URL).sync_url
    name = f"pc_test_{uuid.uuid4().hex[:12]}"
    admin = create_engine(server, poolclass=NullPool, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        yield server.set(database=name)
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def run_init_db() -> None:
    """The API's startup schema step (app.main lifespan): create_all plus the idempotent migrations."""
    import app.main  # noqa: F401  registers every table on Base, as the running API does

    asyncio.run(_db_mod.init_db())


@pytest.fixture()
def pg_db(pg_fresh_url, monkeypatch):
    """A fresh database with the schema the API creates at startup; app.data.database_pg points at it.

    Engines use NullPool, so each asyncio.run() in a test opens its own connections. Yields a namespace with
    `sync` (a sync engine), `run` (asyncio.run) and `init_db` (run the startup step again).
    """
    from sqlalchemy import create_engine
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import NullPool

    urls = pg_urls(pg_fresh_url.render_as_string(hide_password=False))
    async_engine = create_async_engine(urls.async_url, poolclass=NullPool)
    sync_engine = create_engine(urls.sync_url, poolclass=NullPool)
    monkeypatch.setattr(_db_mod, "_async_engine", async_engine)
    monkeypatch.setattr(_db_mod, "_async_session_factory",
                        async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False))
    monkeypatch.setattr(_db_mod, "_sync_engine", sync_engine)
    monkeypatch.setattr(_db_mod, "_sync_session_factory", sessionmaker(bind=sync_engine))
    run_init_db()
    try:
        yield SimpleNamespace(sync=sync_engine, run=asyncio.run, init_db=run_init_db)
    finally:
        sync_engine.dispose()


@pytest.fixture()
def cohort_db(pg_fresh_url, monkeypatch):
    """An empty database that app.data.database_pg points at (both engines), filled the way the simulator tests fill
    one: the generator creates its own tables (no init_db, as in tests/test_clinic_sim_pg.py)."""
    from sqlalchemy import create_engine
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    urls = pg_urls(pg_fresh_url.render_as_string(hide_password=False))
    async_engine = create_async_engine(urls.async_url, poolclass=NullPool)
    sync_engine = create_engine(urls.sync_url, poolclass=NullPool)
    monkeypatch.setattr(_db_mod, "_async_engine", async_engine)
    monkeypatch.setattr(_db_mod, "_async_session_factory",
                        async_sessionmaker(async_engine, class_=AsyncSession, expire_on_commit=False))
    monkeypatch.setattr(_db_mod, "_sync_engine", sync_engine)
    monkeypatch.setattr(_db_mod, "_sync_session_factory", None)
    try:
        yield sync_engine
    finally:
        sync_engine.dispose()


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


@pytest.fixture(autouse=True)
def demo_leads(request):
    """Demo sign-in records an email lead (app/routers/demo_leads.py): on the mocked database it goes to an
    in-memory store; tests read `demo_leads.rows`. Postgres tests keep the real table (and get None)."""
    from app.routers import demo_leads as routes

    if request.node.get_closest_marker("postgres"):
        routes.set_demo_lead_store(None)
        yield None
        return
    from tests.demo_leads_fakes import FakeDemoLeadStore

    store = FakeDemoLeadStore()
    routes.set_demo_lead_store(store)
    yield store
    routes.set_demo_lead_store(None)


@pytest.fixture(autouse=True)
def mfa_store(request):
    """Two-factor enrolments (app/routers/mfa.py): on the mocked database an empty in-memory store, so staff logins
    see no enrolment unless a test adds one; tests read and fill it. Postgres tests keep the real tables (None)."""
    from app.routers import mfa as routes

    if request.node.get_closest_marker("postgres"):
        routes.set_mfa_store(None)
        yield None
        return
    from tests.mfa_fakes import FakeMfaStore

    store = FakeMfaStore()
    routes.set_mfa_store(store)
    yield store
    routes.set_mfa_store(None)


@pytest.fixture(autouse=True)
def _staff_personas_have_two_factor(request, monkeypatch, mfa_store):
    """Two-factor sign-in is required for real staff (NFR-4.3.2): auth.require_role answers 403 to a real staff
    account that has not enrolled. Tests written about other rules (rate limits, invites, audit) use real staff names
    as stand-ins for accounts that finished that setup, so for the session check an account with no two-factor record
    at all counts as enrolled. An account with a record (tests/test_mfa.py) always gets the real rule, and tests of the
    requirement itself are marked `mfa_gate` (tests/test_mfa_required.py) and get it for every account. The tests this
    covers run in a state production cannot reach (a real staff account with no record passing the gate), so they
    are no evidence for the gate: tests/test_mfa_required.py is."""
    if request.node.get_closest_marker("mfa_gate"):
        return
    from app.routers import mfa as routes
    from app.services import auth

    real = auth._mfa_state_lookup

    async def lookup(username):
        state = await real(username)
        if state is not None and not state["enrolled"] and await routes.get_mfa_store().get(username) is None:
            return {**state, "enrolled": True}
        return state

    monkeypatch.setattr(auth, "_mfa_state_lookup", lookup)


DEMO_EMAIL = "demo.visitor@example.test"


def login(client, username: str, password: str | None = None, email: str = DEMO_EMAIL, **kwargs):
    """Sign in as the sign-in page does: a demo account through the email form (POST /auth/demo-login), any other
    account through POST /auth/login. Returns the response."""
    from app.services.auth import is_demo_login

    if is_demo_login(username):
        return client.post("/auth/demo-login", json={"username": username, "email": email, "consent": True}, **kwargs)
    return client.post("/auth/login", json={"username": username, "password": password or username}, **kwargs)


@pytest.fixture()
def admin_token(client):
    """JWT token for admin user."""
    return login(client, "admin").json()["token"]


@pytest.fixture()
def physician_token(client):
    """JWT token for physician user."""
    return login(client, "physician").json()["token"]


@pytest.fixture()
def nurse_token(client):
    """JWT token for nurse user."""
    return login(client, "nurse").json()["token"]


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
