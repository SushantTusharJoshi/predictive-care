"""Writes for a dispensed refill and a recorded visit. Each writes its source row and updates the claim reliability
state in the same transaction (app.services.claim_reliability.record_event), so the two commit or fail together."""
from __future__ import annotations

import uuid
from datetime import date

from app.data.database_pg import get_session
from app.data.models_pg import Encounter, PharmacyRefill
from app.services.claim_reliability import ER_TYPES, record_event


async def record_refill(patient_id: str, medication_name: str, refill_date: date, supply_days: int) -> dict:
    async with get_session() as session:
        row = PharmacyRefill(patient_id=uuid.UUID(patient_id), medication_name=medication_name,
                             refill_date=refill_date, supply_days=supply_days, expected_gap_days=supply_days)
        session.add(row)
        await session.flush()
        await record_event(patient_id, {"kind": "refill", "date": refill_date.isoformat(), "med": medication_name,
                                        "supply_days": supply_days}, session=session)
        return {"refill_id": str(row.refill_id), "status": "recorded"}


async def record_encounter(patient_id: str, encounter_date: date, encounter_type: str, reason: str) -> dict:
    async with get_session() as session:
        row = Encounter(patient_id=uuid.UUID(patient_id), encounter_date=encounter_date,
                        encounter_type=encounter_type, chief_complaint=reason)
        session.add(row)
        await session.flush()
        if encounter_type in ER_TYPES:
            await record_event(patient_id, {"kind": "er", "date": encounter_date.isoformat(), "complaint": reason},
                               session=session)
        return {"encounter_id": str(row.encounter_id), "status": "recorded"}
