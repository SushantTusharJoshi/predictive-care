"""Request limits: each route's budget, the 429 body, who a limit counts against, and the storage setting.

The services behind the routes are replaced with small fakes: a request only has to reach the route (past its
auth and body checks) to be counted, so the fakes answer with whatever is quickest.
"""
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.routing import APIRoute
from starlette.testclient import TestClient

import app.data.database_pg as _db_mod
from app.services import auth
from app.services import rate_limit as rl

OPS_TOKEN = "ops-" + "x" * 40
PATIENT = "00000000-0000-0000-0000-000000000001"
REC = "11111111-1111-1111-1111-111111111111"

# status the route answers with the fakes below, method, path, budget per minute, caller, JSON body
ROUTES = [
    # main.py routes that had none
    (200, "GET", "/auth/me", 60, "physician", None),
    (200, "GET", "/models/metrics", 60, "physician", None),
    (200, "GET", "/hipaa/data-flow", 60, "admin", None),
    # approvals.py
    (200, "GET", "/approvals/queue", 60, "physician", None),
    (404, "POST", f"/approvals/{REC}/decision", 20, "physician", {"action": "approved"}),
    (403, "POST", "/approvals/flags/7/resolve", 20, "physician", None),
    (200, "GET", "/oversight", 60, "admin", None),
    (404, "POST", f"/oversight/{REC}/flag", 20, "admin", {"reason": "check the dose"}),
    # portal.py
    (422, "POST", f"/patients/{PATIENT}/refill-flags", 20, "pharmacist",
     {"medication_name": "metformin", "issue": "late_refill"}),
    (200, "GET", "/schedule/care-team", 60, "coordinator", None),
    (200, "POST", f"/schedule/{REC}/visit-date", 20, "coordinator", {"visit_date": "2026-12-01"}),
    # notifications_ops.py
    (200, "POST", "/ops/notify", 5, "ops", None),
    (200, "GET", "/notifications/preferences", 60, "patient", None),
    (200, "PUT", "/notifications/preferences", 20, "patient", {"dose_emails": False}),
    (400, "POST", "/notifications/unsubscribe", 20, None, {"token": "not-a-real-token"}),
    # onboarding.py
    (202, "POST", "/onboarding/start", 5, None, {"email": "new.patient@example.com"}),
    (400, "POST", "/onboarding/verify", 5, None, {"token": "a" * 32}),
    (400, "POST", "/onboarding/complete", 5, None, {"token": "a" * 32, "password": "long enough password"}),
    # password_reset.py
    (202, "POST", "/auth/password-reset/request", 5, None, {"email": "someone@example.com"}),
    (422, "POST", "/auth/password-reset/confirm", 5, None, {"token": "t", "new_password": "p"}),
    # staff_invites.py
    (400, "POST", "/staff/invites", 5, "admin", {"email": "new.nurse@example.com", "role": "nurse"}),
    (200, "GET", "/staff/invites", 60, "admin", None),
    (422, "POST", "/staff/invites/accept", 5, None, {"token": "t", "password": "p"}),
    (404, "POST", "/staff/invites/abc/revoke", 20, "admin", None),
    # demo_leads.py
    (200, "POST", "/auth/demo-login", 10, None, {"username": "nurse", "email": "visitor@example.com", "consent": True}),
    (200, "GET", "/admin/demo-leads", 60, "admin", None),
]


def _fake_services(monkeypatch):
    """Quick answers for every service the routes above call; nothing touches a database or sends mail."""
    from app.routers import notifications_ops, onboarding, password_reset, staff_invites
    from app.services.notifications import Preferences

    monkeypatch.setattr(_db_mod, "log_audit", AsyncMock())
    monkeypatch.setattr("app.main.log_audit", AsyncMock())
    monkeypatch.setattr(auth.settings, "ops_token", OPS_TOKEN)
    monkeypatch.setattr(_db_mod, "account_patient_id", AsyncMock(return_value=PATIENT))

    monkeypatch.setattr("app.services.approvals.list_queue", AsyncMock(return_value=[]))
    monkeypatch.setattr("app.services.approvals.open_flags_for", AsyncMock(return_value={}))
    monkeypatch.setattr("app.services.approvals.get_recommendation", AsyncMock(return_value=None))
    monkeypatch.setattr("app.services.approvals.flag_recommendation_id", AsyncMock(return_value=None))
    for name in ("decisions_against_model", "overdue_high_risk", "list_flags"):
        monkeypatch.setattr(f"app.services.oversight.{name}", AsyncMock(return_value=[]))
    monkeypatch.setattr("app.services.oversight.flag_for_physician_review",
                        AsyncMock(return_value={"error": "not found"}))

    monkeypatch.setattr("app.data.portal_store.patient_has_medication", AsyncMock(return_value=False))
    monkeypatch.setattr("app.data.portal_store.care_team_contacts", AsyncMock(return_value=[]))
    monkeypatch.setattr("app.data.portal_store.schedule_visit", AsyncMock(return_value={"status": "scheduled"}))

    prefs = Preferences(appointment_emails=True, dose_emails=True)
    notifications = SimpleNamespace(
        send_due_notifications=AsyncMock(return_value=SimpleNamespace(as_dict=lambda: {"sent": 0})),
        preferences=SimpleNamespace(get=AsyncMock(return_value=prefs), update=AsyncMock(return_value=prefs)),
        signer=SimpleNamespace(verify=lambda token: None))
    signup = SimpleNamespace(
        start_signup=AsyncMock(return_value=SimpleNamespace(status="accepted", verification_id="v",
                                                            verification_link=None)),
        verify=AsyncMock(return_value=SimpleNamespace(ok=False, verification_id="v")),
        complete_signup=AsyncMock(return_value=SimpleNamespace(ok=False, verification_id="v")))
    reset = SimpleNamespace(confirm_reset=AsyncMock(return_value=SimpleNamespace(status="weak_password",
                                                                                 message="Too short.")))
    invites = SimpleNamespace(
        create_invite=AsyncMock(side_effect=staff_invites.InviteInputError("Unknown role.")),
        list_invites=AsyncMock(return_value=[]),
        accept_allowed=lambda ip: True,
        revoke=AsyncMock(return_value=SimpleNamespace(ok=False)),
        # the callers here are admins in staff_accounts, so create and revoke reach the service
        directory=SimpleNamespace(staff_role=AsyncMock(return_value="admin")))
    monkeypatch.setattr(password_reset, "current_service", lambda: None)
    return {
        notifications_ops.get_notification_service: lambda: notifications,
        onboarding.get_onboarding_service: lambda: signup,
        password_reset._require_service: lambda: reset,
        staff_invites.get_staff_invite_service: lambda: invites,
    }


@pytest.fixture()
def api(monkeypatch):
    """The real app (mocked database, as in conftest's client) and a header maker per caller."""
    _db_mod._async_engine = None
    _db_mod._async_session_factory = None
    with (
        patch("app.main.init_db", new_callable=AsyncMock),
        patch("app.main.close_db", new_callable=AsyncMock),
        patch("app.main.load_models"),
        patch("app.main.wire_onboarding"),
        patch.object(_db_mod, "get_async_engine", return_value=MagicMock()),
        patch.object(_db_mod, "get_async_session_factory", return_value=MagicMock()),
    ):
        from app.main import app

        overrides = _fake_services(monkeypatch)
        app.dependency_overrides.update(overrides)
        try:
            with TestClient(app) as c:
                yield SimpleNamespace(c=c, headers=headers)
        finally:
            for dep in overrides:
                app.dependency_overrides.pop(dep, None)


def headers(who: str | None, username: str | None = None) -> dict:
    if who is None:
        return {}
    if who == "ops":
        return {"Authorization": f"Bearer {OPS_TOKEN}"}
    token = auth.create_token({"username": username or f"rl-{who}", "role": who, "name": who.title()})
    return {"Authorization": f"Bearer {token}"}


def _call(api, method, path, body, hdrs):
    return api.c.request(method, path, json=body, headers=hdrs)


@pytest.mark.parametrize(("answer", "method", "path", "budget", "who", "body"), ROUTES,
                         ids=[f"{m} {p.split('?')[0]}" for _, m, p, *_ in ROUTES])
def test_route_returns_429_past_its_budget(api, answer, method, path, budget, who, body):
    hdrs = headers(who)
    # each of these reached the route itself (its own answer, not an auth or validation refusal)
    statuses = [_call(api, method, path, body, hdrs).status_code for _ in range(budget)]
    assert statuses == [answer] * budget
    r = _call(api, method, path, body, hdrs)
    assert r.status_code == 429
    assert r.json() == rl.RATE_LIMITED_BODY
    assert r.headers["retry-after"] == "60"


def test_every_route_has_a_limit_except_health():
    """A route added later without a limit fails here."""
    from app.main import app

    limited = set(rl.limiter._route_limits)
    unlimited = sorted(f"{sorted(r.methods)} {r.path}" for r in app.routes if isinstance(r, APIRoute)
                       and f"{r.endpoint.__module__}.{r.endpoint.__name__}" not in limited)
    assert unlimited == ["['GET'] /health"]


def test_existing_route_429_is_generic_too(api):
    for _ in range(10):
        api.c.post("/auth/login", json={"username": "nobody", "password": "wrong"})
    r = api.c.post("/auth/login", json={"username": "nobody", "password": "wrong"})
    assert r.status_code == 429 and r.json() == rl.RATE_LIMITED_BODY
    assert "minute" not in r.text and "10" not in r.text


def test_authenticated_limit_counts_per_user(api):
    """Two staff behind one address (a clinic's NAT) each get the full budget."""
    first, second = headers("admin", "rl-admin-one"), headers("admin", "rl-admin-two")
    for _ in range(5):
        api.c.post("/staff/invites", json={"email": "a@example.com", "role": "nurse"}, headers=first)
    assert api.c.post("/staff/invites", json={"email": "a@example.com", "role": "nurse"},
                      headers=first).status_code == 429
    assert api.c.post("/staff/invites", json={"email": "a@example.com", "role": "nurse"},
                      headers=second).status_code != 429


def test_invalid_token_is_refused_before_it_counts(api):
    for _ in range(70):
        assert api.c.get("/auth/me", headers={"Authorization": "Bearer forged"}).status_code == 401
    assert api.c.get("/auth/me", headers=headers("physician")).status_code == 200


def test_anonymous_limit_counts_per_ip_not_per_token(api):
    """A signed-in caller does not get a second budget on an anonymous route."""
    body = {"email": "someone@example.com"}
    for i in range(5):
        api.c.post("/auth/password-reset/request", json=body, headers=headers("patient", f"rl-p{i}"))
    assert api.c.post("/auth/password-reset/request", json=body).status_code == 429


def test_spoofed_forwarded_for_is_ignored_by_default(api):
    body = {"email": "someone@example.com"}
    for i in range(5):
        api.c.post("/auth/password-reset/request", json=body, headers={"X-Forwarded-For": f"203.0.113.{i}"})
    r = api.c.post("/auth/password-reset/request", json=body, headers={"X-Forwarded-For": "198.51.100.9"})
    assert r.status_code == 429


def test_trusted_proxy_uses_the_address_it_appended(api, monkeypatch):
    """With one trusted proxy, the last X-Forwarded-For entry is the client; entries before it are the client's
    own claims and do not reset its count."""
    monkeypatch.setattr(rl.settings, "rate_limit_trusted_proxies", 1)
    body = {"email": "someone@example.com"}
    for i in range(5):
        api.c.post("/auth/password-reset/request", json=body,
                   headers={"X-Forwarded-For": f"10.9.9.{i}, 203.0.113.7"})
    blocked = api.c.post("/auth/password-reset/request", json=body,
                         headers={"X-Forwarded-For": "10.0.0.1, 203.0.113.7"})
    other_client = api.c.post("/auth/password-reset/request", json=body,
                              headers={"X-Forwarded-For": "203.0.113.8"})
    assert blocked.status_code == 429 and other_client.status_code == 202


def test_client_ip_falls_back_to_the_peer_when_the_header_is_short(monkeypatch):
    monkeypatch.setattr(rl.settings, "rate_limit_trusted_proxies", 2)
    request = SimpleNamespace(headers=_Headers({"x-forwarded-for": ["203.0.113.7"]}),
                              client=SimpleNamespace(host="10.0.0.2"))
    assert rl.client_ip(request) == "10.0.0.2"
    request.headers = _Headers({"x-forwarded-for": ["198.51.100.1, 203.0.113.7", "10.0.0.3"]})
    assert rl.client_ip(request) == "203.0.113.7"


class _Headers:
    def __init__(self, values: dict[str, list[str]]):
        self.values = values

    def getlist(self, name: str) -> list[str]:
        return self.values.get(name, [])


def test_storage_default_is_in_memory():
    assert rl.settings.rate_limit_storage_uri == "memory://"
    assert type(rl.limiter._storage).__name__ == "MemoryStorage"


def test_unsupported_storage_fails_at_startup_without_echoing_the_uri():
    with pytest.raises(RuntimeError) as exc:
        rl.build_limiter("postgresql://pc_user:s3cret@db:5432/predictive_care")
    assert "postgresql" in str(exc.value) and "s3cret" not in str(exc.value)
    assert "redis" in str(exc.value)


def test_storage_uri_comes_from_the_environment(monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("RATE_LIMIT_STORAGE_URI", "redis://cache:6379/0")
    monkeypatch.setenv("RATE_LIMIT_TRUSTED_PROXIES", "1")
    s = Settings()
    assert s.rate_limit_storage_uri == "redis://cache:6379/0" and s.rate_limit_trusted_proxies == 1
