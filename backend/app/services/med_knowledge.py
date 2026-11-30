"""Clinical reference tables for the claim reliability model, in one place for clinical review.

What a medicine treats, what an ER visit is about, and how the two meet in a patient's own conditions. Every row
names its source. Sources are standard drug references:
  FDA   the US prescribing information (label) for the ingredient, "Indications and Usage"
  BNF   British National Formulary, the drug monograph's "Indications"
  ACC   ACC/AHA chest pain guideline (2021) and hypertension guideline (2017) for risk-factor links
  GINA  Global Initiative for Asthma; GOLD  Global Initiative for Chronic Obstructive Lung Disease
  ADA   American Diabetes Association Standards of Care
A reviewer changes a row here and nowhere else. Card: docs/cards/claim-reliability.md.
"""
from __future__ import annotations

import re

# ---------- medicines ----------

# ingredient -> (class, conditions it treats, source). Covers every medicine in the synthetic catalogue
# (MED_NAMES in app/data/ingest_synthea.py; tests/test_claim_reliability.py checks that).
INDICATIONS = {
    "metformin": ("biguanide", {"diabetes_type2"}, "FDA label; BNF"),
    "lisinopril": ("ACE inhibitor", {"hypertension", "heart_failure", "coronary_artery_disease"},
                   "FDA label (hypertension, heart failure, acute MI)"),
    "losartan": ("angiotensin receptor blocker", {"hypertension", "ckd"},
                 "FDA label (hypertension, diabetic nephropathy)"),
    "amlodipine": ("calcium channel blocker", {"hypertension", "coronary_artery_disease"},
                   "FDA label (hypertension, chronic stable angina and CAD)"),
    "atorvastatin": ("statin", {"hyperlipidemia", "coronary_artery_disease"},
                     "FDA label (hyperlipidemia, cardiovascular risk reduction)"),
    "furosemide": ("loop diuretic", {"heart_failure", "ckd", "hypertension"},
                   "FDA label (edema of heart failure and renal disease, hypertension)"),
    "albuterol": ("short-acting beta agonist", {"asthma", "copd"}, "FDA label (bronchospasm); GINA; GOLD"),
    "sertraline": ("SSRI antidepressant", {"depression", "anxiety"}, "FDA label (MDD, panic, GAD per BNF)"),
    "omeprazole": ("proton pump inhibitor", {"gerd"}, "FDA label (GERD, ulcers)"),
    "gabapentin": ("gabapentinoid", {"neuropathic_pain", "epilepsy"},
                   "FDA label (postherpetic neuralgia, partial seizures)"),
}

# class (as in INDICATIONS) -> other names FDA labels use for it in their drug interactions text, for the label
# interaction check (app/services/fda_labels.py). Text matching only, not a clinical grouping: a name is listed only
# after it was seen in a real openFDA label's drug_interactions field (set_id beside it, checked 2026-11-30).
# The class name itself is always searched too (calcium channel blocker: seen in 7e41818c metformin).
LABEL_CLASS_TERMS = {
    # plural only: the singular is also an adjective ("reduced diuretic effects", ca012edc losartan)
    "loop diuretic": ("diuretics",),   # a33d860a lisinopril "7.1 Diuretics", 7e41818c metformin, 230d66fc albuterol
    "ACE inhibitor": ("angiotensin-converting enzyme inhibitor",),   # 3ba730ab furosemide
    "angiotensin receptor blocker": ("angiotensin II receptor blocker",    # 3ba730ab furosemide
                                     "angiotensin II receptor antagonist"),  # ca012edc losartan
    "short-acting beta agonist": ("beta-agonist",      # 230d66fc albuterol
                                  "sympathomimetic"),  # 7e41818c metformin, 230d66fc albuterol
    "SSRI antidepressant": ("SSRI",),                  # a7854be8 sertraline
    "proton pump inhibitor": ("PPI",),                 # e235ef89 omeprazole
    "gabapentinoid": ("antiepileptic drug",),          # 3f1535d9 gabapentin
}

# brand -> ingredient (FDA Orange Book names for the catalogue ingredients)
BRANDS = {
    "glucophage": "metformin", "zestril": "lisinopril", "prinivil": "lisinopril", "cozaar": "losartan",
    "norvasc": "amlodipine", "lipitor": "atorvastatin", "lasix": "furosemide", "proair": "albuterol",
    "ventolin": "albuterol", "proventil": "albuterol", "salbutamol": "albuterol", "zoloft": "sertraline",
    "prilosec": "omeprazole", "neurontin": "gabapentin",
}

# salt, form and release words that do not change the ingredient
_NOISE = {"hydrochloride", "hcl", "potassium", "sodium", "calcium", "besylate", "maleate", "succinate",
          "tartrate", "sulfate", "magnesium", "oral", "tablet", "tablets", "tab", "capsule", "capsules", "cap",
          "inhaler", "inhalation", "aerosol", "solution", "suspension", "er", "xr", "sr", "dr", "extended",
          "release", "delayed", "metered", "dose", "hfa", "film", "coated", "generic", "brand"}
_STRENGTH = re.compile(r"\d+(\.\d+)?\s*(mg|mcg|g|ml|units?|%)?(/\s*\d+(\.\d+)?\s*(mg|mcg|g|ml|actuat\w*)?)?", re.I)


def normalize_med(name: str | None) -> str:
    """One key per ingredient: lower case, no strength, salt, form or brand. "Glucophage 500 MG Oral Tablet",
    "metformin hydrochloride" and "Metformin" all read "metformin". Unknown names keep their cleaned words."""
    text = _STRENGTH.sub(" ", (name or "").lower())
    words = [w for w in re.split(r"[^a-z]+", text) if w and w not in _NOISE]
    for w in words:
        if w in INDICATIONS:
            return w
        if w in BRANDS:
            return BRANDS[w]
    return " ".join(words)


def treats(med_key: str) -> set[str]:
    return set(INDICATIONS.get(med_key, ("", set(), ""))[1])


# ---------- conditions ----------

# canonical condition -> (words in a diagnosis that mean it, plain words for clinicians)
CONDITIONS = {
    "hypertension": (("hypertension", "high blood pressure", "hypertensive"), "high blood pressure"),
    "diabetes_type2": (("diabetes", "diabetic"), "type 2 diabetes"),
    "heart_failure": (("heart failure", "heart_failure", "cardiac failure", "chf"), "heart failure"),
    "coronary_artery_disease": (("coronary", "ischemic heart", "ischaemic heart", "angina", "myocardial infarction"),
                                "coronary artery disease"),
    "atrial_fibrillation": (("atrial fibrillation", "atrial_fibrillation", "afib"), "atrial fibrillation"),
    "hyperlipidemia": (("hyperlipid", "hypercholesterol", "dyslipid"), "high cholesterol"),
    "ckd": (("ckd", "chronic kidney", "renal disease", "nephropathy"), "chronic kidney disease"),
    "asthma": (("asthma",), "asthma"),
    "copd": (("copd", "chronic obstructive", "emphysema", "chronic bronchitis"), "COPD"),
    "depression": (("depress",), "depression"),
    "anxiety": (("anxiety", "panic"), "anxiety"),
    "gerd": (("gerd", "reflux", "gastroesophageal"), "acid reflux"),
    "neuropathic_pain": (("neuropath", "neuralgia"), "nerve pain"),
    "epilepsy": (("epilep", "seizure disorder"), "epilepsy"),
    "osteoarthritis": (("osteoarthritis",), "osteoarthritis"),
}


def normalize_condition(text: str | None) -> str | None:
    t = (text or "").lower().replace("_", " ")
    for key, (words, _) in CONDITIONS.items():
        if any(w.replace("_", " ") in t for w in words):
            return key
    return None


def condition_words(key: str) -> str:
    return CONDITIONS.get(key, ((), key.replace("_", " ")))[1]


# ---------- ER visit reasons ----------

# reason -> (words in a complaint or diagnosis, plain words, conditions it is an emergency of (direct),
# conditions it is a risk-factor or comorbidity link to (partial), source). A reason with no conditions, or one
# not listed (injury, infection, vaccination, check-ups), never counts against a claim.
ER_REASONS = {
    "chest_pain": (("chest pain", "chest_pain", "angina"), "chest pain",
                   {"coronary_artery_disease", "heart_failure", "atrial_fibrillation"},
                   {"hypertension", "diabetes_type2", "hyperlipidemia", "ckd", "gerd"},
                   "ACC/AHA chest pain guideline 2021: CAD, HF, arrhythmia causes; HTN, diabetes, lipids, CKD risk"),
    "shortness_of_breath": (("shortness of breath", "shortness_of_breath", "dyspnea", "dyspnoea", "wheez",
                             "asthma exacerbation", "copd exacerbation"), "shortness of breath",
                            {"asthma", "copd", "heart_failure"}, {"atrial_fibrillation", "ckd", "hypertension"},
                            "GINA; GOLD; ACC/AHA heart failure guideline 2022"),
    "hyperglycemia": (("hyperglyc", "high blood sugar", "dka", "ketoacidosis"), "very high blood sugar",
                      {"diabetes_type2"}, set(), "ADA Standards of Care: hyperglycemic crises"),
    "hypertensive_crisis": (("hypertensive", "high blood pressure", "hypertension"), "very high blood pressure",
                            {"hypertension"}, {"ckd"}, "ACC/AHA hypertension guideline 2017"),
    "palpitations": (("palpitation", "atrial fibrillation", "irregular heartbeat"), "palpitations",
                     {"atrial_fibrillation"}, {"hypertension", "heart_failure"}, "ACC/AHA AF guideline 2023"),
    "fluid_overload": (("edema", "oedema", "swelling", "fluid overload"), "swelling from fluid",
                       {"heart_failure", "ckd"}, set(), "ACC/AHA heart failure guideline 2022"),
    "seizure": (("seizure", "convulsion"), "a seizure", {"epilepsy"}, set(), "NICE epilepsy guideline NG217"),
    "panic_or_depression": (("panic attack", "suicidal", "depressive episode"), "a mental health crisis",
                            {"depression", "anxiety"}, set(), "APA practice guideline"),
}


def er_reason(text: str | None) -> str | None:
    """The reason key of a complaint or diagnosis text, or None (unrelated: injury, infection, check-up)."""
    t = (text or "").lower().replace("_", " ")
    for key, (words, *_rest) in ER_REASONS.items():
        if any(w.replace("_", " ") in t for w in words):
            return key
    return None


def reason_words(key: str) -> str:
    return ER_REASONS[key][1]


def relation(reason_key: str | None, condition: str) -> str | None:
    """"direct", "partial" or None: how an ER reason relates to one of the patient's conditions."""
    if reason_key not in ER_REASONS:
        return None
    _, _, direct, partial, _ = ER_REASONS[reason_key]
    if condition in direct:
        return "direct"
    if condition in partial:
        return "partial"
    return None
