"""Authentication, RBAC, and JWT token management for PredictiveCare v3.1."""
import hmac
import json
import logging
from collections.abc import Callable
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

# PC-R1: what each role may do. Which patients and which fields it may see is in app/services/visibility.py.
# Route role lists come from here through roles_with(permission), so this table is the single source.
ROLE_PERMISSIONS = {
    # System overview and oversight on de-identified data. Never approves, rejects or overrides.
    "admin": ["view_patients", "view_deidentified", "view_predictions", "view_admin", "view_alerts",
              "manage_users", "view_ml_metrics", "view_audit", "view_hitl", "view_scheduling",
              "view_oversight", "flag_decisions", "invite_staff"],
    "physician": ["view_patients", "search_patients", "view_clinical", "view_predictions", "view_alerts",
                  "approve_recommendations", "view_shap", "view_trust_scores", "view_longitudinal",
                  "view_adherence", "view_reminders", "view_scheduling", "view_hitl", "view_ml_metrics",
                  "override_predictions", "create_patients", "record_responses", "create_recommendations",
                  "classify_prescriptions"],
    "nurse": ["view_patients", "search_patients", "view_clinical", "view_alerts", "view_adherence",
              "view_reminders", "view_scheduling", "view_hitl", "approve_recommendations", "record_responses"],
    # Pharmacy is shared: every patient's medications, refills and adherence, nothing clinical.
    "pharmacist": ["view_patients", "search_patients", "view_medications", "view_adherence", "view_reminders",
                   "view_refills", "view_inventory", "flag_refills", "classify_prescriptions"],
    # Names, contact and scheduling for care-team patients; no clinical details.
    "coordinator": ["view_patients", "search_patients", "view_contact", "view_alerts", "view_scheduling",
                    "create_recommendations", "schedule_visits"],
    "patient": ["view_own_record", "view_own_visits", "view_reminders", "view_adherence", "record_responses"],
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
               "flag_decisions", "flag_refills", "schedule_visits", "invite_staff"}

USERS = build_users()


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
    """Restricted demo if read-only is on and the token or the live user table marks the name as demo.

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
            "demo": False}


def _authenticate_account(username: str, password: str) -> dict | None:
    """An invited staff account first, else a sign-up account: always the patient role, never a demo account."""
    staff = _authenticate_staff(username, password)
    if staff is not False:
        return staff
    account = _account_lookup(username) if _account_lookup else None
    if not account or not account.get("password_hash"):
        # The same bcrypt work as a wrong password, so the response time does not say whether the account exists
        pwd_ctx.verify(password, _NO_ACCOUNT_HASH)
        return None
    if not pwd_ctx.verify(password, account["password_hash"]):
        return None
    return {"username": account["username"], "role": "patient", "name": account.get("name") or "Patient",
            "demo": False}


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


def create_token(user: dict) -> str:
    """Create a JWT token from user info dict."""
    payload = {
        "sub": user["username"],
        "role": user["role"],
        "name": user["name"],
        "demo": _restricted(user.get("demo", False), user["username"]),
        "exp": datetime.now(UTC) + timedelta(hours=JWT_EXPIRE_HOURS),
        "iat": datetime.now(UTC),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def verify_token(token: str) -> dict | None:
    """Decode and validate a JWT token."""
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        return payload
    except JWTError:
        return None


def has_permission(role: str, permission: str) -> bool:
    return permission in ROLE_PERMISSIONS.get(role, [])


def _extract_user(authorization: str | None) -> dict:
    """Extract user from Authorization header."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "Missing or invalid Authorization header")
    token = authorization.replace("Bearer ", "")
    payload = verify_token(token)
    if not payload:
        raise HTTPException(401, "Invalid or expired token")
    username = payload.get("sub", "unknown")
    return {
        "username": username,
        "role": payload.get("role", ""),
        "name": payload.get("name", ""),
        "demo": is_demo_user(username, payload.get("demo")),
    }


# What it does: a FastAPI dependency that checks the token, the role, and the demo restriction.
# Catch it: "Your public demo shares an admin login. How do you stop it approving or reading the audit log?"
# Card: docs/cards/rbac-demo.md
def require_role(allowed_roles: list[str], permission: str | None = None):
    """FastAPI dependency that enforces RBAC.
    Usage: user = Depends(require_role(["admin", "physician"]))
    With `permission`, a demo account is refused even when its role is allowed.
    """
    async def _dependency(authorization: str = Header(None)) -> dict:
        # STEP: verify the JWT and read role and demo flag (401 if invalid)
        user = _extract_user(authorization)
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
