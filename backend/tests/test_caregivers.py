"""FR-3.3.5 caregiver and family portal on the mocked database (app/routers/caregivers.py, app/services/caregivers.py).

The consent record is the link a patient creates: invite by email, accept with a single-use expiring token, revoke by
the patient or an admin, effective on the next request. A caregiver reads only the summary (reminders, adherence rates,
approved visits) of a linked patient; every other route refuses it (test_caregiver_route_walk). Caregivers sign in like
patients: no two-factor step. The Postgres store and the summary query are in tests/test_caregivers_pg.py.
"""
import logging
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from fastapi.routing import APIRoute

import app.data.database_pg as _db_mod
import app.data.models_caregivers as caregiver_data
from app.routers import caregivers as routes
from app.services import auth
from app.services.caregivers import INVITE_TTL, MAX_OPEN_LINKS, CaregiverService
from app.services.email_sender import EmailSendError, SendResult
from app.services.rate_limit import limiter
from tests.caregiver_fakes import InMemoryCaregiverStore
from tests.conftest import auth_header, login

P1 = "00000000-0000-4000-8000-0000000000c1"        # the real patient's record
P_OTHER = "00000000-0000-4000-8000-0000000000c2"   # someone else
P_DEMO = "00000000-0000-4000-8000-0000000000c3"    # patient1's record
PATIENT = "pat.real"                               # a real patient login (not a demo account)
EMAIL = "Family.Member@Example.org"
NORMAL = EMAIL.lower()
PASSWORD = "a-long-caregiver-password"
ACCEPT_URL = "https://predictive-care.vercel.app/caregiver/accept"
FIRST_NAME = "Zelda"
MEDICATION = "Lisinoprilzz"

SUMMARY = {"reminders": [{"medication_name": MEDICATION, "time": "08:00"}],
           "adherence": {"as_of": "2026-12-01", "rate_7d": 85.7, "rate_30d": 90.0, "rate_90d": 88.1,
                         "by_medication": [{"medication_name": MEDICATION, "rate_30d": 90.0}]},
           "upcoming_visits": [{"visit_type": "follow_up", "window_start": "2026-12-10", "window_end": "2026-12-20",
                                "visit_date": None, "status": "approved"}]}


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)

    def __call__(self):
        return self.now


class CapturingSender:
    def __init__(self, name="console", fail=False):
        self.name, self.fail, self.sent = name, fail, []

    def send(self, message):
        if self.fail:
            raise EmailSendError("smtp send failed: OSError")
        self.sent.append(message)
        return SendResult(provider=self.name, message_id="m-1",
                          verification_link=message.link if self.name == "console" else None)


@pytest.fixture()
def world(client, monkeypatch):
    clock = Clock()
    store = InMemoryCaregiverStore(first_names={P1: FIRST_NAME, P_DEMO: "Demo"}, other_logins={"staff@example.org"},
                                   demo_patients={"patient1": P_DEMO})
    sender = CapturingSender()
    service = CaregiverService(store=store, sender=sender, accept_url=ACCEPT_URL, clock=clock)
    routes.set_caregiver_service(service)
    auth.set_caregiver_lookup(store.lookup_login)
    monkeypatch.setitem(auth.USERS, PATIENT, {"password": auth.pwd_ctx.hash(PATIENT), "role": "patient",
                                              "name": "Real Patient", "demo": False})
    owners = {PATIENT: P1, "patient1": P_DEMO}
    monkeypatch.setattr(_db_mod, "account_patient_id", AsyncMock(side_effect=lambda u: owners.get(u)))
    audit = AsyncMock()
    monkeypatch.setattr(_db_mod, "log_audit", audit)
    monkeypatch.setattr("app.main.log_audit", audit)
    summary = AsyncMock(return_value=SUMMARY)
    monkeypatch.setattr(caregiver_data, "caregiver_summary", summary)
    yield {"c": client, "store": store, "sender": sender, "clock": clock, "audit": audit, "summary": summary}
    routes.set_caregiver_service(None)
    auth.set_caregiver_lookup(auth._default_caregiver_lookup)


def _token(c, username, password=None):
    r = login(c, username, password)
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(c, username, password=None):
    return auth_header(_token(c, username, password))


def _invite(w, email=EMAIL, who=PATIENT):
    return w["c"].post("/patients/me/caregivers", headers=_h(w["c"], who), json={"email": email})


def _link_token(response):
    return response.json()["invite_link"].split("token=", 1)[1]


def _accept(c, token, password=PASSWORD):
    return c.post("/auth/caregiver-invites/accept", json={"token": token, "password": password})


def _linked(w):
    """A real caregiver linked to P1. Returns its auth header."""
    assert _accept(w["c"], _link_token(_invite(w))).status_code == 200
    return _h(w["c"], NORMAL, PASSWORD)


def _audits(w, action):
    return [call for call in w["audit"].await_args_list if call.args[2] == action]


# --- invite, accept, revoke ---

def test_patient_invites_and_caregiver_accepts_once(world):
    r = _invite(world)
    assert r.status_code == 202 and r.json()["status"] == "accepted"
    [message] = world["sender"].sent
    assert message.to == NORMAL and FIRST_NAME not in message.text   # the email names no patient
    token = _link_token(r)
    first = _accept(world["c"], token)
    assert first.status_code == 200 and first.json() == {
        "status": "created", "username": NORMAL,
        "message": "You are linked. Sign in with your email address and your password."}
    again = _accept(world["c"], token)
    assert again.status_code == 400 and again.json()["status"] == "invalid_or_expired"


def test_token_expires(world):
    token = _link_token(_invite(world))
    world["clock"].now += INVITE_TTL + timedelta(seconds=1)
    assert _accept(world["c"], token).status_code == 400
    assert world["store"].accounts == {}


def test_unknown_and_malformed_tokens_get_one_answer(world):
    for token in ("x" * 43, "short", "bad token with spaces!!!!!!!!!!", "y" * 200):
        r = _accept(world["c"], token)
        assert r.status_code == 400 and r.json()["status"] == "invalid_or_expired", token


def test_weak_password_refused_without_echo(world):
    token = _link_token(_invite(world))
    r = _accept(world["c"], token, password="short")
    assert r.status_code == 422 and "short" not in r.text and token not in r.text
    missing = world["c"].post("/auth/caregiver-invites/accept", json={"token": token})
    assert missing.status_code == 422 and token not in missing.text


def test_caregiver_signs_in_like_a_patient_without_two_factor(world):
    _linked(world)
    r = login(world["c"], NORMAL, PASSWORD)
    body = r.json()
    assert r.status_code == 200 and body["role"] == "caregiver" and body["demo"] is False
    assert "mfa_enrolment_required" not in body and "mfa_required" not in body
    assert login(world["c"], NORMAL, "wrong-password-here").status_code == 401
    assert "caregiver" not in auth.MFA_ROLES


@pytest.mark.mfa_gate
def test_two_factor_gate_never_applies_to_a_caregiver(world):
    """With the real two-factor rule on for every account (mfa_gate), a caregiver still opens its pages."""
    headers = _linked(world)
    assert world["c"].get("/patients/me/caregiving", headers=headers).status_code == 200
    assert world["c"].get(f"/patients/{P1}/caregiver-summary", headers=headers).status_code == 200


def test_second_patient_links_an_existing_caregiver_with_its_password(world, monkeypatch):
    _linked(world)
    other = "other.patient"
    monkeypatch.setitem(auth.USERS, other, {"password": auth.pwd_ctx.hash(other), "role": "patient",
                                            "name": "Other", "demo": False})
    _db_mod.account_patient_id.side_effect = lambda u: {PATIENT: P1, other: P_OTHER}.get(u)
    token = _link_token(_invite(world, who=other))
    wrong = _accept(world["c"], token, password="not-the-account-password")
    assert wrong.status_code == 400 and wrong.json()["status"] == "wrong_password"
    ok = _accept(world["c"], token)
    assert ok.status_code == 200 and ok.json()["status"] == "linked"
    headers = _h(world["c"], NORMAL, PASSWORD)
    rows = world["c"].get("/patients/me/caregiving", headers=headers).json()["patients"]
    assert {r["patient_id"] for r in rows} == {P1, P_OTHER}


def test_wrong_passwords_at_accept_count_as_failed_sign_ins_and_are_audited(world, monkeypatch):
    """A token holder cannot guess an existing caregiver's password faster than /auth/login allows."""
    _linked(world)
    other = "other.patient"
    monkeypatch.setitem(auth.USERS, other, {"password": auth.pwd_ctx.hash(other), "role": "patient",
                                            "name": "Other", "demo": False})
    _db_mod.account_patient_id.side_effect = lambda u: {PATIENT: P1, other: P_OTHER}.get(u)
    token = _link_token(_invite(world, who=other))
    for _ in range(auth.login_failures.limit):
        assert _accept(world["c"], token, password="not-the-account-password").status_code == 400
        limiter.reset()   # the per-address route limit is not what this test checks
    blocked = _accept(world["c"], token)   # even the right password, while the account is blocked
    assert blocked.status_code == 429 and blocked.json()["status"] == "rate_limited"
    assert login(world["c"], NORMAL, PASSWORD).status_code == 429   # the same counter as /auth/login
    failed = _audits(world, "accept_caregiver_invite_failed")
    assert [c.kwargs["details"]["outcome"] for c in failed] == ["wrong_password"] * auth.login_failures.limit + [
        "rate_limited"]
    assert all(NORMAL not in str(c) and PASSWORD not in str(c) and token not in str(c) for c in failed)
    auth.login_failures.reset()
    assert _accept(world["c"], token).json()["status"] == "linked"


def test_bad_token_accept_is_audited(world):
    assert _accept(world["c"], "x" * 43).status_code == 400
    [row] = _audits(world, "accept_caregiver_invite_failed")
    assert row.kwargs["details"] == {"outcome": "invalid_or_expired"}


def test_address_of_another_login_is_not_invited(world):
    r = _invite(world, email="staff@example.org")
    assert r.status_code == 202 and r.json()["status"] == "accepted"   # the same answer as a real send
    assert world["store"].links == {} and world["sender"].sent == []
    assert _accept(world["c"], _link_token(r)).status_code == 400       # the decoy link was never stored


def test_open_links_are_capped(world):
    for i in range(MAX_OPEN_LINKS):
        assert _invite(world, email=f"carer{i}@example.org").status_code == 202
    limiter.reset()   # the per-minute route limit (5) is not what this test checks
    r = _invite(world, email="one.more@example.org")
    assert r.status_code == 400 and str(MAX_OPEN_LINKS) in r.json()["message"]


def test_send_failure_leaves_no_usable_link(world):
    world["sender"].fail = True
    r = _invite(world)
    assert r.status_code == 503
    [record] = world["store"].links.values()
    assert record.revoked_at is not None


def test_bad_address(world):
    r = _invite(world, email="not-an-address")
    assert r.status_code == 400 and r.json()["status"] == "invalid"


@pytest.mark.parametrize("role_user", ["physician", "nurse", "pharmacist", "coordinator", "admin", "caregiver1"])
def test_only_patients_invite(world, role_user):
    r = world["c"].post("/patients/me/caregivers", headers=_h(world["c"], role_user), json={"email": EMAIL})
    assert r.status_code == 403


def test_patient_revoke_takes_effect_on_the_next_request(world):
    headers = _linked(world)
    assert world["c"].get(f"/patients/{P1}/caregiver-summary", headers=headers).status_code == 200
    [link] = world["c"].get("/patients/me/caregivers", headers=_h(world["c"], PATIENT)).json()["caregivers"]
    assert link["status"] == "active" and link["email"] == NORMAL
    r = world["c"].post(f"/patients/me/caregivers/{link['id']}/revoke", headers=_h(world["c"], PATIENT))
    assert r.status_code == 200 and r.json()["status"] == "revoked"
    # the same session token, the very next request
    assert world["c"].get(f"/patients/{P1}/caregiver-summary", headers=headers).status_code == 403
    assert world["c"].get("/patients/me/caregiving", headers=headers).json()["patients"] == []
    again = world["c"].post(f"/patients/me/caregivers/{link['id']}/revoke", headers=_h(world["c"], PATIENT))
    assert again.status_code == 404


def test_patient_cannot_revoke_someone_elses_link(world, monkeypatch):
    _linked(world)
    [link_id] = world["store"].links
    other = "other.patient"
    monkeypatch.setitem(auth.USERS, other, {"password": auth.pwd_ctx.hash(other), "role": "patient",
                                            "name": "Other", "demo": False})
    _db_mod.account_patient_id.side_effect = lambda u: {PATIENT: P1, other: P_OTHER}.get(u)
    r = world["c"].post(f"/patients/me/caregivers/{link_id}/revoke", headers=_h(world["c"], other))
    assert r.status_code == 404 and world["store"].links[link_id].revoked_at is None


def test_pending_invitation_can_be_revoked_before_accept(world):
    token = _link_token(_invite(world))
    [link_id] = world["store"].links
    assert world["c"].post(f"/patients/me/caregivers/{link_id}/revoke",
                           headers=_h(world["c"], PATIENT)).status_code == 200
    assert _accept(world["c"], token).status_code == 400


def test_admin_list_is_deidentified_and_a_real_admin_revokes(world, monkeypatch):
    headers = _linked(world)
    listing = world["c"].get("/caregiver-links", headers=_h(world["c"], "admin"))
    assert listing.status_code == 200
    body = listing.json()
    [row] = body["links"]
    assert set(row) == {"id", "mrn", "caregiver", "status", "created_at", "revoked_by"}
    assert NORMAL not in listing.text and P1 not in listing.text and FIRST_NAME not in listing.text
    # the demo admin's login is public: it may look, not revoke
    assert body["can_revoke"] is False
    assert world["c"].post(f"/caregiver-links/{row['id']}/revoke", headers=_h(world["c"], "admin")).status_code == 403
    monkeypatch.setitem(auth.USERS, "it.admin", {"password": auth.pwd_ctx.hash("it.admin"), "role": "admin",
                                                 "name": "IT Admin", "demo": False})
    r = world["c"].post(f"/caregiver-links/{row['id']}/revoke", headers=_h(world["c"], "it.admin"))
    assert r.status_code == 200
    assert world["c"].get(f"/patients/{P1}/caregiver-summary", headers=headers).status_code == 403


@pytest.mark.parametrize("role_user", ["physician", "nurse", "pharmacist", "coordinator", "patient1", "caregiver1"])
def test_only_admin_lists_or_revokes_all_links(world, role_user):
    headers = _h(world["c"], role_user)
    assert world["c"].get("/caregiver-links", headers=headers).status_code == 403
    assert world["c"].post("/caregiver-links/x/revoke", headers=headers).status_code == 403


# --- what the caregiver reads ---

def test_summary_is_reminders_adherence_rates_and_visits_only(world):
    headers = _linked(world)
    r = world["c"].get(f"/patients/{P1}/caregiver-summary", headers=headers)
    assert r.status_code == 200
    assert set(r.json()) == {"patient_id", "reminders", "adherence", "upcoming_visits"}
    world["summary"].assert_awaited_with(P1)


def test_unlinked_patient_is_403(world):
    headers = _linked(world)
    for ref in (P_OTHER, P_DEMO, "not-a-uuid", "PC-0000001"):
        assert world["c"].get(f"/patients/{ref}/caregiver-summary", headers=headers).status_code == 403, ref


def test_demo_caregiver_is_linked_to_demo_patient(world):
    headers = _h(world["c"], "caregiver1")
    rows = world["c"].get("/patients/me/caregiving", headers=headers).json()["patients"]
    assert [r["patient_id"] for r in rows] == [P_DEMO]
    assert world["c"].get(f"/patients/{P_DEMO}/caregiver-summary", headers=headers).status_code == 200
    assert world["c"].get(f"/patients/{P1}/caregiver-summary", headers=headers).status_code == 403


def test_demo_patient_sees_its_caregiver_but_cannot_change_links(world):
    headers = _h(world["c"], "patient1")
    body = world["c"].get("/patients/me/caregivers", headers=headers).json()
    assert body["can_manage"] is False
    [link] = body["caregivers"]
    assert link["status"] == "active" and link["email"] == "c***@example.test"
    assert world["c"].post("/patients/me/caregivers", headers=headers, json={"email": EMAIL}).status_code == 403
    assert world["c"].post(f"/patients/me/caregivers/{link['id']}/revoke", headers=headers).status_code == 403


def test_demo_caregiver_signs_in_only_through_the_demo_email_form(world):
    r = world["c"].post("/auth/login", json={"username": "caregiver1", "password": "caregiver1"})
    assert r.status_code == 403
    demo = login(world["c"], "caregiver1")
    assert demo.status_code == 200 and demo.json()["role"] == "caregiver"


# --- every other route refuses a caregiver ---

# The caregiver's own pages, plus two account routes open to every signed-in role that carry no patient data:
# /auth/me (role and permissions) and /auth/mfa/status ({"applies": false} for a caregiver)
ALLOWED = {("GET", "/auth/me"), ("GET", "/auth/mfa/status"), ("GET", "/patients/me/caregiving"),
           ("GET", "/patients/{patient_id}/caregiver-summary")}
# Public routes that answer 401 to wrong credentials whoever calls them
PUBLIC_401 = {("POST", "/auth/login")}
# Query strings a route needs before it reaches the role and patient checks (else it answers 400 to every role)
QUERY = {"/fhir/Patient": "?identifier=PC-0000001"}


def _concrete(path: str) -> str:
    out = path.replace("{patient_id}", P1)
    while "{" in out:
        start, end = out.index("{"), out.index("}")
        out = out[:start] + "x1" + out[end + 1:]
    return out


def _status(c, method, url, headers):
    try:
        return c.request(method, url, headers=headers, json={} if method in ("POST", "PUT", "PATCH") else None)\
            .status_code
    except Exception:   # a public route that reaches the mocked database: not a caregiver answer either way
        return 500


@pytest.mark.parametrize("who", ["demo", "real"])
def test_caregiver_route_walk(world, who):
    """Every route of the app, called with a caregiver session: only ALLOWED answer 200. A route that refuses an
    anonymous caller with 401 answers 403 to the caregiver; a route open without a session (sign-in, health, public
    forms, machine-token routes) gives the caregiver exactly what it gives an anonymous caller."""
    from app.main import app

    c = world["c"]
    headers = _h(c, "caregiver1") if who == "demo" else _linked(world)
    if who == "demo":
        c.get("/patients/me/caregiving", headers=headers)   # writes the demo link, as the caregiver page does
        _db_mod.account_patient_id.side_effect = None
    patient = P_DEMO if who == "demo" else P1
    checked, wrong = 0, []
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        for method in sorted(route.methods - {"HEAD"}):
            url = _concrete(route.path).replace(P1, patient) + QUERY.get(route.path, "")
            got = _status(c, method, url, headers)
            checked += 1
            if (method, route.path) in ALLOWED:
                if got != 200:
                    wrong.append((method, route.path, got, "allowed"))
                continue
            anon = _status(c, method, url, {})
            if (method, route.path) in PUBLIC_401:
                if got != anon:
                    wrong.append((method, route.path, got, f"anonymous gets {anon}"))
            elif anon == 401:
                if got != 403:
                    wrong.append((method, route.path, got, "needs 403"))
            elif got != anon:
                wrong.append((method, route.path, got, f"anonymous gets {anon}"))
    assert checked > 100
    assert not wrong, wrong


# --- audit rows and log lines ---

def test_every_step_is_audited_without_phi(world, caplog):
    caplog.set_level(logging.DEBUG)
    headers = _linked(world)
    world["c"].get("/patients/me/caregiving", headers=headers)
    world["c"].get(f"/patients/{P1}/caregiver-summary", headers=headers)
    [link_id] = world["store"].links
    world["c"].post(f"/patients/me/caregivers/{link_id}/revoke", headers=_h(world["c"], PATIENT))
    for action in ("invite_caregiver", "accept_caregiver_invite", "view_caregiver_patients",
                   "view_caregiver_summary", "revoke_caregiver"):
        assert len(_audits(world, action)) == 1, action
    [summary_row] = _audits(world, "view_caregiver_summary")
    assert summary_row.kwargs["patient_id"] == P1 and summary_row.args[:2] == (NORMAL, "caregiver")
    for call in world["audit"].await_args_list:
        details = str(call.kwargs.get("details"))
        for secret in (NORMAL, EMAIL, FIRST_NAME, MEDICATION, PASSWORD):
            assert secret not in details, (call.args[2], secret)
    logged = "\n".join(r.getMessage() for r in caplog.records)
    for secret in (NORMAL, EMAIL, FIRST_NAME, MEDICATION, PASSWORD):
        assert secret not in logged, secret


def test_refused_caregiver_read_is_audited(world, refusals):
    headers = _linked(world)
    assert world["c"].get(f"/patients/{P_OTHER}/caregiver-summary", headers=headers).status_code == 403
    [row] = [r for r in refusals.rows if r["resource"] == "/patients/{patient_id}/caregiver-summary"]
    assert row["role"] == "caregiver" and row["details"]["outcome"] == "denied"


def test_caregiver_session_ends_with_its_account(world):
    headers = _linked(world)
    world["store"].accounts[NORMAL]["token_version"] = 1   # as a password reset would
    assert world["c"].get("/patients/me/caregiving", headers=headers).status_code == 401
