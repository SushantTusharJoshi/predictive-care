"""Queries behind app.routers.allergies and the sign-up form: add an allergy, mark one entered in error, list the
active ones. Callers authorize first (app.services.visibility); these functions do not check access themselves."""
import uuid as uuid_mod
from datetime import datetime

from sqlalchemy import select

from app.data.database_pg import get_session
from app.data.models_allergies import PatientAllergy


class Conflict(Exception):
    """"No known drug allergies" was asked for while allergies are recorded (or the other way round)."""


def _row(r: PatientAllergy) -> dict:
    return {"allergy_id": r.id, "substance": r.substance, "reaction": r.reaction, "severity": r.severity,
            "no_known_allergies": r.no_known_allergies, "source": r.source, "recorded_by_role": r.recorded_by_role,
            "recorded_at": r.recorded_at.isoformat() if r.recorded_at else None}


def _active(pid):
    return select(PatientAllergy).where(PatientAllergy.patient_id == pid, PatientAllergy.status == "active")


async def list_active(patient_id: str) -> list[dict]:
    """Active entries, oldest first. Empty means nothing was recorded (not "no known allergies")."""
    async with get_session() as session:
        result = await session.execute(_active(uuid_mod.UUID(patient_id)).order_by(PatientAllergy.id))
        return [_row(r) for r in result.scalars()]


async def active_substances(patient_id: str) -> list[str]:
    return [a["substance"] for a in await list_active(patient_id) if a["substance"]]


async def add(patient_id: str, *, source: str, role: str, substance: str | None = None, reaction: str | None = None,
              severity: str | None = None, no_known_allergies: bool = False) -> dict:
    """One new entry. A substance replaces an active "no known drug allergies" row (it is marked entered in error);
    "no known drug allergies" while a substance is active raises Conflict."""
    pid = uuid_mod.UUID(patient_id)
    async with get_session() as session:
        active = (await session.execute(_active(pid).with_for_update())).scalars().all()
        if no_known_allergies and any(not a.no_known_allergies for a in active):
            raise Conflict()
        for a in active:
            if a.no_known_allergies:
                a.status, a.entered_in_error_by_role, a.entered_in_error_at = "entered_in_error", role, datetime.now()
        row = PatientAllergy(patient_id=pid, substance=None if no_known_allergies else substance,
                             reaction=None if no_known_allergies else reaction,
                             severity=None if no_known_allergies else severity,
                             no_known_allergies=no_known_allergies, source=source, recorded_by_role=role,
                             status="active")
        session.add(row)
        await session.flush()
        await session.refresh(row)
        return _row(row)


async def add_many(patient_id: str, substances: list[str], *, source: str, role: str) -> list[int]:
    """Several substances at once (the sign-up form), in one transaction."""
    pid = uuid_mod.UUID(patient_id)
    async with get_session() as session:
        rows = [PatientAllergy(patient_id=pid, substance=s, source=source, recorded_by_role=role,
                               no_known_allergies=False, status="active") for s in substances]
        session.add_all(rows)
        await session.flush()
        return [r.id for r in rows]


async def mark_entered_in_error(patient_id: str, allergy_id: int, role: str) -> bool:
    """False when the entry is not this patient's or is no longer active."""
    async with get_session() as session:
        row = (await session.execute(_active(uuid_mod.UUID(patient_id)).where(PatientAllergy.id == allergy_id)
                                     .with_for_update())).scalar_one_or_none()
        if row is None:
            return False
        row.status, row.entered_in_error_by_role, row.entered_in_error_at = "entered_in_error", role, datetime.now()
        return True
