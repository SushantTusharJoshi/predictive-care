"""Deterministic prescription classification from extracted fields (pure Python, no Pillow or OCR).

classify_rules(fields) returns (label, reasons). Every rule that fires adds one reason; the label is the
highest-priority class among them: expired, then unsafe_dose, then needs_clarification, else valid.

The per-drug maximum daily doses are the synthetic generator's plausibility table (app/data/prescriptions/spec.py),
so the rules and the labels share one source. They are illustrative numbers for synthetic data, NOT clinical
guidance; docs/rx/rules.md lists them.
"""
import re
from datetime import date, timedelta

from app.data.prescriptions.spec import PLAUSIBILITY, REFERENCE_DATE, TIMES_PER_DAY, VALID_FOR_DAYS

CLASSES = ("valid", "needs_clarification", "unsafe_dose", "expired")
PRIORITY = ("expired", "unsafe_dose", "needs_clarification")

# Illustrative, not clinical: per drug, its catalogue tablet strengths (mg) and a plausible maximum daily total (mg)
MAX_DAILY_MG: dict[str, int] = {drug: max_daily for drug, (_, max_daily) in PLAUSIBILITY.items()}
TABLET_STRENGTHS_MG: dict[str, list[int]] = {drug: list(s) for drug, (s, _) in PLAUSIBILITY.items()}

# Allergy words that conflict with a drug: its own name, its class, and common short forms. Illustrative only.
ALLERGY_TERMS: dict[str, tuple[str, ...]] = {
    "metformin": ("metformin", "biguanide"),
    "lisinopril": ("lisinopril", "ace inhibitor", "ace-inhibitor", "acei"),
    "atorvastatin": ("atorvastatin", "statin"),
    "amlodipine": ("amlodipine", "calcium channel blocker", "dihydropyridine"),
    "omeprazole": ("omeprazole", "proton pump inhibitor", "ppi"),
    "albuterol": ("albuterol", "salbutamol", "beta agonist"),
    "sertraline": ("sertraline", "ssri"),
    "losartan": ("losartan", "arb", "angiotensin receptor blocker"),
    "furosemide": ("furosemide", "loop diuretic", "sulfonamide"),
    "gabapentin": ("gabapentin", "gabapentinoid"),
}


def parse_mg(strength: str | None) -> int | None:
    """'20 mg' -> 20; None or anything without a number -> None."""
    if not strength:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)\s*mg", str(strength).lower())
    return int(float(m.group(1))) if m else None


def parse_tablets(dose: str | None) -> int | None:
    """'2 tablets' -> 2; None or illegible -> None."""
    if not dose:
        return None
    m = re.match(r"\s*(\d+)\s*tablets?\b", str(dose).lower())
    return int(m.group(1)) if m else None


def allergy_conflict(drug: str | None, allergies: str | None) -> str | None:
    """The allergy term that conflicts with the drug, if any (whole-word match, case-insensitive)."""
    if not drug or not allergies:
        return None
    text = allergies.lower()
    for term in ALLERGY_TERMS.get(drug, (drug,)):
        if re.search(rf"\b{re.escape(term)}s?\b", text):
            return term
    return None


def recorded_allergy_conflict(drug: str | None, recorded) -> tuple[str, str] | None:
    """(recorded substance, conflicting term) for the first of the patient's recorded allergies that conflicts with
    the drug, if any. Same match as allergy_conflict, one recorded substance at a time."""
    for substance in recorded or ():
        term = allergy_conflict(drug, substance)
        if term:
            return substance, term
    return None


def with_recorded_allergies(label: str, reasons: list[str], drug: str | None, recorded) -> tuple[str, list[str]]:
    """The label and reasons once the patient's recorded allergies are checked too: a conflict adds a reason and
    raises a valid label to needs_clarification (a higher-priority label stays)."""
    hit = recorded_allergy_conflict(drug, recorded)
    if not hit:
        return label, reasons
    reason = f"recorded allergy '{hit[0]}' conflicts with {drug} ({hit[1]})"
    if label == "valid":
        return "needs_clarification", [reason]
    return label, [*reasons, reason]


FUTURE_REASON = "dated in the future"


def future_reason(written: date, reference_date: date) -> str:
    return f"{FUTURE_REASON}: written {written.isoformat()}, after {reference_date.isoformat()}"


def is_future(fields: dict, reference_date: date = REFERENCE_DATE) -> bool:
    written = _iso(fields.get("date"))
    return written is not None and written > reference_date


def classify_rules(fields: dict, reference_date: date = REFERENCE_DATE,
                   recorded_allergies=()) -> tuple[str, list[str]]:
    """Classify one prescription from its extracted fields.

    fields: the dict extract_fields returns (drug_name, strength, dose, frequency, date, allergies, ...); a value
    that could not be read is None. recorded_allergies: the substances on the patient's record, checked against
    the drug as well as the allergy line read from the image. Returns (label, reasons): label is one of CLASSES,
    reasons lists every rule that fired in plain words (["all checks passed"] for valid). A date after
    reference_date is never valid: it is needs_clarification with the reason "dated in the future", and the
    classifier sends it to a pharmacist's review.
    """
    fired: dict[str, list[str]] = {c: [] for c in PRIORITY}
    drug = fields.get("drug_name")

    written = _iso(fields.get("date"))
    if written is None:
        fired["needs_clarification"].append("date missing or unreadable")
    elif written > reference_date:
        fired["needs_clarification"].append(future_reason(written, reference_date))
    elif reference_date - written > timedelta(days=VALID_FOR_DAYS):
        fired["expired"].append(f"written {written.isoformat()}, more than {VALID_FOR_DAYS} days before "
                                f"{reference_date.isoformat()}")

    if drug not in MAX_DAILY_MG:
        fired["needs_clarification"].append("drug not recognised in the medication catalogue")
    strength = parse_mg(fields.get("strength"))
    if strength is None:
        fired["needs_clarification"].append("strength missing")
    tablets = parse_tablets(fields.get("dose"))
    if tablets is None:
        fired["needs_clarification"].append("dose illegible or missing")
    times = TIMES_PER_DAY.get(fields.get("frequency") or "")
    if times is None:
        fired["needs_clarification"].append("frequency missing or not a daily schedule")

    if drug in MAX_DAILY_MG and None not in (strength, tablets, times):
        daily = strength * tablets * times
        if daily > MAX_DAILY_MG[drug]:
            fired["unsafe_dose"].append(f"{daily} mg/day is above the illustrative maximum of "
                                        f"{MAX_DAILY_MG[drug]} mg/day for {drug}")

    term = allergy_conflict(drug, fields.get("allergies"))
    if term:
        fired["needs_clarification"].append(f"allergy note '{fields.get('allergies')}' conflicts with {drug} "
                                            f"({term})")

    hit = recorded_allergy_conflict(drug, recorded_allergies)
    if hit:
        fired["needs_clarification"].append(f"recorded allergy '{hit[0]}' conflicts with {drug} ({hit[1]})")

    for label in PRIORITY:
        if fired[label]:
            return label, [r for c in PRIORITY for r in fired[c]]
    return "valid", ["all checks passed"]


def _iso(value) -> date | None:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None
