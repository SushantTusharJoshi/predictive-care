"""Two-factor sign-in (TOTP, RFC 6238) for real staff accounts (NFR-4.3.2).

Who: physician, nurse, coordinator, pharmacist and admin accounts that are not demo logins (AUTH_USERS and invited
staff). Demo accounts sign in through the demo email form and never use this; patients do not either.

    enrol    a signed-in staff account gives its password again and gets a secret (text and an otpauth:// link
             for an authenticator app), then confirms it with one code. Only then is it enrolled; it gets 10
             one-time recovery codes, shown once and stored as sha256 digests, and its older sessions end.
    sign in  /auth/login with the right password answers {"mfa_required": true, "mfa_token": ...} instead of a
             session token. The mfa_token is a 5-minute JWT with typ "mfa" that no route accepts as a session
             (auth._payload refuses it) and that works once; POST /auth/mfa/verify trades it plus a code for the
             session token.

The TOTP secret is encrypted at rest with Fernet (AES-128-CBC plus HMAC-SHA256, from the cryptography package)
under MFA_ENCRYPTION_KEY. Without a valid key, enrolment is refused with a clear error and a TOTP code cannot be
checked. An enrolled account then gets in only with one of its recovery codes (stored as hashes, so they need no
key), never on its password alone. Generate a key with:

    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

Codes: 6 digits, 30-second steps, one step of clock drift either way. A step is accepted once: the last accepted
step is stored and a code from it or an earlier step is refused (no replay inside the window).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import time
from collections.abc import Callable

import pyotp
from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings

logger = logging.getLogger(__name__)

ISSUER = "PredictiveCare"
MFA_ROLES = ("physician", "nurse", "coordinator", "pharmacist", "admin")   # the same as auth.MFA_ROLES
STEP_SECONDS = 30
DRIFT_STEPS = 1
RECOVERY_CODE_COUNT = 10
# Attempt limits live in the database (app/data/models_mfa.py): 5 code attempts per account per 5-minute window, and
# 20 failures in 24 hours lock that account's code step for 24 hours or until an admin reset.
FAILURE_LIMIT = 5
DAY_FAILURE_LIMIT = 20
CHALLENGE_MINUTES = 5

KEY_MISSING = ("Two-factor sign-in is not available: MFA_ENCRYPTION_KEY is not set or is not a valid key. "
               "Ask your administrator to set it.")


class MfaKeyMissing(RuntimeError):
    """MFA_ENCRYPTION_KEY is unset or not a valid Fernet key."""


def applies_to(username: str, role: str, is_demo_login: Callable[[str], bool]) -> bool:
    """A real staff account: one of the five staff roles and not a demo login."""
    return role in MFA_ROLES and not is_demo_login(username)


def _fernet() -> Fernet:
    key = (get_settings().mfa_encryption_key or "").strip()
    if not key:
        raise MfaKeyMissing(KEY_MISSING)
    try:
        return Fernet(key.encode())
    except (ValueError, TypeError):
        raise MfaKeyMissing(KEY_MISSING) from None


def key_configured() -> bool:
    try:
        _fernet()
        return True
    except MfaKeyMissing:
        return False


def warn_if_key_missing(users: dict, environment: str) -> bool:
    """At startup: two-factor is required for real staff, so without a valid key they can open only the setup page
    (enrolment answers 503). Logs an error, and returns True, when the key is missing and real staff can sign in:
    a configured non-demo staff login, or production (invited staff live in the database)."""
    if key_configured():
        return False
    real_staff = sorted(n for n, u in users.items() if u.get("role") in MFA_ROLES and not u.get("demo"))
    if not real_staff and environment != "production":
        return False
    logger.error("MFA_ENCRYPTION_KEY is not set or not valid: two-factor sign-in is required for real staff "
                 "accounts, so they can open only /account/two-factor and cannot enrol (%d configured staff logins)",
                 len(real_staff))
    return True


def encrypt_secret(secret: str) -> str:
    return _fernet().encrypt(secret.encode()).decode()


def decrypt_secret(token: str) -> str:
    """MfaKeyMissing when the key is unset, wrong or rotated: the caller refuses the sign-in."""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        raise MfaKeyMissing(KEY_MISSING) from None


def new_secret() -> str:
    return pyotp.random_base32()


def provisioning_uri(secret: str, username: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name=ISSUER)


def current_step(now: float | None = None) -> int:
    return int((time.time() if now is None else now) // STEP_SECONDS)


def is_totp_shape(code: str) -> bool:
    return len(code) == 6 and code.isdigit()


def normalize_code(code: str) -> str:
    """Spaces and dashes removed, upper case: a recovery code may be typed in groups or lower case."""
    return "".join(ch for ch in (code or "") if ch not in " -").upper()


def matching_step(secret: str, code: str, last_step: int | None, now: float | None = None) -> int | None:
    """The time step whose code equals `code`, within the drift window and after `last_step`; else None."""
    if not is_totp_shape(code):
        return None
    totp = pyotp.TOTP(secret)
    now_step = current_step(now)
    for step in range(now_step - DRIFT_STEPS, now_step + DRIFT_STEPS + 1):
        if last_step is not None and step <= last_step:
            continue
        if hmac.compare_digest(totp.at(step * STEP_SECONDS), code):
            return step
    return None


def new_recovery_codes(n: int = RECOVERY_CODE_COUNT) -> list[str]:
    """Each code is 80 random bits in base32 (16 characters), shown in four groups of four."""
    codes = []
    for _ in range(n):
        raw = base64.b32encode(secrets.token_bytes(10)).decode()
        codes.append("-".join(raw[i:i + 4] for i in range(0, 16, 4)))
    return codes


def hash_recovery_code(code: str) -> str:
    """sha256 of the normalised code. 80 random bits per code, so a fast hash is enough, as for invite tokens."""
    return hashlib.sha256(normalize_code(code).encode()).hexdigest()
