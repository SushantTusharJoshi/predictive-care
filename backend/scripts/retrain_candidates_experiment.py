"""Retrain candidates on every target with every input set and a stacked meta-learner (2026-12-05).

    cd backend
    python -I scripts/retrain_candidates_experiment.py train                    # every candidate, target and input set

Local Postgres only (DATABASE_URL_SYNC). Nothing here changes the live pipeline: `python -m app.ml.train` still trains
app.ml.train.TARGETS on FEATURE_COLS with the four live candidates, and nothing writes a model file, current.json or
metrics.json. Targets: the live 30 and 90-day targets and the 7 and 14-day
candidates (app.ml.horizons). Input sets: `live` (FEATURE_COLS), `prior` (+ the PR #118 history inputs and PR #122
missed appointments) and `all` (+ the trend inputs, TREND_FEATURE_COLS). Candidates: the four live ones plus the
stacked meta-learner (app.ml.train.fit_stacked). Selection is the live rule on the calibration (validation) slice
only (best ROC-AUC, ties to the simpler model); the test slice is read once for the report, with 95% patient
bootstrap intervals, and the ceiling is the planted rule's own risk on the test patients. Writes
docs/metrics/retrain-<mode>-2026-12-05.json (or --out).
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
for p in (BACKEND, BACKEND / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import fr314_experiment as fx  # noqa: E402
import pandas as pd  # noqa: E402

from app.ml import horizons as hz  # noqa: E402
from app.ml import train as tr  # noqa: E402

logger = logging.getLogger("retrain_candidates_experiment")
ALL_TARGETS = tr.TARGETS + hz.CANDIDATE_TARGETS
PRIOR_COLS = tr.FEATURE_COLS + tr.HISTORY_FEATURE_COLS + tr.APPOINTMENT_FEATURE_COLS
INPUT_SETS = {"live": tr.FEATURE_COLS, "prior": PRIOR_COLS, "all": PRIOR_COLS + tr.TREND_FEATURE_COLS}
ALGORITHMS = ("logreg", "xgboost", "lightgbm", "ensemble", "stacked")   # in order of simplicity


def fit_all(X, y) -> dict:
    """The four live candidates and the stacked meta-learner over them, all on the training slice."""
    candidates = tr.fit_candidates(X, y)
    candidates["stacked"] = tr.fit_stacked(X, y, candidates)
    return candidates


def load_frame() -> tuple[pd.DataFrame, dict]:
    """Live features and labels, every candidate input (all from rows before the index date) and the 7 and 14-day
    labels, one row per patient."""
    df, info = tr.load_postgres()
    idx = info["index_date"]
    for load in (tr.load_history, tr.load_appointments, tr.load_trends):
        df = df.merge(load(df["patient_id"], idx), left_on="patient_id", right_index=True, how="left")
    df = hz.with_labels(df, hz.load_horizon_labels(df["patient_id"], idx))
    cols = INPUT_SETS["all"]
    df[cols] = df[cols].astype(float).fillna(0)
    return df, info


def _ceiling(test, target, risk) -> dict:
    y = test[target].astype(int).to_numpy()
    return {"test_roc_auc": fx._auc(y, risk), "test_roc_auc_95": fx._interval(test["patient_id"], y, risk)}


# ━━━ train: every candidate on every target and input set ━━━

def run_train(args) -> dict:
    df, info = load_frame()
    train, cal, test = tr.time_split(df)
    risk = fx.planted_risk_for(test["patient_id"], info["index_date"]).to_numpy()
    out = {"mode": "train", "data": {**info, "n_patients": len(df)},
           "split": {"method": "time-ordered by patient_time (app.ml.train.time_split)", "fractions": list(tr.SPLIT),
                     "train": len(train), "calibration": len(cal), "test": len(test)},
           "input_sets": INPUT_SETS, "algorithms": list(ALGORITHMS),
           "coverage": {c: {"non_zero_train": int((train[c] != 0).sum()), "distinct": int(df[c].nunique())}
                        for c in INPUT_SETS["all"] if c not in tr.FEATURE_COLS},
           "targets": {}}
    for target in ALL_TARGETS:
        res = {"ceiling": _ceiling(test, target, risk), "sets": {}}
        scores = {}
        for name, cols in INPUT_SETS.items():
            res["sets"][name], scores[name] = fx.evaluate(train, cal, test, cols, target, fit_all)
        res["positives"] = res["sets"]["live"]["positives"]
        res["all_minus_live_roc_auc_95"] = fx.compare(test, target, scores["live"], scores["all"])
        res["all_minus_prior_roc_auc_95"] = fx.compare(test, target, scores["prior"], scores["all"])
        res["validation_winner"] = {n: s["selected"] for n, s in res["sets"].items()}
        out["targets"][target] = res
        logger.info("%s: ceiling %s; selected %s", target, res["ceiling"]["test_roc_auc"],
                    {n: (s["selected"], s["selected_test_roc_auc"]) for n, s in res["sets"].items()})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=["train"])
    ap.add_argument("--out", help="output directory (default docs/metrics)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    result = {"train": run_train}[args.mode](args)
    result["created_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    path = (Path(args.out) if args.out else REPO / "docs" / "metrics") / f"retrain-{args.mode}-2026-12-05.json"
    path.write_text(json.dumps(result, indent=2, default=str) + "\n")
    logger.info("wrote %s", path)
    return result


if __name__ == "__main__":
    main()
