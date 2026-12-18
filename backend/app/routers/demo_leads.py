"""One-click demo sign-in, with an optional email and consent, and the admin's list of those emails.

    POST /auth/demo-login    public: {username} or {username, email, consent}. Demo account names only. With no email
                             (the sign-in page's one-click buttons and /demo, owner decision 2026-12-17: no email
                             gate) nothing is stored. With an email, consent is required and the lead is recorded.
                             Either way it answers exactly as POST /auth/login does (token, role, name, ...)
    GET  /admin/demo-leads   admin: email, created_at and consent, newest first, paged. The demo admin login is
                             public, so it sees each address masked (email_masked); a real admin sees it in full

While demo logins are on, POST /auth/login refuses demo account names (app/main.py), so this form is the only way
into a demo account. Real accounts (AUTH_USERS, invited staff, sign-up patients) keep using /auth/login.

Limits: 10/minute per client address (slowapi, as on /auth/login) and 20/hour per email, counted in the same
limiter storage (RATE_LIMIT_STORAGE_URI) under a sha256 of the address.
Kept: the lower-case address, consent (always true: a row is written only with it), CONSENT_TEXT_VERSION, the time,
and ip_hash, an HMAC-SHA256 of the client address keyed with DEMO_LEAD_IP_SALT (else JWT_SECRET); never the address.
Retention: rows older than RETENTION are deleted on every insert here and on every POST /ops/notify
(app/routers/notifications_ops.py; Railway ops-notify and notify.yml call it every 15 minutes).
The audit row of a demo sign-in carries the account and the consent text version, never the email.
"""
import hashlib
import hmac
import logging
import os
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from limits import parse
from pydantic import BaseModel, Field, StrictBool

import app.data.models_demo_leads  # noqa: F401  (creates demo_leads at init_db)
from app.data.database_pg import log_audit
from app.services import auth
from app.services.onboarding import normalize_email
from app.services.rate_limit import RATE_LIMITED_BODY, READ, client_ip, ip_key, limiter
from app.services.staff_invites import mask_email

logger = logging.getLogger(__name__)

router = APIRouter(tags=["demo-leads"])

# Shown beside the checkbox on the sign-in page (frontend/app/SignInPage.tsx). Change the version with the text.
CONSENT_TEXT = "Send me follow-up about PredictiveCare. I can ask for deletion anytime."
CONSENT_TEXT_VERSION = "2026-11-30"
RETENTION = timedelta(days=90)
EMAIL_LIMIT = parse("20/hour")
MAX_PAGE_SIZE = 100

NOT_DEMO = "This form signs in demo accounts only. Sign in to your own account with the form above."
BAD_EMAIL = "Enter a valid email address, like name@example.com."
NO_CONSENT = "Tick the box to agree to follow-up about PredictiveCare."


class DemoLeadStore:
    """What the routes need from storage (app.data.demo_leads_store.SqlDemoLeadStore on Postgres)."""
    async def add(self, *, email: str, consent_text_version: str, ip_hash: str, at: datetime) -> None: ...
    async def delete_before(self, cutoff: datetime) -> int: ...
    async def page(self, offset: int, limit: int) -> tuple[list[dict], int]: ...


_store: DemoLeadStore | None = None


def set_demo_lead_store(store: DemoLeadStore | None) -> None:
    global _store
    _store = store


def get_demo_lead_store() -> DemoLeadStore:
    global _store
    if _store is None:
        from app.data.demo_leads_store import SqlDemoLeadStore
        _store = SqlDemoLeadStore()
    return _store


def ip_hash(ip: str) -> str:
    salt = os.getenv("DEMO_LEAD_IP_SALT") or auth.JWT_SECRET
    return hmac.new(salt.encode(), ip.encode(), hashlib.sha256).hexdigest()


async def purge_expired(now: datetime | None = None) -> int:
    """Delete leads older than RETENTION; the count deleted. Never raises: a failure is logged, the next call retries."""
    try:
        return await get_demo_lead_store().delete_before((now or datetime.now(UTC)) - RETENTION)
    except Exception as exc:
        logger.warning("demo_leads purge failed error=%s", type(exc).__name__)
        return 0


class DemoLoginBody(BaseModel):
    username: str = Field(max_length=100)
    email: str = Field(default="", max_length=320, repr=False)
    consent: StrictBool | None = None


def _invalid(field: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=400, content={"detail": message, "field": field})


@router.post("/auth/demo-login")
@limiter.limit("10/minute", key_func=ip_key)
async def demo_login(request: Request, body: DemoLoginBody):
    user = auth.demo_user(body.username)
    if user is None:
        raise HTTPException(403, NOT_DEMO)
    if not body.email.strip():  # one-click: no lead, no email limit; the per-address limit above still applies
        token = auth.create_token(user)
        await log_audit(user["username"], user["role"], "login", "auth", details={"method": "demo_one_click"})
        return {"token": token, "role": user["role"], "name": user["name"], "username": user["username"],
                "demo": user["demo"]}
    try:
        email = normalize_email(body.email)
    except ValueError:
        return _invalid("email", BAD_EMAIL)
    if body.consent is not True:
        return _invalid("consent", NO_CONSENT)
    if limiter.enabled and not limiter.limiter.hit(EMAIL_LIMIT, "demo-login-email",
                                                   hashlib.sha256(email.encode()).hexdigest()):
        return JSONResponse(status_code=429, content=dict(RATE_LIMITED_BODY),
                            headers={"Retry-After": str(EMAIL_LIMIT.get_expiry())})
    now = datetime.now(UTC)
    await get_demo_lead_store().add(email=email, consent_text_version=CONSENT_TEXT_VERSION,
                                    ip_hash=ip_hash(client_ip(request)), at=now)
    await purge_expired(now)
    token = auth.create_token(user)
    await log_audit(user["username"], user["role"], "login", "auth",
                       details={"method": "demo_email_form", "consent_text_version": CONSENT_TEXT_VERSION})
    return {"token": token, "role": user["role"], "name": user["name"], "username": user["username"],
            "demo": user["demo"]}


admin_only = auth.require_role(auth.roles_with("view_admin"))


@router.get("/admin/demo-leads")
@limiter.limit(READ)
async def list_demo_leads(request: Request, page: int = Query(1, ge=1),
                          page_size: int = Query(50, ge=1, le=MAX_PAGE_SIZE), user: dict = Depends(admin_only)):
    rows, total = await get_demo_lead_store().page((page - 1) * page_size, page_size)
    masked = auth.is_demo_login(user["username"])
    leads = [{"email_masked" if masked else "email": mask_email(r["email"]) if masked else r["email"],
              "created_at": r["created_at"].isoformat() if r["created_at"] else None, "consent": r["consent"]}
             for r in rows]
    await log_audit(user["username"], user["role"], "list_demo_leads", "admin/demo-leads",
                       details={"page": page, "count": len(leads)})
    return {"leads": leads, "page": page, "page_size": page_size, "total": total, "masked": masked,
            "retention_days": RETENTION.days}
