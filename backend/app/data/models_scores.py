"""Stored nightly scores (NFR-4.4.2; the job is app/ml/batch_score.py, the list reads them for FR-3.3.1).

    score_runs       one row per batch run: run_id, trigger (cli or ops), started_at, finished_at, seconds, status
                     (running, succeeded or failed), model_version, patients and rows written, and on failure the
                     error's type only (never patient data)
    patient_scores   the latest stored score per patient and target: score, calibrated (the model's flag when it
                     scored), model_version, scored_at and the run_id that wrote it

patient_scores keeps only the latest score per patient and target (an upsert on the pair), so the table stays at
patients x targets rows instead of growing by that much every night against the database volume limit; every
run's time and outcome stays in score_runs. A run writes all of its scores and marks itself succeeded in one
transaction, so a failed run leaves the previous scores in place. New tables only (create_all at init_db).
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, select, update
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.data.models_pg import Base

WRITE_CHUNK = 5000   # rows per INSERT statement (Postgres caps bind parameters per statement)


class ScoreRun(Base):
    __tablename__ = "score_runs"
    run_id = Column(UUID(as_uuid=True), primary_key=True)
    trigger = Column(String(20), nullable=False)
    started_at = Column(DateTime(timezone=True), nullable=False)
    finished_at = Column(DateTime(timezone=True))
    seconds = Column(Float)
    status = Column(String(20), nullable=False)
    model_version = Column(String(100))
    patients = Column(Integer)
    rows = Column(Integer)
    error = Column(String(200))


class PatientScore(Base):
    __tablename__ = "patient_scores"
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), primary_key=True)
    target = Column(String(50), primary_key=True)
    score = Column(Float, nullable=False)
    calibrated = Column(Boolean)
    model_version = Column(String(100), nullable=False)
    scored_at = Column(DateTime(timezone=True), nullable=False)
    run_id = Column(UUID(as_uuid=True), ForeignKey("score_runs.run_id"), nullable=False)


SCORE_TABLES = (ScoreRun.__table__, PatientScore.__table__)


def ensure_tables(engine) -> None:
    """Create the two score tables when missing (create_all with checkfirst; nothing else is touched)."""
    Base.metadata.create_all(engine, tables=list(SCORE_TABLES), checkfirst=True)


def _sync_session():
    from app.data.database_pg import get_sync_session_factory
    return get_sync_session_factory()()


# ── the batch job (sync) ──
def start_run(trigger: str, model_version: str | None) -> str:
    run_id = uuid.uuid4()
    with _sync_session() as session, session.begin():
        session.add(ScoreRun(run_id=run_id, trigger=trigger, started_at=datetime.now(UTC), status="running",
                             model_version=model_version))
    return str(run_id)


def _finish(session, run_id: uuid.UUID, **values) -> None:
    started = session.execute(select(ScoreRun.started_at).where(ScoreRun.run_id == run_id)).scalar_one()
    now = datetime.now(UTC)
    session.execute(update(ScoreRun).where(ScoreRun.run_id == run_id)
                    .values(finished_at=now, seconds=round((now - started).total_seconds(), 3), **values))


def store_scores(run_id: str, model_version: str, scored_at: datetime, scores: dict[str, dict[str, float]],
                 calibrated: dict[str, bool | None]) -> int:
    """Upsert every (patient, target) score and mark the run succeeded, in one transaction. Rows written."""
    rid = uuid.UUID(run_id)
    rows = [{"patient_id": uuid.UUID(pid), "target": t, "score": float(s), "calibrated": calibrated.get(t),
             "model_version": model_version, "scored_at": scored_at, "run_id": rid}
            for pid, per_target in scores.items() for t, s in per_target.items()]
    with _sync_session() as session, session.begin():
        for i in range(0, len(rows), WRITE_CHUNK):
            stmt = pg_insert(PatientScore).values(rows[i:i + WRITE_CHUNK])
            session.execute(stmt.on_conflict_do_update(
                index_elements=["patient_id", "target"],
                set_={k: stmt.excluded[k] for k in ("score", "calibrated", "model_version", "scored_at", "run_id")}))
        _finish(session, rid, status="succeeded", patients=len(scores), rows=len(rows))
    return len(rows)


def fail_run(run_id: str, error: str) -> None:
    """Mark the run failed. `error` is a fixed reason or an exception's type name, never patient data."""
    with _sync_session() as session, session.begin():
        _finish(session, uuid.UUID(run_id), status="failed", error=error[:200])


def get_run(run_id: str) -> dict | None:
    with _sync_session() as session:
        r = session.get(ScoreRun, uuid.UUID(run_id))
        if r is None:
            return None
        return {"run_id": str(r.run_id), "trigger": r.trigger, "status": r.status, "model_version": r.model_version,
                "started_at": r.started_at.isoformat(), "finished_at": r.finished_at and r.finished_at.isoformat(),
                "seconds": r.seconds, "patients": r.patients, "rows": r.rows, "error": r.error}


# ── the patient list (async) ──
async def stored_scores_for(patient_ids: list[str]) -> dict[str, dict[str, dict]]:
    """{patient_id: {target: {score, calibrated, model_version, scored_at}}} for the patients that have scores."""
    from app.data.database_pg import get_session

    ids = []
    for p in patient_ids:
        try:
            ids.append(uuid.UUID(str(p)))
        except ValueError:
            continue
    if not ids:
        return {}
    async with get_session() as session:
        rows = (await session.execute(select(PatientScore).where(PatientScore.patient_id.in_(ids)))).scalars().all()
    out: dict[str, dict[str, dict]] = {}
    for r in rows:
        out.setdefault(str(r.patient_id), {})[r.target] = {
            "score": r.score, "calibrated": r.calibrated, "model_version": r.model_version, "scored_at": r.scored_at}
    return out
