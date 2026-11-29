"""Rx classifier interface (app/ml/rx/classifier.py): the abstain path, the Nova stub and the provider chain.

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
    RxClassifier,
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
    monkeypatch.setattr(R, "read_image", lambda image, model=None: reading)
    monkeypatch.setattr(R.Reading, "confidence", property(lambda self: 0.9))
    result = LocalRxClassifier(model=object(), calibration=IDENTITY).classify(b"png")
    assert result.label == "valid" and not result.abstained
    assert result.needs_review and result.rereads == ["date"] and "2056-10-20" in result.review_reasons[0]


def test_calibration_maps_raw_confidence_and_round_trips(tmp_path):
    cal = Calibration((0.2, 0.6, 0.9), (0.1, 0.5, 0.95), 0.4, {"fitted_on": "validation"})
    assert cal(0.0) == pytest.approx(0.1) and cal(1.0) == pytest.approx(0.95)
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


def test_nova_stub_reads_the_model_id_but_still_refuses_until_wired(monkeypatch):
    monkeypatch.setenv(C.NOVA_MODEL_ENV, "amazon.nova-lite-v1:0")
    nova = NovaRxClassifier()
    assert nova.configured and nova.model_id == "amazon.nova-lite-v1:0"
    with pytest.raises(NovaNotConfigured, match="not wired up yet"):
        nova.classify(b"png")


def test_chain_uses_nova_when_configured():
    nova, local = FakeNova(), FakeLocal()
    result = ChainRxClassifier(nova, local).classify(b"img")
    assert result.provider == "nova" and result.label == "expired"
    assert (nova.calls, local.calls) == (1, 0)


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
    """With the real Nova stub and the variable set, every call ends on the local classifier."""
    monkeypatch.setenv(C.NOVA_MODEL_ENV, "amazon.nova-lite-v1:0")
    local = FakeLocal()
    result = ChainRxClassifier(NovaRxClassifier(), local).classify(b"img")
    assert result.provider == "local" and result.fallback_reason == "nova failed (NovaNotConfigured)"
