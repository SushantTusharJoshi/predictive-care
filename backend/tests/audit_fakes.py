"""In-memory stand-in for the three database steps of app/data/audit_store.py (budget count, aggregate upsert,
row insert), so the refusal policy runs for real on the mocked database. Postgres tests use the real upserts
(tests/test_audit_flood_pg.py)."""
from contextlib import asynccontextmanager

import app.data.audit_store as audit_store


class FakeAuditStore:
    def __init__(self):
        self.rows: list[dict] = []
        self.budget: dict = {}

    @asynccontextmanager
    async def session(self):
        yield self

    async def take_budget(self, session, identity_hash, window) -> int:
        key = (window, identity_hash)
        self.budget[key] = self.budget.get(key, 0) + 1
        return self.budget[key]

    async def upsert_aggregate(self, session, key, fields) -> int:
        for row in self.rows:
            if row["aggregate_key"] == key:
                row["event_count"] += 1
                return row["event_count"]
        self.rows.append({**fields, "event_count": 1, "aggregate_key": key})
        return 1

    async def insert_row(self, session, fields) -> None:
        self.rows.append({**fields, "event_count": 1, "aggregate_key": None})

    def install(self, monkeypatch) -> "FakeAuditStore":
        monkeypatch.setattr(audit_store, "get_session", self.session)
        monkeypatch.setattr(audit_store, "take_budget", self.take_budget)
        monkeypatch.setattr(audit_store, "upsert_aggregate", self.upsert_aggregate)
        monkeypatch.setattr(audit_store, "insert_row", self.insert_row)
        return self

    # what a test reads
    def actions(self) -> list[str]:
        return [r["action"] for r in self.rows]

    def total(self, action: str | None = None) -> int:
        """Requests recorded: SUM(event_count), as on the real table."""
        return sum(r["event_count"] for r in self.rows if action is None or r["action"] == action)
