"""FR-3.4.2: an override needs a documented reason, a real model target and scores from 0 to 1 (422 otherwise)."""
from unittest.mock import AsyncMock, patch

import pytest

from app.ml import drift, train
from app.services import oversight
from tests.conftest import auth_header

URL = "/patients/00000000-0000-0000-0000-000000000001/override"
GOOD = {"prediction_type": "er_visit_30d", "original_value": 0.007, "overridden_value": 0.2,
        "reason": "Recent ER visit not yet in the record"}


def _post(client, token, body):
    with patch("app.main.log_hitl_action", new=AsyncMock()) as hitl, patch("app.main.log_audit", new=AsyncMock()):
        resp = client.post(URL, headers=auth_header(token), json=body)
    return resp, hitl


def test_the_targets_are_the_trained_ones():
    assert set(drift.LABEL_WINDOW_DAYS) == set(train.TARGETS)


def test_a_documented_override_is_recorded(client, physician_token):
    resp, hitl = _post(client, physician_token, {**GOOD, "reason": "  Recent ER visit not yet in the record  "})
    assert resp.status_code == 200 and resp.json() == {"status": "override_recorded"}
    assert hitl.await_args.kwargs["reason"] == "Recent ER visit not yet in the record"
    assert hitl.await_args.kwargs["prediction_type"] == "er_visit_30d"


@pytest.mark.parametrize("reason", ["", "   ", "ok"])
def test_an_override_without_a_reason_is_refused(client, physician_token, reason):
    resp, hitl = _post(client, physician_token, {**GOOD, "reason": reason})
    assert resp.status_code == 422
    assert f"a reason of at least {oversight.MIN_REASON_CHARS} characters is required to override" in resp.text
    hitl.assert_not_awaited()


def test_a_missing_reason_is_refused(client, physician_token):
    resp, hitl = _post(client, physician_token, {k: v for k, v in GOOD.items() if k != "reason"})
    assert resp.status_code == 422
    hitl.assert_not_awaited()


def test_an_unknown_target_is_refused(client, physician_token):
    resp, hitl = _post(client, physician_token, {**GOOD, "prediction_type": "bogus"})
    assert resp.status_code == 422
    assert "prediction_type must be one of care_need_30d, care_need_90d, er_visit_30d" in resp.text
    hitl.assert_not_awaited()


@pytest.mark.parametrize("field,value", [("original_value", 5), ("overridden_value", -3),
                                         ("overridden_value", 1.01), ("original_value", "nan")])
def test_scores_outside_0_to_1_are_refused(client, physician_token, field, value):
    resp, hitl = _post(client, physician_token, {**GOOD, field: value})
    assert resp.status_code == 422
    hitl.assert_not_awaited()


@pytest.mark.parametrize("value", [0, 1])
def test_the_ends_of_the_range_are_allowed(client, physician_token, value):
    resp, _ = _post(client, physician_token, {**GOOD, "overridden_value": value})
    assert resp.status_code == 200
