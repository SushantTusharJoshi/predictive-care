"""Async PostgreSQL database layer with SQLAlchemy — v3.1.
Fixed: String import order, added pharmacy_refills queries, trust score queries.
"""
import logging
import re
import uuid as uuid_mod
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import String as SAString
from sqlalchemy import and_, asc, create_engine, desc, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.data.models_pg import (
    AdherenceEvent,
    AuditLog,
    Base,
    CareTeam,
    Diagnosis,
    Encounter,
    HitlAction,
    LabResult,
    Medication,
    Patient,
    PatientAccount,
    PharmacyRefill,
    SchedulingRecommendation,
    TrustScore,
    Vital,
)
from app.services.email_sender import email_ref

logger = logging.getLogger(__name__)

# --- Engine setup ---
_async_engine = None
_async_session_factory = None
_sync_engine = None
_sync_session_factory = None
# Set by check_connection_budget() at startup when it had to cap an overflow; None = the configured values
_pool_plan = None


@dataclass(frozen=True)
class PoolPlan:
    """The most connections each engine may open: pool_size kept open, plus max_overflow opened under load."""
    async_size: int
    async_overflow: int
    sync_size: int
    sync_overflow: int
    reserve: int

    @property
    def pools(self) -> int:
        return self.async_size + self.async_overflow + self.sync_size + self.sync_overflow

    @property
    def needed(self) -> int:
        return self.pools + self.reserve

    def describe(self) -> str:
        return (f"async {self.async_size} + {self.async_overflow}, sync {self.sync_size} + {self.sync_overflow}, "
                f"reserve {self.reserve}")


def configured_pools(settings=None) -> PoolPlan:
    s = settings or get_settings()
    return PoolPlan(s.db_pool_size, s.db_max_overflow, s.db_sync_pool_size, s.db_sync_max_overflow,
                    s.db_connection_reserve)


def fit_pools(plan: PoolPlan, max_connections: int) -> tuple[PoolPlan, str | None]:
    """Cap the two overflows so both pools plus the reserve fit in max_connections. Returns (plan, warning).

    Pool sizes are never changed. The room left for overflow is shared in proportion to the configured
    overflows (the sync share rounded down, the request engine gets the rest). If the pool sizes alone do not
    fit, both overflows go to 0 and the warning says to lower DB_POOL_SIZE.
    """
    if plan.needed <= max_connections:
        return plan, None
    room = max_connections - plan.reserve - plan.async_size - plan.sync_size
    overflow = plan.async_overflow + plan.sync_overflow
    if room <= 0:
        sync_o = async_o = 0
    else:
        sync_o = plan.sync_overflow * room // overflow
        async_o = room - sync_o
    capped = PoolPlan(plan.async_size, async_o, plan.sync_size, sync_o, plan.reserve)
    msg = (f"Database pools could open {plan.pools} connections ({plan.describe()}), {plan.needed} with the "
           f"reserve, but Postgres max_connections is {max_connections}. Overflow capped: async "
           f"{plan.async_overflow} -> {async_o}, sync {plan.sync_overflow} -> {sync_o}.")
    if room < 0:
        msg += (f" The pool sizes alone need {plan.async_size + plan.sync_size + plan.reserve}: lower DB_POOL_SIZE "
                f"or DB_SYNC_POOL_SIZE, or raise max_connections.")
    else:
        msg += " Lower DB_POOL_SIZE / DB_MAX_OVERFLOW or raise max_connections to remove this cap."
    return capped, msg


def pool_plan() -> PoolPlan:
    return _pool_plan or configured_pools()


async def check_connection_budget() -> PoolPlan:
    """Startup check (first step of init_db): read SHOW max_connections and cap the overflows if needed.

    One short-lived connection, outside the pools. Engines built afterwards use the result; an engine that
    already exists keeps its pool. If the value cannot be read, the configured pools are used as they are.
    """
    global _pool_plan
    plan = configured_pools()
    url = _async_engine.url if _async_engine is not None else get_settings().database_url
    probe = create_async_engine(url, poolclass=NullPool)
    try:
        async with probe.connect() as conn:
            max_connections = int((await conn.execute(text("SHOW max_connections"))).scalar())
    except Exception as exc:
        logger.warning("Could not read max_connections (%s); database pools as configured: %s",
                       type(exc).__name__, plan.describe())
        return plan
    finally:
        await probe.dispose()
    fitted, warning = fit_pools(plan, max_connections)
    if warning:
        logger.warning(warning)
    else:
        logger.info("Database pools: up to %s connections plus a reserve of %s, within max_connections %s (%s)",
                    plan.pools, plan.reserve, max_connections, plan.describe())
    _pool_plan = fitted if fitted != plan else None
    return fitted


def get_async_engine():
    global _async_engine
    if _async_engine is None:
        settings = get_settings()
        plan = pool_plan()
        _async_engine = create_async_engine(
            settings.database_url,
            pool_size=plan.async_size,
            max_overflow=plan.async_overflow,
            pool_pre_ping=True,
            echo=(settings.log_level == "debug"),
        )
    return _async_engine


def get_async_session_factory():
    global _async_session_factory
    if _async_session_factory is None:
        _async_session_factory = async_sessionmaker(
            get_async_engine(), class_=AsyncSession, expire_on_commit=False
        )
    return _async_session_factory


def sync_url(url: str) -> str:
    """Pin the sync driver to psycopg (v3), whatever scheme the host gives us.

    Railway and Heroku hand out postgres:// URLs, and SQLAlchemy's default driver for a
    bare postgresql:// changed between 2.0 (psycopg2) and 2.1 (psycopg). Naming the
    driver keeps training and ingest working in the Docker image either way.
    """
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def get_sync_engine():
    global _sync_engine
    if _sync_engine is None:
        settings = get_settings()
        plan = pool_plan()
        _sync_engine = create_engine(
            sync_url(settings.database_url_sync),
            pool_size=plan.sync_size,
            max_overflow=plan.sync_overflow,
            pool_pre_ping=True,
        )
    return _sync_engine


def get_sync_session_factory():
    global _sync_session_factory
    if _sync_session_factory is None:
        _sync_session_factory = sessionmaker(bind=get_sync_engine())
    return _sync_session_factory


@asynccontextmanager
async def get_session():
    factory = get_async_session_factory()
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


# PC-F5: columns added to scheduling_recommendations after it first shipped (idempotent on Postgres)
SCHEDULING_COLUMN_DDL = (
    "ALTER TABLE scheduling_recommendations ADD COLUMN IF NOT EXISTS reason_category VARCHAR(30)",
    # FR-3.3.2: nullable, so rows made before it keep null (no specialty)
    "ALTER TABLE scheduling_recommendations ADD COLUMN IF NOT EXISTS recommended_specialty VARCHAR(40)",)
# FR-3.4.3: the model version behind a rating; nullable, so older rows keep null ("unknown" in the report)
HITL_COLUMN_DDL = ("ALTER TABLE hitl_actions ADD COLUMN IF NOT EXISTS model_version VARCHAR(64)",)

# Sign-up and invited staff usernames are email addresses (up to 254), so every column that stores one is
# VARCHAR(254); tables created before that had VARCHAR(100). Only a narrower column is altered, so a restart
# takes no lock on these tables, and widening a VARCHAR rewrites no rows.
ACCOUNT_NAME_COLUMNS = (("patient_accounts", "username"), ("care_team", "staff_username"),
                        ("scheduling_recommendations", "actioned_by"), ("hitl_actions", "clinician_username"),
                        ("audit_log", "username"), ("approval_flags", "flagged_by"),
                        ("refill_flags", "flagged_by"), ("scheduled_visits", "scheduled_by"))
ACCOUNT_NAME_LEN = 254


def widen_account_names(conn) -> list[str]:
    """Sync connection (run_sync). Returns the "table.column" names it widened."""
    narrow = conn.execute(text(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND character_maximum_length < :n "
        "AND (table_name || '.' || column_name) = ANY(:cols)"),
        {"n": ACCOUNT_NAME_LEN, "cols": [f"{t}.{c}" for t, c in ACCOUNT_NAME_COLUMNS]}).all()
    for table, column in narrow:
        conn.execute(text(f"ALTER TABLE {table} ALTER COLUMN {column} TYPE VARCHAR({ACCOUNT_NAME_LEN})"))
    return [f"{t}.{c}" for t, c in narrow]


def add_audit_aggregate_columns(conn) -> list[str]:
    """Sync connection (run_sync). audit_log.event_count, audit_log.aggregate_key and its partial unique index on
    a table created before them. Each is added only when missing, so a restart takes no lock on audit_log.
    Adding a column with a constant default rewrites no rows; the index holds aggregated rows only."""
    have = set(conn.execute(text(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = 'audit_log'")).scalars())
    added = []
    if "event_count" not in have:
        conn.execute(text("ALTER TABLE audit_log ADD COLUMN event_count INTEGER NOT NULL DEFAULT 1"))
        added.append("event_count")
    if "aggregate_key" not in have:
        conn.execute(text("ALTER TABLE audit_log ADD COLUMN aggregate_key VARCHAR(64)"))
        added.append("aggregate_key")
    has_index = conn.execute(text(
        "SELECT 1 FROM pg_indexes WHERE schemaname = current_schema() AND indexname = 'ux_audit_aggregate_key'"
    )).first()
    if not has_index:
        conn.execute(text("CREATE UNIQUE INDEX ux_audit_aggregate_key ON audit_log (aggregate_key) "
                          "WHERE aggregate_key IS NOT NULL"))
        added.append("ux_audit_aggregate_key")
    return added


def add_adherence_reason_column(conn) -> list[str]:
    """Sync connection (run_sync). adherence_events.reason_if_no (FR-3.2.2) on a table created before it. Added only
    when missing, so a restart takes no lock on adherence_events; a nullable column with no default rewrites no rows."""
    have = conn.execute(text(
        "SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() "
        "AND table_name = 'adherence_events' AND column_name = 'reason_if_no'")).first()
    if have:
        return []
    conn.execute(text("ALTER TABLE adherence_events ADD COLUMN reason_if_no TEXT"))
    return ["reason_if_no"]


async def init_db():
    await check_connection_budget()  # before the engines exist, so a cap applies to them
    engine = get_async_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # Email sign-up: password_hash and the patient_id unique index on an older patient_accounts table
        from app.data.patient_accounts import ensure_schema
        await conn.run_sync(ensure_schema)
        # create_all adds no columns to an existing table: the approval columns are added here
        for stmt in SCHEDULING_COLUMN_DDL + HITL_COLUMN_DDL:
            await conn.execute(text(stmt))
        await conn.run_sync(widen_account_names)
        await conn.run_sync(add_audit_aggregate_columns)
        await conn.run_sync(add_adherence_reason_column)
    # PC-R1: number any patient without an MRN (a no-op once every patient has one)
    from app.data.assign_mrn import assign_mrns
    async with engine.begin() as conn:
        summary = await conn.run_sync(assign_mrns)
    logger.info("Database tables initialized; MRNs assigned to %s patients", summary["assigned"])


async def close_db():
    global _async_engine
    if _async_engine:
        await _async_engine.dispose()
        _async_engine = None


# --- Query functions ---

# PC-N4: only these columns can be sorted on; anything else is rejected before SQL.
SORTABLE_COLUMNS = {"last_name", "first_name", "age", "bmi", "n_sdoh_risks",
                    "insurance_type", "adherence_archetype", "gender"}
SORT_DIRECTIONS = {"asc", "desc"}
INSURANCE_TYPES = ("private", "medicare", "medicaid", "uninsured", "employer")

_FULL_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_UUID_PREFIX = re.compile(r"^[0-9a-f-]{4,36}$")


def search_mode(q: str) -> str:
    """PC-F8: 'uuid' for a full patient ID, 'uuid_prefix' for a hex prefix with a digit
    or dash (so a name like 'Abbe' or 'Dee' is still a name), 'mrn' for a medical record
    number like PC-0000042, else 'name'."""
    from app.data.assign_mrn import is_mrn
    if is_mrn(q):
        return "mrn"
    if _FULL_UUID.match(q):
        return "uuid"
    if _UUID_PREFIX.match(q) and any(c.isdigit() or c == "-" for c in q):
        return "uuid_prefix"
    return "name"

def _care_team_ids(username: str):
    return select(CareTeam.patient_id).where(CareTeam.staff_username == username)


def _patient_filters(q: str = "", archetype: str = "", care_team_of: str | None = None) -> list:
    """The WHERE clauses of the patient list: care team, search text (MRN, UUID, UUID prefix or name), archetype."""
    where = []
    if care_team_of is not None:
        where.append(Patient.patient_id.in_(_care_team_ids(care_team_of)))
    if q:
        q_lower = q.lower().strip()
        mode = search_mode(q_lower)
        if mode == "mrn":
            where.append(Patient.mrn == q_lower.upper())
        elif mode == "uuid":
            where.append(Patient.patient_id == uuid_mod.UUID(q_lower))
        elif mode == "uuid_prefix":
            where.append(func.cast(Patient.patient_id, SAString).ilike(f"{q_lower}%"))
        else:
            where.append(or_(
                Patient.first_name.ilike(f"%{q_lower}%"),
                Patient.last_name.ilike(f"%{q_lower}%"),
                func.concat(Patient.first_name, ' ', Patient.last_name).ilike(f"%{q_lower}%"),
            ))
    if archetype:
        where.append(Patient.adherence_archetype == archetype)
    return where


async def search_patients(
    q: str = "", archetype: str = "", page: int = 1, page_size: int = 50,
    sort_by: str = "last_name", sort_dir: str = "asc", care_team_of: str | None = None,
) -> dict:
    """care_team_of: only patients with a care_team row for that staff account (None = every patient)."""
    async with get_session() as session:
        where = _patient_filters(q, archetype, care_team_of)
        query = select(Patient).where(*where)
        count_query = select(func.count(Patient.patient_id)).where(*where)

        total_result = await session.execute(count_query)
        total = total_result.scalar() or 0

        if sort_by not in SORTABLE_COLUMNS:
            sort_by = "last_name"
        sort_col = getattr(Patient, sort_by)
        order = desc(sort_col) if sort_dir == "desc" else asc(sort_col)
        query = query.order_by(order)

        offset = (page - 1) * page_size
        query = query.offset(offset).limit(page_size)

        result = await session.execute(query)
        patients = result.scalars().all()

        return {
            "patients": [_patient_to_list_dict(p) for p in patients],
            "total": total, "page": page, "page_size": page_size,
            "total_pages": max(1, (total + page_size - 1) // page_size),
        }


async def search_patient_ids(q: str = "", archetype: str = "", care_team_of: str | None = None) -> list[str]:
    """Every patient id the list filters match, for an order computed outside SQL (FR-3.3.1: by model risk)."""
    async with get_session() as session:
        rows = await session.execute(select(Patient.patient_id).where(*_patient_filters(q, archetype, care_team_of)))
        return [str(pid) for pid in rows.scalars()]


# FR-3.3.1 trust sort: each medication's latest trust score, then the lowest of those per patient. Only the caller's
# listed patients are read (ix_trust_patient_med); there is no index on computed_at, so each patient's rows are sorted.
_LATEST_TRUST_SQL = text("""
SELECT t.patient_id::text AS pid, MIN(t.score) AS score
FROM (SELECT DISTINCT ON (patient_id, medication_name) patient_id, score
      FROM trust_scores WHERE patient_id = ANY(CAST(:ids AS uuid[]))
      ORDER BY patient_id, medication_name, computed_at DESC) t
GROUP BY t.patient_id
""")


async def latest_trust_by_patient(ids: list[str]) -> dict[str, float]:
    """{patient_id: the lowest latest trust score over the patient's medications} for these patients; patients
    without one are absent."""
    if not ids:
        return {}
    async with get_session() as session:
        rows = (await session.execute(_LATEST_TRUST_SQL, {"ids": list(ids)})).all()
    return {r.pid: float(r.score) for r in rows if r.score is not None}


async def patients_by_ids(ids: list[str]) -> list[dict]:
    """List rows for these patient ids, in the order given."""
    if not ids:
        return []
    async with get_session() as session:
        rows = await session.execute(select(Patient).where(Patient.patient_id.in_([uuid_mod.UUID(i) for i in ids])))
        by_id = {str(p.patient_id): _patient_to_list_dict(p) for p in rows.scalars()}
    return [by_id[i] for i in ids if i in by_id]


async def _simulated_rows(session, ids_by_table: dict[str, list]) -> dict[str, set] | None:
    """Which of these rows the simulated clinic wrote (app/sim/clinic.py), per table, from app.sim.provenance: a
    record shows a "Simulated" label on them. Inside a savepoint, so a failure leaves the session usable; then None
    (logged) and the rows carry no flag."""
    from app.sim import provenance

    def work(sync_session):
        conn = sync_session.connection()
        return {t: provenance.simulated_among(conn, t, ids) for t, ids in ids_by_table.items()}

    try:
        async with session.begin_nested():
            return await session.run_sync(work)
    except Exception:
        logger.exception("Could not tell simulated rows apart for a patient record")
        return None


def _flag(row: dict, sim: dict[str, set] | None, table: str, row_id) -> dict:
    """`simulated`: True for a row the simulated clinic wrote, False otherwise; left out when it could not be told."""
    if sim is not None:
        row["simulated"] = uuid_mod.UUID(str(row_id)) in sim[table]
    return row


async def get_patient_detail(patient_id: str) -> dict | None:
    try:
        pid = uuid_mod.UUID(patient_id)
    except ValueError:
        return None

    async with get_session() as session:
        result = await session.execute(select(Patient).where(Patient.patient_id == pid))
        patient = result.scalar_one_or_none()
        if not patient:
            return None

        thirty_days_ago = date.today() - timedelta(days=30)
        adh_result = await session.execute(
            select(AdherenceEvent)
            .where(and_(AdherenceEvent.patient_id == pid, AdherenceEvent.event_date >= thirty_days_ago))
            .order_by(AdherenceEvent.event_date)
        )
        recent_adherence = adh_result.scalars().all()

        adh_summary_result = await session.execute(
            text("""
                SELECT medication_name,
                       COUNT(*) as total_events,
                       SUM(CASE WHEN taken THEN 1 ELSE 0 END) as taken_count,
                       ROUND(AVG(CASE WHEN taken THEN response_latency_min END)::numeric, 1) as avg_latency_min,
                       MIN(event_date) as first_event, MAX(event_date) as last_event
                FROM adherence_events WHERE patient_id = :pid
                GROUP BY medication_name ORDER BY medication_name
            """), {"pid": str(pid)}
        )
        adh_summary = []
        for row in adh_summary_result:
            total = row.total_events or 1
            taken = row.taken_count or 0
            adh_summary.append({
                "medication_name": row.medication_name,
                "total_events": total, "taken_count": taken,
                "adherence_pct": round(taken / total * 100),
                "avg_latency_min": float(row.avg_latency_min) if row.avg_latency_min else None,
                "first_event": str(row.first_event) if row.first_event else None,
                "last_event": str(row.last_event) if row.last_event else None,
            })

        labs_result = await session.execute(
            select(LabResult).where(LabResult.patient_id == pid).order_by(desc(LabResult.lab_date)).limit(20))
        labs = labs_result.scalars().all()

        vitals_result = await session.execute(
            select(Vital).where(Vital.patient_id == pid).order_by(desc(Vital.vital_date)).limit(20))
        vitals = vitals_result.scalars().all()

        enc_result = await session.execute(
            select(Encounter).where(Encounter.patient_id == pid).order_by(desc(Encounter.encounter_date)).limit(20))
        encounters = enc_result.scalars().all()

        # Trust scores
        trust_result = await session.execute(
            select(TrustScore).where(TrustScore.patient_id == pid).order_by(desc(TrustScore.computed_at))
        )
        trust_scores = trust_result.scalars().all()

        email = (await session.execute(
            select(PatientAccount.email).where(PatientAccount.patient_id == pid))).scalar()

        sim = await _simulated_rows(session, {"adherence_events": [a.event_id for a in recent_adherence],
                                              "vitals": [v.vital_id for v in vitals],
                                              "encounters": [e.encounter_id for e in encounters]})

        return {
            "patient_id": str(patient.patient_id), "mrn": patient.mrn, "email": email,
            "first_name": patient.first_name, "last_name": patient.last_name,
            "date_of_birth": str(patient.date_of_birth) if patient.date_of_birth else None,
            "address_city": patient.address_city, "address_state": patient.address_state,
            "address_zip": patient.address_zip,
            "age": patient.age, "gender": patient.gender, "race": patient.race,
            "ethnicity": patient.ethnicity, "insurance_type": patient.insurance_type,
            "bmi": patient.bmi, "smoker": patient.smoker,
            "n_sdoh_risks": patient.n_sdoh_risks,
            "sdoh_risk_factors": patient.sdoh_risk_factors or [],
            "adherence_archetype": patient.adherence_archetype,
            "diagnoses": [_diag_dict(d) for d in patient.diagnoses],
            "medications": [_med_dict(m) for m in patient.medications],
            "adherence_summary": adh_summary,
            "recent_adherence": [_flag(_adh_dict(a), sim, "adherence_events", a.event_id) for a in recent_adherence],
            "labs": [_lab_dict(l) for l in labs],
            "vitals": [_flag(_vital_dict(v), sim, "vitals", v.vital_id) for v in vitals],
            "encounters": [_flag(_enc_dict(e), sim, "encounters", e.encounter_id) for e in encounters],
            "trust_scores": [_trust_dict(t) for t in trust_scores],
        }


# Serving features (PC-F12 training/serving parity). The model was trained on
# app.ml.train.POSTGRES_SQL with every feature taken strictly before an index date
# that is anchored on the data's own latest encounter, not on the wall clock. Serving
# runs that same SQL, filtered to one patient, so the two cannot drift apart. The
# serving index date is the day after the latest encounter in the data: what a live
# system would see at that moment. Anchoring on CURRENT_DATE instead left every
# "last 90 days" window empty on a database whose events ended months ago.
_TRAIN_COHORT_FILTER = "WHERE COALESCE(enc.first_encounter, p.created_at::date) < :idx"
# Training's signup exclusion (app.ml.train.SIGNUP_EXCLUSION) is about model data. Serving drops it
# with the cohort filter; app.ml.sufficiency decides per patient whether there is enough to score.
_TRAIN_SIGNUP_LINE = ("\n  AND COALESCE(p.source, 'synthetic') <> 'signup'"
                      "  -- SIGNUP_EXCLUSION: self-registered people are never model data")
_DATA_AS_OF_SQL = "SELECT MAX(encounter_date) FROM encounters"
# A signup patient's own events (doses logged today) can be later than the synthetic data's latest
# encounter; their window then ends the day after their own latest event, so that data is seen.
_OWN_LATEST_SQL = """
SELECT GREATEST(
    (SELECT MAX(a.event_date) FROM adherence_events a WHERE a.patient_id = p.patient_id),
    (SELECT MAX(e.encounter_date) FROM encounters e WHERE e.patient_id = p.patient_id))
FROM patients p WHERE p.patient_id = CAST(:pid AS uuid) AND p.source = 'signup'
"""


def serving_features_sql() -> str:
    """Training's feature SQL for one patient (:pid) at index date :idx, plus the
    non-model display columns and the data sufficiency counts, all anchored on :idx."""
    from app.ml.train import POSTGRES_SQL

    if _TRAIN_COHORT_FILTER not in POSTGRES_SQL or _TRAIN_SIGNUP_LINE not in POSTGRES_SQL:
        raise RuntimeError("app.ml.train.POSTGRES_SQL changed; update serving_features_sql to match")
    one_patient = (POSTGRES_SQL.replace(_TRAIN_SIGNUP_LINE, "")
                   .replace(_TRAIN_COHORT_FILTER, "WHERE p.patient_id = CAST(:pid AS uuid)"))
    sql = f"""
        SELECT f.*,
               (SELECT COUNT(*) FROM encounters e WHERE e.patient_id = CAST(:pid AS uuid)
                AND e.encounter_type = 'er'
                AND e.encounter_date >= :idx - 365 AND e.encounter_date < :idx) AS er_visits_1y,
               (SELECT COUNT(*) FROM pharmacy_refills r WHERE r.patient_id = CAST(:pid AS uuid)
                AND r.refill_date >= :idx - 180 AND r.refill_date < :idx) AS refills_6m,
               (SELECT COUNT(*) FROM adherence_events a WHERE a.patient_id = CAST(:pid AS uuid)
                AND a.event_date >= :idx - 365 AND a.event_date < :idx) AS n_adherence_window,
               (SELECT COUNT(*) FROM encounters e WHERE e.patient_id = CAST(:pid AS uuid)
                AND e.encounter_date < :idx) AS n_encounters_before,
               (SELECT COUNT(*) FROM vitals v WHERE v.patient_id = CAST(:pid AS uuid)
                AND v.vital_date < :idx) AS n_vitals_before
        FROM ({one_patient}) f
    """
    return sql.replace(":idx", "CAST(:idx AS date)")


def serving_index_date(data_as_of: date | None, own_latest: date | None = None) -> date:
    """Day after the data's latest encounter, so events on that day are included
    (features are strictly before the index date, as in training). For a signup patient
    whose own latest event is later, the day after that event."""
    known = [d for d in (data_as_of, own_latest) if d]
    return (max(known) if known else date.today()) + timedelta(days=1)


def served_input_cols() -> list[str]:
    """The model inputs the serving row provides: app.ml.train.SERVING_INPUT_COLS, the 17 live inputs from the
    serving SQL (features_from_row) plus the 16 candidate inputs (candidate_inputs_for). A model bundle that names
    any other input is refused at load (app.main.unservable_inputs), never scored on 0."""
    from app.ml.train import SERVING_INPUT_COLS

    return list(SERVING_INPUT_COLS)


def one_patient_sql(sql: str) -> str:
    """A training query (one WHERE clause, rows of every patient) limited to patient :pid; its own conditions are
    kept whole, in parentheses. `- :days` gets an explicit integer cast: asyncpg would otherwise type the parameter
    as a date (date - date) and refuse the comparison; psycopg, which training uses, needs no cast."""
    head, sep, cond = sql.rpartition("WHERE")
    if not sep or "WHERE" in head:
        raise RuntimeError("a candidate input query changed shape; update one_patient_sql to match")
    cond = cond.strip().replace("- :days", "- CAST(:days AS integer)")
    return f"{head}WHERE patient_id = CAST(:pid AS uuid) AND ({cond})\n"


async def candidate_inputs_for(session, pid: str, index_date: date) -> dict:
    """The 16 candidate inputs (app.ml.train.CANDIDATE_INPUT_COLS) for one patient at index_date: training's own
    queries (CANDIDATE_INPUT_SQL) for this patient only, then training's builders, so every value is computed as in
    training and only from rows strictly before index_date. A database without appointment_history (the simulated
    clinic never ran) gives missed_appts_90d 0, as in training."""
    import pandas as pd

    from app.ml.train import CANDIDATE_INPUT_SQL, candidate_inputs

    has_appointments = (await session.execute(text("SELECT to_regclass('appointment_history')"))).scalar()
    frames = {}
    for name, (sql, extra) in CANDIDATE_INPUT_SQL.items():
        if name == "appointments" and has_appointments is None:
            frames[name] = pd.DataFrame(columns=["patient_id", "appointment_date", "status"])
            continue
        result = await session.execute(text(one_patient_sql(sql)), {"pid": pid, "idx": index_date, **extra})
        frames[name] = pd.DataFrame(result.fetchall(), columns=list(result.keys()))
    row = candidate_inputs([pid], index_date=index_date, **frames).iloc[0]
    return {c: float(v) for c, v in row.items()}


def features_from_row(row: dict) -> dict:
    """Map one row of serving_features_sql to the model input. Keys are
    app.ml.train.FEATURE_COLS (same names, same defaults) plus display-only extras."""
    from app.ml.train import FEATURE_COLS

    out = {c: float(row[c] or 0) for c in FEATURE_COLS if c != "adherence_trend"}
    out["age"] = int(row["age"] or 0)
    out["adherence_trend"] = out["adherence_rate_90d"] - out["adherence_rate_1y_ago"]
    arch = row.get("adherence_archetype")
    out.update({
        "er_visits_1y": int(row.get("er_visits_1y") or 0),
        "refills_6m": int(row.get("refills_6m") or 0),
        **{f"arch_{a}": 1 if arch == a else 0 for a in ("excellent", "good", "moderate", "poor", "erratic")},
    })
    return out


# Whether serving computes the 16 candidate inputs by default: get_patient_feature_status (one patient) and
# app.ml.drift.load_live / load_labelled (the population: nightly batch, risk sort, drift, AUC check, alerts, bias
# audit). app.main.apply_bundle turns it on only when a served model reads one of them; the live model reads the 17
# live inputs only, so with it serving runs the same queries as before and its scores cannot change.
_SERVE_CANDIDATE_INPUTS = False


def serve_candidate_inputs(on: bool) -> None:
    global _SERVE_CANDIDATE_INPUTS
    _SERVE_CANDIDATE_INPUTS = bool(on)


def candidate_inputs_served() -> bool:
    return _SERVE_CANDIDATE_INPUTS


async def get_patient_feature_status(patient_id: str, index_date: date | None = None,
                                     candidates: bool | None = None) -> tuple[dict | None, str | None]:
    """(features, None) when the patient can be scored, (None, reason) when they lack data
    (app.ml.sufficiency), (None, None) when there is no such patient.

    index_date defaults to serving_index_date(latest encounter in the data, the patient's own
    latest event when they signed up themselves). candidates: add the 16 candidate inputs
    (candidate_inputs_for) to the 17 live ones; None follows serve_candidate_inputs."""
    from app.ml.sufficiency import insufficiency_reason

    try:
        pid = uuid_mod.UUID(patient_id)
    except ValueError:
        return None, None

    async with get_session() as session:
        if index_date is None:
            data_as_of = (await session.execute(text(_DATA_AS_OF_SQL))).scalar()
            own_latest = (await session.execute(text(_OWN_LATEST_SQL), {"pid": str(pid)})).scalar()
            index_date = serving_index_date(data_as_of, own_latest)
        result = await session.execute(text(serving_features_sql()), {"pid": str(pid), "idx": index_date})
        row = result.mappings().first()
        if not row:
            return None, None
        row = dict(row)
        reason = insufficiency_reason(row)
        if reason:
            return None, reason
        features = features_from_row(row)
        if _SERVE_CANDIDATE_INPUTS if candidates is None else candidates:
            features.update(await candidate_inputs_for(session, str(pid), index_date))
        return features, None


async def get_patient_features(patient_id: str, index_date: date | None = None,
                               candidates: bool | None = None) -> dict | None:
    """Model features for one patient, computed exactly as in training; None when there is no
    such patient or they do not have enough data to score (app.ml.sufficiency)."""
    features, _ = await get_patient_feature_status(patient_id, index_date, candidates)
    return features


async def get_longitudinal_analysis(patient_id: str) -> dict:
    pid = str(uuid_mod.UUID(patient_id))
    async with get_session() as session:
        adh_q = await session.execute(text("""
            SELECT DATE_TRUNC('quarter', event_date) as quarter,
                   ROUND(AVG(CASE WHEN taken THEN 1.0 ELSE 0.0 END)::numeric * 100, 1) as rate,
                   ROUND(AVG(CASE WHEN taken THEN response_latency_min END)::numeric, 1) as avg_latency
            FROM adherence_events WHERE patient_id = :pid
            GROUP BY DATE_TRUNC('quarter', event_date) ORDER BY quarter
        """), {"pid": pid})
        adherence_quarterly = [
            {"quarter": str(r.quarter)[:7], "rate": float(r.rate or 0), "avg_latency": float(r.avg_latency or 0)}
            for r in adh_q
        ]

        vital_q = await session.execute(text("""
            SELECT DATE_TRUNC('quarter', vital_date) as quarter,
                   ROUND(AVG(systolic_bp)::numeric, 1) as avg_sbp,
                   ROUND(AVG(diastolic_bp)::numeric, 1) as avg_dbp,
                   ROUND(AVG(heart_rate)::numeric, 1) as avg_hr
            FROM vitals WHERE patient_id = :pid
            GROUP BY DATE_TRUNC('quarter', vital_date) ORDER BY quarter
        """), {"pid": pid})
        vital_trends = [
            {"quarter": str(r.quarter)[:7], "avg_sbp": float(r.avg_sbp or 0),
             "avg_dbp": float(r.avg_dbp or 0), "avg_hr": float(r.avg_hr or 0)}
            for r in vital_q
        ]

        enc_y = await session.execute(text("""
            SELECT EXTRACT(YEAR FROM encounter_date) as year, encounter_type, COUNT(*) as count
            FROM encounters WHERE patient_id = :pid
            GROUP BY EXTRACT(YEAR FROM encounter_date), encounter_type ORDER BY year, encounter_type
        """), {"pid": pid})
        encounter_yearly = [
            {"year": int(r.year), "encounter_type": r.encounter_type, "count": r.count}
            for r in enc_y
        ]

        return {
            "adherence_quarterly": adherence_quarterly,
            "vital_trends": vital_trends,
            "encounter_yearly": encounter_yearly,
        }


async def get_medication_reminders(patient_id: str) -> dict:
    pid = uuid_mod.UUID(patient_id)
    async with get_session() as session:
        meds_result = await session.execute(
            select(Medication).where(and_(Medication.patient_id == pid, Medication.active)))
        meds = meds_result.scalars().all()

        seven_days_ago = date.today() - timedelta(days=7)
        medications, recent_by_med = [], []
        for med in meds:
            adh_result = await session.execute(
                select(AdherenceEvent)
                .where(and_(
                    AdherenceEvent.patient_id == pid,
                    AdherenceEvent.medication_name == med.medication_name,
                    AdherenceEvent.event_date >= seven_days_ago,
                )).order_by(AdherenceEvent.event_date)
            )
            recent = adh_result.scalars().all()
            recent_by_med.append(recent)
            taken_count = sum(1 for a in recent if a.taken)
            total = len(recent) or 1

            due_time = med.reminder_time_1 or "08:00"
            h, m = map(int, due_time.split(":"))

            def fmt(hour, minute):
                return f"{hour:02d}:{minute:02d}"

            w15_m, w15_h = m - 15, h
            if w15_m < 0: w15_m += 60; w15_h -= 1
            w5_m, w5_h = m - 5, h
            if w5_m < 0: w5_m += 60; w5_h -= 1
            m10_m, m10_h = m + 10, h
            if m10_m >= 60: m10_m -= 60; m10_h += 1

            # Trust score for this medication
            trust_result = await session.execute(
                select(TrustScore)
                .where(and_(TrustScore.patient_id == pid, TrustScore.medication_name == med.medication_name))
                .order_by(desc(TrustScore.computed_at)).limit(1)
            )
            trust = trust_result.scalar_one_or_none()

            medications.append({
                "medication_id": str(med.medication_id),
                "medication_name": med.medication_name,
                "dosage": med.dosage, "frequency": med.frequency,
                "recent_rate": round(taken_count / total * 100, 1),
                "trust_score": round(trust.score, 2) if trust else None,
                "trust_classification": trust.classification if trust else None,
                "reminder_timeline": {
                    "warning_15min": fmt(w15_h, w15_m),
                    "warning_5min": fmt(w5_h, w5_m),
                    "due_time": due_time,
                    "missed_alert_10min": fmt(m10_h, m10_m),
                },
            })
        # the same "Simulated" flag as the record's dose reports (one provenance read for every medication's rows)
        ids = [a.event_id for recent in recent_by_med for a in recent]
        sim = await _simulated_rows(session, {"adherence_events": ids}) if ids else None
        for med_out, recent in zip(medications, recent_by_med, strict=True):
            med_out["recent_adherence"] = [
                _flag({"event_date": str(a.event_date), "taken": a.taken, "taken_time": a.taken_time,
                       "system_confidence": a.system_confidence}, sim, "adherence_events", a.event_id)
                for a in recent
            ]
        return {"medications": medications}


async def get_similar_patients_data() -> list[dict]:
    async with get_session() as session:
        result = await session.execute(
            select(Patient.patient_id, Patient.age, Patient.gender, Patient.bmi,
                   Patient.race, Patient.insurance_type, Patient.n_sdoh_risks,
                   Patient.adherence_archetype, Patient.first_name, Patient.last_name))
        return [
            {"patient_id": str(r.patient_id), "age": r.age, "gender": r.gender,
             "bmi": r.bmi, "race": r.race, "insurance_type": r.insurance_type,
             "n_sdoh_risks": r.n_sdoh_risks, "adherence_archetype": r.adherence_archetype,
             "first_name": r.first_name, "last_name": r.last_name}
            for r in result
        ]


async def log_audit(username: str, role: str, action: str, resource: str = "",
                     patient_id: str = None, details: dict = None,
                     ip: str = "", user_agent: str = ""):
    async with get_session() as session:
        session.add(AuditLog(**audit_fields(username, role, action, resource, patient_id, details, ip, user_agent)))


def audit_fields(username: str, role: str, action: str, resource: str = "", patient_id: str = None,
                 details: dict = None, ip: str = "", user_agent: str = "") -> dict:
    """The audit_log columns of one event (shared by log_audit and app/data/audit_store.py)."""
    return {"username": username, "role": role, "action": action, "resource": resource,
            "resource_type": _classify_resource(resource), "patient_id_accessed": patient_id,
            "details": details or {}, "ip_address": ip, "user_agent": user_agent}


def _classify_resource(resource: str) -> str:
    if "patient" in resource.lower(): return "patient"
    if "predict" in resource.lower() or "shap" in resource.lower(): return "prediction"
    if "sched" in resource.lower(): return "schedule"
    return "system"


async def get_audit_log(limit: int = 200) -> list[dict]:
    """PC-R1: the admin's audit view. Patients appear by MRN only (no UUID, name or contact); a patient
    login appears as "patient <MRN>", since a real patient's username could be their email. A caregiver login
    (the invited address) appears as "caregiver <email_ref>", the pseudonym the log lines use."""
    async with get_session() as session:
        events = (await session.execute(
            select(AuditLog).order_by(desc(AuditLog.timestamp)).limit(limit))).scalars().all()
        pids = {p for p in (_uuid_or_none(a.patient_id_accessed or "") for a in events) if p}
        mrn_of = {str(p): m for p, m in (await session.execute(
            select(Patient.patient_id, Patient.mrn).where(Patient.patient_id.in_(pids))))} if pids else {}
        logins = {a.username for a in events if a.role == "patient"}
        actor_mrn = {u: m for u, m in (await session.execute(
            select(PatientAccount.username, Patient.mrn)
            .join(Patient, Patient.patient_id == PatientAccount.patient_id)
            .where(PatientAccount.username.in_(logins))))} if logins else {}
        return [audit_row(a, mrn_of.get(_canonical(a.patient_id_accessed)), actor_mrn.get(a.username))
                for a in events]


def _canonical(patient_id: str | None) -> str | None:
    pid = _uuid_or_none(patient_id or "")
    return str(pid) if pid else None


def audit_row(a, mrn: str | None, actor_mrn: str | None) -> dict:
    user = a.username
    if a.role == "patient":
        user = f"patient {actor_mrn}" if actor_mrn else "patient"
    elif a.role == "caregiver" and user and user != "anonymous":
        user = f"caregiver {email_ref(user)}"
    resource = a.resource
    if a.patient_id_accessed and resource == a.patient_id_accessed:
        resource = mrn or "patient"
    details = {k: v for k, v in (a.details or {}).items() if k in AUDIT_DETAIL_KEYS}
    if getattr(a, "aggregate_key", None):  # one row standing for many requests: show how many
        details["count"] = a.event_count
    return {"timestamp": str(a.timestamp), "user": user, "username": user, "role": a.role,
            "action": a.action, "resource": resource, "patient_mrn": mrn, "details": details}


# Only these keys of audit_log.details reach the audit view; free text never does. role, care_team_count,
# pending_count, same_team and invite_id show what a staff invite granted and what a physician confirmed (no PHI:
# a role name, counts, a flag and a UUID). target: the staff username whose two-factor an admin reset (account
# management, no patient data).
AUDIT_DETAIL_KEYS = {"outcome", "status", "method", "rows_returned", "model_version", "run_id", "trigger", "state",
                     "aggregate", "window_start", "budget", "role", "care_team_count", "pending_count", "same_team",
                     "invite_id", "levels", "by_kind", "level_changes", "first_seen", "target"}


async def get_dashboard_stats() -> dict:
    async with get_session() as session:
        total = (await session.execute(select(func.count(Patient.patient_id)))).scalar() or 0
        avg_age = (await session.execute(select(func.avg(Patient.age)))).scalar() or 0

        thirty_days_ago = date.today() - timedelta(days=30)
        er_30d = (await session.execute(
            select(func.count(Encounter.encounter_id))
            .where(and_(Encounter.encounter_type == "er", Encounter.encounter_date >= thirty_days_ago))
        )).scalar() or 0

        arch_result = await session.execute(
            select(Patient.adherence_archetype, func.count(Patient.patient_id))
            .group_by(Patient.adherence_archetype))
        by_archetype = {r[0]: r[1] for r in arch_result if r[0]}

        # Pending HITL recommendations
        pending_sched = (await session.execute(
            select(func.count(SchedulingRecommendation.recommendation_id))
            .where(SchedulingRecommendation.status == "pending")
        )).scalar() or 0

        return {
            "total_patients": total, "avg_age": round(float(avg_age), 1),
            "er_visits_30d": er_30d, "by_archetype": by_archetype,
            "pending_recommendations": pending_sched,
        }


# --- HITL functions ---

async def create_scheduling_recommendation(patient_id: str, prediction_type: str,
                                            probability: float, visit_type: str,
                                            window_start: date, window_end: date,
                                            specialty: str | None = None) -> dict:
    async with get_session() as session:
        rec = SchedulingRecommendation(
            patient_id=uuid_mod.UUID(patient_id), prediction_type=prediction_type,
            predicted_probability=probability, recommended_visit_type=visit_type,
            recommended_window_start=window_start, recommended_window_end=window_end,
            recommended_specialty=specialty,
        )
        session.add(rec)
        await session.flush()
        return {"recommendation_id": str(rec.recommendation_id), "status": "pending"}


async def patient_diagnoses(patient_id: str) -> list[dict]:
    """FR-3.3.2: the patient's diagnoses (condition, severity, status) for app.services.specialty; [] when none."""
    pid = _uuid_or_none(patient_id)
    if pid is None:
        return []
    async with get_session() as session:
        rows = await session.execute(select(Diagnosis.condition, Diagnosis.severity, Diagnosis.status)
                                     .where(Diagnosis.patient_id == pid))
        return [{"condition": c, "severity": sev, "status": st} for c, sev, st in rows]


async def list_pending_recommendations(limit: int = 100, care_team_of: str | None = None) -> list[dict]:
    """PC-F5: the clinician approval queue, newest first. care_team_of limits it to that account's patients."""
    async with get_session() as session:
        query = (select(SchedulingRecommendation, Patient.first_name, Patient.last_name, Patient.mrn)
                 .join(Patient, Patient.patient_id == SchedulingRecommendation.patient_id)
                 .where(SchedulingRecommendation.status == "pending"))
        if care_team_of is not None:
            query = query.where(SchedulingRecommendation.patient_id.in_(_care_team_ids(care_team_of)))
        result = await session.execute(query.order_by(desc(SchedulingRecommendation.created_at)).limit(limit))
        return [
            {"recommendation_id": str(r.recommendation_id), "patient_id": str(r.patient_id),
             "mrn": mrn, "patient_name": f"{first} {last}", "prediction_type": r.prediction_type,
             "predicted_probability": r.predicted_probability, "visit_type": r.recommended_visit_type,
             "window_start": str(r.recommended_window_start), "window_end": str(r.recommended_window_end),
             "specialty": r.recommended_specialty, "created_at": str(r.created_at), "status": r.status}
            for r, first, last, mrn in result
        ]


async def action_scheduling_recommendation(rec_id: str, action: str, clinician: str,
                                            reason: str = "", reason_category: str | None = None) -> dict:
    async with get_session() as session:
        from datetime import UTC, datetime
        result = await session.execute(
            select(SchedulingRecommendation)
            .where(SchedulingRecommendation.recommendation_id == uuid_mod.UUID(rec_id)))
        rec = result.scalar_one_or_none()
        if not rec:
            return {"error": "Recommendation not found"}
        rec.status = action
        rec.actioned_by = clinician
        # the column is timezone-naive; asyncpg rejects an aware datetime, so store naive UTC
        rec.actioned_at = datetime.now(UTC).replace(tzinfo=None)
        rec.modification_reason = reason
        rec.reason_category = reason_category
        return {"recommendation_id": str(rec.recommendation_id), "status": action}


async def log_hitl_action(patient_id: str, clinician: str, action_type: str,
                           prediction_type: str = "", original_value: float = None,
                           overridden_value: float = None, reason: str = "",
                           feedback_rating: str = "", model_version: str | None = None):
    async with get_session() as session:
        action = HitlAction(
            patient_id=uuid_mod.UUID(patient_id) if patient_id else None,
            clinician_username=clinician, action_type=action_type,
            prediction_type=prediction_type, original_value=original_value,
            overridden_value=overridden_value, reason=reason,
            feedback_rating=feedback_rating, model_version=model_version,
        )
        session.add(action)


# --- Care teams and patient accounts (PC-R1): read by app.services.visibility ---

def _uuid_or_none(value: str):
    try:
        return uuid_mod.UUID(str(value))
    except ValueError:
        return None


async def care_team_has(username: str, patient_id: str) -> bool:
    """True when the staff account has a care_team row for the patient. False for unknown patients too."""
    pid = _uuid_or_none(patient_id)
    if pid is None:
        return False
    async with get_session() as session:
        row = await session.execute(select(CareTeam.patient_id).where(
            CareTeam.staff_username == username, CareTeam.patient_id == pid).limit(1))
        return row.first() is not None


async def account_patient_id(username: str) -> str | None:
    """The patient_id a patient login maps to (patient_accounts), or None."""
    async with get_session() as session:
        pid = (await session.execute(
            select(PatientAccount.patient_id).where(PatientAccount.username == username))).scalar()
        return str(pid) if pid else None


async def patient_id_for_mrn(mrn: str) -> str | None:
    async with get_session() as session:
        pid = (await session.execute(select(Patient.patient_id).where(Patient.mrn == mrn.upper()))).scalar()
        return str(pid) if pid else None


async def patient_mrn(patient_id: str) -> str | None:
    pid = _uuid_or_none(patient_id)
    if pid is None:
        return None
    async with get_session() as session:
        return (await session.execute(select(Patient.mrn).where(Patient.patient_id == pid))).scalar()


async def recommendation_patient_id(rec_id: str) -> str | None:
    rid = _uuid_or_none(rec_id)
    if rid is None:
        return None
    async with get_session() as session:
        pid = (await session.execute(select(SchedulingRecommendation.patient_id)
                                     .where(SchedulingRecommendation.recommendation_id == rid))).scalar()
        return str(pid) if pid else None


async def ensure_care_team(patient_id: str, creator: str | None = None, creator_role: str | None = None) -> None:
    """Care-team rows for a newly created patient: the seeded demo team, plus the creating clinician."""
    from app.data.assign_care_teams import team_for
    pid = uuid_mod.UUID(patient_id)
    rows = {u: r for u, r in team_for(patient_id)}
    if creator and creator_role:
        rows[creator] = creator_role
    async with get_session() as session:
        for username, role in rows.items():
            session.add(CareTeam(patient_id=pid, staff_username=username, role=role))


async def get_upcoming_visits(patient_id: str, limit: int = 20) -> list[dict]:
    """Approved and pending follow-ups for one patient: visit type, window, status and the booked date."""
    pid = _uuid_or_none(patient_id)
    if pid is None:
        return []
    from app.data.models_portal import ScheduledVisit
    async with get_session() as session:
        result = await session.execute(
            select(SchedulingRecommendation, ScheduledVisit.visit_date)
            .outerjoin(ScheduledVisit,
                       ScheduledVisit.recommendation_id == SchedulingRecommendation.recommendation_id)
            .where(SchedulingRecommendation.patient_id == pid,
                   SchedulingRecommendation.status.in_(("approved", "modified", "pending")))
            .order_by(SchedulingRecommendation.recommended_window_start).limit(limit))
        booked = [{"recommendation_id": str(r.recommendation_id), "visit_type": r.recommended_visit_type,
                   "window_start": str(r.recommended_window_start), "window_end": str(r.recommended_window_end),
                   "status": r.status, "visit_date": str(visit_date) if visit_date else None}
                  for r, visit_date in result]
    return (await signup_visits_for([pid])).get(str(pid), []) + booked


async def signup_visits_for(patient_ids: list) -> dict[str, list[dict]]:
    """Upcoming visits people entered at sign-up (signup_visits), today or later, per patient."""
    if not patient_ids:
        return {}
    from app.data.models_onboarding import SignupVisit
    async with get_session() as session:
        rows = await session.execute(select(SignupVisit).where(SignupVisit.patient_id.in_(patient_ids),
                                                               SignupVisit.visit_date >= date.today())
                                     .order_by(SignupVisit.visit_date))
        out: dict[str, list[dict]] = {}
        for v in rows.scalars():
            out.setdefault(str(v.patient_id), []).append({
                "recommendation_id": None, "visit_type": v.visit_type, "window_start": None, "window_end": None,
                "status": "self_reported", "visit_date": str(v.visit_date)})
        return out


async def get_patient_refills(patient_id: str, limit: int = 20) -> list[dict]:
    pid = _uuid_or_none(patient_id)
    if pid is None:
        return []
    async with get_session() as session:
        result = await session.execute(select(PharmacyRefill).where(PharmacyRefill.patient_id == pid)
                                       .order_by(desc(PharmacyRefill.refill_date)).limit(limit))
        refills = result.scalars().all()
        sim = await _simulated_rows(session, {"pharmacy_refills": [r.refill_id for r in refills]})
        return [_flag({"medication_name": r.medication_name, "refill_date": str(r.refill_date),
                       "supply_days": r.supply_days, "expected_gap_days": r.expected_gap_days,
                       "actual_gap_days": r.actual_gap_days, "pharmacy_name": r.pharmacy_name},
                      sim, "pharmacy_refills", r.refill_id)
                for r in refills]


INVENTORY_SQL = """
    SELECT m.medication_name,
           COUNT(DISTINCT m.patient_id) FILTER (WHERE m.active) AS active_patients,
           COALESCE(r.refills_90d, 0) AS refills_90d,
           COALESCE(r.late_refills_90d, 0) AS late_refills_90d,
           r.avg_supply_days
    FROM medications m
    LEFT JOIN (
        SELECT medication_name, COUNT(*) AS refills_90d,
               SUM(CASE WHEN actual_gap_days > expected_gap_days THEN 1 ELSE 0 END) AS late_refills_90d,
               ROUND(AVG(supply_days)::numeric, 1) AS avg_supply_days
        FROM pharmacy_refills
        WHERE refill_date >= (SELECT MAX(refill_date) FROM pharmacy_refills) - 90
        GROUP BY medication_name
    ) r ON r.medication_name = m.medication_name
    GROUP BY m.medication_name, r.refills_90d, r.late_refills_90d, r.avg_supply_days
    ORDER BY active_patients DESC, m.medication_name
"""


async def get_medication_inventory() -> list[dict]:
    """Pharmacy view: per-medication aggregates over medications and pharmacy_refills. No patient rows."""
    async with get_session() as session:
        return [{"medication_name": r.medication_name, "active_patients": int(r.active_patients or 0),
                 "refills_90d": int(r.refills_90d or 0), "late_refills_90d": int(r.late_refills_90d or 0),
                 "avg_supply_days": float(r.avg_supply_days) if r.avg_supply_days is not None else None}
                for r in await session.execute(text(INVENTORY_SQL))]


# --- Serializers ---

def _patient_to_list_dict(p: Patient) -> dict:
    return {
        "patient_id": str(p.patient_id), "mrn": p.mrn, "first_name": p.first_name,
        "last_name": p.last_name, "age": p.age, "gender": p.gender,
        "race": p.race, "bmi": p.bmi, "insurance_type": p.insurance_type,
        "adherence_archetype": p.adherence_archetype, "n_sdoh_risks": p.n_sdoh_risks,
    }

def _diag_dict(d):
    return {"diagnosis_id": str(d.diagnosis_id), "condition": d.condition,
            "icd10_code": d.icd10_code, "severity": d.severity,
            "status": d.status, "onset_date": str(d.onset_date) if d.onset_date else None}

def _med_dict(m):
    return {"medication_id": str(m.medication_id), "medication_name": m.medication_name,
            "dosage": m.dosage, "frequency": m.frequency, "active": m.active,
            "reminder_time_1": m.reminder_time_1, "reminder_time_2": m.reminder_time_2}

def _adh_dict(a):
    return {"event_date": str(a.event_date), "medication_name": a.medication_name,
            "taken": a.taken, "taken_time": a.taken_time,
            "response_latency_min": a.response_latency_min,
            "patient_response": a.patient_response,
            "system_confidence": a.system_confidence,
            "clinician_verified": a.clinician_verified, "reason_if_no": a.reason_if_no}

def _lab_dict(l):
    return {"lab_id": str(l.lab_id), "test_name": l.test_name,
            "value": l.value, "unit": l.unit, "flag": l.flag,
            "reference_low": l.reference_low, "reference_high": l.reference_high,
            "lab_date": str(l.lab_date) if l.lab_date else None}

def _vital_dict(v):
    return {"vital_id": str(v.vital_id),
            "vital_date": str(v.vital_date) if v.vital_date else None,
            "systolic_bp": v.systolic_bp, "diastolic_bp": v.diastolic_bp,
            "heart_rate": v.heart_rate, "temperature": v.temperature,
            "spo2": v.spo2, "weight_lbs": v.weight_lbs}

def _enc_dict(e):
    return {"encounter_id": str(e.encounter_id),
            "encounter_date": str(e.encounter_date) if e.encounter_date else None,
            "encounter_type": e.encounter_type, "chief_complaint": e.chief_complaint}

def _trust_dict(t):
    return {"medication_name": t.medication_name, "score": round(t.score, 3),
            "classification": t.classification, "components": t.components,
            "computed_at": str(t.computed_at) if t.computed_at else None}
