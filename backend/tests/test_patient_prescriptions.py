"""Patient prescription uploads (app/routers/patient_prescriptions.py) on the mocked database.

Who may upload and decide, that the image goes no further than the reader, that a flagged row never confirms
without checked_flags, and that audit rows carry ids and status only. The real transaction (medication and
reminders in one commit, reject adding nothing) is in tests/test_patient_prescriptions_pg.py. Needs Pillow
(test-rx job), like tests/test_prescriptions_api.py.
"""
import builtins
import io
from unittest.mock import AsyncMock

import pytest

pytest.importorskip("PIL")

from PIL import Image  # noqa: E402
from sqlalchemy import LargeBinary  # noqa: E402

import app.data.database_pg as db  # noqa: E402
from app.data import allergies_store  # noqa: E402
from app.data import patient_rx_store as store  # noqa: E402
from app.data.models_patient_rx import PatientPrescription  # noqa: E402
from app.main import app  # noqa: E402
from app.ml.rx.classifier import RxResult  # noqa: E402
from app.routers import prescriptions as rx  # noqa: E402
from tests.conftest import auth_header  # noqa: E402

OWN = "00000000-0000-0000-0000-0000000000a1"
OTHER = "00000000-0000-0000-0000-0000000000a2"
FIELDS = {"drug_name": "metformin", "strength": "500 mg", "dose": "1 tablet", "frequency": "twice_daily",
          "date": "2026-11-01"}


class FakeClassifier:
    name = "fake"

    def __init__(self, label="valid", needs_review=False):
        self.label, self.needs_review = label, needs_review

    def classify(self, image: bytes) -> RxResult:
        return RxResult(label=self.label, confidence=0.91, reasons=["all checks passed"], fields=dict(FIELDS),
                        provider="local", needs_review=self.needs_review)


@pytest.fixture
def fake():
    clf = FakeClassifier()
    app.dependency_overrides[rx.get_classifier] = lambda: clf
    yield clf
    app.dependency_overrides.pop(rx.get_classifier, None)


@pytest.fixture
def fakes(monkeypatch):
    """Accounts, care teams, audit and the store as fakes; returns the audit and store mocks."""
    monkeypatch.setattr(db, "account_patient_id", AsyncMock(side_effect=lambda u: {"patient1": OWN}.get(u)))
    monkeypatch.setattr(db, "care_team_has", AsyncMock(side_effect=lambda u, p: p == OWN))
    audit = AsyncMock()
    monkeypatch.setattr(db, "log_audit", audit)
    row = {"id": 7, "patient_id": OWN, "fields": dict(FIELDS), "label": "valid", "confidence": 0.91,
           "needs_review": False, "status": "pending", "reject_reason": None, "reminder_times": [],
           "created_at": "2026-11-29T09:00:00", "decided_at": None}
    create = AsyncMock(side_effect=lambda pid, fields, label, conf, review, by: {**row, "patient_id": pid,
                                                                                 "label": label,
                                                                                 "needs_review": review})
    monkeypatch.setattr(store, "create_pending", create)
    # the upload checks the patient's recorded allergies too (none by default)
    monkeypatch.setattr(allergies_store, "active_substances", AsyncMock(return_value=[]))
    monkeypatch.setattr(store, "get", AsyncMock(return_value=row))
    monkeypatch.setattr(store, "confirm", AsyncMock(side_effect=lambda i, f, by: {
        **row, "fields": f, "status": "confirmed", "reminder_times": ["08:00", "20:00"], "medication_id": "m1"}))
    monkeypatch.setattr(store, "reject", AsyncMock(side_effect=lambda i, reason, by: {
        **row, "status": "rejected", "reject_reason": reason}))
    return audit, row


def _login(client, username: str) -> dict:
    return auth_header(client.post("/auth/login", json={"username": username, "password": username}).json()["token"])


def _image() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), (250, 248, 240)).save(buf, format="PNG")
    return buf.getvalue()


def _upload(client, headers, data=None, path="/patients/me/prescriptions"):
    return client.post(path, content=_image() if data is None else data,
                       headers={**headers, "Content-Type": "image/png"})


def test_patient_uploads_for_own_record_only(client, fake, fakes):
    audit, _ = fakes
    resp = _upload(client, _login(client, "patient1"))
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["status"] == "pending" and body["status_text"] == "waiting for your pharmacist"
    assert body["fields"]["drug_name"] == "metformin"
    assert "label" not in body and "confidence" not in body
    assert store.create_pending.await_args.args[0] == OWN   # the login's own record, never one from the request
    # ids and status only in the audit row: no medicine name, no image
    assert audit.await_args.kwargs["details"] == {"upload_id": 7, "status": "pending"}
    assert "metformin" not in repr(audit.await_args)
    # there is no route that names another patient
    assert _upload(client, _login(client, "patient1"), path=f"/patients/{OTHER}/prescriptions").status_code in (
        404, 405)


def test_recorded_allergy_holds_an_upload_for_review(client, fake, fakes, monkeypatch):
    """The image's allergy line says nothing, but the record lists a biguanide allergy: metformin is held."""
    audit, _ = fakes
    monkeypatch.setattr(allergies_store, "active_substances", AsyncMock(return_value=["Latex", "Biguanides"]))
    assert _upload(client, _login(client, "patient1")).status_code == 201
    allergies_store.active_substances.assert_awaited_once_with(OWN)
    pid, fields, label, _conf, review, _by = store.create_pending.await_args.args
    assert (pid, label, review) == (OWN, "needs_clarification", True)
    assert fields["recorded_allergy_conflict"] == "recorded allergy 'Biguanides' conflicts with metformin (biguanide)"
    assert store.is_flagged({"label": label, "needs_review": review})
    assert "Biguanides" not in repr(audit.await_args)


def test_unmapped_patient_login_gets_404(client, fake, fakes):
    assert _upload(client, _login(client, "patient3")).status_code == 404
    store.create_pending.assert_not_awaited()


@pytest.mark.parametrize("username", ["pharmacist", "physician", "nurse", "coordinator", "admin"])
def test_staff_cannot_upload_for_a_patient(client, fake, fakes, username):
    assert _upload(client, _login(client, username)).status_code == 403
    store.create_pending.assert_not_awaited()


def test_image_bytes_are_never_persisted(client, fake, fakes, monkeypatch):
    data = _image()
    writes, real_open = [], builtins.open

    def watch(file, mode="r", *a, **k):
        if any(c in mode for c in "wax+"):
            writes.append(file)
        return real_open(file, mode, *a, **k)

    monkeypatch.setattr(builtins, "open", watch)
    assert _upload(client, _login(client, "patient1"), data).status_code == 201
    assert writes == []
    stored = store.create_pending.await_args
    assert not any(isinstance(v, bytes | bytearray) for v in (*stored.args, *stored.kwargs.values()))
    assert "\\x89PNG" not in repr(stored)
    assert not [c.name for c in PatientPrescription.__table__.columns if isinstance(c.type, LargeBinary)]


def test_needs_review_from_the_reader_is_kept(client, fake, fakes):
    fake.needs_review = True
    assert _upload(client, _login(client, "patient1")).status_code == 201
    assert store.create_pending.await_args.args[4] is True


@pytest.mark.parametrize("label,review", [("unsafe_dose", False), ("expired", False), ("valid", True),
                                          ("needs_clarification", False)])
def test_flagged_upload_never_confirms_without_checked_flags(client, fakes, label, review):
    _, row = fakes
    row.update(label=label, needs_review=review)
    url = "/prescriptions/patient-uploads/7/confirm"
    resp = client.post(url, json={}, headers=_login(client, "ph.chen"))
    assert resp.status_code == 409
    store.confirm.assert_not_awaited()
    assert client.post(url, json={"checked_flags": True}, headers=_login(client, "ph.chen")).status_code == 200


def test_confirm_with_corrections_and_audit_without_phi(client, fakes):
    audit, _ = fakes
    resp = client.post("/prescriptions/patient-uploads/7/confirm", json={"frequency": "once_daily"},
                       headers=_login(client, "pharmacist"))
    assert resp.status_code == 200, resp.text
    assert store.confirm.await_args.args[1]["frequency"] == "once_daily"
    assert audit.await_args.kwargs["details"] == {"upload_id": 7, "status": "confirmed", "medication_id": "m1",
                                                  "corrected": True}
    assert "metformin" not in repr(audit.await_args)


def test_confirm_needs_a_medicine_and_a_known_frequency(client, fakes):
    _, row = fakes
    row["fields"] = {"drug_name": "metformin", "frequency": None}
    url = "/prescriptions/patient-uploads/7/confirm"
    assert client.post(url, json={}, headers=_login(client, "pharmacist")).status_code == 422
    store.confirm.assert_not_awaited()


def test_reject_reason_stays_out_of_the_audit(client, fakes):
    audit, _ = fakes
    resp = client.post("/prescriptions/patient-uploads/7/reject", json={"reason": "Photo is blurred, please retake"},
                       headers=_login(client, "pharmacist"))
    assert resp.status_code == 200 and resp.json()["status"] == "rejected"
    assert audit.await_args.kwargs["details"] == {"upload_id": 7, "status": "rejected"}
    assert "blurred" not in repr(audit.await_args)
    store.confirm.assert_not_awaited()


def test_decided_upload_cannot_be_decided_again(client, fakes):
    _, row = fakes
    row["status"] = "confirmed"
    headers = _login(client, "pharmacist")
    assert client.post("/prescriptions/patient-uploads/7/reject", json={"reason": "duplicate"},
                       headers=headers).status_code == 409


def test_physician_decides_only_for_care_team_patients(client, fakes):
    _, row = fakes
    row["patient_id"] = OTHER
    assert client.post("/prescriptions/patient-uploads/7/confirm", json={},
                       headers=_login(client, "physician")).status_code == 403


@pytest.mark.parametrize("username", ["admin", "nurse", "coordinator", "patient1"])
def test_other_roles_never_decide(client, fakes, username):
    headers = _login(client, username)
    assert client.post("/prescriptions/patient-uploads/7/confirm", json={"checked_flags": True},
                       headers=headers).status_code == 403
    assert client.post("/prescriptions/patient-uploads/7/reject", json={"reason": "no"},
                       headers=headers).status_code == 403
    assert client.get("/prescriptions/patient-uploads", headers=headers).status_code == 403


def test_read_only_demo_patient_still_uploads_but_demo_pharmacist_cannot_decide(client, fake, fakes, monkeypatch):
    from app.services import auth

    monkeypatch.setattr(auth.settings, "demo_read_only", True)
    assert _upload(client, _login(client, "patient1")).status_code == 201
    assert client.post("/prescriptions/patient-uploads/7/confirm", json={},
                       headers=_login(client, "pharmacist")).status_code == 403
    store.confirm.assert_not_awaited()
