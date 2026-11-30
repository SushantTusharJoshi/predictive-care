"""Prescription classifiers behind one interface, and the chain the API uses (stage B2).

    RxClassifier         protocol: classify(image bytes) -> RxResult
    RxReader             protocol for a reader the chain can call first: RxClassifier plus `available`
    LocalRxClassifier    trained reader (reader.py) + deterministic rules (rules.py), with a calibrated confidence
                         and an abstain path: below the threshold the label is needs_clarification, reason
                         "low confidence". It also marks a result as needing a pharmacist's review (needs_review)
                         when the confidence is under the threshold, the date's re-read disagreed with its first
                         read, the tablet count or strength came from a re-read, the date is after the reference
                         date, or a field the rules use was not read clearly (review_reasons, plain words). Each
                         field gets a status: read, unsure or unreadable (field_status). It reads our own form at
                         its fixed row positions and falls back to the layout-free reader (layout.py, rows found by
                         their printed labels) for photos and other layouts (read_routed). CPU only, no network, no
                         Tesseract.
    NovaRxReader         Amazon Nova on Bedrock, a stub: available only when RX_NOVA_ENABLED=1, RX_BEDROCK_MODEL_ID
                         is set and AWS credentials are in the environment; even then classify raises
                         NovaNotConfigured until the Bedrock call is written. No AWS SDK call is made.
    ChainRxClassifier    the primary reader (Nova) when available, cross-checked against the local classifier:
                         any disagreement on a field the rules use sends the result to review. The local result is
                         used when the primary is unavailable, fails, times out or the call budget is spent.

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
LAYOUT_CALIBRATION_PATH = Path(__file__).with_name("reader_layout_calibration.json")
LOW_CONFIDENCE = "low confidence"
NOVA_MODEL_ENV = "RX_BEDROCK_MODEL_ID"
NOVA_ENABLED_ENV = "RX_NOVA_ENABLED"
NOVA_TIMEOUT_S = 20.0
NOVA_MAX_CALLS_PER_DAY = 500
# AWS credentials in the environment (no SDK call is made to look for them)
AWS_CREDENTIAL_ENVS = (("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"), ("AWS_PROFILE",),
                       ("AWS_WEB_IDENTITY_TOKEN_FILE", "AWS_ROLE_ARN"), ("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI",),
                       ("AWS_CONTAINER_CREDENTIALS_FULL_URI",))

# Fields shown to the pharmacist with a status, in this order
STATUS_FIELDS = ("drug_name", "strength", "dose", "route", "frequency", "quantity", "refills", "date", "allergies",
                 "prescriber")
# Fields the rules decide on: one that is not "read" sends the result to review, and the chain cross-checks them
DECISION_FIELDS = ("drug_name", "strength", "dose", "frequency", "date", "allergies")
# Raw confidence (the weakest character on the field's row) at or above which a field counts as "read", per path.
# The lowest floor (of 0.3 to 0.9) at which 99% of the fields marked read are right on validation: our form's
# validation split for "fixed" (99.6% at 0.3), the layouts set's for "layout" (99.0% at 0.9; docs/rx/layouts.md).
# Below it the field is "unsure".
READ_MIN = {"fixed": 0.3, "layout": 0.9}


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
    # a pharmacist must confirm the result before it is used: what to check, in plain words (review_outcome)
    needs_review: bool = False
    review_reasons: list[str] = field(default_factory=list)
    rereads: list[str] = field(default_factory=list)   # fields the rules use that came from a re-read
    # field -> {"status": "read" | "unsure" | "unreadable", "confidence": raw confidence} (field_status)
    field_status: dict = field(default_factory=dict)
    path: str = "fixed"           # "fixed" row positions or "layout" (rows found by their printed labels)
    page_found: bool = False      # the paper was found in a photo and straightened first
    cross_check: dict | None = None   # ChainRxClassifier: what the two readers disagreed on

    def to_dict(self) -> dict:
        return asdict(self)


@runtime_checkable
class RxClassifier(Protocol):
    name: str

    def classify(self, image: bytes) -> RxResult: ...


@runtime_checkable
class RxReader(Protocol):
    """A reader the chain can try first; `available` is False when it must not be called (not configured)."""

    name: str

    @property
    def available(self) -> bool: ...

    def classify(self, image: bytes) -> RxResult: ...


class NovaNotConfigured(RuntimeError):
    """Raised by NovaRxReader until the Bedrock integration exists."""


# ---------------------------------------------------------------- calibration

@dataclass(frozen=True)
class Calibration:
    """Monotone map from the reader's raw confidence to P(label correct), fitted on the validation split."""

    x: tuple[float, ...]
    y: tuple[float, ...]
    threshold: float          # calibrated confidence below which the classifier abstains
    meta: dict = field(default_factory=dict)

    def __call__(self, raw: float) -> float:
        import numpy as np

        if not self.x:
            return float(raw)
        if raw <= 0.0:          # nothing the rules need was read: no confidence, whatever the fitted map says
            return 0.0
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


def decide(fields: dict, raw_confidence: float, calibration: Calibration,
           reference_date=None) -> tuple[str, list[str], float, bool, str]:
    """(label, reasons, calibrated confidence, abstained, rules label) for fields read with this confidence."""
    rules_label, reasons = classify_rules(fields) if reference_date is None else classify_rules(fields, reference_date)
    confidence = calibration(raw_confidence)
    if confidence < calibration.threshold or confidence <= 0.0:
        return ("needs_clarification", [LOW_CONFIDENCE, f"the reader suggested {rules_label}: {'; '.join(reasons)}"],
                confidence, True, rules_label)
    return rules_label, reasons, confidence, False, rules_label


# What a pharmacist should check for each re-read field (reader.Reading.rereads), in plain words.
REVIEW_TEXT = {
    "dose": "The tablet count was read a second time because the first read did not fit the quantity dispensed. "
            "Check the number of tablets per dose.",
    "strength": "The strength was read a second time against the drug's usual strengths. Check the strength "
                "written on the prescription.",
}


def review_outcome(confidence: float, threshold: float, rereads, first_date: str | None = None,
                   date: str | None = None) -> list[str]:
    """Why a pharmacist must confirm this result (empty when nothing calls for it), in plain words.

    A review is needed when the calibrated confidence is under the abstain threshold, when the date row's re-read
    disagreed with its first read ("date" in rereads), or when another field the rules depend on (the tablet count,
    the strength) came from a re-read. On validation this sends every wrong rules label to review, at the cost of
    some right ones (docs/rx/reader.md, "Pharmacist review").
    """
    reasons = []
    if confidence < threshold:
        reasons.append(f"The reader was not sure enough of what it read (confidence {round(confidence * 100)}%). "
                       "Check every field against the prescription.")
    if "date" in rereads:
        first = f' (first read as "{first_date}")' if first_date else ""
        reasons.append(f"The date was read two different ways{first}; the result uses {date or 'the second read'}. "
                       "Check the date written on the prescription.")
    reasons += [REVIEW_TEXT[f] for f in ("dose", "strength") if f in rereads]
    return reasons


FIELD_WORDS = {"drug_name": "drug", "strength": "strength", "dose": "dose", "route": "route",
               "frequency": "how often", "quantity": "quantity", "refills": "refills", "date": "date",
               "allergies": "allergies", "prescriber": "prescriber"}


def field_status(fields: dict, field_confidence: dict, rereads=(), path: str = "fixed") -> dict:
    """field -> {"status", "confidence"} for STATUS_FIELDS: "unreadable" when no value was read or the value holds
    the reader's scribble mark "~", "unsure" when the row's confidence is under READ_MIN[path] or the value came
    from a re-read, else "read"."""
    out = {}
    floor = READ_MIN.get(path, READ_MIN["fixed"])
    for f in STATUS_FIELDS:
        conf = float(field_confidence.get(f, 0.0) or 0.0)
        if fields.get(f) is None or "~" in str(fields.get(f)):
            status = "unreadable"
        elif conf < floor or f in rereads:
            status = "unsure"
        else:
            status = "read"
        out[f] = {"status": status, "confidence": round(conf, 4)}
    return out


def status_review(fields: dict, status: dict, reference_date=None) -> list[str]:
    """Review reasons from the field statuses and the date: fields the rules use that were not read clearly, and
    a date after the reference date (plain words)."""
    from app.data.prescriptions.spec import REFERENCE_DATE
    from app.ml.rx.rules import is_future

    reasons = []
    ref = reference_date or REFERENCE_DATE
    if is_future(fields, ref):
        reasons.append(f"The prescription is dated in the future ({fields.get('date')}, after {ref.isoformat()}). "
                       "Check the date on the paper and with the prescriber.")
    unreadable = [FIELD_WORDS[f] for f in DECISION_FIELDS if status.get(f, {}).get("status") == "unreadable"]
    unsure = [FIELD_WORDS[f] for f in DECISION_FIELDS if status.get(f, {}).get("status") == "unsure"]
    if unreadable:
        reasons.append(f"Could not read: {', '.join(unreadable)}. Check the paper.")
    if unsure:
        reasons.append(f"Not sure of: {', '.join(unsure)}. Check against the paper.")
    return reasons


# ---------------------------------------------------------------- providers

@lru_cache(maxsize=1)
def layout_calibration() -> Calibration | None:
    return Calibration.load(LAYOUT_CALIBRATION_PATH) if LAYOUT_CALIBRATION_PATH.exists() else None


class LocalRxClassifier:
    """Trained sliding-window reader + rules. Loads its weights and calibration once, on first use."""

    name = "local"
    available = True

    def __init__(self, model=None, calibration: Calibration | None = None, layout_model=None,
                 layout_cal: Calibration | None = None):
        self._model, self._calibration = model, calibration
        self._layout_model, self._layout_cal = layout_model, layout_cal

    @property
    def layout_model(self):
        if self._layout_model is None:
            from app.ml.rx.layout import layout_model

            self._layout_model = layout_model()
        return self._layout_model

    def calibration_for(self, path: str) -> Calibration:
        if path == "layout":
            if self._layout_cal is None:
                self._layout_cal = layout_calibration()
            if self._layout_cal is not None:
                return self._layout_cal
        return self.calibration

    def read(self, image):
        """read_routed with this classifier's models and calibrations."""
        return read_routed(image, self.model, self.calibration, self.layout_model)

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
        reading = self.read(image)
        calibration = self.calibration_for(reading.path)
        label, reasons, confidence, abstained, rules_label = decide(reading.fields, reading.confidence, calibration)
        status = field_status(reading.fields, reading.field_confidence, reading.rereads, reading.path)
        review = review_outcome(confidence, calibration.threshold, reading.rereads, reading.first_date,
                                reading.fields.get("date"))
        review += [r for r in status_review(reading.fields, status) if r not in review]
        return RxResult(label=label, confidence=round(confidence, 4), reasons=reasons, fields=reading.fields,
                        provider=self.name, abstained=abstained, rules_label=rules_label,
                        field_confidence={k: round(v, 4) for k, v in reading.field_confidence.items()},
                        needs_review=bool(review), review_reasons=review, rereads=list(reading.rereads),
                        field_status=status, path=reading.path, page_found=reading.page_found)


def read_routed(image, model=None, calibration: Calibration | None = None, layout_model=None):
    """The reading the local classifier uses: fixed rows for our own form, label-found rows otherwise.

    1. page.find_page looks for the paper against a background. When it is found the page is straightened and its
       light flattened (page.dewarp, page.flatten_light); otherwise the image is used as it is.
    2. The fixed-layout reader (reader.read_image) reads it. If it finds the form's header and its calibrated
       confidence reaches the abstain threshold, that reading is the answer: on the generated test split this is
       every image, so the fixed path's results are unchanged.
    3. Otherwise the layout-free reader (layout.read_layout_free) reads the light-flattened page. Its reading is the
       answer when it finds the form's labels; when neither path finds a form the fixed reading is kept (it
       abstains).
    """
    from app.ml.rx.layout import layout_model as default_layout_model
    from app.ml.rx.layout import read_layout_free
    from app.ml.rx.page import dewarp, find_page, flatten_light
    from app.ml.rx.reader import default_model, load_rgb, read_image

    model = model or default_model()
    calibration = calibration or default_calibration()
    rgb = load_rgb(image)
    page = find_page(rgb)
    if page is not None:
        rgb = flatten_light(dewarp(rgb, page))
    fixed = read_image(rgb, model)
    fixed.page_found = page is not None
    if fixed.form_found and calibration(fixed.confidence) >= calibration.threshold:
        return fixed
    lay = layout_model if layout_model is not None else default_layout_model()
    if lay is None:
        return fixed
    reading = read_layout_free(rgb if page is not None else flatten_light(rgb), lay)
    reading.page_found = page is not None
    return reading if reading.form_found or not fixed.form_found else fixed


def aws_credentials_in_env(env=None) -> bool:
    """True when one complete set of AWS credential variables is set (names only; values are never read out)."""
    env = os.environ if env is None else env
    return any(all(env.get(k, "").strip() for k in group) for group in AWS_CREDENTIAL_ENVS)


class NovaRxReader:
    """Amazon Nova (Bedrock) reader stub. Disabled unless RX_NOVA_ENABLED=1, RX_BEDROCK_MODEL_ID is set and AWS
    credentials are in the environment. Even then classify raises NovaNotConfigured until the Bedrock call is
    written, so the chain falls back to the local model. Nothing here calls AWS or imports an AWS SDK."""

    name = "nova"

    def __init__(self, model_id: str | None = None, enabled: bool | None = None, env=None):
        env = os.environ if env is None else env
        self.model_id = model_id if model_id is not None else env.get(NOVA_MODEL_ENV, "").strip()
        self.enabled = enabled if enabled is not None else env.get(NOVA_ENABLED_ENV, "").strip() == "1"
        self.has_credentials = aws_credentials_in_env(env)

    @property
    def available(self) -> bool:
        return bool(self.enabled and self.model_id and self.has_credentials)

    configured = available   # the name the chain used before RxReader

    def classify(self, image: bytes) -> RxResult:
        if not self.available:
            missing = [n for n, ok in ((f"{NOVA_ENABLED_ENV}=1", self.enabled), (NOVA_MODEL_ENV, self.model_id),
                                       ("AWS credentials", self.has_credentials)) if not ok]
            raise NovaNotConfigured(f"Amazon Nova is disabled: missing {', '.join(missing)}")
        raise NovaNotConfigured(f"Amazon Nova ({self.model_id}) is not wired up yet; the Bedrock call lands with "
                                "the AWS stage")


NovaRxClassifier = NovaRxReader   # the earlier name


class CallBudget:
    """At most max_calls primary calls in any window of window_s seconds (per process)."""

    def __init__(self, max_calls: int = NOVA_MAX_CALLS_PER_DAY, window_s: float = 86400.0, clock=None):
        import time
        from collections import deque

        self.max_calls, self.window_s = max_calls, window_s
        self.clock = clock or time.monotonic
        self.calls: deque = deque()

    def take(self) -> bool:
        now = self.clock()
        while self.calls and now - self.calls[0] >= self.window_s:
            self.calls.popleft()
        if len(self.calls) >= self.max_calls:
            return False
        self.calls.append(now)
        return True


def _norm(v) -> str | None:
    return None if v is None else " ".join(str(v).lower().split())


def cross_check(primary: RxResult, local: RxResult, fields=DECISION_FIELDS) -> list[str]:
    """The fields the rules use on which the two readers disagree (None against a value is a disagreement)."""
    return [f for f in fields if _norm(primary.fields.get(f)) != _norm(local.fields.get(f))]


class ChainRxClassifier:
    """The primary reader (Nova) when available, checked against the fallback (local); the fallback alone when the
    primary is unavailable, raises, times out or the call budget is spent.

    When both answer, a disagreement on any field the rules use, or on the label, marks the primary's result for a
    pharmacist's review with the fields named (cross_check). The primary call runs in a worker thread with a
    timeout of timeout_s; a late answer is dropped.
    """

    name = "chain"

    def __init__(self, primary=None, fallback: RxClassifier | None = None, timeout_s: float = NOVA_TIMEOUT_S,
                 budget: CallBudget | None = None):
        self.primary = primary if primary is not None else NovaRxReader()
        self.fallback = fallback if fallback is not None else LocalRxClassifier()
        self.timeout_s = timeout_s
        self.budget = budget if budget is not None else CallBudget()

    def _primary_available(self) -> bool:
        return bool(getattr(self.primary, "available", getattr(self.primary, "configured", True)))

    def _call_primary(self, image: bytes) -> RxResult:
        from concurrent.futures import ThreadPoolExecutor

        pool = ThreadPoolExecutor(max_workers=1)
        try:
            return pool.submit(self.primary.classify, image).result(timeout=self.timeout_s)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def classify(self, image: bytes) -> RxResult:
        if not self._primary_available():
            return self.fallback.classify(image)
        reason = None
        primary = None
        if not self.budget.take():
            reason = f"{self.primary.name} skipped (call budget spent)"
        else:
            try:
                primary = self._call_primary(image)
            except Exception as exc:  # any provider failure falls back; the type is logged, never the image
                reason = f"{self.primary.name} failed ({type(exc).__name__})"
        if reason:
            logger.warning("rx classifier %s", reason)
        local = self.fallback.classify(image)
        if primary is None:
            local.fallback_reason = reason
            return local
        diff = cross_check(primary, local)
        if diff or primary.label != local.label:
            words = ", ".join(FIELD_WORDS.get(f, f) for f in diff) or "the result"
            primary.needs_review = True
            primary.review_reasons = list(primary.review_reasons) + [
                f"The two readers ({self.primary.name} and {local.provider}) disagree on: {words}. Check against "
                "the paper."]
            primary.cross_check = {"fields": diff, "labels": [primary.label, local.label],
                                   "local": {f: local.fields.get(f) for f in diff}}
        return primary


@lru_cache(maxsize=1)
def default_chain() -> ChainRxClassifier:
    return ChainRxClassifier()
