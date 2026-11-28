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
"""
from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score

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
                 feature_cols: list[str], label: str) -> tuple[RiskModel | None, dict]:
    """app.ml.train.train_target with the feature list and label passed in."""
    Xtr, Xcal, Xte = train[feature_cols], cal[feature_cols], test[feature_cols]
    ytr, ycal, yte = train[label].astype(int), cal[label].astype(int), test[label].astype(int)
    info = {"positive_rate": {"train": round(float(ytr.mean()), 4), "calibration": round(float(ycal.mean()), 4),
                              "test": round(float(yte.mean()), 4)},
            "positives": {"train": int(ytr.sum()), "calibration": int(ycal.sum()), "test": int(yte.sum())}}
    if ytr.nunique() < 2:
        info["skipped"] = "training slice has a single class"
        return None, info

    candidates = tr.fit_candidates(Xtr, ytr)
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
    return model, info


def _slice_info(s: pd.DataFrame, label: str) -> dict:
    return {"rows": len(s), "patients": int(s["patient_id"].nunique()), "positives": int(s[label].sum())}


def run(df: pd.DataFrame, data_info: dict, feature_cols=uci.FEATURE_COLS, label: str = uci.LABEL,
        cohort: str = "all encounters") -> dict:
    """Split by patient, train and report one cohort. Returns a metrics dict (no model is saved)."""
    df = df.copy()
    df[feature_cols] = df[feature_cols].astype(float)
    train, cal, test = patient_split(df)
    model, info = train_target(train, cal, test, list(feature_cols), label)
    return {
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
