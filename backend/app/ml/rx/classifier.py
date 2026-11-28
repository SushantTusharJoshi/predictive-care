"""Prescription classifiers behind one interface, and the chain the API uses (stage B2).

    RxClassifier         protocol: classify(image bytes) -> RxResult
    LocalRxClassifier    trained reader (reader.py) + deterministic rules (rules.py), with a calibrated confidence
                         and an abstain path: below the threshold the label is needs_clarification, reason
                         "low confidence". CPU only, no network, no Tesseract.
    NovaRxClassifier     Amazon Nova on Bedrock, not wired yet: raises NovaNotConfigured. RX_BEDROCK_MODEL_ID
                         names the model once it is.
    ChainRxClassifier    Nova when configured, the local classifier when it is not or when Nova fails.

Synthetic data only: the rules' dose table is illustrative, not clinical (docs/rx/rules.md).
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Protocol, runtime_checkable

from app.ml.rx.rules import classify_rules

logger = logging.getLogger(__name__)

CALIBRATION_PATH = Path(__file__).with_name("reader_calibration.json")
LOW_CONFIDENCE = "low confidence"
NOVA_MODEL_ENV = "RX_BEDROCK_MODEL_ID"


@dataclass
class RxResult:
    label: str
    confidence: float                 # calibrated probability that the label is right
    reasons: list[str]
    fields: dict
    provider: str
    field_confidence: dict = field(default_factory=dict)
    abstained: bool = False
    rules_label: str | None = None    # what the rules said before the abstain path
    fallback_reason: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@runtime_checkable
class RxClassifier(Protocol):
    name: str

    def classify(self, image: bytes) -> RxResult: ...


class NovaNotConfigured(RuntimeError):
    """Raised by NovaRxClassifier until the Bedrock integration exists."""


# ---------------------------------------------------------------- calibration

@dataclass(frozen=True)
class Calibration:
    """Isotonic map from the reader's raw confidence to P(label correct), fitted on the validation split."""

    x: tuple[float, ...]
    y: tuple[float, ...]
    threshold: float          # calibrated confidence below which the classifier abstains
    meta: dict = field(default_factory=dict)

    def __call__(self, raw: float) -> float:
        import numpy as np

        if not self.x:
            return float(raw)
        return float(np.interp(raw, self.x, self.y))

    @classmethod
    def load(cls, path: Path = CALIBRATION_PATH) -> Calibration:
        data = json.loads(path.read_text())
        return cls(tuple(data["x"]), tuple(data["y"]), float(data["threshold"]), data.get("meta", {}))

    def save(self, path: Path) -> None:
        path.write_text(json.dumps({"x": list(self.x), "y": list(self.y), "threshold": self.threshold,
                                    "meta": self.meta}, indent=1, sort_keys=True) + "\n")


@lru_cache(maxsize=1)
def default_calibration() -> Calibration:
    return Calibration.load(CALIBRATION_PATH)


def decide(fields: dict, raw_confidence: float, calibration: Calibration) -> tuple[str, list[str], float, bool, str]:
    """(label, reasons, calibrated confidence, abstained, rules label) for fields read with this confidence."""
    rules_label, reasons = classify_rules(fields)
    confidence = calibration(raw_confidence)
    if confidence < calibration.threshold:
        return ("needs_clarification", [LOW_CONFIDENCE, f"the reader suggested {rules_label}: {'; '.join(reasons)}"],
                confidence, True, rules_label)
    return rules_label, reasons, confidence, False, rules_label


# ---------------------------------------------------------------- providers

class LocalRxClassifier:
    """Trained sliding-window reader + rules. Loads its weights and calibration once, on first use."""

    name = "local"

    def __init__(self, model=None, calibration: Calibration | None = None):
        self._model, self._calibration = model, calibration

    @property
    def model(self):
        if self._model is None:
            from app.ml.rx.reader import default_model

            self._model = default_model()
        return self._model

    @property
    def calibration(self) -> Calibration:
        if self._calibration is None:
            self._calibration = default_calibration()
        return self._calibration

    def classify(self, image) -> RxResult:
        from app.ml.rx.reader import read_image

        reading = read_image(image, self.model)
        label, reasons, confidence, abstained, rules_label = decide(reading.fields, reading.confidence,
                                                                     self.calibration)
        return RxResult(label=label, confidence=round(confidence, 4), reasons=reasons, fields=reading.fields,
                        provider=self.name, abstained=abstained, rules_label=rules_label,
                        field_confidence={k: round(v, 4) for k, v in reading.field_confidence.items()})


class NovaRxClassifier:
    """Amazon Nova (Bedrock) placeholder. configured is True once RX_BEDROCK_MODEL_ID is set; classify always
    raises NovaNotConfigured until the Bedrock call is written, so the chain falls back to the local model."""

    name = "nova"

    def __init__(self, model_id: str | None = None):
        self.model_id = model_id if model_id is not None else os.getenv(NOVA_MODEL_ENV, "").strip()

    @property
    def configured(self) -> bool:
        return bool(self.model_id)

    def classify(self, image: bytes) -> RxResult:
        if not self.configured:
            raise NovaNotConfigured(f"Amazon Nova is not configured: set {NOVA_MODEL_ENV} to a Bedrock model id")
        raise NovaNotConfigured(f"Amazon Nova ({self.model_id}) is not wired up yet; the Bedrock call lands with "
                                "the AWS stage")


class ChainRxClassifier:
    """Primary (Nova) when it is configured; the fallback (local) when it is not, or when the primary raises."""

    name = "chain"

    def __init__(self, primary=None, fallback: RxClassifier | None = None):
        self.primary = primary if primary is not None else NovaRxClassifier()
        self.fallback = fallback if fallback is not None else LocalRxClassifier()

    def classify(self, image: bytes) -> RxResult:
        reason = None
        if getattr(self.primary, "configured", True):
            try:
                return self.primary.classify(image)
            except Exception as exc:  # any provider failure falls back; the type is logged, never the image
                reason = f"{self.primary.name} failed ({type(exc).__name__})"
                logger.warning("rx classifier %s", reason)
        result = self.fallback.classify(image)
        result.fallback_reason = reason
        return result


@lru_cache(maxsize=1)
def default_chain() -> ChainRxClassifier:
    return ChainRxClassifier()
