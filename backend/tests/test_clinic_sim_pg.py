"""The simulated clinic on a real Postgres (app/sim/clinic.py): add-only with provenance, sign-up patients left
alone, the same day twice adds nothing, split runs write the same rows, and end to end: after a catch-up from the
data's end, the drift report moves, the AUC check has its labels, and a PSI drift starts a verified retrain
through the existing /ops path.

Each cohort is built the way the other Postgres tests build one (app.data.ingest_synthea.generate_fallback, with
the outcome rearrangement), with the generator's clock pinned so the data ends on a fixed past day. Every test
works on its own copy of that database (CREATE DATABASE ... TEMPLATE), dropped afterwards.
"""
import json
import uuid
from contextlib import contextmanager
from datetime import date, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from tests.conftest import PG_URL, auth_header, pg_urls

pytestmark = pytest.mark.postgres

EXISTING = {"adherence_events": "event_id", "encounters": "encounter_id", "vitals": "vital_id",
            "pharmacy_refills": "refill_id"}
NEW_TABLES = ("appointment_history", "wearable_daily", "sdoh_events")
UNTOUCHED = ("patients", "diagnoses", "medications", "lab_results", "trust_scores")


def _pinned(day: date):
    class Pinned(date):
        @classmethod
        def today(cls):
            return day
    return Pinned


def _admin():
    return create_engine(pg_urls(PG_URL).sync_url, poolclass=NullPool, isolation_level="AUTOCOMMIT")


@contextmanager
def _pointed_at(url: str):
    """app.data.database_pg's sync engine points at `url` (the generator, the simulator, training and drift use it)."""
    import app.data.database_pg as db

    with pytest.MonkeyPatch.context() as mp:
        engine = create_engine(pg_urls(url).sync_url, poolclass=NullPool)
        mp.setattr(db, "_sync_engine", engine)
        mp.setattr(db, "_sync_session_factory", None)
        try:
            yield engine
        finally:
            engine.dispose()


@contextmanager
def _cohort(n: int, data_end: date):
    """A template database: n generated patients whose data ends on data_end. Yields its name."""
    from app.data import ingest_synthea

    name = f"pc_sim_base_{uuid.uuid4().hex[:10]}"
    admin = _admin()
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        with _pointed_at(_url(name)), patch.object(ingest_synthea, "date", _pinned(data_end)):
            ingest_synthea.generate_fallback(n, rearrange=True)
        yield name
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def _url(name: str) -> str:
    return pg_urls(PG_URL).sync_url.set(database=name).render_as_string(hide_password=False)


@contextmanager
def _copy(template: str):
    name = f"pc_sim_{uuid.uuid4().hex[:10]}"
    admin = _admin()
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{name}" TEMPLATE "{template}"'))
    try:
        with _pointed_at(_url(name)) as engine:
            yield engine
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        admin.dispose()


def _digest(engine, table: str, where: str = "TRUE") -> tuple[int, str]:
    with engine.connect() as conn:
        return tuple(conn.execute(text(
            f"SELECT COUNT(*), COALESCE(md5(string_agg(row_to_json(t)::text, '|' ORDER BY row_to_json(t)::text)), '') "
            f"FROM {table} t WHERE {where}")).one())


def _in(col: str, ids) -> str:
    return f"{col} IN ({', '.join(repr(str(i)) for i in ids)})" if ids else "FALSE"


def _sim_ids(engine, table: str) -> set:
    from app.sim import provenance

    with engine.connect() as conn:
        return provenance.simulated_ids(conn, table)


def _simulated(engine) -> dict:
    """Every simulated row, per table (app.sim.provenance for the existing tables, the new tables whole)."""
    out = {t: _digest(engine, t, _in(col, _sim_ids(engine, t))) for t, col in EXISTING.items()}
    out.update({t: _digest(engine, t) for t in NEW_TABLES})
    return out


SMALL_END = date(2026, 6, 1)


@pytest.fixture(scope="module")
def small():
    with _cohort(80, SMALL_END) as name:
        yield name


def _signup_patient(engine) -> str:
    pid = str(uuid.uuid4())
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, age, source) "
                          "VALUES (CAST(:p AS uuid), 'Sign', 'Up', 40, 'signup')"), {"p": pid})
        conn.execute(text("INSERT INTO adherence_events (event_id, patient_id, medication_name, event_date, taken) "
                          "VALUES (gen_random_uuid(), CAST(:p AS uuid), 'metformin', :d, true)"),
                     {"p": pid, "d": SMALL_END - timedelta(days=3)})
    return pid


def test_add_only_with_provenance_and_sign_up_patients_left_alone(small):
    from app.sim import clinic

    with _copy(small) as engine:
        signup = _signup_patient(engine)
        before = {t: _digest(engine, t) for t in (*EXISTING, *UNTOUCHED)}
        summary = clinic.advance(engine, to=SMALL_END + timedelta(days=60))
        assert summary["origin"] <= str(SMALL_END + timedelta(days=1)) and summary["days_written"] >= 60
        sim = {t: _sim_ids(engine, t) for t in EXISTING}
        for table, col in EXISTING.items():
            # every row that was there is unchanged and still there; every added row is told apart as simulated
            assert _digest(engine, table, f"NOT ({_in(col, sim[table])})") == before[table], table
            with engine.connect() as conn:
                n_sim = len(sim[table])
                n_now = conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar()
            assert n_sim > 0 and n_now == before[table][0] + n_sim, table
        for table in UNTOUCHED:
            assert _digest(engine, table) == before[table], table
        with engine.connect() as conn:
            for table in NEW_TABLES:
                sources = conn.execute(text(f"SELECT DISTINCT source FROM {table}")).scalars().all()
                assert sources in (["simulated"], []), table
            assert conn.execute(text("SELECT COUNT(*) FROM appointment_history")).scalar() > 0
            assert conn.execute(text("SELECT COUNT(*) FROM wearable_daily")).scalar() > 0
            listed = sum(len(v) for v in sim.values())
            assert listed == sum(conn.execute(text(f"SELECT COUNT(*) FROM {t} WHERE {_in(c, sim[t])}")).scalar()
                                 for t, c in EXISTING.items())
            for table in (*EXISTING, *NEW_TABLES):
                assert conn.execute(text(f"SELECT COUNT(*) FROM {table} WHERE patient_id = CAST(:p AS uuid) "
                                         + (f"AND {_in(EXISTING[table], sim[table])}"
                                            if table in EXISTING else "")), {"p": signup}).scalar() == 0, table
            # an attended visit is an encounter of the same day and type; a missed one is not
            bad = conn.execute(text(
                "SELECT COUNT(*) FROM appointment_history a LEFT JOIN encounters e ON e.encounter_id = a.encounter_id "
                "WHERE (a.status = 'attended' AND (e.encounter_date IS DISTINCT FROM a.appointment_date "
                "OR e.encounter_type IS DISTINCT FROM a.visit_type)) "
                "OR (a.status = 'missed' AND a.encounter_id IS NOT NULL)")).scalar()
            assert bad == 0
            days = conn.execute(text("SELECT COUNT(*), MIN(day), MAX(day) FROM sim_days")).one()
            assert days[0] == summary["days_written"] and str(days[2]) == str(SMALL_END + timedelta(days=60))


def test_the_same_day_twice_adds_nothing(small):
    from app.sim import clinic

    with _copy(small) as engine:
        end = SMALL_END + timedelta(days=20)
        first = clinic.advance(engine, to=end)
        snapshot = {t: _digest(engine, t) for t in (*EXISTING, *NEW_TABLES, "sim_rows", "sim_days")}
        again = clinic.advance(engine, to=end)
        earlier = clinic.advance(engine, to=end - timedelta(days=5))
        assert first["days_written"] > 0 and again["days_written"] == 0 and earlier["days_written"] == 0
        assert {t: _digest(engine, t) for t in snapshot} == snapshot


def test_split_runs_write_the_same_rows_as_one_run(small):
    from app.sim import clinic

    end = SMALL_END + timedelta(days=45)

    def late_doses(engine):   # original reports dated after the start (the generator's last day, or the app)
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO adherence_events (event_id, patient_id, medication_name, event_date, taken) "
                "SELECT md5(patient_id::text || d::text)::uuid, patient_id, 'metformin', d, false FROM patients, "
                "generate_series(CAST(:a AS date), CAST(:b AS date), interval '1 day') AS d"),
                {"a": SMALL_END + timedelta(days=2), "b": SMALL_END + timedelta(days=20)})

    with _copy(small) as engine:
        late_doses(engine)
        clinic.advance(engine, to=end)
        one_run = _simulated(engine)
    with _copy(small) as engine:
        late_doses(engine)
        for stop in (SMALL_END + timedelta(days=7), SMALL_END + timedelta(days=8), SMALL_END + timedelta(days=30), end):
            clinic.advance(engine, to=stop)
        assert _simulated(engine) == one_run
    # sdoh_events may be empty this short (about 2 expected); the others are not
    assert all(one_run[t][0] > 0 for t in (*EXISTING, "appointment_history", "wearable_daily"))
    assert one_run["adherence_events"][0] > 1000


def _ledger_counts(engine, form: str | None = None) -> dict:
    from app.sim import provenance

    out = {t: 0 for t in EXISTING}
    with engine.connect() as conn:
        for config, counts in conn.execute(text("SELECT config, counts FROM sim_days")).all():
            if form is None or provenance.day_form(config) == form:
                counts = counts if isinstance(counts, dict) else json.loads(counts)
                for t in EXISTING:
                    out[t] += int(counts.get(t, 0))
    return out


def _foreign_rows_on_simulated_days(engine, first: date, last: date) -> dict:
    """App-recorded rows dated on simulated days, for simulated patients, with ids the simulator never makes (md5
    ids, a few of them version 8 by chance, so the UUID version alone would not tell them apart)."""
    import hashlib

    sql = {"adherence_events": "INSERT INTO adherence_events (event_id, patient_id, medication_name, event_date, taken) "
                               "VALUES (:i, CAST(:p AS uuid), 'metformin', :d, true)",
           "encounters": "INSERT INTO encounters (encounter_id, patient_id, encounter_date, encounter_type) "
                         "VALUES (:i, CAST(:p AS uuid), :d, 'office')",
           "vitals": "INSERT INTO vitals (vital_id, patient_id, vital_date) VALUES (:i, CAST(:p AS uuid), :d)",
           "pharmacy_refills": "INSERT INTO pharmacy_refills (refill_id, patient_id, medication_name, refill_date) "
                               "VALUES (:i, CAST(:p AS uuid), 'metformin', :d)"}
    out = {t: set() for t in sql}
    with engine.begin() as conn:
        pids = conn.execute(text("SELECT patient_id::text FROM patients WHERE source <> 'signup' "
                                 "ORDER BY patient_id LIMIT 3")).scalars().all()
        for table, stmt in sql.items():
            for p in pids:
                d = first
                while d <= last:
                    i = uuid.UUID(hashlib.md5(f"{table}{p}{d}".encode()).hexdigest())
                    conn.execute(text(stmt), {"i": i, "p": p, "d": d})
                    out[table].add(i)
                    d += timedelta(days=1)
    return out


def test_new_days_add_no_per_row_provenance_and_provenance_stays_exact(small):
    from app.sim import clinic, provenance

    end = SMALL_END + timedelta(days=30)
    with _copy(small) as engine:
        before = {t: _digest(engine, t) for t in EXISTING}
        summary = clinic.advance(engine, to=end)
        foreign = _foreign_rows_on_simulated_days(engine, SMALL_END + timedelta(days=1), end)
        with engine.connect() as conn:
            assert conn.execute(text("SELECT COUNT(*) FROM sim_rows")).scalar() == 0
            forms = {provenance.day_form(c) for c in conn.execute(text("SELECT config FROM sim_days")).scalars()}
        assert forms == {provenance.FORM_SEEDED}
        with engine.connect() as conn:
            schemes = {json.loads(c).get("id_scheme") if isinstance(c, str) else c.get("id_scheme")
                       for c in conn.execute(text("SELECT config FROM sim_days")).scalars()}
        assert schemes == {1}
        counts = _ledger_counts(engine)
        for table, col in EXISTING.items():
            sim = _sim_ids(engine, table)
            # exactly the rows the ledger says it wrote, none of the app's rows, and everything else unchanged
            assert len(sim) == counts[table] == summary["rows"][table] > 0, table
            assert not sim & foreign[table] and len(foreign[table]) == 3 * 30, table
            with engine.connect() as conn:
                assert _digest(engine, table, f"NOT ({_in(col, sim)}) AND NOT ({_in(col, foreign[table])})") \
                    == before[table], table
                some = sorted(sim)[:5]
                assert all(provenance.is_simulated(conn, table, i) for i in some), table
                assert not any(provenance.is_simulated(conn, table, i) for i in foreign[table]), table
                old = conn.execute(text(f"SELECT {col} FROM {table} LIMIT 5")).scalars().all()
                assert not any(provenance.is_simulated(conn, table, i) for i in old if i not in sim), table
                assert not provenance.is_simulated(conn, table, uuid.uuid4())


def test_old_form_days_are_still_read_and_new_days_use_the_compact_form(small, monkeypatch):
    from app.sim import clinic, provenance

    mid, end = SMALL_END + timedelta(days=15), SMALL_END + timedelta(days=30)
    with _copy(small) as engine:
        clinic.advance(engine, to=end)
        one_run = _simulated(engine)
    with _copy(small) as engine:
        with monkeypatch.context() as mp:     # days written before the compact form: one sim_rows row per row
            mp.setattr(clinic, "PROVENANCE_FORM", provenance.FORM_ROWS)
            clinic.advance(engine, to=mid)
        with engine.connect() as conn:
            listed = conn.execute(text("SELECT COUNT(*), MAX(sim_day) FROM sim_rows")).one()
        clinic.advance(engine, to=end)
        with engine.connect() as conn:
            assert conn.execute(text("SELECT COUNT(*), MAX(sim_day) FROM sim_rows")).one() == listed
            assert listed[0] == sum(_ledger_counts(engine, provenance.FORM_ROWS).values()) > 0
            assert str(listed[1]) == str(mid)
            forms = dict(conn.execute(text("SELECT day, config FROM sim_days")).all())
            assert {d for d, c in forms.items() if provenance.day_form(c) == provenance.FORM_ROWS} \
                == {d for d in forms if d <= mid}
            assert all(provenance.day_form(c) == provenance.FORM_SEEDED for d, c in forms.items() if d > mid)
            n_old = sum(1 for d in forms if d <= mid)
            old_id = conn.execute(text("SELECT row_id FROM sim_rows LIMIT 1")).scalar()
            old_table = conn.execute(text("SELECT table_name FROM sim_rows LIMIT 1")).scalar()
            assert provenance.is_simulated(conn, old_table, old_id)
            status = clinic.status(engine)
        assert status["provenance"] == {provenance.FORM_ROWS: n_old, provenance.FORM_SEEDED: 15} and n_old >= 15
        # the same rows, told apart as simulated, as one run written in the compact form only
        assert _simulated(engine) == one_run


def test_provenance_written_per_simulated_day_does_not_grow_with_the_rows(small):
    """Rows written to provenance per day: the ledger row only, whatever the cohort writes that day."""
    from app.sim import clinic

    with _copy(small) as engine:
        def written():
            with engine.connect() as conn:
                return (conn.execute(text("SELECT COUNT(*) FROM sim_rows")).scalar()
                        + conn.execute(text("SELECT COUNT(*) FROM sim_days")).scalar())
        clinic.advance(engine, to=SMALL_END + timedelta(days=10))
        after_ten = written()
        summary = clinic.advance(engine, to=SMALL_END + timedelta(days=20))
        assert sum(summary["rows"].get(t, 0) for t in EXISTING) > 20 * len(EXISTING)
        assert (written() - after_ten) / summary["days_written"] <= len(EXISTING)
        assert written() - after_ten == summary["days_written"]


def test_a_seeded_day_with_an_unknown_id_scheme_is_refused(small):
    from app.sim import provenance
    from app.sim.models import ensure_schema

    with _copy(small) as engine:
        ensure_schema(engine)
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO sim_days (day, origin, seed, config, counts) VALUES (:d, :d, 1, "
                              "CAST(:c AS json), CAST('{}' AS json))"),
                         {"d": SMALL_END + timedelta(days=1),
                          "c": json.dumps({"provenance": provenance.FORM_SEEDED, "id_scheme": 2})})
        with engine.connect() as conn:
            with pytest.raises(ValueError, match="id_scheme 2"):
                provenance.simulated_ids(conn, "encounters")
            with pytest.raises(ValueError, match="not one of"):
                provenance.simulated_ids(conn, "patients")


def test_refuses_the_future_and_another_seed(small):
    from app.sim import clinic

    with _copy(small) as engine:
        for day in (date.today() + timedelta(days=1), date.today()):    # a day is simulated only once it is over
            with pytest.raises(SystemExit, match="only days before today"):
                clinic.advance(engine, to=day)
        clinic.advance(engine, to=SMALL_END + timedelta(days=3))
        with pytest.raises(SystemExit, match="seed"):
            clinic.advance(engine, to=SMALL_END + timedelta(days=5), seed=clinic.DEFAULT_SEED + 1)
        dry = clinic.advance(engine, to=SMALL_END + timedelta(days=5), dry_run=True)
        assert dry["days_written"] == 2 and dry["rows"]["adherence_events"] > 0
        with engine.connect() as conn:   # a dry run writes nothing
            assert str(conn.execute(text("SELECT MAX(day) FROM sim_days")).scalar()) == str(SMALL_END + timedelta(days=3))


def test_a_late_app_recorded_visit_does_not_move_the_start(small):
    from app.sim import clinic

    with _copy(small) as engine:
        with engine.begin() as conn:   # a visit recorded through the app, dated weeks after the ingested data
            conn.execute(text("INSERT INTO encounters (encounter_id, patient_id, encounter_date, encounter_type) "
                              "SELECT gen_random_uuid(), patient_id, :d, 'office_visit' FROM patients LIMIT 1"),
                         {"d": SMALL_END + timedelta(days=40)})
        with pytest.raises(SystemExit, match="--origin"):
            clinic.advance(engine, to=SMALL_END + timedelta(days=45), dry_run=True)
        with pytest.raises(SystemExit, match="--origin"):
            clinic.advance(engine, to=SMALL_END + timedelta(days=45))
        with engine.connect() as conn:
            assert conn.execute(text("SELECT COUNT(*) FROM sim_days")).scalar() == 0
        out = clinic.advance(engine, to=SMALL_END + timedelta(days=45), origin=SMALL_END + timedelta(days=1))
        assert out["origin"] == str(SMALL_END + timedelta(days=1)) and out["days_written"] == 45
        with pytest.raises(SystemExit, match="ledger starts"):
            clinic.advance(engine, to=SMALL_END + timedelta(days=46), origin=SMALL_END + timedelta(days=5))


def test_a_staff_created_patient_is_not_simulated(small):
    from app.sim import clinic

    with _copy(small) as engine:
        pid = str(uuid.uuid4())
        with engine.begin() as conn:   # as POST /patients leaves it: source default, the create_patient audit row,
            conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, age) "   # plus a dose report
                              "VALUES (CAST(:p AS uuid), 'Staff', 'Made', 50)"), {"p": pid})  # back-dated
            conn.execute(text("INSERT INTO adherence_events (event_id, patient_id, medication_name, event_date, taken) "
                              "VALUES (gen_random_uuid(), CAST(:p AS uuid), 'metformin', :d, true)"),
                         {"p": pid, "d": SMALL_END - timedelta(days=10)})
            conn.execute(text("INSERT INTO audit_log (username, role, action, resource, patient_id_accessed) "
                              "VALUES ('dr.patel', 'physician', 'create_patient', :p, :p)"), {"p": pid})
        clinic.advance(engine, to=SMALL_END + timedelta(days=20))
        with engine.connect() as conn:
            for table in ("adherence_events", "wearable_daily", "appointment_history"):
                assert conn.execute(text(f"SELECT COUNT(*) FROM {table} WHERE patient_id = CAST(:p AS uuid)"
                                         + (" AND event_date >= :d" if table == "adherence_events" else "")),
                                    {"p": pid, "d": SMALL_END}).scalar() == 0, table


def test_drift_scale_zero_adds_no_sdoh_shift(small):
    from app.sim import clinic

    with _copy(small) as engine:
        out = clinic.advance(engine, to=SMALL_END + timedelta(days=60), drift_scale=0)
        assert out["rows"]["sdoh_events"] == 0 and out["drift"]["scale"] == 0
        clinic.advance(engine, to=SMALL_END + timedelta(days=61))       # the cron run keeps the ledger's setting
        with engine.connect() as conn:
            cfg = conn.execute(text("SELECT config FROM sim_days ORDER BY day DESC LIMIT 1")).scalar()
        assert (cfg if isinstance(cfg, dict) else json.loads(cfg))["drift"]["scale"] == 0


# ━━━ End to end: the production calendar (data end 2026-08-21, catch-up through 2026-12-01) ━━━

E2E_END, E2E_TO = date(2026, 8, 21), date(2026, 12, 1)


@pytest.fixture(scope="module")
def clinic_db(tmp_path_factory):
    """1,500 generated patients whose data ends 2026-08-21, a model trained on them the way production's was
    (as_of = the data end, drift reference = load_live), and the template name."""
    from app.ml import artifacts, drift
    from app.ml import train as tr

    model_dir = tmp_path_factory.mktemp("models")
    with _cohort(1500, E2E_END) as name:
        with _pointed_at(_url(name)) as engine:
            df, info = tr.load_postgres(engine)
            metrics = tr.run(df, info, model_dir, version="sim-e2e-v1", reference=drift.load_live(engine))
        assert metrics["data"]["as_of"] == str(E2E_END)
        yield name, artifacts.load_bundle(model_dir), metrics


def _report_after_catchup(clinic_db, drift_scale):
    from app.ml import drift
    from app.sim import clinic

    name, (bundle, _, _), metrics = clinic_db
    with _copy(name) as engine:
        summary = clinic.advance(engine, to=E2E_TO, drift_scale=drift_scale)
        models = {t: e["model"] for t, e in bundle["models"].items()}
        live = drift.load_live(engine)
        X = live[bundle["feature_cols"]]
        report = drift.drift_report(metrics["drift_baseline"], X, drift.score_population(models, X))
        labelled, latest = drift.load_labelled(E2E_END, engine)
        closed = {t: drift.label_window_closed(t, E2E_END, latest) for t in models}
        auc = drift.auc_check({t: metrics["targets"][t]["test"]["roc_auc"] for t in models},
                              {t: labelled[t].to_numpy() for t in models},
                              {t: m.predict_proba(labelled[bundle["feature_cols"]])[:, 1] for t, m in models.items()},
                              closed)
    return summary, report, auc, latest


def test_catchup_moves_the_drift_check_and_closes_the_label_windows(clinic_db):
    summary, report, auc, latest = _report_after_catchup(clinic_db, drift_scale=None)
    assert summary["first_day"] == str(E2E_END + timedelta(days=1)) and str(latest) == str(E2E_TO)
    f = report["features"]
    # the dose features see the seasonal dip, the decline and the SDOH shift
    assert f["adherence_rate_90d"]["psi"] > 0 and f["adherence_trend"]["psi"] > 0
    assert f["adherence_trend"]["ks"]["statistic"] > 0
    assert set(report["ks"]["flagged"]) & {"adherence_rate_90d", "adherence_trend", "avg_response_latency"}
    # columns the simulator never writes stay where they were
    for col in ("age", "bmi", "n_diagnoses", "n_active_meds"):
        assert f[col]["psi"] < 0.01, (col, f[col])
    for target, v in auc.items():
        assert v["status"] in ("ok", "drop"), (target, v)
        assert v["n_labelled"] >= 200 and v["n_positive"] >= 50 and v["n_negative"] >= 50, (target, v)
        lo, hi = v["live_minus_test_95ci"]
        assert lo <= v["live_auc"] - v["test_auc"] <= hi


def test_without_drift_the_check_stays_quiet(clinic_db):
    _, report, auc, _ = _report_after_catchup(clinic_db, drift_scale=0)
    assert report["status"] == "ok" and not report["ks"]["flagged"], report["top"]
    assert all(v["n_labelled"] >= 200 for v in auc.values())


def _ops_cron(client, token, monkeypatch):
    """infra/railway/ops-cron/ops.py (the production monitor job) with its HTTP calls sent to the test client."""
    import importlib.util
    import time
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "infra" / "railway" / "ops-cron" / "ops.py"
    spec = importlib.util.spec_from_file_location("ops_cron_sim", path)
    ops = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ops)

    def call(method, path, timeout=300, retries=3):
        r = client.request(method, path, headers=auth_header(token))
        return r.status_code, r.json()

    monkeypatch.setattr(ops, "call", call)
    real_sleep = time.sleep   # ops.time is the time module itself
    monkeypatch.setattr(ops.time, "sleep", lambda s: real_sleep(3))
    return ops


def test_psi_drift_starts_a_verified_retrain_the_way_the_monitor_does(clinic_db, client, tmp_path, monkeypatch):
    """After the catch-up with the default drift: GET /ops/drift reports `drift`; the monitor workflow's own summary
    script turns that into status=drift (the condition of its retrain job), and the Railway monitor job
    (ops-cron/ops.py, OPS_JOB=monitor) starts POST /ops/retrain?trigger=drift and waits for it. The retrain trains on
    the simulated data and swaps in a verified model."""
    import app.main as m
    from app.sim import clinic
    from tests.test_monitor_workflow import _outputs

    name, (bundle, loaded, manifest), _ = clinic_db
    token = "test-ops-token"
    model_dir = tmp_path / "models"
    model_dir.mkdir()
    # apply_bundle sets every served global; all of them go back afterwards, or later tests see this model
    saved = (dict(m.MODELS), list(m.FEATURE_COLS), dict(m.MODEL_INFO), dict(m.METRICS), dict(m.DRIFT_BASELINE),
             m.KNN_INDEX)
    with _copy(name) as engine:
        clinic.advance(engine, to=E2E_TO)
        m.apply_bundle(bundle, loaded, manifest)
        try:
            with (patch.object(m.settings, "ops_token", token), patch.object(m.settings, "model_dir", str(model_dir)),
                  patch.object(m.settings, "model_version", ""), patch.object(m, "RETRAINER", None),
                  patch.object(m, "log_audit", new_callable=AsyncMock)):
                r = client.get("/ops/drift", headers=auth_header(token))
                assert r.status_code == 200, r.text
                report = r.json()
                assert report["status"] == "drift" and "psi" in report["flags"], report.get("top")
                assert report["simulation"]["active"] and report["simulation"]["last_day"] == str(E2E_TO)
                out = _outputs(tmp_path, report)
                assert out["status"] == "drift" and out["alert"] == "true"     # monitor.yml: the retrain job runs
                _ops_cron(client, token, monkeypatch).monitor()               # raises unless verified
                status = m.get_retrainer().status()
            assert status["trigger"] == "drift" and status["state"] == "succeeded", status
            assert status["verified"] is True and status["previous_version"] == "sim-e2e-v1", status
            if "promotion gate" in (status.get("note") or ""):
                # a promotion gate (PC-F6, live/override-labels) may keep the current model; it must say why
                assert status["swapped"] is False and m.MODEL_INFO["version"] == "sim-e2e-v1", status
            else:
                assert status["swapped"] is True and m.MODEL_INFO["version"] == status["new_version"], status
                assert m.MODEL_INFO["as_of"] == str(E2E_TO)    # the new model learned from the simulated days
        finally:
            for live, before in ((m.MODELS, saved[0]), (m.MODEL_INFO, saved[2]), (m.METRICS, saved[3]),
                                 (m.DRIFT_BASELINE, saved[4])):
                live.clear()
                live.update(before)
            m.FEATURE_COLS[:] = saved[1]
            m.KNN_INDEX = saved[5]


def test_init_db_creates_the_simulator_tables_and_status_reads_them(pg_db):
    from app.sim import clinic

    pg_db.init_db()   # twice in a row, as at every restart
    with pg_db.sync.connect() as conn:
        found = conn.execute(text("SELECT table_name FROM information_schema.tables WHERE table_name IN "
                                  "('sim_days', 'sim_rows', 'appointment_history', 'wearable_daily', 'sdoh_events')"
                                  )).scalars().all()
    assert sorted(found) == ["appointment_history", "sdoh_events", "sim_days", "sim_rows", "wearable_daily"]
    assert clinic.status(pg_db.sync) == {"active": False, "days": 0}
