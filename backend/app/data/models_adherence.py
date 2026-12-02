"""Dose answers that need a person (FR-3.2.4) and snoozed doses (FR-3.2.2).

    dose_verifications   one row per low-trust "Yes": the adherence_events row it belongs to, the flag
                         (unverified_low_confidence), the trust score and the threshold it fell below, and the
                         review: status pending, confirmed or rejected, verification_source, who reviewed it, when,
                         and an optional note. The adherence row keeps taken = false until a clinician confirms.
    dose_snoozes         one row per "Snooze 10 min": when the patient snoozed and when the re-reminder is due
                         (SNOOZE_MINUTES later). A snooze is not a dose answer, so it writes no adherence_events
                         row and is not counted as a missed dose.

New tables only (create_all at init_db).
"""
from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from sqlalchemy import Column, Date, DateTime, Float, ForeignKey, Index, Integer, String, Text, select, update
from sqlalchemy.dialects.postgresql import UUID

from app.data.database_pg import _care_team_ids, get_session
from app.data.models_pg import AdherenceEvent, Base, Patient

UNVERIFIED_FLAG = "unverified_low_confidence"
SNOOZE_MINUTES = 10   # FR-3.2.2: "Snooze 10 min"
PENDING, CONFIRMED, REJECTED = "pending", "confirmed", "rejected"
DECISIONS = {"confirm": CONFIRMED, "reject": REJECTED}
SOURCES = {CONFIRMED: "clinician_confirmed", REJECTED: "clinician_rejected"}


class DoseVerification(Base):
    __tablename__ = "dose_verifications"
    id = Column(Integer, primary_key=True, autoincrement=True)
    event_id = Column(UUID(as_uuid=True), ForeignKey("adherence_events.event_id", ondelete="CASCADE"),
                      nullable=False, unique=True)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False)
    medication_name = Column(String(200))
    event_date = Column(Date, nullable=False)
    flag = Column(String(40), nullable=False, default=UNVERIFIED_FLAG)
    trust_score = Column(Float)
    trust_threshold = Column(Float)
    status = Column(String(20), nullable=False, default=PENDING)
    verification_source = Column(String(30))
    reviewed_by = Column(String(254))
    reviewed_at = Column(DateTime)
    review_note = Column(Text)
    created_at = Column(DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None))
    __table_args__ = (Index("ix_dose_verifications_status_patient", "status", "patient_id"),)


class DoseSnooze(Base):
    __tablename__ = "dose_snoozes"
    id = Column(Integer, primary_key=True, autoincrement=True)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False)
    medication_name = Column(String(200), nullable=False)
    snoozed_at = Column(DateTime, nullable=False)   # naive UTC
    remind_at = Column(DateTime, nullable=False)    # naive UTC
    __table_args__ = (Index("ix_dose_snoozes_patient_remind", "patient_id", "remind_at"),)


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _row(v: DoseVerification, mrn: str | None, first: str | None, last: str | None) -> dict:
    return {
        "verification_id": v.id, "event_id": str(v.event_id), "patient_id": str(v.patient_id), "mrn": mrn,
        "patient_name": f"{first or ''} {last or ''}".strip(), "medication_name": v.medication_name,
        "event_date": v.event_date.isoformat() if isinstance(v.event_date, date) else v.event_date,
        "flag": v.flag, "patient_reported": "YES", "trust_score": v.trust_score,
        "trust_threshold": v.trust_threshold, "status": v.status, "verification_source": v.verification_source,
        "reviewed_by": v.reviewed_by, "reviewed_at": v.reviewed_at.isoformat() if v.reviewed_at else None,
        "review_note": v.review_note, "created_at": v.created_at.isoformat() if v.created_at else None,
    }


async def list_verifications(status: str = PENDING, care_team_of: str | None = None,
                             patient_id: str | None = None, limit: int = 200) -> list[dict]:
    """Newest first. care_team_of limits them to that account's patients (None = every patient)."""
    async with get_session() as session:
        q = (select(DoseVerification, Patient.mrn, Patient.first_name, Patient.last_name)
             .join(Patient, Patient.patient_id == DoseVerification.patient_id))
        if status != "all":
            q = q.where(DoseVerification.status == status)
        if care_team_of is not None:
            q = q.where(DoseVerification.patient_id.in_(_care_team_ids(care_team_of)))
        if patient_id is not None:
            q = q.where(DoseVerification.patient_id == uuid.UUID(str(patient_id)))
        q = q.order_by(DoseVerification.created_at.desc(), DoseVerification.id.desc()).limit(limit)
        return [_row(*r) for r in (await session.execute(q)).all()]


async def verification_patient_id(verification_id: int) -> str | None:
    async with get_session() as session:
        pid = (await session.execute(select(DoseVerification.patient_id).where(
            DoseVerification.id == int(verification_id)))).scalar()
        return str(pid) if pid else None


async def decide_verification(verification_id: int, decision: str, reviewer: str, note: str = "") -> dict | None:
    """Confirm or reject a pending review. Confirm sets the adherence row to taken; reject leaves it not taken.
    Both mark it clinician_verified. None when the review is not pending any more (a second decision)."""
    status = DECISIONS[decision]
    async with get_session() as session:
        v = (await session.execute(select(DoseVerification).where(
            DoseVerification.id == int(verification_id), DoseVerification.status == PENDING)
            .with_for_update())).scalar_one_or_none()
        if v is None:
            return None
        v.status, v.verification_source = status, SOURCES[status]
        v.reviewed_by, v.reviewed_at, v.review_note = reviewer, _utcnow(), (note or None)
        await session.execute(update(AdherenceEvent).where(AdherenceEvent.event_id == v.event_id)
                              .values(taken=status == CONFIRMED, clinician_verified=True))
        return {"verification_id": v.id, "status": v.status, "verification_source": v.verification_source,
                "taken": status == CONFIRMED, "patient_id": str(v.patient_id)}
