"""FR-3.1.5 next illness, top 3: which new condition group a patient is likely to be diagnosed with in the 12 months
after the index date (a candidate only; the live model, its targets and the default /predict output do not use it).

Label: for each condition group in GROUPS, 1 when the patient has a diagnosis of that group with onset in
[index, index + WINDOW_DAYS) and none with onset before the index date (a group the patient already had is never
"new"). Inputs: only patient attributes and diagnoses dated before the index date (INPUT_COLS). Encounter types are
left out on purpose: app.data.rearrange_outcomes wrote the acute encounter types on every past encounter from
diagnoses dated before the live index date, which for an earlier index includes diagnoses inside this label window,
so a prior-visit count would carry the label backwards.

Groups: the fallback generator stores a placeholder icd10_code (a random E10 to E14 code) on every diagnosis row,
whatever the condition, so the ICD-10 group comes from the condition name, mapped to its ICD-10 category.

Model: one classifier per group (logistic regression or LightGBM) or the frequency baseline (each group's training
rate of new onset among patients without it); top 3 = the three highest-scoring groups the patient does not
already have. Evidence: per group, the inputs that raised that group's score most (SHAP in log-odds, linear SHAP for
logistic regression and LightGBM's own contributions), in plain words. Scores rank groups; they are not calibrated.
"""
from __future__ import annotations

import hashlib
import io
import pickle
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

# generator condition -> (ICD-10 category, plain name)
GROUPS: dict[str, tuple[str, str]] = {
    "hypertension": ("I10", "high blood pressure"),
    "diabetes_type2": ("E11", "type 2 diabetes"),
    "osteoarthritis": ("M15-M19", "osteoarthritis"),
    "asthma": ("J45", "asthma"),
    "depression": ("F32-F33", "depression"),
    "copd": ("J44", "COPD"),
    "anxiety": ("F41", "anxiety"),
    "ckd": ("N18", "chronic kidney disease"),
    "heart_failure": ("I50", "heart failure"),
    "atrial_fibrillation": ("I48", "atrial fibrillation"),
}
WINDOW_DAYS = 365
TOP_K = 3
EVIDENCE_K = 3
STATIC_COLS = ["age", "gender_m", "bmi", "smoker", "n_sdoh_risks"]
HELD_COLS = [f"has_{g}" for g in GROUPS]
INPUT_COLS = STATIC_COLS + HELD_COLS + ["n_conditions"]
ALGORITHMS = ("frequency", "logreg", "lightgbm")   # in order of simplicity; ties go to the simpler one
MODEL_FILE = "next-conditions.pkl"
SEED = 42

INPUT_LABELS = {"age": "age", "gender_m": "sex recorded as male", "bmi": "body mass index",
                "smoker": "smoker", "n_sdoh_risks": "number of social risk factors",
                "n_conditions": "number of earlier conditions"}


def _held_before(diagnoses: pd.DataFrame, cutoff) -> pd.DataFrame:
    d = diagnoses.assign(patient_id=diagnoses["patient_id"].astype(str),
                         onset_date=pd.to_datetime(diagnoses["onset_date"]))
    return d[d["condition"].isin(GROUPS) & (d["onset_date"].isna() | (d["onset_date"] < pd.Timestamp(cutoff)))]


def features(patients: pd.DataFrame, diagnoses: pd.DataFrame, index_date, cutoff=None) -> pd.DataFrame:
    """INPUT_COLS per patient (indexed by patient_id): STATIC_COLS from `patients`, and the groups held from
    diagnoses with onset before the index date (a missing onset counts as before). `cutoff` exists only so a test
    can show that reading past the index date changes the result; callers leave it None."""
    held = _held_before(diagnoses, index_date if cutoff is None else cutoff)
    out = patients.assign(patient_id=patients["patient_id"].astype(str)).set_index("patient_id")[STATIC_COLS]
    out = out.astype(float).fillna(0)
    flags = pd.crosstab(held["patient_id"], held["condition"]).clip(upper=1)
    for g in GROUPS:
        out[f"has_{g}"] = flags[g].reindex(out.index).fillna(0).to_numpy() if g in flags else 0.0
    out["n_conditions"] = out[HELD_COLS].sum(axis=1)
    return out[INPUT_COLS].astype(float)


def labels(patient_ids, diagnoses: pd.DataFrame, index_date) -> pd.DataFrame:
    """1 per (patient, group) when the group's first onset is in [index, index + WINDOW_DAYS), else 0."""
    idx = pd.Timestamp(index_date)
    ids = pd.Index(pd.Series(patient_ids).astype(str), name="patient_id")
    d = diagnoses.assign(patient_id=diagnoses["patient_id"].astype(str),
                         onset_date=pd.to_datetime(diagnoses["onset_date"]))
    d = d[d["condition"].isin(GROUPS)]
    held = set(map(tuple, _held_before(d, idx)[["patient_id", "condition"]].to_numpy().tolist()))
    new = d[(d["onset_date"] >= idx) & (d["onset_date"] < idx + pd.Timedelta(days=WINDOW_DAYS))]
    new = new[[(p, c) not in held for p, c in zip(new["patient_id"], new["condition"], strict=True)]]
    out = pd.DataFrame(0, index=ids, columns=list(GROUPS), dtype=int)
    for p, c in zip(new["patient_id"], new["condition"], strict=True):
        if p in out.index:
            out.loc[p, c] = 1
    return out


class NextConditionsModel:
    """One scorer per group over INPUT_COLS; `scores` gives an (n, groups) array, `top` the top 3 new groups."""

    def __init__(self, algorithm: str):
        if algorithm not in ALGORITHMS:
            raise ValueError(f"unknown algorithm {algorithm}")
        self.algorithm = algorithm
        self.groups = list(GROUPS)
        self.input_cols = list(INPUT_COLS)
        self.rates: dict[str, float] = {}
        self.scaler = None
        self.models: dict = {}

    def fit(self, X: pd.DataFrame, Y: pd.DataFrame) -> NextConditionsModel:
        X = X[self.input_cols].astype(float)
        for g in self.groups:
            at_risk = X[f"has_{g}"].to_numpy() == 0   # a group already held cannot be new
            self.rates[g] = float(Y[g].to_numpy()[at_risk].mean()) if at_risk.any() else 0.0
        if self.algorithm == "logreg":
            self.scaler = StandardScaler().fit(X)
            Z = self.scaler.transform(X)
        for g in self.groups:
            y = Y[g].to_numpy()
            if self.algorithm == "frequency" or len(set(y.tolist())) < 2:
                continue
            if self.algorithm == "logreg":
                self.models[g] = LogisticRegression(max_iter=1000).fit(Z, y)
            else:
                import lightgbm as lgb
                self.models[g] = lgb.LGBMClassifier(n_estimators=200, learning_rate=0.05, num_leaves=15,
                                                    min_child_samples=50, subsample=0.8, subsample_freq=1,
                                                    colsample_bytree=0.8, random_state=SEED, verbose=-1,
                                                    deterministic=True, n_jobs=1).fit(X, y)
        return self

    def scores(self, X: pd.DataFrame) -> np.ndarray:
        X = X[self.input_cols].astype(float)
        out = np.zeros((len(X), len(self.groups)))
        Z = self.scaler.transform(X) if self.scaler is not None else None
        for j, g in enumerate(self.groups):
            m = self.models.get(g)
            if m is None:
                out[:, j] = self.rates[g]
            else:
                out[:, j] = m.predict_proba(Z if self.algorithm == "logreg" else X)[:, 1]
        return out

    def contributions(self, X: pd.DataFrame, group: str) -> np.ndarray:
        """SHAP values (log-odds) of `group`'s score per input; zeros for the frequency baseline."""
        X = X[self.input_cols].astype(float)
        m = self.models.get(group)
        if m is None:
            return np.zeros((len(X), len(self.input_cols)))
        if self.algorithm == "logreg":   # linear SHAP: coefficient times the input's distance from its mean
            return self.scaler.transform(X) * m.coef_[0]
        return m.predict(X, pred_contrib=True)[:, :len(self.input_cols)]

    def top(self, X: pd.DataFrame, k: int = TOP_K) -> list[list[int]]:
        """Per patient, the column indexes of the k highest-scoring groups the patient does not already have."""
        s = self.scores(X)
        s[X[HELD_COLS].to_numpy() > 0] = -np.inf
        order = np.argsort(-s, axis=1, kind="stable")
        return [[j for j in row[:k] if np.isfinite(s[i, j])] for i, row in enumerate(order)]


def fixed_top(Y_train: pd.DataFrame, k: int = TOP_K) -> list[str]:
    """The brief's frequency baseline: the k most common new groups in training, the same for every patient."""
    return list(Y_train.sum().sort_values(ascending=False, kind="stable").index[:k])


def hits(Y: pd.DataFrame, picks: list[list[str]]) -> np.ndarray:
    """Per patient with at least one new group: 1 when any of the picks is one of them."""
    have = Y.to_numpy().sum(axis=1) > 0
    out = [int(any(Y.iloc[i][g] for g in picks[i])) for i in np.flatnonzero(have)]
    return np.asarray(out, dtype=float)


def _value_words(col: str, value: float) -> str:
    if col.startswith("has_"):
        name = GROUPS[col.removeprefix("has_")][1]
        return f"already has {name}" if value else f"does not have {name}"
    if col == "smoker":
        return "smoker" if value else "not a smoker"
    if col == "gender_m":
        return "sex recorded as male" if value else "sex not recorded as male"
    return f"{INPUT_LABELS.get(col, col.replace('_', ' '))} {value:g}"


def evidence(model: NextConditionsModel, row: pd.DataFrame, group: str, k: int = EVIDENCE_K) -> list[dict]:
    """The k inputs that raised this group's score most for one patient, in plain words. The group's own flag is left
    out: it is always 0 for a group that can be new, so it says nothing about this patient."""
    c = model.contributions(row, group)[0]
    vals = row[model.input_cols].iloc[0]
    own = model.input_cols.index(f"has_{group}")
    ranked = [i for i in np.argsort(-c, kind="stable") if c[i] > 0 and i != own][:k]
    return [{"input": model.input_cols[i], "text": _value_words(model.input_cols[i], float(vals.iloc[i])),
             "shap_value": round(float(c[i]), 4)} for i in ranked]


def predict(model: NextConditionsModel, row: pd.DataFrame) -> list[dict]:
    """The /predict `next_conditions` list for one patient: top 3 new groups, score and evidence."""
    s = model.scores(row)[0]
    out = []
    for j in model.top(row)[0]:
        g = model.groups[j]
        code, name = GROUPS[g]
        out.append({"group": g, "icd10": code, "name": name, "score": round(float(s[j]), 4),
                    "evidence": evidence(model, row, g)})
    return out


# ━━━ the candidate file: written by scripts/next_conditions_experiment.py, read only when the setting is on ━━━

def save(model: NextConditionsModel, model_dir: Path | str) -> dict:
    """Write MODEL_FILE and, for the operator, its sha256 next to it (MODEL_FILE + .sha256). Serving does not trust
    that file: it loads the model only when the hash matches NEXT_CONDITIONS_SHA256."""
    data = pickle.dumps(model)
    path = Path(model_dir) / MODEL_FILE
    path.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    path.with_name(MODEL_FILE + ".sha256").write_text(digest + "\n")
    return {"file": MODEL_FILE, "sha256": digest}


def load(model_dir: Path | str, expected_sha256: str) -> NextConditionsModel | None:
    """The candidate model, or None when no hash is pinned, the file is missing or its sha256 is not the pinned one.
    The bytes are hashed before anything is unpickled (a pickle runs code when loaded)."""
    path = Path(model_dir) / MODEL_FILE
    expected = (expected_sha256 or "").strip().lower()
    if not expected or not path.exists():
        return None
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        return None
    model = pickle.load(io.BytesIO(data))  # noqa: S301 - hash pinned in the settings, checked above
    return model if isinstance(model, NextConditionsModel) else None


# ━━━ serving (only when NEXT_CONDITIONS_ENABLED is true; off by default, so /predict is unchanged) ━━━

NOTE = ("Candidate model on synthetic data: groups the patient may be newly diagnosed with in the next 12 months. "
        "The scores rank groups and are not calibrated probabilities.")
NOT_INSTALLED = "the next-conditions model is not installed"
_PATIENT_SQL = """
SELECT p.patient_id::text AS patient_id, p.age, CASE WHEN p.gender = 'M' THEN 1 ELSE 0 END AS gender_m, p.bmi,
       CASE WHEN p.smoker THEN 1 ELSE 0 END AS smoker, COALESCE(p.n_sdoh_risks, 0) AS n_sdoh_risks
FROM patients p WHERE p.patient_id = CAST(:pid AS uuid)
"""
_DIAGNOSES_SQL = """
SELECT patient_id::text AS patient_id, condition, onset_date FROM diagnoses
WHERE patient_id = CAST(:pid AS uuid) AND (onset_date IS NULL OR onset_date < CAST(:idx AS date))
"""


def block(model: NextConditionsModel | None, patient: dict | None, diagnoses: list[dict], index_date) -> dict:
    """The `next_conditions` block for one patient: available with the top 3, or not with the reason."""
    if model is None:
        return {"available": False, "reason": NOT_INSTALLED}
    if not patient:
        return {"available": False, "reason": "patient not found"}
    dx = pd.DataFrame(diagnoses, columns=["patient_id", "condition", "onset_date"])
    row = features(pd.DataFrame([patient]), dx, index_date)
    return {"available": True, "index_date": str(index_date), "window_days": WINDOW_DAYS,
            "algorithm": model.algorithm, "groups": predict(model, row), "note": NOTE}


async def for_patient(model: NextConditionsModel | None, patient_id: str) -> dict:
    """block() from Postgres, with the index date at the latest encounter in the data (inputs strictly before it)."""
    from sqlalchemy import text

    from app.data.database_pg import get_session
    async with get_session() as session:
        idx = (await session.execute(text("SELECT MAX(encounter_date) FROM encounters"))).scalar()
        patient = (await session.execute(text(_PATIENT_SQL), {"pid": patient_id})).mappings().first()
        rows = (await session.execute(text(_DIAGNOSES_SQL), {"pid": patient_id, "idx": idx})).mappings().all()
    return block(model, dict(patient) if patient else None, [dict(r) for r in rows], idx)
