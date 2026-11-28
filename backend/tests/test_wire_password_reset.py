"""Startup wiring: password reset uses the real sign-up account store."""
import app.routers.password_reset as pr
from app.data.patient_accounts import SqlPatientAccounts, wire_onboarding


def test_wire_onboarding_registers_the_credential_store(monkeypatch):
    monkeypatch.setattr(pr, "_credentials", None)
    wire_onboarding()
    assert isinstance(pr._credentials, SqlPatientAccounts)


def test_store_has_the_reset_interface():
    store = SqlPatientAccounts()
    assert callable(store.find_reset_account) and callable(store.update_password_hash)
