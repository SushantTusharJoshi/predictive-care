"""Two-factor sign-in routes for real staff accounts (NFR-4.3.2; rules in app/services/mfa.py).

    GET  /auth/mfa/status           signed in: whether two-factor applies to this account and is on; staff roles also
                                    see whether the key is set
    POST /auth/mfa/enroll/start     real staff, {password} (a wrong one counts toward the /auth/login failure
                                    limit): a new secret (text and otpauth:// link) and the
                                    enrolment_id that confirm must quote; 503 without MFA_ENCRYPTION_KEY
    POST /auth/mfa/enroll/confirm   real staff, {enrolment_id, code}: turns two-factor on for the latest start only,
                                    returns 10 recovery codes once and a new session token (older sessions end)
    POST /auth/mfa/disable          real staff, {password, code}: turns it off; a new session token
    POST /auth/mfa/reset            a real admin (never the demo admin), {username, password} (the admin's own,
                                    counted like enrolment's): turns someone's two-factor off,
                                    clears their attempts and lockout, ends their sessions; their next sign-in leads
                                    to enrolment. Account management only: no patient data
    POST /auth/mfa/verify           public, {mfa_token, code} after /auth/login answered mfa_required: a TOTP code or
                                    a recovery code; answers as /auth/login does. Each challenge works once

Demo accounts never reach these: /auth/login refuses demo names, the demo email form issues no challenge, and the
staff routes answer 403 for a demo login.

Attempts: every code check is counted in the database before the code is looked at (an atomic update), so
concurrent guesses cannot get past the limit: 5 per account per 5 minutes, then 429; 20 failures in 24 hours lock
the account's code step for 24 hours (audited as mfa_locked) or until an admin reset. A deploy does not reset them.
Limits per request: 10/minute per address on verify, 5/minute per account on enrolment and disable, 20/minute per
admin on reset. Audit rows (never a code or a secret): mfa_enrol_start, mfa_enrol, mfa_disable, mfa_admin_reset,
mfa_verify_ok, mfa_verify_fail (details.outcome), mfa_recovery_used and mfa_locked.
"""
import asyncio
import logging
import secrets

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
WRONG_PASSWORD = "That password is not right."
NOT_FOR_DEMO = "Demo accounts do not use two-factor sign-in."
ALREADY_ON = "Two-factor sign-in is already on for this account."
NOT_ON = "Two-factor sign-in is not on for this account."
NOT_STARTED = "This setup was replaced or not started. Start two-factor setup again."
NOTHING_TO_RESET = "That account has no two-factor sign-in to reset."
STATUS_UNAVAILABLE = "Sign-in is unavailable right now. Try again in a moment."
LOCKED = ("Two-factor sign-in is locked for this account after too many wrong codes. Try again in 24 hours, or ask "
          "an administrator to reset it.")
FORBIDDEN = "Your role is not authorized for this action"


class MfaStore:
    """What the routes need from storage (app.data.models_mfa.SqlMfaStore on Postgres)."""
    async def get(self, username: str) -> dict | None: ...
    async def session_version(self, username: str) -> int: ...
    async def start(self, username: str, secret_enc: str, nonce: str) -> bool: ...
    async def confirm(self, username: str, nonce: str, step: int, code_hashes: list[str]) -> int | None: ...
    async def disable(self, username: str) -> int | None: ...
    async def admin_reset(self, username: str, admin: str) -> int | None: ...
    async def use_step(self, username: str, step: int) -> bool: ...
    async def has_recovery_code(self, username: str, code_sha256: str) -> bool: ...
    async def use_recovery_code(self, username: str, code_sha256: str) -> bool: ...
    async def recovery_codes_left(self, username: str) -> int: ...
    async def reserve_attempt(self, username: str) -> str: ...
    async def record_failure(self, username: str) -> bool: ...
    async def clear_attempts(self, username: str) -> None: ...
    async def use_challenge(self, jti: str, username: str) -> bool: ...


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


async def _session_state(username: str) -> dict | None:
    """For auth.check_token_current: the session version and whether the account is enrolled; None when it cannot be
    read (the request then gets a 503, not a pass)."""
    try:
        record = await get_mfa_store().get(username)
    except Exception as exc:
        logger.warning("mfa session state lookup failed error=%s", type(exc).__name__)
        return None
    return {"version": int((record or {}).get("session_version") or 0),
            "enrolled": bool(record and record.get("confirmed_at") is not None)}


auth.set_mfa_state_lookup(_session_state)


def _applies(user: dict) -> bool:
    return mfa.applies_to(user["username"], user["role"], auth.is_demo_login)


async def login_state(user: dict) -> dict:
    """For /auth/login after the password matched.

    {"challenge": {...}} when the account is enrolled (no session yet); otherwise {"mfa_version": n,
    "enrolment_required": bool}; enrolment_required is True for every real staff account without two-factor, which
    must set it up before any staff route opens (NFR-4.3.2). Fails closed: if the enrolment
    cannot be read, the sign-in is refused (503), never let through on the password.
    """
    if not _applies(user):
        return {"mfa_version": 0, "enrolment_required": False}
    try:
        record = await get_mfa_store().get(user["username"])
    except Exception as exc:
        logger.warning("mfa status lookup failed error=%s", type(exc).__name__)
        raise HTTPException(503, STATUS_UNAVAILABLE) from None
    version = int((record or {}).get("session_version") or 0)
    if record and record.get("confirmed_at") is not None:
        token = auth.create_mfa_token({**user, "mfa_version": version}, mfa.CHALLENGE_MINUTES)
        return {"challenge": {"mfa_required": True, "mfa_token": token, "username": user["username"]}}
    # two-factor is required for real staff: an account without it sets it up before any staff route opens
    return {"mfa_version": version, "enrolment_required": True}


# These routes are how an account sets two-factor up, so they stay open to a real staff account that has not enrolled
# yet; every other staff route answers 403 until it has (auth.require_role). Admin reset is not one of them: removing
# someone else's second factor needs an admin who has two-factor on.
staff_only = auth.require_role(list(mfa.MFA_ROLES), mfa_setup=True)
signed_in = auth.require_role(auth.ALL_ROLES, mfa_setup=True)
admins = auth.require_role(["admin"])


def _real_staff(user: dict = Depends(staff_only)) -> dict:
    if auth.is_demo_login(user["username"]):
        raise HTTPException(403, NOT_FOR_DEMO)
    return user


def _real_admin(user: dict = Depends(admins)) -> dict:
    """A configured AUTH_USERS admin; the demo admin (whose password is public) is refused."""
    entry = auth.USERS.get(user["username"])
    if not entry or entry.get("demo") or entry.get("role") != "admin":
        raise HTTPException(403, FORBIDDEN)
    return user


async def _audit(user: dict, action: str, request: Request, **details) -> None:
    await log_audit(user["username"], user["role"], action, "auth/mfa", details=details or None,
                    ip=client_ip(request), user_agent=request.headers.get("user-agent", "")[:500])


def _too_many(locked: bool = False) -> JSONResponse:
    body = {**RATE_LIMITED_BODY, "message": LOCKED} if locked else dict(RATE_LIMITED_BODY)
    return JSONResponse(status_code=429, content=body,
                        headers={"Retry-After": str(24 * 3600 if locked else 300)})


async def _password_ok(user: dict, password: str) -> bool:
    """The account's own password, checked the way /auth/login checks it (bcrypt, off the event loop)."""
    checked = await asyncio.to_thread(auth.authenticate, user["username"], password)
    return bool(checked) and str(checked["username"]).lower() == str(user["username"]).lower()


async def _password_step(user: dict, password: str) -> JSONResponse | None:
    """The caller's own password again (enrolment start, admin reset), counted toward the same per-username
    login-failure limit as /auth/login (auth.login_failures): 429 while blocked, 400 when wrong, None when right."""
    name = user["username"]
    if auth.login_failures.blocked(name):
        return JSONResponse(status_code=429, content=dict(RATE_LIMITED_BODY),
                            headers={"Retry-After": str(int(auth.login_failures.window.total_seconds()))})
    if not await _password_ok(user, password):
        auth.login_failures.record(name)
        raise HTTPException(400, WRONG_PASSWORD)
    auth.login_failures.clear(name)
    return None


async def _reserve(user: dict, request: Request) -> JSONResponse | None:
    """Count this attempt before any check; the 429 answer when the account is over its limit or locked."""
    outcome = await get_mfa_store().reserve_attempt(user["username"])
    if outcome == "ok":
        return None
    await _audit(user, "mfa_verify_fail", request, outcome="locked" if outcome == "locked" else "rate_limited")
    return _too_many(locked=outcome == "locked")


async def _failed(user: dict, request: Request, outcome: str) -> None:
    if await get_mfa_store().record_failure(user["username"]):
        await _audit(user, "mfa_locked", request, outcome="locked")
    await _audit(user, "mfa_verify_fail", request, outcome=outcome)


def _session(user: dict, version: int) -> dict:
    """A session token for this account at its new two-factor session version."""
    return {"token": auth.create_token({**user, "demo": False, "mfa_version": version}), "role": user["role"],
            "name": user["name"], "username": user["username"], "demo": False}


@router.get("/auth/mfa/status")
@limiter.limit(READ)
async def mfa_status(request: Request, user: dict = Depends(signed_in)):
    staff = user["role"] in mfa.MFA_ROLES
    if not _applies(user):
        out = {"applies": False, "enrolled": False, "pending": False}
        return {**out, "key_configured": mfa.key_configured()} if staff else out
    record = await get_mfa_store().get(user["username"])
    enrolled = bool(record and record.get("confirmed_at") is not None)
    return {"applies": True, "enrolled": enrolled, "pending": bool(record and record.get("pending_nonce")),
            "enrolment_required": bool(record and record.get("reset_at") and not enrolled),
            "key_configured": mfa.key_configured(),
            "recovery_codes_left": await get_mfa_store().recovery_codes_left(user["username"]) if enrolled else 0}


class PasswordBody(BaseModel):
    password: str = Field(min_length=1, max_length=200, repr=False)


@router.post("/auth/mfa/enroll/start")
@limiter.limit("5/minute")
async def enroll_start(request: Request, body: PasswordBody, user: dict = Depends(_real_staff)):
    # No key, no enrolment: a secret is never stored unencrypted
    if not mfa.key_configured():
        raise HTTPException(503, mfa.KEY_MISSING)
    refused = await _password_step(user, body.password)
    if refused:
        return refused
    secret, nonce = mfa.new_secret(), secrets.token_hex(16)
    try:
        started = await get_mfa_store().start(user["username"], mfa.encrypt_secret(secret), nonce)
    except Exception as exc:  # two starts at once: the loser gets a 409, never a 500
        logger.warning("mfa enrolment start conflict error=%s", type(exc).__name__)
        started = False
    if not started:
        raise HTTPException(409, ALREADY_ON)
    await _audit(user, "mfa_enrol_start", request)
    return JSONResponse({"secret": secret, "otpauth_uri": mfa.provisioning_uri(secret, user["username"]),
                         "enrolment_id": nonce, "issuer": mfa.ISSUER, "digits": 6, "period": mfa.STEP_SECONDS},
                        headers=NO_STORE)


class ConfirmBody(BaseModel):
    enrolment_id: str = Field(min_length=1, max_length=64, repr=False)
    code: str = Field(min_length=1, max_length=40, repr=False)


@router.post("/auth/mfa/enroll/confirm")
@limiter.limit("5/minute")
async def enroll_confirm(request: Request, body: ConfirmBody, user: dict = Depends(_real_staff)):
    username = user["username"]
    record = await get_mfa_store().get(username)
    if record and record.get("confirmed_at") is not None:
        raise HTTPException(409, ALREADY_ON)
    if not record or not record.get("secret_enc") or record.get("pending_nonce") != body.enrolment_id:
        raise HTTPException(400, NOT_STARTED)
    refused = await _reserve(user, request)
    if refused:
        return refused
    try:
        secret = mfa.decrypt_secret(record["secret_enc"])
    except mfa.MfaKeyMissing:
        raise HTTPException(503, mfa.KEY_MISSING) from None
    step = mfa.matching_step(secret, mfa.normalize_code(body.code), None)
    if step is None:
        await _failed(user, request, "wrong_code")
        raise HTTPException(400, WRONG_CODE)
    codes = mfa.new_recovery_codes()
    version = await get_mfa_store().confirm(username, body.enrolment_id, step,
                                            [mfa.hash_recovery_code(c) for c in codes])
    if version is None:
        raise HTTPException(400, NOT_STARTED)
    await get_mfa_store().clear_attempts(username)
    await _audit(user, "mfa_enrol", request, method="totp")
    return JSONResponse({"enrolled": True, "recovery_codes": codes, **_session(user, version)}, headers=NO_STORE)


class DisableBody(BaseModel):
    password: str = Field(min_length=1, max_length=200, repr=False)
    code: str = Field(min_length=1, max_length=40, repr=False)


async def _code_matches(user: dict, record: dict, code: str, request: Request) -> str | None:
    """Spend a right code: "totp" or "recovery_code"; None when it is wrong. Raises 503 without the key for a TOTP."""
    username = user["username"]
    if mfa.is_totp_shape(code):
        try:
            secret = mfa.decrypt_secret(record["secret_enc"])
        except mfa.MfaKeyMissing:
            # Fail closed: without the key the code cannot be checked (a recovery code still works)
            await _audit(user, "mfa_verify_fail", request, outcome="key_missing")
            raise HTTPException(503, mfa.KEY_MISSING) from None
        step = mfa.matching_step(secret, code, record.get("last_step"))
        return "totp" if step is not None and await get_mfa_store().use_step(username, step) else None
    if await get_mfa_store().use_recovery_code(username, mfa.hash_recovery_code(code)):
        return "recovery_code"
    return None


@router.post("/auth/mfa/disable")
@limiter.limit("5/minute")
async def disable(request: Request, body: DisableBody, user: dict = Depends(_real_staff)):
    record = await get_mfa_store().get(user["username"])
    if not record or record.get("confirmed_at") is None:
        raise HTTPException(409, NOT_ON)
    refused = await _reserve(user, request)
    if refused:
        return refused
    if not await _password_ok(user, body.password):
        await _failed(user, request, "wrong_password")
        raise HTTPException(400, WRONG_PASSWORD)
    method = await _code_matches(user, record, mfa.normalize_code(body.code), request)
    if method is None:
        await _failed(user, request, "wrong_code")
        raise HTTPException(400, WRONG_CODE)
    version = await get_mfa_store().disable(user["username"])
    await _audit(user, "mfa_disable", request, method=method)
    return {"enrolled": False, **_session(user, int(version or 0))}


class ResetBody(BaseModel):
    username: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=200, repr=False)


@router.post("/auth/mfa/reset")
@limiter.limit("20/minute")
async def admin_reset(request: Request, body: ResetBody, user: dict = Depends(_real_admin)):
    # the admin's own password again: a left-open admin session alone cannot strip someone's second factor
    refused = await _password_step(user, body.password)
    if refused:
        return refused
    name = body.username.strip()
    target = name if name in auth.USERS else name.lower()
    version = await get_mfa_store().admin_reset(target, user["username"])
    if version is None:
        raise HTTPException(404, NOTHING_TO_RESET)
    await _audit(user, "mfa_admin_reset", request, status="reset", target=target)
    return {"username": target, "reset": True, "enrolment_required": True}


class VerifyBody(BaseModel):
    mfa_token: str = Field(min_length=1, max_length=4000, repr=False)
    code: str = Field(min_length=1, max_length=40, repr=False)


@router.post("/auth/mfa/verify")
@limiter.limit("10/minute", key_func=ip_key)
async def verify(request: Request, body: VerifyBody):
    payload = auth.verify_mfa_token(body.mfa_token)
    if not payload or not payload.get("jti"):
        raise HTTPException(401, EXPIRED)
    await auth.check_token_current(payload)  # a password reset, disable or admin reset since the challenge ends it
    user = {"username": payload["sub"], "role": payload.get("role", ""), "name": payload.get("name", ""),
            "demo": False, "token_version": payload.get("tv", 0)}
    if not _applies(user):
        raise HTTPException(401, EXPIRED)
    username = user["username"]
    record = await get_mfa_store().get(username)
    if not record or record.get("confirmed_at") is None:
        raise HTTPException(401, EXPIRED)
    refused = await _reserve(user, request)
    if refused:
        return refused

    code = mfa.normalize_code(body.code)
    if mfa.is_totp_shape(code):
        try:
            secret = mfa.decrypt_secret(record["secret_enc"])
        except mfa.MfaKeyMissing:
            # Fail closed: without the key a TOTP code cannot be checked (a recovery code still works)
            await _audit(user, "mfa_verify_fail", request, outcome="key_missing")
            raise HTTPException(503, mfa.KEY_MISSING) from None
        step = mfa.matching_step(secret, code, record.get("last_step"))
        right = step is not None
    else:
        step, right = None, await get_mfa_store().has_recovery_code(username, mfa.hash_recovery_code(code))
    if not right:
        await _failed(user, request, "wrong_code")
        raise HTTPException(401, WRONG_CODE)
    # the challenge works once: a second use of the same token is refused even with a new code
    if not await get_mfa_store().use_challenge(payload["jti"], username):
        await _audit(user, "mfa_verify_fail", request, outcome="challenge_used")
        raise HTTPException(401, EXPIRED)
    if step is not None:
        method = "totp" if await get_mfa_store().use_step(username, step) else None
    else:
        method = "recovery_code" if await get_mfa_store().use_recovery_code(
            username, mfa.hash_recovery_code(code)) else None
    if method is None:  # the same code was spent by a request a moment earlier
        await _failed(user, request, "code_used")
        raise HTTPException(401, WRONG_CODE)
    await get_mfa_store().clear_attempts(username)
    if method == "recovery_code":
        await _audit(user, "mfa_recovery_used", request, method=method)
    await _audit(user, "mfa_verify_ok", request, method=method)
    await log_audit(username, user["role"], "login", "auth", details={"method": "password_and_" + method})
    return _session(user, int(record.get("session_version") or 0))
