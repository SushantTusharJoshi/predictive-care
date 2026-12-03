"""FR-3.3.1: adherence and trust-score sorts on the patient list for the roles that may see them. Access is not
widened: model-risk sort stays physician and admin, and list rows keep their risk fields as before."""
from unittest.mock import AsyncMock, patch

import pandas as pd
import pytest

import app.main as m
from tests.conftest import auth_header, login
from tests.test_list_risk import AgeModel

A, B, C, D = (f"00000000-0000-0000-0000-00000000000{x}" for x in "abcd")
AGES = {A: 30, B: 80, C: 55}
ADHERENCE = {A: 92.0, B: 40.0, C: 71.5}   # D has no live features (a sign-up patient, say)
TRUST = {A: 0.9, C: 0.35}                 # B and D have no trust score
ROWS = {p: {"patient_id": p, "mrn": f"PC-000000{i}", "first_name": f"F{i}", "last_name": f"L{i}",
            "age": AGES.get(p, 40), "adherence_archetype": "good", "n_sdoh_risks": 0}
        for i, p in enumerate((A, B, C, D), start=1)}


@pytest.fixture()
def world(monkeypatch):
    saved_models, saved_cols, saved_info = dict(m.MODELS), list(m.FEATURE_COLS), dict(m.MODEL_INFO)
    m.MODELS.clear()
    m.MODELS.update({"er_visit_30d": {"model": AgeModel()}, "care_need_90d": {"model": AgeModel(calibrator=None)}})
    m.FEATURE_COLS[:] = ["age", "adherence_rate_90d"]
    m.MODEL_INFO["version"] = "v1"
    m._RISK_CACHE.update(key=None, at=None, scores={})
    live = pd.DataFrame({"patient_id": list(AGES), "age": list(AGES.values()),
                         "adherence_rate_90d": [ADHERENCE[p] for p in AGES]})
    patch("app.ml.drift.load_live", return_value=live).start()
    monkeypatch.setattr(m, "search_patient_ids", AsyncMock(return_value=[A, B, C, D]))
    monkeypatch.setattr(m, "search_patients", AsyncMock(return_value={
        "patients": [dict(ROWS[p]) for p in (A, B)], "total": 2, "page": 1, "page_size": 50, "total_pages": 1}))
    monkeypatch.setattr(m, "patients_by_ids", AsyncMock(side_effect=lambda page: [dict(ROWS[p]) for p in page]))
    monkeypatch.setattr(m, "get_patient_features", AsyncMock(side_effect=lambda pid: {"age": AGES.get(pid, 40)}))
    monkeypatch.setattr(m, "latest_trust_by_patient", AsyncMock(side_effect=lambda ids: {i: TRUST[i] for i in ids if i in TRUST}))
    monkeypatch.setattr(m, "log_audit", AsyncMock())
    yield
    patch.stopall()
    m.MODELS.clear()
    m.MODELS.update(saved_models)
    m.FEATURE_COLS[:] = saved_cols
    m.MODEL_INFO.update(saved_info)
    m._RISK_CACHE.update(key=None, at=None, scores={})


def _get(client, username, query=""):
    return client.get(f"/patients?{query}", headers=auth_header(login(client, username).json()["token"]))


def _order(resp):
    assert resp.status_code == 200, resp.text
    return [r["mrn"] for r in resp.json()["patients"]]


@pytest.mark.parametrize("role", ["physician", "nurse", "pharmacist"])
def test_roles_with_adherence_sort_by_it_across_every_patient(client, world, role):
    resp = _get(client, role, "sort_by=adherence_rate_90d&sort_dir=asc")
    assert _order(resp) == ["PC-0000002", "PC-0000003", "PC-0000001", "PC-0000004"]   # 40, 71.5, 92, then none
    assert resp.json()["sort"] == {"by": "adherence_rate_90d", "unscored": 1}
    assert _order(_get(client, role, "sort_by=adherence_rate_90d&sort_dir=desc"))[:3] == [
        "PC-0000001", "PC-0000003", "PC-0000002"]


def test_physician_sorts_by_lowest_trust_score(client, world):
    resp = _get(client, "physician", "sort_by=trust_score&sort_dir=asc")
    assert _order(resp) == ["PC-0000003", "PC-0000001", "PC-0000002", "PC-0000004"]   # 0.35, 0.9, then by id
    assert resp.json()["sort"]["unscored"] == 2


@pytest.mark.parametrize("role,sort", [("coordinator", "adherence_rate_90d"), ("nurse", "trust_score"),
                                       ("pharmacist", "trust_score"), ("admin", "adherence_rate_90d"),
                                       ("nurse", "er_visit_30d"), ("coordinator", "trust_score")])
def test_roles_without_the_permission_are_refused(client, world, role, sort):
    resp = _get(client, role, f"sort_by={sort}")
    assert resp.status_code == 403


def test_list_rows_are_unchanged_by_the_new_sorts(client, world):
    # the list-risk decision stands: physician rows carry no risk numbers, the admin's do
    rows = _get(client, "physician", "sort_by=adherence_rate_90d").json()["patients"]
    assert all(r["risk_scores"] is None for r in rows)
    rows = _get(client, "admin", "sort_by=age").json()["patients"]
    assert rows[1]["risk_scores"]["er_visit_30d"] == 0.8


@pytest.mark.postgres
def test_latest_trust_by_patient_takes_each_medications_latest_then_the_lowest(pg_db):
    import uuid
    from datetime import datetime, timedelta

    from sqlalchemy import text

    from app.data import database_pg as db
    p1, p2 = uuid.uuid4(), uuid.uuid4()
    now = datetime(2026, 12, 3, 12, 0)
    with pg_db.sync.begin() as conn:
        for p in (p1, p2):
            conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, age) VALUES (:p, 'A', 'B', 70)"),
                         {"p": p})
        for pid, med, score, age_h in ((p1, "metformin", 0.2, 5), (p1, "metformin", 0.9, 1), (p1, "lisinopril", 0.7, 1),
                                       (p2, "metformin", 0.5, 1)):
            conn.execute(text("INSERT INTO trust_scores (patient_id, medication_name, score, classification, computed_at) "
                              "VALUES (:p, :m, :s, 'x', :t)"),
                         {"p": pid, "m": med, "s": score, "t": now - timedelta(hours=age_h)})
    out = pg_db.run(db.latest_trust_by_patient([str(p1), str(p2)]))
    assert out[str(p1)] == pytest.approx(0.7) and out[str(p2)] == pytest.approx(0.5)
    assert set(pg_db.run(db.latest_trust_by_patient([str(p2)]))) == {str(p2)}   # only the patients asked for
    assert pg_db.run(db.latest_trust_by_patient([])) == {}
