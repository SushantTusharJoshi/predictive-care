"""One set of risk bands: the approvals queue names a score's band with the same rule as the patient page
(services/narratives.risk_label) and the care-team alerts, all from services/risk_bands.py."""
from types import SimpleNamespace

import pytest

import app.main as m
from app.services import approvals as svc
from app.services import care_alerts, risk_bands
from app.services.narratives import risk_label
from tests.conftest import auth_header
from tests.test_approvals_routes import P2, R2, ROWS, _token, world  # noqa: F401  (world is a fixture)

QUEUE_WORD = {"high": "high", "moderate": "medium", "low": "low"}


@pytest.mark.parametrize("p", [0.0, 0.061, 0.146, 0.4, 0.41, 0.7, 0.71, 0.99])
def test_the_queue_band_is_the_patient_page_band(p):
    assert svc.risk_band("care_need_90d", p) == QUEUE_WORD[risk_label(p)["risk_level"]]


def test_the_reported_case_reads_low_in_both_places():
    # acceptance 2026-12-02: PC-0002238 care_need_90d 0.146, threshold 0.1784: "medium" in the queue, "low risk" on
    # the patient page. A threshold no longer moves the band.
    assert risk_label(0.146)["risk_label"] == "low risk"
    assert svc.risk_band("care_need_90d", 0.146, {"care_need_90d": True}) == "low"


def test_an_uncalibrated_score_has_no_band():
    assert svc.risk_band("er_visit_30d", 0.9, {"er_visit_30d": False}) is None
    assert svc.risk_band("er_visit_30d", 0.9, {"er_visit_30d": None}) == "high"   # unknown = calibrated
    assert svc.risk_band("er_visit_30d", None) is None


def test_care_alerts_use_the_same_bands():
    assert (care_alerts.HIGH_BAND, care_alerts.MODERATE_BAND) == (risk_bands.HIGH_BAND, risk_bands.MODERATE_BAND)


def test_the_queue_route_uses_the_patient_page_band(client, world, monkeypatch):  # noqa: F811
    model = SimpleNamespace(threshold=0.1784, calibrator=("sigmoid", None))
    monkeypatch.setitem(m.MODELS, "er_visit_30d", {"model": model})
    monkeypatch.setitem(ROWS[1], "predicted_probability", 0.146)
    body = client.get("/approvals/queue?status=all", headers=auth_header(_token(client, "dr.patel"))).json()
    [item] = [i for i in body["items"] if i["recommendation_id"] == R2]
    assert item["risk_band"] == "low" and item["threshold"] == 0.1784 and item["patient_id"] == P2
