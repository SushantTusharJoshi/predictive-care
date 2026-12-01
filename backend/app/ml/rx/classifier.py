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
LAYOUT_CALIBRATION_PATH = Path(__file__).with_name("reader_layout_calibration.json")        # the fonts network
BASE_LAYOUT_CALIBRATION_PATH = Path(__file__).with_name("reader_layout_base_calibration.json")  # main's, unchanged
LAYOUT_FLOORS_PATH = Path(__file__).with_name("reader_layout_floors.json")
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
# "fixed": the lowest floor (of 0.3 to 0.9) at which 99% of the fields marked read are right on our form's
# validation split (99.6% at 0.3). The layout path uses per-network, per-field floors fitted on validation
# (reader_layout_floors.json, evaluate_layouts --fit-floors; the classifier refuses to read the layout path without
# them); "layout" 0.9 is main's single layout floor, the lowest any floor may be on the base network's sheets.
# Below the floor the field is "unsure".
READ_MIN = {"fixed": 0.3, "layout": 0.9}

# Plausibility checks a value must pass to count as "read" (domain rules, not fitted): an allergy note is
# NKDA / NKA / none or a known drug, drug class or allergen; a strength is one of the drug's catalogue strengths;
# a tablet count is 1 to MAX_TABLETS; the quantity is tablets x times a day x a common days supply (DAYS_SUPPLY:
# the catalogue's 30, 60, 90 and the 7, 10, 14 day courses written on other clinics' forms), exactly, as the spec
# computes it; refills are 0 to MAX_REFILLS (a year of monthly refills); the drug, frequency, route and prescriber
# are catalogue values and the date a real calendar date.
ALLERGY_WORDS = ("NKDA", "NKA", "no known allergies", "no known drug allergies", "none", "sulfa", "sulfonamides",
                 "aspirin", "ibuprofen", "NSAIDs", "amoxicillin", "cephalosporins", "morphine", "iodine", "eggs",
                 "peanuts", "ACE inhibitors", "statins", "SSRIs", "ARBs", "gabapentinoids")
DAYS_SUPPLY = (7, 10, 14, 30, 60, 90)
MAX_TABLETS = 12
MAX_REFILLS = 11
# A valid answer on the layout path needs a date marked "read" (date_gate); otherwise it abstains with this reason
DATE_NOT_READ = "the date was not read clearly enough to call the prescription valid"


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


class ArtifactError(RuntimeError):
    """A calibration or floors file is missing, incomplete or was fitted for another model file: the classifier
    refuses to answer rather than use numbers that do not belong to the network that reads."""


def file_sha256(path: Path) -> str:
    import hashlib

    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def check_fitted_for(recorded: str | None, model_path: Path, what: str) -> None:
    """Raise ArtifactError unless `recorded` is the sha256 of model_path."""
    if not recorded:
        raise ArtifactError(f"{what} does not record the sha256 of the model it was fitted for")
    if recorded != file_sha256(model_path):
        raise ArtifactError(f"{what} was fitted for another model file than {Path(model_path).name}")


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
    from app.ml.rx.reader import MODEL_PATH

    cal = Calibration.load(CALIBRATION_PATH)
    check_fitted_for(cal.meta.get("model_sha256"), MODEL_PATH, CALIBRATION_PATH.name)
    return cal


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


@lru_cache(maxsize=1)
def allergy_vocabulary() -> frozenset:
    """Normalised allergy notes that may count as read: the generator's notes, every drug and drug-class word the
    rules know, and ALLERGY_WORDS."""
    from app.data.prescriptions.spec import ALLERGY_CONFLICTS, PLAUSIBILITY, SAFE_ALLERGIES
    from app.ml.rx.rules import ALLERGY_TERMS

    words = {*ALLERGY_CONFLICTS.values(), *SAFE_ALLERGIES, *PLAUSIBILITY, *ALLERGY_WORDS}
    words |= {t for terms in ALLERGY_TERMS.values() for t in terms} | {f"{t}s" for terms in ALLERGY_TERMS.values()
                                                                        for t in terms}
    return frozenset(" ".join(w.lower().split()) for w in words)


def plausible(f: str, fields: dict, rereads=()) -> bool:
    """Whether a field's value passes its plausibility check (the comment above ALLERGY_WORDS); fields without a
    check pass."""
    import re
    from datetime import date

    from app.data.prescriptions.spec import PLAUSIBILITY, PRESCRIBERS, TIMES_PER_DAY
    from app.ml.rx.rules import parse_mg, parse_tablets

    v = fields.get(f)
    if f == "allergies":
        parts = [" ".join(p.lower().split()) for p in re.split(r"[,;/]| and ", str(v))]
        return all(p in allergy_vocabulary() for p in parts if p) and any(parts)
    if f == "strength":
        drug = fields.get("drug_name")
        return drug in PLAUSIBILITY and parse_mg(v) in PLAUSIBILITY[drug][0]
    if f == "dose":
        tablets = parse_tablets(v)
        return tablets is not None and 1 <= tablets <= MAX_TABLETS
    if f == "quantity":
        tablets, times = parse_tablets(fields.get("dose")), TIMES_PER_DAY.get(fields.get("frequency") or "")
        if not isinstance(v, int) or not tablets or not times or "dose" in rereads:
            return False
        return v % (tablets * times) == 0 and v // (tablets * times) in DAYS_SUPPLY
    if f == "refills":
        return isinstance(v, int) and 0 <= v <= MAX_REFILLS
    if f == "drug_name":
        return v in PLAUSIBILITY
    if f == "frequency":
        return v in TIMES_PER_DAY
    if f == "route":
        return v == "oral"
    if f == "prescriber":
        return v in {name for name, _ in PRESCRIBERS}
    if f == "date":
        try:
            date.fromisoformat(str(v))
        except ValueError:
            return False
    return True


# network ("base", "fonts") -> field -> (floor alone, floor when the other network read the same value); loaded from
# LAYOUT_FLOORS_PATH on first use (evaluate_layouts replaces it with floors it is fitting)
LAYOUT_FLOORS: dict = {}
LAYOUT_NETWORKS = ("base", "fonts")


def load_layout_floors(path: Path = LAYOUT_FLOORS_PATH, model_paths: dict | None = None) -> dict:
    """The floors in `path`, checked: present, every field for both networks, and fitted for these model files
    (network -> path; the committed reader_layout_base.npz and reader_layout.npz by default). Raises ArtifactError
    otherwise."""
    from app.ml.rx.layout import BASE_MODEL_PATH, MODEL_PATH

    model_paths = model_paths or {"base": BASE_MODEL_PATH, "fonts": MODEL_PATH}
    if not Path(path).exists():
        raise ArtifactError(f"{Path(path).name} is missing: the layout path has no field-status floors")
    data = json.loads(Path(path).read_text())
    floors = data.get("floors", {})
    for m in LAYOUT_NETWORKS:
        missing = [f for f in STATUS_FIELDS if f not in floors.get(m, {})]
        if missing:
            raise ArtifactError(f"{Path(path).name} has no {m} floors for {', '.join(missing)}")
        check_fitted_for(data.get("model_sha256", {}).get(m), model_paths[m], f"{Path(path).name} ({m})")
    return {m: {f: tuple(floors[m][f]) for f in STATUS_FIELDS} for m in LAYOUT_NETWORKS}


def layout_floors() -> dict:
    if not LAYOUT_FLOORS:
        LAYOUT_FLOORS.update(load_layout_floors())
    return LAYOUT_FLOORS


def _floors(path: str, layout_model: str | None, f: str) -> tuple[float, float]:
    if path == "layout":
        floors = layout_floors()
        if layout_model not in floors or f not in floors[layout_model]:
            raise ArtifactError(f"no layout floors for network {layout_model!r}, field {f}")
        return floors[layout_model][f]
    floor = READ_MIN.get(path, READ_MIN["fixed"])
    return floor, floor


def field_status(fields: dict, field_confidence: dict, rereads=(), path: str = "fixed",
                 layout_model: str | None = None, second: dict | None = None) -> dict:
    """field -> {"status", "confidence"} for STATUS_FIELDS: "unreadable" when no value was read or the value holds
    the reader's scribble mark "~"; "read" when the value passes its plausibility check (plausible), did not come
    from a re-read, and its row's confidence reaches the floor for this path and network (alone), or the lower
    floor for a value the other layout network read the same way (`second`, agreed); else "unsure"."""
    out = {}
    for f in STATUS_FIELDS:
        conf = float(field_confidence.get(f, 0.0) or 0.0)
        alone, agreed = _floors(path, layout_model, f)
        v = fields.get(f)
        if v is None or "~" in str(v):
            status = "unreadable"
        elif f in rereads or not plausible(f, fields, rereads):
            status = "unsure"
        elif conf >= alone or (second is not None and conf >= agreed and _norm(second.get(f)) == _norm(v)):
            status = "read"
        else:
            status = "unsure"
        out[f] = {"status": status, "confidence": round(conf, 4)}
    return out


def date_gate(label: str, reasons: list[str], abstained: bool, status: dict, path: str):
    """On the layout path a `valid` answer needs the date marked read: otherwise the result abstains
    (needs_clarification, DATE_NOT_READ). The fixed path keeps its validated date re-read (docs/rx/reader.md)."""
    if path == "layout" and label == "valid" and status.get("date", {}).get("status") != "read":
        return "needs_clarification", [DATE_NOT_READ, f"the reader suggested valid: {'; '.join(reasons)}"], True
    return label, reasons, abstained


def answer(fields: dict, raw_confidence: float, field_confidence: dict, rereads, path: str,
           calibration: Calibration, reference_date=None, layout_model: str | None = None,
           second: dict | None = None):
    """(label, reasons, calibrated confidence, abstained, rules label, field status): decide, field_status and
    date_gate, as the classifier, evaluate_layouts and external use them (evaluate_trained, our own form only, calls
    decide: the gate never applies on the fixed path and field status does not change labels)."""
    label, reasons, confidence, abstained, rules_label = decide(fields, raw_confidence, calibration, reference_date)
    status = field_status(fields, field_confidence, rereads, path, layout_model, second)
    label, reasons, abstained = date_gate(label, reasons, abstained, status, path)
    return label, reasons, confidence, abstained, rules_label, status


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

def _checked_calibration(path: Path, model_path: Path) -> Calibration:
    if not path.exists():
        raise ArtifactError(f"{path.name} is missing")
    cal = Calibration.load(path)
    check_fitted_for(cal.meta.get("model_sha256"), model_path, path.name)
    return cal


@lru_cache(maxsize=1)
def layout_calibration() -> Calibration:
    """The fonts network's calibration; raises ArtifactError when it is missing or fitted for another model file."""
    from app.ml.rx.layout import MODEL_PATH

    return _checked_calibration(LAYOUT_CALIBRATION_PATH, MODEL_PATH)


@lru_cache(maxsize=1)
def base_layout_calibration() -> Calibration:
    """Main's calibration for the base network, checked the same way."""
    from app.ml.rx.layout import BASE_MODEL_PATH

    return _checked_calibration(BASE_LAYOUT_CALIBRATION_PATH, BASE_MODEL_PATH)


class LocalRxClassifier:
    """Trained sliding-window reader + rules. Loads its weights and calibration once, on first use."""

    name = "local"
    available = True

    def __init__(self, model=None, calibration: Calibration | None = None, layout_model=None,
                 layout_cal: Calibration | None = None, base_model=None, base_cal: Calibration | None = None):
        self._model, self._calibration = model, calibration
        self._layout_model, self._layout_cal = layout_model, layout_cal
        self._base_model, self._base_cal = base_model, base_cal

    @property
    def layout_model(self):
        if self._layout_model is None:
            from app.ml.rx.layout import layout_model

            self._layout_model = layout_model()
        return self._layout_model

    @property
    def base_model(self):
        if self._base_model is None:
            from app.ml.rx.layout import base_layout_model

            self._base_model = base_layout_model()
        return self._base_model

    def calibration_for(self, path: str, layout_model: str | None = None) -> Calibration:
        """The calibration for a reading: the base or fonts network's on the layout path (ArtifactError when it is
        missing or fitted for another model, never a fallback to another network's), our form's otherwise."""
        if path == "layout" and layout_model == "base":
            if self._base_cal is None:
                self._base_cal = base_layout_calibration()
            return self._base_cal
        if path == "layout":
            if self._layout_cal is None:
                self._layout_cal = layout_calibration()
            return self._layout_cal
        return self.calibration

    def read(self, image):
        """read_routed with this classifier's models and calibrations."""
        return read_routed(image, self.model, self.calibration, self.layout_model, self.base_model,
                           self.calibration_for("layout", "base"))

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
        calibration = self.calibration_for(reading.path, reading.layout_model)
        label, reasons, confidence, abstained, rules_label, status = answer(
            reading.fields, reading.confidence, reading.field_confidence, reading.rereads, reading.path, calibration,
            layout_model=reading.layout_model, second=reading.second_fields)
        review = review_outcome(confidence, calibration.threshold, reading.rereads, reading.first_date,
                                reading.fields.get("date"))
        review += [r for r in status_review(reading.fields, status) if r not in review]
        return RxResult(label=label, confidence=round(confidence, 4), reasons=reasons, fields=reading.fields,
                        provider=self.name, abstained=abstained, rules_label=rules_label,
                        field_confidence={k: round(v, 4) for k, v in reading.field_confidence.items()},
                        needs_review=bool(review), review_reasons=review, rereads=list(reading.rereads),
                        field_status=status, path=reading.path, page_found=reading.page_found)


def read_routed(image, model=None, calibration: Calibration | None = None, layout_model=None, base_model=None,
                base_calibration: Calibration | None = None):
    """The reading the local classifier uses: fixed rows for our own form, label-found rows otherwise.

    1. page.find_page looks for the paper against a background. When it is found the page is straightened and its
       light flattened (page.dewarp, page.flatten_light); otherwise the image is used as it is.
    2. The fixed-layout reader (reader.read_image) reads it. If it finds the form's header and its calibrated
       confidence reaches the abstain threshold, that reading is the answer: on the generated test split this is
       every image, so the fixed path's results are unchanged.
    3. Otherwise the layout-free reader (layout.read_layout_free) reads the light-flattened page with both layout
       networks: main's layouts-only network (reader_layout_base.npz) and the one trained with handwriting fonts
       (reader_layout.npz). The base network's reading is used when it finds the form and its own calibration
       (reader_layout_base_calibration.json, main's) reaches its abstain threshold, i.e. on the sheets main
       answered; otherwise the fonts network's. Each reading carries the other network's fields (second_fields),
       which field_status uses. Its reading is the answer when it finds the form's labels; when neither path
       finds a form the fixed reading is kept (it abstains).
    """
    from app.ml.rx.layout import base_layout_model, prepare_page, read_layout_free
    from app.ml.rx.layout import layout_model as default_layout_model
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
    base = base_model if base_model is not None else base_layout_model()
    if base is None:
        raise ArtifactError("reader_layout_base.npz is missing: the layout path needs both networks")
    base_cal = base_calibration or base_layout_calibration()
    src = rgb if page is not None else flatten_light(rgb)
    prepared = prepare_page(src)
    reading = read_layout_free(src, lay, prepared)
    reading.layout_model = "fonts"
    first = read_layout_free(src, base, prepared)
    first.layout_model = "base"
    if use_base(first, base_cal):
        reading, first = first, reading
    reading.second_fields = dict(first.fields)
    reading.page_found = page is not None
    return reading if reading.form_found or not fixed.form_found else fixed


def use_base(base_reading, base_calibration: Calibration) -> bool:
    """The routing rule: the base network's reading is used when it finds the form and main's calibration reaches
    main's abstain threshold on it (the sheets main answered)."""
    return bool(base_reading.form_found and base_calibration(base_reading.confidence) >= base_calibration.threshold)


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
