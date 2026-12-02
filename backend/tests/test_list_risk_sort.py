"""FR-3.3.1: the patient list sorts by each model target for the roles that see model risk (physician, admin).

The order comes from every matching patient's score (the alert sweep's features and models, cached per model
version), not from one page; the visibility rules are unchanged: the physician's list rows still carry no risk
numbers, and the admin's rows stay de-identified (MRN only).
"""
from unittest.mock import AsyncMock, patch

import pandas as pd
import pytest

import app.main as m
from tests.conftest import auth_header, login
from tests.test_list_risk import AgeModel

A, B, C, D = (f"00000000-0000-0000-0000-00000000000{x}" for x in "abcd")
AGES = {A: 30, B: 80, C: 55}          # D has no score (a sign-up patient, say)
ROWS = {p: {"patient_id": p, "mrn": f"PC-000000{i}", "first_name": f"F{i}", "last_name": f"L{i}",
            "age": AGES.get(p, 40), "adherence_archetype": "good", "n_sdoh_risks": 0}
        for i, p in enumerate((A, B, C, D), start=1)}


@pytest.fixture()
def world(monkeypatch):
    saved_models, saved_cols, saved_info = dict(m.MODELS), list(m.FEATURE_COLS), dict(m.MODEL_INFO)
    m.MODELS.clear()
    m.MODELS.update({"er_visit_30d": {"model": AgeModel()}, "care_need_90d": {"model": AgeModel()}})
    m.FEATURE_COLS[:] = ["age", "adherence_rate_90d"]
    m.MODEL_INFO["version"] = "v1"
    m._RISK_CACHE.update(key=None, at=None, scores={})
    live = pd.DataFrame({"patient_id": list(AGES), "age": list(AGES.values()), "adherence_rate_90d": [0.5] * 3})
    load_live = patch("app.ml.drift.load_live", return_value=live).start()
    ids = AsyncMock(return_value=[A, B, C, D])
    monkeypatch.setattr(m, "search_patient_ids", ids)
    monkeypatch.setattr(m, "patients_by_ids", AsyncMock(side_effect=lambda page: [dict(ROWS[p]) for p in page]))
    monkeypatch.setattr(m, "get_patient_features", AsyncMock(side_effect=lambda pid: {"age": AGES.get(pid, 40)}))
    monkeypatch.setattr(m, "log_audit", AsyncMock())
    yield type("World", (), {"load_live": load_live, "ids": ids})
    patch.stopall()
    m.MODELS.clear()
    m.MODELS.update(saved_models)
    m.FEATURE_COLS[:] = saved_cols
    m.MODEL_INFO.update(saved_info)
    m._RISK_CACHE.update(key=None, at=None, scores={})


def _get(client, username, query):
    return client.get(f"/patients?{query}", headers=auth_header(login(client, username).json()["token"]))


def test_physician_sorts_by_er_risk_across_every_page(client, world):
    resp = _get(client, "physician", "sort_by=er_visit_30d&sort_dir=desc&page_size=2")
    assert resp.status_code == 200
    body = resp.json()
    assert [r["patient_id"] for r in body["patients"]] == [B, C]
    assert body["total"] == 4 and body["total_pages"] == 2 and body["sort"] == {"target": "er_visit_30d", "unscored": 1}
    assert world.ids.await_args.kwargs == {"care_team_of": "physician"}   # the care team only
    # the list-risk decision is unchanged: the physician's list rows carry no risk numbers
    assert all(r["risk_scores"] is None for r in body["patients"])
    page2 = _get(client, "physician", "sort_by=er_visit_30d&sort_dir=desc&page_size=2&page=2").json()
    assert [r["patient_id"] for r in page2["patients"]] == [A, D]        # unscored last


def test_ascending_puts_the_lowest_score_first_and_unscored_still_last(client, world):
    body = _get(client, "physician", "sort_by=care_need_90d&sort_dir=asc").json()
    assert [r["patient_id"] for r in body["patients"]] == [A, C, B, D]


def test_admin_sorts_by_risk_and_stays_de_identified(client, world):
    body = _get(client, "admin", "sort_by=er_visit_30d&sort_dir=desc").json()
    rows = body["patients"]
    assert [r["mrn"] for r in rows] == ["PC-0000002", "PC-0000003", "PC-0000001", "PC-0000004"]
    assert not {"patient_id", "first_name", "last_name"} & {k for r in rows for k in r}
    assert rows[0]["risk_scores"]["er_visit_30d"] == 0.8
    assert world.ids.await_args.kwargs == {}


@pytest.mark.parametrize("username", ["nurse", "coordinator", "pharmacist"])
def test_roles_that_do_not_see_risk_cannot_sort_by_it(client, world, username):
    resp = _get(client, username, "sort_by=er_visit_30d")
    assert resp.status_code == 403 and "model risk" in resp.json()["detail"]
    world.load_live.assert_not_called()


def test_unknown_columns_are_still_refused(client, world):
    assert _get(client, "physician", "sort_by=risk_scores").status_code == 400
    assert _get(client, "physician", "sort_by=er_visit_30d&sort_dir=sideways").status_code == 400


def test_no_model_for_the_target_is_503(client, world):
    del m.MODELS["er_visit_30d"]
    assert _get(client, "physician", "sort_by=er_visit_30d").status_code == 503


def test_scores_are_computed_once_per_model_version(client, world):
    _get(client, "physician", "sort_by=er_visit_30d")
    _get(client, "admin", "sort_by=care_need_90d")
    assert world.load_live.call_count == 1
    m.MODEL_INFO["version"] = "v2"                    # a retrain swapped the model in
    _get(client, "physician", "sort_by=er_visit_30d")
    assert world.load_live.call_count == 2


def test_the_default_sort_is_unchanged(client, world):
    with patch("app.main.search_patients", new=AsyncMock(return_value={"patients": [], "total": 0, "page": 1,
                                                                        "total_pages": 1})) as search:
        assert _get(client, "physician", "sort_by=age&sort_dir=desc").status_code == 200
    assert search.await_args.args[4:6] == ("age", "desc")
    world.load_live.assert_not_called()


@pytest.mark.postgres
def test_ids_and_rows_on_postgres(pg_db):
    import uuid

    from sqlalchemy import text

    import app.data.database_pg as db

    pids = [uuid.uuid4() for _ in range(3)]
    with pg_db.sync.begin() as conn:
        for i, (pid, arch) in enumerate(zip(pids, ("good", "poor", "good"), strict=True)):
            conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, age, adherence_archetype) "
                              "VALUES (:p, :f, 'Diaz', 60, :a)"), {"p": pid, "f": f"Ana{i}", "a": arch})
        for pid in pids[:2]:
            conn.execute(text("INSERT INTO care_team (patient_id, staff_username, role) "
                              "VALUES (:p, 'physician', 'physician')"), {"p": pid})
        mrn = conn.execute(text("SELECT mrn FROM patients WHERE patient_id = :p"), {"p": pids[0]}).scalar()
    ids = [str(p) for p in pids]
    assert sorted(pg_db.run(db.search_patient_ids())) == sorted(ids)
    assert sorted(pg_db.run(db.search_patient_ids(care_team_of="physician"))) == sorted(ids[:2])
    assert pg_db.run(db.search_patient_ids(archetype="good", care_team_of="physician")) == [ids[0]]
    assert pg_db.run(db.search_patient_ids(q=mrn)) == [ids[0]]
    rows = pg_db.run(db.patients_by_ids([ids[2], ids[0]]))
    assert [r["patient_id"] for r in rows] == [ids[2], ids[0]]
    # the list query kept its filters after they moved into _patient_filters
    page = pg_db.run(db.search_patients(archetype="good", sort_by="first_name", care_team_of="physician"))
    assert page["total"] == 1 and page["patients"][0]["first_name"] == "Ana0"
