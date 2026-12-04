"""NFR-4.5.1: the FHIR read queries (app/data/fhir_store.py) on a real Postgres with the startup schema, and the
mapped resources. Skipped unless PC_TEST_DATABASE_URL is set (see tests/conftest.py)."""
import uuid
from datetime import date, timedelta

import pytest
from sqlalchemy import text

from app.data import fhir_store
from app.services import fhir_resources as fr

pytestmark = pytest.mark.postgres


def _seed(conn, source="synthetic") -> str:
    pid = uuid.uuid4()
    conn.execute(text("INSERT INTO patients (patient_id, mrn, first_name, last_name, gender, date_of_birth, phone, "
                      "source) VALUES (:p, :m, 'Ana', 'Diaz', 'F', '1955-06-01', '555-0100', :s)"),
                 {"p": pid, "m": f"PC-{uuid.uuid4().int % 10**7:07d}", "s": source})
    conn.execute(text("INSERT INTO diagnoses (diagnosis_id, patient_id, condition, icd10_code, severity, status, "
                      "onset_date) VALUES (:d, :p, 'hypertension', 'I10', 'mild', 'active', '2018-01-02')"),
                 {"d": uuid.uuid4(), "p": pid})
    conn.execute(text("INSERT INTO medications (medication_id, patient_id, medication_name, rxnorm_code, dosage, "
                      "frequency, active) VALUES (:m, :p, 'Lisinopril', '314076', '10 mg', 'daily', true)"),
                 {"m": uuid.uuid4(), "p": pid})
    for i in range(3):
        conn.execute(text("INSERT INTO lab_results (lab_id, patient_id, test_name, value, unit, lab_date) "
                          "VALUES (:l, :p, 'LDL', :v, 'mg/dL', :d)"),
                     {"l": uuid.uuid4(), "p": pid, "v": 100 + i, "d": date(2026, 1, 1) + timedelta(days=i)})
        conn.execute(text("INSERT INTO vitals (vital_id, patient_id, vital_date, systolic_bp, diastolic_bp, "
                          "heart_rate) VALUES (:v, :p, :d, 130, 80, 70)"),
                     {"v": uuid.uuid4(), "p": pid, "d": date(2026, 1, 1) + timedelta(days=i)})
    return str(pid)


def test_queries_read_each_table_for_one_patient(pg_db):
    with pg_db.sync.begin() as conn:
        pid = _seed(conn)
        other = _seed(conn, source="signup")
    row = pg_db.run(fhir_store.patient(pid))
    assert (row["first_name"], row["gender"], row["date_of_birth"], row["source"]) == ("Ana", "F", "1955-06-01",
                                                                                       "synthetic")
    assert pg_db.run(fhir_store.patient(str(uuid.uuid4()))) is None
    assert pg_db.run(fhir_store.patient(other))["source"] == "signup"

    [c] = pg_db.run(fhir_store.conditions(pid))
    assert (c["icd10_code"], c["status"], c["onset_date"]) == ("I10", "active", "2018-01-02")
    [m] = pg_db.run(fhir_store.medications(pid))
    assert (m["medication_name"], m["rxnorm_code"], m["active"]) == ("Lisinopril", "314076", True)
    labs = pg_db.run(fhir_store.labs(pid, limit=2))
    assert [lab["date"] for lab in labs] == ["2026-01-03", "2026-01-02"]   # newest first, cut at the limit
    assert all(lab["loinc_code"] is None for lab in labs)
    vitals = pg_db.run(fhir_store.vitals(pid))
    assert len(vitals) == 3 and vitals[0]["date"] == "2026-01-03"

    # the rows map to resources with the expected codes
    subject = f"Patient/{pid}"
    assert fr.condition(c, subject, "signup")["code"]["coding"][0]["code"] == "I10"
    assert fr.condition(c, subject, row["source"])["code"] == {"text": "hypertension"}   # synthetic: text only
    obs = fr.vital_observations(vitals[0], subject, row["source"])
    assert [o["code"]["coding"][0]["code"] for o in obs] == ["85354-9", "8867-4"]
    assert fr.HTEST_TAG in obs[0]["meta"]["tag"]
