"""FR-3.3.2: a follow-up for the requested target, with its visit type and window from that target and its band."""
from datetime import date, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from app.services.recommendation_window import WINDOWS, visit_window
from tests.conftest import auth_header, login

TODAY = date(2026, 12, 3)
PREDS = {"er_visit_30d": 0.0078, "care_need_30d": 0.2, "care_need_90d": 0.8025}


@pytest.mark.parametrize("target,p,visit,start,end", [
    ("er_visit_30d", 0.75, "urgent_clinic", 1, 3),
    ("er_visit_30d", 0.0078, "primary_care", 7, 14),
    ("care_need_30d", 0.5, "primary_care", 3, 14),
    ("care_need_30d", 0.2, "telehealth_checkin", 7, 30),
    ("care_need_90d", 0.8025, "primary_care", 7, 30),
    ("care_need_90d", 0.45, "primary_care", 30, 60),
])
def test_window_and_visit_type_follow_target_and_band(target, p, visit, start, end):
    w = visit_window(target, p, TODAY)
    assert (w.visit_type, w.window_start, w.window_end) == (visit, TODAY + timedelta(days=start),
                                                            TODAY + timedelta(days=end))
    assert w.prediction_type == target and target.replace("_", " ") in w.rule


def test_every_target_and_band_has_a_window_that_starts_after_today():
    for target in PREDS:
        for band in ("high", "moderate", "low"):
            visit, start, end = WINDOWS[(target, band)]
            assert 1 <= start < end


def test_bands_are_the_apps_bands():
    assert visit_window("er_visit_30d", 0.71, TODAY).risk_band == "high"
    assert visit_window("er_visit_30d", 0.70, TODAY).risk_band == "moderate"
    assert visit_window("er_visit_30d", 0.40, TODAY).risk_band == "low"


def _post(client, body, preds=PREDS):
    import app.main as m
    create = AsyncMock(return_value={"recommendation_id": "r1", "status": "pending"})
    token = login(client, "physician").json()["token"]
    with patch("app.main.get_patient_features", new=AsyncMock(return_value={"x": 1})), \
            patch.dict(m.MODELS, {t: object() for t in preds}), \
            patch("app.main._predict", return_value=dict(preds)), \
            patch("app.main.create_scheduling_recommendation", new=create), \
            patch("app.main.date") as fake_date, \
            patch("app.main.log_audit", new=AsyncMock()):
        fake_date.today.return_value = TODAY
        resp = client.post("/patients/p1/schedule-recommendation", headers=auth_header(token), json=body)
    return resp, create


def test_the_requested_target_is_used_not_the_highest(client):
    resp, create = _post(client, {"prediction_type": "er_visit_30d"})
    assert resp.status_code == 200
    args = create.await_args.args
    assert args[1:] == ("er_visit_30d", 0.0078, "primary_care", TODAY + timedelta(days=7), TODAY + timedelta(days=14))
    body = resp.json()
    assert body["prediction_type"] == "er_visit_30d" and body["risk_band"] == "low" and body["status"] == "pending"
    assert body["window_start"] == "2026-12-10"


def test_without_a_target_the_highest_probability_is_used(client):
    resp, create = _post(client, None)
    assert resp.status_code == 200
    assert create.await_args.args[1:4] == ("care_need_90d", 0.8025, "primary_care")
    assert resp.json()["window_end"] == str(TODAY + timedelta(days=30))


def test_an_unknown_target_is_refused(client):
    resp, create = _post(client, {"prediction_type": "bogus"})
    assert resp.status_code == 422
    create.assert_not_awaited()


def test_a_target_without_a_score_is_404(client):
    resp, create = _post(client, {"prediction_type": "care_need_30d"}, preds={"er_visit_30d": 0.1})
    assert resp.status_code == 404
    create.assert_not_awaited()


# ━━━ the reply follows the caller's visibility: no score, band, target or percentage for the coordinator ━━━

def _post_as(client, username, body, preds=PREDS):
    import app.main as m
    create = AsyncMock(return_value={"recommendation_id": "r1", "status": "pending"})
    token = login(client, username).json()["token"]
    with patch("app.main.get_patient_features", new=AsyncMock(return_value={"x": 1})), \
            patch.dict(m.MODELS, {t: object() for t in preds}), \
            patch("app.main._predict", return_value=dict(preds)), \
            patch("app.main.create_scheduling_recommendation", new=create), \
            patch("app.main.log_audit", new=AsyncMock()):
        resp = client.post("/patients/p1/schedule-recommendation", headers=auth_header(token), json=body)
    return resp, create


def test_coordinator_reply_has_no_score_band_target_or_percent(client):
    resp, _ = _post_as(client, "coordinator", None)
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"recommendation_id", "status", "visit_type", "window_start", "window_end"}
    assert "%" not in resp.text and "0.8025" not in resp.text and "high" not in resp.text


@pytest.mark.parametrize("target", sorted(PREDS))
def test_coordinator_cannot_probe_a_target(client, target):
    resp, create = _post_as(client, "coordinator", {"prediction_type": target})
    assert resp.status_code == 403
    create.assert_not_awaited()
    assert str(PREDS[target]) not in resp.text and "band" not in resp.text


def test_physician_reply_keeps_target_band_and_rule(client):
    resp, _ = _post_as(client, "physician", {"prediction_type": "care_need_90d"})
    body = resp.json()
    assert body["prediction_type"] == "care_need_90d" and body["predicted_probability"] == 0.8025
    assert body["risk_band"] == "high" and "80.2%" in body["rule"]
