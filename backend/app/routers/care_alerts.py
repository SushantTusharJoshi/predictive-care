"""Care-team alerts (FR-3.3.4; rules in app/services/care_alerts.py, storage in app/data/models_care_alerts.py).

    GET  /care-alerts                    physician, nurse, coordinator: open alerts routed to the caller's role for
                                         patients on the caller's care team; admin: every alert, by MRN only
    POST /care-alerts/{id}/acknowledge   the routed care-team member marks an alert seen (acknowledge_alerts;
                                         never a shared demo login)
    POST /ops/alerts/evaluate            machine token: score the live population, store new alerts (idempotent)

What each role sees in an alert follows its patient view (services/visibility.py): the nurse and physician see the
patient's name, the model scores behind a risk alert and the medication of an outreach item; the coordinator sees
the name and the level change only (no scores, no medication); the admin sees the MRN, the level change and the
scores, never a name or a medication. Every list and acknowledgement writes an audit row, and each sweep writes
one summary row (patients per level, changes, alerts created by kind).
Alerts inform; they never schedule, approve or change anything.
"""
import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request

import app.data.models_care_alerts  # noqa: F401  (creates the alert tables at init_db)
from app.data.database_pg import log_audit
from app.services import auth
from app.services import care_alerts as rules
from app.services.rate_limit import READ, limiter

logger = logging.getLogger(__name__)

router = APIRouter(tags=["care-alerts"])

MAX_LIMIT = 200


class AlertStore:
    """What the routes need from storage (app.data.models_care_alerts.SqlAlertStore on Postgres)."""
    def care_team_patients(self) -> set[str]: ...
    def states(self) -> dict[str, dict]: ...
    def apply_level(self, patient_id, previous, level, model_version, alert) -> bool: ...
    def data_anchor(self): ...
    def missed_runs(self, patient_ids: list[str]) -> list[dict]: ...
    def outreach_baselined(self) -> set[str]: ...
    def mark_baselined(self, patient_ids: list[str]) -> None: ...
    def mark_seen(self, patient_id: str, dedupe_key: str) -> None: ...
    def add_alert(self, patient_id: str, alert: dict) -> bool: ...
    async def list_for(self, *, username, role, all_patients, limit, include_acknowledged) -> list[dict]: ...
    async def acknowledge(self, alert_id: int, *, username: str, role: str) -> dict | None: ...


_store: AlertStore | None = None


def set_alert_store(store: AlertStore | None) -> None:
    global _store
    _store = store


def get_alert_store() -> AlertStore:
    global _store
    if _store is None:
        from app.data.models_care_alerts import SqlAlertStore
        _store = SqlAlertStore()
    return _store


def _when(value) -> str | None:
    return value.isoformat() if value is not None else None


def shape(alert: dict, role: str) -> dict:
    """One alert as `role` may see it."""
    details = alert.get("details") or {}
    out = {"id": alert["id"], "kind": alert["kind"], "severity": alert["severity"],
           "route_role": alert["route_role"], "immediate": bool(details.get("immediate")),
           "created_at": _when(alert.get("created_at")), "acknowledged": alert.get("acknowledged_at") is not None,
           "acknowledged_at": _when(alert.get("acknowledged_at"))}
    risk = {k: details.get(k) for k in ("from_level", "to_level")} if alert["kind"] == "risk_change" else {}
    if role == "admin":
        out["mrn"] = alert.get("mrn")
        out["details"] = {**risk, "reasons": details.get("reasons", [])} if risk else \
            {"missed_in_a_row": details.get("missed_in_a_row")}
        return out
    out.update({"patient_id": alert["patient_id"], "mrn": alert.get("mrn"),
                "name": " ".join(p for p in (alert.get("first_name"), alert.get("last_name")) if p) or None})
    if role == "coordinator":
        out["details"] = risk
    elif alert["kind"] == "risk_change":
        out["details"] = {**risk, "reasons": details.get("reasons", [])}
    else:
        out["details"] = {k: details.get(k) for k in ("medication", "missed_in_a_row", "first_missed")}
    out["acknowledged_by"] = alert.get("acknowledged_by")
    return out


viewers = auth.require_role(auth.roles_with("view_alerts"))
actors = auth.require_role(auth.roles_with("acknowledge_alerts"), permission="acknowledge_alerts")


@router.get("/care-alerts")
@limiter.limit(READ)
async def list_alerts(request: Request, include_acknowledged: bool = False,
                      limit: int = Query(100, ge=1, le=MAX_LIMIT), user: dict = Depends(viewers)):
    role = user["role"]
    rows = await get_alert_store().list_for(username=user["username"], role=role, all_patients=role == "admin",
                                            limit=limit, include_acknowledged=include_acknowledged)
    alerts = [shape(a, role) for a in rows]
    # highest severity first, immediate on top, then newest (the store returns newest first)
    order = {"high": 0, "moderate": 1, "low": 2}
    alerts.sort(key=lambda a: (a["acknowledged"], not a["immediate"], order.get(a["severity"], 3)))
    await log_audit(user["username"], role, "view_care_alerts", "care-alerts",
                    details={"rows_returned": len(alerts)})
    return {"alerts": alerts, "role": role, "deidentified": role == "admin",
            "routing": {"low": rules.ROUTE["low"], "moderate": rules.ROUTE["moderate"],
                        "high": rules.ROUTE["high"], "missed_doses": rules.OUTREACH_ROLE}}


@router.post("/care-alerts/{alert_id}/acknowledge")
@limiter.limit("20/minute")
async def acknowledge(request: Request, alert_id: int, user: dict = Depends(actors)):
    # the public demo logins are shared, so one visitor must not mark an alert seen for everyone
    if auth.is_demo_login(user["username"]):
        raise HTTPException(403, "Demo accounts cannot mark alerts as seen.")
    done = await get_alert_store().acknowledge(alert_id, username=user["username"], role=user["role"])
    if not done:
        # the same answer for an unknown alert, one routed elsewhere, one outside the care team, or one already seen
        raise HTTPException(404, "Alert not found")
    await log_audit(user["username"], user["role"], "acknowledge_care_alert", "care-alerts",
                    patient_id=done["patient_id"], details={"status": "acknowledged"})
    return {"id": done["id"], "acknowledged": True}


async def evaluate(assessments: dict, model_version: str | None, ops: dict) -> dict:
    """Run the sweep in a worker thread (sync engine), then write one summary audit row for the whole run:
    patients per level, level changes, first sightings and alerts created by kind. Each alert row keeps who
    acknowledged it (acknowledged_by), and every list and acknowledgement has its own audit row."""
    result = await asyncio.to_thread(rules.sweep, get_alert_store(), assessments, model_version)
    by_kind: dict[str, int] = {}
    for a in result["created"]:
        key = f"{a['kind']}:{a['severity']}"
        by_kind[key] = by_kind.get(key, 0) + 1
    summary = {"assessed": result["assessed"], "levels": result["levels"], "level_changes": result["level_changes"],
               "first_seen": result["first_seen"], "outreach_recorded_silently": result["outreach_recorded_silently"],
               "created": len(result["created"]), "by_kind": by_kind,
               "model_version": model_version}
    await log_audit(ops["username"], ops["role"], "evaluate_care_alerts", "ops/alerts",
                    details={"rows_returned": summary["created"], "model_version": model_version,
                             "levels": result["levels"], "by_kind": by_kind,
                             "level_changes": result["level_changes"], "first_seen": result["first_seen"]})
    return summary
