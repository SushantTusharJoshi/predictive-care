"""Startup wiring: password reset uses the real sign-up account store."""
import app.routers.password_reset as pr
from app.data.models_staff import SqlStaffCredentials
from app.data.patient_accounts import SqlPatientAccounts, wire_onboarding
from app.services.password_reset import PATIENT, STAFF, AccountCredentials


def test_wire_onboarding_registers_the_credential_store(monkeypatch):
    monkeypatch.setattr(pr, "_credentials", None)
    wire_onboarding()
    assert isinstance(pr._credentials, AccountCredentials)
    assert isinstance(pr._credentials.stores[STAFF], SqlStaffCredentials)
    assert isinstance(pr._credentials.stores[PATIENT], SqlPatientAccounts)


def test_store_has_the_reset_interface():
    for store in (SqlPatientAccounts(), SqlStaffCredentials(), AccountCredentials(None, None)):
        assert callable(store.find_reset_account) and callable(store.update_password_hash)
