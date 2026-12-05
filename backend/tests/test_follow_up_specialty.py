"""FR-3.3.2: a follow-up names a specialty from the patient's diagnoses, for the roles that see diagnoses.

The recommendation stays pending (FR-3.4.1); the specialty is advice for the reviewing clinician.
"""
from datetime import date, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from app.services import visibility as vis
from app.services.specialty import specialty_for
from tests.conftest import auth_header, login

TODAY = date(2026, 12, 4)
PREDS = {"er_visit_30d": 0.0078, "care_need_30d": 0.2, "care_need_90d": 0.8025}
HEART = [{"condition": "hypertension", "severity": "mild", "status": "active"},
         {"condition": "heart_failure", "severity": "moderate", "status": "managed"}]


class TestSpecialtyRule:
    @pytest.mark.parametrize("condition, specialty", [
        ("heart_failure", "cardiology"), ("atrial_fibrillation", "cardiology"), ("hypertension", "cardiology"),
        ("ckd", "nephrology"), ("Chronic kidney disease stage 3", "nephrology"), ("copd", "pulmonology"),
        ("asthma", "pulmonology"), ("diabetes_type2", "endocrinology"), ("depression", "behavioral_health"),
        ("anxiety", "behavioral_health"), ("osteoarthritis", "rheumatology"),
    ])
    def test_each_condition_maps_to_its_specialty(self, condition, specialty):
        assert specialty_for([{"condition": condition, "severity": "mild", "status": "active"}]) == {
            "specialty": specialty, "condition": condition}

    def test_no_matching_or_no_diagnoses_gives_none(self):
        assert specialty_for([]) is None
        assert specialty_for([{"condition": "seasonal allergies", "status": "active"}]) is None

    def test_resolved_diagnoses_are_left_out(self):
        assert specialty_for([{"condition": "copd", "severity": "severe", "status": "resolved"}]) is None
        rows = [{"condition": "copd", "severity": "severe", "status": "resolved"},
                {"condition": "anxiety", "severity": "mild", "status": "active"}]
        assert specialty_for(rows)["specialty"] == "behavioral_health"

    def test_most_severe_wins_then_the_more_acute_condition(self):
        rows = [{"condition": "osteoarthritis", "severity": "severe", "status": "active"},
                {"condition": "heart_failure", "severity": "mild", "status": "active"}]
        assert specialty_for(rows) == {"specialty": "rheumatology", "condition": "osteoarthritis"}
        assert specialty_for(HEART) == {"specialty": "cardiology", "condition": "heart_failure"}
        same = [{"condition": "asthma", "severity": "moderate"}, {"condition": "ckd", "severity": "moderate"}]
        assert specialty_for(same)["specialty"] == "nephrology"

    def test_the_icd10_code_is_not_read(self):
        # the synthetic data gives every condition a placeholder E code
        assert specialty_for([{"condition": "hypertension", "icd10_code": "E11.2", "status": "active"}])[
            "specialty"] == "cardiology"


def _post(client, username, body, diagnoses=HEART):
    import app.main as m
    create = AsyncMock(return_value={"recommendation_id": "r1", "status": "pending"})
    token = login(client, username).json()["token"]
    with patch("app.main.get_patient_features", new=AsyncMock(return_value={"x": 1})), \
            patch.dict(m.MODELS, {t: object() for t in PREDS}), \
            patch("app.main._predict", return_value=dict(PREDS)), \
            patch("app.main.patient_diagnoses", new=AsyncMock(return_value=diagnoses)), \
            patch("app.main.create_scheduling_recommendation", new=create), \
            patch("app.main.date") as fake_date, \
            patch("app.main.log_audit", new=AsyncMock()) as audit:
        fake_date.today.return_value = TODAY
        resp = client.post("/patients/p1/schedule-recommendation", headers=auth_header(token), json=body)
    return resp, create, audit


class TestFollowUpRoute:
    def test_physician_gets_the_specialty_and_it_is_stored(self, client):
        resp, create, _ = _post(client, "physician", {"prediction_type": "er_visit_30d"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["specialty"] == "cardiology" and body["specialty_from"] == "heart_failure"
        assert body["status"] == "pending" and body["visit_type"] == "primary_care"
        assert create.await_args.args[1:] == ("er_visit_30d", 0.0078, "primary_care", TODAY + timedelta(days=7),
                                              TODAY + timedelta(days=14))
        assert create.await_args.kwargs == {"specialty": "cardiology"}

    def test_no_matching_diagnosis_stores_and_returns_none(self, client):
        resp, create, _ = _post(client, "physician", {"prediction_type": "care_need_30d"}, diagnoses=[])
        assert resp.json()["specialty"] is None
        assert create.await_args.kwargs == {"specialty": None}

    def test_coordinator_reply_has_no_specialty_but_the_reviewer_will_see_it(self, client):
        resp, create, _ = _post(client, "coordinator", None)
        assert resp.status_code == 200
        assert set(resp.json()) == {"recommendation_id", "status", "visit_type", "window_start", "window_end"}
        assert "cardiology" not in resp.text and "heart" not in resp.text
        assert create.await_args.kwargs == {"specialty": "cardiology"}

    def test_the_audit_row_carries_no_specialty(self, client):
        _, _, audit = _post(client, "physician", {"prediction_type": "er_visit_30d"})
        assert "cardiology" not in str(audit.await_args) and "heart" not in str(audit.await_args)


class TestQueueVisibility:
    ROW = {"recommendation_id": "r1", "patient_id": "p1", "mrn": "PC-0000001", "patient_name": "A B",
           "prediction_type": "er_visit_30d", "predicted_probability": 0.8, "visit_type": "primary_care",
           "window_start": "2026-12-11", "window_end": "2026-12-18", "specialty": "cardiology",
           "created_at": "2026-12-04", "status": "pending"}

    @pytest.mark.parametrize("role, shown", [("physician", True), ("nurse", True), ("admin", False),
                                             ("coordinator", False)])
    def test_pending_list_redaction(self, role, shown):
        assert ("specialty" in vis.redact_recommendation(self.ROW, role)) is shown

    @pytest.mark.parametrize("role, shown", [("physician", True), ("nurse", True), ("admin", False),
                                             ("coordinator", False)])
    def test_approval_queue_row(self, role, shown):
        from app.routers import approvals
        out = approvals._present(dict(self.ROW), role, {}, None, {})
        assert ("specialty" in out) is shown
        if shown:
            assert out["specialty"] == "cardiology"


@pytest.mark.postgres
def test_specialty_round_trip_on_postgres(pg_db):
    """The column exists on the startup schema (init_db twice is idempotent), and it is stored and read back."""
    import uuid

    from sqlalchemy import text

    import app.data.database_pg as db
    from app.services import approvals as svc

    pg_db.init_db()
    pid = uuid.uuid4()
    with pg_db.sync.begin() as conn:
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, age) "
                          "VALUES (:p, 'Spec', 'Test', 60)"), {"p": pid})
        conn.execute(text("INSERT INTO diagnoses (diagnosis_id, patient_id, condition, severity, status) "
                          "VALUES (:d, :p, 'copd', 'severe', 'active')"), {"d": uuid.uuid4(), "p": pid})

    async def run():
        diagnoses = await db.patient_diagnoses(str(pid))
        found = specialty_for(diagnoses)
        rec = await db.create_scheduling_recommendation(str(pid), "er_visit_30d", 0.7, "primary_care", TODAY,
                                                        TODAY + timedelta(days=7), specialty=found["specialty"])
        old = await db.create_scheduling_recommendation(str(pid), "er_visit_30d", 0.7, "primary_care", TODAY,
                                                        TODAY + timedelta(days=7))
        return diagnoses, rec, old, await db.list_pending_recommendations(), await svc.list_queue(
            ("pending",), None)

    diagnoses, rec, old, pending, queue = pg_db.run(run())
    assert diagnoses == [{"condition": "copd", "severity": "severe", "status": "active"}]
    by_id = {r["recommendation_id"]: r for r in pending}
    assert by_id[rec["recommendation_id"]]["specialty"] == "pulmonology"
    assert by_id[old["recommendation_id"]]["specialty"] is None
    assert {r["recommendation_id"]: r["specialty"] for r in queue}[rec["recommendation_id"]] == "pulmonology"
    assert pg_db.run(db.patient_diagnoses("not-a-uuid")) == []
