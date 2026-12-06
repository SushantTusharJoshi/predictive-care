"""The one training pipeline (PC-F12, PC-F13, PC-F14).

Replaces train_pg.py, train_standalone.py and the old SQLite train.py.

    cd backend
    python -m app.ml.train                      # from Postgres (DATABASE_URL_SYNC)
    python -m app.ml.train --source memory --n 2000   # tiny in-memory synthetic run (tests)

Steps per target: build features before an index date and labels after it, order
patients by time and cut 70/10/20 into train / calibration / test, fit a logistic
regression baseline, XGBoost, LightGBM and their log-odds ensemble on train, pick
the algorithm and fit calibration and the decision threshold on the calibration
slice only, then report everything once on the untouched test slice.
"""
from __future__ import annotations

import argparse
import logging
import os
import subprocess
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import StratifiedKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from app.ml import artifacts, drift, feedback, retrain, venn_abers
from app.ml.risk_model import STACK_MEMBERS, RiskModel

logger = logging.getLogger(__name__)

TARGETS = ["er_visit_30d", "care_need_90d", "care_need_30d"]
FEATURE_COLS = [
    "age", "gender_m", "bmi", "smoker", "n_sdoh_risks",
    "insurance_medicaid", "insurance_medicare", "insurance_private", "insurance_uninsured",
    "n_diagnoses", "n_active_meds",
    "adherence_rate_90d", "adherence_rate_1y_ago", "adherence_trend",
    "avg_response_latency", "avg_sbp", "avg_hr",
]
# Never features: labels, or columns derived from the outcome window
LEAKY_FEATURES = {
    "er_visits_1y", "er_visit_30d", "care_need_90d", "care_need_30d",
    "care_need_7d", "care_need_14d", "er_visit_7d", "er_visit_14d",   # candidate labels (app/ml/horizons.py)
    "arch_excellent", "arch_good", "arch_moderate", "arch_poor", "arch_erratic",
    "adherence_archetype",
}
assert not LEAKY_FEATURES & set(FEATURE_COLS), "label leakage in FEATURE_COLS"

SPLIT = (0.7, 0.1, 0.2)
MIN_CLASS_FOR_CALIBRATION = 10   # each class needs this many rows in the calibration slice
SEED = 42


# ━━━ Data ━━━

POSTGRES_SQL = """
WITH adh AS (
    SELECT a.patient_id,
        AVG(CASE WHEN a.taken THEN 100.0 ELSE 0.0 END)
            FILTER (WHERE a.event_date >= :idx - 90) AS adherence_rate_90d,
        AVG(CASE WHEN a.taken THEN 100.0 ELSE 0.0 END)
            FILTER (WHERE a.event_date >= :idx - 365 AND a.event_date < :idx - 275) AS adherence_rate_1y_ago,
        AVG(a.response_latency_min) FILTER (WHERE a.taken AND a.event_date >= :idx - 90) AS avg_response_latency
    FROM adherence_events a
    WHERE a.event_date >= :idx - 365 AND a.event_date < :idx
    GROUP BY a.patient_id
),
vit AS (
    SELECT patient_id, AVG(systolic_bp) AS avg_sbp, AVG(heart_rate) AS avg_hr
    FROM vitals WHERE vital_date < :idx GROUP BY patient_id
),
dx AS (
    SELECT patient_id, COUNT(*) AS n FROM diagnoses
    WHERE onset_date IS NULL OR onset_date < :idx GROUP BY patient_id
),
meds AS (
    SELECT patient_id, COUNT(*) AS n FROM medications
    WHERE active AND (start_date IS NULL OR start_date < :idx) GROUP BY patient_id
),
enc AS (
    SELECT patient_id,
        MIN(encounter_date) AS first_encounter,
        BOOL_OR(encounter_type = 'er'
                AND encounter_date >= :idx AND encounter_date < :idx + 30) AS er_visit_30d,
        BOOL_OR(encounter_type IN ('er', 'inpatient', 'urgent_care')
                AND encounter_date >= :idx AND encounter_date < :idx + 30) AS care_need_30d,
        BOOL_OR(encounter_type IN ('er', 'inpatient', 'urgent_care')
                AND encounter_date >= :idx AND encounter_date < :idx + 90) AS care_need_90d
    FROM encounters GROUP BY patient_id
)
SELECT
    p.patient_id::text AS patient_id,
    COALESCE(enc.first_encounter, p.created_at::date) AS patient_time,
    COALESCE(p.adherence_archetype, 'unknown') AS adherence_archetype,  -- group for the fairness report only
    COALESCE(NULLIF(p.race, ''), 'not recorded') AS race,                -- group for the bias audit only
    COALESCE(NULLIF(p.ethnicity, ''), 'not recorded') AS ethnicity,      -- group for the bias audit only
    p.age,
    CASE WHEN p.gender = 'M' THEN 1 ELSE 0 END AS gender_m,
    COALESCE(p.bmi, 25.0) AS bmi,
    CASE WHEN p.smoker THEN 1 ELSE 0 END AS smoker,
    COALESCE(p.n_sdoh_risks, 0) AS n_sdoh_risks,
    CASE WHEN p.insurance_type = 'medicaid' THEN 1 ELSE 0 END AS insurance_medicaid,
    CASE WHEN p.insurance_type = 'medicare' THEN 1 ELSE 0 END AS insurance_medicare,
    CASE WHEN p.insurance_type = 'private' THEN 1 ELSE 0 END AS insurance_private,
    CASE WHEN p.insurance_type = 'uninsured' THEN 1 ELSE 0 END AS insurance_uninsured,
    COALESCE(dx.n, 0) AS n_diagnoses,
    COALESCE(meds.n, 0) AS n_active_meds,
    -- same defaults as get_patient_features() at serving time
    COALESCE(adh.adherence_rate_90d, 0) AS adherence_rate_90d,
    COALESCE(adh.adherence_rate_1y_ago, 0) AS adherence_rate_1y_ago,
    COALESCE(adh.avg_response_latency, 30) AS avg_response_latency,
    COALESCE(vit.avg_sbp, 120) AS avg_sbp,
    COALESCE(vit.avg_hr, 75) AS avg_hr,
    COALESCE(enc.er_visit_30d, false)::int AS er_visit_30d,
    COALESCE(enc.care_need_90d, false)::int AS care_need_90d,
    COALESCE(enc.care_need_30d, false)::int AS care_need_30d
FROM patients p
LEFT JOIN adh ON adh.patient_id = p.patient_id
LEFT JOIN vit ON vit.patient_id = p.patient_id
LEFT JOIN dx ON dx.patient_id = p.patient_id
LEFT JOIN meds ON meds.patient_id = p.patient_id
LEFT JOIN enc ON enc.patient_id = p.patient_id
WHERE COALESCE(enc.first_encounter, p.created_at::date) < :idx
  AND COALESCE(p.source, 'synthetic') <> 'signup'  -- SIGNUP_EXCLUSION: self-registered people are never model data
"""

# Patients who signed up by email (patients.source = 'signup') are real people, not model data: they are
# kept out of training, the drift live population (load_live reuses this SQL) and the recommendation seed
# (via load_live). This is about model data only. Serving (database_pg.serving_features_sql) drops the
# whole cohort filter, this line included, and decides per patient with app.ml.sufficiency whether there
# is enough data to score, so a signup patient is scored once they have data.
SIGNUP_EXCLUSION = "COALESCE(p.source, 'synthetic') <> 'signup'"


def load_postgres(engine=None, as_of: date | None = None, limit: int | None = None) -> tuple[pd.DataFrame, dict]:
    """Features strictly before the index date, labels in the 30/90 days after it.

    as_of defaults to the latest encounter in the database, so an old demo database
    still has a full label window. index date = as_of - 90 days.
    """
    from sqlalchemy import text

    if engine is None:
        from app.data.database_pg import get_sync_engine
        engine = get_sync_engine()
    with engine.connect() as conn:
        if as_of is None:
            as_of = conn.execute(text("SELECT MAX(encounter_date) FROM encounters")).scalar() or date.today()
        idx = as_of - timedelta(days=90)
        sql = POSTGRES_SQL.replace(":idx", "CAST(:idx AS date)")
        if limit:
            sql += " ORDER BY patient_time DESC LIMIT :limit"
        df = pd.read_sql(text(sql), conn, params={"idx": idx, "limit": limit})
    df["adherence_trend"] = df["adherence_rate_90d"] - df["adherence_rate_1y_ago"]
    info = {"source": "postgres", "as_of": str(as_of), "index_date": str(idx),
            "patient_time": "first recorded encounter (falls back to created_at)",
            "feature_window": "events before the index date",
            "label_windows": {"er_visit_30d": "ER visit in [index, index+30d)",
                              "care_need_30d": "ER, inpatient or urgent care in [index, index+30d)",
                              "care_need_90d": "ER, inpatient or urgent care in [index, index+90d)"}}
    return df, info


# ━━━ FR-3.1.4 history features (candidates only; FEATURE_COLS and the live model do not use them) ━━━

# Prior utilization and a chronic-condition severity index, built only from rows dated before the index date.
# They are not in FEATURE_COLS, so `python -m app.ml.train`, serving and drift are unchanged; the experiment in
# backend/scripts/fr314_experiment.py trains with FEATURE_COLS + HISTORY_FEATURE_COLS next to the live set.
HISTORY_FEATURE_COLS = ["prior_er_12m", "prior_acute_12m", "severity_index"]
HISTORY_DAYS = 365
ACUTE_TYPES = ("er", "inpatient", "urgent_care")   # the care_need label's types
# Charlson-style weights (Charlson et al., 1987, https://doi.org/10.1016/0021-9681(87)90171-8) for the conditions
# the generator writes: congestive heart failure 1, chronic pulmonary disease 1 (COPD or asthma, counted once),
# renal disease 2 (every CKD row counted as moderate or severe), diabetes without end-organ damage 1. Hypertension,
# atrial fibrillation, depression, anxiety and osteoarthritis are not in the index and weigh 0.
CHARLSON_GROUPS = {"heart_failure": ("chf", 1), "copd": ("pulmonary", 1), "asthma": ("pulmonary", 1),
                   "ckd": ("renal", 2), "diabetes_type2": ("diabetes", 1)}
CHARLSON_MAX = 5   # every group above present once; severity_index = weight sum / CHARLSON_MAX, 0.0 to 1.0
assert not LEAKY_FEATURES & set(HISTORY_FEATURE_COLS), "label leakage in HISTORY_FEATURE_COLS"


def history_features(patient_ids, encounters: pd.DataFrame, diagnoses: pd.DataFrame, index_date) -> pd.DataFrame:
    """HISTORY_FEATURE_COLS per patient from rows strictly before index_date (rows on or after it are ignored).

    encounters: patient_id, encounter_date, encounter_type. diagnoses: patient_id, condition, onset_date (a missing
    onset counts as before the index date, as in the n_diagnoses count). Patients without rows get 0.
    """
    idx = pd.Timestamp(index_date)
    out = pd.DataFrame(index=pd.Index(pd.Series(patient_ids).astype(str), name="patient_id"))
    e = encounters.assign(patient_id=encounters["patient_id"].astype(str),
                          encounter_date=pd.to_datetime(encounters["encounter_date"]))
    e = e[(e["encounter_date"] < idx) & (e["encounter_date"] >= idx - pd.Timedelta(days=HISTORY_DAYS))]
    out["prior_er_12m"] = (e["encounter_type"] == "er").groupby(e["patient_id"]).sum()
    out["prior_acute_12m"] = e["encounter_type"].isin(ACUTE_TYPES).groupby(e["patient_id"]).sum()
    d = diagnoses.assign(patient_id=diagnoses["patient_id"].astype(str),
                         onset_date=pd.to_datetime(diagnoses["onset_date"]))
    d = d[d["onset_date"].isna() | (d["onset_date"] < idx)]
    groups = d.assign(g=d["condition"].map(lambda c: CHARLSON_GROUPS.get(c, (None, 0))))
    # astype(bool): a patient with no diagnoses (one-patient serving) gives an empty mask that must stay a mask
    groups = groups[groups["g"].map(lambda g: g[0] is not None).astype(bool)]
    weights = groups.assign(group=groups["g"].str[0], w=groups["g"].str[1]).drop_duplicates(["patient_id", "group"])
    out["severity_index"] = weights.groupby("patient_id")["w"].sum() / CHARLSON_MAX
    return out.fillna(0).astype({"prior_er_12m": int, "prior_acute_12m": int, "severity_index": float})


_HISTORY_ENCOUNTERS_SQL = """
SELECT patient_id::text AS patient_id, encounter_date, encounter_type FROM encounters
WHERE encounter_date < CAST(:idx AS date) AND encounter_date >= CAST(:idx AS date) - :days
"""
_HISTORY_DIAGNOSES_SQL = """
SELECT patient_id::text AS patient_id, condition, onset_date FROM diagnoses
WHERE onset_date IS NULL OR onset_date < CAST(:idx AS date)
"""


def load_history(patient_ids, index_date, engine=None) -> pd.DataFrame:
    """history_features from Postgres; the queries read only rows before the index date as well."""
    from sqlalchemy import text

    if engine is None:
        from app.data.database_pg import get_sync_engine
        engine = get_sync_engine()
    with engine.connect() as conn:
        enc = pd.read_sql(text(_HISTORY_ENCOUNTERS_SQL), conn, params={"idx": index_date, "days": HISTORY_DAYS})
        dx = pd.read_sql(text(_HISTORY_DIAGNOSES_SQL), conn, params={"idx": index_date})
    return history_features(patient_ids, enc, dx, index_date)


# ━━━ FR-3.1.4 missed appointments (a candidate only; FEATURE_COLS and the live model do not use it) ━━━

# Booked visits the patient did not come to in the 90 days before the index date, from appointment_history: the
# simulated clinic (app/sim/clinic.py) writes every booked office or telehealth visit there as `attended` or
# `missed`. Only rows strictly before the index date are read. Like HISTORY_FEATURE_COLS it is not in FEATURE_COLS,
# so `python -m app.ml.train`, serving and drift are unchanged; backend/scripts/fr314_experiment.py compares it.
APPOINTMENT_FEATURE_COLS = ["missed_appts_90d"]
MISSED_APPT_DAYS = 90
assert not LEAKY_FEATURES & set(APPOINTMENT_FEATURE_COLS), "label leakage in APPOINTMENT_FEATURE_COLS"


def appointment_features(patient_ids, appointments: pd.DataFrame, index_date) -> pd.DataFrame:
    """APPOINTMENT_FEATURE_COLS per patient from rows strictly before index_date and at most MISSED_APPT_DAYS before
    it (rows on or after it are ignored). appointments: patient_id, appointment_date, status. No rows: 0."""
    idx = pd.Timestamp(index_date)
    out = pd.DataFrame(index=pd.Index(pd.Series(patient_ids).astype(str), name="patient_id"))
    a = appointments.assign(patient_id=appointments["patient_id"].astype(str),
                            appointment_date=pd.to_datetime(appointments["appointment_date"]))
    a = a[(a["appointment_date"] < idx) & (a["appointment_date"] >= idx - pd.Timedelta(days=MISSED_APPT_DAYS))]
    out["missed_appts_90d"] = (a["status"] == "missed").groupby(a["patient_id"]).sum()
    return out.fillna(0).astype({"missed_appts_90d": int})


_APPOINTMENTS_SQL = """
SELECT patient_id::text AS patient_id, appointment_date, status FROM appointment_history
WHERE appointment_date < CAST(:idx AS date) AND appointment_date >= CAST(:idx AS date) - :days
"""


def load_appointments(patient_ids, index_date, engine=None) -> pd.DataFrame:
    """appointment_features from Postgres; the query reads only rows before the index date as well. A database the
    simulated clinic never ran on has no appointment_history table: every patient then gets 0."""
    from sqlalchemy import text

    if engine is None:
        from app.data.database_pg import get_sync_engine
        engine = get_sync_engine()
    with engine.connect() as conn:
        if conn.execute(text("SELECT to_regclass('appointment_history')")).scalar() is None:
            rows = pd.DataFrame(columns=["patient_id", "appointment_date", "status"])
        else:
            rows = pd.read_sql(text(_APPOINTMENTS_SQL), conn, params={"idx": index_date, "days": MISSED_APPT_DAYS})
    return appointment_features(patient_ids, rows, index_date)


# ━━━ FR-3.1.2 / NFR-4.2.2 trend inputs (candidates only; FEATURE_COLS and the live model do not use them) ━━━

# Visits for the patient's own condition groups, seasonality, time since surgery, lab slopes and rolling vitals,
# each built only from rows dated strictly before the index date. Not in FEATURE_COLS, so `python -m app.ml.train`,
# serving and drift are unchanged; backend/scripts/retrain_candidates_experiment.py trains with them as candidates.
TREND_FEATURE_COLS = [
    "same_group_visits_12m", "index_season", "acute_same_season_last_year", "days_since_surgery",
    "hba1c_slope", "creatinine_slope",
    "sbp_30d", "sbp_60d", "sbp_90d", "hr_30d", "hr_60d", "hr_90d",
]
# A visit counts for a condition group when its chief complaint names that group; the generator's other complaints
# (vaccination, routine_checkup, acute_illness, medication_review, follow_up) name none.
CONDITION_GROUPS = {"copd": "respiratory", "asthma": "respiratory", "hypertension": "cardiovascular",
                    "atrial_fibrillation": "cardiovascular", "heart_failure": "cardiovascular",
                    "diabetes_type2": "metabolic_renal", "ckd": "metabolic_renal"}
COMPLAINT_GROUPS = {"shortness_of_breath": "respiratory", "chest_pain": "cardiovascular",
                    "lab_review": "metabolic_renal"}
# Surgery: an encounter of type `surgery` or whose chief complaint mentions surgery or post-op. No data path writes
# one today (generator, HL7 ADT and the visit form have no surgical class), so the input is the cap for everyone
# until one does.
SURGERY_TYPES = ("surgery",)
SURGERY_WORDS = ("surg", "post-op", "postop", "post_op")
SURGERY_CAP_DAYS = 730            # no surgery in the last two years reads as 730
SLOPE_LABS = {"hba1c": "hba1c_slope", "creatinine": "creatinine_slope"}
SLOPE_LAST_N = 3                  # slope over the patient's last 3 results; fewer than 2 (or one date) gives 0
ROLLING_DAYS = (30, 60, 90)
VITAL_DEFAULTS = {"systolic_bp": 120.0, "heart_rate": 75.0}   # the live avg_sbp / avg_hr defaults
assert not LEAKY_FEATURES & set(TREND_FEATURE_COLS), "label leakage in TREND_FEATURE_COLS"


def season_of(day) -> int:
    """Meteorological season of a date: 0 winter (Dec to Feb), 1 spring, 2 summer, 3 autumn."""
    return (pd.Timestamp(day).month % 12) // 3


def _slope_per_30d(g: pd.DataFrame) -> float:
    g = g.sort_values("lab_date").tail(SLOPE_LAST_N)
    days = (g["lab_date"] - g["lab_date"].min()).dt.days.to_numpy(dtype=float)
    if len(g) < 2 or np.ptp(days) == 0:
        return 0.0
    return float(np.polyfit(days, g["value"].to_numpy(dtype=float), 1)[0] * 30)


def trend_features(patient_ids, encounters: pd.DataFrame, diagnoses: pd.DataFrame, labs: pd.DataFrame,
                   vitals: pd.DataFrame, index_date) -> pd.DataFrame:
    """TREND_FEATURE_COLS per patient from rows strictly before index_date (rows on or after it are ignored).

    encounters: patient_id, encounter_date, encounter_type, chief_complaint. diagnoses: patient_id, condition,
    onset_date (missing onset counts as before). labs: patient_id, test_name, value, lab_date. vitals: patient_id,
    vital_date, systolic_bp, heart_rate.

    - same_group_visits_12m: visits in the 365 days before the index date whose chief complaint names a condition
      group the patient was diagnosed with before it (COMPLAINT_GROUPS, CONDITION_GROUPS).
    - index_season: season_of(index date). One training frame has one index date, so it is the same for every
      patient there; it can only matter across retrains run in different seasons.
    - acute_same_season_last_year: ER, inpatient or urgent care visits in the same 90 days one year earlier
      ([index - 365, index - 275)), the label window's season last year.
    - days_since_surgery: days since the latest surgical encounter, capped at SURGERY_CAP_DAYS (none: the cap).
    - hba1c_slope, creatinine_slope: least-squares slope per 30 days over the last 3 results (0 with fewer than 2).
    - sbp_/hr_30d, 60d, 90d: mean in the N days before the index date; no reading in the window falls back to the
      patient's mean over all earlier readings, then to the live defaults (120, 75).
    """
    idx = pd.Timestamp(index_date)
    ids = pd.Index(pd.Series(patient_ids).astype(str), name="patient_id")
    out = pd.DataFrame(index=ids)

    e = encounters.assign(patient_id=encounters["patient_id"].astype(str),
                          encounter_date=pd.to_datetime(encounters["encounter_date"]))
    e = e[e["encounter_date"] < idx]
    d = diagnoses.assign(patient_id=diagnoses["patient_id"].astype(str),
                         onset_date=pd.to_datetime(diagnoses["onset_date"]))
    d = d[d["onset_date"].isna() | (d["onset_date"] < idx)]
    d_group = d["condition"].map(CONDITION_GROUPS)
    held = set(zip(d.loc[d_group.notna(), "patient_id"], d_group.dropna(), strict=True))
    last_year = e[e["encounter_date"] >= idx - pd.Timedelta(days=HISTORY_DAYS)]
    group = last_year["chief_complaint"].map(COMPLAINT_GROUPS)
    same = pd.Series([isinstance(g, str) and (p, g) in held for p, g in zip(last_year["patient_id"], group,
                                                                              strict=True)],
                     index=last_year.index, dtype=bool)
    out["same_group_visits_12m"] = last_year[same].groupby("patient_id").size()
    out["index_season"] = season_of(idx)
    season = e[(e["encounter_date"] >= idx - pd.Timedelta(days=365)) & (e["encounter_date"] < idx - pd.Timedelta(days=275))]
    out["acute_same_season_last_year"] = season["encounter_type"].isin(ACUTE_TYPES).groupby(season["patient_id"]).sum()
    complaint = e["chief_complaint"].fillna("").str.lower()
    surg = e[e["encounter_type"].isin(SURGERY_TYPES) | complaint.map(lambda c: any(w in c for w in SURGERY_WORDS))]
    since = (idx - surg.groupby("patient_id")["encounter_date"].max()).dt.days
    out["days_since_surgery"] = since.clip(upper=SURGERY_CAP_DAYS)

    lab = labs.assign(patient_id=labs["patient_id"].astype(str), lab_date=pd.to_datetime(labs["lab_date"]))
    lab = lab[(lab["lab_date"] < idx) & lab["value"].notna()]
    for test_name, col in SLOPE_LABS.items():
        rows = lab[lab["test_name"] == test_name]
        out[col] = (rows.groupby("patient_id")[["lab_date", "value"]].apply(_slope_per_30d)
                    if len(rows) else pd.Series(dtype=float))

    v = vitals.assign(patient_id=vitals["patient_id"].astype(str), vital_date=pd.to_datetime(vitals["vital_date"]))
    v = v[v["vital_date"] < idx]
    for src, prefix in (("systolic_bp", "sbp"), ("heart_rate", "hr")):
        overall = v.groupby("patient_id")[src].mean().reindex(ids).fillna(VITAL_DEFAULTS[src])
        for days in ROLLING_DAYS:
            w = v[v["vital_date"] >= idx - pd.Timedelta(days=days)]
            out[f"{prefix}_{days}d"] = w.groupby("patient_id")[src].mean().reindex(ids).fillna(overall)

    out = out.reindex(columns=TREND_FEATURE_COLS)
    out["days_since_surgery"] = out["days_since_surgery"].fillna(SURGERY_CAP_DAYS)
    return out.fillna(0).astype(float)


_TREND_ENCOUNTERS_SQL = """
SELECT patient_id::text AS patient_id, encounter_date, encounter_type, chief_complaint FROM encounters
WHERE encounter_date < CAST(:idx AS date) AND encounter_date >= CAST(:idx AS date) - :days
"""
_TREND_LABS_SQL = """
SELECT patient_id::text AS patient_id, test_name, value, lab_date FROM lab_results
WHERE lab_date < CAST(:idx AS date) AND test_name IN ('hba1c', 'creatinine')
"""
_TREND_VITALS_SQL = """
SELECT patient_id::text AS patient_id, vital_date, systolic_bp, heart_rate FROM vitals
WHERE vital_date < CAST(:idx AS date)
"""


def load_trends(patient_ids, index_date, engine=None) -> pd.DataFrame:
    """trend_features from Postgres; every query reads only rows before the index date as well."""
    from sqlalchemy import text

    if engine is None:
        from app.data.database_pg import get_sync_engine
        engine = get_sync_engine()
    with engine.connect() as conn:
        enc = pd.read_sql(text(_TREND_ENCOUNTERS_SQL), conn,
                          params={"idx": index_date, "days": max(SURGERY_CAP_DAYS, HISTORY_DAYS)})
        dx = pd.read_sql(text(_HISTORY_DIAGNOSES_SQL), conn, params={"idx": index_date})
        labs = pd.read_sql(text(_TREND_LABS_SQL), conn, params={"idx": index_date})
        vit = pd.read_sql(text(_TREND_VITALS_SQL), conn, params={"idx": index_date})
    return trend_features(patient_ids, enc, dx, labs, vit, index_date)


# ━━━ Servable inputs: the live 17 plus every candidate input, computed the same way at serving time ━━━

# Serving (database_pg.get_patient_features for one patient, drift.load_live / load_labelled for the population, so
# the nightly batch scorer and the drift check as well) can compute all 33, so a model trained on any of them can be
# served; it adds the 16 candidates whenever a served model reads one (database_pg.serve_candidate_inputs). The live
# model reads FEATURE_COLS only.
CANDIDATE_INPUT_COLS = HISTORY_FEATURE_COLS + APPOINTMENT_FEATURE_COLS + TREND_FEATURE_COLS
SERVING_INPUT_COLS = FEATURE_COLS + CANDIDATE_INPUT_COLS
assert len(set(SERVING_INPUT_COLS)) == len(SERVING_INPUT_COLS) == 33, "a servable input is listed twice"
# The queries behind the candidate inputs, as {name: (sql, extra params)}; serving runs the same ones for one patient.
# One encounter read serves both builders: history_features keeps only its own 365 days of it.
CANDIDATE_INPUT_SQL = {
    "encounters": (_TREND_ENCOUNTERS_SQL, {"days": max(SURGERY_CAP_DAYS, HISTORY_DAYS)}),
    "diagnoses": (_HISTORY_DIAGNOSES_SQL, {}),
    "appointments": (_APPOINTMENTS_SQL, {"days": MISSED_APPT_DAYS}),
    "labs": (_TREND_LABS_SQL, {}),
    "vitals": (_TREND_VITALS_SQL, {}),
}


def candidate_inputs(patient_ids, encounters: pd.DataFrame, diagnoses: pd.DataFrame, appointments: pd.DataFrame,
                     labs: pd.DataFrame, vitals: pd.DataFrame, index_date) -> pd.DataFrame:
    """CANDIDATE_INPUT_COLS per patient (float) from the rows the CANDIDATE_INPUT_SQL queries return, through the
    same builders training uses (history_features, appointment_features, trend_features). Rows on or after
    index_date are ignored."""
    out = pd.concat([history_features(patient_ids, encounters, diagnoses, index_date),
                     appointment_features(patient_ids, appointments, index_date),
                     trend_features(patient_ids, encounters, diagnoses, labs, vitals, index_date)], axis=1)
    return out[CANDIDATE_INPUT_COLS].astype(float)


def with_candidate_inputs(df: pd.DataFrame, index_date, engine=None) -> pd.DataFrame:
    """df (one row per patient_id) with CANDIDATE_INPUT_COLS added from load_history, load_appointments and
    load_trends at index_date, as the candidate experiments build them. Row order and every other column are
    unchanged."""
    if df.empty:
        return df.assign(**{c: pd.Series(dtype=float) for c in CANDIDATE_INPUT_COLS})
    out = df
    for load in (load_history, load_appointments, load_trends):
        out = out.merge(load(df["patient_id"], index_date, engine), left_on="patient_id", right_index=True,
                        how="left")
    out.index = df.index
    out[CANDIDATE_INPUT_COLS] = out[CANDIDATE_INPUT_COLS].astype(float).fillna(0)
    return out


def load_memory(n: int = 2000, seed: int = SEED) -> tuple[pd.DataFrame, dict]:
    """Tiny in-memory synthetic cohort with a known logistic signal (for tests)."""
    rng = np.random.default_rng(seed)
    adh = np.clip(rng.normal(75, 15, n), 0, 100)
    df = pd.DataFrame({
        "patient_id": [f"mem-{i:06d}" for i in range(n)],
        "patient_time": pd.Timestamp("2021-01-01") + pd.to_timedelta(rng.integers(0, 4 * 365, n), unit="D"),
        "age": rng.integers(18, 93, n),
        "gender_m": rng.integers(0, 2, n),
        "bmi": np.clip(rng.normal(28.5, 6, n), 16, 55).round(1),
        "smoker": (rng.random(n) < 0.18).astype(int),
        "n_sdoh_risks": rng.choice([0, 1, 2, 3], n, p=[0.4, 0.3, 0.2, 0.1]),
        "n_diagnoses": rng.poisson(1.5, n),
        "n_active_meds": rng.poisson(2.0, n),
        "adherence_rate_90d": adh.round(1),
        "adherence_rate_1y_ago": np.clip(adh + rng.normal(5, 8, n), 0, 100).round(1),
        "avg_response_latency": np.clip(rng.exponential(25, n), 1, 180).round(1),
        "avg_sbp": np.clip(rng.normal(130, 14, n), 90, 200).round(1),
        "avg_hr": np.clip(rng.normal(75, 10, n), 50, 120).round(1),
    })
    ins = rng.choice(["medicaid", "medicare", "private", "uninsured"], n, p=[0.21, 0.18, 0.52, 0.09])
    for k in ("medicaid", "medicare", "private", "uninsured"):
        df[f"insurance_{k}"] = (ins == k).astype(int)
    df["adherence_archetype"] = np.where(adh >= 85, "good", np.where(adh >= 65, "moderate", "poor"))
    df["adherence_trend"] = df["adherence_rate_90d"] - df["adherence_rate_1y_ago"]
    base = (3.0 * (1 - df.adherence_rate_90d / 100) + 0.5 * df.n_diagnoses / 2 + 0.7 * df.smoker
            + 0.4 * df.n_sdoh_risks / 2 + 0.03 * np.maximum(0, df.age - 50) + 0.5 * df.insurance_uninsured)
    for target, intercept in (("er_visit_30d", -3.2), ("care_need_90d", -2.2), ("care_need_30d", -3.4)):
        p = 1 / (1 + np.exp(-(intercept + base + rng.normal(0, 0.3, n))))
        df[target] = (rng.random(n) < p).astype(int)
    return df, {"source": "memory", "patient_time": "synthetic enrolment date", "n_requested": n, "seed": seed}


# ━━━ Split ━━━

# What it does: orders patients by time and cuts train / calibration / test, oldest first.
# Catch it: "Your model hit AUC 1.0 on a random split. How do you split so the test set looks like the future?"
# Card: docs/cards/time-split.md
def time_split(df: pd.DataFrame, fractions=SPLIT) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Oldest patients train, the next slice calibrates, the newest are the test set."""
    # STEP: sort by patient time; patient_id breaks ties so the cut is reproducible
    d = df.sort_values(["patient_time", "patient_id"]).reset_index(drop=True)
    # STEP: count patients once, after sorting
    n = len(d)
    # STEP: first cut point, end of the 70% train slice
    a = int(round(n * fractions[0]))
    # STEP: second cut point, end of the 10% calibration slice
    b = int(round(n * (fractions[0] + fractions[1])))
    # RETURN: three disjoint slices, newest patients last (the test set)
    return d.iloc[:a], d.iloc[a:b], d.iloc[b:]


def _slice_info(s: pd.DataFrame) -> dict:
    return {"n": len(s), "from": str(s["patient_time"].min())[:10], "to": str(s["patient_time"].max())[:10]}


# ━━━ Models ━━━

def fit_candidates(X: pd.DataFrame, y: pd.Series, sample_weight=None, stacked: bool = False) -> dict[str, RiskModel]:
    """sample_weight is None (every row counts 1) unless PC-F6 override rows were added (app/ml/feedback.py).
    stacked (TRAIN_STACKED_CANDIDATE): add the NFR-4.1.3 stacked meta-learner (fit_stacked) over these fits, last, so
    a tie on the calibration slice still goes to a simpler candidate. Left out when the slice has fewer than 2
    positives or 2 negatives, where its out-of-fold weights cannot be fitted."""
    if sample_weight is None:
        pos = max(int(y.sum()), 1)
        scale = max(1.0, (len(y) - pos) / pos)
    else:  # class balance by weight, so a soft override row counts as much as its weight says
        w = np.asarray(sample_weight, dtype=float)
        pos = max(float(w[np.asarray(y) == 1].sum()), 1e-9)
        scale = max(1.0, float(w[np.asarray(y) == 0].sum()) / pos)
    fit = {} if sample_weight is None else {"sample_weight": np.asarray(sample_weight, dtype=float)}
    # unweighted: a balanced logistic baseline scores near 50% for an average patient, which reads as
    # an inflated probability whenever calibration is skipped (rare targets such as er_visit_30d)
    logreg = Pipeline([("scale", StandardScaler()),
                       ("clf", LogisticRegression(max_iter=2000))]).fit(
        X, y, **({"clf__sample_weight": fit["sample_weight"]} if fit else {}))
    xgbm = xgb.XGBClassifier(n_estimators=200, max_depth=4, learning_rate=0.05, subsample=0.8,
                             colsample_bytree=0.8, scale_pos_weight=scale, eval_metric="logloss",
                             random_state=SEED, n_jobs=2).fit(X, y, **fit)
    lgbm = lgb.LGBMClassifier(n_estimators=200, max_depth=4, learning_rate=0.05, subsample=0.8,
                              subsample_freq=1, colsample_bytree=0.8, scale_pos_weight=scale,
                              random_state=SEED, n_jobs=2, verbose=-1).fit(X, y, **fit)
    cols = list(X.columns)
    out = {
        "logreg": RiskModel("logreg", cols, logreg=logreg),
        "xgboost": RiskModel("xgboost", cols, xgb=xgbm),
        "lightgbm": RiskModel("lightgbm", cols, lgb=lgbm),
        "ensemble": RiskModel("ensemble", cols, xgb=xgbm, lgb=lgbm),
    }
    if stacked:
        labels = np.asarray(y).astype(int)
        if min(int(labels.sum()), int(len(labels) - labels.sum())) >= 2:
            out["stacked"] = fit_stacked(X, y, candidates=out, sample_weight=sample_weight)
    return out


# NFR-4.1.3 stacked meta-learner (a candidate; fit_candidates adds it only with TRAIN_STACKED_CANDIDATE). The weights
# say how far each member's log-odds predicted outcomes it had not seen: a logistic regression on the members'
# out-of-fold log-odds from STACK_FOLDS folds of the training slice. The calibration slice is not used, so it stays
# clean for choosing between candidates and for calibration, as in live training.
STACK_FOLDS = 5


def fit_stacked(X: pd.DataFrame, y: pd.Series, candidates: dict[str, RiskModel] | None = None,
                sample_weight=None) -> RiskModel:
    """A stacked RiskModel over STACK_MEMBERS. `candidates`: fit_candidates(X, y) already fitted on the whole
    training slice (fitted here when None); those fits are the members, and the out-of-fold refits only set the
    weights. sample_weight (PC-F6 override rows): the out-of-fold refits and the meta-learner use it as well."""
    y = pd.Series(np.asarray(y).astype(int), index=X.index)
    w = None if sample_weight is None else np.asarray(sample_weight, dtype=float)
    candidates = candidates or fit_candidates(X, y, sample_weight=w)
    oof = np.zeros((len(y), len(STACK_MEMBERS)))
    folds = StratifiedKFold(n_splits=min(STACK_FOLDS, int(y.sum()), int(len(y) - y.sum())), shuffle=True,
                            random_state=SEED)
    for tr_idx, va_idx in folds.split(X, y):
        fold = fit_candidates(X.iloc[tr_idx], y.iloc[tr_idx], sample_weight=None if w is None else w[tr_idx])
        oof[va_idx] = np.column_stack([fold[n].margin(X.iloc[va_idx]) for n in STACK_MEMBERS])
    meta = LogisticRegression(max_iter=1000).fit(oof, y, **({} if w is None else {"sample_weight": w}))
    stack = {"weights": {n: round(float(w), 6) for n, w in zip(STACK_MEMBERS, meta.coef_[0], strict=True)},
             "intercept": round(float(meta.intercept_[0]), 6), "fitted_on": f"{folds.get_n_splits()}-fold "
             "out-of-fold log-odds on the training slice"}
    first = candidates[STACK_MEMBERS[0]]
    return RiskModel("stacked", list(X.columns), logreg=first.logreg, xgb=candidates["xgboost"].xgb,
                     lgb=candidates["lightgbm"].lgb, stack=stack)


def _safe_auc(y, p, fn):
    return round(float(fn(y, p)), 4) if len(set(np.asarray(y).tolist())) == 2 else None


def best_f1_threshold(y, p) -> float:
    """Threshold that maximises F1 on the given (calibration) slice."""
    y, p = np.asarray(y), np.asarray(p)
    if y.sum() == 0:
        return 0.5
    best_t, best_f1 = 0.5, -1.0
    for t in np.unique(np.round(p, 4)):
        f1 = f1_score(y, (p >= t).astype(int), zero_division=0)
        if f1 > best_f1:
            best_t, best_f1 = float(t), f1
    return round(best_t, 4)


def threshold_metrics(y, p, t) -> dict:
    pred = (np.asarray(p) >= t).astype(int)
    return {"threshold": round(float(t), 4),
            "precision": round(float(precision_score(y, pred, zero_division=0)), 4),
            "recall": round(float(recall_score(y, pred, zero_division=0)), 4),
            "f1": round(float(f1_score(y, pred, zero_division=0)), 4)}


def score_metrics(y, p) -> dict:
    return {"roc_auc": _safe_auc(y, p, roc_auc_score),
            "pr_auc": _safe_auc(y, p, average_precision_score),
            "brier": round(float(brier_score_loss(y, p)), 4) if len(y) else None}


def reliability(y, p, bins: int = 10) -> tuple[list[dict], float | None]:
    """Equal-width bins: mean predicted vs observed rate, plus expected calibration error."""
    y, p = np.asarray(y), np.asarray(p)
    if not len(y):
        return [], None
    edges = np.linspace(0, 1, bins + 1)
    idx = np.clip(np.digitize(p, edges[1:-1]), 0, bins - 1)
    rows, ece = [], 0.0
    for b in range(bins):
        m = idx == b
        if not m.any():
            continue
        mean_p, obs = float(p[m].mean()), float(y[m].mean())
        ece += m.sum() / len(y) * abs(mean_p - obs)
        rows.append({"bin": f"{edges[b]:.1f}-{edges[b + 1]:.1f}", "n": int(m.sum()),
                     "mean_predicted": round(mean_p, 4), "observed_rate": round(obs, 4)})
    return rows, round(ece, 4)


FAIRNESS_GROUP = "adherence_archetype"
MIN_GROUP_POSITIVES = 5


def fairness_by_group(groups, y, p, threshold, by: str = FAIRNESS_GROUP) -> dict:
    """PC-F7: test-slice rates per group at the chosen threshold. Small groups are marked, not hidden."""
    df = pd.DataFrame({"g": np.asarray(groups), "y": np.asarray(y), "p": np.asarray(p)})
    df["flag"] = (df.p >= threshold).astype(int)
    rows = []
    for g, d in df.groupby("g", sort=True):
        pos, neg = int(d.y.sum()), int(len(d) - d.y.sum())
        rows.append({
            "group": str(g), "n": len(d), "positives": pos,
            "observed_rate": round(float(d.y.mean()), 4), "mean_predicted": round(float(d.p.mean()), 4),
            "flagged_rate": round(float(d.flag.mean()), 4),
            "recall": round(float(d.flag[d.y == 1].mean()), 4) if pos else None,
            "false_positive_rate": round(float(d.flag[d.y == 0].mean()), 4) if neg else None,
            "roc_auc": _safe_auc(d.y, d.p, roc_auc_score),
            "enough_data": pos >= MIN_GROUP_POSITIVES and neg >= MIN_GROUP_POSITIVES,
        })
    return {"by": by, "slice": "test", "threshold": round(float(threshold), 4),
            "min_positives_for_rates": MIN_GROUP_POSITIVES, "groups": rows}


# NFR-4.1.5 bias audit: reporting only. It reads the test slice after the model, its calibration and its threshold
# are fixed, and nothing in training reads it back, so it cannot change selection, thresholds or the model.
BIAS_AUC_GAP = 0.05              # an AUC gap above this between two groups calls for a bias review
MIN_GROUP_FOR_AUC = 20           # positives and negatives each before a group's AUC counts as stable
AGE_BANDS = ((0, 45, "under 45"), (45, 65, "45 to 64"), (65, 80, "65 to 79"), (80, 200, "80 and over"))
INSURANCE_COLS = ("insurance_medicaid", "insurance_medicare", "insurance_private", "insurance_uninsured")


def demographic_groups(df: pd.DataFrame) -> dict[str, pd.Series]:
    """The audit's groupings, from columns the frame already has: archetype, age band, gender, insurance type.

    Gender comes from the model's gender_m column, so the groups are "M" and "not M" (female or not recorded).
    Insurance comes from the one-hot columns; a row with none of them is "employer, other or not recorded".
    """
    out = {}
    if FAIRNESS_GROUP in df.columns:
        out[FAIRNESS_GROUP] = df[FAIRNESS_GROUP].astype(str)
    if "age" in df.columns:
        age = pd.to_numeric(df["age"], errors="coerce")
        band = pd.Series("age unknown", index=df.index)
        for lo, hi, label in AGE_BANDS:
            band[(age >= lo) & (age < hi)] = label
        out["age_band"] = band
    if "gender_m" in df.columns:
        out["gender"] = np.where(pd.to_numeric(df["gender_m"], errors="coerce") == 1, "M",
                                 "not M (female or not recorded)")
        out["gender"] = pd.Series(out["gender"], index=df.index)
    if all(c in df.columns for c in INSURANCE_COLS):
        ins = pd.Series("employer, other or not recorded", index=df.index)
        for c in INSURANCE_COLS:
            ins[pd.to_numeric(df[c], errors="coerce") == 1] = c.removeprefix("insurance_")
        out["insurance_type"] = ins
    return out


def auc_disparities(groups: list[dict], max_gap: float = BIAS_AUC_GAP,
                    min_cases: int = MIN_GROUP_FOR_AUC) -> dict:
    """Every pair of groups with a stable AUC, its gap and whether it is above `max_gap`; small groups named."""
    stable = [g for g in groups if g["roc_auc"] is not None and g["positives"] >= min_cases
              and g["n"] - g["positives"] >= min_cases]
    pairs = []
    for i, a in enumerate(stable):
        for b in stable[i + 1:]:
            gap = round(abs(a["roc_auc"] - b["roc_auc"]), 4)
            pairs.append({"groups": [a["group"], b["group"]], "auc": [a["roc_auc"], b["roc_auc"]], "gap": gap,
                          "flagged": gap > max_gap})
    pairs.sort(key=lambda x: -x["gap"])
    return {"pairs": pairs, "flagged": [p for p in pairs if p["flagged"]],
            "too_small": sorted(g["group"] for g in groups if g not in stable)}


# Race and ethnicity (patients.race, patients.ethnicity) are bias-audit groups only: never model inputs, and not in
# demographic_groups, which the retrain promotion gate (app.ml.retrain) also reads, so the gate is unchanged.
AUDIT_ONLY_COLS = ("race", "ethnicity")


MIN_CELL = 11   # race and ethnicity groups smaller than this show no counts or rates (small-cell suppression)
SUPPRESSED_FIELDS = ("n", "positives", "observed_rate", "mean_predicted", "flagged_rate", "recall",
                     "false_positive_rate", "roc_auc")


def _suppress_small_cells(groups: list[dict]) -> None:
    """A race or ethnicity group under MIN_CELL patients keeps its name only, marked "fewer than 11". Such a group is
    already too small for a stable AUC (MIN_GROUP_FOR_AUC), so no flagged pair is affected."""
    for g in groups:
        if g["n"] < MIN_CELL:
            g.update({k: None for k in SUPPRESSED_FIELDS})
            g["suppressed"] = f"fewer than {MIN_CELL}"


def audit_only_groups(df: pd.DataFrame) -> dict[str, pd.Series]:
    """Race and ethnicity groups when the frame has the columns (the Postgres training frame does); a missing or
    empty value is "not recorded"."""
    out = {}
    for c in AUDIT_ONLY_COLS:
        if c in df.columns:
            v = df[c].astype("string").str.strip().fillna("")
            out[c] = v.mask(v == "", "not recorded").astype(str)
    return out


# Research seed (FairPlay, CSCW 2025; "Your Model Is Unfair, Are You Even Aware?", 2025): per dimension, the selection
# rate (demographic parity) and the true positive rate (equal opportunity) at the target's threshold, read from the
# group rows above (flagged_rate and recall). Reporting only, like the rest of the audit.
PARITY_MAX_GAP = BIAS_AUC_GAP      # the same 0.05 as NFR-4.1.5
MIN_POSITIVES_FOR_PARITY = 30      # a group with fewer positives shows "too few cases", not a rate
PARITY_RATES = {"selection_rate": "flagged_rate", "true_positive_rate": "recall"}


def parity_gaps(groups: list[dict], max_gap: float = PARITY_MAX_GAP,
                min_positives: int = MIN_POSITIVES_FOR_PARITY) -> dict:
    """Selection rate and true positive rate per group, and per rate the largest gap between groups with at least
    `min_positives` positives, flagged when it is above `max_gap`. A gap needs two such groups, otherwise it is None."""
    rows = []
    for g in groups:
        enough = (g.get("positives") or 0) >= min_positives
        rows.append({"group": g["group"], "enough_cases": enough,
                     **{k: (g.get(src) if enough else None) for k, src in PARITY_RATES.items()},
                     **({} if enough else {"note": "too few cases"})})
    out = {"min_positives": min_positives, "max_gap": max_gap, "groups": rows}
    for k in PARITY_RATES:
        vals = [(r[k], r["group"]) for r in rows if r[k] is not None]
        if len(vals) < 2:
            out[f"{k}_gap"] = None
            continue
        (lo, lo_g), (hi, hi_g) = min(vals), max(vals)
        gap = round(hi - lo, 4)
        out[f"{k}_gap"] = {"gap": gap, "highest": hi_g, "lowest": lo_g, "flagged": gap > max_gap}
    return out


def bias_audit(test: pd.DataFrame, y, p, threshold) -> dict:
    """NFR-4.1.5: per-group rates and AUC by archetype, age band, gender, insurance type and, when the frame has
    them, race and ethnicity on the test slice, with every pair of stable groups whose AUC differs by more than
    BIAS_AUC_GAP flagged for a bias remediation review (review_flags says which, in words)."""
    dims = {}
    for name, groups in {**demographic_groups(test), **audit_only_groups(test)}.items():
        report = fairness_by_group(groups, y, p, threshold, by=name)
        for g in report["groups"]:
            g["auc_stable"] = (g["roc_auc"] is not None and g["positives"] >= MIN_GROUP_FOR_AUC
                               and g["n"] - g["positives"] >= MIN_GROUP_FOR_AUC)
        dims[name] = {**report, **auc_disparities(report["groups"])}
        if name != FAIRNESS_GROUP:   # the archetype is a behaviour group, not a demographic one
            dims[name]["parity"] = parity_gaps(report["groups"])
        if name in AUDIT_ONLY_COLS:
            _suppress_small_cells(dims[name]["groups"])
    flags = [f"{name}: {pair['groups'][0]} vs {pair['groups'][1]} AUC gap {pair['gap']:.4f} is above "
             f"{BIAS_AUC_GAP}, review needed" for name, d in dims.items() for pair in d["flagged"]]
    parity_flags = [f"{name}: {k.replace('_', ' ')} gap {g['gap']:.4f} between {g['highest']} and {g['lowest']} "
                    f"is above {PARITY_MAX_GAP}" for name, d in dims.items() for k in PARITY_RATES
                    if (g := d.get("parity", {}).get(f"{k}_gap")) and g["flagged"]]
    return {"slice": "test", "threshold": round(float(threshold), 4), "max_auc_gap": BIAS_AUC_GAP,
            "min_cases_for_stable_auc": MIN_GROUP_FOR_AUC, "dimensions": dims,
            "parity_flags": parity_flags,
            "review_needed": bool(flags), "review_flags": flags,
            "race_ethnicity": ("reported" if any(c in dims for c in AUDIT_ONLY_COLS)
                               else "not in this frame (no race or ethnicity column)"),
            "note": "Reporting only: computed after the model, calibration and threshold were chosen."}


def _fit_calibrator(method, raw, y):
    if method == "isotonic":
        return IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0).fit(raw, y)
    logit = np.log(np.clip(raw, 1e-6, 1 - 1e-6) / np.clip(1 - raw, 1e-6, 1)).reshape(-1, 1)
    return LogisticRegression(max_iter=1000).fit(logit, y)


# What it does: fits isotonic or sigmoid calibration on the calibration slice only, or refuses.
# Catch it: "Your model says 30% risk. How do you make 30% mean 30 in 100, without touching the test set?"
# Card: docs/cards/calibration.md
def fit_calibration(model: RiskModel, X_cal, y_cal) -> dict:
    """PC-F13: choose isotonic or sigmoid by 5-fold CV Brier inside the calibration
    slice, refit the winner on the whole slice. The test slice is never touched."""
    y_cal = np.asarray(y_cal)
    pos, neg = int(y_cal.sum()), int(len(y_cal) - y_cal.sum())
    # DECISION: enough of each class to calibrate? if not, skip and say why
    if min(pos, neg) < MIN_CLASS_FOR_CALIBRATION:
        return {"status": "skipped", "reason": f"calibration slice has {pos} positives and {neg} negatives; "
                f"need {MIN_CLASS_FOR_CALIBRATION} of each", "method": None}
    # STEP: uncalibrated scores on the calibration slice
    raw = model.raw_proba(X_cal)
    folds = StratifiedKFold(n_splits=min(5, pos, neg), shuffle=True, random_state=SEED)
    cv = {}
    # LOOP: each method, fit on 4 folds and score Brier on the 5th
    for method in ("isotonic", "sigmoid"):
        losses = []
        for tr, va in folds.split(raw.reshape(-1, 1), y_cal):
            probe = RiskModel(model.algorithm, model.feature_cols)
            probe.calibrator = (method, _fit_calibrator(method, raw[tr], y_cal[tr]))
            losses.append(brier_score_loss(y_cal[va], probe.calibrate(raw[va])))
        cv[method] = round(float(np.mean(losses)), 5)
    uncal = round(float(brier_score_loss(y_cal, raw)), 5)
    # DECISION: the lower cross-validated Brier wins
    method = min(cv, key=cv.get)
    # STEP: refit the winner on the whole calibration slice
    model.calibrator = (method, _fit_calibrator(method, raw, y_cal))
    # RETURN: what was chosen and why, for metrics.json
    return {"status": "applied", "method": method, "cv_brier": cv, "uncalibrated_brier_on_calibration": uncal,
            "chosen_on": "calibration slice (5-fold CV Brier)"}


def prior_shift(model: RiskModel, X_train, y_train) -> dict:
    """When calibration is skipped, shift the log-odds by a constant so the mean score on the
    train slice equals the train base rate. Undoes class weighting (scale_pos_weight) in the
    trees; ranking, AUC and SHAP directions are unchanged."""
    margin = model.margin(X_train)
    rate = float(np.mean(y_train))
    lo, hi = -20.0, 20.0
    # LOOP: bisection; mean sigmoid(margin + offset) grows with offset
    for _ in range(60):
        mid = (lo + hi) / 2
        if _sigmoid_mean(margin, mid) < rate:
            lo = mid
        else:
            hi = mid
    model.margin_offset = round((lo + hi) / 2, 6)
    return {"offset": model.margin_offset, "train_base_rate": round(rate, 4),
            "train_mean_score": round(_sigmoid_mean(margin, model.margin_offset), 4)}


def _sigmoid_mean(margin, offset) -> float:
    return float(np.mean(1 / (1 + np.exp(-(np.asarray(margin) + offset)))))


# What it does: trains one target end to end: candidates, selection, calibration, threshold, one test report.
# Catch it: "Where do you pick the model and the threshold so your test numbers stay honest?"
# Card: docs/cards/train-target.md
def train_target(target, train, cal, test, extra: pd.DataFrame | None = None,
                 feature_cols: list[str] | None = None, stacked: bool = False) -> tuple[RiskModel | None, dict]:
    """extra: PC-F6 label rows for this target (feedback.override_labels), already without held-out patients.
    They join the fit on the train slice only; everything after the fit reads observed outcomes.
    feature_cols: the model's inputs, FEATURE_COLS when None (SERVING_INPUT_COLS with TRAIN_SERVING_INPUTS).
    stacked: the stacked meta-learner joins the candidates (TRAIN_STACKED_CANDIDATE); selection is unchanged."""
    cols = FEATURE_COLS if feature_cols is None else list(feature_cols)
    Xtr, Xcal, Xte = train[cols], cal[cols], test[cols]
    ytr, ycal, yte = train[target].astype(int), cal[target].astype(int), test[target].astype(int)
    info = {"positive_rate": {"train": round(float(ytr.mean()), 4), "calibration": round(float(ycal.mean()), 4),
                              "test": round(float(yte.mean()), 4)},
            "positives": {"train": int(ytr.sum()), "calibration": int(ycal.sum()), "test": int(yte.sum())}}
    if ytr.nunique() < 2:
        info["skipped"] = "training slice has a single class"
        return None, info

    # STEP: fit the baseline and the tree models on the train slice only (plus any override label rows)
    if extra is None or extra.empty:
        candidates = fit_candidates(Xtr, ytr, stacked=stacked)
    else:
        src = extra["label_source"]
        info["override_labels"] = {
            "rows": len(extra), "override_rows": int((src == "override").sum()),
            "outcome_rows": int((src == "outcome").sum()),
            "override_patients": int(extra.loc[src == "override", "patient_id"].nunique()),
            "weight_sum": round(float(extra["weight"].sum()), 4), "used_in": "train-slice fit only"}
        candidates = fit_candidates(
            pd.concat([Xtr, extra[cols].astype(float)], ignore_index=True),
            pd.concat([ytr, extra["label"].astype(int)], ignore_index=True),
            sample_weight=np.concatenate([np.ones(len(Xtr)), extra["weight"].to_numpy(dtype=float)]), stacked=stacked)
    table = {}
    # LOOP: score every candidate on calibration (for choosing) and test (for the report)
    for name, m in candidates.items():
        p_cal, p_te = m.raw_proba(Xcal), m.raw_proba(Xte)
        t = best_f1_threshold(ycal, p_cal)
        table[name] = {"calibration": score_metrics(ycal, p_cal),
                       "test": {**score_metrics(yte, p_te), **threshold_metrics(yte, p_te, t)}}
    info["candidates"] = table

    # selection uses the calibration slice only; ties go to the simpler model (dict order)
    def cal_auc(name):
        a = table[name]["calibration"]["roc_auc"]
        return -1 if a is None else a
    # DECISION: best ROC-AUC on the calibration slice; test numbers play no part
    selected = max(candidates, key=cal_auc)
    model = candidates[selected]
    info["selected"] = selected
    info["selected_by"] = "ROC-AUC on the calibration slice"
    if all(table[n]["calibration"]["roc_auc"] is None for n in table):
        info["selected_by"] = "calibration slice has one class; fell back to the logistic baseline"

    # STEP: calibration and the F1 threshold, both from the calibration slice; without a
    # calibrator, scores are not probabilities, so pin them to the base rate and say so
    info["calibration"] = fit_calibration(model, Xcal, ycal)
    applied = info["calibration"]["status"] == "applied"
    if not applied:
        info["calibration"]["prior_shift"] = prior_shift(model, Xtr, ytr)
    info["calibrated"] = applied
    p_cal = model.predict_proba(Xcal)[:, 1]
    model.threshold = best_f1_threshold(ycal, p_cal)
    info["threshold"] = {"value": model.threshold, "rule": "max F1", "chosen_on": "calibration slice",
                         "valid": bool(ycal.sum() > 0)}

    # STEP: one look at the untouched test slice
    raw_te, p_te = model.raw_proba(Xte), model.predict_proba(Xte)[:, 1]
    rel_raw, ece_raw = reliability(yte, raw_te)
    rel_cal, ece_cal = reliability(yte, p_te)
    test_m = {**score_metrics(yte, p_te), **threshold_metrics(yte, p_te, model.threshold),
              "f1_at_0_5": threshold_metrics(yte, p_te, 0.5)["f1"],
              "brier_uncalibrated": round(float(brier_score_loss(yte, raw_te)), 4),
              "ece_uncalibrated": ece_raw, "ece": ece_cal,
              "reliability": rel_cal if model.calibrator else rel_raw}
    test_m["calibrated_metrics_valid"] = bool(applied and ece_cal is not None and ece_raw is not None
                                              and ece_cal <= ece_raw)
    if applied and not test_m["calibrated_metrics_valid"]:
        info["calibration"]["note"] = "calibration did not lower test ECE; calibrated metrics are not claimed"
    # FR-3.1.3 calibrated range (app/ml/venn_abers.py): keep the calibration slice's raw scores and outcomes on the
    # model, and report the mean range width on the test slice. Reporting only: nothing above reads it.
    if applied:
        model.venn_abers = venn_abers.fit(model.raw_proba(Xcal), ycal)
        test_m["calibrated_range"] = {"mean_width": venn_abers.mean_width(model.venn_abers, raw_te),
                                      "n": min(len(Xte), venn_abers.MAX_WIDTH_SAMPLE), "method": venn_abers.METHOD}
    else:
        test_m["calibrated_range"] = None
    # CBPE reference (app/ml/drift.py): the label-free estimate on the test slice's own scores and its bias, stored
    # for a later comparison; only for scores CBPE trusts as probabilities. Nothing above reads it; /ops/drift
    # (app.ml.drift.cbpe_check) compares the live estimate with it.
    test_m["cbpe_reference"] = (drift.cbpe_reference(p_te, model.threshold, yte)
                                if applied and test_m["calibrated_metrics_valid"] else None)
    info["test"] = test_m
    model.score_quantiles = np.quantile(model.predict_proba(Xtr)[:, 1], np.linspace(0, 1, 101)).round(6)
    if FAIRNESS_GROUP in test.columns:
        info["fairness"] = fairness_by_group(test[FAIRNESS_GROUP], yte, p_te, model.threshold)
    info["bias_audit"] = bias_audit(test, yte, p_te, model.threshold)

    shap_abs = np.abs(model.shap_values(Xte)).mean(axis=0) if len(Xte) else np.zeros(len(cols))
    order = np.argsort(-shap_abs)
    info["feature_importances"] = [{"feature": cols[i], "mean_abs_shap": round(float(shap_abs[i]), 4)}
                                   for i in order[:10]]
    # RETURN: the fitted model and everything metrics.json records about it
    return model, info


def _git_sha() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], stderr=subprocess.DEVNULL,
                                       text=True).strip()
    except Exception:
        return os.getenv("RAILWAY_GIT_COMMIT_SHA", "nogit")[:7]


def _without_untrained_horizons(incumbent: dict | None, targets) -> tuple[dict | None, list[str]]:
    """The current model's targets for the gate, without 7 and 14-day ones this run does not train (TRAIN_HORIZON_TARGETS
    turned off after a model with them went live): the gate would otherwise keep the current model on every retrain
    ("the candidate has no model and the current one does"). A target this run trains is always compared, and a
    live target is never left out. Returns (incumbent, the targets left out, sorted)."""
    if not incumbent:
        return incumbent, []
    from app.ml.horizons import CANDIDATE_TARGETS

    out = [t for t in incumbent if t in CANDIDATE_TARGETS and t not in targets]
    return ({t: e for t, e in incumbent.items() if t not in out} if out else incumbent), sorted(out)


def run(df: pd.DataFrame, data_info: dict, model_dir: Path | None = None, version: str | None = None,
        label: str = "demo", knn: dict | None = None, overrides: pd.DataFrame | None = None,
        override_features: pd.DataFrame | None = None, reference: pd.DataFrame | None = None,
        override_labels: tuple[pd.DataFrame, dict] | None = None, incumbent: dict | None = None,
        gate_skipped: str | None = None, targets: list[str] | None = None,
        feature_cols: list[str] | None = None, stacked: bool = False) -> dict:
    """Train every target, and (when model_dir is given) write the versioned artifact.

    targets: TARGETS when None; main adds the 7 and 14-day ones with TRAIN_HORIZON_TARGETS (their label columns must be
    in df, horizons.with_labels).
    feature_cols: every model's inputs, FEATURE_COLS when None; main passes SERVING_INPUT_COLS with TRAIN_SERVING_INPUTS
    (df, `reference` and `override_features` must then hold the 16 candidate inputs, with_candidate_inputs).
    stacked: every target's candidates include the stacked meta-learner (TRAIN_STACKED_CANDIDATE).

    metrics.json also gets the drift baseline (decile histograms for /ops/drift) and the
    new model's agreement with clinician overrides (PC-F6).
    `reference` is the population /ops/drift will compare against (drift.load_live for
    Postgres); without one, the whole training population (all three slices) is used.
    `override_labels` (feedback.override_labels, from 200 overrides) adds label rows to the
    train-slice fit. Whenever `incumbent` (the current bundle's models) is given, the new model
    must pass retrain.promotion_gate against it, or only its versioned files are written.
    """
    cols = FEATURE_COLS if feature_cols is None else list(feature_cols)
    df = df.copy()
    df[cols] = df[cols].astype(float).fillna(0)
    train, cal, test = time_split(df)
    version = version or datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + _git_sha()
    metrics = {
        "version": version, "created_at": datetime.now(UTC).isoformat(), "label": label,
        "data": {**data_info, "n_patients": len(df)},
        "split": {"method": "time-ordered by patient_time", "fractions": list(SPLIT),
                  "train": _slice_info(train), "calibration": _slice_info(cal), "test": _slice_info(test)},
        "feature_cols": cols, "targets": {},
    }
    models = {}
    label_rows, label_info = override_labels if override_labels is not None else (None, None)
    held_out = set(cal["patient_id"].astype(str)) | set(test["patient_id"].astype(str))
    for target in TARGETS if targets is None else targets:
        model, info = train_target(target, train, cal, test,
                                   extra=feedback.rows_for_target(label_rows, target, held_out), feature_cols=cols,
                                   stacked=stacked)
        metrics["targets"][target] = info
        if model is not None:
            models[target] = {"model": model, "explainer": model}
            t = info["test"]
            logger.info("%s: %s roc_auc=%s pr_auc=%s brier=%s f1=%s@%s calibration=%s", target, info["selected"],
                        t["roc_auc"], t["pr_auc"], t["brier"], t["f1"], t["threshold"],
                        info["calibration"].get("method") or info["calibration"]["status"])
    # DECISION: features and scores from one frame, scored like the live check, so a retrain
    # followed by /ops/drift on unchanged data compares the population with itself
    if reference is None or reference.empty:
        ref, ref_name = df, "whole training population (all slices)"
    else:
        ref, ref_name = reference.copy(), "live population at training time (drift.load_live)"
        ref[cols] = ref[cols].astype(float).fillna(0)
    ref_scores = drift.score_population({t: e["model"] for t, e in models.items()}, ref[cols])
    metrics["drift_baseline"] = drift.build_baseline(ref[cols], ref_scores, reference=ref_name)
    if overrides is None:
        overrides = pd.DataFrame(columns=feedback.COLUMNS)
    features = df if override_features is None else override_features
    override_targets = {t for t, i in metrics["targets"].items() if (i.get("override_labels") or {}).get("override_rows")}
    metrics["override_feedback"] = feedback.model_agreement(models, overrides, features, cols,
                                                            used_as_labels=bool(override_targets))
    if label_info is not None:
        held = 0
        if label_rows is not None and len(label_rows):
            in_held_out = label_rows["patient_id"].astype(str).isin(held_out)
            held = len(label_rows.loc[in_held_out, ["patient_id", "target"]].drop_duplicates())
        metrics["override_labels"] = {**label_info, "held_out_cases_left_out": held,
                                      "policy": feedback.label_policy(label_info["policy"]["n_overrides"],
                                                                      bool(override_targets))}
    # DECISION: the promotion gate runs on every retrain that has a current model to compare with
    incumbent, not_trained = _without_untrained_horizons(incumbent, TARGETS if targets is None else targets)
    promotion = retrain.promotion_gate(models, incumbent, test, override_targets) if incumbent else None
    if promotion is not None and not_trained:
        promotion["horizons_not_trained"] = not_trained
    if promotion is None and gate_skipped:
        promotion = {"applied": False, "promote": True, "gate_skipped": gate_skipped, "reasons": [gate_skipped],
                     "override_targets": sorted(override_targets), "targets": {}}
    if promotion is not None:
        metrics["promotion"] = promotion
        logger.info("Promotion gate: %s (%s)", "promote" if promotion["promote"] else "keep the current model",
                    "; ".join(promotion["reasons"]) or "every check passed")
    if model_dir is not None:
        bundle = {"version": version, "models": models, "feature_cols": cols, "knn": knn}
        # DECISION: promote is decided before anything is written; a rejected candidate gets only its versioned
        # files, so current.json and metrics.json never name it, not even for a moment
        promote = promotion is None or promotion["promote"]
        manifest = artifacts.save_bundle(Path(model_dir), version, bundle, metrics, make_current=promote)
        metrics["artifact"] = {k: manifest[k] for k in ("file", "sha256", "version")}
    return metrics


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source", choices=["postgres", "memory"], default="postgres")
    ap.add_argument("--n", type=int, default=2000, help="patients for --source memory")
    ap.add_argument("--limit", type=int, default=None, help="newest N patients for --source postgres")
    ap.add_argument("--as-of", type=date.fromisoformat, default=None)
    ap.add_argument("--model-dir", default=None)
    ap.add_argument("--label", default="demo", help="recorded in metrics.json, e.g. demo")
    ap.add_argument("--upload", action="store_true", help="upload to MODEL_S3_URI if boto3 and credentials exist")
    ap.add_argument("--no-knn", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    from app.config import get_settings
    cfg = get_settings()
    if args.model_dir is None:
        args.model_dir = cfg.model_dir

    overrides = override_features = reference = override_labels = incumbent = None
    serving_inputs = cfg.train_serving_inputs   # NFR-4.2.2: the 33 servable inputs (SERVING_INPUT_COLS)
    if args.source == "memory":
        if serving_inputs:
            raise SystemExit("TRAIN_SERVING_INPUTS needs --source postgres: the in-memory cohort has no rows for the "
                             "16 candidate inputs")
        df, info = load_memory(args.n)
        knn = None
    else:
        df, info = load_postgres(as_of=args.as_of, limit=args.limit)
        if serving_inputs:   # the same builders serving uses, from rows before the index date
            df = with_candidate_inputs(df, info["index_date"])
        knn = None
        if not args.no_knn:
            from app.ml.similar_patients import build_knn_payload_from_pg
            knn = build_knn_payload_from_pg()
        # candidates=False: training reads FEATURE_COLS only, whatever the served bundle reads (unless
        # TRAIN_SERVING_INPUTS, when it reads all 33)
        try:  # the drift reference: the same population /ops/drift loads, with the same limit
            from app.config import get_settings
            reference = drift.load_live(limit=get_settings().drift_max_patients, candidates=serving_inputs)
        except Exception as e:
            logger.warning("Live drift reference skipped, using the training population (%s)", type(e).__name__)
            reference = None
        try:  # PC-F6: overrides are always scored against the new model (agreement)
            overrides = feedback.load_overrides()
            override_features = drift.load_live(candidates=serving_inputs) if len(overrides) else None
        except Exception as e:
            logger.warning("Override feedback skipped (%s)", type(e).__name__)
            overrides = None
        # PC-F6: from 200 overrides they are also labels where no outcome exists yet; a failure here stops the
        # run rather than quietly training without them (owner decision 2026-12-02)
        if overrides is not None and len(overrides) >= feedback.MIN_OVERRIDES_FOR_LABELS:
            try:
                override_labels = feedback.load_override_labels(overrides, as_of=args.as_of,
                                                                candidates=serving_inputs)
            except Exception as e:
                raise feedback.OverrideLabelError(
                    f"override labels could not be built from {len(overrides)} overrides ({type(e).__name__}: "
                    f"{str(e)[:200]}); the retrain stops rather than train without them") from e
    # the model to gate against, on every retrain: the one current.json names. If it is named but cannot be loaded
    # (file missing, hash mismatch), the API cannot serve it either, so the run trains without the gate, the
    # documented recovery, and records why in metrics.json and the retrain status
    gate_skipped = None
    if artifacts.read_manifest(Path(args.model_dir)) is not None:
        try:
            incumbent = artifacts.load_bundle(Path(args.model_dir))[0].get("models")
        except artifacts.ArtifactError as e:
            gate_skipped = f"the current model could not be loaded ({e}); trained without the promotion gate"
            logger.warning("Promotion gate skipped: %s", gate_skipped)
    # the gate scores the current model on its own inputs: a current model that reads candidate inputs this run does
    # not train on (TRAIN_SERVING_INPUTS turned off after it went live) needs them in the frame too
    if incumbent and args.source != "memory" and not set(CANDIDATE_INPUT_COLS) <= set(df.columns):
        reads = {c for e in incumbent.values() for c in (getattr(e.get("model"), "feature_cols", None) or [])}
        if reads & set(CANDIDATE_INPUT_COLS):
            df = with_candidate_inputs(df, info["index_date"])
    targets = None
    if cfg.train_horizon_targets:   # FR-3.1.1: the 7 and 14-day targets, labels from the same index date
        from app.ml import horizons
        labels = (horizons.memory_horizon_labels(df) if args.source == "memory"
                  else horizons.load_horizon_labels(df["patient_id"], info["index_date"]))
        df = horizons.with_labels(df, labels)
        info = {**info, "label_windows": {**(info.get("label_windows") or {}), **{
            t: f"{'ER visit' if t.startswith('er') else 'ER, inpatient or urgent care'} in [index, index+{d}d)"
            for t, d in horizons.HORIZONS.items()}}}
        targets = TARGETS + horizons.CANDIDATE_TARGETS
    logger.info("Loaded %d patients from %s", len(df), info["source"])
    metrics = run(df, info, Path(args.model_dir), label=args.label, knn=knn, overrides=overrides,
                  override_features=override_features, reference=reference, override_labels=override_labels,
                  incumbent=incumbent, gate_skipped=gate_skipped, targets=targets,
                  feature_cols=SERVING_INPUT_COLS if serving_inputs else None, stacked=cfg.train_stacked_candidate)
    logger.info("Saved %s (sha256 %s)", metrics["artifact"]["file"], metrics["artifact"]["sha256"][:12])
    if args.upload:
        artifacts.upload(Path(args.model_dir), artifacts.read_manifest(Path(args.model_dir)))
    return metrics


if __name__ == "__main__":
    main()
