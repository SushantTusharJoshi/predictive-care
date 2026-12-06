"""PredictiveCare API: the single FastAPI entry point (uvicorn app.main:app).
Includes: patient creation, reminder dispatch, trust scoring, HITL, HIPAA audit.
"""
import asyncio
import logging
import threading
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Literal

import pandas as pd
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator
from slowapi.errors import RateLimitExceeded

from app.config import get_settings
from app.data import allergies_store
from app.data.audit_store import record_refusal
from app.data.database_pg import (
    SORT_DIRECTIONS,
    SORTABLE_COLUMNS,
    close_db,
    create_scheduling_recommendation,
    ensure_care_team,
    get_audit_log,
    get_dashboard_stats,
    get_longitudinal_analysis,
    get_medication_inventory,
    get_medication_reminders,
    get_patient_detail,
    get_patient_feature_status,
    get_patient_features,
    get_patient_refills,
    get_upcoming_visits,
    init_db,
    latest_trust_by_patient,
    list_pending_recommendations,
    log_audit,
    log_hitl_action,
    patient_diagnoses,
    patient_mrn,
    patients_by_ids,
    search_mode,
    search_patient_ids,
    search_patients,
    serve_candidate_inputs,
)
from app.data.models_scores import stored_scores_for  # also registers the NFR-4.4.2 score tables for init_db
from app.data.patient_accounts import wire_onboarding
from app.middleware.hipaa import HipaaAuditMiddleware, is_phi_path, unmatched_resource
from app.ml import next_conditions as next_conditions_model
from app.ml.drift import LABEL_WINDOW_DAYS
from app.ml.explain import top_factors
from app.ml.fairness_note import fairness_note, patient_groups
from app.ml.intervals import prediction_interval
from app.ml.sufficiency import insufficient
from app.ml.venn_abers import calibrated_range
from app.routers.approvals import apply_decision
from app.routers.approvals import router as approvals_router
from app.routers.mfa import login_state as mfa_login_state
from app.routers.onboarding import router as onboarding_router
from app.routers.portal import router as portal_router
from app.services import mfa as mfa_service
from app.services import visibility as vis
from app.services.auth import (
    ALL_ROLES,
    DEMO_LOGIN_REFUSED,
    authenticate,
    check_default_credentials,
    create_token,
    effective_permissions,
    is_demo_login,
    login_failures,
    require_ops_token,
    require_role,
    roles_with,
    verify_token,
)
from app.services.claim_reliability import get_claim_reliability
from app.services.claim_reliability import record_event as record_claim_event
from app.services.create_patient import create_patient
from app.services.narratives import longitudinal_narrative_result, risk_label, shap_narrative_result
from app.services.oversight import MIN_REASON_CHARS
from app.services.rate_limit import RATE_LIMITED_BODY, READ, client_ip, ip_key, limiter, rate_limited
from app.services.recommendation_window import visit_window
from app.services.reliance import DecisionTiming, timing_details
from app.services.reminders import (
    check_missed_doses,
    get_patient_reminder_schedule,
    record_patient_response,
)
from app.services.risk_bands import band_for
from app.services.specialty import specialty_for
from app.services.trust_score import compute_all_trust_scores, compute_trust_score, with_archetype

logger = logging.getLogger(__name__)
settings = get_settings()

MODELS = {}
FEATURE_COLS = []
METRICS = {}
KNN_INDEX = None
MODEL_INFO = {"version": None, "sha256": None, "as_of": None, "source": None}
DRIFT_BASELINE = {}
RELIABILITY = {}   # FR-3.1.3: per target, the test-slice reliability table from metrics.json (app.ml.intervals)
CBPE_REFERENCE = {}   # NFR-4.1.4: per target, the loaded model's stored cbpe_reference (None when it has none)
# Per target, the inputs its model names that the serving row does not provide (unservable_inputs, set by
# apply_bundle). Such a model is never scored: a missing input is refused, never filled with 0.
UNSERVABLE_INPUTS: dict[str, list[str]] = {}
RETRAINER = None


def metrics_view(metrics: dict) -> dict:
    """Per-target summary in the shape the admin page reads (auc, f1, precision,
    recall, feature_importances), plus the new fields. Test-slice numbers only."""
    if "targets" not in metrics:
        return {}
    view = {}
    for target, info in metrics["targets"].items():
        t = info.get("test")
        if not t:
            continue
        view[target] = {
            "auc": t["roc_auc"], "pr_auc": t["pr_auc"], "brier": t["brier"],
            "precision": t["precision"], "recall": t["recall"], "f1": t["f1"],
            "threshold": t["threshold"], "best_algorithm": info["selected"],
            "calibration": info["calibration"].get("method") or info["calibration"]["status"],
            "calibrated_metrics_valid": t["calibrated_metrics_valid"],
            "calibrated": info.get("calibrated", info["calibration"]["status"] == "applied"),
            "baseline_auc": info["candidates"]["logreg"]["test"]["roc_auc"],
            "version": metrics.get("version"), "label": metrics.get("label"),
            "fairness": info.get("fairness"),
            "bias_audit": info.get("bias_audit"),
            "feature_importances": [{"feature": f["feature"], "importance": f["mean_abs_shap"]}
                                    for f in info.get("feature_importances", [])],
        }
    return view


def unservable_inputs(bundle: dict) -> dict[str, list[str]]:
    """Per target, the inputs its model reads that the serving row does not provide; targets that are fine are left
    out. A model reads its own feature_cols (the bundle's feature_cols when it has none). Serving computes only
    database_pg.served_input_cols() and _feature_row builds the row from the bundle's feature_cols, so an input
    missing from either would reach the model as 0."""
    from app.data.database_pg import served_input_cols

    served = set(served_input_cols())
    row = list(bundle.get("feature_cols") or [])
    out = {}
    for name, entry in (bundle.get("models") or {}).items():
        own = getattr(entry.get("model"), "feature_cols", None) or row
        missing = [c for c in own if c not in served or c not in row]
        if missing:
            out[name] = missing
    return out


def reads_candidate_inputs(bundle: dict) -> bool:
    """True when a model in the bundle reads one of the 16 candidate inputs (app.ml.train.CANDIDATE_INPUT_COLS);
    only then does the per-patient serving path compute them (database_pg.serve_candidate_inputs)."""
    from app.ml.train import CANDIDATE_INPUT_COLS

    row = list(bundle.get("feature_cols") or [])
    reads = set(row)
    for entry in (bundle.get("models") or {}).values():
        reads |= set(getattr(entry.get("model"), "feature_cols", None) or row)
    return bool(reads & set(CANDIDATE_INPUT_COLS))


def apply_bundle(bundle: dict, metrics: dict, manifest: dict):
    """Serve a verified bundle: at startup, and as the hot-swap after a verified retrain.

    MODELS is updated in place without emptying it first, so a request during the
    swap sees the old or the new model, never no model.
    """
    global KNN_INDEX
    new_models = bundle["models"]
    unservable = unservable_inputs(bundle)
    UNSERVABLE_INPUTS.update(unservable)   # before the swap, so a refused model is never scored, not even once
    reads = reads_candidate_inputs(bundle)
    if reads:   # on before the swap, so a new model that reads them never meets a row without them
        serve_candidate_inputs(True)
    MODELS.update(new_models)
    for name in [n for n in MODELS if n not in new_models]:
        del MODELS[name]
    FEATURE_COLS[:] = bundle["feature_cols"]
    for name in [n for n in UNSERVABLE_INPUTS if n not in unservable]:   # never cleared: no gap without refusals
        del UNSERVABLE_INPUTS[name]
    serve_candidate_inputs(reads)   # off only now that the old models are gone
    for name, missing in UNSERVABLE_INPUTS.items():
        logger.error("Model %s for %s names inputs the serving row does not provide (%s); it will not be scored",
                     manifest.get("version"), name, ", ".join(missing))
    METRICS.clear()
    METRICS.update(metrics_view(metrics))
    DRIFT_BASELINE.clear()
    DRIFT_BASELINE.update(metrics.get("drift_baseline") or {})
    RELIABILITY.clear()
    RELIABILITY.update({t: (info.get("test") or {}).get("reliability") or []
                        for t, info in (metrics.get("targets") or {}).items()})
    CBPE_REFERENCE.clear()
    CBPE_REFERENCE.update({t: (info.get("test") or {}).get("cbpe_reference")
                           for t, info in (metrics.get("targets") or {}).items()})
    KNN_INDEX = bundle.get("knn")
    data = metrics.get("data") or {}
    MODEL_INFO.update(version=manifest["version"], sha256=manifest["sha256"], as_of=data.get("as_of"),
                      source=data.get("source"))
    logger.info("Loaded models %s (%s)", manifest["version"], ", ".join(MODELS))


def load_models():
    """Load the versioned bundle only if its sha256 matches the manifest (PC-N12)."""
    from pathlib import Path

    from app.ml import artifacts

    model_dir = Path(settings.model_dir)
    version = settings.model_version or None
    if artifacts.read_manifest(model_dir, version) is None:
        artifacts.download(model_dir)  # no-op unless MODEL_S3_URI is set and boto3 + creds exist
    try:
        bundle, metrics, manifest = artifacts.load_bundle(model_dir, version)
    except artifacts.ArtifactError as e:
        logger.error("Models not loaded: %s", e)
        return
    apply_bundle(bundle, metrics, manifest)


def get_retrainer():
    """One Retrainer per process; it runs `python -m app.ml.train`'s main() in a thread."""
    global RETRAINER
    if RETRAINER is None:
        from app.ml import train
        from app.ml.retrain import Retrainer

        RETRAINER = Retrainer(settings.model_dir, train_fn=lambda: train.main(["--model-dir", settings.model_dir]),
                              apply_fn=apply_bundle, current_version=lambda: MODEL_INFO["version"],
                              pinned_version=settings.model_version)
    return RETRAINER


def auth_users() -> dict:
    """The configured logins (AUTH_USERS plus demo accounts when on), read when called."""
    from app.services import auth
    return auth.USERS


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))
    await init_db()
    wire_onboarding()
    load_models()
    check_default_credentials()
    mfa_service.warn_if_key_missing(auth_users(), settings.environment)
    logger.info("PredictiveCare v3.1 started")
    yield
    await close_db()


app = FastAPI(title="PredictiveCare API", version="3.1.0", lifespan=lifespan)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, rate_limited)
app.add_middleware(HipaaAuditMiddleware)
app.include_router(onboarding_router)
app.include_router(approvals_router)



def cors_origins(cfg=settings) -> list[str]:
    """PC-N4: credentials are only shared with the configured frontend.

    FRONTEND_URL may hold a comma-separated list (for a preview URL). The old
    allow_origin_regex for any *.vercel.app site is gone: any Vercel user could have
    called the API with a visitor's credentials.
    """
    origins = [o.strip().rstrip("/") for o in cfg.frontend_url.split(",") if o.strip()]
    if cfg.environment != "production":
        origins += ["http://localhost:3000", "http://127.0.0.1:3000"]
    return sorted(set(origins))


app.add_middleware(CORSMiddleware, allow_origins=cors_origins(), allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])
app.include_router(portal_router)


def _caller(authorization: str | None) -> tuple[str, str]:
    """Who made the request, from the bearer token if it verifies; never raises."""
    scheme, _, token = (authorization or "").partition(" ")
    payload = verify_token(token) if scheme == "Bearer" and token else None
    if not payload:
        return "anonymous", ""
    return payload.get("sub", "unknown"), payload.get("role", "")


async def _audit_refused(request: Request, status: int) -> None:
    """Record a refused or failed patient-data request in the audit trail (app/data/audit_store.py).

    Only the route template, method, status, outcome, IP and user agent are stored:
    never the request body, query values or response content.
    """
    route = request.scope.get("route")
    resource = getattr(route, "path", None) or unmatched_resource(request.url.path)
    username, role = _caller(request.headers.get("authorization"))
    try:
        await record_refusal(username=username, role=role, method=request.method, route=resource,
                             patient_id=request.scope.get("path_params", {}).get("patient_id"), status=status,
                             ip=client_ip(request), user_agent=request.headers.get("user-agent", "")[:500])
    except Exception:
        logger.exception("Audit write failed for refused request %s %s", request.method, resource)


@app.middleware("http")
async def audit_refused_phi_access(request: Request, call_next):
    """Every access to patient data is audited: routes log their own successes, this records the refused and
    failed ones (401, 403, 404, 422, 429, 5xx) once each: one row per request, or a count in an aggregated row
    for 429s and for refusals past the per-identity budget (app/data/audit_store.py)."""
    if not is_phi_path(request.url.path):
        return await call_next(request)
    try:
        response = await call_next(request)
    except Exception:
        await _audit_refused(request, 500)
        raise
    if response.status_code >= 400:
        await _audit_refused(request, response.status_code)
    return response


# Paths whose bodies or queries carry passwords, tokens or email addresses. A 422 there names the field and the rule
# only: FastAPI's default body echoes the rejected value ("input") and the rule's context ("ctx").
CREDENTIAL_PATHS = ("/auth", "/onboarding", "/staff/invites")


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    if not request.url.path.startswith(CREDENTIAL_PATHS):
        return await request_validation_exception_handler(request, exc)
    errors = [{k: v for k, v in e.items() if k not in ("input", "ctx")} for e in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(errors)})


@app.exception_handler(Exception)
async def generic_error(request: Request, exc: Exception):
    """PC-N4: log the details server-side, return a body that leaks nothing."""
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


# ━━━ Health ━━━
@app.get("/health")
async def health():  # no limit: platform health checks call it, and it reads nothing
    return {"status": "healthy", "version": "3.1.0", "models_loaded": len(MODELS) > 0,
            "model_version": MODEL_INFO["version"],
            "hipaa_audit": True, "timestamp": datetime.now(UTC).isoformat()}


# ━━━ Auth ━━━
@app.post("/auth/login")
@limiter.limit("10/minute", key_func=ip_key)
async def login(request: Request):
    body = await request.json()
    username = body.get("username", "")
    # Demo accounts sign in through the email form (POST /auth/demo-login); real accounts are unaffected
    if is_demo_login(username):
        raise HTTPException(403, DEMO_LOGIN_REFUSED)
    # Per account, on top of the per-address limit above: a guesser spread over many addresses is slowed too
    if login_failures.blocked(username):
        return JSONResponse(status_code=429, content=dict(RATE_LIMITED_BODY),
                            headers={"Retry-After": str(int(login_failures.window.total_seconds()))})
    # bcrypt (about 0.2 s of CPU) and the account lookups are blocking: off the event loop, so a login does not
    # stall every other request in flight (docs/load/load-stress-2026-11-28.md)
    user = await asyncio.to_thread(authenticate, username, body.get("password", ""))
    if not user:
        login_failures.record(username)
        raise HTTPException(401, "Invalid credentials")
    login_failures.clear(username)
    # Real staff with two-factor on get a short challenge token, not a session (POST /auth/mfa/verify; NFR-4.3.2)
    mfa_state = await mfa_login_state(user)
    if "challenge" in mfa_state:
        return mfa_state["challenge"]
    token = create_token({**user, "mfa_version": mfa_state["mfa_version"]})
    await log_audit(user["username"], user["role"], "login", "auth")
    out = {"token": token, "role": user["role"], "name": user["name"], "username": user["username"],
           "demo": user["demo"]}
    if mfa_state["enrolment_required"]:  # real staff without two-factor: set it up before any staff route opens
        out["mfa_enrolment_required"] = True
    return out


@app.get("/auth/me")
@limiter.limit(READ)
async def whoami(request: Request, user=Depends(require_role(ALL_ROLES, mfa_setup=True))):
    """PC-R1: what this account may do and see, for the portal to build its screens from. No patient data.
    Open to a real staff account still setting up two-factor sign-in, so the nav and that page can load."""
    policy = vis.policy_for(user["role"])
    return {"username": user["username"], "role": user["role"], "name": user["name"], "demo": user["demo"],
            "permissions": effective_permissions(user["role"], user["demo"]),
            "visibility": {"scope": policy.scope, "view": policy.view, "field_groups": sorted(policy.groups),
                           "deidentified": policy.deidentified}}


# ━━━ Patient CRUD ━━━
class CreatePatientRequest(BaseModel):
    first_name: str
    last_name: str
    age: int = 50
    gender: str = "M"
    race: str = ""
    ethnicity: str = ""
    insurance_type: Literal["private", "medicare", "medicaid", "uninsured", "employer"] = "private"
    bmi: float = 25.0
    smoker: bool = False
    sdoh_risk_factors: list[str] = []
    city: str = ""
    state: str = ""
    zip: str = ""


@app.post("/patients")
@limiter.limit("30/minute")
async def create_new_patient(
    request: Request, body: CreatePatientRequest,
    user=Depends(require_role(roles_with("create_patients"), permission="create_patients")),
):
    """Create a patient → auto-classify adherence archetype → ready for predictions."""
    result = await create_patient(body.model_dump())
    # PC-R1: the new patient joins the seeded demo care team and the creating clinician's team
    await ensure_care_team(result["patient_id"], user["username"], user["role"])
    await log_audit(user["username"], user["role"], "create_patient",
                    result["patient_id"], patient_id=result["patient_id"])
    return result


@app.get("/patients")
@limiter.limit(f"{settings.rate_limit_per_minute}/minute")
async def list_patients(
    request: Request, q: str = "", archetype: str = "",
    page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200),
    sort_by: str = "last_name", sort_dir: str = "asc",
    user=Depends(require_role(roles_with("view_patients"))),
):
    by_risk = sort_by in LABEL_WINDOW_DAYS   # FR-3.3.1: a model target
    by_value = sort_by in VALUE_SORTS        # FR-3.3.1: adherence or trust score
    if (sort_by not in SORTABLE_COLUMNS and not by_risk and not by_value) or sort_dir not in SORT_DIRECTIONS:
        raise HTTPException(400, "Unsupported sort_by or sort_dir")
    if by_risk and user["role"] not in roles_with("view_predictions"):
        raise HTTPException(403, "Your role cannot sort patients by model risk")
    if by_value and user["role"] not in roles_with(VALUE_SORTS[sort_by][0]):
        raise HTTPException(403, f"Your role cannot sort patients by {VALUE_SORTS[sort_by][1]}")
    scope = vis.scope_filter(user)
    if not vis.sees(user["role"], "identity"):
        # PC-R1: de-identified roles search by MRN only and cannot order by name
        if q and search_mode(q.strip().lower()) != "mrn":
            raise HTTPException(403, "Your role can search patients by MRN only")
        if sort_by in ("first_name", "last_name"):
            sort_by = "age"
    if by_risk:
        if not (MODELS.get(sort_by) or {}).get("model") or not FEATURE_COLS:
            raise HTTPException(503, "Models not loaded")
        result = await _risk_sorted_page(q, archetype, page, page_size, sort_by, sort_dir, scope)
    elif by_value:
        values_for = _adherence_values if sort_by == "adherence_rate_90d" else latest_trust_by_patient
        result = await _value_sorted_page(q, archetype, page, page_size, values_for, sort_dir, scope, {"by": sort_by})
    else:
        result = await search_patients(q, archetype, page, page_size, sort_by, sort_dir, **scope)
    # DECISION: model risk on the list is shown to admins only
    if user["role"] == "admin":
        await _attach_list_risk(result["patients"])
    else:
        for p in result["patients"]:
            p["risk_scores"], p["risk_calibrated"] = None, None
    # FR-3.3.1: the nightly stored score per target as a band (no model call), for the roles that see model risk
    if user["role"] in roles_with("view_predictions"):
        result["stored_risk_status"] = await _attach_stored_risk(result["patients"])
    result["patients"] = vis.redact_rows(result["patients"], user["role"])
    await log_audit(user["username"], user["role"], "list_patients", f"page={page}")
    return result


LIST_FEATURE_CONCURRENCY = 5  # feature queries in flight per list request

# FR-3.3.1: sorting the list by a model target needs every matching patient's score, not just this page's. Scores
# come from the same features and models as the alert sweep (drift.load_live, newest DRIFT_MAX_PATIENTS), computed
# once per model version and kept for RISK_CACHE_TTL (risk does not change minute to minute; the data anchor is the
# data's latest encounter). Patients without a score (sign-up patients, or beyond the sample) sort last.
RISK_CACHE_TTL = timedelta(hours=4)
_RISK_CACHE: dict = {"key": None, "at": None, "scores": {}}
_RISK_LOCK = asyncio.Lock()


def _population_scores(every_patient: bool = False) -> dict[str, dict[str, float]]:
    """Runs in a worker thread: {patient_id: {target: score}} for the live sample, or for every live patient
    (the nightly batch, app/ml/batch_score.py, NFR-4.4.2)."""
    from app.ml import drift

    models = scorable_models()
    live = drift.load_live(limit=None if every_patient else settings.drift_max_patients)
    if live.empty:
        return {}
    X = live[list(FEATURE_COLS)]
    scores = {t: m.predict_proba(X)[:, 1] for t, m in models.items()}
    # FR-3.3.1: the adherence sort reads the same live rows (the model's adherence_rate_90d input)
    if "adherence_rate_90d" in live.columns:
        scores["adherence_rate_90d"] = live["adherence_rate_90d"].astype(float).to_numpy()
    return {str(pid): {t: float(scores[t][i]) for t in scores} for i, pid in enumerate(live["patient_id"])}


async def _risk_scores() -> dict[str, dict[str, float]]:
    now = datetime.now(UTC)
    async with _RISK_LOCK:
        c = _RISK_CACHE
        if c["key"] != MODEL_INFO["version"] or c["at"] is None or now - c["at"] > RISK_CACHE_TTL:
            c["scores"] = await asyncio.to_thread(_population_scores)
            c["key"], c["at"] = MODEL_INFO["version"], now
        return c["scores"]


async def _risk_sorted_page(q: str, archetype: str, page: int, page_size: int, target: str, sort_dir: str,
                            scope: dict) -> dict:
    """One page of the caller's patients ordered by one target's score; ties and unscored patients by id."""
    async def values_for(_ids):
        return {i: s[target] for i, s in (await _risk_scores()).items() if target in s}
    return await _value_sorted_page(q, archetype, page, page_size, values_for, sort_dir, scope, {"target": target})


async def _value_sorted_page(q: str, archetype: str, page: int, page_size: int, values_for, sort_dir: str,
                             scope: dict, sort_info: dict) -> dict:
    """One page of the caller's patients ordered by a value per patient (values_for(ids) -> {id: value}); ties and
    patients without a value by id."""
    ids = await search_patient_ids(q, archetype, **scope)
    values = await values_for(ids)
    scored = [i for i in ids if i in values]
    have = set(scored)
    sign = -1 if sort_dir == "desc" else 1
    scored.sort(key=lambda i: (sign * values[i], i))
    ordered = scored + sorted(i for i in ids if i not in have)
    start = (page - 1) * page_size
    total = len(ids)
    return {"patients": await patients_by_ids(ordered[start:start + page_size]), "total": total, "page": page,
            "page_size": page_size, "total_pages": max(1, (total + page_size - 1) // page_size),
            "sort": {**sort_info, "unscored": total - len(scored)}}


# FR-3.3.1: list sorts by a value that is not a model target, each for the roles that may already see it:
# the 90-day adherence rate the models read (view_adherence) and the lowest latest trust score over the
# patient's medications (view_trust_scores). Patients without a value sort last.
VALUE_SORTS = {"adherence_rate_90d": ("view_adherence", "adherence"),
               "trust_score": ("view_trust_scores", "trust score")}


async def _adherence_values(_ids=None) -> dict[str, float]:
    """{patient_id: adherence_rate_90d} from the cached live features (the same sample and anchor as risk sort)."""
    return {i: s["adherence_rate_90d"] for i, s in (await _risk_scores()).items() if "adherence_rate_90d" in s}



def _is_calibrated(data: dict) -> bool | None:
    """True/False when the bundle says whether this target's scores are calibrated, else None."""
    if "calibrated" in data:
        return bool(data["calibrated"])
    model = data.get("model")
    if model is not None and hasattr(model, "calibrator"):
        return bool(model.calibrator)
    return None


async def _attach_list_risk(patients: list[dict]) -> None:
    """Model risk for the patients on this page only, one batched predict per target.

    Same feature path as the prediction endpoint (get_patient_features, then _feature_row).
    With no models loaded, or no features for a patient, risk_scores is None.
    """
    if not patients:
        return
    if not (MODELS and FEATURE_COLS):
        for p in patients:
            p["risk_scores"], p["risk_calibrated"] = None, None
        return
    sem = asyncio.Semaphore(LIST_FEATURE_CONCURRENCY)

    async def features_for(pid) -> dict | None:
        async with sem:
            try:
                return await get_patient_features(str(pid))
            except Exception:
                logger.exception("Feature lookup failed for a patient list row")
                return None

    feats = await asyncio.gather(*(features_for(p.get("patient_id")) for p in patients))
    have = [i for i, f in enumerate(feats) if f]
    scores: list[dict] = [{} for _ in patients]
    rows = None
    if have:
        try:
            rows = pd.concat([_feature_row(feats[i]) for i in have], ignore_index=True)
        except MissingInputError:
            logger.exception("List risk not scored")
    if rows is not None:
        for name, data in live_targets_only(MODELS).items():
            model = data.get("model")
            if not model or _refused(name):
                continue
            try:
                probs = model.predict_proba(rows)[:, 1]
            except Exception:
                logger.exception("Batch prediction failed for %s", name)
                continue
            for j, i in enumerate(have):
                scores[i][name] = round(float(probs[j]), 4)
    calibrated = {name: _is_calibrated(data) for name, data in MODELS.items()}
    for p, s in zip(patients, scores, strict=True):
        p["risk_scores"] = s or None
        p["risk_calibrated"] = {k: calibrated.get(k) for k in s} if s else None


async def _attach_stored_risk(patients: list[dict]) -> str:
    """Each row's stored nightly scores (app/ml/batch_score.py) as `stored_risk`: {target: {band, calibrated,
    model_version, scored_at}}, or None when the patient has no stored score yet. The band is the risk cards' band
    (services/risk_bands.py); a score its model flagged uncalibrated gets no band, as on the patient page.
    "ok", or "unavailable" when the scores could not be read (every row None then, never a guessed band)."""
    try:
        stored = await stored_scores_for([p.get("patient_id") for p in patients])
        status = "ok"
    except Exception:
        logger.exception("Stored scores could not be read for a patient list page")
        stored, status = {}, "unavailable"
    for p in patients:
        s = live_targets_only(stored.get(str(p.get("patient_id"))) or {})
        p["stored_risk"] = {t: {"band": None if v["calibrated"] is False else band_for(v["score"]),
                                "calibrated": v["calibrated"] is not False, "model_version": v["model_version"],
                                "scored_at": v["scored_at"].isoformat()}
                            for t, v in sorted(s.items())} if s else None
    return status


@app.get("/search")
@limiter.limit(f"{settings.rate_limit_per_minute}/minute")
async def quick_search(request: Request, q: str = "",
    user=Depends(require_role(roles_with("search_patients")))):
    result = await search_patients(q=q, page=1, page_size=20, **vis.scope_filter(user))
    result["patients"] = vis.redact_rows(result["patients"], user["role"])
    await log_audit(user["username"], user["role"], "search_patients", "quick_search")
    return result


@app.get("/patients/me")
@limiter.limit(f"{settings.rate_limit_per_minute}/minute")
async def own_record(request: Request, user=Depends(require_role(roles_with("view_own_record")))):
    """PC-R1: a patient login's own record (medications, adherence, upcoming visits)."""
    patient_id = await vis.own_patient_id(user)
    record = await _patient_record(user, patient_id)
    await log_audit(user["username"], user["role"], "view_own_record", patient_id, patient_id=patient_id)
    return record


@app.get("/patients/{patient_id}")
@limiter.limit(f"{settings.rate_limit_per_minute}/minute")
async def patient_detail(request: Request, patient_id: str, user=Depends(require_role(ALL_ROLES))):
    patient_id = await vis.authorize_patient(user, patient_id)
    detail = await _patient_record(user, patient_id)
    await log_audit(user["username"], user["role"], "view_patient", patient_id, patient_id=patient_id)
    return detail


async def _patient_record(user: dict, patient_id: str) -> dict:
    """One patient's record as this role may see it. The caller has already authorized the patient."""
    detail = await get_patient_detail(patient_id)
    if not detail:
        raise HTTPException(404, "Patient not found")
    role = user["role"]
    if vis.sees(role, "visits"):
        detail["upcoming_visits"] = await get_upcoming_visits(patient_id)
    if vis.sees(role, "refills"):
        detail["refills"] = await get_patient_refills(patient_id)
    if vis.sees(role, "allergies"):
        detail["allergies"] = await allergies_store.list_active(patient_id)
    if vis.sees(role, "model"):
        try:
            detail["claim_reliability"] = await get_claim_reliability(patient_id)
        except Exception:
            logger.exception("Claim reliability failed for a patient detail request")
            detail["claim_reliability"] = {"error": "Claim check unavailable"}
    if role in roles_with("view_predictions"):
        if MODELS and FEATURE_COLS:
            try:
                detail["predictions"] = await _predictions_or_reason(patient_id, record=detail)
            except Exception:
                logger.exception("Prediction failed for a patient detail request")
                detail["predictions"] = {"error": "Prediction unavailable"}
        else:
            detail["predictions"] = {"error": "Models not loaded. Run: python -m app.ml.train"}
        if _shows_next_conditions(role):
            detail["next_conditions"] = await _next_conditions(patient_id)
    return vis.redact_record(detail, role)


async def _predictions_or_reason(patient_id: str, record: dict | None = None) -> dict:
    """Scores with SHAP, or {"status": "insufficient_data", "reason": ...} only for a patient who
    fails the per-patient data sufficiency rule (app.ml.sufficiency). 404 when there is no row.
    `record` (the patient record, when the caller has it) gives race and ethnicity to the fairness note."""
    features, reason = await get_patient_feature_status(patient_id)
    if features:
        return _predict_with_shap(features, record)
    if reason:
        return insufficient(reason)
    raise HTTPException(404, "Patient not found")


# ━━━ Predictions ━━━
@app.post("/predict/{patient_id}")
@limiter.limit("30/minute")
async def predict_patient(request: Request, patient_id: str,
    user=Depends(require_role(roles_with("view_predictions")))):
    patient_id = await vis.authorize_patient(user, patient_id)
    if not MODELS: raise HTTPException(503, "Models not loaded")
    preds = await _predictions_or_reason(patient_id)
    await log_audit(user["username"], user["role"], "run_prediction", patient_id, patient_id=patient_id)
    out = {"patient_id": patient_id, "mrn": await patient_mrn(patient_id), "predictions": preds}
    if _shows_next_conditions(user["role"]):
        out["next_conditions"] = await _next_conditions(patient_id)
    return vis.redact_record(out, user["role"])


# ━━━ Reminders (FR-3.2.1) ━━━
@app.get("/patients/{patient_id}/reminder-schedule")
@limiter.limit(f"{settings.rate_limit_per_minute}/minute")
async def reminder_schedule(request: Request, patient_id: str,
    user=Depends(require_role(roles_with("view_reminders")))):
    """Get today's full reminder schedule with trust scores and response status."""
    patient_id = await vis.authorize_patient(user, patient_id)
    schedule = await get_patient_reminder_schedule(patient_id)
    await log_audit(user["username"], user["role"], "view_reminder_schedule", patient_id, patient_id=patient_id)
    return {"patient_id": patient_id, "date": str(date.today()), "schedule": schedule}


class PatientResponseRequest(BaseModel):
    medication_name: str
    response: Literal["YES", "NO", "SNOOZE"]
    taken_time: str = ""
    # FR-3.2.2: optional free text for a "No"
    reason: str = Field("", max_length=500)


@app.post("/patients/{patient_id}/respond")
@limiter.limit(f"{settings.rate_limit_per_minute}/minute")
async def patient_respond(request: Request, patient_id: str, body: PatientResponseRequest,
    user=Depends(require_role(roles_with("record_responses"), permission="record_responses"))):
    """Record patient's response to a medication reminder.
    If trust < 0.6 and response is YES → flagged as Unverified (FR-3.2.4).
    """
    patient_id = await vis.authorize_patient(user, patient_id)
    reason = body.reason.strip()
    if reason and body.response != "NO":
        raise HTTPException(422, "A reason is recorded only with a No answer")
    result = await record_patient_response(
        patient_id, body.medication_name, body.response, body.taken_time or None, reason or None)
    if body.response in ("YES", "NO"):
        # goal 4 and 5: the claim updates the clinician-facing reliability in this same request
        try:
            await record_claim_event(patient_id, {"kind": "claim", "date": date.today().isoformat(),
                                                  "med": body.medication_name, "taken": body.response == "YES"})
        except Exception:
            # the answer itself is saved; the next claim, or the backfill, replays the history
            logger.exception("Claim reliability update failed after a dose answer")
    await log_audit(user["username"], user["role"], "patient_response", patient_id, patient_id=patient_id)
    return result


@app.get("/patients/{patient_id}/missed-doses")
@limiter.limit("30/minute")
async def missed_doses(request: Request, patient_id: str,
    user=Depends(require_role(roles_with("view_reminders")))):
    """FR-3.3.4: Check for 3+ consecutive missed doses → care team alert."""
    patient_id = await vis.authorize_patient(user, patient_id)
    result = await check_missed_doses(patient_id)
    await log_audit(user["username"], user["role"], "view_missed_doses", patient_id, patient_id=patient_id)
    return result


# ━━━ Trust Scores (FR-3.2.3) ━━━
@app.get("/patients/{patient_id}/trust-scores")
@limiter.limit("30/minute")
async def trust_scores(request: Request, patient_id: str,
    user=Depends(require_role(roles_with("view_trust_scores")))):
    """Compute live trust scores for all active medications."""
    patient_id = await vis.authorize_patient(user, patient_id)
    scores = [with_archetype(s) for s in await compute_all_trust_scores(patient_id)]
    await log_audit(user["username"], user["role"], "view_trust_scores", patient_id, patient_id=patient_id)
    return {"patient_id": patient_id, "trust_scores": scores}


@app.get("/patients/{patient_id}/trust-scores/{medication_name}")
@limiter.limit("30/minute")
async def trust_score_single(request: Request, patient_id: str, medication_name: str,
    user=Depends(require_role(roles_with("view_trust_scores")))):
    """Compute trust score for a specific medication."""
    patient_id = await vis.authorize_patient(user, patient_id)
    result = with_archetype(await compute_trust_score(patient_id, medication_name))
    result["medication_name"] = medication_name
    await log_audit(user["username"], user["role"], "view_trust_score", patient_id, patient_id=patient_id)
    return result


# ━━━ Legacy reminders endpoint (frontend compat) ━━━
@app.get("/patients/{patient_id}/reminders")
@limiter.limit(f"{settings.rate_limit_per_minute}/minute")
async def reminders(request: Request, patient_id: str,
    user=Depends(require_role(roles_with("view_reminders")))):
    patient_id = await vis.authorize_patient(user, patient_id)
    data = await get_medication_reminders(patient_id)
    await log_audit(user["username"], user["role"], "view_reminders", patient_id, patient_id=patient_id)
    return data


# ━━━ Similar Patients ━━━
SIMILAR_ADHERENCE_SQL = """
    SELECT patient_id::text AS pid, 100.0 * AVG(CASE WHEN taken THEN 1 ELSE 0 END) AS pct
    FROM adherence_events
    WHERE patient_id::text = ANY(:ids)
      AND event_date >= (SELECT MAX(event_date) FROM adherence_events) - 90
    GROUP BY patient_id
"""


async def _fill_similar_adherence(similar: list, prediction: dict) -> None:
    """Real 90-day adherence for each similar patient, anchored on the data's latest date like the features."""
    ids = [str(s.get("patient_id")) for s in similar if s.get("patient_id")]
    if not ids:
        return
    from sqlalchemy import text as sql_text

    from app.data.database_pg import get_async_session_factory
    async with get_async_session_factory()() as session:
        rows = (await session.execute(sql_text(SIMILAR_ADHERENCE_SQL), {"ids": ids})).all()
    pct = {r.pid: round(float(r.pct), 1) for r in rows if r.pct is not None}
    for s in similar:
        s["avg_adherence_pct"] = pct.get(str(s.get("patient_id")))
    known = [v for v in pct.values()]
    if prediction and known:
        prediction["predicted_adherence_rate"] = round(sum(known) / len(known), 1)


@app.get("/patients/{patient_id}/similar")
@limiter.limit("30/minute")
async def similar_patients(request: Request, patient_id: str,
    k: int = Query(10, ge=1, le=50),
    user=Depends(require_role(roles_with("view_shap")))):
    patient_id = await vis.authorize_patient(user, patient_id)
    if not KNN_INDEX: raise HTTPException(503, "KNN index not loaded")
    from app.ml.similar_patients import find_similar_patients, predict_from_similar
    detail = await get_patient_detail(patient_id)
    if not detail: raise HTTPException(404, "Patient not found")
    similar = find_similar_patients(patient_id, k=k, knn_data=KNN_INDEX)
    prediction = predict_from_similar(similar) if similar else {}
    await _fill_similar_adherence(similar, prediction)
    await log_audit(user["username"], user["role"], "view_similar", patient_id, patient_id=patient_id)
    # PC-R1: similar patients are mostly outside the caller's care team, so no names or ids
    return {"similar_patients": vis.redact_similar(similar), "predicted_behavior": prediction}


# ━━━ Longitudinal & SHAP ━━━
@app.get("/patients/{patient_id}/longitudinal")
@limiter.limit("30/minute")
async def longitudinal(request: Request, patient_id: str,
    user=Depends(require_role(roles_with("view_longitudinal")))):
    patient_id = await vis.authorize_patient(user, patient_id)
    trend_data = await get_longitudinal_analysis(patient_id)
    detail = await get_patient_detail(patient_id)
    result = await asyncio.to_thread(longitudinal_narrative_result, detail, trend_data)
    await log_audit(user["username"], user["role"], "view_longitudinal", patient_id, patient_id=patient_id)
    return {"trend_data": trend_data, "narrative": result["narrative"], "narrative_source": result["source"]}


@app.get("/patients/{patient_id}/adherence-trend")
@limiter.limit(f"{settings.rate_limit_per_minute}/minute")
async def adherence_trend(request: Request, patient_id: str,
    user=Depends(require_role(roles_with("view_adherence")))):
    patient_id = await vis.authorize_patient(user, patient_id)
    detail = await get_patient_detail(patient_id)
    if not detail: raise HTTPException(404, "Patient not found")
    await log_audit(user["username"], user["role"], "view_adherence_trend", patient_id, patient_id=patient_id)
    return {"recent_adherence": detail.get("recent_adherence", [])}


@app.get("/patients/{patient_id}/shap-narrative/{prediction_type}")
@limiter.limit("20/minute")
async def shap_narrative(request: Request, patient_id: str, prediction_type: str,
    user=Depends(require_role(roles_with("view_shap")))):
    patient_id = await vis.authorize_patient(user, patient_id)
    detail = await get_patient_detail(patient_id)
    if not detail: raise HTTPException(404, "Patient not found")
    if not MODELS or not FEATURE_COLS:
        raise HTTPException(503, "Models not loaded")
    features = await get_patient_features(patient_id)
    if not features:
        raise HTTPException(404, "No features for patient")
    detail["predictions"] = _predict_with_shap(features)
    pred_info = detail.get("predictions", {}).get(prediction_type)
    if not pred_info or isinstance(pred_info, str) or "error" in pred_info:
        raise HTTPException(404, "No prediction for this type")
    result = await asyncio.to_thread(shap_narrative_result, detail, pred_info, prediction_type,
                                     MODEL_INFO["version"])
    await log_audit(user["username"], user["role"], "view_shap_narrative", patient_id, patient_id=patient_id)
    return {"narrative": result["narrative"], "prediction_type": prediction_type,
            "narrative_source": result["source"], "cached": result.get("cached", False)}


# ━━━ HITL (FR-3.3.3, FR-3.4.2, FR-3.4.3) ━━━
class ScheduleActionRequest(DecisionTiming):
    action: Literal["approved", "rejected", "modified"]
    reason: str = ""
    reason_category: str | None = None

# FR-3.4.2 and FR-3.4.3: the model targets a clinician can override or rate (app.ml.train.TARGETS)
PREDICTION_TARGETS = tuple(sorted(LABEL_WINDOW_DAYS))


def _known_target(value: str) -> str:
    if value not in PREDICTION_TARGETS:
        raise ValueError(f"prediction_type must be one of {', '.join(PREDICTION_TARGETS)}")
    return value


class FeedbackRequest(BaseModel):
    prediction_type: str
    rating: Literal["correct", "partially_correct", "incorrect"]   # FR-3.4.3
    reason: str = ""

    _target = field_validator("prediction_type")(_known_target)


class OverrideRequest(DecisionTiming):
    prediction_type: str
    original_value: float = Field(ge=0, le=1)
    overridden_value: float = Field(ge=0, le=1)
    reason: str

    _target = field_validator("prediction_type")(_known_target)

    @field_validator("reason")
    @classmethod
    def _documented(cls, value: str) -> str:
        value = value.strip()
        if len(value) < MIN_REASON_CHARS:
            raise ValueError(f"a reason of at least {MIN_REASON_CHARS} characters is required to override a prediction")
        return value


class ScheduleRecommendationRequest(BaseModel):
    # FR-3.3.2: the target the clinician asks about; without one, the highest-probability target
    prediction_type: str | None = None

    @field_validator("prediction_type")
    @classmethod
    def _target(cls, value: str | None) -> str | None:
        return None if value is None else _known_target(value)


@app.post("/patients/{patient_id}/schedule-recommendation")
@limiter.limit("30/minute")
async def create_recommendation(request: Request, patient_id: str, body: ScheduleRecommendationRequest | None = None,
    user=Depends(require_role(roles_with("create_recommendations"), permission="create_recommendations"))):
    patient_id = await vis.authorize_patient(user, patient_id)
    features = await get_patient_features(patient_id)
    if not features or not MODELS: raise HTTPException(400, "Cannot generate without features/models")
    preds = _predict(features)
    if not preds: raise HTTPException(400, "Cannot generate without features/models")
    requested = body.prediction_type if body else None
    sees_risk = vis.sees(user["role"], "predictions")
    if requested is not None and not sees_risk:
        # the window and visit type follow the target's band, so a chosen target would let a role without model
        # risk (the coordinator) learn each target's band by asking for each one
        raise HTTPException(403, "Your role cannot choose a model target for a follow-up")
    if requested is not None and requested not in preds:
        raise HTTPException(404, "No prediction for this type")
    target = requested or max(preds.items(), key=lambda x: x[1])[0]
    # FR-3.3.2: visit type and window from the target and its risk band (app/services/recommendation_window.py)
    plan = visit_window(target, preds[target], date.today())
    # FR-3.3.2: the specialty from the patient's diagnoses (app/services/specialty.py); None when none matches
    specialty = specialty_for(await patient_diagnoses(patient_id))
    result = await create_scheduling_recommendation(
        patient_id, plan.prediction_type, plan.predicted_probability, plan.visit_type, plan.window_start,
        plan.window_end, specialty=specialty["specialty"] if specialty else None)
    await log_audit(user["username"], user["role"], "create_schedule_rec", patient_id, patient_id=patient_id,
                    details={"prediction_type": target, "requested": requested is not None, "risk_band": plan.risk_band})
    if not sees_risk:
        # no score, band, target or percentage for a role without the predictions group (visibility.py), and no
        # specialty: it would reveal the diagnoses
        return {**result, "visit_type": plan.visit_type, "window_start": str(plan.window_start),
                "window_end": str(plan.window_end)}
    out = {**result, **plan.as_dict()}
    if vis.sees(user["role"], "diagnoses"):
        out["specialty"] = specialty["specialty"] if specialty else None
        out["specialty_from"] = specialty["condition"] if specialty else None
    return out


@app.get("/schedule/pending")
@limiter.limit("30/minute")
async def pending_recommendations(request: Request,
    user=Depends(require_role(roles_with("view_scheduling")))):
    """PC-F5: the approval queue, limited to the caller's care team and redacted per role (PC-R1).

    can_approve is true only for a role that holds approve_recommendations, and not for a view-only demo.
    """
    recs = await list_pending_recommendations(**vis.scope_filter(user))
    await log_audit(user["username"], user["role"], "view_pending_recommendations", "schedule")
    return {"recommendations": [vis.redact_recommendation(r, user["role"]) for r in recs],
            "can_approve": "approve_recommendations" in effective_permissions(user["role"], user["demo"])}


@app.post("/schedule/{rec_id}/action")
@limiter.limit("30/minute")
async def action_recommendation(request: Request, rec_id: str, body: ScheduleActionRequest,
    user=Depends(require_role(roles_with("approve_recommendations"), permission="approve_recommendations"))):
    # PC-F5: the same rules as POST /approvals/{rec_id}/decision (care team, reason and category, state)
    result, patient_id = await apply_decision(user, rec_id, body.action, body.reason, body.reason_category)
    await log_audit(user["username"], user["role"], "action_schedule_rec", rec_id, patient_id=patient_id,
                    details={"action": body.action, "reason_category": result["reason_category"],
                             **timing_details(body)})
    return result


@app.post("/patients/{patient_id}/feedback")
@limiter.limit("30/minute")
async def clinician_feedback(request: Request, patient_id: str, body: FeedbackRequest,
    user=Depends(require_role(roles_with("override_predictions"), permission="override_predictions"))):
    patient_id = await vis.authorize_patient(user, patient_id)
    # FR-3.4.3: the served version, so the monitoring report can split ratings by model (app/ml/ratings.py)
    await log_hitl_action(patient_id, user["username"], "feedback",
        prediction_type=body.prediction_type, feedback_rating=body.rating, reason=body.reason,
        model_version=MODEL_INFO["version"])
    await log_audit(user["username"], user["role"], "submit_feedback", patient_id, patient_id=patient_id)
    return {"status": "recorded", "rating": body.rating}


@app.post("/patients/{patient_id}/override")
@limiter.limit("20/minute")
async def override_prediction(request: Request, patient_id: str, body: OverrideRequest,
    user=Depends(require_role(roles_with("override_predictions"), permission="override_predictions"))):
    patient_id = await vis.authorize_patient(user, patient_id)
    await log_hitl_action(patient_id, user["username"], "override_prediction",
        prediction_type=body.prediction_type, original_value=body.original_value,
        overridden_value=body.overridden_value, reason=body.reason)
    # rationale_viewed and decision_seconds go to the audit row only, never to hitl_actions (app.services.reliance)
    await log_audit(user["username"], user["role"], "override_prediction", patient_id, patient_id=patient_id,
                    details=timing_details(body) or None)
    return {"status": "override_recorded"}


# ━━━ Dashboard / Admin ━━━
# Totals and model metrics: the roles that act on predictions (physician, nurse) and the admin's oversight.
# Pharmacist and coordinator work from their own queues and do not need model numbers (owner, 2026-11-29).
STATS_ROLES = ["physician", "nurse", "admin"]


@app.get("/stats")
@limiter.limit(f"{settings.rate_limit_per_minute}/minute")
async def stats(request: Request,
    user=Depends(require_role(STATS_ROLES))):
    dashboard = await get_dashboard_stats()
    await log_audit(user["username"], user["role"], "view_stats", "dashboard")
    if METRICS: dashboard["model_metrics"] = METRICS
    return dashboard


@app.get("/audit")
@limiter.limit("30/minute")
async def audit(request: Request, user=Depends(require_role(roles_with("view_audit"), permission="view_audit"))):
    events = await get_audit_log(limit=200)
    await log_audit(user["username"], user["role"], "view_audit", "audit",
                    details={"outcome": "allowed", "rows_returned": len(events)})
    return {"events": events}


@app.get("/models/metrics")
@limiter.limit(READ)
async def model_metrics(request: Request, user=Depends(require_role(roles_with("view_ml_metrics")))):
    return METRICS or {}


@app.get("/pharmacy/inventory")
@limiter.limit("30/minute")
async def pharmacy_inventory(request: Request, user=Depends(require_role(roles_with("view_inventory")))):
    """PC-R1: per-medication aggregates over medications and pharmacy_refills; no patient rows."""
    rows = await get_medication_inventory()
    await log_audit(user["username"], user["role"], "view_inventory", "pharmacy/inventory",
                    details={"rows_returned": len(rows)})
    return {"medications": rows}


@app.get("/hipaa/data-flow")
@limiter.limit(READ)
async def hipaa_data_flow(request: Request, user=Depends(require_role(roles_with("view_admin")))):
    return {
        "version": "3.1.0",
        "data_flow": [
            {"step": 1, "name": "Authentication", "description": "JWT + RBAC. No MFA yet."},
            {"step": 2, "name": "HIPAA Audit Middleware", "description": "Every patient-data request logged with IP, user, timestamp and outcome, and the patient_id when the request names one, including refused and failed attempts and reads of the audit log; refusals under a flood share an aggregated row with a count."},
            {"step": 3, "name": "Minimum Necessary Access", "description": "RBAC restricts endpoints by role; care teams limit which patients each caregiver sees; fields are redacted per role, and the admin sees MRNs, never names."},
            {"step": 4, "name": "De-identification for LLM", "description": "Names, dates of birth, address, ZIP and identifiers stripped before any LLM call (Groq or Bedrock)."},
            {"step": 5, "name": "Narrative checks", "description": "Every LLM narrative must match the patient's SHAP output and pass local rules (no dosing, diagnosis or causal wording); Bedrock Guardrails when configured. Otherwise the template is shown."},
            {"step": 6, "name": "Trust Score Gate", "description": "Low-trust self-reports flagged as Unverified (FR-3.2.4)."},
            {"step": 7, "name": "HITL Gate", "description": "No autonomous scheduling. Clinician approval required."},
            {"step": 8, "name": "Audit Trail", "description": "Patient-data requests and actions persisted to audit_log; aggregated refusal rows and admin oversight flags carry no patient_id_accessed."},
        ],
    }


# ━━━ Ops: drift and retraining (machine token only) ━━━
def _auc_section(models: dict, cols: list[str]) -> dict:
    """NFR-4.1.4: live ROC-AUC on outcomes the loaded model never saw, against its test ROC-AUC (app/ml/drift.py).
    Never raises: a failure is reported as status unknown with the reason."""
    from app.ml import drift

    as_of = MODEL_INFO.get("as_of")
    test_auc = {t: (METRICS.get(t) or {}).get("auc") for t in models}
    base = {"drop_threshold": drift.AUC_DROP, "model_as_of": as_of}
    if MODEL_INFO.get("source") != "postgres" or not as_of:
        return {**base, "status": "unknown",
                "reason": "the loaded model was not trained on the database (metrics.json has no Postgres as_of)"}
    try:
        as_of_date = date.fromisoformat(as_of)
        df, latest = drift.load_labelled(as_of_date)
        closed = {t: drift.label_window_closed(t, as_of_date, latest) for t in test_auc}
        labels, scores = {}, {}
        if not df.empty:
            X = df[cols]
            for t, m in models.items():
                if closed.get(t) and t in df.columns:
                    labels[t], scores[t] = df[t].to_numpy(), m.predict_proba(X)[:, 1]
        targets = drift.auc_check(test_auc, labels, scores, closed)
    except Exception as e:
        logger.warning("AUC check failed: %s", e)
        return {**base, "status": "unknown", "reason": f"labelled outcomes could not be loaded ({type(e).__name__})"}
    statuses = {v["status"] for v in targets.values()}
    status = "drop" if "drop" in statuses else ("ok" if statuses == {"ok"} else "not_enough_labels")
    return {**base, "data_latest": str(latest) if latest else None, "status": status, "targets": targets}


def _ratings_section() -> dict:
    """FR-3.4.3: clinician ratings per target and model version (app/ml/ratings.py). Listed only: never a flag.
    Never raises: a failure is reported as status unknown with the reason."""
    from app.ml import ratings

    try:
        return {"status": "ok", **ratings.summarize(ratings.load_ratings())}
    except Exception as e:
        logger.warning("Ratings summary failed: %s", e)
        return {"status": "unknown", "reason": f"ratings could not be loaded ({type(e).__name__})"}


def _drift_report() -> dict:
    """Runs in a worker thread: live features and overrides come from the sync engine."""
    from app.ml import drift, feedback
    from app.sim import clinic as sim_clinic

    models = live_targets_only(scorable_models())
    cols, baseline = list(FEATURE_COLS), dict(DRIFT_BASELINE)
    thresholds = {t: float(getattr(m, "threshold", 0.5)) for t, m in models.items()}
    auc = _auc_section(models, cols)
    out = {"model_version": MODEL_INFO["version"], "generated_at": datetime.now(UTC).isoformat(),
           "bands": {"ok": "< 0.1", "watch": "0.1 to 0.25", "drift": "> 0.25"},
           "overrides": feedback.live_agreement(feedback.load_overrides(), thresholds),
           "ratings": _ratings_section(),
           "auc_check": auc, **drift.storage_section(settings.db_volume_limit_mb),
           **sim_clinic.status_section()}  # which live rows the simulated clinic wrote (app/sim/clinic.py)
    auc_flag = ["auc_drop"] if auc["status"] == "drop" else []
    # `status` stays the PSI answer: only PSI drift starts a retrain (monitor.yml). `alert` is any flag (PSI drift,
    # a KS flag or an AUC drop): it opens or updates the drift issue for a person to review.
    if not baseline:
        return {**out, "status": "unknown", "flags": auc_flag, "alert": bool(auc_flag),
                "reason": "metrics.json has no drift baseline; retrain to add one"}
    live = drift.load_live(limit=settings.drift_max_patients)
    if live.empty:
        return {**out, "status": "unknown", "flags": auc_flag, "alert": bool(auc_flag), "reason": "no live patients"}
    X = live[cols]
    scores = {t: m.predict_proba(X)[:, 1] for t, m in models.items()}
    report = drift.drift_report(baseline, X, scores)
    flags = (["psi"] if report["status"] == "drift" else []) + (["ks"] if report["ks"]["flagged"] else []) \
        + auc_flag
    try:
        cbpe = _cbpe_section(scores, thresholds)
    except Exception as e:   # never fails the drift report
        logger.warning("CBPE failed: %s", e)
        cbpe = {"status": "unknown", "reason": f"the estimate could not be computed ({type(e).__name__})"}
    return {**out, **report, "cbpe": cbpe, "flags": flags, "alert": bool(flags),
            "n_live": len(live)}


def _cbpe_section(scores: dict, thresholds: dict) -> dict:
    """NFR-4.1.4 label-free estimate (app/ml/drift.py cbpe_check) against each model's stored estimate on its test
    slice (`cbpe_reference`) when it has one, otherwise its test F1 and ROC-AUC. A `possible_quality_drop` is listed
    here only: it is not in `flags`, opens no issue and starts no retrain."""
    from app.ml import drift

    test_values = {t: {"f1": (METRICS.get(t) or {}).get("f1"), "auc": (METRICS.get(t) or {}).get("auc"),
                       "calibrated": bool((METRICS.get(t) or {}).get("calibrated")),
                       "calibrated_metrics_valid": (METRICS.get(t) or {}).get("calibrated_metrics_valid"),
                       "reference": CBPE_REFERENCE.get(t)}
                   for t in scores}
    targets = drift.cbpe_check(scores, thresholds, test_values)
    flagged = sorted(t for t, v in targets.items() if v["status"] == "possible_quality_drop")
    known = [v for v in targets.values() if v["status"] != "unknown"]
    status = "possible_quality_drop" if flagged else ("ok" if known else "unknown")
    return {"status": status, "flagged": flagged,
            "drop_threshold": drift.CBPE_DROP, "targets": targets, "method": drift.CBPE_METHOD,
            "limits": drift.CBPE_LIMITS}


def _retrain_gate() -> dict | None:
    """The promotion gate's rejections in a row (GET /ops/retrain `gate_rejections`), for the monitor summary. None
    when the retrain status cannot be read: the drift report never fails because of it."""
    try:
        gate = get_retrainer().status().get("gate_rejections")
    except Exception:
        logger.exception("Retrain status unavailable for the drift report")
        return None
    return gate if isinstance(gate, dict) else None


@app.get("/ops/drift")
@limiter.limit("10/minute")
async def ops_drift(request: Request, ops=Depends(require_ops_token)):
    """PSI per feature and per predicted score against the training baseline, plus overrides and storage."""
    if not MODELS or not FEATURE_COLS:
        raise HTTPException(503, "Models not loaded")
    report = await asyncio.to_thread(_drift_report)
    report["retrain_gate"] = _retrain_gate()
    await log_audit(ops["username"], ops["role"], "view_drift", "ops/drift",
                    details={"status": report["status"], "model_version": report["model_version"]})
    return report


@app.post("/ops/retrain", status_code=202)
@limiter.limit("5/minute")
async def ops_retrain(request: Request, trigger: Literal["api", "schedule", "drift", "manual"] = "api",
                      ops=Depends(require_ops_token)):
    """Start the training pipeline in a background thread; 409 while one is running."""
    run = get_retrainer().start(trigger=trigger)
    if run is None:
        raise HTTPException(409, "A retrain is already running")
    await log_audit(ops["username"], ops["role"], "start_retrain", "ops/retrain",
                    details={"run_id": run["run_id"], "trigger": trigger})
    return run


@app.get("/ops/retrain")
@limiter.limit("30/minute")
async def ops_retrain_status(request: Request, ops=Depends(require_ops_token)):
    """The last (or current) retrain run: state, versions, verified, swapped."""
    status = get_retrainer().status()
    await log_audit(ops["username"], ops["role"], "view_retrain_status", "ops/retrain",
                    details={"run_id": status.get("run_id"), "state": status["state"]})
    return status


def _alert_assessments() -> dict:
    """Runs in a worker thread: every live patient's severity (app/services/care_alerts.py), scored as /ops/drift
    scores them (drift.load_live, the loaded models and each model's own threshold)."""
    from app.ml import drift
    from app.services.care_alerts import assess

    models = live_targets_only(scorable_models())
    thresholds = {t: float(getattr(m, "threshold", 0.5)) for t, m in models.items()}
    calibrated = {t: bool(getattr(m, "calibrator", None)) for t, m in models.items()}
    live = drift.load_live(limit=settings.drift_max_patients)
    if live.empty:
        return {}
    X = live[list(FEATURE_COLS)]
    scores = {t: m.predict_proba(X)[:, 1] for t, m in models.items()}
    return {str(pid): assess({t: float(scores[t][i]) for t in scores}, calibrated, thresholds)
            for i, pid in enumerate(live["patient_id"])}


@app.post("/ops/alerts/evaluate")
@limiter.limit("5/minute")
async def ops_evaluate_alerts(request: Request, ops=Depends(require_ops_token)):
    """FR-3.3.4: store new care-team alerts for level changes and missed-dose runs; a repeat call adds nothing."""
    if not MODELS or not FEATURE_COLS:
        raise HTTPException(503, "Models not loaded")
    from app.routers.care_alerts import evaluate

    assessments = await asyncio.to_thread(_alert_assessments)
    return await evaluate(assessments, MODEL_INFO["version"], ops)


_BATCH_SCORE: dict = {"thread": None}   # the API's batch scoring thread (one at a time per process)


@app.post("/ops/scores/run", status_code=202)
@limiter.limit("5/minute")
async def ops_batch_score(request: Request, ops=Depends(require_ops_token)):
    """NFR-4.4.2: start scoring every live patient for every loaded target (app/ml/batch_score.py) in a background
    thread. 202 with the run's id; GET /ops/scores/run/{run_id} has its outcome. 409 while one is running here, 503
    without models, 500 when the run cannot even be recorded."""
    if not MODELS or not FEATURE_COLS:
        raise HTTPException(503, "Models not loaded")
    current = _BATCH_SCORE["thread"]
    if current is not None and current.is_alive():
        raise HTTPException(409, "A batch scoring run is already running")
    from app.ml import batch_score

    try:
        run_id, version = await asyncio.to_thread(batch_score.start, "ops")
        result, status = {"run_id": run_id, "trigger": "ops", "status": "running", "model_version": version}, 202
    except batch_score.BatchScoreFailed as e:
        result, status = e.run, 500
    if status == 202:
        thread = threading.Thread(target=batch_score.execute_in_background, args=(run_id, version),
                                  name="batch-score", daemon=True)
        _BATCH_SCORE["thread"] = thread
        thread.start()
    await log_audit(ops["username"], ops["role"], "batch_score", "ops/scores",
                    details={"run_id": result.get("run_id"), "status": result.get("status"),
                             "model_version": result.get("model_version")})
    return JSONResponse(status_code=status, content=result)


@app.get("/ops/scores/run/{run_id}")
@limiter.limit("30/minute")
async def ops_batch_score_status(request: Request, run_id: str, ops=Depends(require_ops_token)):
    """One batch scoring run's score_runs row: status running, succeeded or failed, with its time and counts."""
    import uuid as _uuid

    from app.data import models_scores

    try:
        _uuid.UUID(run_id)
    except ValueError:
        raise HTTPException(404, "Run not found") from None
    row = await asyncio.to_thread(models_scores.get_run, run_id)
    if row is None:
        raise HTTPException(404, "Run not found")
    return row


# ━━━ ML helpers ━━━
class MissingInputError(ValueError):
    """A candidate input the served model reads is absent from the serving row; it is never filled with 0."""


def _feature_row(features: dict) -> pd.DataFrame:
    """One row in training column order. Keys are matched case-insensitively
    (get_patient_features returns gender_M; training uses gender_m). The 16 candidate inputs are only in the row
    when serving computed them (database_pg.serve_candidate_inputs), so one that is absent raises MissingInputError
    instead of reaching the model as 0."""
    from app.ml.train import CANDIDATE_INPUT_COLS

    lower = {k.lower(): v for k, v in features.items()}
    missing = [c for c in FEATURE_COLS if c in CANDIDATE_INPUT_COLS and c.lower() not in lower]
    if missing:
        raise MissingInputError(f"the serving row lacks {', '.join(missing)}")
    return pd.DataFrame([{c: float(lower.get(c.lower(), 0) or 0) for c in FEATURE_COLS}])


REFUSED_PREDICTION = "Prediction unavailable: this model needs inputs the service does not compute"


def _refused(name: str) -> bool:
    """True (with a logged error) when the target's model was flagged at load for inputs the serving row does not
    provide (UNSERVABLE_INPUTS): it is refused rather than scored on 0 for the missing inputs."""
    missing = UNSERVABLE_INPUTS.get(name)
    if missing:
        logger.error("Refused to score %s: the model needs inputs the serving row does not provide (%s)",
                     name, ", ".join(missing))
    return bool(missing)


def scorable_models() -> dict:
    """{target: model} for the loaded models that can be scored; a refused model (_refused) is left out."""
    return {t: e["model"] for t, e in dict(MODELS).items() if e.get("model") and not _refused(t)}


def live_targets_only(models: dict) -> dict:
    """The live targets only (LABEL_WINDOW_DAYS). A bundle trained with TRAIN_HORIZON_TARGETS also holds 7 and 14-day
    models: /predict, the risk card and the nightly batch scores show them, while alerts, drift, the bias audit,
    follow-up suggestions and the patient list read only the live targets, as before. A bundle without them passes
    through unchanged."""
    return {t: v for t, v in models.items() if t in LABEL_WINDOW_DAYS}


def _predict(features: dict) -> dict:
    scores = {}
    for name, data in live_targets_only(MODELS).items():
        try:
            model = data.get("model")
            if not model or _refused(name): continue
            row = _feature_row(features)
            scores[name] = round(float(model.predict_proba(row)[0, 1]), 4)
        except Exception:
            logger.exception("Prediction failed for %s", name)
    return scores


def _calibrated_range(model, row, calibrated: bool) -> dict:
    """The calibrated-range block; a failure here leaves the rest of the prediction intact."""
    try:
        return calibrated_range(getattr(model, "venn_abers", None), float(model.raw_proba(row)[0]), calibrated)
    except Exception:
        logger.exception("Calibrated range failed")
        return {"available": False, "p0": None, "p1": None, "reason": "the calibrated range could not be computed"}


_NEXT_CONDITIONS: dict = {}


def _shows_next_conditions(role: str) -> bool:
    """FR-3.1.5 candidate: only with NEXT_CONDITIONS_ENABLED, and only for the full clinical view ("*"); the field is
    in no visibility field group, so redaction would drop it for every other role anyway."""
    return settings.next_conditions_enabled and vis.sees(role, "*")


async def _next_conditions(patient_id: str) -> dict:
    """The top 3 new condition groups. Only a loaded model is cached, so a file installed later is picked up on the
    next request. A failure leaves the response intact."""
    try:
        model = _NEXT_CONDITIONS.get("model")
        if model is None:
            model = next_conditions_model.load(settings.model_dir, settings.next_conditions_sha256)
            if model is not None:
                _NEXT_CONDITIONS["model"] = model
        return await next_conditions_model.for_patient(model, patient_id)
    except Exception:
        logger.exception("Next conditions failed")
        return {"available": False, "reason": "next conditions could not be computed"}


def _fairness_note(name: str, features: dict, record: dict | None) -> dict | None:
    """Research seed: the risk card's fairness note from this model version's bias audit (app.ml.fairness_note);
    a failure here leaves the rest of the prediction intact."""
    try:
        info = METRICS.get(name) or {}
        return fairness_note(info.get("bias_audit"), info.get("auc"), patient_groups(features, record))
    except Exception:
        logger.exception("Fairness note failed")
        return None


def _predict_with_shap(features: dict, record: dict | None = None) -> dict:
    results = {}
    fc = list(FEATURE_COLS)
    lower = {k.lower(): v for k, v in features.items()}
    for name, data in MODELS.items():
        try:
            model = data.get("model")
            explainer = data.get("explainer")
            if not model: continue
            if _refused(name):
                results[name] = {"error": REFUSED_PREDICTION}
                continue
            row = _feature_row(features)
            prob = float(model.predict_proba(row)[0, 1])
            top_features = []
            explanation = None
            if explainer:
                sv = explainer.shap_values(row)
                if isinstance(sv, list): sv = sv[1]
                vals = sv[0] if len(sv.shape) > 1 else sv
                indexed = sorted(zip(fc, vals, strict=False), key=lambda x: abs(x[1]), reverse=True)
                top_features = [{"feature": f, "shap_value": round(float(v), 4),
                                 "value": lower.get(f.lower(), 0)} for f, v in indexed[:8]]
                # FR-3.4.4: top 5 in plain language with a percent contribution (app.ml.explain)
                explanation = top_factors(fc, vals, features)
            threshold = float(getattr(model, "threshold", 0.5))
            calibrated = bool(getattr(model, "calibrator", None))
            percentile = model.percentile(prob) if hasattr(model, "percentile") else None
            results[name] = {
                "probability": round(prob, 4),
                "calibrated": calibrated,
                "percentile": percentile,
                **risk_label(prob, calibrated, percentile),
                "top_features": top_features,
                "explanation": explanation,
                "interval": prediction_interval(prob, RELIABILITY.get(name), calibrated),
                # FR-3.1.3 calibrated range (p0, p1) by inductive Venn-Abers; null with a reason for older models
                "calibrated_range": _calibrated_range(model, row, calibrated),
                "threshold": round(threshold, 4),
                "flagged": prob >= threshold,
                "model_version": MODEL_INFO["version"],
                "fairness_note": _fairness_note(name, features, record),
            }
        except Exception:
            logger.exception("Prediction with SHAP failed for %s", name)
            results[name] = {"error": "Prediction unavailable"}
    return results


# ━━━ Password reset and patient email notifications (app/routers) ━━━
from app.routers.notifications_ops import router as notifications_router  # noqa: E402
from app.routers.password_reset import router as password_reset_router  # noqa: E402

app.include_router(password_reset_router)
app.include_router(notifications_router)

# ━━━ NFR-4.1.5 quarterly bias audit, machine token (app/routers/bias_audit_ops.py) ━━━
from app.routers.bias_audit_ops import router as bias_audit_router  # noqa: E402

app.include_router(bias_audit_router)

# ━━━ Staff invitations (app/routers/staff_invites.py) ━━━
from app.routers.staff_invites import router as staff_invites_router  # noqa: E402
from app.routers.staff_invites import team_router as care_team_requests_router  # noqa: E402

app.include_router(staff_invites_router)
app.include_router(care_team_requests_router)

# FR-3.3.5: caregiver and family portal (app/routers/caregivers.py)
from app.routers.caregivers import router as caregivers_router  # noqa: E402

app.include_router(caregivers_router)

# ━━━ Prescription image classification (app/routers/prescriptions.py) ━━━
from app.routers.prescriptions import router as prescriptions_router  # noqa: E402

app.include_router(prescriptions_router)

# ━━━ Patient prescription uploads and the pharmacist's decision (app/routers/patient_prescriptions.py) ━━━
from app.routers.patient_prescriptions import router as patient_prescriptions_router  # noqa: E402

app.include_router(patient_prescriptions_router)

# ━━━ Recorded refills and visits, which update claim reliability (app/routers/clinical_events.py) ━━━
from app.routers.clinical_events import router as clinical_events_router  # noqa: E402

app.include_router(clinical_events_router)

# ━━━ Recorded allergies and entries marked entered in error (app/routers/allergies.py) ━━━
from app.routers.allergies import router as allergies_router  # noqa: E402

app.include_router(allergies_router)

# ━━━ Drug label interaction check from openFDA (app/routers/interactions.py) ━━━
from app.routers.interactions import router as interactions_router  # noqa: E402

app.include_router(interactions_router)

# NFR-4.5.1: FHIR R4 read API, read only (app/routers/fhir.py)
from app.routers.fhir import router as fhir_router  # noqa: E402

app.include_router(fhir_router)

# NFR-4.5.3: CDS Hooks discovery and the patient-view risk service (app/routers/cds_hooks.py)
from app.routers.cds_hooks import router as cds_hooks_router  # noqa: E402

app.include_router(cds_hooks_router)

# ━━━ Demo sign-in behind an email and consent, and the admin's list of leads (app/routers/demo_leads.py) ━━━
from app.routers.demo_leads import router as demo_leads_router  # noqa: E402

app.include_router(demo_leads_router)

# FR-3.3.4: care-team alerts by severity (in-app)
from app.routers.care_alerts import router as care_alerts_router  # noqa: E402

app.include_router(care_alerts_router)

# NFR-4.3.2: two-factor sign-in (TOTP) for real staff accounts
from app.routers.mfa import router as mfa_router  # noqa: E402

app.include_router(mfa_router)

# FR-3.2.4: low-trust "Yes" answers that a clinician confirms or rejects
from app.routers.dose_verifications import router as dose_verifications_router  # noqa: E402

app.include_router(dose_verifications_router)

# NFR-4.2.1: the simulated wearables feed, read only (app/routers/wearables.py)
from app.routers.wearables import router as wearables_router  # noqa: E402

app.include_router(wearables_router)

# NFR-4.5.2: HL7 v2 ADT A01/A03/A08 ingestion into encounters (off unless HL7_ADT_ENABLED=true)
from app.routers.hl7_adt import router as hl7_adt_router  # noqa: E402

app.include_router(hl7_adt_router)

# Research seed: the admin's Reliance panel (app/routers/reliance.py)
from app.routers.reliance import router as reliance_router  # noqa: E402

app.include_router(reliance_router)

# Simulated clinic (app/sim/clinic.py): its tables are created at init_db; /ops/drift reports its ledger
from app.sim import models as sim_models  # noqa: E402, F401
