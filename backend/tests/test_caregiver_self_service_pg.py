"""FR-3.3.5 follow-ups on a real Postgres (PC_TEST_DATABASE_URL, see tests/conftest.py): a caregiver ends its own
link through the API, and a caregiver password reset writes caregiver_accounts only and ends older sessions.
"""
import pytest
from sqlalchemy import text

from app.data.models_caregivers import SqlCaregiverCredentials
from app.services.auth import pwd_ctx
from tests.conftest import auth_header, login
from tests.test_caregivers_pg import (  # noqa: F401  (api is a fixture)
    CARER,
    CARER_PASSWORD,
    P1,
    PATIENT_EMAIL,
    PATIENT_PASSWORD,
    _h,
    api,
)

pytestmark = pytest.mark.postgres

NEW_PASSWORD = "a brand new caregiver passphrase"


def _linked(http):
    patient = _h(http, PATIENT_EMAIL, PATIENT_PASSWORD)
    r = http.post("/patients/me/caregivers", headers=patient, json={"email": CARER})
    token = r.json()["invite_link"].split("token=", 1)[1]
    assert http.post("/auth/caregiver-invites/accept", json={"token": token, "password": CARER_PASSWORD}).status_code \
        == 200
    return patient, _h(http, CARER, CARER_PASSWORD)


def test_a_caregiver_ends_its_own_link_on_postgres(api):  # noqa: F811
    http, _, pg_db = api
    patient, carer = _linked(http)
    [row] = http.get("/patients/me/caregiving", headers=carer).json()["patients"]
    assert http.post(f"/patients/me/caregiving/{row['link_id']}/end", headers=carer).status_code == 200
    assert http.get(f"/patients/{P1}/caregiver-summary", headers=carer).status_code == 403
    again = http.post(f"/patients/me/caregiving/{row['link_id']}/end", headers=carer)
    assert again.status_code == 403
    [link] = http.get("/patients/me/caregivers", headers=patient).json()["caregivers"]
    assert link["status"] == "revoked"
    with pg_db.sync.connect() as conn:
        assert conn.execute(text("SELECT revoked_by_role FROM caregiver_links")).scalar() == "caregiver"
        rows = conn.execute(text("SELECT username, role, details FROM audit_log WHERE action = 'end_caregiver_link'"))\
            .all()
        # the refused second call is recorded by the audit middleware
        refused = conn.execute(text("SELECT count(*) FROM audit_log WHERE resource = "
                                    "'/patients/me/caregiving/{link_id}/end'")).scalar()
    assert [(u, r) for u, r, _ in rows] == [(CARER, "caregiver")] and CARER not in str(rows[0][2])
    assert refused == 1


def test_caregiver_reset_writes_caregiver_accounts_only_and_ends_old_sessions(api):  # noqa: F811
    http, _, pg_db = api
    _, carer = _linked(http)
    store = SqlCaregiverCredentials()
    assert pg_db.run(store.find_reset_account(CARER.upper())) == CARER
    assert pg_db.run(store.find_reset_account(PATIENT_EMAIL)) is None     # a patient account is not a caregiver
    assert pg_db.run(store.find_reset_account("nobody@example.org")) is None
    with pg_db.sync.connect() as conn:
        patient_hash = conn.execute(text("SELECT password_hash FROM patient_accounts WHERE username = :u"),
                                    {"u": PATIENT_EMAIL}).scalar()

    assert pg_db.run(store.update_password_hash(CARER, pwd_ctx.hash(NEW_PASSWORD))) is True
    assert pg_db.run(store.update_password_hash("nobody@example.org", "x")) is False
    # the session from before the reset is refused; the new password signs in; the old one does not
    assert http.get("/patients/me/caregiving", headers=carer).status_code == 401
    assert login(http, CARER, CARER_PASSWORD).status_code == 401
    fresh = auth_header(login(http, CARER, NEW_PASSWORD).json()["token"])
    assert http.get("/patients/me/caregiving", headers=fresh).status_code == 200
    with pg_db.sync.connect() as conn:
        assert conn.execute(text("SELECT token_version FROM caregiver_accounts")).scalar() == 1
        assert conn.execute(text("SELECT password_hash FROM patient_accounts WHERE username = :u"),
                            {"u": PATIENT_EMAIL}).scalar() == patient_hash
