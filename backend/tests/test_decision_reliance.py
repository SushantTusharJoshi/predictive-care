"""Research seed (reliance): rationale_viewed and decision_seconds on the clinician decision routes.

The three decision routes (POST /approvals/{rec_id}/decision, the older POST /schedule/{rec_id}/action and
POST /patients/{id}/override) accept both fields as optional, keep them in the audit row only, refuse values out of
range, and behave exactly as before for a client that sends neither. Nothing reaches hitl_actions, so the
override-label path (app.ml.feedback) cannot read them.
"""
import inspect
from unittest.mock import AsyncMock, patch

import pandas as pd
import pytest

import app.data.database_pg as db
from app.ml import feedback, retrain
from app.ml import train as tr
from app.services import reliance
from tests.conftest import auth_header
from tests.test_approvals_routes import R3, _token, world  # noqa: F401  (world is a fixture)

PID = "00000000-0000-0000-0000-000000000001"
OVERRIDE_URL = f"/patients/{PID}/override"
OVERRIDE = {"prediction_type": "er_visit_30d", "original_value": 0.007, "overridden_value": 0.2,
            "reason": "Recent ER visit not yet in the record"}
TIMING = {"rationale_viewed": True, "decision_seconds": 42.04}
REJECT = {"action": "rejected", "reason_category": "clinical_judgement", "reason": "seen in clinic today"}


def _details(mock) -> dict:
    return mock.await_args.kwargs.get("details") or {}


# ---------- the recommendation decision routes ----------

@pytest.mark.parametrize("body", [{"action": "approved"}, REJECT])
def test_a_decision_stores_both_fields_in_its_audit_row(client, world, body):  # noqa: F811
    resp = client.post(f"/approvals/{R3}/decision", headers=auth_header(_token(client, "physician")),
                       json={**body, **TIMING})
    assert resp.status_code == 200, resp.text
    details = _details(db.log_audit)
    assert details["rationale_viewed"] is True and details["decision_seconds"] == 42.0
    assert details["action"] == body["action"]


def test_the_older_schedule_action_route_stores_them_too(client, world):  # noqa: F811
    import app.main as m
    resp = client.post(f"/schedule/{R3}/action", headers=auth_header(_token(client, "nurse")),
                       json={**REJECT, "rationale_viewed": False, "decision_seconds": 0})
    assert resp.status_code == 200, resp.text
    details = _details(m.log_audit)
    assert details["rationale_viewed"] is False and details["decision_seconds"] == 0.0


@pytest.mark.parametrize("path", [f"/approvals/{R3}/decision", f"/schedule/{R3}/action"])
def test_an_old_client_without_the_fields_works_as_before(client, world, path):  # noqa: F811
    import app.main as m
    resp = client.post(path, headers=auth_header(_token(client, "physician")), json=REJECT)
    assert resp.status_code == 200, resp.text
    logged = db.log_audit if path.startswith("/approvals") else m.log_audit
    details = _details(logged)
    assert not set(reliance.TIMING_FIELDS) & set(details)
    assert details["action"] == "rejected" and details["reason_category"] == "clinical_judgement"


def test_only_the_field_sent_is_stored(client, world):  # noqa: F811
    resp = client.post(f"/approvals/{R3}/decision", headers=auth_header(_token(client, "physician")),
                       json={"action": "approved", "rationale_viewed": True})
    assert resp.status_code == 200
    details = _details(db.log_audit)
    assert details["rationale_viewed"] is True and "decision_seconds" not in details


@pytest.mark.parametrize("bad", [{"decision_seconds": -1}, {"decision_seconds": 3600.5},
                                 {"decision_seconds": "soon"}, {"rationale_viewed": "maybe"}])
def test_values_out_of_range_are_refused_before_anything_is_saved(client, world, bad):  # noqa: F811
    resp = client.post(f"/approvals/{R3}/decision", headers=auth_header(_token(client, "physician")),
                       json={"action": "approved", **bad})
    assert resp.status_code == 422
    db.action_scheduling_recommendation.assert_not_awaited()


def test_the_upper_bound_is_allowed(client, world):  # noqa: F811
    resp = client.post(f"/approvals/{R3}/decision", headers=auth_header(_token(client, "physician")),
                       json={"action": "approved", "decision_seconds": 3600})
    assert resp.status_code == 200
    assert _details(db.log_audit)["decision_seconds"] == 3600.0


# ---------- the override route, and the override-label path ----------

def _override(client, token, body):
    with patch("app.main.log_hitl_action", new=AsyncMock()) as hitl, \
            patch("app.main.log_audit", new=AsyncMock()) as audit:
        resp = client.post(OVERRIDE_URL, headers=auth_header(token), json=body)
    return resp, hitl, audit


def test_an_override_keeps_the_fields_in_the_audit_row_only(client, physician_token):
    resp, hitl, audit = _override(client, physician_token, {**OVERRIDE, **TIMING})
    assert resp.status_code == 200 and resp.json() == {"status": "override_recorded"}
    assert _details(audit) == {"rationale_viewed": True, "decision_seconds": 42.0}
    assert not set(reliance.TIMING_FIELDS) & set(hitl.await_args.kwargs)


def test_an_old_override_client_writes_exactly_what_it_wrote_before(client, physician_token):
    old, old_hitl, old_audit = _override(client, physician_token, OVERRIDE)
    new, new_hitl, _ = _override(client, physician_token, {**OVERRIDE, **TIMING})
    assert old.status_code == new.status_code == 200
    assert old_audit.await_args.kwargs.get("details") is None
    # the hitl_actions row, which the override-label path reads, is identical with or without the fields
    assert old_hitl.await_args == new_hitl.await_args


def test_an_out_of_range_override_timing_is_refused(client, physician_token):
    resp, hitl, _ = _override(client, physician_token, {**OVERRIDE, "decision_seconds": 7200})
    assert resp.status_code == 422
    hitl.assert_not_awaited()


def test_the_override_label_path_ignores_the_new_fields():
    # the training reader selects named hitl_actions columns; the study fields are not among them
    for field in reliance.TIMING_FIELDS:
        assert field not in feedback.OVERRIDES_SQL
        for module in (feedback, retrain, tr):
            assert field not in inspect.getsource(module), module.__name__
    assert "audit_log" not in feedback.OVERRIDES_SQL
    # and a frame that somehow carried them builds the same label cases as one without
    base = pd.DataFrame({"patient_id": ["p1", "p2"], "prediction_type": ["er_visit_30d", "care_need_90d"],
                         "original_value": [0.1, 0.7], "overridden_value": [0.6, 0.2],
                         "created_at": ["2026-12-01", "2026-12-02"]})
    extra = base.assign(rationale_viewed=[True, False], decision_seconds=[12.0, 300.0])
    pd.testing.assert_frame_equal(feedback.label_cases(base),
                                  feedback.label_cases(extra)[feedback.label_cases(base).columns])
    assert set(feedback.COLUMNS) == {"patient_id", "prediction_type", "original_value", "overridden_value",
                                     "created_at"}
