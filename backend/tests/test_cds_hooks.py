"""NFR-4.5.3: CDS Hooks discovery and the patient-view risk service (app/routers/cds_hooks.py).

Cards follow FR-3.4.1 (no autonomous action): no suggestions or links that would act, no treatment or scheduling
advice (services/narrative_checks.check_rules, the narrative rules), and "Clinician decision required" on each.
Access is that of POST /predict/{patient_id}. The database and the models are mocked.
"""
from unittest.mock import AsyncMock

import pytest

from app import main
from app.ml.explain import feature_label, narrative_label, top_factors
from app.ml.sufficiency import NO_ACTIVITY, insufficient
from app.routers import cds_hooks
from app.services.auth import ALL_ROLES, roles_with
from app.services.narrative_checks import check_rules
from tests.conftest import auth_header, login
from tests.test_visibility import MRN, P1, P2, world  # noqa: F401  (world is a fixture)

FEATURES = ["adherence_rate_90d", "n_sdoh_risks", "age", "avg_sbp", "bmi", "smoker"]
SHAP = [0.9, 0.4, -0.3, 0.2, 0.1, 0.0]
VALUES = {"adherence_rate_90d": 0.41, "n_sdoh_risks": 3, "age": 71, "avg_sbp": 151, "bmi": 30.1, "smoker": 0}


def _pred(prob, level, label, calibrated=True):
    return {"probability": prob, "calibrated": calibrated, "percentile": 91.0, "risk_level": level,
            "risk_label": label, "top_features": [{"feature": "adherence_rate_90d", "shap_value": 0.9, "value": 0.41}],
            "explanation": top_factors(FEATURES, SHAP, VALUES), "threshold": 0.5, "flagged": prob >= 0.5,
            "model_version": "v-test"}


PREDS = {"er_visit_30d": _pred(0.78, "high", "high risk"),
         "care_need_30d": _pred(0.22, "low", "low risk"),
         "care_need_90d": _pred(0.5, "above_typical", "higher than most patients", calibrated=False)}
HOOK = {"hook": "patient-view", "hookInstance": "d1577c69-dfbe-44ad-ba6d-3e05e953b2ea",
        "context": {"userId": "Practitioner/example", "patientId": P1}}
URL = "/cds-services/patient-risk"


@pytest.fixture()
def hooks(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(main, "MODELS", {t: {"model": object()} for t in PREDS})
    monkeypatch.setattr(main, "FEATURE_COLS", FEATURES)
    monkeypatch.setattr(main, "_predictions_or_reason", AsyncMock(return_value=PREDS))
    audit = AsyncMock()
    monkeypatch.setattr("app.routers.cds_hooks.log_audit", audit)
    return audit


def _post(client, username, body=HOOK):
    token = login(client, username).json()["token"]
    return client.post(URL, json=body, headers=auth_header(token))


def _hook(patient_id):
    return {**HOOK, "context": {**HOOK["context"], "patientId": patient_id}}


def _check_card(card):
    """CDS Hooks 1.0 card: summary (under 140 characters), indicator, source.label; no actions (FR-3.4.1)."""
    assert card["summary"] and len(card["summary"]) < 140
    assert card["indicator"] in {"info", "warning", "critical"}
    assert card["source"]["label"]
    assert not {"suggestions", "selectionBehavior", "links", "overrideReasons"} & set(card)
    assert "Clinician decision required" in card["summary"] and cds_hooks.DECISION in card["detail"]


def _wording_problems(text: str) -> list[str]:
    """The narrative rules on the card's own words, factor names included: the card names factors in the narrative's
    words (narrative_label, app/ml/explain.py), which pass these rules. The sufficiency reason (app/ml/sufficiency.py)
    is the app's existing caregiver wording and is taken out first."""
    return check_rules(text.replace(NO_ACTIVITY, ""))


def test_discovery_lists_the_patient_view_service(client):
    resp = client.get("/cds-services")
    assert resp.status_code == 200
    [service] = resp.json()["services"]
    assert service["hook"] == "patient-view" and service["id"] == "patient-risk"
    assert service["description"] and service["title"]
    assert not _wording_problems(service["description"])


def test_valid_card_response(client, hooks):
    resp = _post(client, "physician")
    assert resp.status_code == 200
    cards = resp.json()["cards"]
    assert len(cards) == 3
    for card in cards:
        _check_card(card)
        assert not _wording_problems(card["summary"] + "\n" + card["detail"]), card["detail"]
    care30, care90, er = cards   # sorted by target
    assert er["summary"] == "ER visit, 30 days: high risk. Clinician decision required"
    assert er["indicator"] == "warning" and care30["indicator"] == "info" and care90["indicator"] == "warning"
    assert "**high risk** (probability 78%)" in er["detail"]
    assert "probability" not in care90["detail"]   # an uncalibrated score is a rank, never a probability
    assert "- Recent adherence (last 90 days): raises the score (" in er["detail"]
    assert "- Number of social risks: raises the score (" in er["detail"]
    assert "- Age: lowers the score (" in er["detail"]
    assert "0.41" not in er["detail"] and "151" not in er["detail"]   # labels only, not the patient's values
    main._predictions_or_reason.assert_awaited_once_with(P1)
    args, kwargs = hooks.await_args
    assert args[:3] == ("physician", "physician", "cds_patient_risk") and kwargs["patient_id"] == P1
    assert kwargs["details"] == {"hook": "patient-view", "cards": 3}


def test_card_names_factors_in_the_narrative_words(client, hooks):
    """The CDS card, the clinician risk card and the template narrative name a factor the same way: narrative_label
    (app/ml/explain.py), not the plain label where the two differ."""
    resp = _post(client, "physician")
    assert resp.status_code == 200
    detail = "\n".join(c["detail"] for c in resp.json()["cards"])
    for f in top_factors(FEATURES, SHAP, VALUES)["factors"]:
        assert f"- {narrative_label(f['feature'])}: " in detail
        if narrative_label(f["feature"]) != feature_label(f["feature"]):
            assert feature_label(f["feature"]) not in detail
    assert "Doses taken" not in detail


def test_admin_gets_bands_without_factors_by_mrn(client, hooks):
    check = _post(client, "admin", _hook(P1))
    assert check.status_code == 403   # the de-identified admin addresses patients by MRN only
    resp = _post(client, "admin", _hook(MRN[P1]))
    assert resp.status_code == 200
    for card in resp.json()["cards"]:
        _check_card(card)
        assert cds_hooks.FACTORS_HEADING not in card["detail"]


def test_unknown_patient_is_403_and_audited(client, hooks, refusals):
    resp = _post(client, "physician", _hook("00000000-0000-0000-0000-0000000000ff"))
    assert resp.status_code == 403
    hooks.assert_not_awaited()
    main._predictions_or_reason.assert_not_awaited()
    [row] = refusals.rows
    assert (row["username"], row["action"], row["resource"]) == ("physician", "access_denied", URL)
    assert row["patient_id_accessed"] == "00000000-0000-0000-0000-0000000000ff"   # from context.patientId


def test_off_team_patient_is_403(client, hooks):
    assert _post(client, "physician", _hook(P2)).status_code == 403
    main._predictions_or_reason.assert_not_awaited()


@pytest.mark.parametrize("role", sorted(set(ALL_ROLES) - set(roles_with("view_predictions"))))
def test_unauthorised_role_is_403(client, hooks, refusals, role):
    username = {"patient": "patient1", "caregiver": "caregiver1"}.get(role, role)
    resp = _post(client, username)
    assert resp.status_code == 403
    main._predictions_or_reason.assert_not_awaited()
    assert refusals.rows[0]["action"] == "access_denied"


def test_no_token_is_401(client, hooks):
    assert client.post(URL, json=HOOK).status_code == 401


def test_bad_requests(client, hooks):
    assert _post(client, "physician", {**HOOK, "hook": "order-sign"}).status_code == 400
    assert _post(client, "physician", {**HOOK, "context": {}}).status_code == 400
    assert _post(client, "physician", {"hook": "patient-view", "context": {"patientId": P1}}).status_code == 422
    main._predictions_or_reason.assert_not_awaited()


def test_insufficient_data_is_one_info_card(client, hooks, monkeypatch):
    monkeypatch.setattr(main, "_predictions_or_reason", AsyncMock(return_value=insufficient(NO_ACTIVITY)))
    [card] = _post(client, "physician").json()["cards"]
    _check_card(card)
    assert card["indicator"] == "info" and NO_ACTIVITY in card["detail"]


def test_models_not_loaded_is_503(client, hooks, monkeypatch):
    monkeypatch.setattr(main, "MODELS", {})
    assert _post(client, "physician").status_code == 503


def test_a_failed_target_gets_an_unavailable_card():
    cards = cds_hooks.risk_cards({"er_visit_30d": {"error": "Prediction unavailable"}})
    assert cards[0]["summary"] == "ER visit, 30 days: risk score unavailable" and cards[0]["indicator"] == "info"
