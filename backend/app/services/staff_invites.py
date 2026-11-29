"""Admin-issued staff invitations: invite by email, accept with a password, log in with exactly the invited role.

    create_invite(admin, email, role, ...)  single-use token (only its sha256 is stored), 48 hour expiry,
                                            rate-limited per admin, link sent through the EmailSender
    list_invites()                          masked email (local part hidden, domain kept), role, status, MRNs
    revoke(invite_id)                       a pending invite only
    accept(token, password_hash)            creates the staff_accounts row with the invited role and the
                                            care-team rows, once

Roles: physician, nurse, pharmacist, coordinator. Admin and patient accounts can never be invited.
Care team: patient MRNs (the admin is de-identified, so MRNs are the only patient reference it uses) and/or
"same team as" an existing staff username. The MRNs become care_team rows on accept. The copied team does not:
its patients are held in care_team_requests until a physician on that patient's care team confirms (then the
care_team row is added) or declines (security review L-9). The new account sees none of them before that.

    pending_requests(physician)          held patients on this physician's care team, grouped by invite
    decide(physician, invite_id, ok)     confirm or decline those rows, once; never rows for the caller itself

An address that already has an account (staff, patient or a configured login), or a pending invite, gets the
same response as a new one: nothing is stored and nothing is mailed. Unknown, used, revoked and expired
tokens get one generic answer. Log lines and audit dicts carry an email_ref pseudonym and the invite id,
never the address, the token or the password.

The service talks to two small interfaces so tests can run without Postgres: InviteStore (staff_invites)
and StaffDirectory (staff_accounts, care_team, patients). The Postgres versions are in app.data.models_staff.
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

from app.services.email_sender import (
    DEMO_DISCLAIMER,
    EmailSender,
    EmailSendError,
    VerificationEmail,
    email_ref,
)
from app.services.onboarding import SlidingWindowLimiter, hash_token, normalize_email

logger = logging.getLogger(__name__)

INVITE_TTL = timedelta(hours=48)
INVITABLE_ROLES = ("physician", "nurse", "pharmacist", "coordinator")
MIN_PASSWORD_LEN = 12
MAX_CARE_TEAM_MRNS = 50
ADMIN_LIMIT, ADMIN_WINDOW = 20, timedelta(hours=1)
ACCEPT_IP_LIMIT, ACCEPT_IP_WINDOW = 10, timedelta(hours=1)

STATUS_PENDING, STATUS_ACCEPTED, STATUS_EXPIRED, STATUS_REVOKED = "pending", "accepted", "expired", "revoked"

_TOKEN = re.compile(r"^[A-Za-z0-9_-]{20,128}$")


def utcnow() -> datetime:
    return datetime.now(UTC)


def mask_email(email: str) -> str:
    """First character of the local part, then ***, then the domain: a***@example.org."""
    local, _, domain = (email or "").partition("@")
    return f"{local[:1]}***@{domain}" if domain else "***"


# --- records and interfaces ---

@dataclass
class InviteRecord:
    id: str
    email: str
    role: str
    token_sha256: str
    invited_by: str
    created_at: datetime
    expires_at: datetime
    care_team_mrns: list[str] = field(default_factory=list)
    same_team_as: str | None = None
    accepted_at: datetime | None = None
    revoked_at: datetime | None = None

    def status(self, now: datetime) -> str:
        if self.accepted_at is not None:
            return STATUS_ACCEPTED
        if self.revoked_at is not None:
            return STATUS_REVOKED
        if now >= self.expires_at:
            return STATUS_EXPIRED
        return STATUS_PENDING


class InviteStore(Protocol):
    async def add(self, record: InviteRecord) -> None: ...
    async def get(self, invite_id: str) -> InviteRecord | None: ...
    async def get_by_hash(self, token_sha256: str) -> InviteRecord | None: ...
    async def list_recent(self, limit: int) -> list[InviteRecord]: ...
    async def has_pending(self, email: str, now: datetime) -> bool: ...
    async def mark_accepted(self, invite_id: str, at: datetime) -> bool:
        """Set accepted_at only if the invite is still pending at `at`; True if this call set it."""
        ...
    async def mark_revoked(self, invite_id: str, at: datetime) -> bool:
        """Set revoked_at only if the invite is still pending at `at`; True if this call set it."""
        ...


class StaffDirectory(Protocol):
    async def account_exists(self, email: str) -> bool:
        """Any login already uses this address: a staff account, a patient account or a configured user."""
        ...
    async def staff_role(self, username: str) -> str | None:
        """The role of an existing staff login (configured or invited), None for anyone else."""
        ...
    async def team_of(self, username: str) -> list[str]:
        """patient_ids on this staff login's care team."""
        ...
    async def patient_id_for_mrn(self, mrn: str) -> str | None: ...
    async def create_account(self, username: str, role: str, password_hash: str, invited_by: str,
                             patient_ids: list[str], held: HeldTeam | None = None) -> None:
        """Insert staff_accounts, the care_team rows and the held (copied-team) rows in one transaction.

        Raise AccountExists on a duplicate."""
        ...
    async def requests_for_physician(self, physician: str) -> list[TeamRequest]:
        """Undecided held rows whose patient is on this physician's care team, one TeamRequest per invite."""
        ...
    async def decide_requests(self, invite_id: str, physician: str, decision: str, at: datetime) -> list[str]:
        """Mark the undecided rows of this invite whose patient is on the physician's care team (never rows held
        for the physician itself) as decided, and for "confirmed" add the care_team rows, in one transaction.
        Returns the patient_ids decided by this call (empty when there were none)."""
        ...
    async def request_counts(self, invite_ids: list[str]) -> dict[str, dict[str, int]]:
        """Per invite: how many held rows are pending, confirmed and declined. Counts only, no patient."""
        ...


@dataclass
class HeldTeam:
    """Patients copied from another staff member's team, held until a physician on their team confirms."""
    invite_id: str
    source: str
    patient_ids: list[str]


@dataclass
class TeamRequest:
    invite_id: str
    staff_username: str
    staff_role: str
    source_username: str
    invited_by: str
    created_at: datetime
    mrns: list[str]


DECISION_CONFIRMED, DECISION_DECLINED = "confirmed", "declined"


class AccountExists(Exception):
    pass


class InviteRateLimited(Exception):
    pass


class InviteInputError(ValueError):
    """A bad role, MRN or same-team username. The message is safe to show the admin."""


# --- results (audit friendly: no address, no token) ---

@dataclass
class InviteResult:
    ok: bool
    status: str
    invite_id: str | None = None
    email_ref: str | None = None
    role: str | None = None
    care_team_count: int | None = None
    # accept only: patients of the copied team held until a physician on their team confirms (L-9)
    pending_count: int | None = None
    # create only: the invite copies another staff member's care team (same_team_as) on top of its MRNs
    same_team: bool | None = None
    provider: str | None = None
    # Console provider only, so the demo admin can copy the link. Kept out of repr and audit().
    invite_link: str | None = field(default=None, repr=False)
    # accept() only: the new login name (the invited email). Kept out of repr and audit().
    username: str | None = field(default=None, repr=False)

    def audit(self) -> dict:
        return {k: v for k, v in self.__dict__.items()
                if k not in ("invite_link", "username") and v is not None}


INVITE_SUBJECT = "You are invited to PredictiveCare"


def build_invite_email(to: str, link: str, role: str, hours: int) -> VerificationEmail:
    """The invite message, in the same shape as build_verification_email so every sender can send it."""
    text = (
        f"An administrator invited you to PredictiveCare as a {role}.\n\n"
        "Open this link, choose a password, then press Create account on the page:\n"
        f"{link}\n\n"
        f"The link works once and expires in {hours} hours. "
        "If you did not expect this, ignore this message.\n\n"
        f"{DEMO_DISCLAIMER}\n"
    )
    href = html.escape(link, quote=True)
    body = (
        '<!doctype html><html lang="en"><body style="font-family:Arial,sans-serif;color:#1f2937;'
        'line-height:1.5;max-width:560px">'
        "<h1 style=\"font-size:20px\">You are invited to PredictiveCare</h1>"
        f"<p>An administrator invited you as a <strong>{html.escape(role)}</strong>. Open the link below, "
        "choose a password, then press <strong>Create account</strong> on the page.</p>"
        f'<p><a href="{href}" style="display:inline-block;background:#2563eb;color:#ffffff;'
        f'padding:10px 18px;border-radius:6px;text-decoration:none">Accept the invitation</a></p>'
        f'<p style="font-size:13px">Or paste this address into your browser:<br>{href}</p>'
        f"<p style=\"font-size:13px\">The link works once and expires in {hours} hours. "
        "If you did not expect this, ignore this message.</p>"
        f'<p style="font-size:12px;color:#6b7280">{html.escape(DEMO_DISCLAIMER)}</p>'
        "</body></html>"
    )
    return VerificationEmail(to=to, subject=INVITE_SUBJECT, text=text, link=link, html=body)


# --- service ---

class StaffInviteService:
    def __init__(self, store: InviteStore, directory: StaffDirectory, sender: EmailSender, accept_url: str,
                 clock: Callable[[], datetime] = utcnow, admin_limiter: SlidingWindowLimiter | None = None,
                 accept_limiter: SlidingWindowLimiter | None = None):
        self.store, self.directory, self.sender = store, directory, sender
        self.accept_url = accept_url
        self.clock = clock
        self.admin_limiter = admin_limiter or SlidingWindowLimiter(ADMIN_LIMIT, ADMIN_WINDOW, clock)
        self.accept_limiter = accept_limiter or SlidingWindowLimiter(ACCEPT_IP_LIMIT, ACCEPT_IP_WINDOW, clock)
        self._accept_lock = asyncio.Lock()

    def _link_for(self, token: str) -> str:
        sep = "&" if "?" in self.accept_url else "?"
        return f"{self.accept_url}{sep}{urlencode({'token': token})}"

    async def _check_care_team(self, mrns: list[str], same_team_as: str | None) -> tuple[list[str], str | None]:
        cleaned = sorted({m.strip().upper() for m in mrns if m and m.strip()})
        if len(cleaned) > MAX_CARE_TEAM_MRNS:
            raise InviteInputError(f"at most {MAX_CARE_TEAM_MRNS} MRNs per invite")
        unknown = [m for m in cleaned if await self.directory.patient_id_for_mrn(m) is None]
        if unknown:
            raise InviteInputError(f"unknown MRN: {', '.join(unknown)}")
        peer = (same_team_as or "").strip() or None
        if peer is not None and await self.directory.staff_role(peer) not in INVITABLE_ROLES:
            raise InviteInputError("same_team_as must be an existing physician, nurse, pharmacist or coordinator")
        return cleaned, peer

    async def create_invite(self, invited_by: str, email: str, role: str, care_team_mrns: list[str] | None = None,
                            same_team_as: str | None = None) -> InviteResult:
        """Raises InviteInputError for a bad role, address, MRN or peer, InviteRateLimited when over the limit."""
        if role not in INVITABLE_ROLES:
            raise InviteInputError("role must be physician, nurse, pharmacist or coordinator")
        try:
            address = normalize_email(email)
        except ValueError:
            raise InviteInputError("enter a valid email address") from None
        if not self.admin_limiter.hit(f"admin:{invited_by}"):
            logger.info("staff_invite.create rate_limited")
            raise InviteRateLimited()
        mrns, peer = await self._check_care_team(care_team_mrns or [], same_team_as)

        ref = email_ref(address)
        now = self.clock()
        token = secrets.token_urlsafe(32)
        invite_id = str(uuid.uuid4())
        common = {"invite_id": invite_id, "email_ref": ref, "role": role, "care_team_count": len(mrns),
                  "same_team": peer is not None, "provider": self.sender.name}
        if await self.directory.account_exists(address) or await self.store.has_pending(address, now):
            # Same public shape as a real send: nothing stored, nothing mailed. The console demo
            # gets a link whose token was never stored, so it fails at accept.
            logger.info("staff_invite.create duplicate email_ref=%s", ref)
            decoy = self._link_for(token) if self.sender.name == "console" else None
            return InviteResult(True, "duplicate", invite_link=decoy, **common)

        record = InviteRecord(id=invite_id, email=address, role=role, token_sha256=hash_token(token),
                              invited_by=invited_by, created_at=now, expires_at=now + INVITE_TTL,
                              care_team_mrns=mrns, same_team_as=peer)
        await self.store.add(record)
        message = build_invite_email(address, self._link_for(token), role, int(INVITE_TTL.total_seconds() // 3600))
        try:
            sent = await asyncio.to_thread(self.sender.send, message)
        except EmailSendError as exc:
            # The invite cannot be delivered, so it must not stay usable.
            await self.store.mark_revoked(invite_id, now)
            logger.warning("staff_invite.create send_failed email_ref=%s invite_id=%s error=%s", ref, invite_id, exc)
            return InviteResult(False, "send_failed", **common)
        logger.info("staff_invite.create sent email_ref=%s invite_id=%s role=%s provider=%s",
                    ref, invite_id, role, sent.provider)
        return InviteResult(True, "sent", invite_link=sent.verification_link, **common)

    async def list_invites(self, limit: int = 100) -> list[dict]:
        now = self.clock()
        records = await self.store.list_recent(limit)
        copied = [r.id for r in records if r.same_team_as and r.accepted_at is not None]
        counts = await self.directory.request_counts(copied) if copied else {}
        return [{"id": r.id, "email_masked": mask_email(r.email), "role": r.role, "status": r.status(now),
                 "care_team_mrns": list(r.care_team_mrns), "same_team_as": r.same_team_as,
                 "invited_by": r.invited_by, "created_at": r.created_at.isoformat(),
                 "expires_at": r.expires_at.isoformat(),
                 # L-9: how many copied-team patients wait for, or got, a physician's decision
                 "team_confirmation": counts.get(r.id)}
                for r in records]

    async def revoke(self, invite_id: str) -> InviteResult:
        try:
            uuid.UUID(str(invite_id))
        except ValueError:
            return InviteResult(False, "not_pending")
        record = await self.store.get(invite_id)
        if record is None or not await self.store.mark_revoked(record.id, self.clock()):
            return InviteResult(False, "not_pending", invite_id=invite_id)
        logger.info("staff_invite.revoke invite_id=%s", record.id)
        return InviteResult(True, "revoked", invite_id=record.id, email_ref=email_ref(record.email), role=record.role)

    def accept_allowed(self, ip: str) -> bool:
        return not ip or self.accept_limiter.hit(f"ip:{ip}")

    async def accept(self, token: str, password_hash: str) -> InviteResult:
        """Generic invalid_or_expired for an unknown, used, revoked or expired token, or an address taken since."""
        invalid = InviteResult(False, "invalid_or_expired")
        if not isinstance(token, str) or not _TOKEN.match(token):
            return invalid
        record = await self.store.get_by_hash(hash_token(token))
        now = self.clock()
        if record is None or record.status(now) != STATUS_PENDING or record.role not in INVITABLE_ROLES:
            logger.info("staff_invite.accept rejected")
            return invalid
        ref = email_ref(record.email)
        common = {"invite_id": record.id, "email_ref": ref, "role": record.role}
        async with self._accept_lock:
            if await self.directory.account_exists(record.email):
                logger.info("staff_invite.accept account_exists email_ref=%s", ref)
                return InviteResult(False, "invalid_or_expired", **common)
            # Single use: the conditional update wins once, even with two tabs pressing the button.
            if not await self.store.mark_accepted(record.id, now):
                return InviteResult(False, "invalid_or_expired", **common)
            patient_ids = {pid for m in record.care_team_mrns if (pid := await self.directory.patient_id_for_mrn(m))}
            # L-9: the copied team is held, not granted; a physician on each patient's team confirms it
            held = None
            if record.same_team_as:
                copied = sorted(set(await self.directory.team_of(record.same_team_as)) - patient_ids)
                held = HeldTeam(invite_id=record.id, source=record.same_team_as, patient_ids=copied)
            try:
                await self.directory.create_account(record.email, record.role, password_hash, record.invited_by,
                                                    sorted(patient_ids), held=held)
            except AccountExists:
                return InviteResult(False, "invalid_or_expired", **common)
        pending = len(held.patient_ids) if held else None
        logger.info("staff_invite.accept created email_ref=%s invite_id=%s role=%s held=%s",
                    ref, record.id, record.role, pending or 0)
        return InviteResult(True, "created", care_team_count=len(patient_ids), pending_count=pending,
                            username=record.email, **common)

    # --- L-9: physician confirmation of a copied care team ---

    async def pending_requests(self, physician: str, full_names: bool) -> list[dict]:
        """The requests a physician may decide. The new account's email is masked unless full_names."""
        return [{"invite_id": r.invite_id,
                 "staff": r.staff_username if full_names else mask_email(r.staff_username),
                 "role": r.staff_role, "same_team_as": r.source_username, "invited_by": r.invited_by,
                 "created_at": r.created_at.isoformat(), "mrns": sorted(r.mrns), "patient_count": len(r.mrns)}
                for r in await self.directory.requests_for_physician(physician)]

    async def decide(self, physician: str, invite_id: str, confirm: bool) -> InviteResult:
        try:
            invite_id = str(uuid.UUID(str(invite_id)))
        except ValueError:
            return InviteResult(False, "not_pending")
        decision = DECISION_CONFIRMED if confirm else DECISION_DECLINED
        decided = await self.directory.decide_requests(invite_id, physician, decision, self.clock())
        if not decided:
            return InviteResult(False, "not_pending", invite_id=invite_id)
        logger.info("staff_invite.team_request %s invite_id=%s count=%s", decision, invite_id, len(decided))
        return InviteResult(True, decision, invite_id=invite_id, care_team_count=len(decided))
