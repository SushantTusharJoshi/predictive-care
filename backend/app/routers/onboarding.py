"""Onboarding routes: POST /onboarding/start, GET /onboarding/verify, POST /onboarding/complete.

main.py includes the router; app.data.patient_accounts.wire_onboarding() sets the service at startup
(Postgres store, SqlPatientAccounts, sender from EMAIL_PROVIDER). Until then every route answers 503.

/complete takes the password for the new patient login. It is hashed with bcrypt here and only the
hash goes to the service and the patient_accounts row; the login username is the verified email.

Responses are generic: /start answers the same for a new address and one that already has
an account, and /verify and /complete answer the same for an unknown, used or expired token.
Each body carries a request_id (the verification id) so it can be matched to the audit row.
"""
import asyncio
import os

from fastapi import APIRouter, Depends, HTTPException, Query, Request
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
    from app.data.onboarding_store import SqlPatientDirectory, SqlVerificationStore

    return OnboardingService(store=SqlVerificationStore(), patients=SqlPatientDirectory(), accounts=accounts,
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


MIN_PASSWORD_LEN = 10
MAX_PASSWORD_BYTES = 72  # bcrypt reads at most 72 bytes


class CompleteBody(BaseModel):
    token: str = Field(min_length=20, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    password: str = Field(min_length=MIN_PASSWORD_LEN, max_length=MAX_PASSWORD_BYTES, repr=False)
    display_name: str | None = Field(default=None, max_length=80)

    @field_validator("password")
    @classmethod
    def _password_fits_bcrypt(cls, v: str) -> str:
        if len(v.encode()) > MAX_PASSWORD_BYTES:
            raise ValueError(f"password must be at most {MAX_PASSWORD_BYTES} bytes")
        if not v.strip():
            raise ValueError("password cannot be blank")
        return v

    @field_validator("display_name")
    @classmethod
    def _clean_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = " ".join(v.split())
        if any(ord(c) < 32 for c in v):
            raise ValueError("display name has control characters")
        return v or None


def _invalid(result: OnboardingResult) -> JSONResponse:
    return JSONResponse(status_code=400, content={"status": "invalid_or_expired", "message": INVALID_MESSAGE,
                                                  "request_id": result.verification_id})


@router.post("/start", status_code=202)
async def start(body: StartBody, request: Request, service: OnboardingService = Depends(get_onboarding_service)):
    ip = request.client.host if request.client else ""
    try:
        result = await service.start_signup(body.email, ip=ip)
    except RateLimited:
        return JSONResponse(status_code=429, content={"status": "rate_limited",
                                                      "message": "Too many requests. Try again later."})
    if result.status == "send_failed":
        return JSONResponse(status_code=503, content={"status": "unavailable",
                                                      "message": "Email could not be sent right now. Try again later.",
                                                      "request_id": result.verification_id})
    content = {"status": "accepted", "message": START_MESSAGE, "request_id": result.verification_id}
    if result.verification_link:
        content["verification_link"] = result.verification_link
    return content


@router.get("/verify")
async def verify(token: str = Query(min_length=20, max_length=128, pattern=r"^[A-Za-z0-9_-]+$"),
                 service: OnboardingService = Depends(get_onboarding_service)):
    result = await service.verify(token)
    if not result.ok:
        return _invalid(result)
    return {"status": "verified", "message": "Email verified. Finish sign-up to open your portal.",
            "request_id": result.verification_id}


@router.post("/complete")
async def complete(body: CompleteBody, service: OnboardingService = Depends(get_onboarding_service)):
    from app.services.auth import pwd_ctx

    password_hash = await asyncio.to_thread(pwd_ctx.hash, body.password)
    result = await service.complete_signup(body.token, SignupProfile(display_name=body.display_name,
                                                                     password_hash=password_hash))
    if result.status == "no_unclaimed_patient":
        return JSONResponse(status_code=409, content={"status": "unavailable",
                                                      "message": "No demo patient record is free right now.",
                                                      "request_id": result.verification_id})
    if not result.ok:
        return _invalid(result)
    # username: what to sign in with (the verified email), so the page can sign the patient straight in.
    return {"status": "linked", "mrn": result.mrn, "username": result.username, "display_name": body.display_name,
            "request_id": result.verification_id}
