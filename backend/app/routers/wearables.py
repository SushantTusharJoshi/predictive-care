"""Wearables feed, read only (NFR-4.2.1): daily steps, resting heart rate and sleep hours from `wearable_daily`.

    GET /patients/{ref}/wearables?days=30|90

Today every row is written by the simulated clinic (app/sim/clinic.py, `source = 'simulated'`); no real device feed
is connected and there is no ingest route. Each reading carries its `source` and `simulated: true`, and the response
names the device source, so nobody reads a simulated value as a measurement.

Same people as vitals: physician and nurse on the patient's care team, the patient for their own record, and the
admin de-identified (addressed by MRN; gets the window summary only, no per-day rows or dates, no patient_id).
Every other role, including any role added later, gets 403. Scope goes through services/visibility.authorize_patient,
so an off-team or unknown patient is the same 403. Each allowed read writes one audit row (ids and the window only);
refused reads are recorded by the audit middleware (/patients is a PHI path).
"""
from __future__ import annotations

import uuid as uuid_mod
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select

from app.config import get_settings
from app.data import database_pg as db
from app.services import visibility as vis
from app.services.auth import require_role
from app.services.rate_limit import limiter
from app.sim.models import SIMULATED, WearableDaily

router = APIRouter(tags=["wearables"])
settings = get_settings()

# An explicit list, not a permission: a role added later (a caregiver, for example) is refused until listed here
WEARABLE_ROLES = ["physician", "nurse", "patient", "admin"]
WINDOWS = (30, 90)
LABEL = "Simulated wearable data"
DEVICE = {SIMULATED: "Simulated wearable feed (no real device is connected)", "recorded": "Recorded device feed"}


def _summary(rows: list[dict]) -> dict:
    def mean(key: str, digits: int):
        return round(sum(r[key] for r in rows) / len(rows), digits) if rows else None
    return {"days_with_data": len(rows), "mean_steps": mean("steps", 0), "mean_resting_hr": mean("resting_hr", 1),
            "mean_sleep_hours": mean("sleep_hours", 1)}


async def readings(patient_id: str, days: int, today: date | None = None) -> list[dict]:
    """The patient's rows from the last `days` days (today included), oldest first.

    Today is the database's date (CURRENT_DATE), the same clock as the trust score's windows
    (app/services/trust_score.py, app/services/trust_device.py), so the card and the trust score's device signal
    count the same days even when the API server's local date differs. `today` overrides it (tests only)."""
    since = today - timedelta(days=days - 1) if today is not None else func.current_date() - (days - 1)
    async with db.get_session() as session:
        rows = (await session.execute(
            select(WearableDaily).where(WearableDaily.patient_id == uuid_mod.UUID(patient_id),
                                        WearableDaily.day >= since).order_by(WearableDaily.day))).scalars().all()
    return [{"day": r.day.isoformat(), "steps": r.steps, "resting_hr": r.resting_hr, "sleep_hours": r.sleep_hours,
             "source": r.source, "simulated": r.source == SIMULATED} for r in rows]


@router.get("/patients/{patient_id}/wearables")
@limiter.limit(f"{settings.rate_limit_per_minute}/minute")
async def patient_wearables(request: Request, patient_id: str, days: int = Query(30),
                            user=Depends(require_role(WEARABLE_ROLES))):
    if days not in WINDOWS:
        raise HTTPException(422, "days must be 30 or 90")
    patient_id = await vis.authorize_patient(user, patient_id)
    rows = await readings(patient_id, days)
    sources = sorted({r["source"] for r in rows})
    out = {"label": LABEL, "days": days, "simulated": all(r["simulated"] for r in rows),
           "sources": [{"source": s, "device": DEVICE.get(s, s)} for s in sources] or
                      [{"source": SIMULATED, "device": DEVICE[SIMULATED]}],
           "summary": _summary(rows)}
    if vis.policy_for(user["role"]).deidentified:
        out["mrn"] = await db.patient_mrn(patient_id)
    else:
        out["patient_id"] = patient_id
        out["readings"] = rows
    await db.log_audit(user["username"], user["role"], "view_wearables", patient_id, patient_id=patient_id,
                       details={"days": days, "rows": len(rows)})
    return out
