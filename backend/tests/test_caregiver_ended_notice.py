"""FR-3.3.5 follow-up: when a caregiver ends its own link, the patient's caregiver list says so, with the date, instead
of showing it like a link the patient removed. GET /patients/me/caregivers adds `revoked_by` ("patient", "admin" or
"caregiver", the role that ended the link; null while it is open), the same field the admin's list already has.
Nothing else changes: the same audit rows, and the caregiver still reads only its two routes (the route walk in
tests/test_caregivers.py). The Postgres part is in tests/test_caregiver_ended_notice_pg.py.
"""
from tests.test_caregivers import (  # noqa: F401  (world is a fixture)
    PATIENT,
    _audits,
    _h,
    _linked,
    world,
)


def _patient_links(w):
    return w["c"].get("/patients/me/caregivers", headers=_h(w["c"], PATIENT)).json()["caregivers"]


def test_a_link_the_caregiver_ended_is_listed_as_ended_by_the_caregiver_with_the_date(world):  # noqa: F811
    carer = _linked(world)
    [row] = world["c"].get("/patients/me/caregiving", headers=carer).json()["patients"]
    [before] = _patient_links(world)
    assert before["status"] == "active" and before["revoked_by"] is None and before["revoked_at"] is None

    assert world["c"].post(f"/patients/me/caregiving/{row['link_id']}/end", headers=carer).status_code == 200
    [link] = _patient_links(world)
    assert link["status"] == "revoked" and link["revoked_by"] == "caregiver"
    assert link["revoked_at"] == world["clock"]().isoformat()
    assert set(link) == {"id", "email", "status", "created_at", "expires_at", "accepted_at", "revoked_at", "revoked_by"}
    # the one audit row the end route already wrote
    assert len(_audits(world, "end_caregiver_link")) == 1


def test_a_link_the_patient_removed_says_the_patient_removed_it(world):  # noqa: F811
    _linked(world)
    [link] = _patient_links(world)
    assert world["c"].post(f"/patients/me/caregivers/{link['id']}/revoke",
                           headers=_h(world["c"], PATIENT)).status_code == 200
    [after] = _patient_links(world)
    assert after["status"] == "revoked" and after["revoked_by"] == "patient"


def test_open_links_have_no_revoked_by(world):  # noqa: F811
    from tests.test_caregivers import _invite
    assert _invite(world).status_code == 202
    [pending] = _patient_links(world)
    assert pending["status"] == "pending" and pending["revoked_by"] is None
