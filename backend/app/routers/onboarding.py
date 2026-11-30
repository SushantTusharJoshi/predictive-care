"""Onboarding routes: POST /onboarding/start, POST /onboarding/verify, POST /onboarding/complete.

POST /onboarding/verify takes the token in the body, so it stays out of proxy and platform request logs.
There is no GET form: the token never travels in a request URL.

main.py includes the router; app.data.patient_accounts.wire_onboarding() sets the service at startup
(Postgres store, SqlPatientAccounts, sender from EMAIL_PROVIDER). Until then every route answers 503.

/complete takes the password for the new patient login (hashed with bcrypt here; only the hash goes to the
service and the patient_accounts row; the login username is the verified email) and optional profile fields:
first_name, last_name, date_of_birth, phone, visit_type and visit_date. They are validated by
app.services.signup_profile; a bad value answers 422 with {"errors": {field: message}}. Nothing else is
prefilled: the service creates a new patient row with only these values.

Responses are generic: /start answers the same for a new address and one that already has
an account, and /verify and /complete answer the same for an unknown, used or expired token.
Each body carries a request_id (the verification id) so it can be matched to the audit row.
"""
import asyncio
import logging
import os

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from app.services.email_sender import sender_from_env
from app.services.onboarding import (
    MAX_EMAIL_LEN,
    OnboardingResult,
    OnboardingService,
    PatientAccounts,
    RateLimited,
    SignupProfile,
    normalize_email,
)
from app.services.rate_limit import SENSITIVE, client_ip, ip_key, limiter
from app.services.signup_profile import validate_profile

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/onboarding", tags=["onboarding"])

DEFAULT_VERIFY_URL = "http://localhost:3000/signup/verify"
START_MESSAGE = "If this address can receive mail, a verification link is on its way."
INVALID_MESSAGE = "This link is invalid or has expired. Start again to get a new one."

_service: OnboardingService | None = None


def set_onboarding_service(service: OnboardingService | None) -> None:
    global _service
    _service = service


def get_onboarding_service() -> OnboardingService:
    if _service is None:
        raise HTTPException(status_code=503, detail="Onboarding is not configured")
    return _service


def build_default_service(accounts: PatientAccounts) -> OnboardingService:
    """Postgres store and patient directory, sender from EMAIL_PROVIDER, link base from ONBOARDING_VERIFY_URL."""
    from app.data.onboarding_store import SqlVerificationStore

    return OnboardingService(store=SqlVerificationStore(), accounts=accounts,
                             sender=sender_from_env(),
                             verify_url=os.getenv("ONBOARDING_VERIFY_URL", DEFAULT_VERIFY_URL))


class StartBody(BaseModel):
    email: str = Field(min_length=3, max_length=MAX_EMAIL_LEN)

    @field_validator("email")
    @classmethod
    def _valid_email(cls, v: str) -> str:
        try:
            return normalize_email(v)
        except ValueError:
            raise ValueError("enter a valid email address") from None


MIN_PASSWORD_LEN = 12
MAX_PASSWORD_BYTES = 72  # bcrypt reads at most 72 bytes


class CompleteBody(BaseModel):
    token: str = Field(min_length=20, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    password: str = Field(min_length=MIN_PASSWORD_LEN, max_length=MAX_PASSWORD_BYTES, repr=False)
    # Optional profile fields, checked by validate_profile (field errors, 422). Bounded here so an
    # oversized body is refused before any parsing.
    first_name: str | None = Field(default=None, max_length=200, repr=False)
    last_name: str | None = Field(default=None, max_length=200, repr=False)
    date_of_birth: str | None = Field(default=None, max_length=40, repr=False)
    phone: str | None = Field(default=None, max_length=40, repr=False)
    visit_type: str | None = Field(default=None, max_length=40)
    visit_date: str | None = Field(default=None, max_length=40, repr=False)
    allergies: str | None = Field(default=None, max_length=1200, repr=False)   # comma separated substances

    @field_validator("password")
    @classmethod
    def _password_fits_bcrypt(cls, v: str) -> str:
        if len(v.encode()) > MAX_PASSWORD_BYTES:
            raise ValueError(f"password must be at most {MAX_PASSWORD_BYTES} bytes")
        if not v.strip():
            raise ValueError("password cannot be blank")
        return v


async def _audit(action: str, result: OnboardingResult, request: Request) -> None:
    """One audit row per step. result.audit() holds the email_ref pseudonym, never the address or the token.
    The created account is the actor of its own complete row (shown as "patient <MRN>" in the audit view)."""
    from app.data.database_pg import log_audit

    try:
        created = result.ok and result.username and result.patient_id
        await log_audit(result.username if created else "anonymous", "patient" if created else "", action,
                        "onboarding", patient_id=result.patient_id if created else None,
                        details=result.audit(), ip=client_ip(request))
    except Exception as exc:
        logger.warning("onboarding audit write failed error=%s", type(exc).__name__)


def _invalid(result: OnboardingResult) -> JSONResponse:
    return JSONResponse(status_code=400, content={"status": "invalid_or_expired", "message": INVALID_MESSAGE,
                                                  "request_id": result.verification_id})


@router.post("/start", status_code=202)
@limiter.limit(SENSITIVE, key_func=ip_key)
async def start(body: StartBody, request: Request, service: OnboardingService = Depends(get_onboarding_service)):
    ip = client_ip(request)
    try:
        result = await service.start_signup(body.email, ip=ip)
    except RateLimited:
        return JSONResponse(status_code=429, content={"status": "rate_limited",
                                                      "message": "Too many requests. Try again later."})
    await _audit("onboarding_start", result, request)
    if result.status == "send_failed":
        return JSONResponse(status_code=503, content={"status": "unavailable",
                                                      "message": "Email could not be sent right now. Try again later.",
                                                      "request_id": result.verification_id})
    content = {"status": "accepted", "message": START_MESSAGE, "request_id": result.verification_id}
    if result.verification_link:
        content["verification_link"] = result.verification_link
    return content


TOKEN_RULES = {"min_length": 20, "max_length": 128, "pattern": r"^[A-Za-z0-9_-]+$"}


class VerifyBody(BaseModel):
    token: str = Field(repr=False, **TOKEN_RULES)


@router.post("/verify")
@limiter.limit(SENSITIVE, key_func=ip_key)
async def verify(body: VerifyBody, request: Request, service: OnboardingService = Depends(get_onboarding_service)):
    return await _verify(body.token, request, service)


async def _verify(token: str, request: Request, service: OnboardingService):
    result = await service.verify(token)
    await _audit("onboarding_verify", result, request)
    if not result.ok:
        return _invalid(result)
    return {"status": "verified", "message": "Email verified. Finish sign-up to open your portal.",
            "request_id": result.verification_id}


@router.post("/complete")
@limiter.limit(SENSITIVE, key_func=ip_key)
async def complete(request: Request, body: CompleteBody, service: OnboardingService = Depends(get_onboarding_service)):
    from app.services.auth import pwd_ctx

    clean, errors = validate_profile(body.model_dump(include={"first_name", "last_name", "date_of_birth", "phone",
                                                              "visit_type", "visit_date", "allergies"}))
    if errors:
        return JSONResponse(status_code=422, content={"status": "invalid", "errors": errors})
    password_hash = await asyncio.to_thread(pwd_ctx.hash, body.password)
    result = await service.complete_signup(body.token, SignupProfile(
        first_name=clean.first_name, last_name=clean.last_name, date_of_birth=clean.date_of_birth,
        phone=clean.phone, visit_type=clean.visit_type, visit_date=clean.visit_date, password_hash=password_hash))
    await _audit("onboarding_complete", result, request)
    if not result.ok:
        return _invalid(result)
    allergies_saved = await _save_signup_allergies(result.username, result.patient_id, clean.allergies or ())
    # username: what to sign in with (the verified email), so the page can sign the patient straight in.
    return {"status": "created", "mrn": result.mrn, "username": result.username,
            "request_id": result.verification_id, "allergies_saved": allergies_saved}


async def _save_signup_allergies(username: str, patient_id: str, substances: tuple[str, ...]) -> bool:
    """The allergies typed at sign-up, as patient-reported entries. The account exists already, so a failure here
    does not undo it: the page says so and the patient adds them from the portal. The audit row holds ids only."""
    if not substances:
        return True
    from app.data import allergies_store
    from app.data.database_pg import log_audit

    try:
        ids = await allergies_store.add_many(patient_id, list(substances), source="patient", role="patient")
        await log_audit(username, "patient", "record_allergy", "onboarding", patient_id=patient_id,
                        details={"allergy_ids": ids, "status": "recorded"})
        return True
    except Exception as exc:
        logger.warning("signup allergies not saved error=%s", type(exc).__name__)
        return False
