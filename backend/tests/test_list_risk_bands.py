"""FR-3.3.1: physician and admin list rows carry each target's nightly stored score (NFR-4.4.2, app/ml/batch_score.py)
as the risk cards' band, with its model version and scored time. The list reads the stored scores only: no model,
no feature query and no live population load at request time. Roles that do not see model risk get no field."""
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest

import app.main as m
from app.services.risk_bands import band_for
from tests.conftest import auth_header, login
from tests.test_list_risk import AgeModel

A, B, C = (f"00000000-0000-0000-0000-00000000000{x}" for x in "abc")
AT = datetime(2026, 12, 4, 7, 31, tzinfo=UTC)
ROWS = [{"patient_id": p, "mrn": f"PC-000000{i}", "first_name": f"F{i}", "last_name": f"L{i}", "age": 50,
         "adherence_archetype": "good", "n_sdoh_risks": 0} for i, p in enumerate((A, B, C), start=1)]


def _stored(score, calibrated=True, version="v7"):
    return {"score": score, "calibrated": calibrated, "model_version": version, "scored_at": AT}


STORED = {A: {"er_visit_30d": _stored(0.71), "care_need_90d": _stored(0.41)},
          B: {"er_visit_30d": _stored(0.4), "care_need_90d": _stored(0.9, calibrated=False)}}   # C: not scored


@pytest.fixture()
def world(monkeypatch):
    model = AgeModel()
    saved_models, saved_cols = dict(m.MODELS), list(m.FEATURE_COLS)
    m.MODELS.clear()
    m.MODELS.update({"er_visit_30d": {"model": model}, "care_need_90d": {"model": model}})
    m.FEATURE_COLS[:] = ["age"]
    load_live = patch("app.ml.drift.load_live").start()
    stored = AsyncMock(return_value=STORED)
    features = AsyncMock(return_value={"age": 50})
    monkeypatch.setattr(m, "stored_scores_for", stored)
    monkeypatch.setattr(m, "get_patient_features", features)
    monkeypatch.setattr(m, "search_patients", AsyncMock(side_effect=lambda *a, **k: {
        "patients": [dict(r) for r in ROWS], "total": 3, "page": 1, "total_pages": 1}))
    monkeypatch.setattr(m, "log_audit", AsyncMock())
    yield type("World", (), {"model": model, "load_live": load_live, "stored": stored, "features": features})
    patch.stopall()
    m.MODELS.clear()
    m.MODELS.update(saved_models)
    m.FEATURE_COLS[:] = saved_cols


def _get(client, username, query=""):
    resp = client.get(f"/patients?{query}", headers=auth_header(login(client, username).json()["token"]))
    assert resp.status_code == 200
    return resp.json()


def test_physician_rows_show_the_stored_band_without_a_model_call(client, world):
    body = _get(client, "physician")
    rows = {r["patient_id"]: r for r in body["patients"]}
    assert body["stored_risk_status"] == "ok"
    assert rows[A]["stored_risk"] == {
        "care_need_90d": {"band": "moderate", "calibrated": True, "model_version": "v7", "scored_at": AT.isoformat()},
        "er_visit_30d": {"band": "high", "calibrated": True, "model_version": "v7", "scored_at": AT.isoformat()}}
    assert rows[B]["stored_risk"]["er_visit_30d"]["band"] == "low"
    # an uncalibrated score gets no band (the patient page shows it as a rank, not a band)
    assert rows[B]["stored_risk"]["care_need_90d"] == {"band": None, "calibrated": False, "model_version": "v7",
                                                       "scored_at": AT.isoformat()}
    assert rows[C]["stored_risk"] is None                     # "not scored yet", never a guessed value
    # the risk numbers rule is unchanged, and nothing was scored for this request
    assert all(r["risk_scores"] is None for r in body["patients"])
    world.load_live.assert_not_called()
    world.features.assert_not_called()
    assert world.model.calls == 0
    assert sorted(world.stored.await_args.args[0]) == [A, B, C]


@pytest.mark.parametrize("score", [0.0, 0.4, 0.41, 0.7, 0.71, 0.99])
def test_the_band_is_the_risk_cards_band(client, world, score):
    world.stored.return_value = {A: {"er_visit_30d": _stored(score)}}
    rows = {r["patient_id"]: r for r in _get(client, "physician")["patients"]}
    assert rows[A]["stored_risk"]["er_visit_30d"]["band"] == band_for(score)


def test_admin_rows_carry_the_band_and_stay_de_identified(client, world):
    rows = _get(client, "admin")["patients"]
    assert not {"patient_id", "first_name", "last_name"} & {k for r in rows for k in r}
    by_mrn = {r["mrn"]: r for r in rows}
    assert by_mrn["PC-0000001"]["stored_risk"]["er_visit_30d"]["band"] == "high"
    assert by_mrn["PC-0000003"]["stored_risk"] is None


def test_the_physician_risk_sort_rows_carry_the_band_too(client, world, monkeypatch):
    monkeypatch.setattr(m, "_risk_scores", AsyncMock(return_value={A: {"er_visit_30d": 0.2}, B: {"er_visit_30d": 0.9}}))
    monkeypatch.setattr(m, "search_patient_ids", AsyncMock(return_value=[A, B, C]))
    by_id = {r["patient_id"]: r for r in ROWS}
    monkeypatch.setattr(m, "patients_by_ids", AsyncMock(side_effect=lambda page: [dict(by_id[p]) for p in page]))
    rows = _get(client, "physician", "sort_by=er_visit_30d&sort_dir=desc")["patients"]
    assert [r["patient_id"] for r in rows] == [B, A, C]
    assert rows[0]["stored_risk"]["er_visit_30d"]["band"] == "low" and rows[2]["stored_risk"] is None


@pytest.mark.parametrize("username", ["nurse", "coordinator", "pharmacist"])
def test_roles_that_do_not_see_risk_get_no_band(client, world, username):
    body = _get(client, username)
    assert "stored_risk_status" not in body
    assert all("stored_risk" not in r for r in body["patients"])
    world.stored.assert_not_called()


def test_unreadable_scores_say_so_instead_of_guessing(client, world):
    world.stored.side_effect = ConnectionError("db down")
    body = _get(client, "physician")
    assert body["stored_risk_status"] == "unavailable"
    assert all(r["stored_risk"] is None for r in body["patients"])
