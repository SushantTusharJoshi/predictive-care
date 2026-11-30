"""Rx rules: one reasoned verdict per class, and the rules reproduce every ground-truth label from true fields."""
from datetime import date

import pytest

from app.ml.rx import classify_rules
from app.ml.rx.dataset import build_split_labels
from app.ml.rx.rules import MAX_DAILY_MG, allergy_conflict, parse_mg, parse_tablets

REF = date(2026, 11, 1)
BASE = {"drug_name": "lisinopril", "strength": "10 mg", "dose": "1 tablet", "route": "oral",
        "frequency": "once_daily", "quantity": 30, "refills": 1, "date": "2026-10-01", "allergies": "NKDA"}


def rx(**changes):
    return {**BASE, **changes}


def test_valid():
    assert classify_rules(rx(), REF) == ("valid", ["all checks passed"])


def test_expired_date():
    label, reasons = classify_rules(rx(date="2025-09-01"), REF)
    assert label == "expired" and "more than 365 days" in reasons[0]
    assert classify_rules(rx(date="2025-11-01"), REF)[0] == "valid"  # exactly 365 days is still valid


def test_dose_above_plausible_maximum():
    label, reasons = classify_rules(rx(strength="20 mg", dose="3 tablets", frequency="twice_daily"), REF)
    assert label == "unsafe_dose"
    assert reasons == ["120 mg/day is above the illustrative maximum of 80 mg/day for lisinopril"]
    assert classify_rules(rx(strength="20 mg", dose="2 tablets", frequency="twice_daily"), REF)[0] == "valid"


@pytest.mark.parametrize(("changes", "reason"), [
    ({"strength": None}, "strength missing"),
    ({"dose": None}, "dose illegible or missing"),
    ({"dose": "~~~"}, "dose illegible or missing"),
    ({"drug_name": None}, "drug not recognised in the medication catalogue"),
    ({"date": None}, "date missing or unreadable"),
    ({"frequency": None}, "frequency missing or not a daily schedule"),
])
def test_missing_or_illegible_fields_need_clarification(changes, reason):
    assert classify_rules(rx(**changes), REF) == ("needs_clarification", [reason])


def test_allergy_conflict_note():
    label, reasons = classify_rules(rx(allergies="ACE inhibitors (angioedema)"), REF)
    assert label == "needs_clarification"
    assert reasons == ["allergy note 'ACE inhibitors (angioedema)' conflicts with lisinopril (ace inhibitor)"]
    assert allergy_conflict("atorvastatin", "statins (myopathy)") == "statin"
    assert allergy_conflict("lisinopril", "penicillin") is None
    assert allergy_conflict("losartan", "carbs") is None  # whole words only


def test_priority_and_all_reasons_kept():
    label, reasons = classify_rules(rx(date="2024-01-01", strength=None), REF)
    assert label == "expired" and len(reasons) == 2 and "strength missing" in reasons


def test_parsers():
    assert parse_mg("20 mg") == 20 and parse_mg("20mg") == 20 and parse_mg(None) is None and parse_mg("mg") is None
    assert parse_tablets("2 tablets") == 2 and parse_tablets("1 tablet") == 1 and parse_tablets(None) is None


def test_table_covers_the_catalogue_drugs():
    from app.ml.rx.extract import medication_catalogue

    assert set(MAX_DAILY_MG) <= set(medication_catalogue())
    assert all(v > 0 for v in MAX_DAILY_MG.values())


def test_rules_reproduce_every_label_from_true_fields():
    """With perfect extraction the rules are exact, so any eval gap is extraction error."""
    for labs in build_split_labels(total=600).values():
        for lab in labs:
            fields = {**lab["fields"], "allergies": lab["allergies"]}
            assert classify_rules(fields, date.fromisoformat(lab["reference_date"]))[0] == lab["class_label"], \
                lab["uid"]


def test_a_date_after_the_reference_date_is_dated_in_the_future_and_never_valid():
    label, reasons = classify_rules(rx(date="2028-10-28"), REF)
    assert label == "needs_clarification"
    assert reasons == ["dated in the future: written 2028-10-28, after 2026-11-01"]
    assert classify_rules(rx(date="2026-11-01"), REF)[0] == "valid"       # the reference day itself is fine
    # a future date and an unsafe dose: the dose decides the label, both reasons are kept
    label, reasons = classify_rules(rx(date="2027-01-01", strength="20 mg", dose="3 tablets",
                                       frequency="twice_daily"), REF)
    assert label == "unsafe_dose" and any(r.startswith("dated in the future") for r in reasons)


def test_rules_reproduce_every_label_of_the_layouts_set_from_true_fields():
    """The other layouts (future dates and illegible drug names included) keep the rules exact on true fields."""
    from app.ml.rx.dataset import build_layout_split_labels

    for labs in build_layout_split_labels(total=300).values():
        for lab in labs:
            fields = {**lab["fields"], "allergies": lab["allergies"]}
            assert classify_rules(fields, date.fromisoformat(lab["reference_date"]))[0] == lab["class_label"], \
                lab["uid"]
