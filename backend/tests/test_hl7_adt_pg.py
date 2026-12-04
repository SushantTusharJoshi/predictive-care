"""HL7 v2 ADT ingestion on a real Postgres (NFR-4.5.2): encounters written and updated, idempotency, unknown MRNs, and
rows written any other way left exactly as they were. Skipped unless PC_TEST_DATABASE_URL is set (tests/conftest.py).
"""
import uuid
from datetime import date
from unittest.mock import patch

import pytest
from sqlalchemy import text
from starlette.testclient import TestClient

import app.services.auth as auth
from app.integrations import hl7_adt
from tests.hl7_samples import adt

pytestmark = pytest.mark.postgres

USER = {"username": "ops-token", "role": "machine"}
OPS_TOKEN = "hl7-pg-ops-token"


def _patient(conn, mrn: str) -> uuid.UUID:
    pid = uuid.uuid4()
    conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, age, mrn) "
                      "VALUES (:p, 'Ana', 'Diaz', 70, :m)"), {"p": pid, "m": mrn})
    return pid


@pytest.fixture()
def seeded(pg_db):
    """Two patients; the first has two encounters recorded before any HL7 message (one on the admit day)."""
    with pg_db.sync.begin() as conn:
        pid = _patient(conn, "PC-0000001")
        other = _patient(conn, "PC-0000002")
        for d, kind in ((date(2026, 11, 28), "office_visit"), (date(2026, 10, 1), "er")):
            conn.execute(text("INSERT INTO encounters (encounter_id, patient_id, encounter_date, encounter_type, "
                              "chief_complaint, provider, discharge_disposition) "
                              "VALUES (:e, :p, :d, :t, 'follow_up', 'Dr Old', NULL)"),
                         {"e": uuid.uuid4(), "p": pid, "d": d, "t": kind})
    pg_db.pid, pg_db.other = pid, other
    pg_db.before = _encounters(pg_db)
    return pg_db


def _encounters(pg_db) -> dict:
    with pg_db.sync.connect() as conn:
        return {r.encounter_id: tuple(r) for r in conn.execute(text("SELECT * FROM encounters"))}


def _links(pg_db) -> list:
    with pg_db.sync.connect() as conn:
        return conn.execute(text("SELECT control_id, event, visit_number, encounter_id, source "
                                 "FROM hl7_adt_messages ORDER BY received_at, control_id")).all()


def _ingest(pg_db, *messages):
    return pg_db.run(hl7_adt.ingest_many(list(messages), USER))


def _unchanged(pg_db) -> dict:
    """The encounters written by HL7: every row that existed before is identical."""
    after = _encounters(pg_db)
    assert {k: after[k] for k in pg_db.before} == pg_db.before
    return {k: v for k, v in after.items() if k not in pg_db.before}


def test_admit_update_discharge_write_one_encounter(seeded):
    [a01] = _ingest(seeded, adt("A01", control_id="M1"))
    assert (a01.code, a01.outcome) == ("AA", "created")
    [new] = _unchanged(seeded).values()
    assert new[1:] == (seeded.pid, date(2026, 11, 28), "er", "Chest pain", "Ana Rivera", None)

    [a08] = _ingest(seeded, adt("A08", control_id="M2", patient_class="I", attending='""',
                                dg1="DG1|1||J18.9^Pneumonia^I10|||A"))
    [a03] = _ingest(seeded, adt("A03", control_id="M3", disposition="01"))
    assert (a08.code, a08.outcome, a03.code, a03.outcome) == ("AA", "updated", "AA", "updated")
    assert a08.encounter_id == a03.encounter_id == a01.encounter_id
    [new] = _unchanged(seeded).values()
    assert new[1:] == (seeded.pid, date(2026, 11, 28), "inpatient", "Pneumonia", None, "01")
    assert [(c, e, v, s) for c, e, v, _, s in _links(seeded)] == [
        ("M1", "A01", "V1001", "hl7v2"), ("M2", "A08", "V1001", "hl7v2"), ("M3", "A03", "V1001", "hl7v2")]


def test_the_same_control_id_twice_writes_once(seeded):
    first = _ingest(seeded, adt("A01", control_id="DUP"))
    again = _ingest(seeded, adt("A01", control_id="DUP"), adt("A01", control_id="DUP"))
    assert [r.outcome for r in first + again] == ["created", "duplicate", "duplicate"]
    assert all(r.code == "AA" for r in first + again)
    assert len(_unchanged(seeded)) == 1 and len(_links(seeded)) == 1
    # a repeated A08 changes nothing either
    _ingest(seeded, adt("A08", control_id="U1", patient_class="I"))
    with seeded.sync.begin() as conn:   # a later edit, made by hand: replaying U1 must not undo it
        conn.execute(text("UPDATE encounters SET encounter_type = 'er' WHERE encounter_id = :e"),
                     {"e": uuid.UUID(first[0].encounter_id)})
    [replay] = _ingest(seeded, adt("A08", control_id="U1", patient_class="I"))
    assert replay.outcome == "duplicate"
    [new] = _unchanged(seeded).values()
    assert new[3] == "er"


def test_two_copies_at_once_still_write_once(seeded):
    import asyncio

    async def both():
        return await asyncio.gather(*(hl7_adt.ingest_one(adt("A01", control_id=f"RACE{i % 2}", visit="V9"))
                                      for i in range(4)))

    results = seeded.run(both())
    assert all(r.outcome in ("created", "duplicate", "already_admitted") for r in results)
    assert sum(r.outcome == "created" for r in results) == 1
    assert len(_unchanged(seeded)) == 1 and len(_links(seeded)) == 1


def test_the_same_control_id_from_another_sender_is_a_new_message(seeded):
    _ingest(seeded, adt("A01", control_id="C1"))
    [other] = _ingest(seeded, adt("A01", control_id="C1", visit="V2002", sender="CERNER^CLINIC"))
    assert other.outcome == "created" and len(_unchanged(seeded)) == 2


def test_a_retry_after_a_lost_race_answers_duplicate(seeded):
    """The unique key refuses the second writer (IntegrityError): the retry reads the winner and writes nothing."""
    from sqlalchemy.exc import IntegrityError

    real, calls = hl7_adt._apply, []

    async def lose_the_race(ev):
        if not calls:
            calls.append(ev.control_id)
            await real(ev)   # a concurrent copy commits first
            raise IntegrityError("INSERT", {}, Exception("unique"))
        return await real(ev)

    with patch.object(hl7_adt, "_apply", side_effect=lose_the_race):
        result = seeded.run(hl7_adt.ingest_one(adt("A01", control_id="LOST")))
    assert calls == ["LOST"] and (result.code, result.outcome) == ("AA", "duplicate")
    assert len(_unchanged(seeded)) == 1 and len(_links(seeded)) == 1


def test_another_senders_messages_never_reach_this_admit(seeded):
    _ingest(seeded, adt("A01", control_id="S1"))
    other = "CERNER^CLINIC"
    [upd] = _ingest(seeded, adt("A08", control_id="S2", patient_class="I", sender=other))
    [adm] = _ingest(seeded, adt("A01", control_id="S3", patient_class="O", sender=other))
    assert (upd.code, upd.outcome, adm.outcome) == ("AE", "no_admit", "created")
    new = sorted(_unchanged(seeded).values(), key=lambda r: r[3])
    assert [r[3] for r in new] == ["er", "office_visit"]


def test_an_older_update_arriving_late_changes_nothing(seeded):
    _ingest(seeded, adt("A01", control_id="T1"))
    newer = adt("A08", control_id="T3", patient_class="I").replace("|202611281431||ADT", "|202611281600||ADT")
    older = adt("A08", control_id="T2", patient_class="O").replace("|202611281431||ADT", "|202611281500||ADT")
    [a, b] = _ingest(seeded, newer, older)
    assert (a.outcome, b.code, b.outcome) == ("updated", "AA", "stale")
    [new] = _unchanged(seeded).values()
    assert new[3] == "inpatient"
    [again] = _ingest(seeded, older)
    assert again.outcome == "duplicate"


def test_an_unknown_mrn_is_left_out(seeded):
    [r] = _ingest(seeded, adt("A01", mrn="PC-0009999"))
    assert (r.code, r.outcome) == ("AA", "unknown_mrn")
    assert "MSA|AA|MSG0001|Not stored" in r.ack
    assert _unchanged(seeded) == {} and _links(seeded) == []


def test_a08_and_a03_only_touch_an_encounter_from_an_hl7_admit(seeded):
    """No HL7 admit for the visit: AE, and the patient's existing encounters (one on the same day) stay as they were."""
    results = _ingest(seeded, adt("A08", control_id="X1", patient_class="I"), adt("A03", control_id="X2"))
    assert [(r.code, r.outcome) for r in results] == [("AE", "no_admit"), ("AE", "no_admit")]
    assert _unchanged(seeded) == {} and _links(seeded) == []
    # the admit arrives late: the resend of X1 is applied, since an AE stores nothing
    _ingest(seeded, adt("A01", control_id="X0"))
    [late] = _ingest(seeded, adt("A08", control_id="X1", patient_class="I"))
    assert late.outcome == "updated"


def test_an_update_cannot_reach_another_patients_visit(seeded):
    _ingest(seeded, adt("A01", control_id="P1"))
    [r] = _ingest(seeded, adt("A08", control_id="P2", mrn="PC-0000002", patient_class="I"))
    assert (r.code, r.outcome) == ("AE", "no_admit")
    [new] = _unchanged(seeded).values()
    assert new[3] == "er"


def test_a_second_admit_for_the_same_visit_is_refused(seeded):
    _ingest(seeded, adt("A01", control_id="V1"))
    [r] = _ingest(seeded, adt("A01", control_id="V2", patient_class="I"))
    assert (r.code, r.outcome) == ("AE", "already_admitted")
    assert len(_unchanged(seeded)) == 1


def test_a_malformed_message_writes_nothing_and_its_resend_is_applied(seeded):
    [bad] = _ingest(seeded, adt("A01", control_id="F1", admit="not-a-date"))
    assert bad.code == "AE" and _unchanged(seeded) == {}
    [good] = _ingest(seeded, adt("A01", control_id="F1"))
    assert good.outcome == "created"


def test_each_message_is_audited_without_its_content(seeded):
    _ingest(seeded, adt("A01", control_id="AU1"), adt("A01", control_id="AU2", mrn="PC-0009999"), "garbage")
    with seeded.sync.connect() as conn:
        rows = conn.execute(text("SELECT action, resource, patient_id_accessed, details FROM audit_log "
                                 "WHERE action = 'hl7_adt_ingest' ORDER BY id")).all()
    assert [(r.details["control_id"], r.details["code"], r.details["outcome"]) for r in rows] == [
        ("AU1", "AA", "created"), ("AU2", "AA", "unknown_mrn"), ("", "AE", "malformed")]
    assert str(rows[0].patient_id_accessed) == str(seeded.pid) and rows[1].patient_id_accessed is None
    assert not any("Diaz" in str(r) or "Chest" in str(r) for r in rows)


def test_the_route_end_to_end(seeded, monkeypatch):
    from app.main import app

    monkeypatch.setenv("HL7_ADT_ENABLED", "true")
    monkeypatch.setattr(auth.settings, "ops_token", OPS_TOKEN)
    with patch("app.main.init_db"), patch("app.main.close_db"), patch("app.main.load_models"), \
            TestClient(app) as client:
        app.state.limiter.reset()
        resp = client.post("/ops/hl7/adt", headers={"Authorization": f"Bearer {OPS_TOKEN}"},
                           json={"messages": [adt(control_id="R1"), adt(control_id="R1"), adt(visit="")]})
    assert resp.status_code == 200
    body = resp.json()
    assert [(a["code"], a["outcome"]) for a in body["acks"]] == [("AA", "created"), ("AA", "duplicate"),
                                                                 ("AE", "malformed")]
    assert (body["accepted"], body["errors"]) == (2, 1)
    assert len(_unchanged(seeded)) == 1


def test_the_cli_reads_a_file_and_prints_acks(seeded, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HL7_ADT_ENABLED", "true")
    path = tmp_path / "feed.hl7"
    path.write_text(adt("A01", control_id="F1", sep="\n") + adt("A03", control_id="F2", sep="\n"))
    assert hl7_adt.main([str(path)]) == 0
    out = capsys.readouterr()
    assert "MSA|AA|F1|Accepted" in out.out and "MSA|AA|F2|Accepted" in out.out
    assert "Diaz" not in out.out + out.err
    [new] = _unchanged(seeded).values()
    assert new[6] == "discharged"


def test_the_cli_is_off_unless_enabled(seeded, tmp_path, monkeypatch):
    monkeypatch.delenv("HL7_ADT_ENABLED", raising=False)
    path = tmp_path / "feed.hl7"
    path.write_text(adt())
    assert hl7_adt.main([str(path)]) == 2
    assert _unchanged(seeded) == {}


def test_the_startup_schema_creates_the_table_and_is_idempotent(seeded):
    seeded.init_db()
    _ingest(seeded, adt("A01", control_id="S1"))
    seeded.init_db()
    assert len(_links(seeded)) == 1 and len(_unchanged(seeded)) == 1
