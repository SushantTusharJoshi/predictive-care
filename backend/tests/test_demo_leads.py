"""Demo sign-in, one click or with an optional email and consent (POST /auth/demo-login), the refusal of demo names on /auth/login, the
leads' retention and the admin's list (app/routers/demo_leads.py). Mocked database first, then a real Postgres."""
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from starlette.testclient import TestClient

import app.data.database_pg as db
from app.routers import demo_leads as routes
from app.services import auth
from app.services import rate_limit as rl
from tests.conftest import auth_header

EMAIL = "Visitor.One@Example.COM"
OPS_TOKEN = "ops-" + "d" * 40


def demo(client, username="physician", email=EMAIL, consent=True, **kwargs):
    body = {"username": username, "email": email}
    if consent is not None:
        body["consent"] = consent
    return client.post("/auth/demo-login", json=body, **kwargs)


@pytest.fixture()
def audits(monkeypatch):
    mock = AsyncMock()
    monkeypatch.setattr(db, "log_audit", mock)
    monkeypatch.setattr(routes, "log_audit", mock)
    return mock


@pytest.fixture()
def real_admin(monkeypatch):
    """An AUTH_USERS admin (bcrypt hash, not a demo account)."""
    monkeypatch.setitem(auth.USERS, "it.admin", {"password": auth.pwd_ctx.hash("long-pass-admin"), "role": "admin",
                                                 "name": "IT Admin", "demo": False})
    return "it.admin", "long-pass-admin"


def _from(ip: str) -> dict:
    return {"headers": {"X-Forwarded-For": ip}}


# ---------- sign-in ----------

def test_valid_lead_signs_in_like_login_and_records_the_lead(client, demo_leads, audits):
    r = demo(client)
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"token", "role", "name", "username", "demo"}
    assert (body["username"], body["role"], body["name"]) == ("physician", "physician", "Dr. General")
    me = client.get("/auth/me", headers=auth_header(body["token"]))
    assert me.status_code == 200 and me.json()["role"] == "physician"

    (row,) = demo_leads.rows
    assert row["email"] == "visitor.one@example.com" and row["consent"] is True
    assert row["consent_text_version"] == routes.CONSENT_TEXT_VERSION
    assert re.fullmatch(r"[0-9a-f]{64}", row["ip_hash"]) and row["ip_hash"] != routes.ip_hash("other")
    assert row["ip_hash"] == routes.ip_hash("testclient")   # salted: not the plain sha256 of the address
    import hashlib
    assert row["ip_hash"] != hashlib.sha256(b"testclient").hexdigest()


@pytest.mark.parametrize("email", ["", "   "])
def test_one_click_without_email_signs_in_and_keeps_nothing(client, demo_leads, audits, email):
    """Owner decision 2026-12-17: the demo has no email gate. No email, no consent: a session, no lead row."""
    r = demo(client, username="nurse", email=email, consent=None)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["username"], body["role"]) == ("nurse", "nurse") and set(body) == {"token", "role", "name", "username", "demo"}
    assert client.get("/auth/me", headers=auth_header(body["token"])).status_code == 200
    assert demo_leads.rows == []
    (call,) = audits.await_args_list
    assert call.kwargs["details"] == {"method": "demo_one_click"}


def test_one_click_body_with_username_only(client, demo_leads):
    r = client.post("/auth/demo-login", json={"username": "physician"})
    assert r.status_code == 200 and r.json()["role"] == "physician" and demo_leads.rows == []


def test_one_click_still_refuses_non_demo_names(client, demo_leads, real_admin):
    r = client.post("/auth/demo-login", json={"username": "it.admin"})
    assert r.status_code == 403 and r.json()["detail"] == routes.NOT_DEMO


def test_one_click_is_limited_per_address(client):
    assert [client.post("/auth/demo-login", json={"username": "nurse"}).status_code for _ in range(10)] == [200] * 10
    r = client.post("/auth/demo-login", json={"username": "nurse"})
    assert r.status_code == 429 and r.json() == rl.RATE_LIMITED_BODY


@pytest.mark.parametrize("email", ["not-an-address", "a@b", "two@@example.com", "x" * 250 + "@example.com"])
def test_bad_email_is_refused_and_nothing_is_kept(client, demo_leads, email):
    r = demo(client, email=email)
    assert r.status_code == 400 and r.json() == {"detail": routes.BAD_EMAIL, "field": "email"}
    assert demo_leads.rows == []


@pytest.mark.parametrize("consent", [None, False])
def test_consent_missing_or_false_is_refused(client, demo_leads, consent):
    r = demo(client, consent=consent)
    assert r.status_code == 400 and r.json() == {"detail": routes.NO_CONSENT, "field": "consent"}
    assert demo_leads.rows == []


def test_consent_must_be_a_real_boolean(client, demo_leads):
    r = client.post("/auth/demo-login", json={"username": "nurse", "email": EMAIL, "consent": "yes"})
    assert r.status_code == 422 and "yes" not in r.text and EMAIL not in r.text
    assert demo_leads.rows == []


@pytest.mark.parametrize("username", ["nobody", "it.admin", "patient@example.org"])
def test_non_demo_username_is_refused_on_demo_login(client, demo_leads, real_admin, username):
    r = demo(client, username=username)
    assert r.status_code == 403 and r.json()["detail"] == routes.NOT_DEMO
    assert demo_leads.rows == []


def test_demo_username_is_refused_on_login_while_real_accounts_still_sign_in(client, real_admin):
    for password in ("physician", "wrong"):
        r = client.post("/auth/login", json={"username": "physician", "password": password})
        assert r.status_code == 403 and r.json()["detail"] == auth.DEMO_LOGIN_REFUSED
    name, password = real_admin
    ok = client.post("/auth/login", json={"username": name, "password": password})
    assert ok.status_code == 200 and ok.json()["demo"] is False
    assert client.post("/auth/login", json={"username": name, "password": "wrong-pass"}).status_code == 401


def test_with_demo_logins_off_demo_names_are_unknown_everywhere(client, monkeypatch, demo_leads):
    """DEMO_LOGINS=false leaves the demo names out of USERS: /auth/login answers 401 as for any unknown name."""
    monkeypatch.delitem(auth.USERS, "physician")
    assert client.post("/auth/login", json={"username": "physician", "password": "physician"}).status_code == 401
    assert demo(client).status_code == 403 and demo_leads.rows == []


def test_demo_login_is_limited_per_address(client):
    assert [demo(client, email=f"v{i}@example.com").status_code for i in range(10)] == [200] * 10
    r = demo(client, email="v10@example.com")
    assert r.status_code == 429 and r.json() == rl.RATE_LIMITED_BODY


def test_demo_login_is_limited_per_email_across_addresses(client, monkeypatch, demo_leads):
    monkeypatch.setattr(rl.settings, "rate_limit_trusted_proxies", 1)
    statuses = [demo(client, email=EMAIL.lower() if i % 2 else EMAIL, **_from(f"203.0.113.{i}")).status_code
                for i in range(20)]
    assert statuses == [200] * 20
    blocked = demo(client, **_from("198.51.100.1"))
    assert blocked.status_code == 429 and blocked.json() == rl.RATE_LIMITED_BODY
    assert blocked.headers["retry-after"] == "3600"
    assert demo(client, email="someone.else@example.com", **_from("198.51.100.2")).status_code == 200
    assert len(demo_leads.rows) == 21


def test_audit_row_has_no_email(client, audits):
    assert demo(client, username="ph.chen").status_code == 200
    (call,) = audits.await_args_list
    assert call.args[:4] == ("ph.chen", "pharmacist", "login", "auth")
    assert call.kwargs["details"] == {"method": "demo_email_form", "consent_text_version": routes.CONSENT_TEXT_VERSION}
    assert "example" not in repr(call).lower() and "visitor" not in repr(call).lower()


# ---------- retention ----------

def _aged(store, days: float, email: str):
    store.rows.append({"email": email, "consent": True, "consent_text_version": "old", "ip_hash": "0" * 64,
                       "created_at": datetime.now(UTC) - timedelta(days=days)})


def test_insert_deletes_leads_older_than_90_days(client, demo_leads):
    _aged(demo_leads, 91, "old@example.com")
    _aged(demo_leads, 89, "recent@example.com")
    assert demo(client).status_code == 200
    assert sorted(r["email"] for r in demo_leads.rows) == ["recent@example.com", "visitor.one@example.com"]


def test_ops_notify_deletes_expired_leads(client, demo_leads, audits, monkeypatch):
    from app.main import app
    from app.routers import notifications_ops

    monkeypatch.setattr(auth.settings, "ops_token", OPS_TOKEN)
    service = SimpleNamespace(send_due_notifications=AsyncMock(return_value=SimpleNamespace(as_dict=lambda: {"sent": 0})))
    app.dependency_overrides[notifications_ops.get_notification_service] = lambda: service
    _aged(demo_leads, 120, "old@example.com")
    _aged(demo_leads, 1, "recent@example.com")
    try:
        r = client.post("/ops/notify", headers=auth_header(OPS_TOKEN))
    finally:
        app.dependency_overrides.pop(notifications_ops.get_notification_service, None)
    assert r.status_code == 200 and r.json() == {"sent": 0}
    assert [row["email"] for row in demo_leads.rows] == ["recent@example.com"]
    (call,) = [c for c in audits.await_args_list if c.args[2] == "send_notifications"]
    assert call.kwargs["details"]["demo_leads_deleted"] == 1


def test_a_failed_purge_does_not_block_sign_in(client, demo_leads, monkeypatch):
    monkeypatch.setattr(demo_leads, "delete_before", AsyncMock(side_effect=RuntimeError("db down")))
    assert demo(client).status_code == 200


# ---------- the admin's list ----------

def test_real_admin_lists_leads_newest_first_paged(client, demo_leads, real_admin):
    for i in range(3):
        _aged(demo_leads, 3 - i, f"lead{i}@example.com")    # lead2 is the newest
    token = client.post("/auth/login", json={"username": real_admin[0], "password": real_admin[1]}).json()["token"]
    first = client.get("/admin/demo-leads?page=1&page_size=2", headers=auth_header(token))
    assert first.status_code == 200
    body = first.json()
    assert [r["email"] for r in body["leads"]] == ["lead2@example.com", "lead1@example.com"]
    assert set(body["leads"][0]) == {"email", "created_at", "consent"} and body["leads"][0]["consent"] is True
    assert (body["total"], body["page"], body["page_size"], body["masked"], body["retention_days"]) == (3, 1, 2, False, 90)
    second = client.get("/admin/demo-leads?page=2&page_size=2", headers=auth_header(token)).json()
    assert [r["email"] for r in second["leads"]] == ["lead0@example.com"]
    assert client.get("/admin/demo-leads?page_size=500", headers=auth_header(token)).status_code == 422


def test_demo_admin_sees_masked_addresses_only(client, demo_leads):
    token = demo(client, username="admin").json()["token"]
    body = client.get("/admin/demo-leads", headers=auth_header(token)).json()
    assert body["masked"] is True and body["leads"] == [
        {"email_masked": "v***@example.com", "created_at": body["leads"][0]["created_at"], "consent": True}]
    assert "visitor" not in str(body)


@pytest.mark.parametrize("username", ["physician", "nurse", "pharmacist", "coordinator", "patient1"])
def test_other_roles_get_403_on_the_list(client, username):
    token = demo(client, username=username, email=f"{username}@example.com").json()["token"]
    assert client.get("/admin/demo-leads", headers=auth_header(token)).status_code == 403
    assert client.get("/admin/demo-leads").status_code == 401


# ---------- a real Postgres ----------

@pytest.mark.postgres
def test_demo_login_on_postgres_keeps_the_lead_and_an_audit_row_without_the_email(pg_db):
    from sqlalchemy import text

    from app.main import app

    with patch("app.main.init_db"), patch("app.main.close_db"), patch("app.main.load_models"), \
            TestClient(app) as http:
        app.state.limiter.reset()
        assert demo(http, username="nurse").status_code == 200
        assert demo(http, username="admin", email="second@example.com").status_code == 200
    with pg_db.sync.connect() as conn:
        rows = conn.execute(text("SELECT email, consent, consent_text_version, ip_hash, created_at "
                                 "FROM demo_leads ORDER BY id")).all()
        audit = conn.execute(text("SELECT username, action, details::text FROM audit_log "
                                  "WHERE action = 'login' ORDER BY id")).all()
    assert [r.email for r in rows] == ["visitor.one@example.com", "second@example.com"]
    assert all(r.consent is True and r.consent_text_version == routes.CONSENT_TEXT_VERSION and len(r.ip_hash) == 64
               and r.created_at.tzinfo is not None for r in rows)
    assert [a.username for a in audit] == ["nurse", "admin"]
    assert not any("example.com" in a.details for a in audit)


@pytest.mark.postgres
def test_retention_and_paging_on_postgres(pg_db):
    from sqlalchemy import text

    from app.data.demo_leads_store import SqlDemoLeadStore

    store = SqlDemoLeadStore()
    now = datetime.now(UTC)
    for days, email in ((100, "old@example.com"), (10, "mid@example.com"), (1, "new@example.com")):
        pg_db.run(store.add(email=email, consent_text_version="v", ip_hash="0" * 64, at=now - timedelta(days=days)))
    assert pg_db.run(routes.purge_expired(now)) == 1
    rows, total = pg_db.run(store.page(0, 10))
    assert total == 2 and [r["email"] for r in rows] == ["new@example.com", "mid@example.com"]
    assert pg_db.run(store.page(1, 1))[0][0]["email"] == "mid@example.com"
    with pg_db.sync.connect() as conn:
        cols = {r[0] for r in conn.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'demo_leads'"))}
    assert cols == {"id", "email", "consent", "consent_text_version", "created_at", "ip_hash"}
