"""FHIR R4 (4.0.1) resources from PredictiveCare rows (NFR-4.5.1). Pure functions, no database.

Mapping:
    patients          -> Patient        (MRN as identifier; name, birthDate, telecom, address only when the role sees them)
    diagnoses         -> Condition      (ICD-10-CM code when the row has one, except for synthetic patients)
    medications       -> MedicationRequest (RxNorm code when the row has one; intent "order")
    lab_results       -> Observation    category laboratory (LOINC only when the row has loinc_code; otherwise
                                        code.text only. The synthetic generator does not fill loinc_code.)
    vitals            -> Observation    category vital-signs, one per measured column, coded with the LOINC codes
                                        of the FHIR R4 vital signs profile (the column says which vital it is)

Every resource carries meta.tag with the patient's data source (urn:predictivecare:data-source), and synthetic
patients also carry the HL7 HTEST tag ("test health data"), so a receiving EHR can tell demo data apart.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

FHIR_VERSION = "4.0.1"
FHIR_JSON = "application/fhir+json"

MRN_SYSTEM = "urn:predictivecare:mrn"
SOURCE_TAG_SYSTEM = "urn:predictivecare:data-source"
HTEST_TAG = {"system": "http://terminology.hl7.org/CodeSystem/v3-ActReason", "code": "HTEST",
             "display": "test health data"}
LOINC = "http://loinc.org"
UCUM = "http://unitsofmeasure.org"
ICD10CM = "http://hl7.org/fhir/sid/icd-10-cm"
RXNORM = "http://www.nlm.nih.gov/research/umls/rxnorm"
SNOMED = "http://snomed.info/sct"
OBS_CATEGORY = "http://terminology.hl7.org/CodeSystem/observation-category"
CONDITION_CLINICAL = "http://terminology.hl7.org/CodeSystem/condition-clinical"
CONDITION_CATEGORY = "http://terminology.hl7.org/CodeSystem/condition-category"
INTERPRETATION = "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation"

# FHIR R4 vital signs profile codes, one per column of the vitals table: (LOINC, display, UCUM code, unit text)
VITAL_CODES = {
    "heart_rate": ("8867-4", "Heart rate", "/min", "beats/minute"),
    "temperature": ("8310-5", "Body temperature", "[degF]", "degF"),
    "spo2": ("2708-6", "Oxygen saturation in Arterial blood", "%", "%"),
    "weight_lbs": ("29463-7", "Body weight", "[lb_av]", "lb"),
    "height_inches": ("8302-2", "Body height", "[in_i]", "in"),
}
BP_PANEL = ("85354-9", "Blood pressure panel with all children optional")
BP_PARTS = {"systolic_bp": ("8480-6", "Systolic blood pressure"),
            "diastolic_bp": ("8462-4", "Diastolic blood pressure")}

GENDER = {"m": "male", "male": "male", "f": "female", "female": "female"}
CLINICAL_STATUS = {"active": "active", "managed": "active", "resolved": "resolved", "inactive": "inactive"}
SEVERITY = {"mild": ("255604002", "Mild"), "moderate": ("6736007", "Moderate"), "severe": ("24484000", "Severe")}
LAB_FLAG = {"normal": ("N", "Normal"), "high": ("H", "High"), "low": ("L", "Low")}


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def meta(source: str | None) -> dict:
    """meta.tag: the data source, plus HTEST for synthetic data."""
    src = source or "synthetic"
    tags = [{"system": SOURCE_TAG_SYSTEM, "code": src}]
    if src == "synthetic":
        tags.append(dict(HTEST_TAG))
    return {"tag": tags}


def _clean(d: dict) -> dict:
    """FHIR JSON has no nulls, empty strings or empty arrays."""
    return {k: v for k, v in d.items() if v is not None and v != "" and v != [] and v != {}}


def patient(record: dict, resource_id: str, source: str | None) -> dict:
    """A Patient from a record already redacted for the caller's role (services/visibility.redact_record): a
    field the role may not see is not in `record`, so it is not in the resource either."""
    name = None
    if record.get("first_name") or record.get("last_name"):
        name = [_clean({"use": "official", "family": record.get("last_name"),
                        "given": [record["first_name"]] if record.get("first_name") else None})]
    telecom = [_clean({"system": s, "value": record.get(k)}) for s, k in (("phone", "phone"), ("email", "email"))
               if record.get(k)]
    address = _clean({"city": record.get("address_city"), "state": record.get("address_state"),
                      "postalCode": record.get("address_zip")})
    gender = None
    if "gender" in record:
        gender = GENDER.get(str(record["gender"] or "").strip().lower(), "unknown")
    identifier = None
    if record.get("mrn"):
        identifier = [{"use": "usual", "type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v2-0203",
                                                            "code": "MR", "display": "Medical record number"}]},
                       "system": MRN_SYSTEM, "value": record["mrn"]}]
    return _clean({"resourceType": "Patient", "id": resource_id, "meta": meta(source), "identifier": identifier,
                   "name": name, "telecom": telecom, "gender": gender, "birthDate": record.get("date_of_birth"),
                   "address": [address] if address else None})


def condition(row: dict, subject: str, source: str | None) -> dict:
    """The ICD-10-CM coding only for non-synthetic patients: the synthetic generator (ingest_synthea.py) writes a
    random E10.x to E14.x placeholder whatever the condition, which an EHR would read as a real code."""
    text = (row.get("condition") or "").replace("_", " ")
    real_code = row.get("icd10_code") and (source or "synthetic") != "synthetic"
    coding = [_clean({"system": ICD10CM, "code": row["icd10_code"], "display": text})] if real_code else None
    status = CLINICAL_STATUS.get(str(row.get("status") or "").lower())
    severity = SEVERITY.get(str(row.get("severity") or "").lower())
    return _clean({
        "resourceType": "Condition", "id": row["id"], "meta": meta(source),
        "clinicalStatus": {"coding": [{"system": CONDITION_CLINICAL, "code": status}]} if status else None,
        "category": [{"coding": [{"system": CONDITION_CATEGORY, "code": "problem-list-item",
                                  "display": "Problem List Item"}]}],
        "severity": {"coding": [{"system": SNOMED, "code": severity[0], "display": severity[1]}]} if severity else None,
        "code": _clean({"coding": coding, "text": text}),
        "subject": {"reference": subject},
        "onsetDateTime": row.get("onset_date"),
        "abatementDateTime": row.get("resolved_date"),
    })


def medication_request(row: dict, subject: str, source: str | None) -> dict:
    name = row.get("medication_name") or ""
    coding = [{"system": RXNORM, "code": row["rxnorm_code"], "display": name}] if row.get("rxnorm_code") else None
    if row.get("active"):
        status = "active"
    elif row.get("end_date"):
        status = "completed"
    else:
        status = "unknown"
    bounds = _clean({"start": row.get("start_date"), "end": row.get("end_date")})
    dosage = _clean({
        "text": " ".join(x for x in (row.get("dosage"), row.get("frequency")) if x) or None,
        "route": {"text": row["route"]} if row.get("route") else None,
        "timing": {"repeat": {"boundsPeriod": bounds}} if bounds else None,
    })
    return _clean({"resourceType": "MedicationRequest", "id": row["id"], "meta": meta(source), "status": status,
                   "intent": "order", "medicationCodeableConcept": _clean({"coding": coding, "text": name}),
                   "subject": {"reference": subject}, "dosageInstruction": [dosage] if dosage else None})


def _category(code: str, display: str) -> list[dict]:
    return [{"coding": [{"system": OBS_CATEGORY, "code": code, "display": display}]}]


def _quantity(value, ucum: str | None, unit: str | None) -> dict:
    return _clean({"value": value, "unit": unit, "system": UCUM if ucum else None, "code": ucum})


def lab_observation(row: dict, subject: str, source: str | None) -> dict:
    coding = [{"system": LOINC, "code": row["loinc_code"], "display": row["test_name"]}] if row.get("loinc_code") else None
    flag = LAB_FLAG.get(str(row.get("flag") or "").lower())
    ref = _clean({"low": _quantity(row.get("reference_low"), None, row.get("unit")) if row.get("reference_low") is not None else None,
                  "high": _quantity(row.get("reference_high"), None, row.get("unit")) if row.get("reference_high") is not None else None})
    return _clean({
        "resourceType": "Observation", "id": row["id"], "meta": meta(source), "status": "final",
        "category": _category("laboratory", "Laboratory"),
        "code": _clean({"coding": coding, "text": row.get("test_name")}),
        "subject": {"reference": subject}, "effectiveDateTime": row.get("date"),
        "valueQuantity": _quantity(row["value"], None, row.get("unit")) if row.get("value") is not None else None,
        "interpretation": [{"coding": [{"system": INTERPRETATION, "code": flag[0], "display": flag[1]}]}] if flag else None,
        "referenceRange": [ref] if ref else None,
    })


def vital_observations(row: dict, subject: str, source: str | None) -> list[dict]:
    """One Observation per measured column of a vitals row; blood pressure as the panel with two components.
    Ids are the vital row id plus a suffix, so each is stable and unique."""
    base = {"meta": meta(source), "status": "final", "category": _category("vital-signs", "Vital Signs"),
            "subject": {"reference": subject}, "effectiveDateTime": row.get("date")}
    out = []
    parts = [{"code": {"coding": [{"system": LOINC, "code": code, "display": display}], "text": display},
              "valueQuantity": _quantity(row[col], "mm[Hg]", "mmHg")}
             for col, (code, display) in BP_PARTS.items() if row.get(col) is not None]
    if parts:
        out.append({"resourceType": "Observation", "id": f"{row['id']}-bp", **base,
                    "code": {"coding": [{"system": LOINC, "code": BP_PANEL[0], "display": BP_PANEL[1]}],
                             "text": "Blood pressure"},
                    "component": parts})
    for col, (code, display, ucum, unit) in VITAL_CODES.items():
        if row.get(col) is None:
            continue
        out.append({"resourceType": "Observation", "id": f"{row['id']}-{col.split('_')[0]}", **base,
                    "code": {"coding": [{"system": LOINC, "code": code, "display": display}], "text": display},
                    "valueQuantity": _quantity(row[col], ucum, unit)})
    return out


def searchset(resources: list[dict], base_url: str, self_url: str, total: int | None = None) -> dict:
    """A searchset Bundle. `total` is left out when the result was cut at a row limit."""
    entries = [{"fullUrl": f"{base_url}/{r['resourceType']}/{r['id']}", "resource": r, "search": {"mode": "match"}}
               for r in resources]
    return _clean({"resourceType": "Bundle", "id": str(uuid.uuid4()), "meta": {"lastUpdated": now_iso()},
                   "type": "searchset", "total": total, "link": [{"relation": "self", "url": self_url}],
                   "entry": entries})


ISSUE_CODES = {400: "invalid", 401: "login", 403: "forbidden", 404: "not-found", 422: "invalid", 429: "throttled",
               503: "transient"}


def operation_outcome(status: int, diagnostics: str) -> dict:
    return {"resourceType": "OperationOutcome",
            "issue": [{"severity": "error", "code": ISSUE_CODES.get(status, "exception"), "diagnostics": diagnostics}]}


def capability_statement(software_version: str) -> dict:
    """What this server does: read-only, JSON only, four resource types and their search parameters."""
    def res(rtype: str, interactions: list[str], params: list[tuple[str, str]]) -> dict:
        return {"type": rtype, "interaction": [{"code": c} for c in interactions],
                "searchParam": [{"name": n, "type": t} for n, t in params]}
    return {
        "resourceType": "CapabilityStatement", "id": "predictivecare", "status": "active", "date": "2026-12-04",
        "publisher": "PredictiveCare", "kind": "instance",
        "software": {"name": "PredictiveCare API", "version": software_version},
        "implementation": {"description": "PredictiveCare read-only FHIR R4 API (synthetic demo data)"},
        "fhirVersion": FHIR_VERSION, "format": [FHIR_JSON, "json"],
        "rest": [{
            "mode": "server",
            "security": {"description": "Bearer token from the PredictiveCare sign-in (POST /auth/login). Role, "
                                        "care-team and field rules are the same as the patient routes. No SMART "
                                        "on FHIR yet."},
            "resource": [
                res("Patient", ["read", "search-type"], [("identifier", "token")]),
                res("Condition", ["search-type"], [("patient", "reference")]),
                res("Observation", ["search-type"], [("patient", "reference"), ("category", "token")]),
                res("MedicationRequest", ["search-type"], [("patient", "reference")]),
            ],
        }],
    }
