"""Staff invitation routes.

    POST /staff/invites              real admin (invite_staff): email, role, optional care-team MRNs / same_team_as
    GET  /staff/invites              admin, the demo admin included: masked email, role, status, MRNs
    POST /staff/invites/{id}/revoke  real admin: a pending invite only
    POST /staff/invites/accept       public: token and password; creates the staff login with the invited role

    GET  /staff/care-team-requests                 physician: copied-team patients waiting for its decision
    POST /staff/care-team-requests/{id}/confirm    real physician on that patient's care team: grant them
    POST /staff/care-team-requests/{id}/decline    real physician on that patient's care team: refuse them

An invite with same_team_as does not copy that team's patients at accept: they wait in care_team_requests until a
physician on each patient's care team confirms or declines (security review L-9), and every decision is audited.
A demo physician may list the requests (the new account's email masked) but not decide them: its login is
public, so a decision from it would prove nothing. The admin has no confirm_care_team permission (403).

The service is built on first use (Postgres stores, sender from EMAIL_PROVIDER, link base from
STAFF_INVITE_URL). A bad email configuration answers 503 and logs the variable names only.

Responses and audit rows never carry the token, the password or the full invitee address: the create
response is the same for a new address and one that already has an account or a pending invite, and
/accept answers one generic 400 for an unknown, used, revoked or expired token. With EMAIL_PROVIDER=console
(the demo) the create response carries invite_link so the admin can copy it from the screen.

A real admin is a configured login from AUTH_USERS with the admin role, or an invited staff account whose stored
role is admin (none today: admin is not invitable). A demo session may open the invite screen but gets the same
403 as any other refused role on create and revoke, so the public demo cannot create real logins or send mail.
"""
import asyncio
import logging
import os

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

import app.data.models_staff  # noqa: F401  (creates staff_invites and staff_accounts at init_db)
from app.data import database_pg as db
from app.services.auth import require_role, roles_with
from app.services.email_sender import EmailConfigError, sender_from_env
from app.services.onboarding import MAX_EMAIL_LEN
from app.services.rate_limit import READ, SENSITIVE, WRITE, client_ip, ip_key, limiter
from app.services.staff_invites import (
    INVITABLE_ROLES,
    MAX_CARE_TEAM_MRNS,
    MIN_PASSWORD_LEN,
    InviteInputError,
    InviteRateLimited,
    StaffInviteService,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/staff/invites", tags=["staff-invites"])
team_router = APIRouter(prefix="/staff/care-team-requests", tags=["staff-invites"])

DEFAULT_ACCEPT_URL = "http://localhost:3000/invite/accept"
CREATE_MESSAGE = "If this address can be invited, an invitation is on its way. It works once, for 48 hours."
INVALID_MESSAGE = "This invitation is invalid or has expired. Ask your administrator for a new one."
MAX_PASSWORD_BYTES = 72  # bcrypt reads at most 72 bytes

_service: StaffInviteService | None = None


def set_staff_invite_service(service: StaffInviteService | None) -> None:
    global _service
    _service = service


def build_default_service() -> StaffInviteService:
    from app.data.models_staff import SqlInviteStore, SqlStaffDirectory

    return StaffInviteService(store=SqlInviteStore(), directory=SqlStaffDirectory(), sender=sender_from_env(),
                              accept_url=os.getenv("STAFF_INVITE_URL", DEFAULT_ACCEPT_URL))


def get_staff_invite_service() -> StaffInviteService:
    global _service
    if _service is None:
        try:
            _service = build_default_service()
        except EmailConfigError as exc:
            logger.error("Staff invitations disabled: %s", exc)
            raise HTTPException(status_code=503, detail="Staff invitations are not configured") from None
    return _service


admin_only = require_role(roles_with("invite_staff"), permission="invite_staff")
FORBIDDEN = "Your role is not authorized for this action"


async def _require_real_admin(user: dict, service: StaffInviteService) -> None:
    """403 unless the caller is a real admin: not a demo login, and admin in AUTH_USERS or in staff_accounts."""
    from app.services.auth import USERS

    name = user["username"]
    if name in USERS:
        real = not USERS[name].get("demo") and USERS[name]["role"] == "admin"
    else:
        real = await service.directory.staff_role(name) == "admin"
    if not real:
        raise HTTPException(status_code=403, detail=FORBIDDEN)


def _is_demo_login(user: dict) -> bool:
    from app.services.auth import USERS

    return bool(USERS.get(user["username"], {}).get("demo"))


class InviteBody(BaseModel):
    email: str = Field(min_length=3, max_length=MAX_EMAIL_LEN)
    role: str
    care_team_mrns: list[str] = Field(default_factory=list, max_length=MAX_CARE_TEAM_MRNS)
    same_team_as: str | None = Field(default=None, max_length=254)

    @field_validator("role")
    @classmethod
    def _invitable(cls, v: str) -> str:
        if v not in INVITABLE_ROLES:
            raise ValueError("role must be physician, nurse, pharmacist or coordinator")
        return v

    @field_validator("care_team_mrns")
    @classmethod
    def _short_mrns(cls, v: list[str]) -> list[str]:
        if any(len(m) > 32 for m in v):
            raise ValueError("an MRN is at most 32 characters")
        return v


class AcceptBody(BaseModel):
    # Checked in the route, not by field constraints: a validation error body echoes its input,
    # and neither the token nor the password may come back in a response.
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


@router.post("", status_code=202)
@limiter.limit(SENSITIVE)
async def create_invite(request: Request, body: InviteBody, user: dict = Depends(admin_only),
                        service: StaffInviteService = Depends(get_staff_invite_service)):
    await _require_real_admin(user, service)
    try:
        result = await service.create_invite(user["username"], body.email, body.role, body.care_team_mrns,
                                             body.same_team_as)
    except InviteInputError as exc:
        return JSONResponse(status_code=400, content={"status": "invalid", "message": str(exc)})
    except InviteRateLimited:
        return JSONResponse(status_code=429, content={"status": "rate_limited",
                                                      "message": "Too many invitations. Try again later."})
    await db.log_audit(user["username"], user["role"], "invite_staff", "staff/invites", details=result.audit())
    if result.status == "send_failed":
        return JSONResponse(status_code=503, content={"status": "unavailable",
                                                      "message": "The invitation could not be sent. Try again later.",
                                                      "invite_id": result.invite_id})
    content = {"status": "accepted", "message": CREATE_MESSAGE, "invite_id": result.invite_id}
    if result.invite_link:
        content["invite_link"] = result.invite_link
    return content


@router.get("")
@limiter.limit(READ)
async def list_invites(request: Request, user: dict = Depends(admin_only),
                       service: StaffInviteService = Depends(get_staff_invite_service)):
    invites = await service.list_invites()
    await db.log_audit(user["username"], user["role"], "list_staff_invites", "staff/invites",
                       details={"count": len(invites)})
    # can_send: whether create and revoke would be allowed (the demo admin may only look), so the screen
    # can leave those controls out instead of showing a 403 after a press
    try:
        await _require_real_admin(user, service)
        can_send = True
    except HTTPException:
        can_send = False
    return {"invites": invites, "roles": list(INVITABLE_ROLES), "can_send": can_send}


@router.post("/accept")
@limiter.limit(SENSITIVE, key_func=ip_key)
async def accept_invite(body: AcceptBody, request: Request,
                        service: StaffInviteService = Depends(get_staff_invite_service)):
    from app.services.auth import pwd_ctx

    if not service.accept_allowed(client_ip(request)):
        return JSONResponse(status_code=429, content={"status": "rate_limited",
                                                      "message": "Too many attempts. Try again later."})
    problem = password_problem(body.password)
    if problem:
        return JSONResponse(status_code=422, content={"status": "weak_password", "message": problem})
    if len(body.token) > 128:
        return JSONResponse(status_code=400, content={"status": "invalid_or_expired", "message": INVALID_MESSAGE})
    password_hash = await asyncio.to_thread(pwd_ctx.hash, body.password)
    result = await service.accept(body.token, password_hash)
    if not result.ok:
        return JSONResponse(status_code=400, content={"status": "invalid_or_expired", "message": INVALID_MESSAGE})
    await db.log_audit(result.username or "", result.role or "", "accept_staff_invite", "staff/invites",
                       details=result.audit())
    return {"status": "created", "username": result.username, "role": result.role,
            "message": "Your account is ready. Sign in with your email address and the password you chose."}


@router.post("/{invite_id}/revoke")
@limiter.limit(WRITE)
async def revoke_invite(request: Request, invite_id: str, user: dict = Depends(admin_only),
                        service: StaffInviteService = Depends(get_staff_invite_service)):
    await _require_real_admin(user, service)
    result = await service.revoke(invite_id)
    if not result.ok:
        return JSONResponse(status_code=404, content={"status": "not_pending",
                                                      "message": "No pending invitation has this id."})
    await db.log_audit(user["username"], user["role"], "revoke_staff_invite", "staff/invites",
                       details=result.audit())
    return {"status": "revoked", "invite_id": result.invite_id}


# --- L-9: a physician on the team confirms or declines a copied care team ---

team_reader = require_role(roles_with("confirm_care_team"))
team_decider = require_role(roles_with("confirm_care_team"), permission="confirm_care_team")


@team_router.get("")
@limiter.limit(READ)
async def list_team_requests(request: Request, user: dict = Depends(team_reader),
                             service: StaffInviteService = Depends(get_staff_invite_service)):
    can_decide = not _is_demo_login(user)
    requests = await service.pending_requests(user["username"], full_names=can_decide)
    await db.log_audit(user["username"], user["role"], "list_care_team_requests", "staff/care-team-requests",
                       details={"rows_returned": len(requests)})
    return {"requests": requests, "can_decide": can_decide}


async def _decide(user: dict, service: StaffInviteService, invite_id: str, confirm: bool):
    if _is_demo_login(user):
        raise HTTPException(status_code=403, detail=FORBIDDEN)
    result = await service.decide(user["username"], invite_id, confirm)
    if not result.ok:
        return JSONResponse(status_code=404, content={"status": "not_pending",
                                                      "message": "Nothing is waiting for your decision here."})
    action = "confirm_care_team" if confirm else "decline_care_team"
    await db.log_audit(user["username"], user["role"], action, "staff/care-team-requests", details=result.audit())
    return {"status": result.status, "invite_id": result.invite_id, "patient_count": result.care_team_count}


@team_router.post("/{invite_id}/confirm")
@limiter.limit(WRITE)
async def confirm_team_request(request: Request, invite_id: str, user: dict = Depends(team_decider),
                               service: StaffInviteService = Depends(get_staff_invite_service)):
    return await _decide(user, service, invite_id, confirm=True)


@team_router.post("/{invite_id}/decline")
@limiter.limit(WRITE)
async def decline_team_request(request: Request, invite_id: str, user: dict = Depends(team_decider),
                               service: StaffInviteService = Depends(get_staff_invite_service)):
    return await _decide(user, service, invite_id, confirm=False)
