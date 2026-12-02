"""Rx classifier interface (app/ml/rx/classifier.py): the abstain path, field status, the Nova stub and the provider
chain with its cross-check.

Pure Python with fakes: no image, model or AWS needed.
"""
import pytest

from app.ml.rx import classifier as C
from app.ml.rx.classifier import (
    LOW_CONFIDENCE,
    Calibration,
    ChainRxClassifier,
    LocalRxClassifier,
    NovaNotConfigured,
    NovaRxClassifier,
    NovaRxReader,
    RxClassifier,
    RxReader,
    RxResult,
    decide,
)

VALID_FIELDS = {"drug_name": "metformin", "strength": "500 mg", "dose": "1 tablet", "route": "oral",
                "frequency": "twice_daily", "quantity": 60, "refills": 1, "prescriber": "Dr. Avery Placeholder, MD",
                "date": "2026-10-20", "allergies": "NKDA"}
IDENTITY = Calibration((0.0, 1.0), (0.0, 1.0), 0.5)


def _result(provider: str, label: str = "valid") -> RxResult:
    return RxResult(label=label, confidence=0.9, reasons=["all checks passed"], fields={}, provider=provider)


class FakeNova:
    name = "nova"

    def __init__(self, configured=True, error: Exception | None = None):
        self.configured, self.error, self.calls = configured, error, 0

    def classify(self, image: bytes) -> RxResult:
        self.calls += 1
        if self.error:
            raise self.error
        return _result("nova", "expired")


class FakeLocal:
    name = "local"

    def __init__(self):
        self.calls = 0

    def classify(self, image: bytes) -> RxResult:
        self.calls += 1
        return _result("local")


# ---------- decision and abstain path

def test_confident_reading_keeps_the_rules_label():
    label, reasons, conf, abstained, rules_label = decide(VALID_FIELDS, 0.9, IDENTITY)
    assert (label, reasons, abstained, rules_label) == ("valid", ["all checks passed"], False, "valid")
    assert conf == pytest.approx(0.9)


def test_low_confidence_abstains_to_needs_clarification_with_the_reason():
    expired = {**VALID_FIELDS, "date": "2024-01-01"}
    label, reasons, conf, abstained, rules_label = decide(expired, 0.2, IDENTITY)
    assert label == "needs_clarification" and abstained and rules_label == "expired"
    assert reasons[0] == LOW_CONFIDENCE and "expired" in reasons[1]
    assert conf == pytest.approx(0.2)


def test_a_confident_first_read_needs_no_review():
    assert C.review_outcome(0.99, 0.55, ()) == []


def test_review_names_what_to_check_for_each_cause():
    low = C.review_outcome(0.3, 0.55, ())
    assert len(low) == 1 and "not sure enough" in low[0] and "30%" in low[0]
    date = C.review_outcome(0.99, 0.55, ("date",), first_date="01/1-/2026", date="2026-01-12")
    assert len(date) == 1 and '"01/1-/2026"' in date[0] and "2026-01-12" in date[0] and "Check the date" in date[0]
    both = C.review_outcome(0.99, 0.55, ("dose", "strength"))
    assert [r.split(".")[0] for r in both] == ["The tablet count was read a second time because the first read did "
                                               "not fit the quantity dispensed", "The strength was read a second "
                                               "time against the drug's usual strengths"]


def test_local_classifier_marks_a_reread_result_for_review(monkeypatch):
    from app.ml.rx import reader as R

    reading = R.Reading(rows={}, text="", fields=dict(VALID_FIELDS), field_confidence={}, angle=0.0,
                        rereads=("date",), first_date="2056-10-20")
    monkeypatch.setattr(LocalRxClassifier, "read", lambda self, image: reading)
    monkeypatch.setattr(R.Reading, "confidence", property(lambda self: 0.9))
    result = LocalRxClassifier(model=object(), calibration=IDENTITY).classify(b"png")
    assert result.label == "valid" and not result.abstained
    assert result.needs_review and result.rereads == ["date"] and "2056-10-20" in result.review_reasons[0]


def test_calibration_maps_raw_confidence_and_round_trips(tmp_path):
    cal = Calibration((0.2, 0.6, 0.9), (0.1, 0.5, 0.95), 0.4, {"fitted_on": "validation"})
    assert cal(0.05) == pytest.approx(0.1) and cal(1.0) == pytest.approx(0.95)
    assert cal(0.0) == 0.0      # a raw 0 means nothing the rules need was read: never mapped above 0
    assert cal(0.4) == pytest.approx(0.3)
    cal.save(tmp_path / "c.json")
    assert Calibration.load(tmp_path / "c.json") == cal


def test_committed_calibration_is_monotone_and_has_a_threshold():
    cal = C.default_calibration()
    assert len(cal.x) == len(cal.y) >= 2 and list(cal.x) == sorted(cal.x) and list(cal.y) == sorted(cal.y)
    assert 0.0 <= cal.threshold < 1.0 and cal.meta["fitted_on"] == "validation"


def test_committed_calibration_keeps_the_raw_ranking():
    # strictly increasing, so two raw confidences are never tied by the map (an isotonic fit on two validation errors
    # mapped 0.0005 to 1 onto two values)
    cal = C.default_calibration()
    assert all(a < b for a, b in zip(cal.y, cal.y[1:], strict=False)) and cal(0.0) == 0.0


# ---------- providers

def test_both_providers_satisfy_the_protocol():
    assert isinstance(LocalRxClassifier(), RxClassifier)
    assert isinstance(NovaRxClassifier(model_id=""), RxClassifier)
    assert isinstance(ChainRxClassifier(FakeNova(), FakeLocal()), RxClassifier)


def test_nova_stub_is_not_configured_without_the_env(monkeypatch):
    monkeypatch.delenv(C.NOVA_MODEL_ENV, raising=False)
    nova = NovaRxClassifier()
    assert not nova.configured
    with pytest.raises(NovaNotConfigured, match=C.NOVA_MODEL_ENV):
        nova.classify(b"png")


NOVA_ON = {C.NOVA_ENABLED_ENV: "1", C.NOVA_MODEL_ENV: "amazon.nova-lite-v1:0", "AWS_ACCESS_KEY_ID": "test",
           "AWS_SECRET_ACCESS_KEY": "test"}


@pytest.mark.parametrize("drop", [C.NOVA_ENABLED_ENV, C.NOVA_MODEL_ENV, "AWS_SECRET_ACCESS_KEY"])
def test_nova_stays_disabled_unless_the_flag_the_model_and_aws_credentials_are_all_set(drop):
    env = {k: v for k, v in NOVA_ON.items() if k != drop}
    nova = NovaRxReader(env=env)
    assert not nova.available and not nova.configured
    with pytest.raises(NovaNotConfigured, match="disabled"):
        nova.classify(b"png")


def test_nova_stub_with_everything_set_is_available_but_still_refuses_until_wired():
    nova = NovaRxReader(env=NOVA_ON)
    assert nova.available and nova.model_id == "amazon.nova-lite-v1:0"
    assert isinstance(nova, RxReader)
    with pytest.raises(NovaNotConfigured, match="not wired up yet"):
        nova.classify(b"png")


def test_chain_uses_nova_when_configured_and_cross_checks_it_against_local():
    nova, local = FakeNova(), FakeLocal()
    result = ChainRxClassifier(nova, local).classify(b"img")
    assert result.provider == "nova" and result.label == "expired"
    assert (nova.calls, local.calls) == (1, 1)
    # the labels disagree (expired against valid): a pharmacist reviews it
    assert result.needs_review and result.cross_check["labels"] == ["expired", "valid"]


def test_chain_skips_nova_when_unset():
    nova, local = FakeNova(configured=False), FakeLocal()
    result = ChainRxClassifier(nova, local).classify(b"img")
    assert result.provider == "local" and result.fallback_reason is None
    assert (nova.calls, local.calls) == (0, 1)


@pytest.mark.parametrize("error", [TimeoutError("slow"), RuntimeError("throttled"), NovaNotConfigured("stub")])
def test_chain_falls_back_to_local_when_nova_fails(error):
    nova, local = FakeNova(error=error), FakeLocal()
    result = ChainRxClassifier(nova, local).classify(b"img")
    assert result.provider == "local" and (nova.calls, local.calls) == (1, 1)
    assert result.fallback_reason == f"nova failed ({type(error).__name__})"


def test_default_chain_falls_back_to_the_local_stub_path(monkeypatch):
    """With the real Nova stub enabled, every call ends on the local classifier."""
    for k, v in NOVA_ON.items():
        monkeypatch.setenv(k, v)
    local = FakeLocal()
    result = ChainRxClassifier(NovaRxClassifier(), local).classify(b"img")
    assert result.provider == "local" and result.fallback_reason == "nova failed (NovaNotConfigured)"


def test_the_default_nova_reader_is_off_without_the_flag(monkeypatch):
    monkeypatch.delenv(C.NOVA_ENABLED_ENV, raising=False)
    monkeypatch.setenv(C.NOVA_MODEL_ENV, "amazon.nova-lite-v1:0")
    local = FakeLocal()
    result = ChainRxClassifier(NovaRxReader(), local).classify(b"img")
    assert result.provider == "local" and result.fallback_reason is None and local.calls == 1


# ---------- cross-check with fakes

class FieldReader:
    def __init__(self, name, fields, label="valid", available=True, delay=0.0, error=None):
        self.name, self.fields, self.label, self.available = name, fields, label, available
        self.delay, self.error, self.calls = delay, error, 0

    def classify(self, image):
        import time

        self.calls += 1
        time.sleep(self.delay)
        if self.error:
            raise self.error
        return RxResult(label=self.label, confidence=0.9, reasons=["all checks passed"], fields=dict(self.fields),
                        provider=self.name)


def test_cross_check_agreeing_readers_need_no_extra_review():
    nova, local = FieldReader("nova", VALID_FIELDS), FieldReader("local", VALID_FIELDS)
    result = ChainRxClassifier(nova, local).classify(b"img")
    assert result.provider == "nova" and not result.needs_review and result.cross_check is None


@pytest.mark.parametrize("field,other", [("date", "2026-10-21"), ("strength", "1000 mg"), ("drug_name", None),
                                         ("allergies", "penicillin")])
def test_cross_check_any_field_disagreement_sends_the_result_to_review(field, other):
    nova = FieldReader("nova", VALID_FIELDS)
    local = FieldReader("local", {**VALID_FIELDS, field: other})
    result = ChainRxClassifier(nova, local).classify(b"img")
    assert result.provider == "nova" and result.needs_review
    assert result.cross_check["fields"] == [field] and result.cross_check["local"] == {field: other}
    assert "disagree on" in result.review_reasons[-1] and C.FIELD_WORDS[field] in result.review_reasons[-1]


def test_cross_check_ignores_case_and_spacing():
    nova = FieldReader("nova", {**VALID_FIELDS, "allergies": "nkda "})
    assert C.cross_check(nova.classify(b""), FieldReader("local", VALID_FIELDS).classify(b"")) == []


def test_chain_uses_local_when_nova_times_out():
    nova, local = FieldReader("nova", VALID_FIELDS, delay=0.5), FieldReader("local", VALID_FIELDS)
    result = ChainRxClassifier(nova, local, timeout_s=0.05).classify(b"img")
    assert result.provider == "local" and result.fallback_reason == "nova failed (TimeoutError)"


def test_chain_uses_local_once_the_call_budget_is_spent():
    clock = [0.0]
    budget = C.CallBudget(max_calls=1, window_s=60.0, clock=lambda: clock[0])
    nova, local = FieldReader("nova", VALID_FIELDS), FieldReader("local", VALID_FIELDS)
    chain = ChainRxClassifier(nova, local, budget=budget)
    assert chain.classify(b"1").provider == "nova"
    second = chain.classify(b"2")
    assert second.provider == "local" and second.fallback_reason == "nova skipped (call budget spent)"
    assert nova.calls == 1
    clock[0] = 61.0     # the window has passed
    assert chain.classify(b"3").provider == "nova" and nova.calls == 2


def test_aws_credentials_are_found_by_variable_name_only():
    assert C.aws_credentials_in_env({"AWS_PROFILE": "dev"})
    assert C.aws_credentials_in_env({"AWS_ACCESS_KEY_ID": "a", "AWS_SECRET_ACCESS_KEY": "b"})
    assert not C.aws_credentials_in_env({"AWS_ACCESS_KEY_ID": "a"})
    assert not C.aws_credentials_in_env({})


# ---------- field status and the future date

def test_field_status_says_read_unsure_or_unreadable():
    fields = {**VALID_FIELDS, "drug_name": None}
    conf = {f: 0.95 for f in VALID_FIELDS} | {"strength": 0.2}
    status = C.field_status(fields, conf, rereads=("date",))
    assert status["drug_name"]["status"] == "unreadable"
    assert status["strength"]["status"] == "unsure"
    assert status["date"]["status"] == "unsure"           # a re-read value is never "read"
    assert status["refills"] == {"status": "read", "confidence": 0.95}
    reasons = C.status_review(fields, status)
    assert reasons == ["Could not read: drug. Check the paper.", "Not sure of: strength, date. Check against the paper."]


def test_a_value_must_be_plausible_to_count_as_read():
    conf = {f: 0.99 for f in VALID_FIELDS}
    assert all(s["status"] == "read" for s in C.field_status(VALID_FIELDS, conf).values())
    odd = {**VALID_FIELDS, "allergies": "740", "quantity": 26, "refills": 40, "strength": "600 mg"}
    status = C.field_status(odd, conf)
    assert {f: status[f]["status"] for f in ("allergies", "quantity", "refills", "strength")} == dict.fromkeys(
        ("allergies", "quantity", "refills", "strength"), "unsure")
    # the quantity is tablets x times a day x a common days supply: 1 x 2 x 14 = 28 fits, 1 x 2 x 13 does not
    assert C.plausible("quantity", {**VALID_FIELDS, "quantity": 28}) and \
        not C.plausible("quantity", {**VALID_FIELDS, "quantity": 26})
    assert not C.plausible("quantity", VALID_FIELDS, rereads=("dose",))     # a re-read count proves nothing
    for note in ("NKDA", "NKA", "penicillin", "sulfa", "ACE inhibitors", "ACE inhibitors (angioedema)",
                 "penicillin, latex"):
        assert C.plausible("allergies", {"allergies": note}), note
    for note in ("tll", "NDh", "PcE inhib/tors"):
        assert not C.plausible("allergies", {"allergies": note}), note


def test_layout_floors_are_per_network_and_a_value_both_networks_read_counts_at_the_lower_floor(monkeypatch):
    floors = {m: {f: (0.9, 0.5) for f in C.STATUS_FIELDS} for m in ("base", "fonts")}
    monkeypatch.setattr(C, "LAYOUT_FLOORS", floors)
    conf = {f: 0.7 for f in VALID_FIELDS}
    alone = C.field_status(VALID_FIELDS, conf, path="layout", layout_model="fonts")
    assert alone["drug_name"]["status"] == "unsure"
    both = C.field_status(VALID_FIELDS, conf, path="layout", layout_model="fonts", second=dict(VALID_FIELDS))
    assert both["drug_name"]["status"] == "read"
    other = C.field_status(VALID_FIELDS, conf, path="layout", layout_model="fonts",
                           second={**VALID_FIELDS, "drug_name": "losartan"})
    assert other["drug_name"]["status"] == "unsure" and other["date"]["status"] == "read"


def test_a_date_not_read_never_supports_valid_on_the_layout_path():
    conf = {f: 0.99 for f in VALID_FIELDS}
    status = C.field_status(VALID_FIELDS, conf, rereads=("date",))
    label, reasons, abstained = C.date_gate("valid", ["all checks passed"], False, status, "layout")
    assert (label, abstained) == ("needs_clarification", True) and reasons[0] == C.DATE_NOT_READ
    assert C.date_gate("valid", ["all checks passed"], False, status, "fixed") == ("valid", ["all checks passed"],
                                                                                 False)
    read = C.field_status(VALID_FIELDS, conf)
    assert C.date_gate("valid", ["all checks passed"], False, read, "layout")[0] == "valid"
    assert C.date_gate("expired", ["old"], False, status, "layout") == ("expired", ["old"], False)


def test_the_committed_layout_floors_cover_both_networks_and_every_field():
    import json

    data = json.loads(C.LAYOUT_FLOORS_PATH.read_text())
    for model in ("base", "fonts"):
        assert set(data["floors"][model]) == set(C.STATUS_FIELDS)
        assert all(0.0 < g <= a <= 1.01 for a, g in data["floors"][model].values())
    assert data["read_target"] == 0.995 and "validation" in data["fitted_on"]


def test_the_base_layout_network_and_calibration_are_mains_unchanged():
    import hashlib

    from app.ml.rx.layout import BASE_MODEL_PATH

    assert hashlib.sha1(BASE_MODEL_PATH.read_bytes()).hexdigest() == "173cf310160097ba496637ce8c85cc3e70531ff6"
    assert C.Calibration.load(C.BASE_LAYOUT_CALIBRATION_PATH).threshold == 0.45


def test_a_future_date_is_never_valid_and_goes_to_review():
    fields = {**VALID_FIELDS, "date": "2028-10-28"}
    label, reasons, *_ = decide(fields, 0.99, IDENTITY)
    assert label == "needs_clarification" and reasons[0].startswith("dated in the future")
    status = C.field_status(fields, {f: 0.99 for f in fields})
    assert any("dated in the future (2028-10-28" in r for r in C.status_review(fields, status))



# ---------- the base network keeps main's floors, and missing or mismatched files fail closed

def test_a_date_both_networks_agree_on_at_low_confidence_never_makes_a_base_sheet_valid():
    """Base network, every field the rules use at 0.95, the date at 0.45 and both networks reading the same date:
    main sends this to review, so must we (agreement is weak evidence: both read the same phrase boxes)."""
    floors = C.layout_floors()
    assert all(a >= 0.9 and g >= 0.9 for a, g in floors["base"].values())
    conf = {f: 0.95 for f in VALID_FIELDS} | {"date": 0.45}
    label, reasons, _, abstained, _, status = C.answer(VALID_FIELDS, 0.95, conf, (), "layout", IDENTITY,
                                                       layout_model="base", second=dict(VALID_FIELDS))
    assert status["date"]["status"] == "unsure" and label != "valid" and abstained
    assert C.status_review(VALID_FIELDS, status)


def test_the_routing_rule_uses_the_base_network_only_where_mains_calibration_answers():
    from types import SimpleNamespace

    cal = Calibration((0.0, 1.0), (0.0, 1.0), 0.45)
    assert C.use_base(SimpleNamespace(form_found=True, confidence=0.5), cal)
    assert not C.use_base(SimpleNamespace(form_found=True, confidence=0.4), cal)
    assert not C.use_base(SimpleNamespace(form_found=False, confidence=0.99), cal)


def test_the_layout_path_refuses_to_run_without_the_base_network(monkeypatch):
    Image = pytest.importorskip("PIL.Image")

    import app.ml.rx.layout as L

    monkeypatch.setattr(L, "base_layout_model", lambda: None)
    with pytest.raises(C.ArtifactError, match="reader_layout_base.npz"):
        C.read_routed(Image.new("RGB", (900, 1200), "white"))


def test_a_missing_layout_calibration_fails_closed(monkeypatch, tmp_path):
    for name, loader in (("BASE_LAYOUT_CALIBRATION_PATH", C.base_layout_calibration),
                         ("LAYOUT_CALIBRATION_PATH", C.layout_calibration)):
        monkeypatch.setattr(C, name, tmp_path / "missing.json")
        loader.cache_clear()
        clf = C.LocalRxClassifier()
        with pytest.raises(C.ArtifactError, match="missing"):
            clf.calibration_for("layout", "base" if name.startswith("BASE") else "fonts")
        loader.cache_clear()


def test_a_calibration_fitted_for_another_model_fails_closed(monkeypatch, tmp_path):
    wrong = tmp_path / "cal.json"
    Calibration((0.0, 1.0), (0.0, 1.0), 0.5, {"model_sha256": "0" * 64}).save(wrong)
    monkeypatch.setattr(C, "LAYOUT_CALIBRATION_PATH", wrong)
    C.layout_calibration.cache_clear()
    with pytest.raises(C.ArtifactError, match="another model"):
        C.layout_calibration()
    Calibration((0.0, 1.0), (0.0, 1.0), 0.5).save(wrong)       # no model recorded at all
    C.layout_calibration.cache_clear()
    with pytest.raises(C.ArtifactError, match="does not record"):
        C.layout_calibration()
    C.layout_calibration.cache_clear()


def test_the_committed_calibrations_and_floors_name_their_model_files():
    from app.ml.rx.layout import BASE_MODEL_PATH, MODEL_PATH
    from app.ml.rx.reader import MODEL_PATH as OWN_MODEL

    for cal, model in ((C.CALIBRATION_PATH, OWN_MODEL), (C.LAYOUT_CALIBRATION_PATH, MODEL_PATH),
                       (C.BASE_LAYOUT_CALIBRATION_PATH, BASE_MODEL_PATH)):
        assert Calibration.load(cal).meta["model_sha256"] == C.file_sha256(model), cal.name
    assert C.load_layout_floors()["base"] and C.load_layout_floors()["fonts"]


def test_a_floors_file_missing_a_field_or_fitted_for_another_model_fails_closed(tmp_path):
    import json

    data = json.loads(C.LAYOUT_FLOORS_PATH.read_text())
    with pytest.raises(C.ArtifactError, match="missing"):
        C.load_layout_floors(tmp_path / "none.json")
    short = json.loads(json.dumps(data))
    del short["floors"]["fonts"]["refills"]
    (tmp_path / "short.json").write_text(json.dumps(short))
    with pytest.raises(C.ArtifactError, match="refills"):
        C.load_layout_floors(tmp_path / "short.json")
    other = {**data, "model_sha256": {**data["model_sha256"], "fonts": "0" * 64}}
    (tmp_path / "other.json").write_text(json.dumps(other))
    with pytest.raises(C.ArtifactError, match="another model"):
        C.load_layout_floors(tmp_path / "other.json")


def test_a_field_with_no_floor_fails_closed(monkeypatch):
    monkeypatch.setattr(C, "LAYOUT_FLOORS", {"base": {}, "fonts": {}})
    with pytest.raises(C.ArtifactError):
        C.field_status(VALID_FIELDS, {f: 0.99 for f in VALID_FIELDS}, path="layout", layout_model="fonts")


def test_the_safety_gate_fails_when_a_safety_number_rises():
    from app.ml.rx.safety_gate import breaches, main

    def lay(cw=0, fv=0, ev=0):
        return {"confident_wrong": cw, "flagged_valid": fv, "confusion": {"expired": {"valid": ev}}}

    def own_form(expired_valid=0, unsafe_valid=0):
        return {"confusion": {"valid": {"valid": 239}, "expired": {"valid": expired_valid},
                              "unsafe_dose": {"valid": unsafe_valid}, "needs_clarification": {"valid": 0}}}

    own = own_form()
    assert breaches(lay(), own) == []
    assert breaches(lay(cw=1), own) and breaches(lay(fv=1), own) and breaches(lay(ev=1), own)
    assert breaches(lay(), own_form(expired_valid=1))
    assert breaches(lay(), own_form(unsafe_valid=1)) == ["own form test: flagged_valid 1 > 0"]
    with pytest.raises(SystemExit):
        import json
        import tempfile
        from pathlib import Path

        p = Path(tempfile.mkdtemp()) / "l.json"
        p.write_text(json.dumps(lay(cw=2)))
        main(["--layouts", str(p)])
