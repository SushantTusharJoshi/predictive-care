"""Password reset: generic answers, single-use 30 minute tokens, password rules, bcrypt, no secrets in logs."""
import asyncio
import hashlib
import logging

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from app.services import password_reset as pr
from app.services.email_sender import ConsoleEmailSender
from app.services.password_reset import PasswordResetService
from tests.notifications_fakes import InMemoryCredentialStore, InMemoryResetStore
from tests.onboarding_fakes import Clock, RecordingSender

EMAIL = "Riley.Reset@Example.org"
NORMAL = "riley.reset@example.org"
USERNAME = NORMAL  # onboarding accounts use the verified email as the username
GOOD_PASSWORD = "correct horse battery"


def run(coro):
    return asyncio.run(coro)


def make(sender=None, **kw):
    parts = {"store": InMemoryResetStore(), "credentials": InMemoryCredentialStore({NORMAL: USERNAME}),
             "sender": sender or RecordingSender(), "clock": Clock()}
    parts.update(kw)
    service = PasswordResetService(reset_url="http://localhost:3000/reset-password/confirm", **parts)
    return service, parts


def requested(service, parts, email=EMAIL):
    result = run(service.request_reset(email, ip="203.0.113.9"))
    assert result.status == "sent"
    message = parts["sender"].sent[-1]
    return result, message.link.split("token=", 1)[1]


# --- service ---

def test_only_the_sha256_is_stored_and_the_link_expires_in_30_minutes():
    service, parts = make()
    _, token = requested(service, parts)
    (row,) = parts["store"].rows.values()
    assert row.token_sha256 == hashlib.sha256(token.encode()).hexdigest()
    assert row.expires_at - row.created_at == pr.TOKEN_TTL
    assert token not in repr(row)
    assert row.email_ref != NORMAL and len(row.email_ref) == 12  # the rate-limit key is a pseudonym


def test_reset_updates_the_hash_with_bcrypt():
    from app.services.auth import pwd_ctx

    service, parts = make()
    _, token = requested(service, parts)
    result = run(service.confirm_reset(token, GOOD_PASSWORD))
    assert result.ok and result.status == "password_updated"
    new_hash = parts["credentials"].hashes[USERNAME]
    assert new_hash.startswith("$2") and pwd_ctx.verify(GOOD_PASSWORD, new_hash)


def test_token_is_single_use():
    service, parts = make(hasher=lambda p: "h:" + p[:2])
    _, token = requested(service, parts)
    assert run(service.confirm_reset(token, GOOD_PASSWORD)).ok
    again = run(service.confirm_reset(token, "another long password"))
    assert not again.ok and again.status == "invalid_or_expired"


def test_token_expires_after_30_minutes():
    service, parts = make(hasher=lambda p: "h")
    _, token = requested(service, parts)
    parts["clock"].advance(minutes=30)
    assert run(service.confirm_reset(token, GOOD_PASSWORD)).status == "invalid_or_expired"


def test_token_works_just_before_expiry():
    service, parts = make(hasher=lambda p: "h")
    _, token = requested(service, parts)
    parts["clock"].advance(minutes=29, seconds=59)
    assert run(service.confirm_reset(token, GOOD_PASSWORD)).ok


def test_a_successful_reset_closes_every_other_open_link():
    service, parts = make(hasher=lambda p: "h")
    _, first = requested(service, parts)
    _, second = requested(service, parts)
    assert run(service.confirm_reset(second, GOOD_PASSWORD)).ok
    assert run(service.confirm_reset(first, GOOD_PASSWORD)).status == "invalid_or_expired"


@pytest.mark.parametrize("password,ok", [("x" * 11, False), ("x" * 12, True), ("é" * 36, True),
                                         ("é" * 37, False), ("", False)])
def test_password_length(password, ok):
    service, parts = make(hasher=lambda p: "h")
    _, token = requested(service, parts)
    result = run(service.confirm_reset(token, password))
    assert result.ok is ok
    if not ok:
        assert result.status == "weak_password"
        # a weak password does not burn the link
        assert run(service.confirm_reset(token, GOOD_PASSWORD)).ok


def test_unknown_address_stores_and_sends_nothing():
    service, parts = make()
    result = run(service.request_reset("nobody@example.org"))
    assert result.status == "no_account"
    assert parts["sender"].sent == [] and parts["store"].rows == {}


def test_malformed_address_does_not_raise():
    service, _ = make()
    assert run(service.request_reset("not an email")).status == "malformed"


def test_per_email_rate_limit():
    service, parts = make()
    for _ in range(pr.EMAIL_LIMIT):
        requested(service, parts)
    assert run(service.request_reset(EMAIL)).status == "rate_limited"
    assert len(parts["sender"].sent) == pr.EMAIL_LIMIT


def test_per_ip_rate_limit():
    service, parts = make()
    for i in range(pr.IP_LIMIT):
        run(service.request_reset(f"user{i}@example.org", ip="198.51.100.1"))
    assert run(service.request_reset(EMAIL, ip="198.51.100.1")).status == "rate_limited"
    assert parts["sender"].sent == []


def test_audit_dict_has_no_address_token_or_password():
    service, parts = make(hasher=lambda p: "h")
    sent, token = requested(service, parts)
    confirmed = run(service.confirm_reset(token, GOOD_PASSWORD))
    for audit in (sent.audit(), confirmed.audit()):
        text = repr(audit)
        assert token not in text and NORMAL not in text and GOOD_PASSWORD not in text
        assert audit["reset_id"] and audit["account_ref"]


def test_logs_carry_no_address_token_or_password(caplog):
    service, parts = make(sender=ConsoleEmailSender(), hasher=lambda p: "h")
    caplog.set_level(logging.DEBUG)
    result = run(service.request_reset(EMAIL, ip="203.0.113.9"))
    token = result._link.split("token=", 1)[1]
    run(service.confirm_reset(token, GOOD_PASSWORD))
    run(service.confirm_reset(token, GOOD_PASSWORD))
    logs = "\n".join(r.getMessage() for r in caplog.records)
    assert "password_reset.confirm ok" in logs
    for secret in (token, NORMAL, EMAIL, GOOD_PASSWORD):
        assert secret not in logs


# --- routes ---

@pytest.fixture()
def routes(monkeypatch):
    from app.routers import password_reset as routes

    audits = []

    async def fake_audit(*args, **kwargs):
        audits.append((args, kwargs))

    monkeypatch.setattr("app.data.database_pg.log_audit", fake_audit)
    service, parts = make(sender=RecordingSender(), hasher=lambda p: "bcrypt:" + str(len(p)))
    app = FastAPI()
    app.include_router(routes.router)
    routes.set_password_reset_service(service)
    yield TestClient(app), parts, audits
    routes.set_credential_store(None)


def test_request_answers_the_same_for_every_address(routes):
    client, parts, _ = routes
    bodies = set()
    for email in (EMAIL, "nobody@example.org", "not-an-email", ""):
        r = client.post("/auth/password-reset/request", json={"email": email})
        assert r.status_code == 202
        bodies.add(r.text)
    assert len(bodies) == 1
    assert len(parts["sender"].sent) == 1  # only the real account got mail
    assert "token" not in bodies.pop()


def test_request_answers_the_same_when_rate_limited(routes, monkeypatch):
    # the service's per-email limit, not the route's per-IP limit (tests/test_rate_limits.py), which these
    # requests from one address would reach first
    from app.services.rate_limit import limiter

    monkeypatch.setattr(limiter, "enabled", False)
    client, parts, _ = routes
    first = client.post("/auth/password-reset/request", json={"email": EMAIL}).text
    for _ in range(pr.EMAIL_LIMIT + 2):
        r = client.post("/auth/password-reset/request", json={"email": EMAIL})
        assert r.status_code == 202 and r.text == first
    assert len(parts["sender"].sent) == pr.EMAIL_LIMIT


def test_confirm_route_flow_and_audit(routes):
    client, parts, audits = routes
    client.post("/auth/password-reset/request", json={"email": EMAIL})
    token = parts["sender"].sent[-1].link.split("token=", 1)[1]

    short = client.post("/auth/password-reset/confirm", json={"token": token, "new_password": "short"})
    assert short.status_code == 422 and short.json()["status"] == "weak_password"

    ok = client.post("/auth/password-reset/confirm", json={"token": token, "new_password": GOOD_PASSWORD})
    assert ok.status_code == 200 and ok.json()["status"] == "password_updated"
    assert parts["credentials"].hashes[USERNAME] == f"bcrypt:{len(GOOD_PASSWORD)}"

    again = client.post("/auth/password-reset/confirm", json={"token": token, "new_password": GOOD_PASSWORD})
    bogus = client.post("/auth/password-reset/confirm", json={"token": "x" * 40, "new_password": GOOD_PASSWORD})
    assert again.status_code == bogus.status_code == 400
    assert again.json() == bogus.json()

    actions = [a[0][2] for a in audits]
    assert actions.count("password_reset_request") == 1 and "password_reset_confirm" in actions
    text = repr(audits)
    assert token not in text and GOOD_PASSWORD not in text and NORMAL not in text


def test_without_a_credential_store_request_is_generic_and_confirm_is_503():
    from app.routers import password_reset as routes

    routes.set_credential_store(None)
    app = FastAPI()
    app.include_router(routes.router)
    client = TestClient(app)
    assert client.post("/auth/password-reset/request", json={"email": EMAIL}).status_code == 202
    assert client.post("/auth/password-reset/confirm",
                       json={"token": "x" * 40, "new_password": GOOD_PASSWORD}).status_code == 503


def test_routes_are_mounted_on_the_app(client):
    r = client.post("/auth/password-reset/request", json={"email": EMAIL})
    assert r.status_code == 202
