"""FR-3.1.4 candidate input: missed appointments in the 90 days before the index date, from appointment_history
(app.ml.train.appointment_features / load_appointments). The leakage check rebuilds it after adding rows on and after
the index date; a deliberately leaky builder proves the check can fail. Not in FEATURE_COLS."""
import uuid
from datetime import date, timedelta

import pandas as pd
import pytest
from sqlalchemy import text

from app.ml import train as tr

IDX = date(2026, 9, 1)
PATIENTS = ["p1", "p2", "p3"]
COLS = ["patient_id", "appointment_date", "status"]


def _d(days: int) -> str:
    return str(IDX + timedelta(days=days))


def _appointments() -> pd.DataFrame:
    return pd.DataFrame([
        ("p1", _d(-1), "missed"), ("p1", _d(-45), "missed"), ("p1", _d(-90), "missed"),   # 90 days back is in
        ("p1", _d(-91), "missed"),                                                          # 91 days back is out
        ("p1", _d(-20), "attended"),
        ("p2", _d(-10), "attended"), ("p2", _d(-60), "missed"),
    ], columns=COLS)


def _with_future(a: pd.DataFrame) -> pd.DataFrame:
    """Rows on and after the index date only: the label windows and beyond."""
    later = pd.DataFrame([(p, _d(k), s) for p in PATIENTS for k in (0, 1, 6, 13, 29, 89, 400)
                          for s in ("missed", "attended")], columns=COLS)
    return pd.concat([a, later], ignore_index=True)


def assert_uses_only_pre_index(builder):
    before = builder(PATIENTS, _appointments(), IDX)
    after = builder(PATIENTS, _with_future(_appointments()), IDX)
    pd.testing.assert_frame_equal(before, after, obj="features after adding rows on or after the index date")


def _leaky_builder(patient_ids, appointments, index_date):
    """Counts missed visits through index + 30 days, i.e. inside the label window."""
    out = tr.appointment_features(patient_ids, appointments, index_date)
    a = appointments.assign(appointment_date=pd.to_datetime(appointments["appointment_date"]))
    a = a[(a["status"] == "missed") & (a["appointment_date"] < pd.Timestamp(index_date) + pd.Timedelta(days=30))]
    out["missed_appts_90d"] = a.groupby("patient_id").size().reindex(out.index, fill_value=0).astype(int)
    return out


class TestMissedAppointments:
    def test_counts_missed_visits_in_the_90_days_before_the_index_date(self):
        f = tr.appointment_features(PATIENTS, _appointments(), IDX)
        assert f["missed_appts_90d"].to_dict() == {"p1": 3, "p2": 1, "p3": 0}

    def test_rows_on_or_after_the_index_date_do_not_change_it(self):
        assert_uses_only_pre_index(tr.appointment_features)

    def test_a_feature_computed_after_the_index_date_fails_the_leakage_check(self):
        with pytest.raises(AssertionError):
            assert_uses_only_pre_index(_leaky_builder)

    def test_no_rows_means_zero_for_everyone(self):
        f = tr.appointment_features(PATIENTS, pd.DataFrame(columns=COLS), IDX)
        assert f["missed_appts_90d"].tolist() == [0, 0, 0]

    def test_the_live_feature_set_is_unchanged(self):
        assert not set(tr.APPOINTMENT_FEATURE_COLS) & set(tr.FEATURE_COLS)
        assert not set(tr.APPOINTMENT_FEATURE_COLS) & tr.LEAKY_FEATURES
        assert len(tr.FEATURE_COLS) == 17


def _db_patient(conn) -> str:
    pid = str(uuid.uuid4())
    conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, mrn) VALUES (:p, 'F', 'L', :m)"),
                 {"p": pid, "m": pid[:8]})
    return pid


@pytest.mark.postgres
def test_load_appointments_reads_only_rows_before_the_index_date(pg_db):
    with pg_db.sync.begin() as conn:
        pid = _db_patient(conn)
        for days, status in ((-3, "missed"), (-80, "missed"), (-120, "missed"), (-5, "attended"), (0, "missed"),
                             (10, "missed")):
            conn.execute(text("INSERT INTO appointment_history (appointment_id, patient_id, appointment_date, "
                              "visit_type, status) VALUES (gen_random_uuid(), :p, :d, 'office', :s)"),
                         {"p": pid, "d": IDX + timedelta(days), "s": status})
    f = tr.load_appointments([pid, "00000000-0000-0000-0000-000000000000"], IDX, engine=pg_db.sync)
    assert f["missed_appts_90d"].tolist() == [2, 0]


@pytest.mark.postgres
def test_without_the_simulated_clinic_every_patient_gets_zero(pg_db):
    with pg_db.sync.begin() as conn:
        pid = _db_patient(conn)
        conn.execute(text("DROP TABLE appointment_history"))
    assert tr.load_appointments([pid], IDX, engine=pg_db.sync)["missed_appts_90d"].tolist() == [0]
