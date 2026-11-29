"""Password reset routes: POST /auth/password-reset/request and POST /auth/password-reset/confirm.

/request answers 202 with the same body for every input (known, unknown, malformed or rate-limited
address, send failure): the work runs after the response, so neither the body nor the timing says
whether an account exists. /confirm answers one generic 400 for an unknown, used or expired token.

The credential write needs an account store that implements CredentialStore
(app.services.password_reset). Until one is registered, /request still answers 202 and sends nothing,
and /confirm answers 503. To wire it:

    from app.routers.password_reset import set_credential_store
    set_credential_store(<store with find_reset_account and update_password_hash>)

At startup (app.data.patient_accounts.wire_onboarding) that store is AccountCredentials over invited
staff accounts (staff_accounts) and patient sign-up accounts (patient_accounts): both reset through
these same two routes with the same answers. Demo logins are never resettable.

Audit rows (audit_log) carry email_ref / account_ref pseudonyms and the reset id: never the address,
the token or the password.
"""
import logging
import os

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

import app.data.models_notifications  # noqa: F401  (creates password_resets at init_db)
from app.services.email_sender import EmailConfigError, sender_from_env
from app.services.password_reset import CredentialStore, PasswordResetService, ResetResult
from app.services.rate_limit import SENSITIVE, client_ip, ip_key, limiter

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth/password-reset", tags=["password-reset"])

DEFAULT_RESET_URL = "http://localhost:3000/reset-password/confirm"
REQUEST_MESSAGE = "If an account uses this address, a reset link is on its way. It works once, for 30 minutes."
INVALID_MESSAGE = "This reset link is invalid or has expired. Ask for a new one."

_credentials: CredentialStore | None = None
_service: PasswordResetService | None = None


def set_credential_store(store: CredentialStore | None) -> None:
    """Register the account store whose passwords can be reset (None turns reset off)."""
    global _credentials, _service
    _credentials, _service = store, None


def set_password_reset_service(service: PasswordResetService | None) -> None:
    """Tests: use a fully built service."""
    global _service
    _service = service


def build_default_service(credentials: CredentialStore) -> PasswordResetService:
    """Postgres reset store, sender from EMAIL_PROVIDER, link base from PASSWORD_RESET_URL."""
    from app.data.notifications_store import SqlResetStore

    return PasswordResetService(store=SqlResetStore(), credentials=credentials, sender=sender_from_env(),
                                reset_url=os.getenv("PASSWORD_RESET_URL", DEFAULT_RESET_URL))


def current_service() -> PasswordResetService | None:
    global _service
    if _service is None and _credentials is not None:
        try:
            _service = build_default_service(_credentials)
        except EmailConfigError as exc:
            # a bad or missing EMAIL_PROVIDER: reset is off (request still answers 202, confirm 503)
            logger.error("Password reset disabled: %s", exc)
    return _service


async def _audit(action: str, result: ResetResult, ip: str) -> None:
    from app.data.database_pg import log_audit

    try:
        await log_audit("anonymous", "", action, "auth/password-reset", details=result.audit(), ip=ip)
    except Exception as exc:
        logger.warning("password_reset audit write failed error=%s", type(exc).__name__)


async def _request_in_background(service: PasswordResetService, email: str, ip: str) -> None:
    try:
        result = await service.request_reset(email, ip=ip)
    except Exception as exc:
        # The exception text may carry query parameters; only its class is logged.
        logger.warning("password_reset.request failed error=%s", type(exc).__name__)
        return
    await _audit("password_reset_request", result, ip)


class RequestBody(BaseModel):
    # Loose on purpose: a malformed address gets the same 202 as any other.
    email: str = Field(default="", max_length=320)


class ConfirmBody(BaseModel):
    token: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


def _ip(request: Request) -> str:
    return client_ip(request)


@router.post("/request", status_code=202)
@limiter.limit(SENSITIVE, key_func=ip_key)
async def request_reset(body: RequestBody, request: Request, background: BackgroundTasks):
    service = current_service()
    if service is not None:
        background.add_task(_request_in_background, service, body.email, _ip(request))
    else:
        logger.info("password_reset.request not_configured")
    return {"status": "accepted", "message": REQUEST_MESSAGE}


def _require_service() -> PasswordResetService:
    service = current_service()
    if service is None:
        raise HTTPException(503, "Password reset is not available right now")
    return service


@router.post("/confirm")
@limiter.limit(SENSITIVE, key_func=ip_key)
async def confirm_reset(body: ConfirmBody, request: Request, service: PasswordResetService = Depends(_require_service)):
    result = await service.confirm_reset(body.token, body.new_password)
    if result.status == "weak_password":
        return JSONResponse(status_code=422, content={"status": "weak_password", "message": result.message})
    await _audit("password_reset_confirm", result, _ip(request))
    if not result.ok:
        return JSONResponse(status_code=400, content={"status": "invalid_or_expired", "message": INVALID_MESSAGE})
    return {"status": "password_updated", "message": "Your password is updated. Sign in with the new one."}
