"""Ground-truth labels for the synthetic prescription images (pure Python, no Pillow).

The catalogue values are read from app/data/ingest_synthea.py with ast, so the images use the same drug names,
dosages, frequencies, route and patient pseudonyms as the app's synthetic data, without importing the database
layer. Only the per-drug plausibility table below is new: it decides which catalogue dosages are real tablet
strengths and what daily total counts as "above a plausible maximum". It is a labelling rule for synthetic data,
not clinical guidance.
"""
import ast
import random
from datetime import date, timedelta
from pathlib import Path

CATALOGUE_FILE = Path(__file__).resolve().parents[1] / "ingest_synthea.py"

DEFAULT_SEED = 20261128
DEFAULT_COUNT = 60
# Fixed "today" for the expiry rule, so the labels never depend on the day the generator runs
REFERENCE_DATE = date(2026, 11, 1)
VALID_FOR_DAYS = 365

CLASSES = ("valid", "needs_clarification", "unsafe_dose", "expired")
PROBLEM_CLASS = {
    "illegible_dose": "needs_clarification",
    "missing_strength": "needs_clarification",
    "allergy_conflict": "needs_clarification",
    "dose_above_max": "unsafe_dose",
    "expired_date": "expired",
}
# How many images of each problem type; the rest are valid
PROBLEM_PLAN = {"illegible_dose": 3, "missing_strength": 3, "allergy_conflict": 2, "dose_above_max": 3,
                "expired_date": 3}

# Per drug: tablet strengths in mg and a plausible maximum daily total in mg (approximate adult labelling maxima)
PLAUSIBILITY = {
    "metformin": ([500, 1000], 2550),
    "lisinopril": ([5, 10, 20], 80),
    "atorvastatin": ([10, 20, 40], 80),
    "amlodipine": ([5, 10], 10),
    "omeprazole": ([10, 20, 40], 40),
    "albuterol": ([2, 4], 32),
    "sertraline": ([50, 100], 200),
    "losartan": ([25, 50, 100], 100),
    "furosemide": ([20, 40], 600),
    "gabapentin": ([100, 300], 3600),
}
TIMES_PER_DAY = {"once_daily": 1, "twice_daily": 2}

# Drug class allergies that conflict with a catalogue drug, and harmless ones for the other forms
ALLERGY_CONFLICTS = {
    "lisinopril": "ACE inhibitors (angioedema)",
    "atorvastatin": "statins (myopathy)",
    "sertraline": "SSRIs (serotonin syndrome)",
    "losartan": "ARBs (angioedema)",
    "gabapentin": "gabapentinoids (rash)",
}
SAFE_ALLERGIES = ["NKDA", "NKDA", "penicillin", "latex", "codeine", "shellfish"]

# Fictional prescribers and clinic; IDs use a SYN- prefix that is not an NPI or DEA format
PRESCRIBERS = [
    ("Dr. Avery Placeholder, MD", "SYN-PR-0101"),
    ("Dr. Jordan Testcase, DO", "SYN-PR-0102"),
    ("Dr. Morgan Fictive, MD", "SYN-PR-0103"),
    ("Dr. Riley Mockwell, NP", "SYN-PR-0104"),
    ("Dr. Casey Samplewood, MD", "SYN-PR-0105"),
    ("Dr. Quinn Notreal, PA", "SYN-PR-0106"),
]
CLINIC = ("Example Valley Synthetic Clinic", "100 Sample Street, Testville", "(555) 010-0199")

LABEL_FIELDS = ("drug_name", "strength", "dose", "route", "frequency", "quantity", "refills", "prescriber",
                "date")


def load_catalogue(path: Path = CATALOGUE_FILE) -> dict:
    """Read the synthetic catalogue lists out of ingest_synthea.py without importing it."""
    tree = ast.parse(path.read_text())
    found = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name in ("MED_NAMES", "FIRST_M", "FIRST_F", "LAST"):
                found[name] = ast.literal_eval(node.value)
        # Medication(..., dosage=f"{random.choice([...])}mg", frequency=random.choice([...]), route="oral")
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "Medication":
            for kw in node.keywords:
                if kw.arg == "frequency":
                    found["frequencies"] = ast.literal_eval(kw.value.args[0])
                elif kw.arg == "route":
                    found["route"] = ast.literal_eval(kw.value)
                elif kw.arg == "dosage":
                    call = next(n for n in ast.walk(kw.value) if isinstance(n, ast.Call))
                    found["dosages_mg"] = ast.literal_eval(call.args[0])
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == "supply_days":
            found["supply_days"] = ast.literal_eval(node.value.args[0])
    missing = {"MED_NAMES", "FIRST_M", "FIRST_F", "LAST", "frequencies", "route", "dosages_mg",
               "supply_days"} - found.keys()
    if missing:
        raise ValueError(f"catalogue values not found in {path.name}: {sorted(missing)}")
    return found


def _daily_mg(strength: int, tablets: int, frequency: str) -> int:
    return strength * tablets * TIMES_PER_DAY[frequency]


def _plan(count: int, rng: random.Random) -> list[str | None]:
    problems = [p for p, n in PROBLEM_PLAN.items() for _ in range(n)]
    if count < len(problems):
        raise ValueError(f"count must be at least {len(problems)} to fit every problem type")
    plan: list[str | None] = problems + [None] * (count - len(problems))
    rng.shuffle(plan)
    return plan


def _render_options(rng: random.Random) -> dict:
    return {
        "style": rng.choice(["printed", "handwritten"]),
        "rotation_deg": round(rng.uniform(-3.0, 3.0), 2) if rng.random() < 0.5 else 0.0,
        "blur_radius": round(rng.uniform(0.8, 1.6), 2) if rng.random() < 0.3 else 0.0,
        "noise": round(rng.uniform(6, 16), 1) if rng.random() < 0.3 else 0.0,
        "low_contrast": rng.random() < 0.25,
        "stamp": rng.random() < 0.4,
        "crossed_out": rng.random() < 0.3,
    }


def build_labels(seed: int = DEFAULT_SEED, count: int = DEFAULT_COUNT, catalogue: dict | None = None) -> list[dict]:
    """Return one ground-truth label per image, fully determined by seed and count."""
    cat = catalogue or load_catalogue()
    meds = [m for m in cat["MED_NAMES"] if m in PLAUSIBILITY]
    # weekly is in the catalogue but not plausible for these daily drugs, so the forms use the daily ones only
    frequencies = [f for f in cat["frequencies"] if f in TIMES_PER_DAY]
    names = cat["FIRST_M"] + cat["FIRST_F"]
    rng = random.Random(seed)
    labels = []
    for i, problem in enumerate(_plan(count, rng)):
        drug = rng.choice(sorted(ALLERGY_CONFLICTS)) if problem == "allergy_conflict" else rng.choice(meds)
        strengths, max_daily = PLAUSIBILITY[drug]
        # prefer strengths that are also catalogue dosages, so the images match the app's data
        in_catalogue = [s for s in strengths if s in cat["dosages_mg"]] or strengths
        strength = rng.choice(in_catalogue)
        frequency = rng.choice(frequencies)
        if problem == "dose_above_max":
            # highest strength twice daily keeps the unsafe tablet count small enough to look written on purpose
            strength, frequency = max(strengths), "twice_daily"
            tablets = max_daily // (strength * TIMES_PER_DAY[frequency]) + rng.randint(1, 3)
        else:
            fits = [t for t in (1, 2) if _daily_mg(strength, t, frequency) <= max_daily]
            if not fits:  # e.g. amlodipine 10 mg twice daily: fall back to once daily
                frequency, fits = "once_daily", [1]
            tablets = rng.choice(fits)
        supply = rng.choice(cat["supply_days"])
        days_ago = rng.randint(400, 800) if problem == "expired_date" else rng.randint(0, 60)
        written = REFERENCE_DATE - timedelta(days=days_ago)
        prescriber, prescriber_id = PRESCRIBERS[rng.randrange(len(PRESCRIBERS))]
        allergy = ALLERGY_CONFLICTS[drug] if problem == "allergy_conflict" else rng.choice(SAFE_ALLERGIES)
        patient = f"{rng.choice(names)} {rng.choice(cat['LAST'])}"

        truth = {
            "drug_name": drug,
            "strength": f"{strength} mg",
            "dose": f"{tablets} tablet" + ("s" if tablets > 1 else ""),
            "route": cat["route"],
            "frequency": frequency,
            "quantity": tablets * TIMES_PER_DAY[frequency] * supply,
            "refills": rng.randint(0, 5),
            "prescriber": prescriber,
            "date": written.isoformat(),
        }
        # What a reader can extract from the image: null where the form leaves it blank or illegible
        expected = dict(truth)
        if problem == "illegible_dose":
            expected["dose"] = None
        if problem == "missing_strength":
            expected["strength"] = None

        stem = f"rx_{i + 1:03d}"
        labels.append({
            "id": stem,
            "image": f"images/{stem}.png",
            "class_label": PROBLEM_CLASS.get(problem, "valid"),
            "problem": problem,
            "fields": expected,
            "true_values": truth,
            "patient": patient,
            "patient_id": f"SYN-PT-{rng.randint(10000, 99999)}",
            "allergies": allergy,
            "prescriber_id": prescriber_id,
            "daily_total_mg": _daily_mg(strength, tablets, frequency),
            "max_daily_mg": max_daily,
            "reference_date": REFERENCE_DATE.isoformat(),
            "render": _render_options(rng),
            "seed": seed,
            "synthetic": True,
        })
    return labels
