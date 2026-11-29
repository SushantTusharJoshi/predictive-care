"""Benchmark training: the live pipeline's machinery with a patient-grouped split.

Reused from app.ml.train unchanged: the four candidates (fit_candidates), selection by ROC-AUC
on the calibration slice, isotonic-or-sigmoid calibration chosen by 5-fold CV Brier on that
slice (fit_calibration, or prior_shift when it is skipped), the max-F1 threshold from that
slice, and one read of the test slice (score_metrics, threshold_metrics, reliability,
fairness_by_group). Only two things differ, and app.ml.train is not modified:

- the split: this dataset has no dates, and one patient can have many encounters, so patients
  (not rows) are shuffled with a fixed seed and cut 70/10/20; every encounter of a patient
  lands in the same slice;
- the feature list and the label come from app.ml.benchmark.uci_diabetes.

The full-feature track (run_tracks) uses the same split, so it scores the same test patients.
Its only other difference is the candidates' hyperparameters, chosen by patient-grouped
cross-validation inside the training slice (tune); the calibration and test slices are not
used for that.
"""
from __future__ import annotations

import hashlib
from datetime import UTC, datetime

import lightgbm as lgb
import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from app.ml import train as tr
from app.ml.benchmark import uci_diabetes as uci
from app.ml.risk_model import RiskModel


def patient_split(df: pd.DataFrame, group: str = "patient_id", fractions=tr.SPLIT,
                  seed: int = tr.SEED) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Shuffle unique patients with a fixed seed and cut them 70/10/20; rows follow their patient."""
    patients = np.sort(df[group].astype(str).unique())
    order = np.random.default_rng(seed).permutation(len(patients))
    shuffled = patients[order]
    a = int(round(len(shuffled) * fractions[0]))
    b = int(round(len(shuffled) * (fractions[0] + fractions[1])))
    slot = pd.Series(np.repeat([0, 1, 2], [a, b - a, len(shuffled) - b]), index=shuffled)
    s = df[group].astype(str).map(slot)
    return (df[s == 0].reset_index(drop=True), df[s == 1].reset_index(drop=True),
            df[s == 2].reset_index(drop=True))


BOOTSTRAP_ROUNDS = 200


def patient_bootstrap(patients, y, p, rounds: int = BOOTSTRAP_ROUNDS, seed: int = tr.SEED) -> dict:
    """95% intervals for test ROC-AUC and PR-AUC, resampling patients (not rows) with replacement.

    Each round draws as many patients as the test slice has; a patient drawn k times weighs k.
    """
    codes, uniq = pd.factorize(pd.Series(patients).astype(str))
    y, p = np.asarray(y), np.asarray(p)
    rng = np.random.default_rng(seed)
    aucs, aps = [], []
    for _ in range(rounds):
        w = np.bincount(rng.integers(0, len(uniq), len(uniq)), minlength=len(uniq))[codes]
        keep = w > 0
        if len(set(y[keep].tolist())) < 2:
            continue
        aucs.append(roc_auc_score(y[keep], p[keep], sample_weight=w[keep]))
        aps.append(average_precision_score(y[keep], p[keep], sample_weight=w[keep]))

    def ci(v):
        return [round(float(np.percentile(v, 2.5)), 4), round(float(np.percentile(v, 97.5)), 4)] if v else None
    return {"rounds": len(aucs), "unit": "patient", "roc_auc_95": ci(aucs), "pr_auc_95": ci(aps)}


def _group_report(by: str, groups, y, p, threshold) -> dict:
    out = tr.fairness_by_group(groups, y, p, threshold)
    out["by"] = by
    return out


def train_target(train: pd.DataFrame, cal: pd.DataFrame, test: pd.DataFrame,
                 feature_cols: list[str], label: str, fit=tr.fit_candidates) -> tuple[RiskModel | None, dict]:
    """app.ml.train.train_target with the feature list, the label and the candidate fitter passed in."""
    Xtr, Xcal, Xte = train[feature_cols], cal[feature_cols], test[feature_cols]
    ytr, ycal, yte = train[label].astype(int), cal[label].astype(int), test[label].astype(int)
    info = {"positive_rate": {"train": round(float(ytr.mean()), 4), "calibration": round(float(ycal.mean()), 4),
                              "test": round(float(yte.mean()), 4)},
            "positives": {"train": int(ytr.sum()), "calibration": int(ycal.sum()), "test": int(yte.sum())}}
    if ytr.nunique() < 2:
        info["skipped"] = "training slice has a single class"
        return None, info

    candidates = fit(Xtr, ytr)
    table = {}
    for name, m in candidates.items():
        p_cal, p_te = m.raw_proba(Xcal), m.raw_proba(Xte)
        t = tr.best_f1_threshold(ycal, p_cal)
        table[name] = {"calibration": tr.score_metrics(ycal, p_cal),
                       "test": {**tr.score_metrics(yte, p_te), **tr.threshold_metrics(yte, p_te, t)}}
    info["candidates"] = table

    def cal_auc(name):
        a = table[name]["calibration"]["roc_auc"]
        return -1 if a is None else a
    selected = max(candidates, key=cal_auc)
    model = candidates[selected]
    info["selected"] = selected
    info["selected_by"] = "ROC-AUC on the calibration slice"

    info["calibration"] = tr.fit_calibration(model, Xcal, ycal)
    applied = info["calibration"]["status"] == "applied"
    if not applied:
        info["calibration"]["prior_shift"] = tr.prior_shift(model, Xtr, ytr)
    info["calibrated"] = applied
    model.threshold = tr.best_f1_threshold(ycal, model.predict_proba(Xcal)[:, 1])
    info["threshold"] = {"value": model.threshold, "rule": "max F1", "chosen_on": "calibration slice",
                         "valid": bool(ycal.sum() > 0)}

    # one read of the test slice
    raw_te, p_te = model.raw_proba(Xte), model.predict_proba(Xte)[:, 1]
    rel_raw, ece_raw = tr.reliability(yte, raw_te)
    rel_cal, ece_cal = tr.reliability(yte, p_te)
    test_m = {**tr.score_metrics(yte, p_te), **tr.threshold_metrics(yte, p_te, model.threshold),
              "f1_at_0_5": tr.threshold_metrics(yte, p_te, 0.5)["f1"],
              "brier_uncalibrated": round(float(brier_score_loss(yte, raw_te)), 4),
              "ece_uncalibrated": ece_raw, "ece": ece_cal,
              "reliability": rel_cal if model.calibrator else rel_raw,
              "brier_base_rate": round(float(brier_score_loss(yte, np.full(len(yte), ytr.mean()))), 4)}
    test_m["calibrated_metrics_valid"] = bool(applied and ece_cal is not None and ece_raw is not None
                                              and ece_cal <= ece_raw)
    info["test"] = test_m
    info["test_intervals"] = patient_bootstrap(test["patient_id"], yte, p_te)
    info["groups"] = [_group_report(by, test[by], yte, p_te, model.threshold)
                      for by in ("race_group", "sex") if by in test.columns]

    shap_abs = np.abs(model.shap_values(Xte)).mean(axis=0) if len(Xte) else np.zeros(len(feature_cols))
    order = np.argsort(-shap_abs)
    info["feature_importances"] = [{"feature": feature_cols[i], "mean_abs_shap": round(float(shap_abs[i]), 4)}
                                   for i in order[:10]]
    info["_test_scores"] = pd.DataFrame({"encounter_id": test["encounter_id"].to_numpy(),
                                         "patient_id": test["patient_id"].to_numpy(), "y": yte.to_numpy(),
                                         "p": p_te})
    return model, info


def _slice_info(s: pd.DataFrame, label: str) -> dict:
    return {"rows": len(s), "patients": int(s["patient_id"].nunique()), "positives": int(s[label].sum())}


def run(df: pd.DataFrame, data_info: dict, feature_cols=uci.FEATURE_COLS, label: str = uci.LABEL,
        cohort: str = "all encounters", fit=tr.fit_candidates, return_scores: bool = False):
    """Split by patient, train and report one cohort. Returns a metrics dict (no model is saved), and with
    return_scores the selected model's test-slice scores (encounter_id, patient_id, y, p) as well."""
    df = df.copy()
    df[feature_cols] = df[feature_cols].astype(float)
    train, cal, test = patient_split(df)
    model, info = train_target(train, cal, test, list(feature_cols), label, fit=fit)
    scores = info.pop("_test_scores", None)
    out = {
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "cohort": cohort,
        "data": {**data_info, "rows_in_cohort": len(df), "patients_in_cohort": int(df["patient_id"].nunique()),
                 "positive_rate_in_cohort": round(float(df[label].mean()), 4)},
        "split": {"method": "patient-grouped random split (all encounters of a patient in one slice)",
                  "group": "patient_nbr", "seed": tr.SEED, "fractions": list(tr.SPLIT),
                  "train": _slice_info(train, label), "calibration": _slice_info(cal, label),
                  "test": _slice_info(test, label)},
        "label": {"name": label, "positive": "readmitted == '<30'"},
        "feature_cols": list(feature_cols),
        "result": info,
    }
    return (out, scores) if return_scores else out


# ━━━ Full-feature track: hyperparameters from the training slice only ━━━

TUNE_FOLDS = 5
TUNE_CONFIGS = 16       # random settings tried per tree model, on top of the live pipeline's own settings
N_JOBS = 4

# app.ml.train.fit_candidates' settings, tried first so tuning is compared with them on the same folds.
LIVE_SETTINGS = {
    "logreg": {"C": 1.0},
    "xgboost": {"n_estimators": 200, "max_depth": 4, "learning_rate": 0.05, "subsample": 0.8,
                "colsample_bytree": 0.8, "min_child_weight": 1, "reg_lambda": 1.0},
    "lightgbm": {"n_estimators": 200, "max_depth": 4, "num_leaves": 31, "learning_rate": 0.05, "subsample": 0.8,
                 "colsample_bytree": 0.8, "min_child_samples": 20, "reg_lambda": 0.0},
}
SEARCH_SPACE = {
    "logreg": {"C": [0.01, 0.1, 1.0, 10.0]},
    "xgboost": {"n_estimators": [200, 400, 800], "max_depth": [3, 4, 5, 6], "learning_rate": [0.02, 0.05, 0.1],
                "subsample": [0.7, 0.9], "colsample_bytree": [0.5, 0.8], "min_child_weight": [1, 5, 20],
                "reg_lambda": [1.0, 5.0]},
    "lightgbm": {"n_estimators": [200, 400, 800], "max_depth": [4, 6, -1], "num_leaves": [7, 15, 31, 63],
                 "learning_rate": [0.02, 0.05, 0.1], "subsample": [0.7, 0.9], "colsample_bytree": [0.5, 0.8],
                 "min_child_samples": [20, 100, 300], "reg_lambda": [0.0, 5.0]},
}


def _pos_weight(y) -> float:
    pos = max(int(np.sum(y)), 1)
    return max(1.0, (len(y) - pos) / pos)


def _build(algorithm: str, params: dict, y):
    """One unfitted estimator, set up exactly as app.ml.train.fit_candidates apart from params."""
    if algorithm == "logreg":
        return Pipeline([("scale", StandardScaler()), ("clf", LogisticRegression(C=params["C"], max_iter=2000))])
    if algorithm == "xgboost":
        return xgb.XGBClassifier(**params, scale_pos_weight=_pos_weight(y), eval_metric="logloss",
                                 random_state=tr.SEED, n_jobs=N_JOBS)
    return lgb.LGBMClassifier(**params, subsample_freq=1, scale_pos_weight=_pos_weight(y), random_state=tr.SEED,
                              n_jobs=N_JOBS, verbose=-1)


def _configs(algorithm: str, n: int, seed: int = tr.SEED) -> list[dict]:
    """The live settings first, then up to n distinct random draws from the search space (fixed seed)."""
    space, rng = SEARCH_SPACE[algorithm], np.random.default_rng(seed)
    out = [LIVE_SETTINGS[algorithm]]
    if algorithm == "logreg":
        return out + [{"C": c} for c in space["C"] if c != LIVE_SETTINGS["logreg"]["C"]]
    for _ in range(n * 20):
        if len(out) > n:
            break
        c = {k: v[int(rng.integers(len(v)))] for k, v in space.items()}
        c = {k: (x.item() if hasattr(x, "item") else x) for k, x in c.items()}
        if c not in out:
            out.append(c)
    return out


def grouped_folds(train: pd.DataFrame, label: str, folds: int = TUNE_FOLDS, group: str = "patient_id"):
    """Stratified folds of the training slice with every patient's encounters in one fold."""
    cv = StratifiedGroupKFold(n_splits=folds, shuffle=True, random_state=tr.SEED)
    return list(cv.split(train, train[label].astype(int), groups=train[group].astype(str)))


def tune(train: pd.DataFrame, feature_cols: list[str], label: str, n_configs: int = TUNE_CONFIGS,
         folds: int = TUNE_FOLDS) -> dict:
    """Pick each candidate's hyperparameters by mean ROC-AUC over patient-grouped CV folds of the training slice.

    Only `train` is passed in; the calibration and test slices cannot reach this function.
    """
    X, y = train[feature_cols].astype(float), train[label].astype(int).to_numpy()
    splits = grouped_folds(train, label, folds)
    pid = train["patient_id"].astype(str).to_numpy()
    overlap = max(len(set(pid[a]) & set(pid[b])) for a, b in splits)
    models, params = {}, {}
    for algorithm in ("logreg", "xgboost", "lightgbm"):
        tried = []
        for c in _configs(algorithm, n_configs):
            aucs = []
            for a, b in splits:
                m = _build(algorithm, c, y[a]).fit(X.iloc[a], y[a])
                aucs.append(roc_auc_score(y[b], m.predict_proba(X.iloc[b])[:, 1]))
            tried.append({"params": c, "cv_roc_auc": round(float(np.mean(aucs)), 4),
                          "cv_sd": round(float(np.std(aucs)), 4)})
        best = max(tried, key=lambda t: t["cv_roc_auc"])
        params[algorithm] = best["params"]
        models[algorithm] = {"best": best["params"], "cv_roc_auc": best["cv_roc_auc"], "cv_sd": best["cv_sd"],
                             "live_settings_cv_roc_auc": tried[0]["cv_roc_auc"], "tried": tried}
    return {"on": "training slice only", "folds": folds, "grouped_by": "patient_nbr", "metric": "ROC-AUC",
            "rows": len(train), "patients": int(train["patient_id"].nunique()),
            "patients_in_two_folds": int(overlap), "configs_per_tree_model": n_configs + 1,
            "seed": tr.SEED, "models": models, "params": params}


def fit_tuned(params: dict):
    """A drop-in for app.ml.train.fit_candidates with the tuned hyperparameters."""
    def fit(X: pd.DataFrame, y: pd.Series) -> dict[str, RiskModel]:
        cols = list(X.columns)
        logreg = _build("logreg", params["logreg"], y).fit(X, y)
        xgbm = _build("xgboost", params["xgboost"], y).fit(X, y)
        lgbm = _build("lightgbm", params["lightgbm"], y).fit(X, y)
        return {"logreg": RiskModel("logreg", cols, logreg=logreg),
                "xgboost": RiskModel("xgboost", cols, xgb=xgbm),
                "lightgbm": RiskModel("lightgbm", cols, lgb=lgbm),
                "ensemble": RiskModel("ensemble", cols, xgb=xgbm, lgb=lgbm)}
    return fit


# ━━━ Both tracks on the same test patients ━━━

def paired_bootstrap(patients, y, p_a, p_b, rounds: int = BOOTSTRAP_ROUNDS, seed: int = tr.SEED) -> dict:
    """95% interval for (b minus a) in test ROC-AUC and PR-AUC; both scored on the same resampled patients."""
    codes, uniq = pd.factorize(pd.Series(patients).astype(str))
    y, p_a, p_b = np.asarray(y), np.asarray(p_a), np.asarray(p_b)
    rng = np.random.default_rng(seed)
    d_auc, d_ap = [], []
    for _ in range(rounds):
        w = np.bincount(rng.integers(0, len(uniq), len(uniq)), minlength=len(uniq))[codes]
        k = w > 0
        if len(set(y[k].tolist())) < 2:
            continue
        d_auc.append(roc_auc_score(y[k], p_b[k], sample_weight=w[k]) - roc_auc_score(y[k], p_a[k], sample_weight=w[k]))
        d_ap.append(average_precision_score(y[k], p_b[k], sample_weight=w[k])
                    - average_precision_score(y[k], p_a[k], sample_weight=w[k]))

    def ci(v):
        return [round(float(np.percentile(v, 2.5)), 4), round(float(np.percentile(v, 97.5)), 4)] if v else None
    return {"rounds": len(d_auc), "unit": "patient", "roc_auc_diff_95": ci(d_auc), "pr_auc_diff_95": ci(d_ap)}


def _ids_digest(ids) -> str:
    return hashlib.sha256("\n".join(sorted(map(str, ids))).encode()).hexdigest()[:16]


def _share(mask: pd.Series) -> float | None:
    return round(float(mask.mean()), 4) if len(mask) else None


def chronology_check(df: pd.DataFrame, label: str = uci.LABEL) -> dict:
    """Does a higher encounter_id mean a later stay? The history features assume it; the dataset does not say.

    Two signs in the data, among patients with more than one encounter: a stay that is followed by another one
    should carry a readmission label (`<30` or `>30`), and a stay that follows a `<30` stay should count at
    least one inpatient visit in the year before it. Both are also computed in the reverse order for contrast.
    """
    s = df.assign(_e=pd.to_numeric(df["encounter_id"])).sort_values(["patient_id", "_e"])
    g = s.groupby("patient_id", sort=False)
    k, n = g.cumcount(), g["_e"].transform("size")
    multi = n > 1
    out = {"patients_with_repeat_encounters": int((g.size() > 1).sum()),
           "non_last_with_readmission_label": _share(s["readmit_any"][multi & (k < n - 1)]),
           "last_with_readmission_label": _share(s["readmit_any"][multi & (k == n - 1)])}
    prev = g[label].shift(1)
    out["after_lt30_with_prior_inpatient"] = _share((s["n_inpatient_prior_year"] >= 1)[prev == 1])
    s_rev = s.sort_values(["patient_id", "_e"], ascending=[True, False])
    prev_rev = s_rev.groupby("patient_id", sort=False)[label].shift(1)
    out["after_lt30_with_prior_inpatient_reversed"] = _share((s_rev["n_inpatient_prior_year"] >= 1)[prev_rev == 1])
    return out


AUC_ALERT = 0.70


def single_feature_screen(train: pd.DataFrame, feature_cols: list[str], label: str, top: int = 8) -> dict:
    """ROC-AUC of each feature alone on the training slice (the larger of AUC and 1 - AUC). A single feature far
    above the full model would point at a leak. The test slice is not used."""
    y = train[label].astype(int)
    rows = []
    for c in feature_cols:
        x = train[c].astype(float)
        if x.nunique() < 2:
            continue
        a = float(roc_auc_score(y, x))
        rows.append({"feature": c, "roc_auc_alone": round(max(a, 1 - a), 4)})
    rows.sort(key=lambda r: -r["roc_auc_alone"])
    return {"on": "training slice", "top": rows[:top],
            "any_above_alert": any(r["roc_auc_alone"] > AUC_ALERT for r in rows), "alert": AUC_ALERT}


def run_tracks(df: pd.DataFrame, data_info: dict, n_configs: int = TUNE_CONFIGS, folds: int = TUNE_FOLDS) -> dict:
    """Both tracks and both cohorts on one patient split; returns everything the report needs.

    The full track's hyperparameters are tuned once, on the all-encounters training slice. The first-encounter
    cohort has the same patients, so the same seed puts each of them in the same slice, and those settings were
    chosen without its calibration or test rows.
    """
    first = uci.first_encounters(df)
    main, s_main = run(df, data_info, cohort="all encounters", return_scores=True)
    main_first = run(first, data_info, cohort="first encounter per patient")

    d = df.copy()
    d[uci.FULL_FEATURE_COLS] = d[uci.FULL_FEATURE_COLS].astype(float)
    train, cal, test = patient_split(d)
    tuning = tune(train, uci.FULL_FEATURE_COLS, uci.LABEL, n_configs, folds)
    fit = fit_tuned(tuning["params"])
    full, s_full = run(df, data_info, uci.FULL_FEATURE_COLS, cohort="all encounters", fit=fit, return_scores=True)
    full["tuning"] = tuning
    full_first = run(first, data_info, uci.FULL_FEATURE_COLS, cohort="first encounter per patient", fit=fit)

    same_test = s_main["encounter_id"].tolist() == s_full["encounter_id"].tolist()
    if not same_test:
        raise RuntimeError("the two tracks did not score the same test encounters")
    slices = [set(x["patient_id"]) for x in (train, cal, test)]
    first_split = patient_split(first)
    comparison = {"same_test_encounters": same_test, "test_encounters": len(s_main),
                  "test_ids_sha256_16": _ids_digest(s_main["encounter_id"]),
                  "full_minus_pipeline": paired_bootstrap(s_main["patient_id"], s_main["y"], s_main["p"],
                                                          s_full["p"])}
    leakage = {
        "patients_in_two_slices": len(slices[0] & slices[1]) + len(slices[0] & slices[2]) + len(slices[1] & slices[2]),
        "first_encounter_test_patients_same": set(first_split[2]["patient_id"]) == slices[2],
        "tuning_rows_equal_train_rows": tuning["rows"] == len(train),
        "patients_in_two_tuning_folds": tuning["patients_in_two_folds"],
        "first_encounters_with_history": int((first[uci.HISTORY_COLS].sum(axis=1) > 0).sum()),
        "chronology": chronology_check(df),
        "single_feature_screen": single_feature_screen(train, uci.FULL_FEATURE_COLS, uci.LABEL),
        "full_test_roc_auc_above_alert": bool((full["result"]["test"]["roc_auc"] or 0) > AUC_ALERT),
        "alert": AUC_ALERT,
    }
    return {"main": main, "first_encounter": main_first, "full": full, "full_first_encounter": full_first,
            "comparison": comparison, "leakage": leakage}
