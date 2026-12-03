"""Notification routes.

    POST /ops/notify                     run send_due_notifications(now); machine token (OPS_TOKEN), like /ops/drift.
                                         Also deletes demo sign-in emails older than 90 days (app.routers.demo_leads)
    GET  /notifications/preferences      the patient's own email preferences
    PUT  /notifications/preferences      change them (appointment_emails, dose_emails)
    POST /notifications/unsubscribe      {token} from an email link; a button press on the web page sends it,
                                         so a mail scanner that opens the link changes nothing

The service is built on first use from the environment (Postgres stores, EMAIL_PROVIDER sender,
NOTIFY_DAILY_CAP, NOTIFY_TIMEZONE, NOTIFY_DOSE_TIERS, NOTIFY_APP_URL, NOTIFY_SIGNING_KEY or JWT_SECRET).
"""
import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

import app.data.models_notifications  # noqa: F401  (creates the notification tables at init_db)
from app.routers.demo_leads import purge_expired
from app.services import visibility as vis
from app.services.auth import require_ops_token, require_role
from app.services.email_sender import sender_from_env
from app.services.notifications import (
    NotificationService,
    Preferences,
    app_url_from_env,
    daily_cap,
    dose_tiers_enabled,
    notify_timezone,
    signer_from_env,
)
from app.services.rate_limit import READ, SENSITIVE, WRITE, client_ip, ip_key, limiter

logger = logging.getLogger(__name__)

router = APIRouter(tags=["notifications"])

UNSUBSCRIBE_INVALID = "This unsubscribe link is not valid. Sign in to change your email settings."

_service: NotificationService | None = None


def set_notification_service(service: NotificationService | None) -> None:
    global _service
    _service = service


def build_default_service() -> NotificationService:
    from app.data.notifications_store import SqlNotificationLog, SqlNotificationSource, SqlPreferenceStore

    return NotificationService(source=SqlNotificationSource(), log=SqlNotificationLog(),
                               preferences=SqlPreferenceStore(), sender=sender_from_env(),
                               signer=signer_from_env(), app_url=app_url_from_env(),
                               cap=daily_cap(), tz=notify_timezone(), tiers=dose_tiers_enabled())


def get_notification_service() -> NotificationService:
    global _service
    if _service is None:
        _service = build_default_service()
    return _service


async def _audit(user: dict, action: str, resource: str, patient_id: str | None = None,
                 details: dict | None = None, ip: str = "") -> None:
    from app.data.database_pg import log_audit

    try:
        await log_audit(user["username"], user["role"], action, resource, patient_id=patient_id,
                        details=details or {}, ip=ip)
    except Exception as exc:
        logger.warning("notifications audit write failed error=%s", type(exc).__name__)


def _prefs_body(p: Preferences) -> dict:
    return {"appointment_emails": p.appointment_emails, "dose_emails": p.dose_emails}


@router.post("/ops/notify")
@limiter.limit(SENSITIVE)
async def ops_notify(request: Request, ops=Depends(require_ops_token),
                     service: NotificationService = Depends(get_notification_service)):
    """Send the reminders that are due now. Safe to call repeatedly: each reminder goes out once."""
    report = (await service.send_due_notifications(datetime.now(UTC))).as_dict()
    # the scheduled run also deletes demo sign-in emails past their 90 days (app/routers/demo_leads.py)
    deleted = await purge_expired()
    await _audit(ops, "send_notifications", "ops/notify", details={**report, "demo_leads_deleted": deleted})
    return report


patient_only = require_role(["patient"])


@router.get("/notifications/preferences")
@limiter.limit(READ)
async def get_preferences(request: Request, user=Depends(patient_only),
                          service: NotificationService = Depends(get_notification_service)):
    patient_id = await vis.own_patient_id(user)
    prefs = await service.preferences.get(patient_id)
    await _audit(user, "view_notification_preferences", "notifications/preferences", patient_id=patient_id)
    return _prefs_body(prefs)


class PreferencesBody(BaseModel):
    appointment_emails: bool | None = None
    dose_emails: bool | None = None


@router.put("/notifications/preferences")
@limiter.limit(WRITE)
async def put_preferences(body: PreferencesBody, request: Request, user=Depends(patient_only),
                          service: NotificationService = Depends(get_notification_service)):
    patient_id = await vis.own_patient_id(user)
    prefs = await service.preferences.update(patient_id, appointment_emails=body.appointment_emails,
                                             dose_emails=body.dose_emails)
    await _audit(user, "update_notification_preferences", "notifications/preferences", patient_id=patient_id,
                 details=_prefs_body(prefs))
    return _prefs_body(prefs)


class UnsubscribeBody(BaseModel):
    token: str = Field(min_length=1, max_length=512)


@router.post("/notifications/unsubscribe")
@limiter.limit(WRITE, key_func=ip_key)
async def unsubscribe(body: UnsubscribeBody, request: Request,
                      service: NotificationService = Depends(get_notification_service)):
    verified = service.signer.verify(body.token)
    if verified is None:
        return JSONResponse(status_code=400, content={"status": "invalid", "message": UNSUBSCRIBE_INVALID})
    patient_id, kind = verified
    changes = {"appointment_emails": False} if kind == "appointment" else \
        {"dose_emails": False} if kind == "dose" else {"appointment_emails": False, "dose_emails": False}
    await service.preferences.update(patient_id, **changes)
    await _audit({"username": "unsubscribe-link", "role": ""}, "unsubscribe_notifications",
                 "notifications/unsubscribe", patient_id=patient_id, details={"kind": kind},
                 ip=client_ip(request))
    label = {"appointment": "visit reminder", "dose": "dose reminder"}.get(kind, "reminder")
    return {"status": "unsubscribed", "kind": kind, "message": f"You will not get {label} emails any more."}
