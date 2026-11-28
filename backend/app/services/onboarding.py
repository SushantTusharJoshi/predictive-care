"""Patient email onboarding: ask for an email, send a link, verify it, create the person's own patient row.

    start_signup(email, ip)      single-use token (only its sha256 is stored), 30 minute expiry,
                                 rate-limited per email and per IP, link sent through the EmailSender
    verify(token)                marks the email verified, once
    complete_signup(token, ...)  creates ONE new patient row (patients.source = 'signup') holding only what
                                 the person entered, with the next MRN and the seeded care team, links the
                                 verified email to it and returns the MRN. No existing patient is claimed
                                 and no clinical rows are created or copied.

An address that already has an account gets the same public response as a new one (no
token is stored and no mail is sent), so the endpoints cannot be used to enumerate accounts.

The service talks to two small interfaces: VerificationStore (email_verifications) and
PatientAccounts (patients + care_team + patient_accounts + signup_visits, written in one
transaction). Log lines and audit dicts carry an email_ref pseudonym, never the address,
the token or any profile value (name, date of birth, phone).
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import secrets
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Protocol
from urllib.parse import urlencode

from app.services.email_sender import EmailSender, EmailSendError, build_verification_email, email_ref

logger = logging.getLogger(__name__)

TOKEN_TTL = timedelta(minutes=30)
# After verify, the same token may finish sign-up within this window.
COMPLETE_WINDOW = timedelta(minutes=30)
EMAIL_LIMIT, EMAIL_WINDOW = 3, timedelta(minutes=15)
IP_LIMIT, IP_WINDOW = 10, timedelta(hours=1)
MAX_EMAIL_LEN = 254

_EMAIL = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
                    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{20,128}$")


def utcnow() -> datetime:
    return datetime.now(UTC)


def normalize_email(email: str) -> str:
    """Trim and lowercase; raise ValueError if it is not a plausible address."""
    value = (email or "").strip().lower()
    if len(value) > MAX_EMAIL_LEN or not _EMAIL.match(value) or ".." in value:
        raise ValueError("invalid email address")
    return value


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# --- interfaces ---

@dataclass
class VerificationRecord:
    id: str
    email: str
    token_sha256: str
    created_at: datetime
    expires_at: datetime
    used_at: datetime | None = None


class VerificationStore(Protocol):
    async def add(self, record: VerificationRecord) -> None: ...
    async def get_by_hash(self, token_sha256: str) -> VerificationRecord | None: ...
    async def mark_used(self, record_id: str, at: datetime) -> bool:
        """Set used_at only if it is still empty; True if this call set it."""
        ...
    async def count_since(self, email: str, since: datetime) -> int:
        """Rows for this email created strictly after since."""
        ...


@dataclass(frozen=True)
class PatientRef:
    patient_id: str
    mrn: str


class PatientAccounts(Protocol):
    """Backed by patients, care_team, patient_accounts (email UNIQUE, lowercased) and signup_visits."""

    async def is_email_linked(self, email: str) -> bool: ...
    async def create_signup_patient(self, email: str, profile: SignupProfile) -> PatientRef:
        """In one transaction: a new patients row (source 'signup', only the entered fields, next MRN),
        its care team, the optional upcoming visit and the patient_accounts row (email_verified_at = now).

        Raise EmailAlreadyLinked if the email has an account."""
        ...


class PatientAlreadyClaimed(Exception):
    pass


class EmailAlreadyLinked(Exception):
    pass


class RateLimited(Exception):
    def __init__(self, scope: str):
        super().__init__(f"rate limited ({scope})")
        self.scope = scope


class SlidingWindowLimiter:
    """In-process limiter keyed by a hash of the key. Per worker; the email limit is also
    enforced from the email_verifications table, which holds across workers."""

    def __init__(self, limit: int, window: timedelta, clock: Callable[[], datetime] = utcnow):
        self.limit, self.window, self.clock = limit, window, clock
        self._hits: dict[str, deque[datetime]] = {}

    def hit(self, key: str) -> bool:
        now = self.clock()
        k = hashlib.sha256(key.encode()).hexdigest()
        q = self._hits.setdefault(k, deque())
        while q and now - q[0] >= self.window:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(now)
        return True


# --- results (audit friendly: no address, no token) ---

@dataclass
class OnboardingResult:
    ok: bool
    status: str
    event: str
    at: str
    email_ref: str | None = None
    verification_id: str | None = None
    mrn: str | None = None
    # For the audit row only (log_audit patient_id); the portal gets the MRN.
    patient_id: str | None = None
    provider: str | None = None
    # Console provider only; kept out of audit().
    verification_link: str | None = field(default=None, repr=False)
    # complete_signup only: the login username (the verified email) for the person who holds the token.
    # Kept out of repr and audit(), which carry email_ref instead.
    username: str | None = field(default=None, repr=False)

    def audit(self) -> dict:
        return {k: v for k, v in self.__dict__.items()
                if k not in ("verification_link", "username") and v is not None}


@dataclass(frozen=True)
class SignupProfile:
    # All optional and already validated (app.services.signup_profile). Kept out of repr so they never
    # reach a log line by accident.
    first_name: str | None = field(default=None, repr=False)
    last_name: str | None = field(default=None, repr=False)
    date_of_birth: date | None = field(default=None, repr=False)
    phone: str | None = field(default=None, repr=False)
    visit_type: str | None = None
    visit_date: date | None = field(default=None, repr=False)
    # bcrypt hash of the password chosen on /onboarding/complete; the plain password never reaches the service.
    password_hash: str | None = field(default=None, repr=False)


# --- service ---

class OnboardingService:
    def __init__(self, store: VerificationStore, accounts: PatientAccounts,
                 sender: EmailSender, verify_url: str, clock: Callable[[], datetime] = utcnow,
                 ip_limiter: SlidingWindowLimiter | None = None, email_limiter: SlidingWindowLimiter | None = None):
        self.store, self.accounts, self.sender = store, accounts, sender
        self.verify_url = verify_url
        self.clock = clock
        self.ip_limiter = ip_limiter or SlidingWindowLimiter(IP_LIMIT, IP_WINDOW, clock)
        self.email_limiter = email_limiter or SlidingWindowLimiter(EMAIL_LIMIT, EMAIL_WINDOW, clock)
        self._link_lock = asyncio.Lock()

    def _result(self, ok: bool, status: str, event: str, **kw) -> OnboardingResult:
        return OnboardingResult(ok=ok, status=status, event=event, at=self.clock().isoformat(), **kw)

    def _link_for(self, token: str) -> str:
        sep = "&" if "?" in self.verify_url else "?"
        return f"{self.verify_url}{sep}{urlencode({'token': token})}"

    async def start_signup(self, email: str, ip: str = "") -> OnboardingResult:
        """Raises ValueError for a malformed address and RateLimited when over a limit."""
        address = normalize_email(email)
        ref = email_ref(address)
        now = self.clock()
        if ip and not self.ip_limiter.hit(f"ip:{ip}"):
            logger.info("onboarding.start rate_limited scope=ip")
            raise RateLimited("ip")
        recent = await self.store.count_since(address, now - EMAIL_WINDOW)
        if recent >= EMAIL_LIMIT or not self.email_limiter.hit(f"email:{address}"):
            logger.info("onboarding.start rate_limited scope=email email_ref=%s", ref)
            raise RateLimited("email")

        token = secrets.token_urlsafe(32)
        verification_id = str(uuid.uuid4())
        if await self.accounts.is_email_linked(address):
            # Same public shape as a real send: nothing stored, nothing mailed. The console
            # demo gets a link whose token was never stored, so it fails at verify.
            logger.info("onboarding.start already_linked email_ref=%s", ref)
            decoy = self._link_for(token) if self.sender.name == "console" else None
            return self._result(True, "already_linked", "onboarding.start", email_ref=ref,
                                verification_id=verification_id, provider=self.sender.name,
                                verification_link=decoy)
        record = VerificationRecord(id=verification_id, email=address, token_sha256=hash_token(token),
                                    created_at=now, expires_at=now + TOKEN_TTL)
        await self.store.add(record)
        message = build_verification_email(address, self._link_for(token), int(TOKEN_TTL.total_seconds() // 60))
        try:
            sent = await asyncio.to_thread(self.sender.send, message)
        except EmailSendError as exc:
            logger.warning("onboarding.start send_failed email_ref=%s verification_id=%s error=%s",
                           ref, record.id, exc)
            return self._result(False, "send_failed", "onboarding.start", email_ref=ref,
                                verification_id=record.id, provider=self.sender.name)
        logger.info("onboarding.start sent email_ref=%s verification_id=%s provider=%s", ref, record.id, sent.provider)
        return self._result(True, "sent", "onboarding.start", email_ref=ref, verification_id=record.id,
                            provider=sent.provider, verification_link=sent.verification_link)

    async def _lookup(self, token: str) -> VerificationRecord | None:
        if not isinstance(token, str) or not _TOKEN.match(token):
            return None
        return await self.store.get_by_hash(hash_token(token))

    async def verify(self, token: str) -> OnboardingResult:
        record = await self._lookup(token)
        now = self.clock()
        if record is None or record.used_at is not None or now >= record.expires_at:
            logger.info("onboarding.verify rejected")
            return self._result(False, "invalid_or_expired", "onboarding.verify")
        if not await self.store.mark_used(record.id, now):
            return self._result(False, "invalid_or_expired", "onboarding.verify")
        ref = email_ref(record.email)
        logger.info("onboarding.verify ok email_ref=%s verification_id=%s", ref, record.id)
        return self._result(True, "verified", "onboarding.verify", email_ref=ref, verification_id=record.id)

    async def complete_signup(self, token: str, profile: SignupProfile | None = None) -> OnboardingResult:
        record = await self._lookup(token)
        now = self.clock()
        if record is None or record.used_at is None or now >= record.used_at + COMPLETE_WINDOW:
            logger.info("onboarding.complete rejected")
            return self._result(False, "invalid_or_expired", "onboarding.complete")
        ref = email_ref(record.email)
        common = {"email_ref": ref, "verification_id": record.id}
        profile = profile or SignupProfile()

        async with self._link_lock:
            if await self.accounts.is_email_linked(record.email):
                logger.info("onboarding.complete already_linked email_ref=%s", ref)
                return self._result(False, "invalid_or_expired", "onboarding.complete", **common)
            try:
                patient = await self.accounts.create_signup_patient(record.email, profile)
            except EmailAlreadyLinked:
                return self._result(False, "invalid_or_expired", "onboarding.complete", **common)
        logger.info("onboarding.complete created email_ref=%s verification_id=%s", ref, record.id)
        return self._result(True, "created", "onboarding.complete", mrn=patient.mrn,
                            patient_id=patient.patient_id, username=record.email, **common)
