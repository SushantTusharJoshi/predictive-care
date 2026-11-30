"""Postgres store behind app.routers.demo_leads: add a lead, delete the expired ones, list a page, newest first."""
from datetime import datetime

from sqlalchemy import delete, func, select

from app.data.database_pg import get_session
from app.data.models_demo_leads import DemoLead


class SqlDemoLeadStore:
    async def add(self, *, email: str, consent_text_version: str, ip_hash: str, at: datetime) -> None:
        async with get_session() as session:
            session.add(DemoLead(email=email, consent=True, consent_text_version=consent_text_version,
                                 ip_hash=ip_hash, created_at=at))

    async def delete_before(self, cutoff: datetime) -> int:
        async with get_session() as session:
            result = await session.execute(delete(DemoLead).where(DemoLead.created_at < cutoff))
            return result.rowcount or 0

    async def page(self, offset: int, limit: int) -> tuple[list[dict], int]:
        async with get_session() as session:
            total = (await session.execute(select(func.count(DemoLead.id)))).scalar() or 0
            rows = (await session.execute(select(DemoLead).order_by(DemoLead.created_at.desc(), DemoLead.id.desc())
                                          .offset(offset).limit(limit))).scalars().all()
        return [{"email": r.email, "consent": r.consent, "created_at": r.created_at} for r in rows], total
