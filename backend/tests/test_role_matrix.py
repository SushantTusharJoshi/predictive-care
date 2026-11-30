"""PC-R1 role x endpoint matrix: today's access rules, written down before the portal pages change.

SPEC below is the whole rule set in one table: every GET route the frontend calls (frontend/lib, frontend/app),
the six roles, and the status each role gets. For every allowed cell the response is also checked for data the
role must not see (SEES), both by key and by value: each seeded patient carries sentinel values per category, so a
leak is caught even under a new key name. For routes that take a patient, each role also calls a second patient:
roles whose scope is "all" get it, everyone else gets 403 (SCOPE), and the admin's UUID reference is refused
(the admin addresses patients by MRN only).

Source of truth: ROLE_PERMISSIONS in app/services/auth.py and ROLE_POLICY in app/services/visibility.py. The test
does not import them to build its expectations, so a change there that changes who sees what fails here first.

The same table runs twice:
- on the mocked database (always), with fakes that return every column of a patient, so redaction is what keeps
  fields out;
- on a real Postgres (`postgres` marker, the test-postgres job), with the real queries, care teams and accounts.
"""
import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from starlette.testclient import TestClient

import app.data.database_pg as db
from app.data import patient_rx_store
from app.services import approvals as approvals_svc
from app.services import oversight
from tests.conftest import auth_header, login

ROLES = ("patient", "nurse", "physician", "pharmacist", "coordinator", "admin")

# What each role gets from each route: 200 or 403. "{ref}" is the role's own (or in-scope) patient.
SPEC = """
route                                                     patient nurse physician pharmacist coordinator admin
GET /auth/me                                              200     200   200       200        200         200
GET /patients?page_size=50&sort_by=last_name&sort_dir=asc 403     200   200       200        200         200
GET /search?q=zel                                         403     200   200       200        200         403
GET /patients/me                                          200     403   403       403        403         403
GET /patients/{ref}                                       200     200   200       200        200         200
POST /predict/{ref}                                       403     403   200       403        403         200
GET /patients/{ref}/reminders                             200     200   200       200        403         403
GET /patients/{ref}/reminder-schedule                     200     200   200       200        403         403
GET /patients/{ref}/missed-doses                          200     200   200       200        403         403
GET /patients/{ref}/adherence-trend                       200     200   200       200        403         403
GET /patients/{ref}/trust-scores                          403     403   200       403        403         403
GET /patients/{ref}/similar                               403     403   200       403        403         403
GET /patients/{ref}/longitudinal                          403     403   200       403        403         403
GET /patients/{ref}/shap-narrative/er_visit_30d           403     403   200       403        403         403
GET /schedule/pending                                     403     200   200       403        200         200
GET /schedule/care-team                                   403     403   403       403        200         403
GET /approvals/queue?status=all                           403     200   200       403        200         403
GET /oversight                                            403     403   403       403        403         200
GET /stats                                                403     200   200       403        403         200
GET /audit                                                403     403   403       403        403         200
GET /models/metrics                                       403     403   200       403        403         200
GET /pharmacy/inventory                                   403     403   403       200        403         403
GET /notifications/preferences                            200     403   403       403        403         403
GET /staff/invites                                        403     403   403       403        403         200
GET /admin/demo-leads?page=1&page_size=50                 403     403   403       403        403         200
GET /patients/me/prescriptions                            200     403   403       403        403         403
GET /prescriptions/patient-uploads                        403     403   200       200        403         403
GET /patients/{ref}/interaction-check                     403     403   200       200        403         403
"""

# Which patients a role reaches: its care team, its own record, or every patient.
SCOPE = {"patient": "self", "nurse": "care_team", "physician": "care_team", "pharmacist": "all",
         "coordinator": "care_team", "admin": "all"}

# What a role may see of a patient in its scope. A category it does not list must not appear in any response.
ALL = {"uuid", "mrn", "name", "dob", "contact", "medications", "allergies", "clinical", "notes", "risk", "shap"}
SEES = {
    "physician": ALL,
    "nurse": ALL - {"shap"},                                       # no model explanations
    "pharmacist": {"uuid", "mrn", "name", "dob", "medications", "allergies"},   # no diagnoses, labs, vitals, encounters,
                                                                   # notes, contact or predictions
    "coordinator": {"uuid", "mrn", "name", "dob", "contact"},      # no diagnoses, labs, vitals, medications,
                                                                   # SHAP or risk
    "admin": {"mrn", "risk"},                                      # MRN and risk probabilities only (no allergies)
    "patient": {"uuid", "mrn", "name", "dob", "contact", "medications", "allergies"},   # own record only
}

# Keys that carry each category, anywhere in a response
KEYS = {
    "uuid": {"patient_id"},
    "name": {"first_name", "last_name", "patient_name"},
    "dob": {"date_of_birth"},
    "contact": {"address_city", "address_state", "address_zip", "phone", "email"},
    "medications": {"medications", "adherence_summary", "recent_adherence", "refills"},
    "allergies": {"allergies", "substance", "reaction"},
    "clinical": {"diagnoses", "labs", "vitals", "encounters", "claim_reliability"},
    "notes": {"notes", "chief_complaint"},
    "risk": {"predictions", "risk_scores", "predicted_probability", "risk_band"},
    "shap": {"top_features"},
}

# Keys the detail route must return, so the checks above are never vacuous
DETAIL_HAS = {
    "patient": {"mrn", "first_name", "email", "medications", "allergies", "upcoming_visits"},
    "nurse": {"first_name", "email", "diagnoses", "labs", "vitals", "encounters", "medications", "allergies",
              "claim_reliability"},
    "physician": {"first_name", "diagnoses", "labs", "predictions", "allergies", "claim_reliability"},
    "pharmacist": {"mrn", "first_name", "medications", "allergies", "refills"},
    "coordinator": {"mrn", "first_name", "email", "upcoming_visits"},
    "admin": {"mrn", "age", "predictions"},
}

# Decide and override routes: the admin gets 403 on every one, however valid the request
ADMIN_NEVER = [
    ("POST", "/approvals/{rec}/decision", {"action": "approved"}),
    ("POST", "/schedule/{rec}/action", {"action": "approved"}),
    ("POST", "/approvals/flags/1/resolve", None),
    ("POST", "/patients/{ref}/override", {"prediction_type": "er_visit_30d", "original_value": 0.8,
                                          "overridden_value": 0.2, "reason": "looks wrong"}),
    ("POST", "/patients/{ref}/feedback", {"prediction_type": "er_visit_30d", "rating": "agree"}),
    ("POST", "/prescriptions/patient-uploads/{upload}/confirm", {"checked_flags": True}),
    ("POST", "/prescriptions/patient-uploads/{upload}/reject", {"reason": "not legible"}),
]

# Recorded events that update claim reliability: who may write them (201) and who gets 403. Synthetic bodies.
_YESTERDAY = (date.today() - timedelta(days=1)).isoformat()
WRITES = [
    ("/patients/{ref}/refills", {"medication_name": "metformin", "refill_date": _YESTERDAY, "supply_days": 30},
     {"patient": 403, "nurse": 403, "physician": 403, "pharmacist": 201, "coordinator": 403, "admin": 403}),
    ("/patients/{ref}/encounters", {"encounter_date": _YESTERDAY, "encounter_type": "er", "reason": "Chest pain"},
     {"patient": 403, "nurse": 201, "physician": 201, "pharmacist": 403, "coordinator": 403, "admin": 403}),
    # a patient records their own; clinicians on the care team and the pharmacist (shared scope) record any
    ("/patients/{ref}/allergies", {"substance": "Penicillin", "reaction": "Rash", "severity": "moderate"},
     {"patient": 201, "nurse": 201, "physician": 201, "pharmacist": 201, "coordinator": 403, "admin": 403}),
]
# Marking an allergy entered in error (never a hard delete): clinicians and the pharmacist, not the patient
CORRECTIONS = {"patient": 403, "nurse": 200, "physician": 200, "pharmacist": 200, "coordinator": 403, "admin": 403}
# Keys a write response may carry: ids and status, never what was recorded
WRITE_KEYS = {"refill_id", "encounter_id", "allergy_id", "status"}


def _parse(spec: str) -> list[tuple[str, str, dict]]:
    rows = []
    header, *lines = [line for line in spec.strip().splitlines()]
    assert tuple(header.split()[1:]) == ROLES
    for line in lines:
        method, path, *codes = line.split()
        rows.append((method, path, dict(zip(ROLES, map(int, codes), strict=True))))
    return rows


MATRIX = _parse(SPEC)

# ---------- the seeded patients ----------

P1 = "00000000-0000-0000-0000-0000000000a1"   # on the care team of physician, nurse, coordinator; patient1's record
P2 = "00000000-0000-0000-0000-0000000000a2"   # on nobody's team; patient2's record
REC = {P1: "00000000-0000-0000-0000-0000000000c1", P2: "00000000-0000-0000-0000-0000000000c2"}
UPLOAD = {P1: 1, P2: 2}                         # one pending prescription upload per patient
ALLERGY = {P1: 1, P2: 2}                        # one recorded allergy per patient (allergy ids)
TEAM = {"physician": {P1}, "nurse": {P1}, "coordinator": {P1}}
ACCOUNTS = {"patient1": P1, "patient2": P2}
ACCOUNT_OF = {"patient": "patient1", "nurse": "nurse", "physician": "physician", "pharmacist": "ph.chen",
              "coordinator": "coordinator", "admin": "admin"}

PATIENT = {
    P1: dict(mrn="PC-0000101", first="Zelda", last="Quintero", dob="1951-07-19", city="Tucsonville", zip="85799",
             email="zelda.q@example.test", phone="555-0142", med="Medsentinel-A1", dx="dxsentinel_a1",
             lab="LABSENTINEL-A1", allergy="ALLERGYSENTINEL-A1", complaint="NOTESENTINEL-A1 chest pain", reason="REASONSENTINEL-A1 not now",
             risk=0.8137, shap="shapsentinel_a1"),
    P2: dict(mrn="PC-0000102", first="Yusuf", last="Ortega", dob="1949-03-08", city="Mesaville", zip="85711",
             email="yusuf.o@example.test", phone="555-0177", med="Medsentinel-B2", dx="dxsentinel_b2",
             lab="LABSENTINEL-B2", allergy="ALLERGYSENTINEL-B2", complaint="NOTESENTINEL-B2 fall", reason="REASONSENTINEL-B2 not now",
             risk=0.7243, shap="shapsentinel_b2"),
}
MRN_TO_ID = {p["mrn"]: pid for pid, p in PATIENT.items()}


def sentinels(pid: str) -> dict[str, list[str]]:
    """The values that identify each category of this patient's data in a JSON response."""
    p = PATIENT[pid]
    return {"uuid": [pid], "mrn": [p["mrn"]], "name": [p["first"], p["last"]], "dob": [p["dob"]],
            "contact": [p["city"], p["zip"], p["email"], p["phone"]], "medications": [p["med"]],
            "allergies": [p["allergy"]], "clinical": [p["dx"], p["lab"]], "notes": [p["complaint"], p["reason"]],
            "risk": [json.dumps(p["risk"])], "shap": [p["shap"]]}


def predictions(pid: str) -> dict:
    p = PATIENT[pid]
    return {"er_visit_30d": {"probability": p["risk"], "risk_level": "high",
                             "top_features": [{"feature": p["shap"], "value": 1.0, "shap_value": 0.3}]}}


# ---------- the checks ----------

def _keys(obj) -> set:
    if isinstance(obj, dict):
        return set(obj) | {k for v in obj.values() for k in _keys(v)}
    if isinstance(obj, list):
        return {k for v in obj for k in _keys(v)}
    return set()


def leaks(role: str, body) -> list[str]:
    """Keys and sentinel values in this response that the role must not see."""
    text, keys = json.dumps(body), _keys(body)
    hidden = ALL - SEES[role]
    found = sorted(k for c in hidden for k in KEYS.get(c, ()) & keys)
    for pid in PATIENT:
        in_scope = SCOPE[role] == "all" or pid == P1
        cats = hidden if in_scope else ALL
        found += [f"{PATIENT[pid]['mrn']}:{c}:{v}" for c in sorted(cats) for v in sentinels(pid)[c] if v in text]
    return found


def ref(role: str, pid: str) -> str:
    """The admin addresses patients by MRN only; every other role by the internal id."""
    return PATIENT[pid]["mrn"] if role == "admin" else pid


def check_column(http: TestClient, role: str) -> list[tuple]:
    """Every cell of one role's column; returns the cells that disagree with the spec."""
    signed_in = login(http, ACCOUNT_OF[role])
    assert signed_in.status_code == 200, signed_in.text
    headers = auth_header(signed_in.json()["token"])
    wrong = []

    def call(method, path, pid=P1):
        return http.request(method, path.replace("{ref}", ref(role, pid)), headers=headers)

    for method, path, expected in MATRIX:
        resp = call(method, path)
        if resp.status_code != expected[role]:
            wrong.append((role, method, path, "status", resp.status_code, resp.text[:200]))
            continue
        if resp.status_code != 200:
            continue
        body = resp.json()
        if bad := leaks(role, body):
            wrong.append((role, method, path, "leak", bad))
        if path == "/patients/{ref}" and not DETAIL_HAS[role] <= set(body):
            wrong.append((role, method, path, "missing", sorted(DETAIL_HAS[role] - set(body))))
        if path == "/patients/{ref}" and "labs" in body and any(
                lab.get("reference_low") is None or lab.get("reference_high") is None for lab in body["labs"]):
            wrong.append((role, method, path, "lab reference range missing", body["labs"]))
        if "{ref}" in path:
            other = call(method, path, P2)
            want = 200 if SCOPE[role] == "all" else 403
            if other.status_code != want:
                wrong.append((role, method, path, "other patient", other.status_code))
            elif want == 200 and (bad := leaks(role, other.json())):
                wrong.append((role, method, path, "other patient leak", bad))
            if role == "admin":
                by_uuid = http.request(method, path.replace("{ref}", P1), headers=headers)
                if by_uuid.status_code != 403:
                    wrong.append((role, method, path, "admin by uuid", by_uuid.status_code))

    for path, body, expected in WRITES:
        for pid in (P1, P2):
            want = expected[role] if pid == P1 or expected[role] != 201 or SCOPE[role] == "all" else 403
            resp = http.post(path.replace("{ref}", ref(role, pid)), headers=headers, json=body)
            if resp.status_code != want:
                wrong.append((role, "POST", path, pid, "write", resp.status_code, resp.text[:200]))
            elif want == 201 and set(resp.json()) - WRITE_KEYS:
                wrong.append((role, "POST", path, "write response carries more than ids", sorted(resp.json())))

    for pid in (P1, P2):
        want = CORRECTIONS[role] if pid == P1 or SCOPE[role] == "all" or CORRECTIONS[role] != 200 else 403
        resp = http.post(f"/patients/{ref(role, pid)}/allergies/{ALLERGY[pid]}/entered-in-error", headers=headers)
        if resp.status_code != want:
            wrong.append((role, "POST", "entered-in-error", pid, resp.status_code, resp.text[:200]))
        elif want == 200 and set(resp.json()) - WRITE_KEYS:
            wrong.append((role, "POST", "entered-in-error", "response carries more than ids", sorted(resp.json())))

    if role == "admin":
        for method, path, body in ADMIN_NEVER:
            url = path.replace("{rec}", REC[P1]).replace("{ref}", ref(role, P1)).replace("{upload}", str(UPLOAD[P1]))
            resp = http.request(method, url, headers=headers, json=body)
            if resp.status_code != 403:
                wrong.append((role, method, path, "admin write", resp.status_code))
    return wrong


def test_spec_covers_every_role_and_route():
    assert len(MATRIX) * len(ROLES) == 168
    assert set(SEES) == set(SCOPE) == set(DETAIL_HAS) == set(ACCOUNT_OF) == set(ROLES)
    for _method, path, codes in MATRIX:
        assert set(codes.values()) <= {200, 403}, path


# ---------- the model and narrative layer, the same in both runs ----------

@pytest.fixture()
def models(monkeypatch):
    """Loaded models, SHAP and narratives as fixed fakes, so every model route answers without real artifacts."""
    import app.main as m
    import app.ml.similar_patients as sim

    async def attach_risk(rows):
        for r in rows:
            r["risk_scores"] = {"er_visit_30d": PATIENT[r["patient_id"]]["risk"]}
            r["risk_calibrated"] = {"er_visit_30d": True}

    monkeypatch.setitem(m.MODELS, "er_visit_30d", {"model": None})
    monkeypatch.setattr(m, "FEATURE_COLS", ["age"])
    monkeypatch.setattr(m, "KNN_INDEX", object())
    monkeypatch.setattr(m, "_attach_list_risk", attach_risk)
    monkeypatch.setattr(m, "_predictions_or_reason", AsyncMock(side_effect=predictions))
    monkeypatch.setattr(m, "_predict_with_shap", lambda features: predictions(P1))
    monkeypatch.setattr(m, "get_patient_features", AsyncMock(return_value={"age": 66}))
    narrative = {"narrative": "Risk is driven by recent visits.", "source": "template"}
    monkeypatch.setattr(m, "shap_narrative_result", lambda *a, **k: narrative)
    monkeypatch.setattr(m, "longitudinal_narrative_result", lambda *a, **k: narrative)
    # a similar patient is usually outside the caller's care team: here it is P2, with every field
    monkeypatch.setattr(sim, "find_similar_patients", lambda pid, k, knn_data: [
        {"patient_id": P2, "first_name": "Yusuf", "last_name": "Ortega", "mrn": PATIENT[P2]["mrn"], "age": 77,
         "gender": "M", "adherence_archetype": "poor", "similarity_distance": 0.1, "similarity_score": 90.0}])
    monkeypatch.setattr(sim, "predict_from_similar", lambda similar: {"predicted_adherence_rate": 70.0})


@pytest.fixture()
def services(monkeypatch):
    """Notification preferences and staff invites behind their service seams (no email configuration needed)."""
    from app.routers import notifications_ops, staff_invites
    from app.services.notifications import Preferences

    notifications_ops.set_notification_service(
        SimpleNamespace(preferences=SimpleNamespace(get=AsyncMock(return_value=Preferences()))))
    staff_invites.set_staff_invite_service(SimpleNamespace(list_invites=AsyncMock(return_value=[
        {"id": "i1", "email_masked": "n***@clinic.example", "role": "nurse", "status": "pending",
         "care_team_mrns": [PATIENT[P1]["mrn"]], "same_team_as": None, "invited_by": "admin",
         "created_at": "2026-11-28T10:00:00", "expires_at": "2026-11-30T10:00:00"}])))
    yield
    notifications_ops.set_notification_service(None)
    staff_invites.set_staff_invite_service(None)


# ---------- run 1: the mocked database ----------

def _detail(pid: str) -> dict:
    """Every column get_patient_detail returns, plus a phone and notes, so only redaction can keep them out."""
    p = PATIENT[pid]
    return {
        "patient_id": pid, "mrn": p["mrn"], "email": p["email"], "phone": p["phone"],
        "first_name": p["first"], "last_name": p["last"], "date_of_birth": p["dob"],
        "address_city": p["city"], "address_state": "AZ", "address_zip": p["zip"],
        "age": 74, "gender": "F", "race": "white", "ethnicity": "hispanic", "insurance_type": "medicare",
        "bmi": 31.2, "smoker": False, "n_sdoh_risks": 1, "sdoh_risk_factors": ["food"], "adherence_archetype": "poor",
        "diagnoses": [{"condition": p["dx"]}], "medications": [{"medication_name": p["med"]}],
        "adherence_summary": [{"medication_name": p["med"], "adherence_pct": 60}],
        "recent_adherence": [{"medication_name": p["med"], "taken": True}],
        "labs": [{"test_name": p["lab"], "value": 9.1, "reference_low": 4.0, "reference_high": 5.6}], "vitals": [{"systolic_bp": 187}],
        "encounters": [{"encounter_type": "er", "chief_complaint": p["complaint"]}],
        "notes": p["complaint"], "trust_scores": [{"medication_name": p["med"], "score": 0.5}],
    }


def _rec_row(pid: str, status="pending") -> dict:
    p = PATIENT[pid]
    return {"recommendation_id": REC[pid], "patient_id": pid, "mrn": p["mrn"],
            "patient_name": f"{p['first']} {p['last']}", "prediction_type": "er_visit_30d",
            "predicted_probability": p["risk"], "visit_type": "primary_care", "window_start": "2026-12-01",
            "window_end": "2026-12-08", "status": status, "created_at": "2026-11-27T10:00:00",
            "decided_by": "physician", "decided_at": "2026-11-28T10:00:00", "reason_category": "clinical",
            "reason": p["reason"], "scheduled_for": None, "scheduled_by": None}


def _in_scope(care_team_of):
    return [pid for pid in PATIENT if care_team_of is None or pid in TEAM.get(care_team_of, set())]


@pytest.fixture()
def fake_db(monkeypatch, models, services):
    """The database answers as Postgres would for P1 and P2, with full rows, honoring care_team_of."""
    import app.main as m
    from app.data import portal_store

    monkeypatch.setattr(db, "care_team_has", AsyncMock(side_effect=lambda u, p: p in TEAM.get(u, set())))
    monkeypatch.setattr(db, "account_patient_id", AsyncMock(side_effect=lambda u: ACCOUNTS.get(u)))
    monkeypatch.setattr(db, "patient_id_for_mrn", AsyncMock(side_effect=lambda mrn: MRN_TO_ID.get(mrn.upper())))
    monkeypatch.setattr(db, "recommendation_patient_id", AsyncMock(
        side_effect=lambda rid: {v: k for k, v in REC.items()}.get(rid)))
    monkeypatch.setattr(db, "log_audit", AsyncMock())
    monkeypatch.setattr(m, "log_audit", AsyncMock())
    monkeypatch.setattr(m, "patient_mrn", AsyncMock(side_effect=lambda pid: PATIENT[pid]["mrn"]))
    monkeypatch.setattr(m, "get_patient_detail", AsyncMock(side_effect=lambda pid: _detail(pid) if pid in PATIENT else None))

    async def search(q="", archetype="", page=1, page_size=50, sort_by="last_name", sort_dir="asc",
                     care_team_of=None):
        rows = [_detail(pid) for pid in _in_scope(care_team_of)]
        return {"patients": rows, "total": len(rows), "page": page, "page_size": page_size, "total_pages": 1}

    monkeypatch.setattr(m, "search_patients", search)
    # the columns list_pending_recommendations selects: redact_recommendation drops named fields (a blocklist),
    # so this fake must not invent columns the real query does not return
    pending = ("recommendation_id", "patient_id", "mrn", "patient_name", "prediction_type", "predicted_probability",
               "visit_type", "window_start", "window_end", "created_at", "status")
    monkeypatch.setattr(m, "list_pending_recommendations", AsyncMock(
        side_effect=lambda care_team_of=None, limit=100: [{k: _rec_row(p)[k] for k in pending}
                                                          for p in _in_scope(care_team_of)]))
    monkeypatch.setattr(approvals_svc, "list_queue", AsyncMock(
        side_effect=lambda statuses, care_team_of=None, **kw: [_rec_row(p, "rejected") for p in _in_scope(care_team_of)]))
    monkeypatch.setattr(approvals_svc, "open_flags_for", AsyncMock(return_value={}))
    monkeypatch.setattr(portal_store, "care_team_contacts", AsyncMock(
        side_effect=lambda care_team_of=None: [{**_detail(p), "upcoming_visits": [{"visit_type": "primary_care"}]}
                                               for p in _in_scope(care_team_of)]))

    def full_rec(pid):   # a database row with every column, names included: admin_row must drop them
        p = PATIENT[pid]
        return {"recommendation_id": REC[pid], "patient_id": pid, "mrn": p["mrn"], "first_name": p["first"],
                "last_name": p["last"], "prediction_type": "er_visit_30d", "predicted_probability": p["risk"],
                "status": "rejected", "modification_reason": p["reason"], "reason_category": "clinical",
                "created_at": datetime(2026, 11, 20), "actioned_by": "physician"}

    monkeypatch.setattr(oversight, "decisions_against_model", AsyncMock(
        side_effect=lambda th: [oversight.admin_row(full_rec(p), th) for p in PATIENT]))
    monkeypatch.setattr(oversight, "overdue_high_risk", AsyncMock(return_value=[]))
    monkeypatch.setattr(oversight, "list_flags", AsyncMock(return_value=[
        {"flag_id": 1, "recommendation_id": REC[P1], "mrn": PATIENT[P1]["mrn"], "prediction_type": "er_visit_30d",
         "recommendation_status": "rejected", "flagged_by": "admin", "reason": "Please look at this again.",
         "created_at": "2026-11-28T10:00:00", "resolved_at": None}]))

    def audit_log(limit=200):
        events = [SimpleNamespace(timestamp=datetime(2026, 11, 28), username=u, role=r, action=a, resource=pid,
                                  patient_id_accessed=pid, details={"outcome": "allowed", "note": PATIENT[pid]["complaint"]})
                  for u, r, a, pid in [("physician", "physician", "view_patient", P1),
                                       ("patient1", "patient", "view_own_record", P1),
                                       ("ph.chen", "pharmacist", "view_patient", P2)]]
        return [db.audit_row(e, PATIENT[e.patient_id_accessed]["mrn"],
                             PATIENT[ACCOUNTS[e.username]]["mrn"] if e.role == "patient" else None) for e in events]

    monkeypatch.setattr(m, "get_audit_log", AsyncMock(side_effect=audit_log))
    monkeypatch.setattr(m, "get_dashboard_stats", AsyncMock(return_value={
        "total_patients": 2, "avg_age": 75.5, "er_visits_30d": 1, "by_archetype": {"poor": 2},
        "pending_recommendations": 2}))
    monkeypatch.setattr(m, "get_medication_inventory", AsyncMock(return_value=[
        {"medication_name": PATIENT[p]["med"], "active_patients": 1} for p in PATIENT]))
    monkeypatch.setattr(m, "get_upcoming_visits", AsyncMock(return_value=[{"visit_type": "primary_care"}]))
    monkeypatch.setattr(m, "get_patient_refills", AsyncMock(
        side_effect=lambda pid: [{"medication_name": PATIENT[pid]["med"], "refill_date": "2026-11-01"}]))
    meds = lambda pid: [{"medication_name": PATIENT[pid]["med"], "time": "08:00"}]  # noqa: E731
    monkeypatch.setattr(m, "get_medication_reminders", AsyncMock(side_effect=lambda pid: {"reminders": meds(pid)}))
    monkeypatch.setattr(m, "get_patient_reminder_schedule", AsyncMock(side_effect=meds))
    monkeypatch.setattr(m, "check_missed_doses", AsyncMock(side_effect=lambda pid: {"alerts": []}))
    monkeypatch.setattr(m, "compute_all_trust_scores", AsyncMock(side_effect=meds))
    monkeypatch.setattr(m, "get_longitudinal_analysis", AsyncMock(return_value={"months": []}))
    monkeypatch.setattr(m, "_fill_similar_adherence", AsyncMock())
    from app.data import clinical_events_store as events_store
    monkeypatch.setattr(events_store, "record_refill", AsyncMock(return_value={"refill_id": "r", "status": "recorded"}))
    monkeypatch.setattr(events_store, "record_encounter", AsyncMock(
        return_value={"encounter_id": "e", "status": "recorded"}))
    from app.data import allergies_store
    monkeypatch.setattr(allergies_store, "list_active", AsyncMock(side_effect=lambda pid: [allergy_row(pid)]))
    monkeypatch.setattr(allergies_store, "add", AsyncMock(return_value=allergy_row(P1)))
    monkeypatch.setattr(allergies_store, "mark_entered_in_error", AsyncMock(
        side_effect=lambda pid, aid, role: ALLERGY.get(pid) == aid))
    # the clinician-only claim reliability (physician and nurse), with an ER reason that names a complaint
    monkeypatch.setattr(m, "get_claim_reliability", AsyncMock(side_effect=lambda pid: {
        "label": "mixed", "reliability": 0.4, "effective_adherence_pct": 61.0,
        "er_reason": f"ER visit on 2026-11-01 ({PATIENT[pid]['complaint']}) after {PATIENT[pid]['med']} was reported taken."}))
    # one active medicine per patient, so the interaction check answers "too_few" without calling openFDA
    monkeypatch.setattr(portal_store, "active_medication_names", AsyncMock(side_effect=lambda pid: [PATIENT[pid]["med"]]))
    monkeypatch.setattr(patient_rx_store, "list_for_patient", AsyncMock(side_effect=lambda pid: [upload_row(pid)]))
    monkeypatch.setattr(patient_rx_store, "list_pending", AsyncMock(
        side_effect=lambda care_team_of=None: [{**upload_row(p), "mrn": PATIENT[p]["mrn"],
                                                "patient_name": f"{PATIENT[p]['first']} {PATIENT[p]['last']}"}
                                               for p in _in_scope(care_team_of)]))
    monkeypatch.setattr(patient_rx_store, "get", AsyncMock(
        side_effect=lambda i: next((upload_row(p) for p in PATIENT if UPLOAD[p] == i), None)))


def allergy_row(pid: str) -> dict:
    """An active allergy as allergies_store returns it, the substance being the patient's sentinel."""
    return {"allergy_id": ALLERGY[pid], "substance": PATIENT[pid]["allergy"], "reaction": "Hives", "severity": "mild",
            "no_known_allergies": False, "source": "clinician", "recorded_by_role": "nurse",
            "recorded_at": "2026-11-29T09:00:00"}


def upload_row(pid: str) -> dict:
    """A pending prescription upload as patient_rx_store returns it, the medicine being the patient's sentinel."""
    return {"id": UPLOAD[pid], "patient_id": pid, "fields": {"drug_name": PATIENT[pid]["med"],
                                                             "frequency": "once_daily"},
            "label": "valid", "confidence": 0.9, "needs_review": False, "status": "pending", "reject_reason": None,
            "reminder_times": [], "created_at": "2026-11-29T09:00:00", "decided_at": None}


@pytest.mark.parametrize("role", ROLES)
def test_role_matrix(client, fake_db, role):
    from app.main import app
    wrong = check_column(TestClient(app, raise_server_exceptions=False), role)
    assert not wrong, "\n".join(map(str, wrong))


def test_leak_check_catches_a_leak():
    """The checker itself: a name under a new key, a hidden key, and another team's patient are all reported."""
    assert leaks("admin", {"mrn": PATIENT[P1]["mrn"], "display": "Zelda Quintero"}) == [
        "PC-0000101:name:Zelda", "PC-0000101:name:Quintero"]
    assert leaks("coordinator", {"rows": [{"medications": []}]}) == ["medications"]
    assert leaks("physician", {"mrn": PATIENT[P2]["mrn"]}) == ["PC-0000102:mrn:PC-0000102"]
    assert leaks("pharmacist", {"mrn": PATIENT[P2]["mrn"], "first_name": "Yusuf"}) == []


# ---------- run 2: a real Postgres ----------

def _seed(pg_db) -> None:
    """P1 and P2 with every kind of row, care teams, patient logins, recommendations, a flag and audit rows."""
    from sqlalchemy import text

    today = date.today()
    with pg_db.sync.begin() as conn:
        for pid, p in PATIENT.items():
            med_id = pid[:-2] + "b" + pid[-1]
            conn.execute(text(
                "INSERT INTO patients (patient_id, mrn, first_name, last_name, date_of_birth, age, gender, race, "
                "ethnicity, address_city, address_state, address_zip, insurance_type, bmi, smoker, n_sdoh_risks, "
                "sdoh_risk_factors, adherence_archetype, phone) VALUES (:pid, :mrn, :first, :last, :dob, 74, 'F', "
                "'white', 'hispanic', :city, 'AZ', :zip, 'medicare', 31.2, false, 1, '[\"food\"]', 'poor', :phone)"),
                {"pid": pid, "mrn": p["mrn"], "first": p["first"], "last": p["last"], "dob": p["dob"],
                 "city": p["city"], "zip": p["zip"], "phone": p["phone"]})
            conn.execute(text("INSERT INTO diagnoses (diagnosis_id, patient_id, condition) "
                              "VALUES (gen_random_uuid(), :pid, :dx)"), {"pid": pid, "dx": p["dx"]})
            conn.execute(text(
                "INSERT INTO medications (medication_id, patient_id, medication_name, dosage, frequency, active, "
                "reminder_time_1) VALUES (:mid, :pid, :med, '500 mg', 'daily', true, '08:00')"),
                {"mid": med_id, "pid": pid, "med": p["med"]})
            for days in range(1, 4):
                conn.execute(text(
                    "INSERT INTO adherence_events (event_id, patient_id, medication_id, medication_name, event_date, "
                    "taken, patient_response) VALUES (gen_random_uuid(), :pid, :mid, :med, :d, :taken, 'YES')"),
                    {"pid": pid, "mid": med_id, "med": p["med"], "d": today - timedelta(days=days),
                     "taken": days != 2})
            conn.execute(text(
                "INSERT INTO pharmacy_refills (refill_id, patient_id, medication_id, medication_name, refill_date, "
                "supply_days) VALUES (gen_random_uuid(), :pid, :mid, :med, :d, 30)"),
                {"pid": pid, "mid": med_id, "med": p["med"], "d": today - timedelta(days=20)})
            conn.execute(text("INSERT INTO lab_results (lab_id, patient_id, test_name, value, reference_low, "
                              "reference_high, lab_date) VALUES (gen_random_uuid(), :pid, :lab, 9.1, 4.0, 5.6, :d)"),
                         {"pid": pid, "lab": p["lab"], "d": today - timedelta(days=10)})
            conn.execute(text("INSERT INTO vitals (vital_id, patient_id, vital_date, systolic_bp) "
                              "VALUES (gen_random_uuid(), :pid, :d, 187)"), {"pid": pid, "d": today - timedelta(days=10)})
            conn.execute(text(
                "INSERT INTO encounters (encounter_id, patient_id, encounter_date, encounter_type, chief_complaint) "
                "VALUES (gen_random_uuid(), :pid, :d, 'er', :c)"),
                {"pid": pid, "d": today - timedelta(days=5), "c": p["complaint"]})
            conn.execute(text("INSERT INTO trust_scores (patient_id, medication_name, score) VALUES (:pid, :med, 0.5)"),
                         {"pid": pid, "med": p["med"]})
            conn.execute(text("INSERT INTO patient_accounts (username, patient_id, email) VALUES (:u, :pid, :e)"),
                         {"u": {v: k for k, v in ACCOUNTS.items()}[pid], "pid": pid, "e": p["email"]})
            # a pending recommendation (queue, upcoming visits) and one the physician rejected against the model
            for rid, status in ((REC[pid], "pending"), (REC[pid][:-2] + "d" + REC[pid][-1], "rejected")):
                conn.execute(text(
                    "INSERT INTO scheduling_recommendations (recommendation_id, patient_id, prediction_type, "
                    "predicted_probability, recommended_visit_type, recommended_window_start, recommended_window_end, "
                    "status, actioned_by, actioned_at, modification_reason, reason_category, created_at) VALUES "
                    "(:rid, :pid, 'er_visit_30d', :risk, 'primary_care', :s, :e, :status, :by, :at, :reason, :cat, :c)"),
                    {"rid": rid, "pid": pid, "risk": p["risk"], "s": today + timedelta(days=3),
                     "e": today + timedelta(days=10), "status": status,
                     "by": "physician" if status == "rejected" else None,
                     "at": datetime.now() if status == "rejected" else None,
                     "reason": p["reason"] if status == "rejected" else None,
                     "cat": "clinical" if status == "rejected" else None, "c": datetime.now() - timedelta(days=9)})
        for user, pids in TEAM.items():
            for pid in pids:
                conn.execute(text("INSERT INTO care_team (patient_id, staff_username, role) VALUES (:p, :u, :r)"),
                             {"p": pid, "u": user, "r": user})
    for pid in PATIENT:
        row = pg_db.run(patient_rx_store.create_pending(pid, {"drug_name": PATIENT[pid]["med"],
                                                              "frequency": "once_daily"}, "valid", 0.9, False, "p"))
        assert row["id"] == UPLOAD[pid]
    from app.data import allergies_store
    for pid in PATIENT:
        row = pg_db.run(allergies_store.add(pid, source="clinician", role="nurse", substance=PATIENT[pid]["allergy"],
                                            reaction="Hives", severity="mild"))
        assert row["allergy_id"] == ALLERGY[pid]
    pg_db.run(oversight.flag_for_physician_review(REC[P1][:-2] + "d1", "admin", "Please look at this decision again."))
    for user, role, action, pid in [("physician", "physician", "view_patient", P1),
                                    ("patient1", "patient", "view_own_record", P1),
                                    ("ph.chen", "pharmacist", "view_patient", P2)]:
        pg_db.run(db.log_audit(user, role, action, pid, patient_id=pid,
                               details={"outcome": "allowed", "note": PATIENT[pid]["complaint"]}))


@pytest.mark.postgres
@pytest.mark.parametrize("role", ROLES)
def test_role_matrix_on_postgres(pg_db, models, services, role):
    from app.main import app

    _seed(pg_db)
    with patch("app.main.init_db"), patch("app.main.close_db"), patch("app.main.load_models"), \
            TestClient(app, raise_server_exceptions=False) as http:
        app.state.limiter.reset()
        wrong = check_column(http, role)
    assert not wrong, "\n".join(map(str, wrong))
