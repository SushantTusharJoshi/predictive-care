"""Password reset by email, on the same token rules as onboarding.

    request_reset(email, ip)        always the same public answer. For an address with a resettable
                                    account: a single-use token (only its sha256 is stored), valid
                                    30 minutes, mailed as a link. Rate-limited per email and per IP.
    confirm_reset(token, password)  checks the token (unused, unexpired), marks it used, bcrypt-hashes
                                    the new password (12 to 72 bytes) and writes it through the
                                    CredentialStore; every other open reset for the account is closed.

The credential write goes through one small interface, CredentialStore, so the onboarding
patient_accounts store (or any other account store) can implement it:

    async def find_reset_account(self, email: str) -> str | None
        The username of the account whose verified, lowercased email is `email` and that has a
        password, or None. Must not raise for an unknown address.
    async def update_password_hash(self, username: str, password_hash: str) -> bool
        Replace the account's bcrypt hash; True if a row was updated.

Staff, patient and caregiver accounts: AccountCredentials is the CredentialStore the app registers. It
puts a staff store (staff_accounts, invited staff), a patient store (patient_accounts, email sign-up) and
a caregiver store (caregiver_accounts, FR-3.3.5 family caregivers) behind one interface and qualifies
every account it returns with its kind, "staff:<username>", "patient:<username>" or
"caregiver:<username>". That qualified id is what a reset row stores, so a confirm writes to exactly the
store the reset was issued for: a staff reset never touches a patient or caregiver account and the other
way round. Staff is looked up first, then patients, then caregivers, as at /auth/login. Demo logins
(app.services.auth.USERS) are never resettable; each store refuses them. Same generic answers, token
rules, rate limits, password rules and bcrypt for every kind.

Log lines and audit dicts carry pseudonyms (email_ref, account_ref), the account kind and the reset id,
never the address, the token or the password.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import secrets
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol
from urllib.parse import urlencode

from app.services.email_sender import EmailSender, EmailSendError, VerificationEmail, email_ref
from app.services.onboarding import (
    EMAIL_LIMIT,
    EMAIL_WINDOW,
    IP_LIMIT,
    IP_WINDOW,
    TOKEN_TTL,
    SlidingWindowLimiter,
    hash_token,
    normalize_email,
    utcnow,
)

logger = logging.getLogger(__name__)

MIN_PASSWORD_LEN = 12
# bcrypt only reads the first 72 bytes; longer input is refused rather than silently cut.
MAX_PASSWORD_BYTES = 72
_TOKEN_CHARS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")


def account_ref(username: str) -> str:
    return hashlib.sha256(username.encode()).hexdigest()[:12]


def password_problem(password: str) -> str | None:
    """Why a new password is refused, or None. The message never echoes the password."""
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LEN:
        return f"Use at least {MIN_PASSWORD_LEN} characters."
    if len(password.encode()) > MAX_PASSWORD_BYTES:
        return f"Use at most {MAX_PASSWORD_BYTES} bytes."
    return None


def _hash_password(password: str) -> str:
    from app.services.auth import pwd_ctx  # bcrypt context shared with /auth/login
    return pwd_ctx.hash(password)


# --- interfaces ---

class CredentialStore(Protocol):
    async def find_reset_account(self, email: str) -> str | None: ...
    async def update_password_hash(self, username: str, password_hash: str) -> bool: ...


STAFF, PATIENT, CAREGIVER = "staff", "patient", "caregiver"
ACCOUNT_KINDS = (STAFF, PATIENT, CAREGIVER)


def account_id(kind: str, username: str) -> str:
    return f"{kind}:{username}"


def split_account_id(account: str) -> tuple[str | None, str]:
    """(kind, username) of a qualified id; (None, account) for an unqualified one."""
    kind, sep, username = account.partition(":")
    if sep and kind in ACCOUNT_KINDS:
        return kind, username
    return None, account


class AccountCredentials:
    """CredentialStore over staff, patient sign-up and caregiver accounts (see the module docstring)."""

    def __init__(self, staff: CredentialStore, patients: CredentialStore, caregivers: CredentialStore | None = None):
        self.stores = {STAFF: staff, PATIENT: patients}
        if caregivers is not None:
            self.stores[CAREGIVER] = caregivers

    async def find_reset_account(self, email: str) -> str | None:
        for kind in ACCOUNT_KINDS:
            if kind not in self.stores:
                continue
            username = await self.stores[kind].find_reset_account(email)
            if username:
                return account_id(kind, username)
        return None

    async def update_password_hash(self, username: str, password_hash: str) -> bool:
        kind, name = split_account_id(username)
        # a reset row written before staff reset existed holds a bare patient username
        store = self.stores.get(kind or PATIENT)
        return await store.update_password_hash(name, password_hash) if store is not None else False


@dataclass
class ResetRecord:
    id: str
    username: str
    email_ref: str
    token_sha256: str
    created_at: datetime
    expires_at: datetime
    used_at: datetime | None = None


class ResetStore(Protocol):
    async def add(self, record: ResetRecord) -> None: ...
    async def get_by_hash(self, token_sha256: str) -> ResetRecord | None: ...
    async def mark_used(self, record_id: str, at: datetime) -> bool:
        """Set used_at only if still empty; True if this call set it."""
        ...
    async def close_open(self, username: str, at: datetime) -> int:
        """Mark every unused reset for the account used; returns how many."""
        ...
    async def count_since(self, email_ref: str, since: datetime) -> int: ...


@dataclass
class ResetResult:
    ok: bool
    status: str
    event: str
    at: str
    email_ref: str | None = None
    account_ref: str | None = None
    account_kind: str | None = None
    reset_id: str | None = None
    provider: str | None = None
    message: str | None = None
    # never logged or audited
    _link: str | None = field(default=None, repr=False)

    def audit(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if not k.startswith("_") and v is not None}


def build_reset_email(to: str, link: str, minutes: int) -> VerificationEmail:
    text = (
        "Someone asked to reset the password for your PredictiveCare demo account.\n\n"
        f"{link}\n\n"
        f"The link works once and expires in {minutes} minutes. "
        "If you did not ask for this, ignore this message: your password stays the same.\n\n"
        "PredictiveCare uses synthetic patient data only.\n"
    )
    return VerificationEmail(to=to, subject="Reset your PredictiveCare password", text=text, link=link)


class PasswordResetService:
    def __init__(self, store: ResetStore, credentials: CredentialStore, sender: EmailSender, reset_url: str,
                 clock: Callable[[], datetime] = utcnow, ip_limiter: SlidingWindowLimiter | None = None,
                 email_limiter: SlidingWindowLimiter | None = None,
                 hasher: Callable[[str], str] = _hash_password):
        self.store, self.credentials, self.sender = store, credentials, sender
        self.reset_url, self.clock, self.hasher = reset_url, clock, hasher
        self.ip_limiter = ip_limiter or SlidingWindowLimiter(IP_LIMIT, IP_WINDOW, clock)
        self.email_limiter = email_limiter or SlidingWindowLimiter(EMAIL_LIMIT, EMAIL_WINDOW, clock)

    def _result(self, ok: bool, status: str, event: str, **kw) -> ResetResult:
        return ResetResult(ok=ok, status=status, event=event, at=self.clock().isoformat(), **kw)

    def _link_for(self, token: str) -> str:
        sep = "&" if "?" in self.reset_url else "?"
        return f"{self.reset_url}{sep}{urlencode({'token': token})}"

    async def request_reset(self, email: str, ip: str = "") -> ResetResult:
        """Never raises for bad input: the caller answers the same way whatever happens here."""
        event = "password_reset.request"
        try:
            address = normalize_email(email)
        except ValueError:
            logger.info("password_reset.request malformed")
            return self._result(False, "malformed", event)
        ref = email_ref(address)
        now = self.clock()
        if ip and not self.ip_limiter.hit(f"reset-ip:{ip}"):
            logger.info("password_reset.request rate_limited scope=ip")
            return self._result(False, "rate_limited", event, email_ref=ref)
        recent = await self.store.count_since(ref, now - EMAIL_WINDOW)
        if recent >= EMAIL_LIMIT or not self.email_limiter.hit(f"reset-email:{address}"):
            logger.info("password_reset.request rate_limited scope=email email_ref=%s", ref)
            return self._result(False, "rate_limited", event, email_ref=ref)

        username = await self.credentials.find_reset_account(address)
        if not username:
            logger.info("password_reset.request no_account email_ref=%s", ref)
            return self._result(True, "no_account", event, email_ref=ref)

        token = secrets.token_urlsafe(32)
        record = ResetRecord(id=str(uuid.uuid4()), username=username, email_ref=ref, token_sha256=hash_token(token),
                             created_at=now, expires_at=now + TOKEN_TTL)
        await self.store.add(record)
        common = {"email_ref": ref, "account_ref": account_ref(username),
                  "account_kind": split_account_id(username)[0], "reset_id": record.id}
        message = build_reset_email(address, self._link_for(token), int(TOKEN_TTL.total_seconds() // 60))
        try:
            sent = await asyncio.to_thread(self.sender.send, message)
        except EmailSendError as exc:
            logger.warning("password_reset.request send_failed email_ref=%s reset_id=%s error=%s",
                           ref, record.id, exc)
            return self._result(False, "send_failed", event, provider=self.sender.name, **common)
        logger.info("password_reset.request sent email_ref=%s reset_id=%s provider=%s", ref, record.id, sent.provider)
        return self._result(True, "sent", event, provider=sent.provider, _link=sent.verification_link, **common)

    async def confirm_reset(self, token: str, new_password: str) -> ResetResult:
        event = "password_reset.confirm"
        problem = password_problem(new_password)
        if problem:
            return self._result(False, "weak_password", event, message=problem)
        if not isinstance(token, str) or not 20 <= len(token) <= 128 or not set(token) <= _TOKEN_CHARS:
            logger.info("password_reset.confirm rejected")
            return self._result(False, "invalid_or_expired", event)
        record = await self.store.get_by_hash(hash_token(token))
        now = self.clock()
        if record is None or record.used_at is not None or now >= record.expires_at:
            logger.info("password_reset.confirm rejected")
            return self._result(False, "invalid_or_expired", event)
        if not await self.store.mark_used(record.id, now):
            return self._result(False, "invalid_or_expired", event)
        common = {"email_ref": record.email_ref, "account_ref": account_ref(record.username),
                  "account_kind": split_account_id(record.username)[0], "reset_id": record.id}
        password_hash = await asyncio.to_thread(self.hasher, new_password)
        if not await self.credentials.update_password_hash(record.username, password_hash):
            logger.warning("password_reset.confirm account_missing reset_id=%s", record.id)
            return self._result(False, "invalid_or_expired", event, **common)
        await self.store.close_open(record.username, now)
        logger.info("password_reset.confirm ok account_ref=%s reset_id=%s", common["account_ref"], record.id)
        return self._result(True, "password_updated", event, **common)
