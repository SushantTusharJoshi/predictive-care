"""FR-3.1.4 feature experiment: the planted-signal ceiling, then every candidate before and after the new inputs.

    cd backend
    python -I scripts/fr314_experiment.py synthetic             # local Postgres (DATABASE_URL_SYNC), planted data
    python -I scripts/fr314_experiment.py memory --n 20000      # in-memory sanity cohort: its ceiling only
    python -I scripts/fr314_experiment.py uci --data DATA_DIR   # UCI benchmark, both tracks, + charlson_index

Nothing here changes the live pipeline: `python -m app.ml.train` still trains on app.ml.train.FEATURE_COLS, and no
model file is written. Per target and feature set: fit the four live candidates on the training slice, pick the best
ROC-AUC on the calibration (validation) slice, calibrate it there, then read the test slice once. Every candidate's
test ROC-AUC carries a 95% patient bootstrap interval; before and after are compared on the same resampled patients.
Writes docs/metrics/fr-3-1-4-<mode>.json (docs/benchmark/fr-3-1-4-uci.json for uci).
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
REPO = BACKEND.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from sklearn.metrics import roc_auc_score  # noqa: E402

from app.ml import train as tr  # noqa: E402
from app.ml.benchmark import pipeline as bp  # noqa: E402

logger = logging.getLogger("fr314_experiment")


def _auc(y, p):
    return round(float(roc_auc_score(y, p)), 4) if len(set(np.asarray(y).tolist())) == 2 else None


def _interval(patients, y, p) -> list | None:
    return bp.patient_bootstrap(patients, y, p)["roc_auc_95"]


def evaluate(train, cal, test, feature_cols, label, fit=tr.fit_candidates, patient_col="patient_id") -> dict:
    """The live selection rule on one feature set; returns the report and the test scores for paired comparison."""
    Xtr, Xcal, Xte = (s[feature_cols].astype(float) for s in (train, cal, test))
    ytr, ycal, yte = (s[label].astype(int).to_numpy() for s in (train, cal, test))
    candidates = fit(Xtr, pd.Series(ytr, index=Xtr.index))
    rows, scores = {}, {}
    for name, m in candidates.items():
        p_cal, p_te = m.raw_proba(Xcal), m.raw_proba(Xte)
        scores[name] = p_te
        rows[name] = {"calibration_roc_auc": _auc(ycal, p_cal),
                      "calibration_roc_auc_95": _interval(cal[patient_col], ycal, p_cal),
                      "test_roc_auc": _auc(yte, p_te), "test_roc_auc_95": _interval(test[patient_col], yte, p_te)}
    selected = max(rows, key=lambda n: -1 if rows[n]["calibration_roc_auc"] is None else rows[n]["calibration_roc_auc"])
    model = candidates[selected]
    calibration = tr.fit_calibration(model, Xcal, ycal)
    p_sel = model.predict_proba(Xte)[:, 1]
    scores["selected"] = p_sel
    out = {"feature_cols": list(feature_cols), "positives": {"train": int(ytr.sum()), "calibration": int(ycal.sum()),
                                                              "test": int(yte.sum())},
           "candidates": rows, "selected": selected, "selected_by": "ROC-AUC on the calibration slice",
           "calibration": calibration.get("method") or calibration["status"],
           "selected_test_roc_auc_raw": rows[selected]["test_roc_auc"],
           "selected_test_roc_auc": _auc(yte, p_sel), "selected_test_roc_auc_95": _interval(test[patient_col], yte, p_sel),
           "distinct_test_scores_after_calibration": int(len(np.unique(np.round(p_sel, 8))))}
    return out, scores


def compare(test, label, before: dict, after: dict, patient_col="patient_id") -> dict:
    """After minus before, per candidate and for the selected model, on the same resampled test patients."""
    y = test[label].astype(int).to_numpy()
    return {name: bp.paired_bootstrap(test[patient_col], y, before[name], after[name])["roc_auc_diff_95"]
            for name in before}


def before_after(train, cal, test, label, cols_before, cols_after, fit=tr.fit_candidates) -> dict:
    b, sb = evaluate(train, cal, test, cols_before, label, fit)
    a, sa = evaluate(train, cal, test, cols_after, label, fit)
    return {"before": b, "after": a, "after_minus_before_roc_auc_95": compare(test, label, sb, sa)}


# ━━━ synthetic (planted) data ━━━

def planted_risk_for(patient_ids, index_date) -> pd.Series:
    """The planted rule's own risk for each patient, from the same pre-index inputs rearrange_outcomes read."""
    from sqlalchemy import text

    from app.data import rearrange_outcomes as ro
    from app.data.database_pg import get_sync_engine
    with get_sync_engine().connect() as conn:
        feats = pd.read_sql(text(ro._FEATURES_SQL), conn, params={"idx": index_date})
    return ro.planted_risk(feats).reindex(pd.Series(patient_ids).astype(str).to_numpy())


def run_synthetic(args) -> dict:
    df, info = tr.load_postgres()
    hist = tr.load_history(df["patient_id"], info["index_date"])
    appts = tr.load_appointments(df["patient_id"], info["index_date"])
    df = df.merge(hist, left_on="patient_id", right_index=True, how="left")
    df = df.merge(appts, left_on="patient_id", right_index=True, how="left")
    cols = tr.FEATURE_COLS + tr.HISTORY_FEATURE_COLS + tr.APPOINTMENT_FEATURE_COLS
    df[cols] = df[cols].astype(float).fillna(0)
    train, cal, test = tr.time_split(df)
    risk = planted_risk_for(test["patient_id"], info["index_date"]).to_numpy()
    out = {"mode": "synthetic", "data": {**info, "n_patients": len(df)},
           "split": {"method": "time-ordered by patient_time (app.ml.train.time_split)", "fractions": list(tr.SPLIT),
                     "train": len(train), "calibration": len(cal), "test": len(test)},
           "history_features": tr.HISTORY_FEATURE_COLS, "appointment_features": tr.APPOINTMENT_FEATURE_COLS,
           "targets": {}}
    for target in tr.TARGETS:
        y = test[target].astype(int).to_numpy()
        res = {"ceiling": {"what": "the planted rule's risk itself, scored on the test patients (no training)",
                           "test_roc_auc": _auc(y, risk), "test_roc_auc_95": _interval(test["patient_id"], y, risk)}}
        res.update(before_after(train, cal, test, target, tr.FEATURE_COLS, tr.FEATURE_COLS + tr.HISTORY_FEATURE_COLS))
        hist_only = {c: _auc(train[target].astype(int), train[c]) for c in tr.HISTORY_FEATURE_COLS}
        res["single_feature_train_roc_auc"] = hist_only
        # missed appointments (from the simulated clinic's appointment_history) on their own, next to the live set
        res["missed_appointments"] = before_after(train, cal, test, target, tr.FEATURE_COLS,
                                                  tr.FEATURE_COLS + tr.APPOINTMENT_FEATURE_COLS)
        res["missed_appointments"]["single_feature_train_roc_auc"] = {
            c: _auc(train[target].astype(int), train[c]) for c in tr.APPOINTMENT_FEATURE_COLS}
        out["targets"][target] = res
        logger.info("%s: ceiling %s, before %s %s, after %s %s", target, res["ceiling"]["test_roc_auc"],
                    res["before"]["selected"], res["before"]["selected_test_roc_auc"], res["after"]["selected"],
                    res["after"]["selected_test_roc_auc"])
    return out


# ━━━ in-memory sanity cohort ━━━

def run_memory(args) -> dict:
    df, info = tr.load_memory(args.n)
    df[tr.FEATURE_COLS] = df[tr.FEATURE_COLS].astype(float).fillna(0)
    _, _, test = tr.time_split(df)
    # the noise-free part of load_memory's logistic outcome (same formula; the intercept does not change AUC)
    base = (3.0 * (1 - test.adherence_rate_90d / 100) + 0.5 * test.n_diagnoses / 2 + 0.7 * test.smoker
            + 0.4 * test.n_sdoh_risks / 2 + 0.03 * np.maximum(0, test.age - 50) + 0.5 * test.insurance_uninsured)
    out = {"mode": "memory", "data": info, "targets": {}}
    for target in tr.TARGETS:
        y = test[target].astype(int).to_numpy()
        out["targets"][target] = {"ceiling": {"what": "noise-free logit of load_memory's outcome on the test slice",
                                              "test_roc_auc": _auc(y, base),
                                              "test_roc_auc_95": _interval(test["patient_id"], y, base.to_numpy())}}
        logger.info("%s: ceiling %s", target, out["targets"][target]["ceiling"]["test_roc_auc"])
    return out


# ━━━ UCI benchmark ━━━

def run_uci(args) -> dict:
    from app.ml.benchmark import uci_diabetes as uci
    data = Path(args.data)
    sha = uci.verify(data / uci.ARCHIVE_NAME)
    df, info = uci.load(data)
    train, cal, test = bp.patient_split(df)
    published = json.loads((REPO / "docs" / "benchmark" / "uci-diabetes.json").read_text())
    params = published["full"]["tuning"]["params"]   # tuned on the training slice before this change
    out = {"mode": "uci", "data": {**info, "archive_sha256": sha},
           "split": {"method": "patient-grouped random split, seed 42 (benchmark.pipeline.patient_split)",
                     "test_rows": len(test), "test_patients": int(test["patient_id"].nunique()),
                     "test_positives": int(test[uci.LABEL].sum())},
           "new_features": uci.SEVERITY_COLS,
           "already_in_both_tracks": ["n_outpatient_prior_year", "n_emergency_prior_year", "n_inpatient_prior_year"],
           "full_track_hyperparameters": "the published full track's tuned settings (docs/benchmark/uci-diabetes.json)",
           "targets": {"pipeline_compatible": before_after(train, cal, test, uci.LABEL, uci.FEATURE_COLS,
                                                           uci.FEATURE_COLS + uci.SEVERITY_COLS),
                       "full_feature": before_after(train, cal, test, uci.LABEL, uci.FULL_FEATURE_COLS,
                                                    uci.FULL_FEATURE_COLS + uci.SEVERITY_COLS, bp.fit_tuned(params))}}
    for k, r in out["targets"].items():
        logger.info("%s: before %s %s, after %s %s", k, r["before"]["selected"], r["before"]["selected_test_roc_auc"],
                    r["after"]["selected"], r["after"]["selected_test_roc_auc"])
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=["synthetic", "memory", "uci"])
    ap.add_argument("--n", type=int, default=20000, help="patients for memory")
    ap.add_argument("--data", help="UCI data directory (the --dest used for uci_diabetes.py fetch)")
    ap.add_argument("--out", help="output directory (default docs/benchmark for uci, docs/metrics otherwise)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    result = {"synthetic": run_synthetic, "memory": run_memory, "uci": run_uci}[args.mode](args)
    result["created_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    out_dir = Path(args.out) if args.out else REPO / "docs" / ("benchmark" if args.mode == "uci" else "metrics")
    path = out_dir / f"fr-3-1-4-{args.mode}.json"
    path.write_text(json.dumps(result, indent=2, default=str) + "\n")
    logger.info("wrote %s", path)
    return result


if __name__ == "__main__":
    main()
