"""Postgres implementations of the onboarding store and the read-only patient directory.

Not used by the app until the onboarding router is wired in (see app/routers/onboarding.py).
"""
import uuid
from datetime import datetime

from sqlalchemy import func, select, text, update

from app.data.database_pg import get_session
from app.data.models_onboarding import EmailVerification
from app.services.onboarding import PatientRef, VerificationRecord


def _record(row: EmailVerification) -> VerificationRecord:
    return VerificationRecord(id=str(row.id), email=row.email, token_sha256=row.token_sha256,
                              created_at=row.created_at, expires_at=row.expires_at, used_at=row.used_at)


class SqlVerificationStore:
    async def add(self, record: VerificationRecord) -> None:
        async with get_session() as session:
            session.add(EmailVerification(
                id=uuid.UUID(record.id), email=record.email, token_sha256=record.token_sha256,
                created_at=record.created_at, expires_at=record.expires_at, used_at=record.used_at,
            ))

    async def get_by_hash(self, token_sha256: str) -> VerificationRecord | None:
        async with get_session() as session:
            row = (await session.execute(
                select(EmailVerification).where(EmailVerification.token_sha256 == token_sha256)
            )).scalar_one_or_none()
            return _record(row) if row else None

    async def mark_used(self, record_id: str, at: datetime) -> bool:
        # Conditional update: two concurrent verifies cannot both win.
        async with get_session() as session:
            result = await session.execute(
                update(EmailVerification)
                .where(EmailVerification.id == uuid.UUID(record_id), EmailVerification.used_at.is_(None))
                .values(used_at=at)
            )
            return result.rowcount == 1

    async def count_since(self, email: str, since: datetime) -> int:
        async with get_session() as session:
            return (await session.execute(
                select(func.count(EmailVerification.id))
                .where(EmailVerification.email == email, EmailVerification.created_at > since)
            )).scalar() or 0


class SqlPatientDirectory:
    """Reads existing synthetic patients; never inserts. patients.mrn comes with the roles work."""

    async def patients(self, offset: int, limit: int) -> list[PatientRef]:
        async with get_session() as session:
            rows = (await session.execute(
                text("SELECT patient_id, mrn FROM patients ORDER BY patient_id OFFSET :offset LIMIT :limit"),
                {"offset": offset, "limit": limit},
            )).all()
            return [PatientRef(patient_id=str(r.patient_id), mrn=r.mrn) for r in rows]
