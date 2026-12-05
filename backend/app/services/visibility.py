"""Who sees which patients, and which fields of them (PC-R1). Every patient-data route goes through here.

Two checks, both server side:

1. Scope: is this patient visible to this account at all?
     care_team  physician, nurse, coordinator: only patients with a care_team row for the account
     all        pharmacist (pharmacy is shared) and admin (de-identified only: the MRN is its only identifier)
     self       patient: only the one patient_id its login maps to in patient_accounts
   Out of scope is a 403, the same answer for a patient that does not exist, so existence is not leaked.

2. View: which fields of a visible patient the role may see. An allowlist by field group (FIELD_GROUPS):
   a field that is in no group is dropped for every role except the full clinical view, so a new column stays
   hidden until someone classifies it.

Interfaces for later work (portal screens, approvals, onboarding):
    ROLE_POLICY[role]                    -> Policy(scope, view, groups)
    await authorize_patient(user, ref)   -> canonical patient_id for a UUID or an MRN; raises 403
    await authorize_recommendation(u, r) -> the same, for a scheduling recommendation id
    await own_patient_id(user)           -> the patient_id behind a patient login
    await scope_filter(user)             -> kwargs for search_patients / list_pending_recommendations
    redact_record(record, role)          -> one patient dict with only the allowed fields
    redact_rows(rows, role)              -> the same for list rows
    redact_recommendation(rec, role)     -> an approval-queue row
    redact_predictions(preds, role)      -> predictions without SHAP detail for the admin
    redact_similar(rows)                 -> similar patients without names or ids

HIPAA-aligned de-identification for the admin (a design control, not a compliance claim): the MRN is the only
patient identifier in admin responses. No UUID, name, date of birth, address, phone, email or free text.
"""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException

from app.data import database_pg as db
from app.data.assign_mrn import is_mrn

SCOPE_CARE_TEAM, SCOPE_ALL, SCOPE_SELF = "care_team", "all", "self"

# Field groups of a patient record (get_patient_detail, list rows). Keys not listed here are dropped by every
# view that does not hold "*".
FIELD_GROUPS = {
    "record_id": {"mrn"},
    "identity": {"first_name", "last_name", "date_of_birth", "name", "patient_name"},
    "contact": {"address_city", "address_state", "address_zip", "phone", "email"},
    "basic": {"age", "gender", "insurance_type"},
    "social": {"race", "ethnicity", "bmi", "smoker", "n_sdoh_risks", "sdoh_risk_factors"},
    "archetype": {"adherence_archetype"},
    "diagnoses": {"diagnoses"},
    "medications": {"medications"},
    "allergies": {"allergies"},
    "adherence": {"adherence_summary", "recent_adherence"},
    "refills": {"refills"},
    "labs": {"labs"},
    "vitals": {"vitals"},
    "encounters": {"encounters"},
    "notes": {"notes", "chief_complaint"},
    "predictions": {"predictions", "risk_scores", "risk_calibrated", "stored_risk"},
    "model": {"trust_scores", "claim_reliability"},
    "visits": {"upcoming_visits"},
}

@dataclass(frozen=True)
class Policy:
    scope: str
    view: str
    groups: frozenset   # field groups the role sees; "*" = every field, classified or not
    deidentified: bool = False   # MRN is the only identifier: no patient_id, and patients are addressed by MRN


ROLE_POLICY = {
    "physician": Policy(SCOPE_CARE_TEAM, "clinical_full", frozenset({"*"})),
    "nurse": Policy(SCOPE_CARE_TEAM, "clinical_full", frozenset({"*"})),
    "pharmacist": Policy(SCOPE_ALL, "medication", frozenset(
        {"record_id", "identity", "basic", "archetype", "medications", "allergies", "adherence", "refills"})),
    "coordinator": Policy(SCOPE_CARE_TEAM, "contact_scheduling", frozenset(
        {"record_id", "identity", "contact", "basic", "visits"})),
    "admin": Policy(SCOPE_ALL, "deidentified", frozenset(
        {"record_id", "basic", "social", "archetype", "predictions"}), deidentified=True),
    "patient": Policy(SCOPE_SELF, "self", frozenset(
        {"record_id", "identity", "contact", "basic", "medications", "allergies", "adherence", "visits"})),
}

DENY = Policy(SCOPE_SELF, "none", frozenset())


def policy_for(role: str) -> Policy:
    """Unknown roles (the ops machine user included) see nothing."""
    return ROLE_POLICY.get(role, DENY)


def sees(role: str, group: str) -> bool:
    groups = policy_for(role).groups
    return "*" in groups or group in groups


# ---------- patient references ----------

async def resolve_patient_ref(ref: str, user: dict) -> str | None:
    """A patient_id for a UUID or an MRN. The de-identified admin may only use MRNs."""
    if is_mrn(ref):
        return await db.patient_id_for_mrn(ref)
    if policy_for(user.get("role", "")).deidentified:
        return None
    return ref


# ---------- scope ----------

def _forbidden() -> HTTPException:
    return HTTPException(403, "This patient is not visible to your account")


# What it does: decides whether this account may open this patient at all, before any patient row is read.
# Catch it: "Your nurse can type any patient ID into the URL. How do you stop her reading a stranger's chart?"
# Card: docs/cards/visibility.md
async def authorize_patient(user: dict, patient_ref: str) -> str:
    """Canonical patient_id for a visible patient; HTTP 403 otherwise (unknown patients get the same 403)."""
    policy = policy_for(user.get("role", ""))
    # STEP: resolve an MRN to the internal id server side; the admin may address patients by MRN only
    patient_id = await resolve_patient_ref(patient_ref, user)
    # DECISION: a role with no view sees no patient
    if not policy.groups or patient_id is None:
        raise _forbidden()
    # DECISION: a patient login sees only the one record its account maps to
    if policy.scope == SCOPE_SELF:
        if await db.account_patient_id(user["username"]) != patient_id:
            raise _forbidden()
    # DECISION: caregivers and coordinators see only patients on their care team
    elif policy.scope == SCOPE_CARE_TEAM and not await db.care_team_has(user["username"], patient_id):
        raise _forbidden()
    # RETURN: the id the route may read; field redaction happens on the way out
    return patient_id


async def own_patient_id(user: dict) -> str:
    """The patient_id behind a patient login; 404 when the login is not mapped yet."""
    pid = await db.account_patient_id(user["username"])
    if not pid:
        raise HTTPException(404, "No patient record is linked to this login")
    return pid


async def authorize_recommendation(user: dict, rec_id: str) -> str:
    """The patient_id behind a scheduling recommendation, if that patient is visible; 403 otherwise."""
    patient_id = await db.recommendation_patient_id(rec_id)
    if patient_id is None:
        raise _forbidden()
    return await authorize_patient(user, patient_id)


def scope_filter(user: dict) -> dict:
    """Keyword arguments that limit list queries to what the account may see."""
    policy = policy_for(user.get("role", ""))
    if policy.scope == SCOPE_CARE_TEAM:
        return {"care_team_of": user["username"]}
    if policy.scope == SCOPE_ALL:
        return {}
    raise HTTPException(403, "Your role cannot list patients")


# ---------- field redaction ----------

def _allowed_keys(role: str) -> set[str] | None:
    groups = policy_for(role).groups
    if "*" in groups:
        return None
    return {k for g in groups for k in FIELD_GROUPS.get(g, ())}


def redact_record(record: dict, role: str) -> dict:
    """Only the fields the role may see. The admin keeps the MRN and loses patient_id."""
    policy = policy_for(role)
    allowed = _allowed_keys(role)
    out = {k: v for k, v in record.items() if allowed is None or k in allowed}
    if "patient_id" in record and policy.groups and not policy.deidentified:
        out["patient_id"] = record["patient_id"]
    if "predictions" in out:
        out["predictions"] = redact_predictions(out["predictions"], role)
    out["visibility"] = policy.view
    return out


def redact_rows(rows: list[dict], role: str) -> list[dict]:
    return [redact_record(r, role) for r in rows]


def redact_predictions(predictions, role: str):
    """The admin sees probabilities and flags, not SHAP features (they carry vitals and clinical values)."""
    if not policy_for(role).deidentified or not isinstance(predictions, dict):
        return predictions
    return {name: ({k: v for k, v in p.items() if k not in SHAP_KEYS} if isinstance(p, dict) else p)
            for name, p in predictions.items()}


# top_features and the FR-3.4.4 explanation (app.ml.explain) both carry the patient's input values
SHAP_KEYS = frozenset({"top_features", "explanation"})


RECOMMENDATION_RISK_FIELDS = {"prediction_type", "predicted_probability"}


def redact_recommendation(rec: dict, role: str) -> dict:
    """Approval-queue row: MRN only for the admin, no model risk for the coordinator."""
    out = dict(rec)
    if not sees(role, "identity"):
        out.pop("patient_name", None)
    if policy_for(role).deidentified:
        out.pop("patient_id", None)
    if not sees(role, "predictions"):
        for k in RECOMMENDATION_RISK_FIELDS:
            out.pop(k, None)
    if not sees(role, "diagnoses"):
        out.pop("specialty", None)   # FR-3.3.2: taken from the diagnoses
    return out


SIMILAR_FIELDS = {"age", "gender", "adherence_archetype", "avg_adherence_pct", "similarity_distance",
                  "similarity_score"}


def redact_similar(rows: list[dict]) -> list[dict]:
    """Similar patients are usually outside the caller's care team: cohort fields only, no identifier."""
    return [{k: r[k] for k in SIMILAR_FIELDS if k in r} for r in rows]
