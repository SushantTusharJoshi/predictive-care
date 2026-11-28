"""PC-F5 approval queue and PC-F8 patient-ID search."""
from unittest.mock import AsyncMock, patch

import pytest

from app.data.database_pg import search_mode
from tests.conftest import auth_header, decision_store

PENDING = [{"recommendation_id": "r1", "patient_id": "p1", "patient_name": "A B", "prediction_type": "er_visit_30d",
            "predicted_probability": 0.8, "visit_type": "follow_up", "window_start": "2026-12-01",
            "window_end": "2026-12-12", "created_at": "2026-11-27", "status": "pending"}]


class TestApprovalQueue:
    def test_demo_coordinator_sees_queue_but_cannot_approve(self, client, monkeypatch):
        import app.services.auth as auth
        monkeypatch.setattr(auth.settings, "demo_read_only", True)
        token = client.post("/auth/login", json={"username": "coordinator", "password": "coordinator"}).json()["token"]
        with patch("app.main.list_pending_recommendations", new=AsyncMock(return_value=PENDING)), \
                patch("app.main.log_audit", new=AsyncMock()) as audit:
            resp = client.get("/schedule/pending", headers=auth_header(token))
        assert resp.status_code == 200
        # PC-R1: the coordinator sees who and when, not the model risk, and never approves
        without_risk = [{k: v for k, v in r.items() if k not in ("prediction_type", "predicted_probability")}
                        for r in PENDING]
        assert resp.json() == {"recommendations": without_risk, "can_approve": False}
        audit.assert_awaited_once()

    def test_nurse_sees_queue_and_can_approve(self, client, nurse_token):
        with patch("app.main.list_pending_recommendations", new=AsyncMock(return_value=PENDING)), \
                patch("app.main.log_audit", new=AsyncMock()):
            resp = client.get("/schedule/pending", headers=auth_header(nurse_token))
        assert resp.status_code == 200
        assert resp.json() == {"recommendations": PENDING, "can_approve": True}

    def test_patient_cannot_see_queue(self, client):
        token = client.post("/auth/login", json={"username": "patient1", "password": "patient1"}).json()["token"]
        assert client.get("/schedule/pending", headers=auth_header(token)).status_code == 403

    def test_action_must_be_a_known_verb(self, client):
        import json
        from types import SimpleNamespace

        import app.services.auth as auth
        cfg = SimpleNamespace(environment="development", demo_logins=False, auth_users=json.dumps(
            {"dr.real": {"password_hash": auth.pwd_ctx.hash("long-pass-3"), "role": "physician"}}))
        with patch.object(auth, "USERS", auth.build_users(cfg)):
            token = client.post("/auth/login", json={"username": "dr.real", "password": "long-pass-3"}).json()["token"]
            bad = client.post("/schedule/00000000-0000-0000-0000-000000000001/action",
                              headers=auth_header(token), json={"action": "auto-schedule"})
            with decision_store(), patch("app.main.log_audit", new=AsyncMock()):
                ok = client.post("/schedule/00000000-0000-0000-0000-000000000001/action",
                                 headers=auth_header(token), json={"action": "approved"})
        assert bad.status_code == 422
        assert ok.status_code == 200


class TestSearchMode:
    def test_full_uuid(self):
        assert search_mode("93d7be17-453c-49cc-8efd-5715d4e892a2") == "uuid"

    def test_prefix_with_digit_or_dash(self):
        assert search_mode("93d7") == "uuid_prefix"
        assert search_mode("abcd-") == "uuid_prefix"

    def test_mrn(self):
        assert search_mode("pc-0000042") == "mrn"
        assert search_mode("pc-42") == "name"

    def test_hex_only_names_stay_names(self):
        for name in ("abbe", "dee", "face", "bead", "smith"):
            assert search_mode(name) == "name", name


@pytest.mark.postgres
def test_approve_round_trip_on_postgres(pg_db):
    """Approving used to fail on Postgres: an aware datetime into a naive column.

    Runs on the schema the API creates at startup (pg_db); it used to assume tables already existed."""
    import uuid
    from datetime import date, timedelta

    from sqlalchemy import text

    import app.data.database_pg as db

    pid = uuid.uuid4()
    with pg_db.sync.begin() as conn:
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, age) "
                          "VALUES (:p, 'Queue', 'Test', 60)"), {"p": pid})

    async def run():
        rec = await db.create_scheduling_recommendation(str(pid), "er_visit_30d", 0.7, "follow_up",
                                                        date.today(), date.today() + timedelta(days=7))
        pending = await db.list_pending_recommendations()
        done = await db.action_scheduling_recommendation(rec["recommendation_id"], "approved", "dr.test")
        after = await db.list_pending_recommendations()
        return rec, pending, done, after

    rec, pending, done, after = pg_db.run(run())
    assert any(r["recommendation_id"] == rec["recommendation_id"] for r in pending)
    assert done["status"] == "approved"
    assert all(r["recommendation_id"] != rec["recommendation_id"] for r in after)
    with pg_db.sync.connect() as conn:
        row = conn.execute(text("SELECT status, actioned_by, actioned_at FROM scheduling_recommendations "
                                "WHERE recommendation_id = :r"), {"r": uuid.UUID(rec["recommendation_id"])}).one()
    assert row.status == "approved" and row.actioned_by == "dr.test" and row.actioned_at is not None
