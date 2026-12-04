"""NFR-4.5.1: the read-only FHIR R4 API (app/routers/fhir.py, app/services/fhir_resources.py).

Shape: each resource is checked against the R4 required elements and JSON rules below (no fhir.resources package:
it would be a new dependency for tests only). Access: the same care team, roles and fields as GET /patients/{id}
(tests/test_visibility.py's in-memory care team). The database is mocked; tests/test_fhir_pg.py runs the queries.
"""
import re
from unittest.mock import AsyncMock

import pytest

from app.data import fhir_store
from app.services import fhir_resources as fr
from app.services import visibility as vis
from app.services.auth import ALL_ROLES
from tests.conftest import auth_header, login
from tests.test_visibility import MRN, P1, P2, _detail, world  # noqa: F401  (world is a fixture)

ID_RE = re.compile(r"^[A-Za-z0-9\-.]{1,64}$")
DATE_RE = re.compile(r"^\d{4}(-\d{2}(-\d{2})?)?$")
FHIR_CT = "application/fhir+json"

LOGINS = {"physician": "physician", "nurse": "nurse", "coordinator": "coordinator", "pharmacist": "pharmacist",
          "admin": "admin", "patient": "patient1",   # each on P1's team, or P1's own login; dr.patel is not
          "caregiver": "caregiver1"}   # FR-3.3.5: no patient view at all, so every FHIR read is 403
CONDITIONS = [{"id": "11111111-1111-1111-1111-111111111111", "condition": "diabetes_type2", "icd10_code": "E11.9",
               "severity": "moderate", "status": "managed", "onset_date": "2019-04-02", "resolved_date": None}]
MEDS = [{"id": "22222222-2222-2222-2222-222222222222", "medication_name": "Metformin", "rxnorm_code": "860975",
         "dosage": "500 mg", "frequency": "twice daily", "route": "oral", "start_date": "2020-01-01",
         "end_date": None, "active": True},
        {"id": "22222222-2222-2222-2222-222222222223", "medication_name": "Lisinopril", "rxnorm_code": None,
         "dosage": None, "frequency": None, "route": None, "start_date": None, "end_date": None, "active": False}]
LABS = [{"id": "33333333-3333-3333-3333-333333333333", "test_name": "HbA1c", "loinc_code": "4548-4", "value": 7.9,
         "unit": "%", "reference_low": 4.0, "reference_high": 5.6, "flag": "high", "date": "2026-10-01"},
        {"id": "33333333-3333-3333-3333-333333333334", "test_name": "glucose", "loinc_code": None, "value": 104.2,
         "unit": "mg/dL", "reference_low": None, "reference_high": None, "flag": "normal", "date": "2026-09-01"}]
VITALS = [{"id": "44444444-4444-4444-4444-444444444444", "date": "2026-10-01", "systolic_bp": 142,
           "diastolic_bp": 88, "heart_rate": 77, "temperature": 98.4, "spo2": 97.0, "weight_lbs": 181.5,
           "height_inches": None}]


def _row(pid, source="synthetic"):
    d = _detail(pid)
    keys = ("patient_id", "mrn", "first_name", "last_name", "date_of_birth", "gender", "address_city",
            "address_state", "address_zip", "email")
    return {**{k: d[k] for k in keys}, "phone": "555-0100", "source": source}


@pytest.fixture()
def fhir(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(fhir_store, "patient", AsyncMock(side_effect=lambda p: _row(p) if p in MRN else None))
    monkeypatch.setattr(fhir_store, "conditions", AsyncMock(return_value=CONDITIONS))
    monkeypatch.setattr(fhir_store, "medications", AsyncMock(return_value=MEDS))
    monkeypatch.setattr(fhir_store, "labs", AsyncMock(return_value=LABS))
    monkeypatch.setattr(fhir_store, "vitals", AsyncMock(return_value=VITALS))
    audit = AsyncMock()
    monkeypatch.setattr("app.routers.fhir.log_audit", audit)
    return audit


def _get(client, username, url):
    token = login(client, username).json()["token"]
    return client.get(url, headers=auth_header(token))


# ---------- FHIR R4 shape checks ----------

def _no_empty(value, path="$"):
    """FHIR JSON: no null, no empty string, no empty array or object, anywhere."""
    assert value is not None and value != "" and value != [] and value != {}, f"empty value at {path}"
    if isinstance(value, dict):
        for k, v in value.items():
            _no_empty(v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            _no_empty(v, f"{path}[{i}]")


def _codeable(cc):
    assert cc.get("coding") or cc.get("text")
    for c in cc.get("coding", []):
        assert c["system"].startswith(("http", "urn:")) and c["code"]


def check_resource(r: dict) -> None:
    """R4 required elements (cardinality 1..1) and value rules per resource type."""
    _no_empty(r)
    assert ID_RE.match(r["id"]), r["id"]
    rt = r["resourceType"]
    if rt in ("Patient", "Condition", "Observation", "MedicationRequest"):
        tags = r["meta"]["tag"]
        assert {"system": fr.SOURCE_TAG_SYSTEM, "code": "synthetic"} in tags
        assert fr.HTEST_TAG in tags   # synthetic data is marked as test data
    if rt == "Patient":
        assert r.get("gender", "unknown") in {"male", "female", "other", "unknown"}
        assert DATE_RE.match(r.get("birthDate", "2000-01-01"))
        for ident in r.get("identifier", []):
            assert ident["system"] and ident["value"]
    elif rt == "Condition":
        assert r["subject"]["reference"].startswith("Patient/")
        _codeable(r["code"])
        if "clinicalStatus" in r:
            assert r["clinicalStatus"]["coding"][0]["code"] in {"active", "recurrence", "relapse", "inactive",
                                                                "remission", "resolved"}
    elif rt == "Observation":
        assert r["status"] in {"registered", "preliminary", "final", "amended"}
        _codeable(r["code"])
        assert r["subject"]["reference"].startswith("Patient/")
        assert DATE_RE.match(r["effectiveDateTime"])
        cat = r["category"][0]["coding"][0]
        assert cat["system"] == fr.OBS_CATEGORY and cat["code"] in {"vital-signs", "laboratory"}
        if cat["code"] == "vital-signs":   # R4 vital signs profile: a LOINC code, and a value or components
            assert r["code"]["coding"][0]["system"] == fr.LOINC
            assert "valueQuantity" in r or "component" in r
            for q in [r.get("valueQuantity")] + [c["valueQuantity"] for c in r.get("component", [])]:
                if q:
                    assert q["system"] == fr.UCUM and q["code"] and isinstance(q["value"], int | float)
    elif rt == "MedicationRequest":
        assert r["status"] in {"active", "on-hold", "cancelled", "completed", "entered-in-error", "stopped",
                               "draft", "unknown"}
        assert r["intent"] == "order"
        _codeable(r["medicationCodeableConcept"])
        assert r["subject"]["reference"].startswith("Patient/")
    else:
        raise AssertionError(f"unexpected resourceType {rt}")


def check_bundle(b: dict) -> list[dict]:
    _no_empty(b)
    assert b["resourceType"] == "Bundle" and b["type"] == "searchset" and ID_RE.match(b["id"])
    assert b["link"][0]["relation"] == "self"
    resources = []
    for e in b.get("entry", []):
        r = e["resource"]
        assert e["fullUrl"] == f"http://testserver/fhir/{r['resourceType']}/{r['id']}"
        assert e["search"]["mode"] == "match"
        check_resource(r)
        resources.append(r)
    if "total" in b:
        assert b["total"] == len(resources)
    return resources


def check_outcome(resp, status: int) -> None:
    assert resp.status_code == status
    assert resp.headers["content-type"].startswith(FHIR_CT)
    body = resp.json()
    assert body["resourceType"] == "OperationOutcome"
    assert body["issue"][0]["severity"] == "error" and body["issue"][0]["code"]


# ---------- CapabilityStatement ----------

def test_metadata_is_a_capability_statement_without_sign_in(client):
    resp = client.get("/fhir/metadata")
    assert resp.status_code == 200 and resp.headers["content-type"].startswith(FHIR_CT)
    cs = resp.json()
    _no_empty(cs)
    assert cs["resourceType"] == "CapabilityStatement" and cs["fhirVersion"] == "4.0.1"
    assert cs["status"] and cs["date"] and cs["kind"] == "instance" and cs["implementation"]["description"]
    assert FHIR_CT in cs["format"]
    types = {r["type"]: {i["code"] for i in r["interaction"]} for r in cs["rest"][0]["resource"]}
    assert types == {"Patient": {"read", "search-type"}, "Condition": {"search-type"},
                     "Observation": {"search-type"}, "MedicationRequest": {"search-type"}}
    # read only: no write interaction is declared
    assert not {"create", "update", "patch", "delete"} & set().union(*types.values())


# ---------- Patient ----------

def test_physician_reads_a_care_team_patient(client, fhir):
    resp = _get(client, "physician", f"/fhir/Patient/{P1}")
    assert resp.status_code == 200 and resp.headers["content-type"].startswith(FHIR_CT)
    p = resp.json()
    check_resource(p)
    assert p["id"] == P1 and p["identifier"][0]["value"] == MRN[P1]
    assert p["name"][0] == {"use": "official", "family": "Lopez", "given": ["Ana"]}
    assert p["gender"] == "female" and p["birthDate"] == "1960-02-03"
    assert p["address"][0] == {"city": "Austin", "state": "TX", "postalCode": "78701"}
    fhir.assert_awaited_once()
    args, kwargs = fhir.await_args
    assert args[:3] == ("physician", "physician", "fhir_read_patient") and kwargs["patient_id"] == P1


def test_off_team_patient_is_403_and_audited(client, fhir, refusals):
    resp = _get(client, "physician", f"/fhir/Patient/{P2}")
    check_outcome(resp, 403)
    fhir.assert_not_awaited()
    [row] = refusals.rows
    assert (row["username"], row["action"], row["resource"]) == ("physician", "access_denied", "/fhir/Patient/{resource_id}")
    assert row["patient_id_accessed"] == P2


def test_unknown_patient_is_the_same_403(client, fhir):
    check_outcome(_get(client, "physician", "/fhir/Patient/00000000-0000-0000-0000-0000000000ff"), 403)


def test_no_token_is_401_outcome(client, fhir, refusals):
    check_outcome(client.get(f"/fhir/Patient/{P1}"), 401)
    assert refusals.rows[0]["action"] == "access_unauthenticated"


def test_caregiver_gets_no_patient_resource(client, fhir):
    """FR-3.3.5: the caregiver role has no patient view (visibility.py), so the Patient resource is refused too."""
    token = login(client, LOGINS["caregiver"]).json()["token"]
    check_outcome(client.get(f"/fhir/Patient/{P1}", headers=auth_header(token)), 403)
    check_outcome(client.get(f"/fhir/Patient?identifier={MRN[P1]}", headers=auth_header(token)), 403)


@pytest.mark.parametrize("role", [r for r in ALL_ROLES if vis.policy_for(r).groups])
def test_patient_fields_match_the_patient_route(client, fhir, role):
    """A field the role cannot see on GET /patients/{id} is not in its Patient resource, and the reverse."""
    username, ref = LOGINS[role], (MRN[P1] if role == "admin" else P1)
    token = login(client, username).json()["token"]
    seen = client.get(f"/patients/{ref}", headers=auth_header(token)).json()
    resp = client.get(f"/fhir/Patient/{ref}", headers=auth_header(token))
    assert resp.status_code == 200
    p = resp.json()
    check_resource(p)
    assert ("name" in p) == ("first_name" in seen) == vis.sees(role, "identity")
    assert ("birthDate" in p) == ("date_of_birth" in seen)
    assert ("address" in p) == ("address_city" in seen) == vis.sees(role, "contact")
    assert ("telecom" in p) == vis.sees(role, "contact")
    assert ("gender" in p) == ("gender" in seen)
    assert p["identifier"][0]["value"] == seen["mrn"]
    assert p["id"] == seen.get("patient_id", seen["mrn"])   # the admin's only identifier is the MRN


def test_admin_reads_by_mrn_only_and_gets_no_identity(client, fhir):
    check_outcome(_get(client, "admin", f"/fhir/Patient/{P1}"), 403)   # a UUID is refused for the admin
    p = _get(client, "admin", f"/fhir/Patient/{MRN[P1]}").json()
    assert p["id"] == MRN[P1] and P1 not in str(p)
    assert not {"name", "birthDate", "telecom", "address"} & set(p)


def test_patient_login_sees_only_its_own_record(client, fhir):
    assert _get(client, "patient1", f"/fhir/Patient/{P1}").status_code == 200
    check_outcome(_get(client, "patient1", f"/fhir/Patient/{P2}"), 403)


def test_search_patient_by_mrn(client, fhir):
    for ident in (MRN[P1], f"{fr.MRN_SYSTEM}|{MRN[P1]}"):
        resp = _get(client, "nurse", f"/fhir/Patient?identifier={ident}")
        assert resp.status_code == 200 and resp.headers["content-type"].startswith(FHIR_CT)
        [p] = check_bundle(resp.json())
        assert p["id"] == P1 and resp.json()["total"] == 1
    assert fhir.await_args.args[2] == "fhir_search_patient"
    check_outcome(_get(client, "nurse", f"/fhir/Patient?identifier={MRN[P2]}"), 403)   # off team
    check_outcome(_get(client, "nurse", "/fhir/Patient?identifier=PC-9999999"), 403)   # unknown: same 403
    check_outcome(_get(client, "nurse", "/fhir/Patient?identifier=Lopez"), 400)
    check_outcome(_get(client, "nurse", "/fhir/Patient"), 400)


# ---------- Condition, Observation, MedicationRequest ----------

def test_conditions(client, fhir):
    resp = _get(client, "physician", f"/fhir/Condition?patient=Patient/{P1}")
    assert resp.status_code == 200
    [c] = check_bundle(resp.json())
    # synthetic diagnosis codes are random placeholders (ingest_synthea.py), so a synthetic Condition has text only
    assert c["code"] == {"text": "diabetes type2"}
    assert c["clinicalStatus"]["coding"][0]["code"] == "active"   # "managed" is an active condition
    assert c["subject"] == {"reference": f"Patient/{P1}"} and c["onsetDateTime"] == "2019-04-02"
    assert fhir.await_args.kwargs["details"] == {"fhir": "Condition", "resources_returned": 1}


def test_observations_vitals_with_loinc_and_labs_as_recorded(client, fhir):
    resp = _get(client, "nurse", f"/fhir/Observation?patient={P1}")
    assert resp.status_code == 200
    body = resp.json()
    assert "total" not in body   # row-limited, so no total
    obs = check_bundle(body)
    codes = {o["code"]["coding"][0]["code"] for o in obs if "coding" in o["code"]}
    assert {"85354-9", "8867-4", "8310-5", "2708-6", "29463-7", "4548-4"} == codes
    bp = next(o for o in obs if o["id"].endswith("-bp"))
    assert [c["valueQuantity"]["value"] for c in bp["component"]] == [142, 88]
    assert not any(o["id"].endswith("-height") for o in obs)   # not measured, so no Observation
    glucose = next(o for o in obs if o["code"].get("text") == "glucose")
    assert "coding" not in glucose["code"]   # no LOINC code in the data: text only, never a guessed code
    assert glucose["valueQuantity"] == {"value": 104.2, "unit": "mg/dL"}
    a1c = next(o for o in obs if o["code"].get("text") == "HbA1c")
    assert a1c["interpretation"][0]["coding"][0]["code"] == "H"
    assert len({o["id"] for o in obs}) == len(obs)


def test_observation_category_filter(client, fhir):
    vit = check_bundle(_get(client, "nurse", f"/fhir/Observation?patient={P1}&category=vital-signs").json())
    lab = check_bundle(_get(client, "nurse", f"/fhir/Observation?patient={P1}&category=laboratory").json())
    assert {o["category"][0]["coding"][0]["code"] for o in vit} == {"vital-signs"}
    assert {o["category"][0]["coding"][0]["code"] for o in lab} == {"laboratory"}
    check_outcome(_get(client, "nurse", f"/fhir/Observation?patient={P1}&category=imaging"), 400)


def test_medication_requests(client, fhir):
    resp = _get(client, "pharmacist", f"/fhir/MedicationRequest?patient={P2}")   # pharmacy sees every patient
    assert resp.status_code == 200
    active, stopped = check_bundle(resp.json())
    assert active["status"] == "active" and active["medicationCodeableConcept"]["coding"][0]["code"] == "860975"
    assert active["dosageInstruction"][0]["text"] == "500 mg twice daily"
    assert stopped["status"] == "unknown" and stopped["medicationCodeableConcept"] == {"text": "Lisinopril"}


@pytest.mark.parametrize("path,roles", [
    ("Condition", {"physician", "nurse"}),
    ("Observation", {"physician", "nurse"}),
    ("MedicationRequest", {"physician", "nurse", "pharmacist", "patient"}),
])
def test_resource_types_follow_the_field_groups(client, fhir, path, roles):
    for role in ALL_ROLES:
        ref = MRN[P1] if role == "admin" else P1
        resp = _get(client, LOGINS[role], f"/fhir/{path}?patient={ref}")
        if role in roles:
            assert resp.status_code == 200, role
            check_bundle(resp.json())
        else:
            check_outcome(resp, 403)


def test_search_off_team_is_403(client, fhir):
    for path in ("Condition", "Observation", "MedicationRequest"):
        check_outcome(_get(client, "nurse", f"/fhir/{path}?patient={P2}"), 403)
        check_outcome(_get(client, "nurse", f"/fhir/{path}"), 400)
    fhir.assert_not_awaited()


def test_no_write_routes(client, fhir):
    token = login(client, "physician").json()["token"]
    for method in ("post", "put", "patch", "delete"):
        assert getattr(client, method)(f"/fhir/Patient/{P1}", headers=auth_header(token)).status_code == 405
        assert getattr(client, method)("/fhir/Condition", headers=auth_header(token)).status_code == 405


def test_icd10_coding_only_for_non_synthetic_patients():
    coded = fr.condition(CONDITIONS[0], f"Patient/{P1}", "signup")
    assert coded["code"]["coding"] == [{"system": fr.ICD10CM, "code": "E11.9", "display": "diabetes type2"}]
    assert "coding" not in fr.condition(CONDITIONS[0], f"Patient/{P1}", "synthetic")["code"]


def test_pharmacist_unknown_or_malformed_id_is_403_not_404_or_500(client, fhir):
    """The pharmacist sees every patient, so authorize_patient passes any id: a missing row is still a 403."""
    for ref in ("00000000-0000-0000-0000-0000000000ff", "not-a-uuid"):
        check_outcome(_get(client, "pharmacist", f"/fhir/Patient/{ref}"), 403)
        check_outcome(_get(client, "pharmacist", f"/fhir/MedicationRequest?patient={ref}"), 403)
    fhir.assert_not_awaited()


def test_malformed_id_reads_no_row():
    import asyncio
    assert asyncio.run(fhir_store.patient("not-a-uuid")) is None


def test_signup_patient_is_not_tagged_as_test_data():
    p = fr.patient({"mrn": "PC-0000009"}, "x", "signup")
    assert p["meta"]["tag"] == [{"system": fr.SOURCE_TAG_SYSTEM, "code": "signup"}]
