"""FR-3.4.3: a clinician rates a prediction correct, partially correct or incorrect; anything else is a 422."""
from unittest.mock import AsyncMock, patch

import pytest

from tests.conftest import auth_header

URL = "/patients/00000000-0000-0000-0000-000000000001/feedback"


def _post(client, token, body):
    with patch("app.main.log_hitl_action", new=AsyncMock()) as hitl, patch("app.main.log_audit", new=AsyncMock()):
        resp = client.post(URL, headers=auth_header(token), json=body)
    return resp, hitl


@pytest.mark.parametrize("rating", ["correct", "partially_correct", "incorrect"])
def test_the_three_ratings_are_recorded(client, physician_token, rating):
    resp, hitl = _post(client, physician_token, {"prediction_type": "care_need_90d", "rating": rating})
    assert resp.status_code == 200 and resp.json() == {"status": "recorded", "rating": rating}
    assert hitl.await_args.kwargs["feedback_rating"] == rating


@pytest.mark.parametrize("rating", ["banana", "zzz", "agree", "", "CORRECT"])
def test_any_other_rating_is_refused(client, physician_token, rating):
    resp, hitl = _post(client, physician_token, {"prediction_type": "er_visit_30d", "rating": rating})
    assert resp.status_code == 422
    assert "correct" in resp.text and "partially_correct" in resp.text and "incorrect" in resp.text
    hitl.assert_not_awaited()


def test_an_unknown_target_is_refused(client, physician_token):
    resp, hitl = _post(client, physician_token, {"prediction_type": "not_a_target", "rating": "correct"})
    assert resp.status_code == 422
    assert "prediction_type must be one of care_need_30d, care_need_90d, er_visit_30d" in resp.text
    hitl.assert_not_awaited()
