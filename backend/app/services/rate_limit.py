"""The one request limiter for every route (slowapi), its keys and its 429 body.

Keys:
    ip_key        anonymous routes: the client address (see client_ip)
    identity_key  authenticated routes (the default): the verified JWT subject, or a digest of the ops token.
                  slowapi checks the limit after FastAPI has run the route's dependencies, so the token
                  has already been accepted when this key is read. Anything else falls back to ip_key.

client_ip never trusts X-Forwarded-For on its own. With RATE_LIMIT_TRUSTED_PROXIES=0 (the default) it is the
peer address the ASGI server reports. Set it to the number of proxies in front of the app to use the entry that
the outermost of them appended; entries further left are client-supplied and ignored.

Storage: RATE_LIMIT_STORAGE_URI, default memory:// (per process). Any `limits` storage URI works, for example
redis://host:6379/0, memcached://host:11211 or mongodb://host:27017, and makes the counts shared across
processes. The matching client package must be installed; none is in requirements.txt.
"""
import hashlib
from urllib.parse import urlparse

from fastapi import Request
from fastapi.responses import JSONResponse
from limits.errors import ConfigurationError
from limits.storage import SCHEMES, Storage
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded

from app.config import get_settings
from app.services import auth

settings = get_settings()

# Per-route budgets for the newer routes (the older routes in main.py keep the limits they had).
READ = "60/minute"
WRITE = "20/minute"
# sign-in, password set or reset, token checks, and anything that sends email
SENSITIVE = "5/minute"

# slowapi calls the storage synchronously, so the async+ schemes of `limits` do not work here
SYNC_SCHEMES = sorted(name for name, cls in SCHEMES.items() if issubclass(cls, Storage))

RATE_LIMITED_BODY = {"status": "rate_limited", "message": "Too many requests. Try again later."}


def client_ip(request: Request) -> str:
    hops = settings.rate_limit_trusted_proxies
    if hops > 0:
        forwarded = [part.strip() for value in request.headers.getlist("x-forwarded-for")
                     for part in value.split(",") if part.strip()]
        if len(forwarded) >= hops:
            return forwarded[-hops]
    return request.client.host if request.client else "unknown"


def ip_key(request: Request) -> str:
    return f"ip:{client_ip(request)}"


def identity_key(request: Request) -> str:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme == "Bearer" and token:
        payload = auth.verify_token(token)
        if payload and payload.get("sub"):
            return f"user:{payload['sub']}"
        # Any other bearer token (the ops token) was accepted by the route's auth dependency before this runs,
        # so its digest names that caller without a second comparison or the token itself in the store.
        return "token:" + hashlib.sha256(token.encode()).hexdigest()[:32]
    return ip_key(request)


def rate_limited(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    """Same body on every route; the limit itself is not echoed. Retry-After is the limit's window."""
    return JSONResponse(status_code=429, content=dict(RATE_LIMITED_BODY),
                        headers={"Retry-After": str(exc.limit.limit.get_expiry())})


def build_limiter(storage_uri: str) -> Limiter:
    """Fails at startup on a bad URI. The message names only the scheme: the URI may hold a password."""
    scheme = urlparse(storage_uri).scheme or "(none)"
    if scheme not in SYNC_SCHEMES:
        raise RuntimeError(f"RATE_LIMIT_STORAGE_URI scheme {scheme!r} is not supported; use one of "
                           f"{', '.join(SYNC_SCHEMES)}")
    try:
        return Limiter(key_func=identity_key, storage_uri=storage_uri)
    except ConfigurationError as exc:
        raise RuntimeError(f"RATE_LIMIT_STORAGE_URI ({scheme}) could not be used: {exc}") from None


limiter = build_limiter(settings.rate_limit_storage_uri)
