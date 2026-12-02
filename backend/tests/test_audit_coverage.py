"""PC-N2: every access to patient data, allowed or refused, is in the audit trail.

A static check over main.py: any route whose path touches patients, search,
stats, predictions, schedules or the audit log must call log_audit in its body
for the success path. New routes are covered automatically, so a forgotten
audit call fails CI. Refused and failed attempts are recorded by the audit
middleware in main.py through app/data/audit_store.py, on an in-memory store here
(tests/audit_fakes.py; the real upserts are in tests/test_audit_flood_pg.py):
one row per refusal up to the per-identity budget, then counted in one
aggregated row; 429s always go to one aggregated row per identity, route and
minute. The integration tests below check each path.
"""

import ast
import asyncio
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

import app.data.audit_store as audit_store
from app.middleware.hipaa import PHI_PATHS
from app.services import auth
from tests.conftest import auth_header

MAIN = Path(__file__).resolve().parents[1] / "app" / "main.py"
PHI_MARKERS = ("/patients", "/search", "/stats", "/predict", "/schedule", "/audit", "/approvals", "/oversight",
               "/prescriptions", "/care-alerts")


def _route_path(decorator):
    if not (isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute)):
        return None
    if getattr(decorator.func.value, "id", None) != "app":
        return None
    if decorator.func.attr not in {"get", "post", "put", "patch", "delete"}:
        return None
    if decorator.args and isinstance(decorator.args[0], ast.Constant):
        return decorator.args[0].value
    return None


def _calls_log_audit(func):
    return any(
        isinstance(node, ast.Call) and getattr(node.func, "id", None) == "log_audit"
        for node in ast.walk(func)
    )


def test_every_phi_route_is_audited():
    tree = ast.parse(MAIN.read_text())
    missing = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            path = _route_path(dec)
            if path and path.startswith(PHI_MARKERS) and not _calls_log_audit(node):
                missing.append(path)
    assert not missing, f"PHI routes without log_audit: {missing}"


def test_middleware_covers_the_same_paths():
    assert set(PHI_PATHS) == set(PHI_MARKERS)


def test_denied_role_writes_one_row(client, nurse_token, refusals):
    with patch("app.main.log_audit", new=AsyncMock()) as audit:
        resp = client.get("/patients/p1/trust-scores", headers=auth_header(nurse_token))
    assert resp.status_code == 403
    assert audit.await_count == 0
    [row] = refusals.rows
    assert (row["username"], row["role"], row["action"]) == ("nurse", "nurse", "access_denied")
    assert row["resource"] == "/patients/{patient_id}/trust-scores"
    assert row["patient_id_accessed"] == "p1"
    assert row["details"] == {"outcome": "denied", "status": 403, "method": "GET"}
    assert (row["event_count"], row["aggregate_key"]) == (1, None)


def test_unknown_patient_writes_one_row(client, physician_token, refusals):
    with patch("app.main.get_patient_detail", new=AsyncMock(return_value=None)), \
            patch("app.main.log_audit", new=AsyncMock()) as audit:
        resp = client.get("/patients/no-such-id", headers=auth_header(physician_token))
    assert resp.status_code == 404
    assert audit.await_count == 0
    [row] = refusals.rows
    assert row["action"] == "access_not_found"
    assert row["details"]["outcome"] == "not_found"
    assert row["patient_id_accessed"] == "no-such-id"


def test_reading_the_audit_log_writes_one_row(client, admin_token, refusals):
    with patch("app.main.get_audit_log", new=AsyncMock(return_value=[])), \
            patch("app.main.log_audit", new=AsyncMock()) as audit:
        resp = client.get("/audit", headers=auth_header(admin_token))
    assert resp.status_code == 200
    assert audit.await_count == 1
    assert audit.await_args.args[:3] == ("admin", "admin", "view_audit")
    assert audit.await_args.kwargs["details"]["outcome"] == "allowed"
    assert refusals.rows == []


def test_missing_token_writes_one_row(client, refusals):
    resp = client.get("/stats")
    assert resp.status_code == 401
    [row] = refusals.rows
    assert (row["username"], row["role"], row["action"]) == ("anonymous", "", "access_unauthenticated")


def test_invalid_body_writes_one_row_without_the_body(client, physician_token, refusals):
    resp = client.post("/patients/p1/feedback", headers=auth_header(physician_token),
                       json={"rating": "secret-phi-value"})
    assert resp.status_code == 422
    [row] = refusals.rows
    assert row["details"]["outcome"] == "invalid"
    assert "secret-phi-value" not in repr(refusals.rows)


def test_success_is_not_logged_twice(client, physician_token, refusals):
    with patch("app.main.get_dashboard_stats", new=AsyncMock(return_value={})), \
            patch("app.main.log_audit", new=AsyncMock()) as audit:
        resp = client.get("/stats", headers=auth_header(physician_token))
    assert resp.status_code == 200
    assert audit.await_count == 1
    assert audit.await_args.args[2] == "view_stats"
    assert refusals.rows == []


def test_non_phi_route_is_not_logged_by_middleware(client, refusals):
    with patch("app.main.log_audit", new=AsyncMock()) as audit:
        assert client.get("/health").status_code == 200
    assert audit.await_count == 0
    assert refusals.rows == []


# ━━━ bounded under a flood ━━━

FIXED_NOW = datetime(2026, 11, 28, 10, 15, 30, tzinfo=UTC)


@pytest.fixture()
def same_minute(monkeypatch):
    """Every refusal in the test falls in one audit minute, whatever the wall clock does meanwhile."""
    monkeypatch.setattr(audit_store, "utcnow", lambda: FIXED_NOW)


def _token(username: str, role: str) -> dict:
    return auth_header(auth.create_token({"username": username, "role": role, "name": username}))


def test_a_flood_of_429s_is_one_row_with_the_total(client, refusals, same_minute):
    """1,000 rate-limited requests: one aggregated row whose count is every one of them; the successes before the
    limit stay one row each."""
    headers = _token("flood.user", "physician")
    statuses = []
    with patch("app.main.get_dashboard_stats", new=AsyncMock(return_value={})), \
            patch("app.main.log_audit", new=AsyncMock()) as audit:
        while statuses.count(429) < 1000:
            statuses.append(client.get("/stats", headers=headers).status_code)
            assert len(statuses) < 1200, "the 60/minute limit never kicked in"
    assert set(statuses) == {200, 429}
    assert audit.await_count == statuses.count(200)  # successful reads: one row each, unchanged
    [row] = refusals.rows
    assert row["action"] == "access_rate_limited"
    assert row["event_count"] == 1000 == refusals.total("access_rate_limited")
    assert row["resource"] == "/stats" and row["username"] == "flood.user"
    assert row["patient_id_accessed"] is None
    assert row["details"] == {"outcome": "rate_limited", "status": 429, "method": "GET", "aggregate": "minute",
                              "window_start": "2026-11-28T10:15Z"}


def test_429s_are_aggregated_per_identity_route_and_minute(refusals):
    async def refuse(username, route, minute):
        await audit_store.record_refusal(username=username, role="physician", method="GET", route=route,
                                         patient_id="p1", status=429, ip="10.0.0.1", user_agent="ua",
                                         now=FIXED_NOW.replace(minute=minute))

    async def flood():
        for _ in range(3):
            await refuse("a", "/stats", 15)
            await refuse("a", "/stats", 16)
            await refuse("a", "/search", 15)
            await refuse("b", "/stats", 15)
    asyncio.run(flood())
    assert len(refusals.rows) == 4
    assert {r["event_count"] for r in refusals.rows} == {3}
    assert refusals.total() == 12


def test_403s_past_the_budget_are_counted_not_dropped(client, refusals, same_minute):
    """100 refused requests from one account: the first 30 are rows of their own (with the patient), the other
    70 are counted in one "suppressed" row, so the trail still adds up to 100."""
    headers = _token("nurse.flood", "nurse")
    for i in range(100):
        assert client.get(f"/patients/p{i}/trust-scores", headers=headers).status_code == 403
    single = [r for r in refusals.rows if r["aggregate_key"] is None]
    [suppressed] = [r for r in refusals.rows if r["aggregate_key"]]
    assert len(single) == 30
    assert [r["patient_id_accessed"] for r in single] == [f"p{i}" for i in range(30)]
    assert {r["action"] for r in refusals.rows} == {"access_denied"}
    assert suppressed["event_count"] == 70
    assert suppressed["patient_id_accessed"] is None
    assert suppressed["details"] == {"outcome": "denied", "status": 403, "method": "GET", "aggregate": "suppressed",
                                     "window_start": "2026-11-28T10:15Z", "budget": 30}
    assert refusals.total("access_denied") == 100


def test_the_budget_is_per_identity(client, refusals, same_minute):
    """One account over its budget does not cost another account (or an anonymous caller) its rows."""
    flooder, other = _token("nurse.flood", "nurse"), _token("nurse.other", "nurse")
    for _ in range(40):
        client.get("/patients/p1/trust-scores", headers=flooder)
    assert client.get("/patients/p2/trust-scores", headers=other).status_code == 403
    assert client.get("/stats").status_code == 401
    rows = {(r["username"], r["aggregate_key"] is None): r for r in refusals.rows}
    assert rows[("nurse.flood", False)]["event_count"] == 10
    assert rows[("nurse.other", True)]["patient_id_accessed"] == "p2"
    assert rows[("anonymous", True)]["action"] == "access_unauthenticated"
    assert refusals.total() == 42


def test_the_budget_is_shared_across_refusal_kinds(client, refusals, same_minute, monkeypatch):
    """401, 403, 404 and 422 all draw on one budget per identity; each suppressed row keeps its own status."""
    monkeypatch.setattr(audit_store.get_settings(), "audit_refusal_budget_per_minute", 2)
    headers = _token("dr.mixed", "physician")
    with patch("app.main.get_patient_detail", new=AsyncMock(return_value=None)):
        for _ in range(3):
            assert client.get("/patients/nobody", headers=headers).status_code == 404
            assert client.post("/patients/p1/feedback", headers=headers, json={}).status_code == 422
    single = [r for r in refusals.rows if r["aggregate_key"] is None]
    suppressed = {r["details"]["status"]: r["event_count"] for r in refusals.rows if r["aggregate_key"]}
    assert len(single) == 2
    assert suppressed == {404: 2, 422: 2}
    assert refusals.total() == 6


def test_unmatched_paths_do_not_make_a_row_per_path(client, refusals, same_minute):
    """404s on made-up paths are refused requests like any other: the raw path is never stored (the caller wrote
    it), so they share one route name and the budget bounds them."""
    headers = _token("dr.prober", "physician")
    for i in range(50):
        assert client.get(f"/patients/p{i}/x-{'z' * 300}", headers=headers).status_code == 404
    assert {r["resource"] for r in refusals.rows} == {"/patients (no matching route)"}
    assert len(refusals.rows) == 31 and refusals.total("access_not_found") == 50
    assert "zzz" not in repr(refusals.rows)


def test_server_errors_stay_one_row_each(refusals, same_minute):
    async def fail():
        for _ in range(40):
            await audit_store.record_refusal(username="dr.x", role="physician", method="GET", route="/stats",
                                             patient_id=None, status=500, ip="10.0.0.1", user_agent="ua")
    asyncio.run(fail())
    assert len(refusals.rows) == 40
    assert {(r["action"], r["aggregate_key"]) for r in refusals.rows} == {("access_error", None)}


def test_normal_traffic_is_unchanged(client, physician_token, nurse_token, refusals, same_minute):
    """A few refusals and ordinary reads: one row per request, as before, and nothing aggregated."""
    with patch("app.main.get_dashboard_stats", new=AsyncMock(return_value={})), \
            patch("app.main.log_audit", new=AsyncMock()) as audit:
        for _ in range(5):
            assert client.get("/stats", headers=auth_header(physician_token)).status_code == 200
        for i in range(3):
            assert client.get(f"/patients/p{i}/trust-scores", headers=auth_header(nurse_token)).status_code == 403
    assert audit.await_count == 5
    assert [r["patient_id_accessed"] for r in refusals.rows] == ["p0", "p1", "p2"]
    assert all(r["event_count"] == 1 and r["aggregate_key"] is None for r in refusals.rows)


def test_identity_and_window():
    assert audit_store.identity_of("dr.patel", "10.0.0.1") == "user:dr.patel"
    assert audit_store.identity_of("anonymous", "10.0.0.1") == "anonymous:10.0.0.1"
    assert audit_store.window_of(datetime(2026, 11, 28, 10, 15, 59, 999, tzinfo=UTC)) == datetime(2026, 11, 28, 10, 15)
