"""FR-3.3.5 caregiver and family portal routes.

    GET  /patients/me/caregivers                  patient: its own caregiver links (address, status, dates, and
                                                  revoked_by once a link ended) and whether it may change them (a
                                                  demo patient only looks)
    POST /patients/me/caregivers                  real patient: invite a caregiver by email
    POST /patients/me/caregivers/{id}/revoke      real patient: end one of its own links (pending or active)
    POST /auth/caregiver-invites/accept           public: token and password; links the caregiver, once
    GET  /patients/me/caregiving                  caregiver: the patients whose active link names it (first name only)
                                                  and whether it may end a link (a demo caregiver only looks)
    POST /patients/me/caregiving/{id}/end         real caregiver: end one of its own active links
    GET  /patients/{patient_id}/caregiver-summary caregiver with an active link to that patient: upcoming reminders,
                                                  adherence rates and approved upcoming visits. Nothing else.
    GET  /caregiver-links                         admin: every link, de-identified (MRN and a masked address)
    POST /caregiver-links/{id}/revoke             real admin: end any link

Caregivers are not staff: they sign in with a password like patients, with no two-factor step. The caregiver role
has no patient scope in app/services/visibility.py, so every other patient route answers 403 to it
(tests/test_caregivers.py walks every route). The link is checked on every request, so a revoke takes effect on the
caregiver's next request. Every invite, accept, revoke, end and caregiver read writes an audit row; audit details and log
lines carry the link id and an email_ref pseudonym, never an address, a name or a medication.

Paths that read patient data are under /patients, so the audit middleware in main.py also records refused and failed
calls. The accept route is under /auth, so a 422 never echoes the token or the password (CREDENTIAL_PATHS in main.py).
"""
import logging
import os

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

import app.data.models_caregivers  # noqa: F401  (creates caregiver_accounts and caregiver_links at init_db)
from app.data import database_pg as db
from app.services import auth
from app.services import visibility as vis
from app.services.auth import pwd_ctx, require_role, roles_with
from app.services.caregivers import (
    CaregiverService,
    InviteInputError,
    InviteRateLimited,
    SenderMissing,
)
from app.services.email_sender import EmailConfigError, sender_from_env
from app.services.rate_limit import READ, SENSITIVE, WRITE, client_ip, ip_key, limiter
from app.services.staff_invites import MIN_PASSWORD_LEN

logger = logging.getLogger(__name__)

router = APIRouter(tags=["caregivers"])

DEFAULT_ACCEPT_URL = "http://localhost:3000/caregiver/accept"
INVITE_MESSAGE = "If this address can be invited, an invitation is on its way. It works once, for 72 hours."
INVALID_MESSAGE = "This invitation is invalid or has expired. Ask the patient for a new one."
WRONG_PASSWORD = ("This address already has a caregiver account. Enter that account's password to add this "
                  "patient.")
FORBIDDEN = "Your role is not authorized for this action"
NOT_VISIBLE = "This patient is not visible to your account"
NOT_YOUR_LINK = "This access is not yours or has already ended"
MAX_PASSWORD_BYTES = 72  # bcrypt reads at most 72 bytes

_service: CaregiverService | None = None


def set_caregiver_service(service: CaregiverService | None) -> None:
    global _service
    _service = service


def build_default_service() -> CaregiverService:
    from app.data.models_caregivers import SqlCaregiverStore

    try:
        sender = sender_from_env()
    except EmailConfigError as exc:
        logger.error("Caregiver invitations cannot be sent: %s", exc)
        sender = None
    return CaregiverService(store=SqlCaregiverStore(), sender=sender,
                            accept_url=os.getenv("CAREGIVER_INVITE_URL", DEFAULT_ACCEPT_URL))


def get_caregiver_service() -> CaregiverService:
    global _service
    if _service is None:
        _service = build_default_service()
    return _service


patient_reader = require_role(roles_with("manage_caregivers"))
patient_manager = require_role(roles_with("manage_caregivers"), permission="manage_caregivers")
caregiver_only = require_role(roles_with("view_caregiver_summary"), permission="view_caregiver_summary")
admin_reader = require_role(roles_with("revoke_caregiver_links"))
admin_revoker = require_role(roles_with("revoke_caregiver_links"), permission="revoke_caregiver_links")


def _is_demo_login(user: dict) -> bool:
    """A public demo login: it may look but never send mail or end a link (its password is public)."""
    return auth.is_demo_login(user["username"])


class InviteBody(BaseModel):
    email: str = Field(max_length=254)


class AcceptBody(BaseModel):
    # Checked in the route, not by field constraints, so neither value comes back in an error body
    token: str = Field(repr=False)
    password: str = Field(repr=False)


def password_problem(password: str) -> str | None:
    if len(password) < MIN_PASSWORD_LEN:
        return f"Use at least {MIN_PASSWORD_LEN} characters."
    if len(password.encode()) > MAX_PASSWORD_BYTES:
        return f"Use at most {MAX_PASSWORD_BYTES} bytes."
    if not password.strip():
        return "The password cannot be blank."
    return None


# --- the patient's side ---

@router.get("/patients/me/caregivers")
@limiter.limit(READ)
async def list_my_caregivers(request: Request, user: dict = Depends(patient_reader),
                             service: CaregiverService = Depends(get_caregiver_service)):
    patient_id = await vis.own_patient_id(user)
    await service.ensure_demo(user["username"])
    can_manage = not _is_demo_login(user)
    links = await service.links_for_patient(patient_id, full_email=can_manage)
    await db.log_audit(user["username"], user["role"], "list_caregivers", patient_id, patient_id=patient_id,
                       details={"rows_returned": len(links)})
    return {"caregivers": links, "can_manage": can_manage}


@router.post("/patients/me/caregivers", status_code=202)
@limiter.limit(SENSITIVE)
async def invite_caregiver(request: Request, body: InviteBody, user: dict = Depends(patient_manager),
                           service: CaregiverService = Depends(get_caregiver_service)):
    if _is_demo_login(user):
        raise HTTPException(403, FORBIDDEN)
    patient_id = await vis.own_patient_id(user)
    try:
        result = await service.invite(user["username"], patient_id, body.email)
    except InviteInputError as exc:
        return JSONResponse(status_code=400, content={"status": "invalid", "message": str(exc)})
    except InviteRateLimited:
        return JSONResponse(status_code=429, content={"status": "rate_limited",
                                                      "message": "Too many invitations. Try again later."})
    except SenderMissing:
        return JSONResponse(status_code=503, content={"status": "unavailable",
                                                      "message": "Invitations cannot be sent right now."})
    await db.log_audit(user["username"], user["role"], "invite_caregiver", patient_id, patient_id=patient_id,
                       details=result.audit())
    if result.status == "send_failed":
        return JSONResponse(status_code=503, content={"status": "unavailable",
                                                      "message": "The invitation could not be sent. Try again later."})
    content = {"status": "accepted", "message": INVITE_MESSAGE}
    if result.invite_link:
        content["invite_link"] = result.invite_link
    return content


@router.post("/patients/me/caregivers/{link_id}/revoke")
@limiter.limit(WRITE)
async def revoke_my_caregiver(request: Request, link_id: str, user: dict = Depends(patient_manager),
                              service: CaregiverService = Depends(get_caregiver_service)):
    if _is_demo_login(user):
        raise HTTPException(403, FORBIDDEN)
    patient_id = await vis.own_patient_id(user)
    result = await service.revoke_by_patient(patient_id, link_id)
    if not result.ok:
        return JSONResponse(status_code=404, content={"status": "not_found",
                                                      "message": "No caregiver link of yours has this id."})
    await db.log_audit(user["username"], user["role"], "revoke_caregiver", patient_id, patient_id=patient_id,
                       details=result.audit())
    return {"status": "revoked", "id": result.link_id}


# --- accepting an invitation (public) ---

@router.post("/auth/caregiver-invites/accept")
@limiter.limit(SENSITIVE, key_func=ip_key)
async def accept_caregiver_invite(body: AcceptBody, request: Request,
                                  service: CaregiverService = Depends(get_caregiver_service)):
    if not service.accept_allowed(client_ip(request)):
        return JSONResponse(status_code=429, content={"status": "rate_limited",
                                                      "message": "Too many attempts. Try again later."})
    problem = password_problem(body.password)
    if problem:
        return JSONResponse(status_code=422, content={"status": "weak_password", "message": problem})
    if len(body.token) > 128:
        return JSONResponse(status_code=400, content={"status": "invalid_or_expired", "message": INVALID_MESSAGE})
    result = await service.accept(body.token, body.password, pwd_ctx.hash, pwd_ctx.verify,
                                  failures=auth.login_failures)
    if not result.ok:
        # a failed accept is audited too, so guessing shows: the outcome, and the link id and email pseudonym when the
        # token matched a link; never the token or the password
        await db.log_audit("anonymous", "caregiver", "accept_caregiver_invite_failed", "auth/caregiver-invites",
                           details={"outcome": result.status,
                                    **{k: v for k, v in result.audit().items() if k not in ("ok", "status")}})
    if result.status == "rate_limited":
        return JSONResponse(status_code=429, content={"status": "rate_limited",
                                                      "message": "Too many attempts. Try again later."})
    if result.status == "wrong_password":
        return JSONResponse(status_code=400, content={"status": "wrong_password", "message": WRONG_PASSWORD})
    if not result.ok:
        return JSONResponse(status_code=400, content={"status": "invalid_or_expired", "message": INVALID_MESSAGE})
    await db.log_audit(result.username or "", "caregiver", "accept_caregiver_invite", result.patient_id or "",
                       patient_id=result.patient_id, details=result.audit())
    return {"status": result.status, "username": result.username,
            "message": "You are linked. Sign in with your email address and your password."}


# --- the caregiver's side ---

@router.get("/patients/me/caregiving")
@limiter.limit(READ)
async def my_caregiving(request: Request, user: dict = Depends(caregiver_only),
                        service: CaregiverService = Depends(get_caregiver_service)):
    await service.ensure_demo(user["username"])
    rows = await service.store.active_patients(user["username"])
    await db.log_audit(user["username"], user["role"], "view_caregiver_patients", "patients/me/caregiving",
                       details={"rows_returned": len(rows)})
    return {"patients": rows, "can_end": not _is_demo_login(user)}


@router.post("/patients/me/caregiving/{link_id}/end")
@limiter.limit(WRITE)
async def end_my_caregiving(request: Request, link_id: str, user: dict = Depends(caregiver_only),
                            service: CaregiverService = Depends(get_caregiver_service)):
    # DECISION: the demo caregiver's password is public, so it may not end the demo link
    if _is_demo_login(user):
        raise HTTPException(403, FORBIDDEN)
    result = await service.revoke_by_caregiver(user["username"], link_id)
    if not result.ok:
        # one answer for an unknown id, another caregiver's link, a pending one and one already ended: a 403 like
        # every other caregiver refusal, and it never says whether the id exists
        raise HTTPException(403, NOT_YOUR_LINK)
    await db.log_audit(user["username"], user["role"], "end_caregiver_link", result.patient_id or "",
                       patient_id=result.patient_id, details=result.audit())
    return {"status": "ended", "id": result.link_id}


@router.get("/patients/{patient_id}/caregiver-summary")
@limiter.limit(READ)
async def caregiver_summary(request: Request, patient_id: str, user: dict = Depends(caregiver_only),
                            service: CaregiverService = Depends(get_caregiver_service)):
    from app.data.models_caregivers import caregiver_summary as read_summary

    await service.ensure_demo(user["username"])
    # DECISION: an active consent record names this caregiver for this patient; read on every request, so a revoke
    # takes effect at once. Unknown patients get the same 403.
    if not await service.store.is_linked(user["username"], patient_id):
        raise HTTPException(403, NOT_VISIBLE)
    summary = await read_summary(patient_id)
    await db.log_audit(user["username"], user["role"], "view_caregiver_summary", patient_id, patient_id=patient_id,
                       details={"rows_returned": len(summary["reminders"]) + len(summary["upcoming_visits"])})
    return {"patient_id": patient_id, **summary}


# --- the admin's side (de-identified) ---

@router.get("/caregiver-links")
@limiter.limit(READ)
async def list_caregiver_links(request: Request, user: dict = Depends(admin_reader),
                               service: CaregiverService = Depends(get_caregiver_service)):
    links = await service.links_for_admin()
    await db.log_audit(user["username"], user["role"], "list_caregiver_links", "caregiver-links",
                       details={"rows_returned": len(links)})
    return {"links": links, "can_revoke": not _is_demo_login(user)}


@router.post("/caregiver-links/{link_id}/revoke")
@limiter.limit(WRITE)
async def admin_revoke_caregiver_link(request: Request, link_id: str, user: dict = Depends(admin_revoker),
                                      service: CaregiverService = Depends(get_caregiver_service)):
    if _is_demo_login(user):
        raise HTTPException(403, FORBIDDEN)
    result = await service.revoke_by_admin(link_id)
    if not result.ok:
        return JSONResponse(status_code=404, content={"status": "not_found",
                                                      "message": "No caregiver link has this id."})
    await db.log_audit(user["username"], user["role"], "revoke_caregiver", result.patient_id or "",
                       patient_id=result.patient_id, details=result.audit())
    return {"status": "revoked", "id": result.link_id}
