"""Two-factor sign-in routes for real staff accounts (NFR-4.3.2; rules in app/services/mfa.py).

    GET  /auth/mfa/status           signed in: whether two-factor applies to this account, is on, and the key is set
    POST /auth/mfa/enroll/start     real staff: a new secret (text and otpauth:// link); 503 without MFA_ENCRYPTION_KEY
    POST /auth/mfa/enroll/confirm   real staff: {code} from the authenticator app; turns two-factor on and returns 10
                                    recovery codes, once
    POST /auth/mfa/verify           public: {mfa_token, code} after /auth/login answered mfa_required; a TOTP code
                                    or a recovery code; answers as /auth/login does (token, role, name, ...)

Demo accounts never reach these: /auth/login refuses demo names, the demo email form issues no challenge, and the
enrol routes answer 403 for a demo login. Limits: 10/minute per address on verify (as on /auth/login) and 5/minute
per account on enrol, plus 5 wrong codes per account in 5 minutes on verify and confirm, after which that account's
code step answers 429 until the oldest failure ages out. Audit rows (action, details, never a code or a secret):
mfa_enrol_start, mfa_enrol, mfa_verify_ok, mfa_verify_fail (details.outcome) and mfa_recovery_used.
"""
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

import app.data.models_mfa  # noqa: F401  (creates the MFA tables at init_db)
from app.data.database_pg import log_audit
from app.services import auth, mfa
from app.services.rate_limit import RATE_LIMITED_BODY, READ, client_ip, ip_key, limiter

logger = logging.getLogger(__name__)

router = APIRouter(tags=["mfa"])

NO_STORE = {"Cache-Control": "no-store"}
EXPIRED = "Your sign-in has expired. Sign in again."
WRONG_CODE = "That code is not right. Check your authenticator app and try again."
NOT_FOR_DEMO = "Demo accounts do not use two-factor sign-in."
ALREADY_ON = "Two-factor sign-in is already on for this account."
NOT_STARTED = "Start two-factor setup first."
STATUS_UNAVAILABLE = "Sign-in is unavailable right now. Try again in a moment."

# Wrong codes per account, in-process like the per-username login failures in app/services/auth.py
code_failures = auth.LoginFailures(limit=mfa.FAILURE_LIMIT, window=mfa.FAILURE_WINDOW)


class MfaStore:
    """What the routes need from storage (app.data.models_mfa.SqlMfaStore on Postgres)."""
    async def get(self, username: str) -> dict | None: ...
    async def start(self, username: str, secret_enc: str) -> bool: ...
    async def confirm(self, username: str, step: int, code_hashes: list[str]) -> bool: ...
    async def use_step(self, username: str, step: int) -> bool: ...
    async def use_recovery_code(self, username: str, code_sha256: str) -> bool: ...
    async def recovery_codes_left(self, username: str) -> int: ...


_store: MfaStore | None = None


def set_mfa_store(store: MfaStore | None) -> None:
    global _store
    _store = store


def get_mfa_store() -> MfaStore:
    global _store
    if _store is None:
        from app.data.models_mfa import SqlMfaStore
        _store = SqlMfaStore()
    return _store


def _applies(user: dict) -> bool:
    return mfa.applies_to(user["username"], user["role"], auth.is_demo_login)


async def login_challenge(user: dict) -> dict | None:
    """For /auth/login after the password matched: the two-factor challenge when the account is enrolled, else None.

    Fails closed: if the enrolment cannot be read, the sign-in is refused (503), never let through on the password.
    """
    if not _applies(user):
        return None
    try:
        record = await get_mfa_store().get(user["username"])
    except Exception as exc:
        logger.warning("mfa status lookup failed error=%s", type(exc).__name__)
        raise HTTPException(503, STATUS_UNAVAILABLE) from None
    if not record or record.get("confirmed_at") is None:
        return None
    return {"mfa_required": True, "mfa_token": auth.create_mfa_token(user, mfa.CHALLENGE_MINUTES),
            "username": user["username"]}


staff_only = auth.require_role(list(mfa.MFA_ROLES))
signed_in = auth.require_role(auth.ALL_ROLES)


def _real_staff(user: dict = Depends(staff_only)) -> dict:
    if auth.is_demo_login(user["username"]):
        raise HTTPException(403, NOT_FOR_DEMO)
    return user


async def _audit(user: dict, action: str, request: Request, **details) -> None:
    await log_audit(user["username"], user["role"], action, "auth/mfa", details=details or None,
                    ip=client_ip(request), user_agent=request.headers.get("user-agent", "")[:500])


def _too_many() -> JSONResponse:
    return JSONResponse(status_code=429, content=dict(RATE_LIMITED_BODY),
                        headers={"Retry-After": str(int(code_failures.window.total_seconds()))})


@router.get("/auth/mfa/status")
@limiter.limit(READ)
async def mfa_status(request: Request, user: dict = Depends(signed_in)):
    if not _applies(user):
        return {"applies": False, "enrolled": False, "pending": False, "key_configured": mfa.key_configured()}
    record = await get_mfa_store().get(user["username"])
    enrolled = bool(record and record.get("confirmed_at") is not None)
    return {"applies": True, "enrolled": enrolled, "pending": bool(record) and not enrolled,
            "key_configured": mfa.key_configured(),
            "recovery_codes_left": await get_mfa_store().recovery_codes_left(user["username"]) if enrolled else 0}


@router.post("/auth/mfa/enroll/start")
@limiter.limit("5/minute")
async def enroll_start(request: Request, user: dict = Depends(_real_staff)):
    # No key, no enrolment: a secret is never stored unencrypted
    if not mfa.key_configured():
        raise HTTPException(503, mfa.KEY_MISSING)
    secret = mfa.new_secret()
    if not await get_mfa_store().start(user["username"], mfa.encrypt_secret(secret)):
        raise HTTPException(409, ALREADY_ON)
    await _audit(user, "mfa_enrol_start", request)
    return JSONResponse({"secret": secret, "otpauth_uri": mfa.provisioning_uri(secret, user["username"]),
                         "issuer": mfa.ISSUER, "digits": 6, "period": mfa.STEP_SECONDS}, headers=NO_STORE)


class CodeBody(BaseModel):
    code: str = Field(min_length=1, max_length=40, repr=False)


@router.post("/auth/mfa/enroll/confirm")
@limiter.limit("5/minute")
async def enroll_confirm(request: Request, body: CodeBody, user: dict = Depends(_real_staff)):
    username = user["username"]
    if code_failures.blocked(username):
        return _too_many()
    record = await get_mfa_store().get(username)
    if not record:
        raise HTTPException(400, NOT_STARTED)
    if record.get("confirmed_at") is not None:
        raise HTTPException(409, ALREADY_ON)
    try:
        secret = mfa.decrypt_secret(record["secret_enc"])
    except mfa.MfaKeyMissing:
        raise HTTPException(503, mfa.KEY_MISSING) from None
    step = mfa.matching_step(secret, mfa.normalize_code(body.code), None)
    if step is None:
        code_failures.record(username)
        raise HTTPException(400, WRONG_CODE)
    codes = mfa.new_recovery_codes()
    if not await get_mfa_store().confirm(username, step, [mfa.hash_recovery_code(c) for c in codes]):
        raise HTTPException(409, ALREADY_ON)
    code_failures.clear(username)
    await _audit(user, "mfa_enrol", request, method="totp")
    return JSONResponse({"enrolled": True, "recovery_codes": codes}, headers=NO_STORE)


class VerifyBody(BaseModel):
    mfa_token: str = Field(min_length=1, max_length=4000, repr=False)
    code: str = Field(min_length=1, max_length=40, repr=False)


@router.post("/auth/mfa/verify")
@limiter.limit("10/minute", key_func=ip_key)
async def verify(request: Request, body: VerifyBody):
    payload = auth.verify_mfa_token(body.mfa_token)
    if not payload:
        raise HTTPException(401, EXPIRED)
    await auth.check_token_current(payload)  # a password reset since the challenge ends it
    user = {"username": payload["sub"], "role": payload.get("role", ""), "name": payload.get("name", ""),
            "demo": False, "token_version": payload.get("tv", 0)}
    if not _applies(user):
        raise HTTPException(401, EXPIRED)
    username = user["username"]
    if code_failures.blocked(username):
        await _audit(user, "mfa_verify_fail", request, outcome="rate_limited")
        return _too_many()
    record = await get_mfa_store().get(username)
    if not record or record.get("confirmed_at") is None:
        raise HTTPException(401, EXPIRED)

    code = mfa.normalize_code(body.code)
    method = None
    if mfa.is_totp_shape(code):
        try:
            secret = mfa.decrypt_secret(record["secret_enc"])
        except mfa.MfaKeyMissing:
            # Fail closed: without the key the code cannot be checked, so the account is not let in
            await _audit(user, "mfa_verify_fail", request, outcome="key_missing")
            raise HTTPException(503, mfa.KEY_MISSING) from None
        step = mfa.matching_step(secret, code, record.get("last_step"))
        if step is not None and await get_mfa_store().use_step(username, step):
            method = "totp"
    elif await get_mfa_store().use_recovery_code(username, mfa.hash_recovery_code(code)):
        method = "recovery_code"

    if method is None:
        code_failures.record(username)
        await _audit(user, "mfa_verify_fail", request, outcome="wrong_code")
        raise HTTPException(401, WRONG_CODE)
    code_failures.clear(username)
    if method == "recovery_code":
        await _audit(user, "mfa_recovery_used", request, method=method)
    await _audit(user, "mfa_verify_ok", request, method=method)
    await log_audit(username, user["role"], "login", "auth", details={"method": "password_and_" + method})
    return {"token": auth.create_token(user), "role": user["role"], "name": user["name"], "username": username,
            "demo": False}
