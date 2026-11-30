"""In-memory stand-in for app.data.demo_leads_store.SqlDemoLeadStore, so demo sign-in runs on the mocked database.
Postgres tests use the real table (tests/test_demo_leads.py)."""
from datetime import datetime


class FakeDemoLeadStore:
    def __init__(self):
        self.rows: list[dict] = []

    async def add(self, *, email: str, consent_text_version: str, ip_hash: str, at: datetime) -> None:
        self.rows.append({"email": email, "consent": True, "consent_text_version": consent_text_version,
                          "ip_hash": ip_hash, "created_at": at})

    async def delete_before(self, cutoff: datetime) -> int:
        kept = [r for r in self.rows if r["created_at"] >= cutoff]
        deleted, self.rows = len(self.rows) - len(kept), kept
        return deleted

    async def page(self, offset: int, limit: int) -> tuple[list[dict], int]:
        newest = sorted(self.rows, key=lambda r: r["created_at"], reverse=True)
        return [{k: r[k] for k in ("email", "consent", "created_at")} for r in newest[offset:offset + limit]], len(newest)
