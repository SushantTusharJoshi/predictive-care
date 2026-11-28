"""Audit rows for refused and failed patient-data requests, complete but bounded under a flood.

The middleware in main.py calls record_refusal() once for every refused or failed request on a patient-data route:

- 429 (rate limited): one aggregated row per (identity, method, route template, minute). Its event_count is the
  number of 429s in that minute, raised by one for each that arrives.
- Other 4xx (401, 403, 404, 422, ...): one row per request while the identity has had at most
  AUDIT_REFUSAL_BUDGET_PER_MINUTE (30) refusals this minute. Past that, one aggregated "suppressed" row per
  (identity, method, route template, status, minute) counts the rest, so nothing is dropped without a count.
- 5xx: one row per request, as before.

The identity is the account (verified JWT subject) for a signed-in caller and the client address for an anonymous
one, as the rate limiter counts them. Both counts are Postgres upserts (INSERT ... ON CONFLICT DO UPDATE ...
RETURNING), in the same transaction as the row they decide on, so concurrent requests and several processes share
one count and none is lost or counted twice. SUM(event_count) over audit_log is the number of requests.

Only the route template, method, status and outcome are stored, never a request body, query value or response
content. Aggregated rows carry no patient id, since one row can stand for requests about many patients.
"""
import hashlib
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert

from app.config import get_settings
from app.data.database_pg import audit_fields, get_session
from app.data.models_pg import AuditLog, AuditRefusalBudget
from app.middleware.hipaa import audit_outcome

# Budget rows older than this are deleted when a new window starts; only the current minute is ever read.
KEEP_WINDOWS = timedelta(minutes=5)


def utcnow() -> datetime:
    return datetime.now(UTC)


def window_of(now: datetime) -> datetime:
    """The minute a request falls in, as naive UTC (the audit_refusal_budget column type)."""
    return now.astimezone(UTC).replace(second=0, microsecond=0, tzinfo=None)


def identity_of(username: str, ip: str) -> str:
    return f"user:{username}" if username != "anonymous" else f"anonymous:{ip or 'unknown'}"


def digest(*parts: object) -> str:
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode()).hexdigest()


async def take_budget(session, identity_hash: str, window: datetime) -> int:
    """Count one refusal for this identity in this minute; returns the count including this one."""
    stmt = insert(AuditRefusalBudget).values(window_start=window, identity_hash=identity_hash, used=1)
    stmt = stmt.on_conflict_do_update(
        index_elements=[AuditRefusalBudget.window_start, AuditRefusalBudget.identity_hash],
        set_={"used": AuditRefusalBudget.used + 1},
    ).returning(AuditRefusalBudget.used)
    used = (await session.execute(stmt)).scalar_one()
    if used == 1:  # the identity's first refusal this minute: drop windows nothing reads any more
        await session.execute(delete(AuditRefusalBudget).where(AuditRefusalBudget.window_start < window - KEEP_WINDOWS))
    return used


async def upsert_aggregate(session, key: str, fields: dict) -> int:
    """Insert the aggregated row for `key` with event_count 1, or add one to it. Returns the new count."""
    stmt = insert(AuditLog).values(**fields, event_count=1, aggregate_key=key)
    stmt = stmt.on_conflict_do_update(
        index_elements=[AuditLog.aggregate_key],
        index_where=AuditLog.aggregate_key.isnot(None),
        set_={"event_count": AuditLog.event_count + 1},
    ).returning(AuditLog.event_count)
    return (await session.execute(stmt)).scalar_one()


async def insert_row(session, fields: dict) -> None:
    session.add(AuditLog(**fields))


async def record_refusal(*, username: str, role: str, method: str, route: str, patient_id: str | None,
                         status: int, ip: str, user_agent: str, now: datetime | None = None) -> str:
    """Write the audit trail for one refused or failed request. Returns "row", "aggregated" or "suppressed"."""
    outcome = audit_outcome(status)
    action = f"access_{outcome}"
    details = {"outcome": outcome, "status": status, "method": method}
    identity = identity_of(username, ip)
    window = window_of(now or utcnow())
    window_label = window.strftime("%Y-%m-%dT%H:%MZ")
    async with get_session() as session:
        if status == 429:
            key = digest("rate_limited", identity, method, route, window_label)
            await upsert_aggregate(session, key, audit_fields(
                username, role, action, route, None, {**details, "aggregate": "minute", "window_start": window_label},
                ip, user_agent))
            return "aggregated"
        if status < 500:
            budget = get_settings().audit_refusal_budget_per_minute
            if await take_budget(session, digest(identity), window) > budget:
                key = digest("suppressed", identity, method, route, status, window_label)
                await upsert_aggregate(session, key, audit_fields(
                    username, role, action, route, None,
                    {**details, "aggregate": "suppressed", "window_start": window_label, "budget": budget},
                    ip, user_agent))
                return "suppressed"
        await insert_row(session, audit_fields(username, role, action, route, patient_id, details, ip, user_agent))
        return "row"
