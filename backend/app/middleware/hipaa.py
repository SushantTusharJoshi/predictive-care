"""HIPAA-aligned audit logging (a design control, not a compliance claim): logs patient-data requests by route
template and sets security headers (NFR-4.3.1). The audit_log rows come from the routes and from
audit_refused_phi_access in main.py; this middleware writes only the PHI_ACCESS app log line.
Data Flow: Request → Auth → HIPAA Audit → De-identify (if LLM) → Response → Audit Close.
"""
import logging
import re
import time

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

logger = logging.getLogger(__name__)

# Paths that access PHI and must be audit-logged on every outcome (allowed, refused or failed).
# Kept in step with PHI_MARKERS in tests/test_audit_coverage.py.
PHI_PATHS = ("/patients", "/search", "/stats", "/predict", "/schedule", "/audit", "/approvals", "/oversight",
             "/prescriptions", "/care-alerts")

_OUTCOMES = {401: "unauthenticated", 403: "denied", 404: "not_found", 422: "invalid", 429: "rate_limited"}


def is_phi_path(path: str) -> bool:
    return path.startswith(PHI_PATHS)


def unmatched_resource(path: str) -> str:
    """What the audit trail stores for a patient-data path no route matched: its prefix, never the raw path,
    which the caller wrote (and which could hold any text, of any length)."""
    prefix = next((p for p in PHI_PATHS if path.startswith(p)), "")
    return f"{prefix} (no matching route)"


def audit_outcome(status: int) -> str:
    """The outcome field written to audit_log for a response status."""
    if status < 400:
        return "allowed"
    if status >= 500:
        return "error"
    return _OUTCOMES.get(status, "rejected")


class HipaaAuditMiddleware(BaseHTTPMiddleware):
    """HIPAA-aligned design control, not a compliance claim: logs each patient-data request by route template
    and sets security headers on every response."""

    async def dispatch(self, request: Request, call_next):
        start = time.time()
        path = request.url.path

        # Extract client info for audit
        client_ip = request.client.host if request.client else "unknown"
        user_agent = request.headers.get("user-agent", "")[:500]

        response: Response = await call_next(request)

        # Log PHI access
        is_phi = is_phi_path(path)
        duration_ms = round((time.time() - start) * 1000, 1)

        if is_phi:
            # The route template, never the raw path: that holds patient ids, MRNs and medication names
            route = getattr(request.scope.get("route"), "path", None) or unmatched_resource(path)
            logger.info(
                "PHI_ACCESS path=%s method=%s status=%d ip=%s ua=%s duration_ms=%s",
                route, request.method, response.status_code, client_ip, user_agent, duration_ms,
            )

        # Add security headers
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        response.headers["Pragma"] = "no-cache"

        return response


_PII_VALUE_PATTERNS = re.compile(
    r"\b\d{3}-\d{2}-\d{4}\b"          # SSN  (XXX-XX-XXXX)
    r"|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}"  # email
    r"|\b(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b"  # US phone
)


def de_identify_for_llm(data: dict) -> dict:
    """Strip PII before sending patient data to an external LLM (Groq).
    Modelled on HIPAA Safe Harbor but narrower than its 18 identifiers: drops the name, ID, date of birth,
    address, phone, email, SSN and MRN fields by key, and redacts SSN, email and phone patterns in string values.
    """
    pii_keys = {"first_name", "last_name", "patient_id", "date_of_birth",
                "address_city", "address_state", "address_zip", "phone",
                "email", "ssn", "mrn", "name"}
    safe = {}
    for k, v in data.items():
        k_lower = k.lower()
        if any(pii in k_lower for pii in pii_keys):
            continue
        # Scan string values for PII patterns
        if isinstance(v, str) and _PII_VALUE_PATTERNS.search(v):
            safe[k] = "[REDACTED]"
        else:
            safe[k] = v
    return safe
