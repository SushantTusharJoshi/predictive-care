"""UCI dataset 296, "Diabetes 130-US Hospitals for Years 1999-2008" (CC BY 4.0).

Clore, J., Cios, K., DeShazo, J., & Strack, B. (2014). Diabetes 130-US Hospitals for Years
1999-2008 [Dataset]. UCI Machine Learning Repository. https://doi.org/10.24432/C5230J

The archive is treated as untrusted data: it is fetched from one fixed URL, refused if it is
larger than MAX_ARCHIVE_BYTES or its sha256 differs from ARCHIVE_SHA256, only the two expected
CSV members are extracted (by fixed name, never by a path taken from the archive), and the
CSV is read with pandas as strings. Nothing from the archive is ever executed or imported.

One row is one inpatient encounter of a patient with diabetes. The prediction point is
discharge: every feature below is recorded during or before the encounter, and the label is
the dataset's own `readmitted` field (an inpatient readmission after discharge).
"""
from __future__ import annotations

import hashlib
import re
import urllib.request
import zipfile
from pathlib import Path

import pandas as pd

URL = "https://archive.ics.uci.edu/static/public/296/diabetes+130-us+hospitals+for+years+1999-2008.zip"
ARCHIVE_NAME = "diabetes+130-us+hospitals+for+years+1999-2008.zip"
ARCHIVE_SHA256 = "f82ac129da2ddd2299391ff6fbae3a6a58b3edcf59ac9d7bd480c00fe453112a"
ARCHIVE_BYTES = 3_170_254           # size of the file the sha256 was recorded from (2026-11-28)
MAX_ARCHIVE_BYTES = 50 * 1024 * 1024
MAX_MEMBER_BYTES = 100 * 1024 * 1024
DATA_CSV = "diabetic_data.csv"
MEMBERS = (DATA_CSV, "IDS_mapping.csv")

CITATION = ("Clore, J., Cios, K., DeShazo, J., & Strack, B. (2014). Diabetes 130-US Hospitals for Years "
            "1999-2008 [Dataset]. UCI Machine Learning Repository. https://doi.org/10.24432/C5230J")
DATASET_PAGE = "https://archive.ics.uci.edu/dataset/296/diabetes+130-us+hospitals+for+years+1999-2008"
LICENSE = "CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/)"


# ━━━ Fetch ━━━

def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(dest: Path, url: str = URL, max_bytes: int = MAX_ARCHIVE_BYTES) -> Path:
    """Stream the archive to dest/ARCHIVE_NAME; stop and delete it past max_bytes."""
    out = dest / ARCHIVE_NAME
    part = out.with_suffix(".part")
    with urllib.request.urlopen(url, timeout=60) as resp:  # noqa: S310 (fixed https URL)
        declared = resp.headers.get("Content-Length")
        if declared and int(declared) > max_bytes:
            raise ValueError(f"archive declares {declared} bytes, over the {max_bytes} byte limit")
        size = 0
        with open(part, "wb") as f:
            while chunk := resp.read(1 << 20):
                size += len(chunk)
                if size > max_bytes:
                    f.close()
                    part.unlink(missing_ok=True)
                    raise ValueError(f"archive passed the {max_bytes} byte limit; download stopped")
                f.write(chunk)
    part.replace(out)
    return out


def verify(path: Path, expected: str = ARCHIVE_SHA256) -> str:
    got = sha256_of(path)
    if got != expected:
        raise ValueError(f"sha256 mismatch for {path.name}: got {got}, expected {expected}")
    return got


def extract(archive: Path, dest: Path, members=MEMBERS, max_member_bytes: int = MAX_MEMBER_BYTES) -> list[Path]:
    """Write only the expected members, by fixed name, into dest. Anything else in the zip is ignored."""
    written = []
    with zipfile.ZipFile(archive) as z:
        infos = {i.filename: i for i in z.infolist()}
        for name in members:
            info = infos.get(name)
            if info is None:
                raise ValueError(f"{name} is missing from the archive")
            if info.file_size > max_member_bytes:
                raise ValueError(f"{name} is {info.file_size} bytes uncompressed, over the limit")
            target = dest / name
            with z.open(info) as src, open(target, "wb") as out:
                left = max_member_bytes
                while chunk := src.read(1 << 20):
                    left -= len(chunk)
                    if left < 0:
                        raise ValueError(f"{name} grew past the limit while extracting")
                    out.write(chunk)
            written.append(target)
    return written


def fetch(dest: Path, url: str = URL, expected_sha256: str = ARCHIVE_SHA256) -> dict:
    """Download once (skipped when a verified copy is already there), verify, extract."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    archive = dest / ARCHIVE_NAME
    downloaded = False
    if not (archive.exists() and sha256_of(archive) == expected_sha256):
        archive = download(dest, url)
        downloaded = True
    sha = verify(archive, expected_sha256)
    files = extract(archive, dest)
    return {"archive": str(archive), "bytes": archive.stat().st_size, "sha256": sha,
            "downloaded": downloaded, "extracted": [p.name for p in files]}


# ━━━ Load and map ━━━

# Discharged as expired or to hospice: such a patient cannot be readmitted, so the label is
# not defined. The same exclusion as the dataset's introductory paper (Strack et al., 2014).
EXCLUDED_DISCHARGE_IDS = {"11", "13", "14", "19", "20", "21"}

LABEL = "readmit_30d"
LABEL_VALUES = {"<30": 1, ">30": 0, "NO": 0}

RACE = {"AfricanAmerican": "african_american", "Asian": "asian", "Caucasian": "caucasian",
        "Hispanic": "hispanic", "Other": "other", "?": "missing"}
ADMISSION = {"1": "emergency", "7": "emergency", "2": "urgent", "3": "elective",
             "4": "other_or_unknown", "5": "other_or_unknown", "6": "other_or_unknown", "8": "other_or_unknown"}
A1C = {"None": None, "Norm": "norm", ">7": "gt7", ">8": "gt8"}
INSULIN = {"No", "Steady", "Up", "Down"}

FEATURE_COLS = [
    "age", "gender_m",
    "race_african_american", "race_asian", "race_caucasian", "race_hispanic", "race_other", "race_missing",
    "admission_emergency", "admission_urgent", "admission_elective", "admission_other_or_unknown",
    "n_diagnoses", "n_active_meds",
    "n_outpatient_prior_year", "n_emergency_prior_year", "n_inpatient_prior_year",
    "n_lab_procedures",
    "a1c_norm", "a1c_gt7", "a1c_gt8",
    "insulin_prescribed", "insulin_up", "insulin_down",
    "diabetes_med_change", "diabetes_med",
]

# Every mapping, for the report. "ours" is the live pipeline's feature (app.ml.train.FEATURE_COLS).
MAPPING = [
    ("age", "age", "Age band `[70-80)` to its midpoint, 75. Ten-year bands only, so up to 5 years off."),
    ("gender_m", "gender", "`Male` = 1, `Female` = 0. The 3 rows with `Unknown/Invalid` are dropped."),
    ("(none)", "race", "One-hot `race_*`: AfricanAmerican, Asian, Caucasian, Hispanic, Other, and `?` as "
     "`race_missing`. The live pipeline has no race feature; added here as requested and also used to report "
     "test-slice rates by group."),
    ("(none)", "admission_type_id", "One-hot `admission_*`: 1 Emergency and 7 Trauma Center = emergency, "
     "2 = urgent, 3 = elective, 4 Newborn, 5 Not Available, 6 NULL, 8 Not Mapped = other_or_unknown."),
    ("n_diagnoses", "number_diagnoses", "Count of diagnoses entered for the encounter (capped at 16 in the "
     "source). Ours counts diagnoses with onset before the index date."),
    ("n_active_meds", "num_medications", "Distinct generic medications given during the encounter. Ours "
     "counts active prescriptions, so this is the closest match, not the same thing."),
    ("(none)", "number_outpatient", "`n_outpatient_prior_year`: outpatient visits in the year before the "
     "encounter."),
    ("(none)", "number_emergency", "`n_emergency_prior_year`: emergency visits in the year before the "
     "encounter. Ours excludes `er_visits_1y` because its window touches the label; here the window ends "
     "at admission, before the label window starts."),
    ("(none)", "number_inpatient", "`n_inpatient_prior_year`: inpatient visits in the year before the "
     "encounter."),
    ("(none)", "num_lab_procedures", "`n_lab_procedures`: lab tests during the encounter."),
    ("(none)", "A1Cresult", "One-hot `a1c_norm`, `a1c_gt7`, `a1c_gt8`; `None` (not measured) is all zeros."),
    ("(none)", "insulin", "`insulin_prescribed` (any value but `No`), `insulin_up`, `insulin_down` (dose "
     "changed during the encounter)."),
    ("(none)", "change", "`diabetes_med_change`: `Ch` = 1, `No` = 0 (any diabetes medication changed)."),
    ("(none)", "diabetesMed", "`diabetes_med`: `Yes` = 1 (any diabetes medication prescribed)."),
    ("label", "readmitted", "`<30` = 1 (readmitted within 30 days of discharge); `>30` and `NO` = 0."),
    ("(group)", "patient_nbr", "Patient key for the split; never a feature."),
    ("(filter)", "discharge_disposition_id", "Rows with 11, 19, 20, 21 (expired) or 13, 14 (hospice) are "
     "dropped: the label is undefined. Never a feature."),
]

# Live pipeline features with no column in this dataset (they are left out, not imputed).
NO_EQUIVALENT_OURS = [
    ("bmi", "`weight` exists but is `?` in about 97% of rows, so it is not used."),
    ("smoker", "Not recorded."),
    ("n_sdoh_risks", "Not recorded."),
    ("insurance_*", "`payer_code` is `?` in about 40% of rows and is not one of the requested columns; not used."),
    ("adherence_rate_90d, adherence_rate_1y_ago, adherence_trend", "No dose-level adherence events in the data."),
    ("avg_response_latency", "No reminder or response data."),
    ("avg_sbp, avg_hr", "No vital signs in the data."),
]

# Dataset columns the pipeline-compatible track leaves out, and why (the full track uses some of them).
UNUSED_DATASET_COLS = [
    ("encounter_id", "Row key only (the full track orders a patient's encounters by it)."),
    ("weight", "About 97% missing."),
    ("payer_code", "About 40% missing; not requested."),
    ("medical_specialty", "About half missing; not requested."),
    ("admission_source_id", "Not requested; kept the feature set to the listed columns. Used by the full track."),
    ("time_in_hospital, num_procedures", "Not requested; no equivalent in the live pipeline. The full track uses "
     "time_in_hospital."),
    ("diag_1, diag_2, diag_3", "ICD-9 codes; the live pipeline uses a diagnosis count only. Grouped in the full "
     "track."),
    ("max_glu_serum", "Not requested; about 95% not measured. Used by the full track."),
    ("22 other drug columns (metformin ... metformin-pioglitazone)", "Covered in summary by "
     "`diabetes_med` and `diabetes_med_change`; not requested one by one."),
]


# ━━━ Full-feature track ━━━
# The pipeline-compatible track above keeps to columns with a live-pipeline equivalent. The full track keeps
# all of those and adds the dataset's documented strong predictors. Every grouping is fixed here, in code,
# not learned from the data, so no slice (and never the test slice) shapes it.

# discharge_disposition_id (IDS_mapping.csv); 11, 13, 14, 19, 20, 21 never reach the mapping (rows dropped).
DISCHARGE = {"1": "home",
             "6": "home_health", "8": "home_health",
             "3": "snf_or_icf", "4": "snf_or_icf", "15": "snf_or_icf", "24": "snf_or_icf",
             "22": "rehab",
             "2": "other_inpatient_care", "5": "other_inpatient_care", "9": "other_inpatient_care",
             "10": "other_inpatient_care", "23": "other_inpatient_care", "27": "other_inpatient_care",
             "28": "other_inpatient_care", "29": "other_inpatient_care", "30": "other_inpatient_care",
             "7": "left_ama",
             "12": "other_or_unknown", "16": "other_or_unknown", "17": "other_or_unknown",
             "18": "other_or_unknown", "25": "other_or_unknown", "26": "other_or_unknown"}
DISCHARGE_GROUPS = ("home", "home_health", "snf_or_icf", "rehab", "other_inpatient_care", "left_ama",
                    "other_or_unknown")
DISCHARGE_TEXT = [
    ("home", "1 Discharged to home"),
    ("home_health", "6 Home with home health service, 8 Home under care of a home IV provider"),
    ("snf_or_icf", "3 SNF, 4 ICF, 15 Medicare-approved swing bed, 24 Nursing facility certified under Medicaid only"),
    ("rehab", "22 Rehab facility or rehab unit of a hospital"),
    ("other_inpatient_care", "2 Another short-term hospital, 5 Another type of inpatient care institution, 9 Admitted "
     "as an inpatient to this hospital, 10 Neonate to another hospital, 23 Long-term care hospital, 27 Federal "
     "health care facility, 28 Psychiatric hospital or unit, 29 Critical access hospital, 30 Another type of health "
     "care institution"),
    ("left_ama", "7 Left against medical advice"),
    ("other_or_unknown", "12 Still patient or expected back for outpatient services, 16 and 17 Referred for "
     "outpatient services, 18 NULL, 25 Not mapped, 26 Unknown/Invalid"),
]

# admission_source_id (IDS_mapping.csv)
ADMISSION_SOURCE = {"7": "emergency_room",
                    "1": "referral", "2": "referral", "3": "referral",
                    "4": "transfer", "5": "transfer", "6": "transfer", "10": "transfer", "18": "transfer",
                    "22": "transfer", "25": "transfer", "26": "transfer",
                    **{k: "other_or_unknown" for k in ("8", "9", "11", "12", "13", "14", "15", "17", "19", "20",
                                                       "21", "23", "24")}}
ADMISSION_SOURCE_GROUPS = ("emergency_room", "referral", "transfer", "other_or_unknown")
ADMISSION_SOURCE_TEXT = [
    ("emergency_room", "7 Emergency room"),
    ("referral", "1 Physician, 2 Clinic, 3 HMO referral"),
    ("transfer", "4 From a hospital, 5 From a SNF, 6 From another health care facility, 10 From a critical access "
     "hospital, 18 From another home health agency, 22 From hospital inpatient (same facility, separate claim), "
     "25 From an ambulatory surgery center, 26 From hospice"),
    ("other_or_unknown", "8 Court or law enforcement, 11 to 14 and 23, 24 birth codes, 9 and 15 Not available, "
     "17 NULL, 19 Readmission to same home health agency, 20 Not mapped, 21 Unknown/Invalid"),
]

GLU = {"None": None, "Norm": "norm", ">200": "gt200", ">300": "gt300"}
DRUG_VALUES = {"No", "Steady", "Up", "Down"}
DRUG_COLS = ["metformin", "repaglinide", "nateglinide", "chlorpropamide", "glimepiride", "acetohexamide",
             "glipizide", "glyburide", "tolbutamide", "pioglitazone", "rosiglitazone", "acarbose", "miglitol",
             "troglitazone", "tolazamide", "examide", "citoglipton", "insulin", "glyburide-metformin",
             "glipizide-metformin", "glimepiride-pioglitazone", "metformin-rosiglitazone", "metformin-pioglitazone"]

# ICD-9 groups of Table 2 in Strack et al., 2014 (https://doi.org/10.1155/2014/781670), checked against the paper
# on 2026-11-28. The paper folds groups under 3.5% of encounters into "other"; so do we. Applied to diag_1, diag_2
# and diag_3 alike. `?` (not recorded) is its own value, not a group.
ICD9_GROUPS = [
    ("circulatory", "390-459, 785"),
    ("respiratory", "460-519, 786"),
    ("digestive", "520-579, 787"),
    ("diabetes", "250.xx"),
    ("injury", "800-999"),
    ("musculoskeletal", "710-739"),
    ("genitourinary", "580-629, 788"),
    ("neoplasms", "140-239"),
    ("other", "every other code, including all V (supplementary) and E (external cause) codes"),
]
DX_GROUPS = tuple(g for g, _ in ICD9_GROUPS)
_ICD9 = re.compile(r"\?|V\d{2}(?:\.\d+)?|E\d{3}(?:\.\d+)?|\d{1,3}(?:\.\d+)?")


def icd9_group(code: str) -> str | None:
    """Group one diag_* value as in Strack et al. 2014, Table 2. `?` returns None. Raises on an unknown format."""
    if not _ICD9.fullmatch(code):
        raise ValueError(f"unexpected ICD-9 code: {code!r}")
    if code == "?":
        return None
    if code[0] in "VE":
        return "other"
    n = int(code.split(".")[0])
    if 390 <= n <= 459 or n == 785:
        return "circulatory"
    if 460 <= n <= 519 or n == 786:
        return "respiratory"
    if 520 <= n <= 579 or n == 787:
        return "digestive"
    if n == 250:
        return "diabetes"
    if 800 <= n <= 999:
        return "injury"
    if 710 <= n <= 739:
        return "musculoskeletal"
    if 580 <= n <= 629 or n == 788:
        return "genitourinary"
    if 140 <= n <= 239:
        return "neoplasms"
    return "other"


# FR-3.1.4 severity index on this data: the Charlson index in the ICD-9-CM coding of Deyo, Cherkin and Ciol, 1992
# (https://doi.org/10.1016/0895-4356(92)90133-8), over the three recorded diagnoses (diag_1 to diag_3). Each group
# counts once; within diabetes, liver disease and cancer only the heavier group counts. Not part of FEATURE_COLS or
# FULL_FEATURE_COLS, so the two published tracks are unchanged; backend/scripts/fr314_experiment.py adds it.
CHARLSON_ICD9 = [   # (group, weight, ICD-9-CM prefixes); a prefix matches the code or any code that starts with it
    ("myocardial_infarction", 1, ("410", "412")),
    ("chf", 1, ("428",)),
    ("peripheral_vascular", 1, ("441", "443.9", "785.4", "V43.4")),
    ("cerebrovascular", 1, tuple(str(n) for n in range(430, 439))),
    ("dementia", 1, ("290",)),
    ("pulmonary", 1, (*(str(n) for n in range(490, 497)), *(str(n) for n in range(500, 506)), "506.4")),
    ("rheumatologic", 1, ("710.0", "710.1", "710.4", "714.0", "714.1", "714.2", "714.81", "725")),
    ("peptic_ulcer", 1, tuple(f"{n}.{i}" for n in range(531, 535) for i in range(4, 8))),
    ("mild_liver", 1, ("571.2", "571.4", "571.5", "571.6")),
    ("diabetes", 1, ("250.0", "250.1", "250.2", "250.3", "250.7")),
    ("diabetes_complications", 2, ("250.4", "250.5", "250.6")),
    ("hemiplegia", 2, ("342", "344.1")),
    ("renal", 2, ("582", *(f"583.{i}" for i in range(8)), "585", "586", "588")),
    ("malignancy", 2, (*(str(n) for n in range(140, 173)), *(str(n) for n in range(174, 195)),
                       *(f"195.{i}" for i in range(9)), *(str(n) for n in range(200, 209)))),
    ("severe_liver", 3, ("456.0", "456.1", "456.20", "456.21", *(f"572.{i}" for i in range(2, 9)))),
    ("metastatic", 6, ("196", "197", "198", "199.0", "199.1")),
    ("hiv_aids", 6, ("042", "043", "044")),
]
CHARLSON_HIERARCHY = {"diabetes": "diabetes_complications", "mild_liver": "severe_liver", "malignancy": "metastatic"}
SEVERITY_COLS = ["charlson_index"]


def _code_matches(code: str, prefix: str) -> bool:
    """`428` matches 428 and 428.x but never 4280; `250.4` matches 250.4, 250.41 and 250.42.

    The file drops trailing zeros after the point (250.00 is written 250, 456.20 is 456.2), so the code's decimals
    are padded with zeros to the prefix's length before comparing.
    """
    if "." not in prefix:
        return code == prefix or code.startswith(prefix + ".")
    head, _, tail = code.partition(".")
    p_head, _, p_tail = prefix.partition(".")
    return head == p_head and tail.ljust(len(p_tail), "0").startswith(p_tail)


def charlson_groups(code: str) -> set[str]:
    """Charlson groups of one ICD-9 code (`?` and unknown formats give none)."""
    code = code.strip()
    if code == "?" or not _ICD9.fullmatch(code):
        return set()
    if code[0].isdigit():   # the file drops leading zeros (42 is 042); restore three digits before the point
        head, _, tail = code.partition(".")
        code = head.zfill(3) + ("." + tail if tail else "")
    return {g for g, _, prefixes in CHARLSON_ICD9 if any(_code_matches(code, p) for p in prefixes)}


def charlson_index(codes) -> int:
    """Charlson weight sum over a set of ICD-9 codes, each group once, the heavier of each hierarchy pair only."""
    groups = set().union(*(charlson_groups(c) for c in codes)) if codes else set()
    for light, heavy in CHARLSON_HIERARCHY.items():
        if heavy in groups:
            groups.discard(light)
    weights = {g: w for g, w, _ in CHARLSON_ICD9}
    return sum(weights[g] for g in groups)


def severity_features(raw_rows: pd.DataFrame) -> pd.DataFrame:
    """SEVERITY_COLS for rows that have diag_1, diag_2 and diag_3 (same index); the row's own diagnoses only."""
    keys = list(zip(raw_rows["diag_1"], raw_rows["diag_2"], raw_rows["diag_3"], strict=True))
    index_of = {k: charlson_index(k) for k in set(keys)}
    vals = [index_of[k] for k in keys]
    return pd.DataFrame({"charlson_index": vals}, index=raw_rows.index).astype(int)


HISTORY_COLS = ["prior_encounters", "prior_readmit_30d", "prior_days_in_hospital"]

FULL_EXTRA_COLS = [
    *(f"discharge_{g}" for g in DISCHARGE_GROUPS),
    *(f"source_{g}" for g in ADMISSION_SOURCE_GROUPS),
    "time_in_hospital",
    *(f"dx1_{g}" for g in DX_GROUPS),
    *(f"dx_secondary_{g}" for g in DX_GROUPS),
    *HISTORY_COLS,
    "n_meds_changed",
    "glu_norm", "glu_gt200", "glu_gt300",
]
FULL_FEATURE_COLS = FEATURE_COLS + FULL_EXTRA_COLS

FULL_MAPPING = [
    ("discharge_disposition_id", "One-hot `discharge_*`, seven groups (table below). Recorded at discharge, the "
     "prediction point."),
    ("admission_source_id", "One-hot `source_*`, four groups (table below)."),
    ("admission_type_id", "Same `admission_*` one-hot as the pipeline-compatible track."),
    ("time_in_hospital", "`time_in_hospital`: days from admission to discharge (1 to 14)."),
    ("diag_1", "One-hot `dx1_*`: the primary diagnosis in one of the nine ICD-9 groups below; `?` is all zeros."),
    ("diag_2, diag_3", "`dx_secondary_*`: how many of the two secondary diagnoses (0 to 2) fall in each group."),
    ("(earlier encounters)", "`prior_encounters`, `prior_readmit_30d`, `prior_days_in_hospital`: the patient's "
     "encounters in this cohort with a lower `encounter_id`, their number, how many were labelled `<30`, and their "
     "summed `time_in_hospital`. See the leakage checks."),
    ("(23 drug columns)", "`n_meds_changed`: how many of the 23 drug columns are `Up` or `Down`."),
    ("A1Cresult", "Same `a1c_*` one-hot as the pipeline-compatible track."),
    ("max_glu_serum", "One-hot `glu_norm`, `glu_gt200`, `glu_gt300`; `None` (not measured) is all zeros."),
    ("insulin", "Same `insulin_prescribed`, `insulin_up`, `insulin_down` as the pipeline-compatible track."),
    ("num_medications", "Same `n_active_meds` as the pipeline-compatible track."),
    ("num_lab_procedures", "Same `n_lab_procedures` as the pipeline-compatible track."),
]

# Columns the full track still leaves out.
FULL_UNUSED_COLS = [
    ("weight", "About 97% missing."),
    ("payer_code", "About 40% missing; not in the requested list."),
    ("medical_specialty", "About half missing; not in the requested list."),
    ("num_procedures", "Not in the requested list."),
    ("the 23 drug columns one by one", "Summarised by `n_meds_changed`, `diabetes_med`, `diabetes_med_change` and "
     "the insulin features."),
]


def prior_history(df: pd.DataFrame, label: str = LABEL) -> pd.DataFrame:
    """Per encounter: what the same patient's earlier encounters (lower encounter_id) show.

    Uses only rows of the same patient whose encounter_id is strictly lower, compared as integers; the row's
    own label and anything recorded later never enter. Returns HISTORY_COLS aligned to df.index.
    """
    enc = pd.to_numeric(df["encounter_id"], errors="raise")
    if enc.duplicated().any():
        raise ValueError("encounter_id is not unique")
    s = pd.DataFrame({"p": df["patient_id"].astype(str), "e": enc, "y": df[label].astype(int),
                      "days": df["time_in_hospital"].astype(int)}, index=df.index).sort_values(["p", "e"])
    g = s.groupby("p", sort=False)
    out = pd.DataFrame({"prior_encounters": g.cumcount(),
                        "prior_readmit_30d": g["y"].cumsum() - s["y"],
                        "prior_days_in_hospital": g["days"].cumsum() - s["days"]}, index=s.index)
    return out.loc[df.index, HISTORY_COLS].astype(int)


def _full_features(d: pd.DataFrame, out: pd.DataFrame) -> None:
    """Add FULL_EXTRA_COLS to out (same index as d, the kept rows)."""
    dis = d["discharge_disposition_id"].map(DISCHARGE)
    for g in DISCHARGE_GROUPS:
        out[f"discharge_{g}"] = (dis == g).astype(int)
    src = d["admission_source_id"].map(ADMISSION_SOURCE)
    for g in ADMISSION_SOURCE_GROUPS:
        out[f"source_{g}"] = (src == g).astype(int)
    out["time_in_hospital"] = pd.to_numeric(d["time_in_hospital"], errors="raise").astype(int)
    groups = {c: d[c].map({v: icd9_group(v) for v in d[c].unique()}) for c in ("diag_1", "diag_2", "diag_3")}
    for g in DX_GROUPS:
        out[f"dx1_{g}"] = (groups["diag_1"] == g).astype(int)
        out[f"dx_secondary_{g}"] = (groups["diag_2"] == g).astype(int) + (groups["diag_3"] == g).astype(int)
    out[HISTORY_COLS] = prior_history(out)
    out["n_meds_changed"] = d[DRUG_COLS].isin(["Up", "Down"]).sum(axis=1).astype(int)
    glu = d["max_glu_serum"].map(GLU)
    for v in ("norm", "gt200", "gt300"):
        out[f"glu_{v}"] = (glu == v).astype(int)


def read_raw(path: Path) -> pd.DataFrame:
    """Read diabetic_data.csv as strings: no value is parsed or evaluated beyond pandas' CSV reader."""
    return pd.read_csv(path, dtype=str, keep_default_na=False, na_filter=False, engine="c")


def _age_midpoint(band: pd.Series) -> pd.Series:
    parts = band.str.extract(r"^\[(\d+)-(\d+)\)$")
    if parts.isna().any().any():
        bad = band[parts.isna().any(axis=1)].unique()[:5]
        raise ValueError(f"unexpected age band(s): {list(bad)}")
    return (parts[0].astype(int) + parts[1].astype(int)) / 2


def _check_values(raw: pd.DataFrame, col: str, allowed) -> None:
    bad = set(raw[col].unique()) - set(allowed)
    if bad:
        raise ValueError(f"unexpected {col} value(s): {sorted(bad)[:5]}")


def map_frame(raw: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Map the raw dataset to model features, the label and the split/report keys.

    Returns one row per kept encounter: patient_id, encounter_id, FEATURE_COLS, FULL_EXTRA_COLS, LABEL,
    readmit_any (any readmission, for the chronology check) and the group columns race_group and sex
    (report only). Raises on any value the mapping does not know.
    """
    n_raw = len(raw)
    _check_values(raw, "readmitted", LABEL_VALUES)
    _check_values(raw, "race", RACE)
    _check_values(raw, "gender", {"Male", "Female", "Unknown/Invalid"})
    _check_values(raw, "admission_type_id", ADMISSION)
    _check_values(raw, "A1Cresult", A1C)
    _check_values(raw, "insulin", INSULIN)
    _check_values(raw, "change", {"Ch", "No"})
    _check_values(raw, "diabetesMed", {"Yes", "No"})
    _check_values(raw, "discharge_disposition_id", set(DISCHARGE) | EXCLUDED_DISCHARGE_IDS)
    _check_values(raw, "admission_source_id", ADMISSION_SOURCE)
    _check_values(raw, "max_glu_serum", GLU)
    for c in DRUG_COLS:
        _check_values(raw, c, DRUG_VALUES)

    expired_or_hospice = raw["discharge_disposition_id"].isin(EXCLUDED_DISCHARGE_IDS)
    unknown_gender = raw["gender"] == "Unknown/Invalid"
    d = raw[~expired_or_hospice & ~unknown_gender]

    out = pd.DataFrame({"patient_id": d["patient_nbr"].astype(str), "encounter_id": d["encounter_id"].astype(str)},
                       index=d.index)
    out["age"] = _age_midpoint(d["age"])
    out["gender_m"] = (d["gender"] == "Male").astype(int)
    race = d["race"].map(RACE)
    for r in ("african_american", "asian", "caucasian", "hispanic", "other", "missing"):
        out[f"race_{r}"] = (race == r).astype(int)
    adm = d["admission_type_id"].map(ADMISSION)
    for a in ("emergency", "urgent", "elective", "other_or_unknown"):
        out[f"admission_{a}"] = (adm == a).astype(int)
    for src, dst in (("number_diagnoses", "n_diagnoses"), ("num_medications", "n_active_meds"),
                     ("number_outpatient", "n_outpatient_prior_year"),
                     ("number_emergency", "n_emergency_prior_year"),
                     ("number_inpatient", "n_inpatient_prior_year"), ("num_lab_procedures", "n_lab_procedures")):
        out[dst] = pd.to_numeric(d[src], errors="raise").astype(int)
    a1c = d["A1Cresult"].map(A1C)
    for v in ("norm", "gt7", "gt8"):
        out[f"a1c_{v}"] = (a1c == v).astype(int)
    out["insulin_prescribed"] = (d["insulin"] != "No").astype(int)
    out["insulin_up"] = (d["insulin"] == "Up").astype(int)
    out["insulin_down"] = (d["insulin"] == "Down").astype(int)
    out["diabetes_med_change"] = (d["change"] == "Ch").astype(int)
    out["diabetes_med"] = (d["diabetesMed"] == "Yes").astype(int)
    out[LABEL] = d["readmitted"].map(LABEL_VALUES).astype(int)
    out["readmit_any"] = (d["readmitted"] != "NO").astype(int)   # leakage check only; never a feature
    _full_features(d, out)
    out[SEVERITY_COLS] = severity_features(d)   # FR-3.1.4 experiment only; in neither published track
    out["race_group"] = race
    out["sex"] = d["gender"].str.lower()
    out = out.reset_index(drop=True)

    info = {"rows_raw": n_raw, "dropped_expired_or_hospice": int(expired_or_hospice.sum()),
            "dropped_unknown_gender": int((unknown_gender & ~expired_or_hospice).sum()),
            "rows_used": len(out), "patients": int(out["patient_id"].nunique()),
            "positives": int(out[LABEL].sum()), "positive_rate": round(float(out[LABEL].mean()), 4) if len(out) else None}
    return out, info


def first_encounters(df: pd.DataFrame) -> pd.DataFrame:
    """One row per patient: the lowest encounter_id (the introductory paper's cohort rule)."""
    d = df.assign(_enc=pd.to_numeric(df["encounter_id"], errors="raise"))
    return d.sort_values("_enc").drop_duplicates("patient_id").drop(columns="_enc").reset_index(drop=True)


def load(data_dir: Path) -> tuple[pd.DataFrame, dict]:
    raw = read_raw(Path(data_dir) / DATA_CSV)
    return map_frame(raw)
