"""FR-3.2.5: the four named adherence archetypes from a trust score and its components
(app/services/trust_score.adherence_archetype). The score itself is never changed."""
from unittest.mock import AsyncMock, patch

import pytest

from app.services.trust_score import adherence_archetype, classify, with_archetype
from tests.conftest import auth_header, login

HONEST = {"historical_rate_90d": 0.95, "refill_ratio": 1.0}


@pytest.mark.parametrize("score,key", [
    (0.86, "consistent_adherer"), (1.0, "consistent_adherer"), (0.85, "consistent_adherer"),
    (0.849, "occasional_skipper"), (0.70, "occasional_skipper"), (0.60, "occasional_skipper"),
    (0.599, "chronic_non_adherer"), (0.0, "chronic_non_adherer"),
])
def test_score_bands(score, key):
    assert adherence_archetype(score, HONEST)["key"] == key


@pytest.mark.parametrize("score", [0.0, 0.3, 0.599, 0.6, 0.7, 0.849, 0.85, 0.9, 1.0])
@pytest.mark.parametrize("latency_variance", [0.5, 5.0])
def test_never_contradicts_the_classification(score, latency_variance):
    """Without the refill signal the archetype is exactly classify()'s answer, latency rule included."""
    classification = classify(score, latency_variance)
    assert adherence_archetype(score, HONEST, classification)["key"] == classification


def test_the_latency_rule_names_an_unreliable_reporter():
    a = adherence_archetype(0.7, HONEST, "unreliable_reporter")
    assert a["key"] == "unreliable_reporter" and "even response times" in a["rule"]


@pytest.mark.parametrize("score", [0.95, 0.72, 0.4])
def test_high_reports_with_late_refills_is_an_unreliable_reporter_in_any_band(score):
    a = adherence_archetype(score, {"historical_rate_90d": 0.9, "refill_ratio": 1.3})
    assert a["key"] == "unreliable_reporter" and a["label"] == "Unreliable Reporter"
    assert "clinician conversation" in a["action"]


@pytest.mark.parametrize("components", [
    {"historical_rate_90d": 0.84, "refill_ratio": 1.6},    # reports are not high
    {"historical_rate_90d": 0.95, "refill_ratio": 1.24},   # refills about on time
    {"historical_rate_90d": 0.95, "refill_ratio": 0.5},    # early refills do not contradict the reports
    {"historical_rate_90d": 0.95, "refill_ratio": None},   # no refill data: neutral
    {},
    None,
])
def test_not_an_unreliable_reporter(components):
    assert adherence_archetype(0.7, components)["key"] == "occasional_skipper"


def test_labels_and_rule_text():
    a = adherence_archetype(0.9, HONEST)
    assert a == {"key": "consistent_adherer", "label": "Consistent Adherer", "rule": "trust score 0.90, 0.85 or above",
                 "action": "No intervention needed."}


def test_the_score_and_its_components_are_left_as_they_are():
    result = {"score": 0.72, "classification": "occasional_skipper", "components": dict(HONEST), "action": "x"}
    before = {k: (dict(v) if isinstance(v, dict) else v) for k, v in result.items()}
    out = with_archetype(result)
    assert {k: out[k] for k in before} == before and out["archetype"]["key"] == "occasional_skipper"


def test_trust_score_route_carries_the_archetype(client):
    scores = [{"medication_name": "metformin", "score": 0.91, "classification": "consistent_adherer",
               "components": HONEST, "action": "No intervention needed. Accept self-reports."},
              {"medication_name": "lisinopril", "score": 0.7, "classification": "occasional_skipper",
               "components": {"historical_rate_90d": 0.9, "refill_ratio": 1.4}, "action": "x"}]
    token = login(client, "physician").json()["token"]
    with patch("app.main.compute_all_trust_scores", new=AsyncMock(return_value=scores)), \
            patch("app.main.log_audit", new=AsyncMock()):
        r = client.get("/patients/00000000-0000-0000-0000-000000000001/trust-scores", headers=auth_header(token))
    assert r.status_code == 200
    got = {s["medication_name"]: (s["score"], s["archetype"]["key"]) for s in r.json()["trust_scores"]}
    assert got == {"metformin": (0.91, "consistent_adherer"), "lisinopril": (0.7, "unreliable_reporter")}
