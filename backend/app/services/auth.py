"""Authentication, RBAC, and JWT token management for PredictiveCare v3.1."""
import asyncio
import hashlib
import hmac
import json
import logging
import secrets
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

from fastapi import Header, HTTPException
from jose import JWTError, jwt
from passlib.context import CryptContext

from app.config import get_settings

logger = logging.getLogger(__name__)

settings = get_settings()

JWT_SECRET = settings.jwt_secret
JWT_ALGORITHM = settings.jwt_algorithm
JWT_EXPIRE_HOURS = settings.jwt_expire_hours
# Production refuses to start with a shorter JWT_SECRET (security review L-4)
MIN_JWT_SECRET_LENGTH = 32

pwd_ctx = CryptContext(schemes=["bcrypt"], deprecated="auto")
# Checked against when no account matches a login, so an unknown name costs the same bcrypt time as a known one
_NO_ACCOUNT_HASH = pwd_ctx.hash("no-account-matches-this-login")

_DEMO_ACCOUNTS = {
    "admin": ("admin", "System Admin"),
    "physician": ("physician", "Dr. General"),
    "dr.patel": ("physician", "Dr. Anita Patel"),
    "nurse": ("nurse", "RN Williams"),
    "rn.williams": ("nurse", "RN Sarah Williams"),
    "coordinator": ("coordinator", "Care Coordinator"),
    "pharmacist": ("pharmacist", "Pharmacist"),
    "ph.chen": ("pharmacist", "PharmD Lin Chen"),
    # Patient logins: each maps to one existing patient through patient_accounts (app.data.assign_care_teams)
    "patient1": ("patient", "Demo Patient 1"),
    "patient2": ("patient", "Demo Patient 2"),
    "patient3": ("patient", "Demo Patient 3"),
    # FR-3.3.5: a family caregiver linked to patient1 by a consent record (app/services/caregivers.py)
    "caregiver1": ("caregiver", "Demo Caregiver 1"),
}


def demo_logins_enabled(cfg=settings) -> bool:
    if cfg.demo_logins is not None:
        return cfg.demo_logins
    return cfg.environment != "production"


def build_users(cfg=settings) -> dict:
    """Users from AUTH_USERS (bcrypt hashes), plus demo accounts when demo logins are on."""
    users = {}
    if demo_logins_enabled(cfg):
        for username, (role, name) in _DEMO_ACCOUNTS.items():
            users[username] = {"password": pwd_ctx.hash(username), "role": role, "name": name, "demo": True}
    if cfg.auth_users:
        for username, info in json.loads(cfg.auth_users).items():
            if info["role"] not in ROLE_PERMISSIONS:
                raise ValueError(f"AUTH_USERS: unknown role '{info['role']}' for '{username}'")
            users[username] = {"password": info["password_hash"], "role": info["role"],
                               "name": info.get("name", username), "demo": False}
    return users


def default_password_users(users: dict) -> list[str]:
    """Accounts whose password is their username. Demo accounts are that by construction, so they skip bcrypt."""
    return [u for u in users if users[u].get("demo") or pwd_ctx.verify(u, users[u]["password"])]


def check_default_credentials(cfg=settings, users=None):
    """Refuse to run production with password=username accounts unless demo logins are opted in."""
    users = USERS if users is None else users
    defaults = default_password_users(users)
    if defaults and cfg.environment == "production" and cfg.demo_logins is not True:
        raise RuntimeError(
            f"Accounts with password equal to username in production: {', '.join(defaults)}. "
            "Set AUTH_USERS with bcrypt hashes, or set DEMO_LOGINS=true for a public synthetic-data demo."
        )
    if defaults:
        logger.warning("Demo logins active (password = username): %s", ", ".join(defaults))
    if not users:
        logger.warning("No users configured. Set AUTH_USERS or DEMO_LOGINS=true.")
    if not getattr(cfg, "environment_declared", True):
        inferred = " (from RAILWAY_ENVIRONMENT_NAME)" if cfg.environment == "production" else ""
        logger.error("ENVIRONMENT is not set: running as %s%s. Set ENVIRONMENT explicitly on every deploy; "
                     "the production guards (default JWT_SECRET, demo logins, console email) depend on it.",
                     cfg.environment, inferred)

    if cfg.environment == "production" and any(
        host in getattr(cfg, "database_url", "") for host in ("@localhost", "@127.0.0.1")
    ):
        raise RuntimeError("DATABASE_URL points at localhost in production. Set it to the hosted database.")

    if JWT_SECRET == "dev-secret-change-in-prod":
        if cfg.environment == "production":
            raise RuntimeError("JWT_SECRET is the default value. Set a strong secret before running in production.")
        logger.warning(
            "JWT_SECRET is set to the default value. "
            "Set a strong secret via the JWT_SECRET environment variable.",
        )
    if cfg.environment == "production" and len(JWT_SECRET) < MIN_JWT_SECRET_LENGTH:
        raise RuntimeError(
            f"JWT_SECRET is shorter than {MIN_JWT_SECRET_LENGTH} characters. "
            "Set a longer secret before running in production."
        )

# PC-R1: what each role may do. Which patients and which fields it may see is in app/services/visibility.py.
# Route role lists come from here through roles_with(permission), so this table is the single source.
ROLE_PERMISSIONS = {
    # System overview and oversight on de-identified data. Never approves, rejects or overrides.
    "admin": ["view_patients", "view_deidentified", "view_predictions", "view_admin", "view_alerts",
              "manage_users", "view_ml_metrics", "view_audit", "view_hitl", "view_scheduling",
              "view_oversight", "flag_decisions", "invite_staff", "revoke_caregiver_links"],
    "physician": ["view_patients", "search_patients", "view_clinical", "view_predictions", "view_alerts",
                  "approve_recommendations", "view_shap", "view_trust_scores", "view_longitudinal",
                  "view_adherence", "view_reminders", "view_scheduling", "view_hitl", "view_ml_metrics",
                  "override_predictions", "create_patients", "record_responses", "create_recommendations",
                  "classify_prescriptions", "confirm_care_team", "review_patient_prescriptions",
                  "record_encounters", "record_allergies", "correct_allergies", "check_interactions",
                  "acknowledge_alerts", "verify_doses"],
    "nurse": ["view_patients", "search_patients", "view_clinical", "view_alerts", "view_adherence",
              "view_reminders", "view_scheduling", "view_hitl", "approve_recommendations", "record_responses",
              "record_encounters", "record_allergies", "correct_allergies", "acknowledge_alerts", "verify_doses"],
    # Pharmacy is shared: every patient's medications, refills and adherence, nothing clinical.
    "pharmacist": ["view_patients", "search_patients", "view_medications", "view_adherence", "view_reminders",
                   "view_refills", "view_inventory", "flag_refills", "classify_prescriptions",
                   "review_patient_prescriptions", "record_refills", "record_allergies", "correct_allergies", "check_interactions"],
    # Names, contact and scheduling for care-team patients; no clinical details.
    "coordinator": ["view_patients", "search_patients", "view_contact", "view_alerts", "view_scheduling",
                    "create_recommendations", "schedule_visits", "acknowledge_alerts"],
    "patient": ["view_own_record", "view_own_visits", "view_reminders", "view_adherence", "record_responses",
                "submit_prescriptions", "record_allergies", "manage_caregivers"],
    # FR-3.3.5: family caregiver. Not staff (no two-factor requirement) and no patient scope in visibility.py, so every
    # patient route refuses it; it reads only the caregiver summary of a patient whose active consent names it.
    "caregiver": ["view_caregiver_summary"],
}

ALL_ROLES = list(ROLE_PERMISSIONS)


def roles_with(permission: str) -> list[str]:
    """Roles that hold a permission, for require_role's allowed list."""
    return [r for r, perms in ROLE_PERMISSIONS.items() if permission in perms]


# PC-F16: with DEMO_READ_ONLY=true, demo accounts see synthetic data but cannot take actions
# that a real clinician or admin would own. Off by default: listed demo accounts act with their full role.
# Real AUTH_USERS keep their full role permissions either way.
DEMO_DENIED = {"approve_recommendations", "override_predictions", "create_patients",
               "view_audit", "manage_users", "record_responses", "create_recommendations",
               "flag_decisions", "flag_refills", "schedule_visits", "invite_staff", "confirm_care_team",
               "review_patient_prescriptions", "record_refills", "record_encounters", "acknowledge_alerts",
               "verify_doses"}

USERS = build_users()


class LoginFailures:
    """Failed logins per username, on top of the per-address limit on /auth/login (in-process, per worker).

    A name with `limit` failures inside `window` is refused until the oldest ages out; a successful login clears
    its count. Any name is counted, known or not, so the 429 says nothing about whether an account exists. Demo
    logins are not counted: their passwords are public, so a limit would only let anyone lock the demo.
    Names are kept as sha256 digests, never in the clear.
    """

    MAX_KEYS = 10_000

    def __init__(self, limit: int = 5, window: timedelta = timedelta(minutes=5),
                 clock: Callable[[], datetime] = lambda: datetime.now(UTC)):
        self.limit, self.window, self.clock = limit, window, clock
        self._fails: dict[str, deque[datetime]] = {}

    @staticmethod
    def _key(username) -> str | None:
        if not isinstance(username, str) or USERS.get(username, {}).get("demo"):
            return None
        return hashlib.sha256(username.strip().lower().encode()).hexdigest()

    def _recent(self, key: str, now: datetime) -> deque:
        q = self._fails.get(key, deque())
        while q and now - q[0] >= self.window:
            q.popleft()
        return q

    def blocked(self, username) -> bool:
        key = self._key(username)
        return key is not None and len(self._recent(key, self.clock())) >= self.limit

    def record(self, username) -> None:
        key = self._key(username)
        if key is None:
            return
        now = self.clock()
        if len(self._fails) >= self.MAX_KEYS:
            self._fails = {k: q for k, q in self._fails.items() if self._recent(k, now)}
        q = self._recent(key, now)
        q.append(now)
        self._fails[key] = q

    def clear(self, username) -> None:
        key = self._key(username)
        if key is not None:
            self._fails.pop(key, None)

    def reset(self) -> None:
        self._fails.clear()


login_failures = LoginFailures()


def _full_role_demo_accounts() -> set[str]:
    return {u.strip() for u in (getattr(settings, "demo_full_role", "") or "").split(",") if u.strip()}


def _restricted(flag, username: str | None = None) -> bool:
    """A demo account is view-only for actions unless it is listed in DEMO_FULL_ROLE (default: every demo account).

    DEMO_READ_ONLY=true makes every demo account view-only, admin included.
    """
    if not flag:
        return False
    if settings.demo_read_only:
        return True
    return username not in _full_role_demo_accounts()


def is_demo_user(username: str, claim: bool | None = None) -> bool:
    """Restricted demo if the token or the live user table marks the name as demo, and either read-only is on or
    the name is not in DEMO_FULL_ROLE (see _restricted).

    Checking the table too covers tokens issued before the claim existed.
    """
    return _restricted(bool(claim) or USERS.get(username, {}).get("demo", False), username)


def effective_permissions(role: str, demo: bool) -> list[str]:
    perms = ROLE_PERMISSIONS.get(role, [])
    return [p for p in perms if p not in DEMO_DENIED] if demo else list(perms)


# Email sign-up accounts live in patient_accounts, not in USERS. The lookup is set at startup
# (app.data.patient_accounts.wire_onboarding) and returns {"username", "password_hash", "name"} or None.
_account_lookup: Callable[[str], dict | None] | None = None


def set_account_lookup(lookup: Callable[[str], dict | None] | None) -> None:
    global _account_lookup
    _account_lookup = lookup


# Invited staff accounts live in staff_accounts (app.data.models_staff). Looked up before patient accounts;
# the lookup returns {"username", "role", "password_hash", "name"} or None, and only invitable roles log in.
STAFF_ACCOUNT_ROLES = ("physician", "nurse", "pharmacist", "coordinator")


def _default_staff_lookup(username: str) -> dict | None:
    from app.data.models_staff import lookup_staff_login
    return lookup_staff_login(username)


_staff_lookup: Callable[[str], dict | None] | None = _default_staff_lookup


def set_staff_lookup(lookup: Callable[[str], dict | None] | None) -> None:
    global _staff_lookup
    _staff_lookup = lookup


def _authenticate_staff(username: str, password: str) -> dict | None | bool:
    """An invited staff account with exactly its stored role. False when no staff account has this name."""
    staff = _staff_lookup(username) if _staff_lookup else None
    if not staff:
        return False
    if (staff.get("role") not in STAFF_ACCOUNT_ROLES or not staff.get("password_hash")
            or not pwd_ctx.verify(password, staff["password_hash"])):
        return None
    return {"username": staff["username"], "role": staff["role"], "name": staff.get("name") or staff["role"],
            "demo": False, "token_version": staff.get("token_version") or 0}


# FR-3.3.5: caregiver accounts live in caregiver_accounts (app.data.models_caregivers), created when a caregiver accepts
# a patient's invitation. Looked up after patient accounts; returns {"username", "password_hash", "name",
# "token_version"} or None. They sign in like patients: password only, no two-factor (caregivers are not staff).
def _default_caregiver_lookup(username: str) -> dict | None:
    from app.data.models_caregivers import lookup_caregiver_login
    return lookup_caregiver_login(username)


_caregiver_lookup: Callable[[str], dict | None] | None = _default_caregiver_lookup


def set_caregiver_lookup(lookup: Callable[[str], dict | None] | None) -> None:
    global _caregiver_lookup
    _caregiver_lookup = lookup


def _authenticate_caregiver(username: str, password: str) -> dict | None | bool:
    """A caregiver account, always the caregiver role. False when no caregiver account has this name."""
    carer = _caregiver_lookup(username) if _caregiver_lookup else None
    if not carer or not carer.get("password_hash"):
        return False
    if not pwd_ctx.verify(password, carer["password_hash"]):
        return None
    return {"username": carer["username"], "role": "caregiver", "name": carer.get("name") or "Caregiver",
            "demo": False, "token_version": carer.get("token_version") or 0}


def _authenticate_account(username: str, password: str) -> dict | None:
    """An invited staff account first, else a sign-up account (always the patient role), else a caregiver account.
    Never a demo account."""
    staff = _authenticate_staff(username, password)
    if staff is not False:
        return staff
    account = _account_lookup(username) if _account_lookup else None
    if not account or not account.get("password_hash"):
        carer = _authenticate_caregiver(username, password)
        if carer is not False:
            return carer
        # The same bcrypt work as a wrong password, so the response time does not say whether the account exists
        pwd_ctx.verify(password, _NO_ACCOUNT_HASH)
        return None
    if not pwd_ctx.verify(password, account["password_hash"]):
        return None
    return {"username": account["username"], "role": "patient", "name": account.get("name") or "Patient",
            "demo": False, "token_version": account.get("token_version") or 0}


def authenticate(username: str, password: str) -> dict | None:
    """Validate credentials and return user info (no token yet)."""
    if not isinstance(username, str) or not isinstance(password, str):
        return None
    user = USERS.get(username)
    if not user:
        return _authenticate_account(username, password)
    if not pwd_ctx.verify(password, user["password"]):
        return None
    return {"username": username, "role": user["role"], "name": user["name"],
            "demo": _restricted(user.get("demo", False), username)}


# /auth/login's answer for a demo account name while demo logins are on
DEMO_LOGIN_REFUSED = ("Demo accounts sign in with the demo section of the sign-in page: enter your email, "
                      "agree to follow-up, then choose a demo account.")


def is_demo_login(username) -> bool:
    """A demo account name while demo logins are on (USERS holds them only then). AUTH_USERS names are never demo."""
    return isinstance(username, str) and bool(USERS.get(username, {}).get("demo"))


def demo_user(username: str) -> dict | None:
    """The signed-in user for a demo account, the same dict authenticate() returns for it; None for any other name.

    No password check: demo passwords are public, and the email form on the sign-in page is the gate
    (POST /auth/demo-login in app/routers/demo_leads.py).
    """
    if not is_demo_login(username):
        return None
    user = USERS[username]
    return {"username": username, "role": user["role"], "name": user["name"], "demo": _restricted(True, username)}


def create_token(user: dict) -> str:
    """Create a JWT token from user info dict.

    tv: the account's token version (invited staff and sign-up accounts; a password reset increments it).
    mv: the account's two-factor session version (staff; enrolment, disable and an admin reset increment it).
    demo_account: issued to a demo login, so it stops working once demo logins are turned off.
    """
    payload = {
        "sub": user["username"],
        "role": user["role"],
        "name": user["name"],
        "demo": _restricted(user.get("demo", False), user["username"]),
        "tv": int(user.get("token_version") or 0),
        "mv": int(user.get("mfa_version") or 0),
        "exp": datetime.now(UTC) + timedelta(hours=JWT_EXPIRE_HOURS),
        "iat": datetime.now(UTC),
    }
    if USERS.get(user["username"], {}).get("demo"):
        payload["demo_account"] = True
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


# A sign-in that still needs its second factor (app/services/mfa.py) gets this short-lived token instead of a session.
# It carries typ "mfa"; _payload refuses any token with a typ, so it never opens a route.
MFA_TOKEN_TYPE = "mfa"


def create_mfa_token(user: dict, minutes: int = 5) -> str:
    """jti: a random id, stored once the challenge is used, so it works only once (app/routers/mfa.py)."""
    now = datetime.now(UTC)
    payload = {"sub": user["username"], "role": user["role"], "name": user["name"], "typ": MFA_TOKEN_TYPE,
               "tv": int(user.get("token_version") or 0), "mv": int(user.get("mfa_version") or 0),
               "jti": secrets.token_hex(16), "exp": now + timedelta(minutes=minutes), "iat": now}
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def verify_mfa_token(token: str) -> dict | None:
    """The payload of a valid, unexpired two-factor challenge token; None for anything else, a session token included."""
    payload = verify_token(token) if isinstance(token, str) and token else None
    if not payload or payload.get("typ") != MFA_TOKEN_TYPE:
        return None
    return payload


def verify_token(token: str) -> dict | None:
    """Decode and validate a JWT token."""
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        return payload
    except JWTError:
        return None


def has_permission(role: str, permission: str) -> bool:
    return permission in ROLE_PERMISSIONS.get(role, [])


def _payload(authorization: str | None) -> dict:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Missing or invalid Authorization header")
    token = authorization.replace("Bearer ", "")
    payload = verify_token(token)
    # a two-factor challenge token (typ "mfa") is not a session: only POST /auth/mfa/verify reads it
    if not payload or "typ" in payload:
        raise HTTPException(401, "Invalid or expired token")
    return payload


def _user_from(payload: dict) -> dict:
    username = payload.get("sub", "unknown")
    return {
        "username": username,
        "role": payload.get("role", ""),
        "name": payload.get("name", ""),
        "demo": is_demo_user(username, payload.get("demo")),
    }


def _extract_user(authorization: str | None) -> dict:
    """Extract user from Authorization header."""
    return _user_from(_payload(authorization))


def current_token_version(username: str, role: str | None = None) -> int | None:
    """The token version of the invited staff, sign-up or caregiver account behind a name, None when there is none.

    The same lookups, in the same order, as the login, so a token is checked against the account it was issued for.
    A caregiver token is checked against caregiver_accounts only (FR-3.3.5).
    """
    lookups = (_caregiver_lookup,) if role == "caregiver" else (_staff_lookup, _account_lookup)
    for lookup in lookups:
        account = lookup(username) if lookup else None
        if account:
            return int(account.get("token_version") or 0)
    return None


# Staff two-factor state (app/routers/mfa.py sets this at import): name -> {"version": n, "enrolled": bool}, or None
# when it cannot be read. Enrolment, disable and an admin reset move the version on, so older sessions of that account
# end. A real staff account that is not enrolled may use only the routes that set two-factor up (NFR-4.3.2).
MFA_ROLES = ("physician", "nurse", "coordinator", "pharmacist", "admin")
MFA_SETUP_REQUIRED = "Set up two-factor sign-in before using staff pages."
_mfa_state_lookup: Callable[[str], Awaitable[dict | None]] | None = None


def set_mfa_state_lookup(lookup: Callable[[str], Awaitable[dict | None]] | None) -> None:
    global _mfa_state_lookup
    _mfa_state_lookup = lookup


async def check_token_current(payload: dict) -> bool:
    """401 for a token its account no longer honours; True when it is a real staff account without two-factor yet.

    A demo token once its name is no longer a demo login (DEMO_LOGINS turned off). A token of an invited staff or
    sign-up account (a name with an @ that is not a configured login) whose version is older than the account's,
    which a password reset increments, or whose account is gone. A token without the claim counts as version 0.
    """
    username = payload.get("sub", "")
    if payload.get("demo_account") and not USERS.get(username, {}).get("demo"):
        raise HTTPException(401, "Invalid or expired token")
    if "@" in username and username not in USERS:
        current = await asyncio.to_thread(current_token_version, username, payload.get("role"))
        if current is None or current != payload.get("tv", 0):
            raise HTTPException(401, "Invalid or expired token")
    # a real staff account: its two-factor session version must match (demo logins never use two-factor)
    if (_mfa_state_lookup and payload.get("role") in MFA_ROLES and not payload.get("demo_account")
            and not USERS.get(username, {}).get("demo")):
        state = await _mfa_state_lookup(username)
        if state is None:
            raise HTTPException(503, "Sign-in check unavailable. Try again in a moment.")
        if state["version"] != int(payload.get("mv", 0) or 0):
            raise HTTPException(401, "Invalid or expired token")
        return not state["enrolled"]
    return False


# What it does: a FastAPI dependency that checks the token, the role, and the demo restriction.
# Catch it: "Your public demo shares an admin login. How do you stop it approving or reading the audit log?"
# Card: docs/cards/rbac-demo.md
def require_role(allowed_roles: list[str], permission: str | None = None, mfa_setup: bool = False):
    """FastAPI dependency that enforces RBAC.
    Usage: user = Depends(require_role(["admin", "physician"]))
    With `permission`, a demo account is refused even when its role is allowed.
    A real staff account without two-factor gets 403 (MFA_SETUP_REQUIRED) unless `mfa_setup` is set, which only the
    routes it needs to set two-factor up use (GET /auth/me and the /auth/mfa routes).
    """
    async def _dependency(authorization: str = Header(None)) -> dict:
        # STEP: verify the JWT and read role and demo flag (401 if invalid, or if the account no longer honours it)
        payload = _payload(authorization)
        setup_pending = await check_token_current(payload)
        # DECISION: a real staff account must enrol in two-factor sign-in before any other route (NFR-4.3.2)
        if setup_pending and not mfa_setup:
            raise HTTPException(403, MFA_SETUP_REQUIRED)
        user = _user_from(payload)
        # DECISION: is the role allowed on this endpoint?
        if user["role"] not in allowed_roles:
            raise HTTPException(403, "Your role is not authorized for this action")
        # DECISION: for actions, does this account (demo or real) hold the permission?
        if permission and permission not in ROLE_PERMISSIONS.get(user["role"], []):
            raise HTTPException(403, "Your role is not authorized for this action")
        if permission and permission not in effective_permissions(user["role"], user["demo"]):
            raise HTTPException(403, "Demo accounts are view-only for this action")
        # RETURN: the user, for audit logging in the route
        return user
    return _dependency


OPS_USER = {"username": "ops-token", "role": "machine", "name": "Ops automation", "demo": False}


def require_ops_token(authorization: str = Header(None)) -> dict:
    """FastAPI dependency for /ops: a machine token from OPS_TOKEN, never a user JWT.

    503 when OPS_TOKEN is unset (the routes are off), 401 for a missing or wrong token.
    The comparison is constant time, so response timing does not leak the token.
    """
    expected = settings.ops_token
    if not expected:
        raise HTTPException(503, "Ops endpoints are disabled: OPS_TOKEN is not set")
    scheme, _, given = (authorization or "").partition(" ")
    if scheme != "Bearer" or not hmac.compare_digest(given.encode(), expected.encode()):
        raise HTTPException(401, "Invalid ops token")
    return dict(OPS_USER)
