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

# Dataset columns left out, and why.
UNUSED_DATASET_COLS = [
    ("encounter_id", "Row key only."),
    ("weight", "About 97% missing."),
    ("payer_code", "About 40% missing; not requested."),
    ("medical_specialty", "About half missing; not requested."),
    ("admission_source_id", "Not requested; kept the feature set to the listed columns."),
    ("time_in_hospital, num_procedures", "Not requested; no equivalent in the live pipeline."),
    ("diag_1, diag_2, diag_3", "ICD-9 codes; the live pipeline uses a diagnosis count only."),
    ("max_glu_serum", "Not requested; about 95% not measured."),
    ("22 other drug columns (metformin ... metformin-pioglitazone)", "Covered in summary by "
     "`diabetes_med` and `diabetes_med_change`; not requested one by one."),
]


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

    Returns one row per kept encounter: patient_id, encounter_id, FEATURE_COLS, LABEL, and the
    group columns race_group and sex (report only). Raises on any value the mapping does not know.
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
