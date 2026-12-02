"""Care-team alert storage (FR-3.3.4; rules in app/services/care_alerts.py).

    care_alerts           one row per alert: patient, kind (risk_change or missed_doses), severity, route_role
                          (the care-team role that sees it), dedupe_key (unique: the same event is stored once),
                          details (fixed keys only: targets, probabilities and rules, or the medication and the run
                          of misses), model_version, created_at, and acknowledged_at / acknowledged_by
    patient_alert_state   the last severity level seen per patient and seq, the number of level changes so far,
                          which keys the next risk alert; a conditional update on seq lets one sweep win
    care_alert_baseline   patients whose first sweep is done (outreach runs found then were not raised)
    care_alert_seen       the keys of the outreach runs recorded silently at a patient's first sweep

New tables only (create_all at init_db). The sweep (POST /ops/alerts/evaluate) runs in a worker thread on the sync
engine; the page reads and the acknowledgement use the async engine.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import JSON, Column, DateTime, ForeignKey, Index, Integer, String, select, text, update
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.data.models_pg import Base, CareTeam, Patient
from app.services import care_alerts as rules


class CareAlert(Base):
    __tablename__ = "care_alerts"
    id = Column(Integer, primary_key=True, autoincrement=True)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False)
    kind = Column(String(30), nullable=False)
    severity = Column(String(20), nullable=False)
    route_role = Column(String(30), nullable=False)
    dedupe_key = Column(String(64), nullable=False, unique=True)
    details = Column(JSON, nullable=False, default=dict)
    model_version = Column(String(100))
    created_at = Column(DateTime(timezone=True), nullable=False)
    acknowledged_at = Column(DateTime(timezone=True))
    acknowledged_by = Column(String(254))

    __table_args__ = (Index("ix_care_alerts_patient", "patient_id"),
                      Index("ix_care_alerts_role_created", "route_role", "created_at"))


class CareAlertBaseline(Base):
    """Patients whose first sweep is done: from then on a new outreach run raises an item."""
    __tablename__ = "care_alert_baseline"
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), primary_key=True)
    baselined_at = Column(DateTime(timezone=True), nullable=False)


class CareAlertSeen(Base):
    """Outreach runs that already existed at a patient's first sweep: recorded, never raised."""
    __tablename__ = "care_alert_seen"
    dedupe_key = Column(String(64), primary_key=True)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False)
    seen_at = Column(DateTime(timezone=True), nullable=False)


class PatientAlertState(Base):
    __tablename__ = "patient_alert_state"
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), primary_key=True)
    level = Column(String(20), nullable=False)
    seq = Column(Integer, nullable=False, default=0)
    model_version = Column(String(100))
    updated_at = Column(DateTime(timezone=True), nullable=False)


def _sync_session():
    from app.data.database_pg import get_sync_session_factory
    return get_sync_session_factory()()


class SqlAlertStore:
    # ── the sweep (sync, in a worker thread) ──
    def care_team_patients(self) -> set[str]:
        with _sync_session() as session:
            return {str(p) for p in session.execute(select(CareTeam.patient_id).distinct()).scalars()}

    def states(self) -> dict[str, dict]:
        with _sync_session() as session:
            rows = session.execute(select(PatientAlertState.patient_id, PatientAlertState.level,
                                          PatientAlertState.seq)).all()
        return {str(r[0]): {"level": r[1], "seq": r[2]} for r in rows}

    def apply_level(self, patient_id: str, previous: dict | None, level: str, model_version: str | None,
                    alert: dict | None) -> bool:
        """Move the patient's state from `previous` to `level` and store `alert` (if any) in one transaction.

        False when another sweep moved the state first (nothing written): the conditional update on seq decides.
        """
        pid, now = uuid.UUID(patient_id), datetime.now(UTC)
        with _sync_session() as session, session.begin():
            if previous is None:
                done = session.execute(pg_insert(PatientAlertState).values(
                    patient_id=pid, level=level, seq=1 if alert else 0, model_version=model_version, updated_at=now)
                    .on_conflict_do_nothing(index_elements=["patient_id"])
                    .returning(PatientAlertState.patient_id)).first()
            else:
                done = session.execute(update(PatientAlertState).where(
                    PatientAlertState.patient_id == pid, PatientAlertState.seq == previous["seq"],
                    PatientAlertState.level == previous["level"])
                    .values(level=level, seq=previous["seq"] + (1 if alert else 0), model_version=model_version,
                            updated_at=now)
                    .returning(PatientAlertState.patient_id)).first()
            if done is None:  # nothing was written, so leaving the block commits nothing
                return False
            if alert:
                session.execute(pg_insert(CareAlert).values(patient_id=pid, created_at=now, **alert)
                                .on_conflict_do_nothing(index_elements=["dedupe_key"]))
            return True

    def data_anchor(self):
        """The date the sweep scores at: the day after the data's latest encounter, as drift.load_live anchors."""
        from datetime import timedelta

        from app.data.database_pg import _DATA_AS_OF_SQL

        with _sync_session() as session:
            latest = session.execute(text(_DATA_AS_OF_SQL)).scalar()
        return latest + timedelta(days=1) if latest else None

    def missed_runs(self, patient_ids: list[str]) -> list[dict]:
        """Per active high-risk medication of these patients, the current run of misses: every missed dose after
        the last dose taken (dates compared by day), with its length, first and latest date. The whole history is
        read, so a run is the same however long it grows."""
        if not patient_ids:
            return []
        sql = text("""
            WITH ev AS (
                SELECT ae.patient_id, lower(ae.medication_name) AS medication_name, ae.event_date, ae.taken
                FROM adherence_events ae
                JOIN medications m ON m.medication_id = ae.medication_id AND m.active IS TRUE
                WHERE ae.patient_id = ANY(:pids) AND split_part(lower(ae.medication_name), ' ', 1) = ANY(:meds)
            ), last_taken AS (
                SELECT patient_id, medication_name, MAX(event_date) FILTER (WHERE taken) AS last_taken
                FROM ev GROUP BY patient_id, medication_name
            )
            SELECT ev.patient_id, ev.medication_name, COUNT(*) AS missed, MIN(ev.event_date) AS run_start,
                   MAX(ev.event_date) AS last_miss
            FROM ev JOIN last_taken lt USING (patient_id, medication_name)
            WHERE NOT ev.taken AND (lt.last_taken IS NULL OR ev.event_date > lt.last_taken)
            GROUP BY ev.patient_id, ev.medication_name
            ORDER BY ev.patient_id, ev.medication_name""")
        with _sync_session() as session:
            rows = session.execute(sql, {"pids": [uuid.UUID(p) for p in patient_ids],
                                         "meds": sorted(rules.HIGH_RISK_MEDICATIONS)}).all()
        return [{"patient_id": str(r[0]), "medication_name": r[1], "missed": int(r[2]), "run_start": r[3],
                 "last_miss": r[4]} for r in rows]

    def outreach_baselined(self) -> set[str]:
        with _sync_session() as session:
            return {str(p) for p in session.execute(select(CareAlertBaseline.patient_id)).scalars()}

    def mark_baselined(self, patient_ids: list[str]) -> None:
        if not patient_ids:
            return
        now = datetime.now(UTC)
        with _sync_session() as session, session.begin():
            session.execute(pg_insert(CareAlertBaseline).values(
                [{"patient_id": uuid.UUID(p), "baselined_at": now} for p in patient_ids])
                .on_conflict_do_nothing(index_elements=["patient_id"]))

    def mark_seen(self, patient_id: str, dedupe_key: str) -> None:
        with _sync_session() as session, session.begin():
            session.execute(pg_insert(CareAlertSeen).values(
                dedupe_key=dedupe_key, patient_id=uuid.UUID(patient_id), seen_at=datetime.now(UTC))
                .on_conflict_do_nothing(index_elements=["dedupe_key"]))

    def add_alert(self, patient_id: str, alert: dict) -> bool:
        """Store one alert; False when its dedupe_key is already there or was recorded as seen."""
        with _sync_session() as session, session.begin():
            if session.execute(select(CareAlertSeen.dedupe_key)
                               .where(CareAlertSeen.dedupe_key == alert["dedupe_key"])).first():
                return False
            done = session.execute(pg_insert(CareAlert).values(
                patient_id=uuid.UUID(patient_id), created_at=datetime.now(UTC), **alert)
                .on_conflict_do_nothing(index_elements=["dedupe_key"]).returning(CareAlert.id)).first()
            return done is not None

    # ── the page (async) ──
    async def list_for(self, *, username: str, role: str, all_patients: bool, limit: int,
                       include_acknowledged: bool) -> list[dict]:
        """Alerts routed to `role` for patients on `username`'s care team, newest first; every alert when
        `all_patients` (the admin, de-identified by the route)."""
        from app.data.database_pg import get_session

        q = (select(CareAlert, Patient.mrn, Patient.first_name, Patient.last_name)
             .join(Patient, Patient.patient_id == CareAlert.patient_id))
        if not all_patients:
            q = q.join(CareTeam, (CareTeam.patient_id == CareAlert.patient_id)
                       & (CareTeam.staff_username == username)).where(CareAlert.route_role == role)
        if not include_acknowledged:
            q = q.where(CareAlert.acknowledged_at.is_(None))
        q = q.order_by(CareAlert.created_at.desc(), CareAlert.id.desc()).limit(limit)
        async with get_session() as session:
            rows = (await session.execute(q)).all()
        return [{"id": a.id, "patient_id": str(a.patient_id), "mrn": mrn, "first_name": first, "last_name": last,
                 "kind": a.kind, "severity": a.severity, "route_role": a.route_role, "details": a.details or {},
                 "model_version": a.model_version, "created_at": a.created_at,
                 "acknowledged_at": a.acknowledged_at, "acknowledged_by": a.acknowledged_by}
                for a, mrn, first, last in rows]

    async def acknowledge(self, alert_id: int, *, username: str, role: str) -> dict | None:
        """Mark one alert seen, once, by a care-team member of its routed role. The alert, or None."""
        from app.data.database_pg import get_session

        async with get_session() as session:
            on_team = select(CareTeam.patient_id).where(CareTeam.staff_username == username,
                                                        CareTeam.patient_id == CareAlert.patient_id)
            row = (await session.execute(
                update(CareAlert).where(CareAlert.id == alert_id, CareAlert.route_role == role,
                                        CareAlert.acknowledged_at.is_(None), on_team.exists())
                .values(acknowledged_at=datetime.now(UTC), acknowledged_by=username)
                .returning(CareAlert.id, CareAlert.patient_id, CareAlert.kind, CareAlert.severity))).first()
        return {"id": row[0], "patient_id": str(row[1]), "kind": row[2], "severity": row[3]} if row else None
