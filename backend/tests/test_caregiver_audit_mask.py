"""The admin audit view masks a caregiver's username (their email) with the email_ref pseudonym the logs use.

A caregiver signs in with the address a patient invited, so the raw username is an email. Staff and patient display
are unchanged (tests/test_visibility.py covers the patient MRN display).
"""
import json
from datetime import datetime
from types import SimpleNamespace

from app.data import database_pg as db
from app.services.email_sender import email_ref

CAREGIVER = "family.member@example.org"


def _event(username, role, **extra):
    return SimpleNamespace(timestamp=datetime(2026, 12, 4), username=username, role=role,
                           action=extra.get("action", "view_caregiver_summary"), resource="caregiver-links",
                           patient_id_accessed=None, details={"outcome": "allowed"})


def test_a_caregiver_username_is_shown_as_its_email_pseudonym():
    row = db.audit_row(_event(CAREGIVER, "caregiver"), None, None)
    assert row["user"] == row["username"] == f"caregiver {email_ref(CAREGIVER)}"
    assert row["role"] == "caregiver"
    assert CAREGIVER not in json.dumps(row) and "example.org" not in json.dumps(row)


def test_the_pseudonym_matches_the_one_in_log_lines_whatever_the_case():
    # email_ref lowercases and trims, so the audit view and the log lines name the same caregiver the same way
    upper = db.audit_row(_event(" Family.Member@Example.ORG ", "caregiver"), None, None)
    assert upper["username"] == f"caregiver {email_ref(CAREGIVER)}"


def test_an_anonymous_caregiver_row_stays_anonymous():
    # a failed invitation accept is written before anyone is signed in
    row = db.audit_row(_event("anonymous", "caregiver", action="accept_caregiver_invite_failed"), None, None)
    assert row["username"] == "anonymous"


def test_staff_display_is_unchanged():
    for username, role in (("dr.smith", "physician"), ("nurse.real@clinic.example", "nurse"), ("admin", "admin")):
        row = db.audit_row(_event(username, role), None, None)
        assert row["user"] == row["username"] == username, role
