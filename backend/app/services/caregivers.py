"""FR-3.3.5 caregiver and family portal: a patient invites a caregiver by email, the caregiver accepts with a single-use
expiring token, and the patient (or an admin) revokes the link at any time. The link is the consent record.

    invite(patient, patient_id, email)   single-use token (only its sha256 is stored), 72 hour expiry, at most
                                         MAX_OPEN_LINKS open links per patient, rate-limited per patient
    accept(token, password)              first acceptance creates the caregiver account with that password; a
                                         caregiver who already has an account confirms with its password instead
    revoke_by_patient / revoke_by_admin  any link that is not revoked yet (pending or active)
    revoke_by_caregiver                  a caregiver ends one of its own active links (the patient sees it revoked)
    links_for_patient / links_for_admin  the patient sees its own links; the de-identified admin sees MRN and a
                                         masked address only
    linked_patients / is_linked          what a caregiver may open: patients with an active (accepted, not revoked)
                                         link. Checked on every request, so a revoke takes effect on the next one.

An address that already belongs to another kind of login (a configured, staff or patient account) gets the same
answer as a new one: nothing is stored and nothing is mailed. Unknown, used, revoked and expired tokens get one
generic answer. Log lines carry an email_ref pseudonym and the link id, never the address, a name, the token or the
password.

The service talks to one small interface (CaregiverStore) so tests run without Postgres; the Postgres version is
app.data.models_caregivers.SqlCaregiverStore.
"""
from __future__ import annotations

import asyncio
import html
import logging
import re
import secrets
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol
from urllib.parse import urlencode

from app.services.email_sender import DEMO_DISCLAIMER, EmailSender, EmailSendError, VerificationEmail, email_ref
from app.services.onboarding import SlidingWindowLimiter, hash_token, normalize_email

logger = logging.getLogger(__name__)

INVITE_TTL = timedelta(hours=72)
MAX_OPEN_LINKS = 5
PATIENT_LIMIT, PATIENT_WINDOW = 10, timedelta(hours=1)
ACCEPT_IP_LIMIT, ACCEPT_IP_WINDOW = 10, timedelta(hours=1)
# Demo caregiver login -> the demo patient login whose consent record links them (app.services.auth._DEMO_ACCOUNTS)
DEMO_LINKS = {"caregiver1": "patient1"}

STATUS_PENDING, STATUS_ACTIVE, STATUS_EXPIRED, STATUS_REVOKED = "pending", "active", "expired", "revoked"

_TOKEN = re.compile(r"^[A-Za-z0-9_-]{20,128}$")


def utcnow() -> datetime:
    return datetime.now(UTC)


def mask_email(email: str) -> str:
    """First character of the local part, then ***, then the domain: a***@example.org."""
    local, _, domain = (email or "").partition("@")
    return f"{local[:1]}***@{domain}" if domain else "***"


@dataclass
class LinkRecord:
    id: str
    patient_id: str
    email: str
    token_sha256: str
    invited_by: str
    created_at: datetime
    expires_at: datetime
    accepted_at: datetime | None = None
    caregiver_username: str | None = None
    revoked_at: datetime | None = None
    revoked_by_role: str | None = None
    mrn: str | None = None   # filled for the admin's list only

    def status(self, now: datetime) -> str:
        if self.revoked_at is not None:
            return STATUS_REVOKED
        if self.accepted_at is not None:
            return STATUS_ACTIVE
        if now >= self.expires_at:
            return STATUS_EXPIRED
        return STATUS_PENDING


class CaregiverStore(Protocol):
    async def add(self, record: LinkRecord) -> None: ...
    async def get(self, link_id: str) -> LinkRecord | None: ...
    async def get_by_hash(self, token_sha256: str) -> LinkRecord | None: ...
    async def for_patient(self, patient_id: str) -> list[LinkRecord]: ...
    async def recent(self, limit: int) -> list[LinkRecord]: ...
    async def active_patients(self, caregiver: str) -> list[dict]:
        """[{"link_id", "patient_id", "first_name"}] for this caregiver's active links."""
        ...
    async def is_linked(self, caregiver: str, patient_id: str) -> bool: ...
    async def open_count(self, patient_id: str, now: datetime) -> int: ...
    async def has_open(self, patient_id: str, email: str, now: datetime) -> bool: ...
    async def other_login_exists(self, email: str) -> bool: ...
    async def account(self, username: str) -> dict | None: ...
    async def accept(self, link_id: str, at: datetime, username: str, new_password_hash: str | None) -> bool: ...
    async def revoke(self, link_id: str, at: datetime, by_role: str,
                     patient_id: str | None = None, caregiver: str | None = None) -> LinkRecord | None: ...
    async def ensure_demo_link(self, caregiver: str, patient_username: str, now: datetime) -> None: ...


class AccountExists(Exception):
    pass


class InviteRateLimited(Exception):
    pass


class SenderMissing(Exception):
    pass


class InviteInputError(ValueError):
    """A bad address or too many open links. The message is safe to show the patient."""


@dataclass
class Result:
    ok: bool
    status: str
    link_id: str | None = None
    email_ref: str | None = None
    provider: str | None = None
    # Console provider only, so the demo can show the link on screen. Kept out of repr and audit().
    invite_link: str | None = field(default=None, repr=False)
    # accept only: the caregiver's login name and the patient now linked. Kept out of repr and audit().
    username: str | None = field(default=None, repr=False)
    patient_id: str | None = field(default=None, repr=False)

    def audit(self) -> dict:
        return {k: v for k, v in self.__dict__.items()
                if k not in ("invite_link", "username", "patient_id") and v is not None}


INVITE_SUBJECT = "You are invited to see a PredictiveCare patient's reminders"


def build_invite_email(to: str, link: str, hours: int) -> VerificationEmail:
    """The invite names no patient: the person who invited you tells you who they are."""
    text = (
        "A PredictiveCare patient invited you as a caregiver. You will see their upcoming medication reminders, "
        "how often they took their doses, and their upcoming visits. Nothing else.\n\n"
        f"Open this link to accept:\n{link}\n\n"
        f"The link works once and expires in {hours} hours. The patient can remove your access at any time. "
        "If you did not expect this, ignore this message.\n\n"
        f"{DEMO_DISCLAIMER}\n"
    )
    href = html.escape(link, quote=True)
    body = (
        '<!doctype html><html lang="en"><body style="font-family:Arial,sans-serif;color:#1f2937;'
        'line-height:1.5;max-width:560px">'
        '<h1 style="font-size:20px">You are invited as a caregiver</h1>'
        "<p>A PredictiveCare patient invited you as a caregiver. You will see their upcoming medication reminders, "
        "how often they took their doses, and their upcoming visits. Nothing else.</p>"
        f'<p><a href="{href}" style="display:inline-block;background:#2563eb;color:#ffffff;'
        f'padding:10px 18px;border-radius:6px;text-decoration:none">Accept the invitation</a></p>'
        f'<p style="font-size:13px">Or paste this address into your browser:<br>{href}</p>'
        f'<p style="font-size:13px">The link works once and expires in {hours} hours. The patient can remove your '
        "access at any time. If you did not expect this, ignore this message.</p>"
        f'<p style="font-size:12px;color:#6b7280">{html.escape(DEMO_DISCLAIMER)}</p>'
        "</body></html>"
    )
    return VerificationEmail(to=to, subject=INVITE_SUBJECT, text=text, link=link, html=body)


class CaregiverService:
    def __init__(self, store: CaregiverStore, sender: EmailSender | None, accept_url: str,
                 clock: Callable[[], datetime] = utcnow, patient_limiter: SlidingWindowLimiter | None = None,
                 accept_limiter: SlidingWindowLimiter | None = None):
        self.store, self.sender, self.accept_url, self.clock = store, sender, accept_url, clock
        self.patient_limiter = patient_limiter or SlidingWindowLimiter(PATIENT_LIMIT, PATIENT_WINDOW, clock)
        self.accept_limiter = accept_limiter or SlidingWindowLimiter(ACCEPT_IP_LIMIT, ACCEPT_IP_WINDOW, clock)
        self._accept_lock = asyncio.Lock()

    def _link_for(self, token: str) -> str:
        sep = "&" if "?" in self.accept_url else "?"
        return f"{self.accept_url}{sep}{urlencode({'token': token})}"

    async def invite(self, patient: str, patient_id: str, email: str) -> Result:
        """Raises InviteInputError for a bad address or too many open links, InviteRateLimited over the limit,
        SenderMissing when no email sender is configured (the reads and revokes work without one)."""
        if self.sender is None:
            raise SenderMissing()
        try:
            address = normalize_email(email)
        except ValueError:
            raise InviteInputError("Enter a valid email address, like name@example.com.") from None
        if not self.patient_limiter.hit(f"patient:{patient}"):
            logger.info("caregiver.invite rate_limited")
            raise InviteRateLimited()
        now = self.clock()
        if await self.store.open_count(patient_id, now) >= MAX_OPEN_LINKS:
            raise InviteInputError(f"You can have at most {MAX_OPEN_LINKS} caregivers or pending invitations. "
                                   "Remove one first.")
        ref = email_ref(address)
        token = secrets.token_urlsafe(32)
        link_id = str(uuid.uuid4())
        common = {"link_id": link_id, "email_ref": ref, "provider": self.sender.name}
        if await self.store.other_login_exists(address) or await self.store.has_open(patient_id, address, now):
            # Same public shape as a real send: nothing stored, nothing mailed. The console demo gets a link whose
            # token was never stored, so it fails at accept.
            logger.info("caregiver.invite duplicate email_ref=%s", ref)
            decoy = self._link_for(token) if self.sender.name == "console" else None
            return Result(True, "duplicate", invite_link=decoy, **common)
        record = LinkRecord(id=link_id, patient_id=patient_id, email=address, token_sha256=hash_token(token),
                            invited_by=patient, created_at=now, expires_at=now + INVITE_TTL)
        await self.store.add(record)
        message = build_invite_email(address, self._link_for(token), int(INVITE_TTL.total_seconds() // 3600))
        try:
            sent = await asyncio.to_thread(self.sender.send, message)
        except EmailSendError as exc:
            # The invitation cannot be delivered, so it must not stay usable
            await self.store.revoke(link_id, now, "system")
            logger.warning("caregiver.invite send_failed email_ref=%s link_id=%s error=%s", ref, link_id, exc)
            return Result(False, "send_failed", **common)
        logger.info("caregiver.invite sent email_ref=%s link_id=%s provider=%s", ref, link_id, sent.provider)
        return Result(True, "sent", invite_link=sent.verification_link, **common)

    def accept_allowed(self, ip: str) -> bool:
        return not ip or self.accept_limiter.hit(f"ip:{ip}")

    async def accept(self, token: str, password: str, hash_password: Callable[[str], str],
                     verify_password: Callable[[str, str], bool], failures=None) -> Result:
        """invalid_or_expired for an unknown, used, revoked or expired token, or an address another kind of login
        took since; wrong_password when the address already has a caregiver account and the password is not its.

        failures: the per-account sign-in failure counter (auth.login_failures). A wrong password here counts as a
        failed sign-in of that account, and a blocked account answers rate_limited, so a token cannot be used to
        guess an existing caregiver's password faster than /auth/login allows."""
        invalid = Result(False, "invalid_or_expired")
        if not isinstance(token, str) or not _TOKEN.match(token):
            return invalid
        record = await self.store.get_by_hash(hash_token(token))
        now = self.clock()
        if record is None or record.status(now) != STATUS_PENDING:
            logger.info("caregiver.accept rejected")
            return invalid
        common = {"link_id": record.id, "email_ref": email_ref(record.email)}
        async with self._accept_lock:
            if await self.store.other_login_exists(record.email):
                logger.info("caregiver.accept other_login email_ref=%s", common["email_ref"])
                return Result(False, "invalid_or_expired", **common)
            existing = await self.store.account(record.email)
            new_hash = None
            if existing:
                if failures is not None and failures.blocked(record.email):
                    return Result(False, "rate_limited", **common)
                if not await asyncio.to_thread(verify_password, password, existing["password_hash"]):
                    if failures is not None:
                        failures.record(record.email)
                    logger.info("caregiver.accept wrong_password email_ref=%s link_id=%s", common["email_ref"],
                                record.id)
                    return Result(False, "wrong_password", **common)
            else:
                new_hash = await asyncio.to_thread(hash_password, password)
            try:
                if not await self.store.accept(record.id, now, record.email, new_hash):
                    return Result(False, "invalid_or_expired", **common)
            except AccountExists:
                return Result(False, "invalid_or_expired", **common)
        status = "linked" if existing else "created"
        logger.info("caregiver.accept %s email_ref=%s link_id=%s", status, common["email_ref"], record.id)
        return Result(True, status, username=record.email, patient_id=record.patient_id, **common)

    async def revoke_by_patient(self, patient_id: str, link_id: str) -> Result:
        record = await self.store.revoke(link_id, self.clock(), "patient", patient_id=patient_id)
        if record is None:
            return Result(False, "not_found")
        logger.info("caregiver.revoke by=patient link_id=%s", record.id)
        return Result(True, "revoked", link_id=record.id, email_ref=email_ref(record.email),
                      patient_id=record.patient_id)

    async def revoke_by_caregiver(self, caregiver: str, link_id: str) -> Result:
        """Only an accepted, not yet revoked link that names this caregiver; anything else is not_found."""
        record = await self.store.revoke(link_id, self.clock(), "caregiver", caregiver=caregiver)
        if record is None:
            return Result(False, "not_found")
        logger.info("caregiver.revoke by=caregiver link_id=%s", record.id)
        return Result(True, "revoked", link_id=record.id, email_ref=email_ref(record.email),
                      patient_id=record.patient_id)

    async def revoke_by_admin(self, link_id: str) -> Result:
        record = await self.store.revoke(link_id, self.clock(), "admin")
        if record is None:
            return Result(False, "not_found")
        logger.info("caregiver.revoke by=admin link_id=%s", record.id)
        return Result(True, "revoked", link_id=record.id, email_ref=email_ref(record.email),
                      patient_id=record.patient_id)

    async def links_for_patient(self, patient_id: str, full_email: bool) -> list[dict]:
        """The patient's own links. revoked_by is the role that ended a link ("patient", "admin" or "caregiver"), so
        the patient's page can say a caregiver stopped on its own; null while the link is open."""
        now = self.clock()
        return [{"id": r.id, "email": r.email if full_email else mask_email(r.email), "status": r.status(now),
                 "created_at": r.created_at.isoformat(), "expires_at": r.expires_at.isoformat(),
                 "accepted_at": r.accepted_at.isoformat() if r.accepted_at else None,
                 "revoked_at": r.revoked_at.isoformat() if r.revoked_at else None,
                 "revoked_by": r.revoked_by_role if r.revoked_at else None}
                for r in await self.store.for_patient(patient_id)]

    async def links_for_admin(self, limit: int = 100) -> list[dict]:
        """De-identified: the patient's MRN and a masked caregiver address, never a patient_id or a name."""
        now = self.clock()
        return [{"id": r.id, "mrn": r.mrn, "caregiver": mask_email(r.email), "status": r.status(now),
                 "created_at": r.created_at.isoformat(),
                 "revoked_by": r.revoked_by_role if r.revoked_at else None}
                for r in await self.store.recent(limit)]

    async def ensure_demo(self, username: str) -> None:
        """The demo caregiver's consent record for its demo patient (DEMO_LINKS), written once on first use."""
        for caregiver, patient in DEMO_LINKS.items():
            if username in (caregiver, patient):
                await self.store.ensure_demo_link(caregiver, patient, self.clock())
