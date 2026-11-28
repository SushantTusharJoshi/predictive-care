"""PC-R1: care teams, demo patient logins and MRNs are arranged from existing rows, idempotently.

Runs both commands on a throwaway SQLite database built from the ORM models (no Postgres needed).
"""
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, func, select, text

from app.data import assign_care_teams as act
from app.data import assign_mrn
from app.data.models_pg import Base, CareTeam, Medication, Patient, PatientAccount

N = 40


@pytest.fixture()
def engine(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path / 'pc.db'}")
    Base.metadata.create_all(eng, tables=[Patient.__table__, Medication.__table__, CareTeam.__table__,
                                          PatientAccount.__table__])
    t0 = datetime(2024, 1, 1)
    with eng.begin() as conn:
        for i in range(N):
            pid = uuid.uuid5(uuid.NAMESPACE_URL, f"patient-{i}")   # SQLite keeps hex with letters as text
            conn.execute(Patient.__table__.insert(), [{"patient_id": pid, "first_name": f"F{i}", "last_name": f"L{i}",
                                                       "age": 50, "created_at": t0 + timedelta(days=i % 5)}])
            if i % 3 == 0:
                conn.execute(Medication.__table__.insert(), [{"medication_id": uuid.uuid4(), "patient_id": pid,
                                                              "medication_name": "Metformin", "active": True}])
    yield eng
    eng.dispose()


def _snapshot(eng):
    with eng.connect() as conn:
        team = sorted((str(p), u, r) for p, u, r in conn.execute(
            select(CareTeam.patient_id, CareTeam.staff_username, CareTeam.role)))
        accounts = sorted((u, str(p), e, v) for u, p, e, v in conn.execute(
            select(PatientAccount.username, PatientAccount.patient_id, PatientAccount.email,
                   PatientAccount.email_verified_at)))
        mrns = dict((str(p), m) for p, m in conn.execute(select(Patient.patient_id, Patient.mrn)))
        patients = sorted((str(p), f, last) for p, f, last in conn.execute(
            select(Patient.patient_id, Patient.first_name, Patient.last_name)))
    return team, accounts, mrns, patients


def test_every_patient_gets_one_of_each_role_and_runs_are_idempotent(engine):
    before_patients = _snapshot(engine)[3]
    first = act.main([], engine=engine)
    snap = _snapshot(engine)
    team, accounts, mrns, patients = snap
    assert patients == before_patients   # no patient row changed
    assert first["inserted"] == 4 * N and first["mrns_assigned"] == N
    for pid in mrns:
        roles = sorted(r for p, _, r in team if p == pid)
        assert roles == ["coordinator", "nurse", "pharmacist", "physician"]
    assert {u for _, u, r in team if r == "physician"} == {"physician", "dr.patel"}   # spread over both
    assert {u for _, u, r in team if r == "nurse"} == {"nurse", "rn.williams"}
    assert [a[0] for a in accounts] == ["patient1", "patient2", "patient3"]
    assert [a[2] for a in accounts] == ["patient1@example.test", "patient2@example.test", "patient3@example.test"]
    assert all(a[3] is None for a in accounts)   # not verified until an onboarding flow verifies it
    assert len({a[1] for a in accounts}) == 3
    second = act.main([], engine=engine)
    assert second["inserted"] == second["deleted"] == second["accounts_changed"] == second["mrns_assigned"] == 0
    assert _snapshot(engine) == snap


def test_dry_run_writes_nothing(engine):
    summary = act.main(["--dry-run"], engine=engine)
    assert summary["inserted"] == 4 * N
    with engine.connect() as conn:
        assert conn.execute(select(func.count()).select_from(CareTeam)).scalar() == 0


def test_hand_added_real_staff_rows_are_kept(engine):
    act.main([], engine=engine)
    pid = next(iter(_snapshot(engine)[2]))
    with engine.begin() as conn:
        conn.execute(CareTeam.__table__.insert(), [{"patient_id": uuid.UUID(pid), "staff_username": "dr.kim",
                                                    "role": "physician"}])
    assert act.main([], engine=engine)["deleted"] == 0
    assert ("dr.kim" in {u for _, u, _ in _snapshot(engine)[0]})


def test_mrns_are_unique_stable_and_ordered(engine):
    assign_mrn.main([], engine=engine)
    mrns = _snapshot(engine)[2]
    assert len(set(mrns.values())) == N and all(assign_mrn.is_mrn(m) for m in mrns.values())
    with engine.connect() as conn:
        rows = list(conn.execute(text("SELECT patient_id, created_at, mrn FROM patients")))
    ordered = sorted(rows, key=lambda r: (r[1], str(uuid.UUID(str(r[0])))))
    assert [r[2] for r in ordered] == [assign_mrn.format_mrn(i) for i in range(1, N + 1)]
    # a new patient is numbered after the highest MRN; existing MRNs never move
    with engine.begin() as conn:
        conn.execute(Patient.__table__.insert(), [{"patient_id": uuid.uuid4(), "first_name": "New",
                                                   "last_name": "One", "created_at": datetime(2020, 1, 1)}])
    assert assign_mrn.main([], engine=engine)["assigned"] == 1
    after = _snapshot(engine)[2]
    assert {p: m for p, m in after.items() if p in mrns} == mrns
    assert assign_mrn.format_mrn(N + 1) in after.values()


def test_mrn_column_is_added_to_an_existing_table(tmp_path):
    eng = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE patients (patient_id CHAR(32) PRIMARY KEY, first_name TEXT, created_at TEXT)"))
        conn.execute(text("INSERT INTO patients VALUES ('a000000000000000000000000000000a', 'A', '2024-01-01')"))
    assert assign_mrn.main([], engine=eng)["assigned"] == 1
    with eng.connect() as conn:
        assert conn.execute(text("SELECT mrn FROM patients")).scalar() == "PC-0000001"


def test_team_assignment_is_a_pure_function_of_the_patient():
    pid = str(uuid.UUID(int=12345))
    assert act.team_for(pid) == act.team_for(pid)
    assert [r for _, r in act.team_for(pid)] == list(act.DEMO_STAFF)


def test_demo_logins_never_take_a_patient_an_email_sign_up_holds():
    candidates = [str(uuid.UUID(int=i)) for i in range(1, 6)]
    first = act.pick_patient_accounts(candidates)
    held = first["patient1"]
    again = act.pick_patient_accounts(candidates, {"new.patient@example.org": held}, set(candidates))
    assert held not in again.values() and len(set(again.values())) == len(act.DEMO_PATIENT_LOGINS)
