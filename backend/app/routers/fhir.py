"""FHIR R4 read API (NFR-4.5.1). Read only: there is no create, update or delete route.

    GET /fhir/metadata                      CapabilityStatement (no patient data, no sign-in)
    GET /fhir/Patient/{id}                  one patient by id (UUID, or MRN; the admin uses the MRN)
    GET /fhir/Patient?identifier=<MRN>      searchset with that patient
    GET /fhir/Condition?patient=<id>        diagnoses
    GET /fhir/Observation?patient=<id>      vitals and labs (optional category=vital-signs|laboratory)
    GET /fhir/MedicationRequest?patient=<id>

Same rules as the patient routes in main.py: the bearer token, the care-team scope (services/visibility.py: an
off-team or unknown patient is a 403) and the field groups. Patient fields go through visibility.redact_record, so
a field a role cannot see on GET /patients/{id} is not in its Patient resource. Condition needs the diagnoses group,
Observation the vitals or labs group, MedicationRequest the medications group; any other role gets a 403. Each
allowed read writes an audit row, and each refused or failed one is recorded by RefusalAuditedRoute.

Responses are application/fhir+json; errors are OperationOutcome resources (mapping in services/fhir_resources.py).
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from slowapi.errors import RateLimitExceeded
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import get_settings
from app.data import fhir_store as store
from app.data.assign_mrn import is_mrn
from app.data.audit_store import record_refusal
from app.data.database_pg import log_audit
from app.services import fhir_resources as fr
from app.services import visibility as vis
from app.services.auth import ALL_ROLES, require_role, verify_token
from app.services.rate_limit import READ, client_ip, limiter

logger = logging.getLogger(__name__)
settings = get_settings()
PATIENT_READ = f"{settings.rate_limit_per_minute}/minute"   # the limit of GET /patients/{patient_id}


def _caller(request: Request) -> tuple[str, str]:
    scheme, _, token = (request.headers.get("authorization") or "").partition(" ")
    payload = verify_token(token) if scheme == "Bearer" and token else None
    return (payload.get("sub", "unknown"), payload.get("role", "")) if payload else ("anonymous", "")


def _short_ref(ref) -> str | None:
    """A patient reference as written, for the refusal row (audit_log.patient_id_accessed holds 50 chars)."""
    ref = ref.removeprefix("Patient/").strip() if isinstance(ref, str) else ""
    return ref if 0 < len(ref) <= 50 else None


async def audit_refusal(request: Request, status: int, patient_ref: str | None = None) -> None:
    """The same refusal row main.audit_refused_phi_access writes for /patients routes (app/data/audit_store.py):
    route template, method, status, IP and user agent; never the body or the response. /fhir and /cds-services
    are not in middleware/hipaa.PHI_PATHS, so they are recorded here instead (adding them there too would count
    each refusal twice)."""
    username, role = _caller(request)
    route = getattr(request.scope.get("route"), "path", None) or request.url.path[:100]
    try:
        await record_refusal(username=username, role=role, method=request.method, route=route,
                             patient_id=patient_ref, status=status, ip=client_ip(request),
                             user_agent=request.headers.get("user-agent", "")[:500])
    except Exception:
        logger.exception("Audit write failed for refused request %s %s", request.method, route)


class RefusalAuditedRoute(APIRoute):
    """Records every refused or failed request on its routes (401, 403, 404, 422, 429, 5xx) in the audit trail,
    then answers as error_response says (None: re-raise, so the app's own handlers answer)."""

    def error_response(self, status: int, detail: str, headers: dict | None):
        return None

    async def patient_ref(self, request: Request) -> str | None:
        """The patient the request named: the path id or ?patient=."""
        return _short_ref(request.path_params.get("resource_id") or request.query_params.get("patient"))

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def audit(request: Request, status: int) -> None:
            await audit_refusal(request, status, await self.patient_ref(request))

        async def audited(request: Request):
            try:
                response = await handler(request)
            except RateLimitExceeded:
                await audit(request, 429)
                raise   # main.rate_limited answers, with Retry-After
            except StarletteHTTPException as exc:
                await audit(request, exc.status_code)
                out = self.error_response(exc.status_code, str(exc.detail), getattr(exc, "headers", None))
                if out is None:
                    raise
                return out
            except RequestValidationError as exc:
                await audit(request, 422)
                # the field and the rule only, never the value the caller sent (it may be a patient id)
                msg = "; ".join(f"{'.'.join(str(p) for p in e.get('loc', ()))}: {e.get('msg', '')}"
                                for e in exc.errors())
                out = self.error_response(422, f"Invalid request: {msg}", None)
                if out is None:
                    raise
                return out
            except Exception:
                await audit(request, 500)
                raise
            if response.status_code >= 400:
                await audit(request, response.status_code)
            return response

        return audited


class FhirJSONResponse(JSONResponse):
    media_type = fr.FHIR_JSON


class FhirRoute(RefusalAuditedRoute):
    def error_response(self, status: int, detail: str, headers: dict | None):
        return FhirJSONResponse(fr.operation_outcome(status, detail), status_code=status, headers=headers)


router = APIRouter(prefix="/fhir", tags=["fhir"], route_class=FhirRoute)


def roles_seeing(*groups: str) -> list[str]:
    """Roles whose field groups (services/visibility.ROLE_POLICY) include any of these."""
    return [r for r in ALL_ROLES if any(vis.sees(r, g) for g in groups)]


def _resource_id(record: dict, role: str) -> str:
    """The id this role addresses the patient by: the MRN for the de-identified admin, else the patient_id."""
    return record["mrn"] if vis.policy_for(role).deidentified else record["patient_id"]


async def _load(user: dict, ref: str) -> tuple[str, dict]:
    """Authorize the patient (403 for off-team or unknown), then read its row. A role that sees every patient (the
    pharmacist) passes authorize_patient with any id, so a missing row is the same 403, never a 404 or 500."""
    patient_id = await vis.authorize_patient(user, ref.removeprefix("Patient/").strip())
    row = await store.patient(patient_id)
    if row is None:
        raise HTTPException(403, "This patient is not visible to your account")
    return patient_id, row


def _base(request: Request) -> str:
    return f"{str(request.base_url).rstrip('/')}/fhir"


def _bundle(request: Request, resources: list[dict], total: int | None) -> FhirJSONResponse:
    return FhirJSONResponse(fr.searchset(resources, _base(request), str(request.url), total))


async def _audit(user: dict, action: str, patient_id: str, resource_type: str, count: int) -> None:
    await log_audit(user["username"], user["role"], action, patient_id, patient_id=patient_id,
                    details={"fhir": resource_type, "resources_returned": count})


@router.get("/metadata")
@limiter.limit(READ)
async def metadata(request: Request):
    """CapabilityStatement. No patient data, so no sign-in, as EHR clients expect."""
    return FhirJSONResponse(fr.capability_statement(request.app.version))


def _patient_resource(user: dict, row: dict) -> dict:
    record = vis.redact_record({k: v for k, v in row.items() if k != "source"}, user["role"])
    return fr.patient(record, _resource_id(row, user["role"]), row["source"])


@router.get("/Patient/{resource_id}")
@limiter.limit(PATIENT_READ)
async def read_patient(request: Request, resource_id: str, user=Depends(require_role(ALL_ROLES))):
    patient_id, row = await _load(user, resource_id)
    await _audit(user, "fhir_read_patient", patient_id, "Patient", 1)
    return FhirJSONResponse(_patient_resource(user, row))


@router.get("/Patient")
@limiter.limit(PATIENT_READ)
async def search_patient(request: Request, identifier: str = "", user=Depends(require_role(ALL_ROLES))):
    """By MRN only (identifier=<MRN> or identifier=<system>|<MRN>); a search by name is not offered."""
    mrn = identifier.rpartition("|")[2].strip()
    if not is_mrn(mrn):
        raise HTTPException(400, "Search Patient by identifier, the MRN (PC- and 7 digits)")
    patient_id, row = await _load(user, mrn)
    await _audit(user, "fhir_search_patient", patient_id, "Patient", 1)
    return _bundle(request, [_patient_resource(user, row)], 1)


def _need_patient(patient: str) -> str:
    if not patient.strip():
        raise HTTPException(400, "The patient search parameter is required")
    return patient


@router.get("/Condition")
@limiter.limit(PATIENT_READ)
async def search_condition(request: Request, patient: str = "",
                           user=Depends(require_role(roles_seeing("diagnoses")))):
    patient_id, row = await _load(user, _need_patient(patient))
    subject = f"Patient/{_resource_id(row, user['role'])}"
    resources = [fr.condition(c, subject, row["source"]) for c in await store.conditions(patient_id)]
    await _audit(user, "fhir_search_condition", patient_id, "Condition", len(resources))
    return _bundle(request, resources, len(resources))


OBS_CATEGORIES = {"vital-signs": "vitals", "laboratory": "labs"}


@router.get("/Observation")
@limiter.limit(PATIENT_READ)
async def search_observation(request: Request, patient: str = "", category: str = "",
                             user=Depends(require_role(roles_seeing("vitals", "labs")))):
    """Vitals and labs: the newest fhir_store.OBSERVATION_LIMIT rows of each, so Bundle.total is left out."""
    wanted = category.rpartition("|")[2].strip()
    if wanted and wanted not in OBS_CATEGORIES:
        raise HTTPException(400, "category must be vital-signs or laboratory")
    groups = [g for c, g in OBS_CATEGORIES.items() if (not wanted or c == wanted) and vis.sees(user["role"], g)]
    if not groups:
        raise HTTPException(403, "Your role cannot see these observations")
    patient_id, row = await _load(user, _need_patient(patient))
    subject = f"Patient/{_resource_id(row, user['role'])}"
    resources: list[dict] = []
    if "vitals" in groups:
        for v in await store.vitals(patient_id):
            resources += fr.vital_observations(v, subject, row["source"])
    if "labs" in groups:
        resources += [fr.lab_observation(lab, subject, row["source"]) for lab in await store.labs(patient_id)]
    await _audit(user, "fhir_search_observation", patient_id, "Observation", len(resources))
    return _bundle(request, resources, None)


@router.get("/MedicationRequest")
@limiter.limit(PATIENT_READ)
async def search_medication_request(request: Request, patient: str = "",
                                    user=Depends(require_role(roles_seeing("medications")))):
    patient_id, row = await _load(user, _need_patient(patient))
    subject = f"Patient/{_resource_id(row, user['role'])}"
    resources = [fr.medication_request(m, subject, row["source"]) for m in await store.medications(patient_id)]
    await _audit(user, "fhir_search_medication_request", patient_id, "MedicationRequest", len(resources))
    return _bundle(request, resources, len(resources))
