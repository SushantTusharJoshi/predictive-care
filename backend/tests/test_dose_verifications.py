"""FR-3.2.4: a low-trust "Yes" is stored as reported but not taken, with the flag in dose_verifications, until a
clinician confirms or rejects it (with an audit row).

The first tests run record_patient_response on a fake session; the route tests mock the store; the last test runs
the whole path on a real Postgres (skipped without PC_TEST_DATABASE_URL).
"""
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.data import models_adherence as store
from app.data.models_adherence import UNVERIFIED_FLAG, DoseVerification
from app.data.models_pg import AdherenceEvent
from app.services import reminders
from tests.conftest import auth_header, login

PID = "00000000-0000-0000-0000-000000000001"
OTHER = "00000000-0000-0000-0000-000000000002"


class FakeSession:
    def __init__(self, trust: float | None):
        self.trust, self.added = trust, []

    def add(self, obj):
        self.added.append(obj)

    async def execute(self, *_a, **_k):
        row = SimpleNamespace(score=self.trust) if self.trust is not None else None
        return SimpleNamespace(first=lambda: row)

    async def flush(self):
        for i, obj in enumerate(self.added):
            if isinstance(obj, DoseVerification):
                obj.id = 40 + i


def _record(monkeypatch, trust, response="YES"):
    session = FakeSession(trust)

    @asynccontextmanager
    async def fake_session():
        yield session

    monkeypatch.setattr(reminders, "get_session", fake_session)
    import asyncio
    result = asyncio.run(reminders.record_patient_response(PID, "metformin", response))
    events = [o for o in session.added if isinstance(o, AdherenceEvent)]
    reviews = [o for o in session.added if isinstance(o, DoseVerification)]
    return result, events, reviews


# ━━━ storing the answer ━━━

def test_low_trust_yes_is_not_taken_and_the_flag_is_stored(monkeypatch):
    result, [event], [review] = _record(monkeypatch, trust=0.5)
    assert event.taken is False and event.patient_response == "YES" and event.clinician_verified is False
    assert event.missed_alert_sent is False    # the patient did answer
    assert review.event_id == event.event_id and review.flag == UNVERIFIED_FLAG and review.trust_score == 0.5
    assert review.trust_threshold == 0.6
    assert result["taken"] is False and result["flag"] == UNVERIFIED_FLAG and result["verification"] == "unverified"
    assert result["verification_id"] == 41


def test_no_trust_score_yet_counts_as_low_trust(monkeypatch):
    _, [event], [review] = _record(monkeypatch, trust=None)   # the 0.5 default
    assert event.taken is False and review.trust_score == 0.5


def test_trusted_yes_is_taken_with_no_review(monkeypatch):
    result, [event], reviews = _record(monkeypatch, trust=0.7)
    assert event.taken is True and reviews == [] and "flag" not in result


def test_no_answer_needs_no_review(monkeypatch):
    _, [event], reviews = _record(monkeypatch, trust=0.2, response="NO")
    assert event.taken is False and reviews == []


def test_the_threshold_is_configurable(monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "trust_unverified_threshold", 0.4)
    _, [event], reviews = _record(monkeypatch, trust=0.5)
    assert event.taken is True and reviews == []


# ━━━ the clinician's review ━━━

ITEM = {"verification_id": 7, "event_id": "e", "patient_id": PID, "mrn": "PC-0000001", "patient_name": "Ana Lopez",
        "medication_name": "metformin", "event_date": "2026-12-02", "flag": UNVERIFIED_FLAG,
        "patient_reported": "YES", "trust_score": 0.5, "trust_threshold": 0.6, "status": "pending"}


@pytest.fixture()
def reviews(monkeypatch):
    audit = AsyncMock()
    monkeypatch.setattr("app.routers.dose_verifications.log_audit", audit)
    monkeypatch.setattr(store, "list_verifications", AsyncMock(return_value=[dict(ITEM)]))
    monkeypatch.setattr(store, "verification_patient_id", AsyncMock(side_effect=lambda v: PID if v == 7 else OTHER))
    decided = {"verification_id": 7, "status": "confirmed", "verification_source": "clinician_confirmed",
               "taken": True, "patient_id": PID}
    monkeypatch.setattr(store, "decide_verification", AsyncMock(side_effect=[decided, None]))
    return SimpleNamespace(audit=audit)


def _token(client, username):
    return login(client, username).json()["token"]


@pytest.mark.parametrize("username", ["physician", "nurse"])
def test_care_team_sees_the_queue_with_its_evidence(client, reviews, username):
    resp = client.get("/care-alerts/unverified-doses", headers=auth_header(_token(client, username)))
    assert resp.status_code == 200
    [item] = resp.json()["items"]
    assert item["flag"] == UNVERIFIED_FLAG and item["evidence"] == "trust score 0.50, below the 0.60 threshold"
    assert store.list_verifications.await_args.kwargs == {"care_team_of": username}
    assert reviews.audit.await_args.args[2] == "view_unverified_doses"


def test_one_patients_unverified_answers(client, reviews):
    resp = client.get(f"/patients/{PID}/unverified-doses", headers=auth_header(_token(client, "physician")))
    assert resp.status_code == 200 and resp.json()["count"] == 1
    assert store.list_verifications.await_args.kwargs == {"patient_id": PID}


def test_confirm_once_with_an_audit_row(client, reviews):
    headers = auth_header(_token(client, "nurse"))
    url = f"/patients/{PID}/unverified-doses/7/decision"
    resp = client.post(url, headers=headers, json={"decision": "confirm", "note": "refill matches"})
    assert resp.status_code == 200 and resp.json()["taken"] is True
    store.decide_verification.assert_awaited_with(7, "confirm", "nurse", "refill matches")
    args, kwargs = reviews.audit.await_args
    assert args[2] == "review_unverified_dose" and kwargs["patient_id"] == PID
    assert kwargs["details"]["decision"] == "confirm"
    # a second decision on the same answer is refused
    assert client.post(url, headers=headers, json={"decision": "reject"}).status_code == 409


def test_unknown_decision_is_422(client, reviews):
    resp = client.post(f"/patients/{PID}/unverified-doses/7/decision",
                       headers=auth_header(_token(client, "physician")), json={"decision": "maybe"})
    assert resp.status_code == 422


def test_an_answer_of_another_patient_is_not_found(client, reviews):
    resp = client.post(f"/patients/{PID}/unverified-doses/8/decision",
                       headers=auth_header(_token(client, "physician")), json={"decision": "confirm"})
    assert resp.status_code == 404
    store.decide_verification.assert_not_awaited()


@pytest.mark.parametrize("username", ["coordinator", "pharmacist", "admin", "patient1"])
def test_other_roles_cannot_see_or_decide(client, reviews, username):
    headers = auth_header(_token(client, username))
    assert client.get("/care-alerts/unverified-doses", headers=headers).status_code == 403
    assert client.post(f"/patients/{PID}/unverified-doses/7/decision", headers=headers,
                       json={"decision": "confirm"}).status_code == 403
    store.decide_verification.assert_not_awaited()


def test_a_restricted_demo_clinician_cannot_decide(client, reviews, monkeypatch):
    import app.services.auth as auth
    monkeypatch.setattr(auth.settings, "demo_full_role", "")
    resp = client.post(f"/patients/{PID}/unverified-doses/7/decision",
                       headers=auth_header(_token(client, "physician")), json={"decision": "confirm"})
    assert resp.status_code == 403


# ━━━ the whole path on Postgres ━━━

@pytest.mark.postgres
def test_unverified_yes_then_confirm_and_reject_on_postgres(pg_db):
    import uuid

    from sqlalchemy import text

    pid = uuid.uuid4()
    with pg_db.sync.begin() as conn:
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, age) VALUES (:p, 'A', 'B', 70)"),
                     {"p": pid})
        conn.execute(text("INSERT INTO care_team (patient_id, staff_username, role) VALUES (:p, 'nurse', 'nurse')"),
                     {"p": pid})
    first = pg_db.run(reminders.record_patient_response(str(pid), "metformin", "YES"))
    second = pg_db.run(reminders.record_patient_response(str(pid), "lisinopril", "YES"))
    assert first["taken"] is False and first["flag"] == UNVERIFIED_FLAG
    with pg_db.sync.connect() as conn:
        rows = conn.execute(text("SELECT medication_name, taken, patient_response FROM adherence_events "
                                 "ORDER BY medication_name")).all()
    assert [tuple(r) for r in rows] == [("lisinopril", False, "YES"), ("metformin", False, "YES")]

    queue = pg_db.run(store.list_verifications("pending", care_team_of="nurse"))
    assert {i["medication_name"] for i in queue} == {"metformin", "lisinopril"}
    assert pg_db.run(store.list_verifications("pending", care_team_of="dr.patel")) == []
    assert pg_db.run(store.verification_patient_id(first["verification_id"])) == str(pid)

    ok = pg_db.run(store.decide_verification(first["verification_id"], "confirm", "nurse", "refill matches"))
    assert ok["status"] == "confirmed" and ok["taken"] is True
    assert pg_db.run(store.decide_verification(first["verification_id"], "reject", "nurse")) is None
    no = pg_db.run(store.decide_verification(second["verification_id"], "reject", "physician"))
    assert no["verification_source"] == "clinician_rejected" and no["taken"] is False
    with pg_db.sync.connect() as conn:
        taken = dict(conn.execute(text("SELECT medication_name, taken FROM adherence_events "
                                       "WHERE clinician_verified")).all())
        reviewed = conn.execute(text("SELECT reviewed_by, review_note FROM dose_verifications "
                                     "WHERE status = 'confirmed'")).one()
    assert taken == {"metformin": True, "lisinopril": False}
    assert tuple(reviewed) == ("nurse", "refill matches")
    assert pg_db.run(store.list_verifications("pending")) == []


def test_a_huge_verification_id_is_refused_before_the_database(client, reviews):
    resp = client.post(f"/patients/{PID}/unverified-doses/{2**31}/decision",
                       headers=auth_header(_token(client, "physician")), json={"decision": "confirm"})
    assert resp.status_code == 422
    store.verification_patient_id.assert_not_awaited()


@pytest.mark.postgres
def test_an_unverified_yes_is_still_a_yes_claim_for_the_trust_score_and_claim_replay(pg_db):
    """The trust score and the claim-reliability replay read what the patient reported, so a low-trust patient's
    unverified answers do not push the score further down (and the auto-tap streak can still see them)."""
    import uuid
    from datetime import date, timedelta

    from sqlalchemy import text

    from app.services import claim_reliability, trust_score

    pid = uuid.uuid4()
    with pg_db.sync.begin() as conn:
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, age) VALUES (:p, 'A', 'B', 70)"),
                     {"p": pid})
        for d in range(10):   # ten answered Yes, all waiting for review
            conn.execute(text("INSERT INTO adherence_events (event_id, patient_id, medication_name, event_date, taken, "
                              "patient_response) VALUES (:e, :p, 'metformin', :d, false, 'YES')"),
                         {"e": uuid.uuid4(), "p": pid, "d": date.today() - timedelta(days=d)})
    result = pg_db.run(trust_score.compute_trust_score(str(pid), "metformin"))
    assert result["components"]["historical_rate_90d"] == 1.0 and result["components"]["rate_30d"] == 1.0
    assert result["components"]["yes_streak"] == 10

    async def claims():
        from app.data.database_pg import get_session
        async with get_session() as session:
            return [r.taken for r in await session.execute(text(claim_reliability.CLAIMS_SQL), {"ids": [str(pid)]})]
    assert pg_db.run(claims()) == [True] * 10
