"""Admin-issued staff invitations through the real app: invite, list, revoke, accept, log in with the invited role.

The database is mocked as in the other API tests: the invite store and the staff directory (staff_accounts,
care_team, patient MRNs) are in-memory stand-ins below, and visibility's care_team_has reads the same team map.
Everything else is the production path: main.py's router, require_role, bcrypt, auth.authenticate, the JWT
and the visibility checks on /patients/{id}.
"""
import json
import logging
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest

import app.data.database_pg as _db_mod
from app.routers import staff_invites as routes
from app.services import auth
from app.services.email_sender import EmailSendError, SendResult
from app.services.staff_invites import (
    INVITABLE_ROLES,
    AccountExists,
    InviteInputError,
    InviteRecord,
    StaffInviteService,
    TeamRequest,
    build_invite_email,
    mask_email,
)
from tests.conftest import auth_header
from tests.onboarding_fakes import InMemoryPatientAccounts

P1 = "00000000-0000-4000-8000-0000000000b1"
P2 = "00000000-0000-4000-8000-0000000000b2"
P3 = "00000000-0000-4000-8000-0000000000b3"
MRNS = {"PC-0000101": P1, "PC-0000102": P2, "PC-0000103": P3}
EMAIL = "New.Nurse@Clinic.example"
NORMAL = EMAIL.lower()
PASSWORD = "a-long-staff-password"
ACCEPT_URL = "https://predictive-care.vercel.app/invite/accept"
# A configured (AUTH_USERS) admin: only a real admin sends invites; the demo admin may only list them
ADMIN = "it.admin"


# A configured physician who is not a demo login: only a real physician decides a copied care team (L-9)
REAL_PHYSICIAN = "dr.real"


@contextmanager
def real_physician(name=REAL_PHYSICIAN):
    auth.USERS[name] = {"password": auth.pwd_ctx.hash(name), "role": "physician", "name": "Dr Real", "demo": False}
    try:
        yield name
    finally:
        auth.USERS.pop(name, None)


class Clock:
    def __init__(self):
        self.now = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)

    def __call__(self):
        return self.now


class InMemoryInviteStore:
    def __init__(self):
        self.rows: dict[str, InviteRecord] = {}

    async def add(self, record):
        self.rows[record.id] = replace(record)

    async def get(self, invite_id):
        row = self.rows.get(invite_id)
        return replace(row) if row else None

    async def get_by_hash(self, token_sha256):
        return next((replace(r) for r in self.rows.values() if r.token_sha256 == token_sha256), None)

    async def list_recent(self, limit):
        return [replace(r) for r in sorted(self.rows.values(), key=lambda r: r.created_at, reverse=True)][:limit]

    async def has_pending(self, email, now):
        return any(r.email == email and r.status(now) == "pending" for r in self.rows.values())

    async def _set_once(self, invite_id, at, attr):
        row = self.rows.get(invite_id)
        if row is None or row.status(at) != "pending":
            return False
        setattr(row, attr, at)
        return True

    async def mark_accepted(self, invite_id, at):
        return await self._set_once(invite_id, at, "accepted_at")

    async def mark_revoked(self, invite_id, at):
        return await self._set_once(invite_id, at, "revoked_at")


class InMemoryStaffDirectory:
    """staff_accounts + care_team + care_team_requests + patients.mrn. The seeded demo physician has P1 and P2 on
    its team."""

    def __init__(self, patient_accounts=None):
        self.accounts: dict[str, dict] = {}
        self.team: dict[str, set[str]] = {"physician": {P1, P2}, "nurse": {P1}}
        self.patients = patient_accounts or InMemoryPatientAccounts()
        # (invite_id, patient_id) -> the held row of a copied care team (L-9)
        self.held: dict[tuple[str, str], dict] = {}

    async def account_exists(self, email):
        address = email.lower()
        return address in self.accounts or address in auth.USERS or address in self.patients.by_email

    async def staff_role(self, username):
        if username in auth.USERS:
            return auth.USERS[username]["role"]
        return self.accounts.get(username.lower(), {}).get("role")

    async def team_of(self, username):
        return sorted(self.team.get(username, set()))

    async def patient_id_for_mrn(self, mrn):
        return MRNS.get(mrn.upper())

    async def create_account(self, username, role, password_hash, invited_by, patient_ids, held=None):
        if username in self.accounts:
            raise AccountExists()
        self.accounts[username] = {"role": role, "password_hash": password_hash, "invited_by": invited_by}
        self.team.setdefault(username, set()).update(patient_ids)
        for pid in (held.patient_ids if held else []):
            self.held[(held.invite_id, pid)] = {"staff": username, "role": role, "source": held.source,
                                                "invited_by": invited_by, "created_at": datetime.now(UTC),
                                                "decision": None, "decided_by": None}

    def _open_for(self, physician, invite_id=None):
        mine = self.team.get(physician, set())
        return [(key, row) for key, row in self.held.items()
                if row["decision"] is None and row["staff"] != physician and key[1] in mine
                and (invite_id is None or key[0] == invite_id)]

    async def requests_for_physician(self, physician):
        out = {}
        for (invite_id, pid), row in self._open_for(physician):
            req = out.setdefault(invite_id, TeamRequest(invite_id, row["staff"], row["role"], row["source"],
                                                        row["invited_by"], row["created_at"], []))
            req.mrns.append({v: k for k, v in MRNS.items()}[pid])
        return list(out.values())

    async def decide_requests(self, invite_id, physician, decision, at):
        decided = []
        for (_, pid), row in self._open_for(physician, invite_id):
            row.update(decision=decision, decided_by=physician)
            if decision == "confirmed":
                self.team.setdefault(row["staff"], set()).add(pid)
            decided.append(pid)
        return decided

    async def request_counts(self, invite_ids):
        out = {}
        for (invite_id, _), row in self.held.items():
            if invite_id in invite_ids:
                counts = out.setdefault(invite_id, {"pending": 0, "confirmed": 0, "declined": 0})
                counts[row["decision"] or "pending"] += 1
        return out

    def lookup_login(self, username):
        address = (username or "").strip().lower()
        row = self.accounts.get(address)
        if not row:
            return None
        return {"username": address, "role": row["role"], "password_hash": row["password_hash"],
                "name": row["role"].capitalize()}


class CapturingSender:
    def __init__(self, name="console", fail=False):
        self.name, self.fail = name, fail
        self.sent = []

    def send(self, message):
        if self.fail:
            raise EmailSendError("smtp send failed: OSError")
        self.sent.append(message)
        link = message.link if self.name == "console" else None
        return SendResult(provider=self.name, message_id="m-1", verification_link=link)


def _detail(patient_id):
    mrn = {v: k for k, v in MRNS.items()}.get(patient_id)
    return {"patient_id": patient_id, "mrn": mrn, "first_name": "Synthetic", "last_name": "Patient",
            "diagnoses": [], "medications": [], "labs": []} if mrn else None


@pytest.fixture()
def world(client, monkeypatch):
    clock = Clock()
    store, directory, sender = InMemoryInviteStore(), InMemoryStaffDirectory(), CapturingSender()
    service = StaffInviteService(store=store, directory=directory, sender=sender, accept_url=ACCEPT_URL, clock=clock)
    routes.set_staff_invite_service(service)
    auth.set_staff_lookup(directory.lookup_login)
    monkeypatch.setitem(auth.USERS, ADMIN, {"password": auth.pwd_ctx.hash(ADMIN), "role": "admin",
                                            "name": "IT Admin", "demo": False})
    audit = AsyncMock()
    monkeypatch.setattr(_db_mod, "log_audit", audit)
    monkeypatch.setattr("app.main.log_audit", audit)
    monkeypatch.setattr(_db_mod, "care_team_has",
                        AsyncMock(side_effect=lambda u, p: p in directory.team.get(u, set())))
    monkeypatch.setattr(_db_mod, "patient_id_for_mrn", AsyncMock(side_effect=lambda m: MRNS.get(m.upper())))
    monkeypatch.setattr("app.main.get_patient_detail", AsyncMock(side_effect=_detail))
    yield {"c": client, "store": store, "dir": directory, "sender": sender, "clock": clock, "service": service,
           "audit": audit}
    routes.set_staff_invite_service(None)
    auth.set_staff_lookup(auth._default_staff_lookup)


def _token(client, username):
    r = client.post("/auth/login", json={"username": username, "password": username})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _invite(w, email=EMAIL, role="nurse", **extra):
    r = w["c"].post("/staff/invites", headers=auth_header(_token(w["c"], ADMIN)),
                    json={"email": email, "role": role, **extra})
    return r


def _link_token(response):
    return response.json()["invite_link"].split("token=", 1)[1]


def _accept(c, token, password=PASSWORD):
    return c.post("/staff/invites/accept", json={"token": token, "password": password})


# --- who may invite, and which roles ---

@pytest.mark.parametrize("username", ["physician", "nurse", "pharmacist", "coordinator", "patient1"])
def test_only_the_admin_may_invite_list_or_revoke(world, username):
    c = world["c"]
    headers = auth_header(_token(c, username))
    assert c.post("/staff/invites", headers=headers, json={"email": EMAIL, "role": "nurse"}).status_code == 403
    assert c.get("/staff/invites", headers=headers).status_code == 403
    assert c.post("/staff/invites/00000000-0000-4000-8000-000000000000/revoke", headers=headers).status_code == 403
    assert world["store"].rows == {} and world["sender"].sent == []


def test_invite_needs_a_token(world):
    assert world["c"].post("/staff/invites", json={"email": EMAIL, "role": "nurse"}).status_code == 401


def test_invite_staff_is_admin_only_and_view_only_for_restricted_demo(world, monkeypatch):
    assert auth.roles_with("invite_staff") == ["admin"]
    assert "invite_staff" in auth.DEMO_DENIED
    monkeypatch.setattr(auth.settings, "demo_full_role", "physician")
    demo_admin = auth_header(_token(world["c"], "admin"))
    assert world["c"].post("/staff/invites", headers=demo_admin, json={"email": EMAIL, "role": "nurse"}).status_code == 403


@pytest.mark.parametrize("role", ["admin", "patient", "machine", ""])
def test_role_allowlist(world, role):
    assert _invite(world, role=role).status_code == 422
    assert world["store"].rows == {}


@pytest.mark.asyncio
async def test_service_refuses_roles_outside_the_allowlist():
    service = StaffInviteService(InMemoryInviteStore(), InMemoryStaffDirectory(), CapturingSender(), ACCEPT_URL)
    for role in ("admin", "patient"):
        with pytest.raises(InviteInputError):
            await service.create_invite("admin", EMAIL, role)
    assert set(INVITABLE_ROLES) == {"physician", "nurse", "pharmacist", "coordinator"}


# --- create, list, revoke ---

def test_create_stores_only_the_hash_and_emails_the_link(world):
    r = _invite(world, care_team_mrns=["pc-0000101"])
    assert r.status_code == 202, r.text
    token = _link_token(r)
    assert r.json()["invite_link"].startswith(ACCEPT_URL + "?token=")
    (row,) = world["store"].rows.values()
    assert row.email == NORMAL and row.role == "nurse" and row.care_team_mrns == ["PC-0000101"]
    assert token not in json.dumps(row.__dict__, default=str)
    assert row.expires_at - row.created_at == timedelta(hours=48)
    (mail,) = world["sender"].sent
    assert mail.to == NORMAL and token in mail.text and "nurse" in mail.text


def test_real_provider_does_not_return_the_link(world):
    world["sender"].name = "smtp"
    r = _invite(world)
    assert r.status_code == 202 and "invite_link" not in r.json()
    assert len(world["sender"].sent) == 1


def test_send_failure_revokes_the_invite(world):
    world["sender"].fail = True
    r = _invite(world)
    assert r.status_code == 503
    (row,) = world["store"].rows.values()
    assert row.revoked_at is not None


def test_unknown_mrn_and_unknown_peer_are_refused(world):
    assert _invite(world, care_team_mrns=["PC-9999999"]).status_code == 400
    assert _invite(world, same_team_as="nobody").status_code == 400
    assert _invite(world, same_team_as="admin").status_code == 400  # not a care-team role
    assert world["store"].rows == {}


def test_list_masks_the_email_and_shows_status_and_mrns_only(world):
    _invite(world, care_team_mrns=["PC-0000102"])
    r = world["c"].get("/staff/invites", headers=auth_header(_token(world["c"], "admin")))
    assert r.status_code == 200
    (inv,) = r.json()["invites"]
    assert inv["email_masked"] == "n***@clinic.example" and inv["status"] == "pending"
    assert inv["care_team_mrns"] == ["PC-0000102"] and inv["role"] == "nurse"
    text = r.text.lower()
    assert NORMAL not in text and "synthetic" not in text and "first_name" not in text and P2 not in text


def test_revoke_then_accept_fails(world):
    r = _invite(world)
    token, invite_id = _link_token(r), r.json()["invite_id"]
    admin = auth_header(_token(world["c"], ADMIN))
    assert world["c"].post(f"/staff/invites/{invite_id}/revoke", headers=admin).json()["status"] == "revoked"
    assert world["c"].post(f"/staff/invites/{invite_id}/revoke", headers=admin).status_code == 404
    assert world["c"].post("/staff/invites/not-a-uuid/revoke", headers=admin).status_code == 404
    assert _accept(world["c"], token).status_code == 400
    listed = world["c"].get("/staff/invites", headers=admin).json()["invites"]
    assert listed[0]["status"] == "revoked" and world["dir"].accounts == {}


# --- accept ---

def test_token_is_single_use(world):
    token = _link_token(_invite(world))
    first = _accept(world["c"], token)
    assert first.status_code == 200, first.text
    assert first.json() == {"status": "created", "username": NORMAL, "role": "nurse",
                            "message": first.json()["message"]}
    again = _accept(world["c"], token, password="another-long-password")
    assert again.status_code == 400 and again.json()["status"] == "invalid_or_expired"
    assert world["dir"].accounts[NORMAL]["role"] == "nurse"


def test_token_expires_after_48_hours(world):
    token = _link_token(_invite(world))
    world["clock"].now += timedelta(hours=48)
    assert _accept(world["c"], token).status_code == 400
    listed = world["c"].get("/staff/invites", headers=auth_header(_token(world["c"], "admin"))).json()["invites"]
    assert listed[0]["status"] == "expired"


def test_unknown_and_malformed_tokens_get_the_generic_answer(world):
    for token in ("x" * 43, "short", "bad token with spaces!!", "y" * 500):
        r = _accept(world["c"], token)
        assert r.status_code == 400 and r.json()["status"] == "invalid_or_expired"
        assert token not in r.text


def test_short_password_is_refused_without_echo(world):
    token = _link_token(_invite(world))
    r = _accept(world["c"], token, password="short-pw-11")
    assert r.status_code == 422 and "short-pw-11" not in r.text and token not in r.text
    assert _accept(world["c"], token).status_code == 200  # the token was not used up


def test_accepted_account_logs_in_with_exactly_the_invited_role_and_its_care_team(world):
    c = world["c"]
    token = _link_token(_invite(world, role="coordinator", care_team_mrns=["PC-0000103"], same_team_as="nurse"))
    assert _accept(c, token).status_code == 200
    stored = world["dir"].accounts[NORMAL]
    assert stored["password_hash"].startswith("$2") and stored["invited_by"] == ADMIN
    # the MRN is granted at once; the nurse's copied patient P1 waits for a physician on its team (L-9)
    assert world["dir"].team[NORMAL] == {P3}
    ((invite_id, held),) = world["dir"].held
    assert held == P1
    world["dir"].team[REAL_PHYSICIAN] = {P1}
    with real_physician():
        confirm = c.post(f"/staff/care-team-requests/{invite_id}/confirm",
                         headers=auth_header(_token(c, REAL_PHYSICIAN)))
    assert confirm.status_code == 200, confirm.text
    assert world["dir"].team[NORMAL] == {P1, P3}

    login = c.post("/auth/login", json={"username": EMAIL, "password": PASSWORD})
    assert login.status_code == 200, login.text
    body = login.json()
    assert body["role"] == "coordinator" and body["username"] == NORMAL and body["demo"] is False
    me = c.get("/auth/me", headers=auth_header(body["token"])).json()
    assert me["role"] == "coordinator" and me["visibility"]["scope"] == "care_team"
    assert "invite_staff" not in me["permissions"] and "approve_recommendations" not in me["permissions"]

    headers = auth_header(body["token"])
    assert c.get(f"/patients/{P1}", headers=headers).status_code == 200
    assert c.get(f"/patients/{P3}", headers=headers).status_code == 200
    assert c.get(f"/patients/{P2}", headers=headers).status_code == 403
    assert c.post("/auth/login", json={"username": EMAIL, "password": "wrong-password-x"}).status_code == 401


@pytest.mark.parametrize("role", INVITABLE_ROLES)
def test_each_invitable_role_logs_in_as_itself(world, role):
    token = _link_token(_invite(world, role=role))
    assert _accept(world["c"], token).status_code == 200
    login = world["c"].post("/auth/login", json={"username": NORMAL, "password": PASSWORD}).json()
    assert login["role"] == role


def test_a_tampered_staff_row_with_admin_role_cannot_log_in(world):
    world["dir"].accounts["x@clinic.example"] = {"role": "admin", "invited_by": "admin",
                                                  "password_hash": auth.pwd_ctx.hash(PASSWORD)}
    assert world["c"].post("/auth/login", json={"username": "x@clinic.example",
                                                "password": PASSWORD}).status_code == 401


def test_patient_sign_up_logins_still_work_through_the_chain(world):
    patients = InMemoryPatientAccounts()
    patients.by_email["p@mail.example"] = P1
    patients.password_hash["p@mail.example"] = auth.pwd_ctx.hash(PASSWORD)
    auth.set_account_lookup(patients.lookup_login)
    try:
        token = _link_token(_invite(world))
        assert _accept(world["c"], token).status_code == 200
        patient = world["c"].post("/auth/login", json={"username": "p@mail.example", "password": PASSWORD})
        assert patient.status_code == 200 and patient.json()["role"] == "patient"
        staff = world["c"].post("/auth/login", json={"username": NORMAL, "password": PASSWORD})
        assert staff.json()["role"] == "nurse"
        assert world["c"].post("/auth/login", json={"username": "admin", "password": "admin"}).status_code == 200
    finally:
        auth.set_account_lookup(None)


# --- generic duplicates, and nothing secret leaks ---

def test_duplicate_email_gets_the_generic_response(world):
    first = _invite(world)
    world["dir"].accounts["staff@clinic.example"] = {"role": "nurse", "password_hash": "x", "invited_by": "admin"}
    world["dir"].patients.by_email["patient@clinic.example"] = P2
    pending = _invite(world)                       # a pending invite for the same address
    staff = _invite(world, email="Staff@Clinic.example")
    patient = _invite(world, email="patient@clinic.example")
    for r in (pending, staff, patient):
        assert r.status_code == first.status_code == 202
        assert set(r.json()) == set(first.json())
        assert r.json()["status"] == first.json()["status"] and r.json()["message"] == first.json()["message"]
        assert _accept(world["c"], _link_token(r)).status_code == 400  # the decoy token was never stored
    assert len(world["store"].rows) == 1 and len(world["sender"].sent) == 1


def test_no_token_or_password_in_logs_audit_or_responses(world, caplog):
    caplog.set_level(logging.DEBUG)
    world["sender"].name = "smtp"
    r = _invite(world, care_team_mrns=["PC-0000101"])
    token = world["sender"].sent[0].link.split("token=", 1)[1]
    responses = [r.text, _accept(world["c"], "short").text, _accept(world["c"], token).text,
                 _accept(world["c"], token).text,
                 world["c"].get("/staff/invites", headers=auth_header(_token(world["c"], "admin"))).text]
    login = world["c"].post("/auth/login", json={"username": NORMAL, "password": PASSWORD})
    assert login.status_code == 200
    audit = json.dumps([[c.args, c.kwargs] for c in world["audit"].await_args_list], default=str)
    logs = "\n".join(rec.getMessage() for rec in caplog.records)
    for blob in [*responses, audit, logs]:
        assert token not in blob and PASSWORD not in blob
    assert NORMAL not in logs
    # The admin's rows carry an email_ref, never the invitee address (the new login's own rows use its username).
    admin_rows = json.dumps([c.kwargs for c in world["audit"].await_args_list if c.args[0] == ADMIN], default=str)
    assert NORMAL not in admin_rows
    actions = [c.args[2] for c in world["audit"].await_args_list]
    assert "invite_staff" in actions and "accept_staff_invite" in actions and "list_staff_invites" in actions


def test_mask_email_and_invite_email():
    assert mask_email("jane.doe@hospital.org") == "j***@hospital.org"
    msg = build_invite_email("a@b.example", "https://x.example/invite/accept?token=abc", "nurse", 48)
    assert "48 hours" in msg.text and "abc" in msg.html and "Create account" in msg.text


def test_bad_email_configuration_answers_503(client, monkeypatch):
    routes.set_staff_invite_service(None)
    monkeypatch.setenv("EMAIL_PROVIDER", "smtp")
    monkeypatch.delenv("SMTP_HOST", raising=False)
    r = client.post("/staff/invites/accept", json={"token": "x" * 43, "password": PASSWORD})
    assert r.status_code == 503
    routes.set_staff_invite_service(None)
