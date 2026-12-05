"""FR-3.3.5 follow-ups on the mocked database: a caregiver resets its password through the same reset flow, answers
and limits as a patient, and a caregiver can end its own link. The route walk in tests/test_caregivers.py still
holds: the end route answers 403 to a caregiver with no such active link of its own, like every other refusal.
The Postgres parts are in tests/test_caregiver_self_service_pg.py.
"""
import asyncio

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from app.data.models_caregivers import SqlCaregiverCredentials
from app.services.auth import pwd_ctx
from app.services.caregivers import INVITE_TTL
from app.services.password_reset import CAREGIVER, PATIENT, STAFF, AccountCredentials, PasswordResetService
from tests.notifications_fakes import InMemoryCredentialStore, InMemoryResetStore
from tests.onboarding_fakes import Clock, RecordingSender
from tests.test_caregivers import (  # noqa: F401  (world is a fixture)
    EMAIL,
    NORMAL,
    P1,
    P_DEMO,
    PASSWORD,
    _accept,
    _audits,
    _h,
    _invite,
    _link_token,
    _linked,
    world,
)
from tests.test_caregivers import (
    PATIENT as PATIENT_LOGIN,
)

NEW_PASSWORD = "a brand new caregiver passphrase"


def run(coro):
    return asyncio.run(coro)


# --- a caregiver ends its own link ---

def _my_link(w, headers):
    [row] = w["c"].get("/patients/me/caregiving", headers=headers).json()["patients"]
    return row["link_id"]


def test_a_caregiver_ends_its_own_link_and_loses_access_at_once(world):  # noqa: F811
    carer = _linked(world)
    listing = world["c"].get("/patients/me/caregiving", headers=carer).json()
    assert listing["can_end"] is True
    link_id = listing["patients"][0]["link_id"]

    r = world["c"].post(f"/patients/me/caregiving/{link_id}/end", headers=carer)
    assert r.status_code == 200 and r.json() == {"status": "ended", "id": link_id}
    assert world["c"].get(f"/patients/{P1}/caregiver-summary", headers=carer).status_code == 403
    assert world["c"].get("/patients/me/caregiving", headers=carer).json()["patients"] == []

    # the patient sees the link as revoked; the record says the caregiver ended it
    [link] = world["c"].get("/patients/me/caregivers", headers=_h(world["c"], PATIENT_LOGIN)).json()["caregivers"]
    assert link["status"] == "revoked"
    assert world["store"].links[link_id].revoked_by_role == "caregiver"

    [row] = _audits(world, "end_caregiver_link")
    assert row.args[:2] == (NORMAL, "caregiver") and row.kwargs["patient_id"] == P1
    assert row.kwargs["details"] == {"ok": True, "status": "revoked", "link_id": link_id,
                                     "email_ref": row.kwargs["details"]["email_ref"]}
    assert NORMAL not in str(row.kwargs["details"]) and EMAIL not in str(row.kwargs["details"])


def test_ending_twice_or_an_unknown_or_someone_elses_link_gets_one_403(world, monkeypatch):  # noqa: F811
    carer = _linked(world)
    link_id = _my_link(world, carer)
    # a second caregiver, linked to the same patient by its own invitation
    other_email = "second.carer@example.org"
    assert _accept(world["c"], _link_token(_invite(world, email=other_email))).status_code == 200
    other = _h(world["c"], other_email, PASSWORD)
    other_link = _my_link(world, other)

    answers = [world["c"].post(f"/patients/me/caregiving/{lid}/end", headers=carer)
               for lid in (other_link, "no-such-link", "00000000-0000-4000-8000-000000000999")]
    assert world["c"].post(f"/patients/me/caregiving/{link_id}/end", headers=carer).status_code == 200
    answers.append(world["c"].post(f"/patients/me/caregiving/{link_id}/end", headers=carer))
    assert {a.status_code for a in answers} == {403}
    assert len({a.text for a in answers}) == 1
    # the other caregiver's link is untouched
    assert world["c"].get(f"/patients/{P1}/caregiver-summary", headers=other).status_code == 200
    assert len(_audits(world, "end_caregiver_link")) == 1


def test_a_pending_invitation_cannot_be_ended_by_its_address(world):  # noqa: F811
    # an accepted caregiver cannot end a link that was sent to its address but not accepted yet
    from app.services.caregivers import LinkRecord

    carer = _linked(world)
    now = world["clock"]()
    pending_id = "pending-link"      # another patient's invitation to the same address, not accepted yet
    run(world["store"].add(LinkRecord(id=pending_id, patient_id=P_DEMO, email=NORMAL, token_sha256="p" * 64,
                                      invited_by="someone", created_at=now, expires_at=now + INVITE_TTL)))
    r = world["c"].post(f"/patients/me/caregiving/{pending_id}/end", headers=carer)
    assert r.status_code == 403
    assert world["store"].links[pending_id].revoked_at is None


def test_the_demo_caregiver_only_looks(world):  # noqa: F811
    demo = _h(world["c"], "caregiver1")
    listing = world["c"].get("/patients/me/caregiving", headers=demo).json()
    assert listing["can_end"] is False
    link_id = listing["patients"][0]["link_id"]
    assert world["c"].post(f"/patients/me/caregiving/{link_id}/end", headers=demo).status_code == 403
    assert world["c"].get(f"/patients/{P_DEMO}/caregiver-summary", headers=demo).status_code == 200


@pytest.mark.parametrize("who", ["patient", "physician", "admin"])
def test_only_a_caregiver_ends_a_caregiver_link(world, who):  # noqa: F811
    carer = _linked(world)
    link_id = _my_link(world, carer)
    login_name = {"patient": PATIENT_LOGIN, "physician": "physician", "admin": "admin"}[who]
    headers = _h(world["c"], login_name)
    assert world["c"].post(f"/patients/me/caregiving/{link_id}/end", headers=headers).status_code == 403
    assert world["c"].post(f"/patients/me/caregiving/{link_id}/end").status_code == 401
    assert world["store"].links[link_id].revoked_at is None


# --- password reset for caregiver accounts ---

@pytest.fixture()
def reset(monkeypatch):
    from app.routers import password_reset as routes

    audits = []

    async def fake_audit(*args, **kwargs):
        audits.append((args, kwargs))

    monkeypatch.setattr("app.data.database_pg.log_audit", fake_audit)
    staff = InMemoryCredentialStore({})
    patients = InMemoryCredentialStore({})
    carers = InMemoryCredentialStore({NORMAL: NORMAL})
    sender, store = RecordingSender(), InMemoryResetStore()
    service = PasswordResetService(store=store, sender=sender, clock=Clock(),
                                   credentials=AccountCredentials(staff=staff, patients=patients, caregivers=carers),
                                   reset_url="http://localhost:3000/reset-password/confirm")
    app = FastAPI()
    app.include_router(routes.router)
    routes.set_password_reset_service(service)
    yield {"client": TestClient(app), "staff": staff, "patients": patients, "carers": carers, "sender": sender,
           "store": store, "audits": audits}
    routes.set_credential_store(None)


def test_a_caregiver_resets_its_password_through_the_patient_reset_routes(reset):
    s = reset
    r = s["client"].post("/auth/password-reset/request", json={"email": EMAIL})
    nobody = s["client"].post("/auth/password-reset/request", json={"email": "nobody@example.org"})
    assert r.status_code == nobody.status_code == 202 and r.text == nobody.text   # same answer as any address
    [message] = s["sender"].sent
    token = message.link.split("token=", 1)[1]
    (row,) = s["store"].rows.values()
    assert row.username == f"{CAREGIVER}:{NORMAL}"

    ok = s["client"].post("/auth/password-reset/confirm", json={"token": token, "new_password": NEW_PASSWORD})
    assert ok.status_code == 200 and ok.json()["status"] == "password_updated"
    assert pwd_ctx.verify(NEW_PASSWORD, s["carers"].hashes[NORMAL])
    again = s["client"].post("/auth/password-reset/confirm", json={"token": token, "new_password": NEW_PASSWORD})
    assert again.status_code == 400

    details = [a[1]["details"] for a in s["audits"]]
    assert {d.get("account_kind") for d in details if d.get("account_ref")} == {CAREGIVER}
    assert sum(1 for d in details if d.get("status") == "password_updated") == 1
    assert NORMAL not in repr(s["audits"]) and token not in repr(s["audits"]) and NEW_PASSWORD not in repr(s["audits"])


def test_caregiver_reset_has_the_patient_limits(reset, monkeypatch):
    from app.services import password_reset as pr
    from app.services.rate_limit import limiter

    monkeypatch.setattr(limiter, "enabled", False)
    for _ in range(pr.EMAIL_LIMIT + 2):
        assert reset["client"].post("/auth/password-reset/request", json={"email": EMAIL}).status_code == 202
    assert len(reset["sender"].sent) == pr.EMAIL_LIMIT


def test_a_caregiver_reset_only_reaches_the_caregiver_store():
    # accept refuses an address another kind of login holds (services/caregivers.py, accept), so the app never creates
    # this; here to prove the stores stay apart
    shared = "both.kinds@example.org"
    staff, patients, carers = (InMemoryCredentialStore({shared: shared}) for _ in range(3))
    creds = AccountCredentials(staff=staff, patients=patients, caregivers=carers)
    assert run(creds.update_password_hash(f"{CAREGIVER}:{shared}", "c-hash"))
    assert carers.hashes[shared] == "c-hash"
    assert staff.hashes[shared] == patients.hashes[shared] == "old-hash"
    # staff and patients still come first, as at /auth/login
    assert run(creds.find_reset_account(shared)) == f"{STAFF}:{shared}"
    only_carer = AccountCredentials(staff=InMemoryCredentialStore({}), patients=InMemoryCredentialStore({}),
                                    caregivers=carers)
    assert run(only_carer.find_reset_account(shared)) == f"{CAREGIVER}:{shared}"
    # without a caregiver store (the two-argument form), a caregiver id is refused, never sent to another store
    two = AccountCredentials(staff=staff, patients=patients)
    assert run(two.update_password_hash(f"{CAREGIVER}:{shared}", "x")) is False
    assert run(two.find_reset_account("nobody@example.org")) is None
    assert staff.hashes[shared] == patients.hashes[shared] == "old-hash"
    assert PATIENT in two.stores and CAREGIVER not in two.stores


def test_the_demo_caregiver_is_never_resettable():
    # no database is reached: both checks refuse a demo login before any query
    store = SqlCaregiverCredentials()
    assert run(store.find_reset_account("caregiver1")) is None
    assert run(store.update_password_hash("caregiver1", "x")) is False


def test_startup_registers_the_caregiver_store(monkeypatch):
    import app.routers.password_reset as routes
    from app.data.patient_accounts import wire_onboarding

    monkeypatch.setattr(routes, "_credentials", None)
    wire_onboarding()
    assert isinstance(routes._credentials.stores[CAREGIVER], SqlCaregiverCredentials)
