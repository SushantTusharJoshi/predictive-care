"""FR-3.3.5 follow-up on a real Postgres (PC_TEST_DATABASE_URL, see tests/conftest.py): after a caregiver ends its own
link, the patient's GET /patients/me/caregivers lists it with revoked_by "caregiver" and the date it ended, read from
caregiver_links.revoked_by_role and revoked_at. The audit row is the one the end route already writes.
"""
import pytest
from sqlalchemy import text

from tests.test_caregiver_self_service_pg import _linked
from tests.test_caregivers_pg import api  # noqa: F401  (a fixture)

pytestmark = pytest.mark.postgres


def test_the_patient_sees_that_the_caregiver_ended_the_link_and_when(api):  # noqa: F811
    http, _, pg_db = api
    patient, carer = _linked(http)
    [before] = http.get("/patients/me/caregivers", headers=patient).json()["caregivers"]
    assert before["revoked_by"] is None
    [row] = http.get("/patients/me/caregiving", headers=carer).json()["patients"]
    assert http.post(f"/patients/me/caregiving/{row['link_id']}/end", headers=carer).status_code == 200

    [link] = http.get("/patients/me/caregivers", headers=patient).json()["caregivers"]
    assert link["status"] == "revoked" and link["revoked_by"] == "caregiver" and link["revoked_at"]
    with pg_db.sync.connect() as conn:
        revoked_at, by = conn.execute(text("SELECT revoked_at, revoked_by_role FROM caregiver_links")).one()
        ends = conn.execute(text("SELECT count(*) FROM audit_log WHERE action = 'end_caregiver_link'")).scalar()
    assert by == "caregiver" and link["revoked_at"][:10] == revoked_at.date().isoformat()
    assert ends == 1


def test_a_link_the_patient_removed_says_patient_on_postgres(api):  # noqa: F811
    http, _, _ = api
    patient, _ = _linked(http)
    [link] = http.get("/patients/me/caregivers", headers=patient).json()["caregivers"]
    assert http.post(f"/patients/me/caregivers/{link['id']}/revoke", headers=patient).status_code == 200
    [after] = http.get("/patients/me/caregivers", headers=patient).json()["caregivers"]
    assert after["revoked_by"] == "patient"
