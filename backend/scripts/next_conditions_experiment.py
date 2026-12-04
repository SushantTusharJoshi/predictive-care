"""FR-3.1.5 next illness, top 3 (2026-12-04 experiment): candidates, validation-only selection, one test read.

    cd backend
    python -I scripts/next_conditions_experiment.py                       # writes docs/metrics/next-illness-2026-12-04.json
    python -I scripts/next_conditions_experiment.py --model-dir DIR       # also writes the selected candidate file

Local Postgres only (DATABASE_URL_SYNC). Nothing here changes the live pipeline: no model file, current.json or
metrics.json is written (the candidate file goes only to --model-dir, and the API reads it only when
NEXT_CONDITIONS_ENABLED is true). Cohort and split: app.ml.train.load_postgres and the live time split 70/10/20.
The index date for this target is as_of - 365 days, so the whole 12-month label window lies inside the data.
Candidates (app.ml.next_conditions): the frequency baseline, logistic regression and LightGBM per group; the one
with the best top-3 hit rate on the calibration (validation) slice is selected, then the test slice is read once.
Every interval is a 95% patient bootstrap over the test slice (200 rounds).
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
REPO = BACKEND.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from sklearn.metrics import roc_auc_score  # noqa: E402

from app.ml import next_conditions as nc  # noqa: E402
from app.ml import train as tr  # noqa: E402
from app.ml.benchmark import pipeline as bp  # noqa: E402

logger = logging.getLogger("next_conditions_experiment")
ROUNDS = 200
MIN_GROUP_POSITIVES = 30   # per-group AUC only for groups with this many test positives (the brief)
# The fallback generator (app.data.ingest_synthea.generate_fallback, phase 7) draws each condition once per patient,
# independently, with these prevalences, and an onset uniform over 30 to 1,825 days before its clock. Nothing else
# feeds a diagnosis, so the best ranking of a patient's new groups is by prevalence among the groups not yet held.
GENERATOR_PREVALENCE = {"hypertension": 0.33, "diabetes_type2": 0.11, "osteoarthritis": 0.10, "asthma": 0.08,
                        "depression": 0.07, "copd": 0.06, "anxiety": 0.06, "ckd": 0.03, "heart_failure": 0.02,
                        "atrial_fibrillation": 0.02}


def _ci(values) -> list | None:
    return [round(float(np.percentile(values, 2.5)), 4), round(float(np.percentile(values, 97.5)), 4)] if len(values) else None


def hit_rate(h: np.ndarray, rounds: int = ROUNDS, seed: int = tr.SEED) -> dict:
    """Mean hit and its 95% bootstrap interval over the patients with a new group (one row each)."""
    rng = np.random.default_rng(seed)
    boots = [h[rng.integers(0, len(h), len(h))].mean() for _ in range(rounds)] if len(h) else []
    return {"value": round(float(h.mean()), 4) if len(h) else None, "ci_95": _ci(boots), "patients": int(len(h))}


def picks_of(model, X) -> list[list[str]]:
    return [[model.groups[j] for j in row] for row in model.top(X)]


def ceiling_picks(X: pd.DataFrame) -> list[list[str]]:
    order = sorted(GENERATOR_PREVALENCE, key=lambda g: -GENERATOR_PREVALENCE[g])
    held = X[nc.HELD_COLS].to_numpy() > 0
    cols = {g: i for i, g in enumerate(nc.GROUPS)}
    return [[g for g in order if not held[r, cols[g]]][:nc.TOP_K] for r in range(len(X))]


def group_aucs(model, X, Y, ids) -> dict:
    """Per group with at least MIN_GROUP_POSITIVES positives: ROC-AUC among the patients who did not have it."""
    s = model.scores(X)
    out = {}
    for j, g in enumerate(model.groups):
        at_risk = X[f"has_{g}"].to_numpy() == 0
        y, p = Y[g].to_numpy()[at_risk], s[at_risk, j]
        pos = int(y.sum())
        if pos < MIN_GROUP_POSITIVES:
            out[g] = {"positives": pos, "roc_auc": None, "note": f"fewer than {MIN_GROUP_POSITIVES} test positives"}
            continue
        auc = roc_auc_score(y, p) if len(set(np.round(p, 12).tolist())) > 1 else 0.5
        ci = bp.patient_bootstrap(np.asarray(ids)[at_risk], y, p, rounds=ROUNDS)["roc_auc_95"]
        out[g] = {"positives": pos, "at_risk": int(at_risk.sum()), "roc_auc": round(float(auc), 4), "roc_auc_95": ci}
    return out


def run(args) -> tuple[dict, nc.NextConditionsModel]:
    df, info = tr.load_postgres()
    as_of = pd.Timestamp(info["as_of"]).date()
    index = as_of - timedelta(days=nc.WINDOW_DAYS)
    from sqlalchemy import text

    from app.data.database_pg import get_sync_engine
    with get_sync_engine().connect() as conn:
        dx = pd.read_sql(text("SELECT patient_id::text AS patient_id, condition, onset_date, icd10_code "
                              "FROM diagnoses"), conn)
    X = nc.features(df, dx, index)
    Y = nc.labels(df["patient_id"], dx, index)
    train, cal, test = tr.time_split(df)
    sl = {n: s["patient_id"].astype(str).to_numpy() for n, s in (("train", train), ("calibration", cal), ("test", test))}

    cands = {a: nc.NextConditionsModel(a).fit(X.loc[sl["train"]], Y.loc[sl["train"]]) for a in nc.ALGORITHMS}
    val = {a: hit_rate(nc.hits(Y.loc[sl["calibration"]], picks_of(m, X.loc[sl["calibration"]])))
           for a, m in cands.items()}
    # DECISION: best top-3 hit rate on the calibration slice; ties go to the simpler candidate (ALGORITHMS order)
    selected = max(nc.ALGORITHMS, key=lambda a: (val[a]["value"], -nc.ALGORITHMS.index(a)))
    Xte, Yte = X.loc[sl["test"]], Y.loc[sl["test"]]
    fixed = nc.fixed_top(Y.loc[sl["train"]])
    out = {
        "mode": "next-illness", "data": {**info, "n_patients": len(df)},
        "next_illness_index_date": str(index), "label_window": f"[{index}, {index + timedelta(days=nc.WINDOW_DAYS)})",
        "split": {"method": "time-ordered by patient_time (app.ml.train.time_split)", "fractions": list(tr.SPLIT),
                  **{n: len(v) for n, v in sl.items()}},
        "groups": {g: {"icd10": c, "name": n} for g, (c, n) in nc.GROUPS.items()},
        "icd10_code_column": {"distinct_codes": int(dx["icd10_code"].nunique()),
                              "codes_starting_with_E": round(float(dx["icd10_code"].str.startswith("E").mean()), 4),
                              "note": "placeholder codes from the generator; groups come from the condition name"},
        "input_cols": nc.INPUT_COLS,
        "new_group_positives": {n: {g: int(Y.loc[v][g].sum()) for g in nc.GROUPS} for n, v in sl.items()},
        "patients_with_a_new_group": {n: int((Y.loc[v].sum(axis=1) > 0).sum()) for n, v in sl.items()},
        "validation_top3_hit_rate": val, "selected": selected,
        "selected_by": "top-3 hit rate on the calibration slice",
        "test": {}, "baselines": {}, "ceiling": {},
        "target": {"requirement": "NFR-4.1.2", "top3_hit_rate": 0.70},
    }
    for a, m in cands.items():
        out["test"][a] = {"top3_hit_rate": hit_rate(nc.hits(Yte, picks_of(m, Xte))),
                          "group_roc_auc": group_aucs(m, Xte, Yte, sl["test"])}
    out["baselines"]["fixed_top3"] = {"groups": fixed, "what": "the 3 most common new groups in training, for everyone",
                                      "top3_hit_rate": hit_rate(nc.hits(Yte, [fixed] * len(Xte)))}
    out["baselines"]["frequency"] = {"what": "each group's training rate of new onset, top 3 not already held",
                                     "top3_hit_rate": out["test"]["frequency"]["top3_hit_rate"]}
    out["ceiling"] = {"what": ("the generator's own ranking: prevalence order among the groups not yet held (it plants "
                               "no next-diagnosis structure, so per-group ROC-AUC is 0.5 at best in expectation)"),
                      "prevalence": GENERATOR_PREVALENCE,
                      "top3_hit_rate": hit_rate(nc.hits(Yte, ceiling_picks(Xte)))}
    return out, cands[selected]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", help="output directory (default docs/metrics)")
    ap.add_argument("--model-dir", help="also write the selected candidate (next-conditions.pkl) here")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    result, model = run(args)
    if args.model_dir:
        result["candidate_file"] = nc.save(model, args.model_dir)
    result["created_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    path = (Path(args.out) if args.out else REPO / "docs" / "metrics") / "next-illness-2026-12-04.json"
    path.write_text(json.dumps(result, indent=2, default=str) + "\n")
    logger.info("selected %s; test top-3 %s; wrote %s", result["selected"],
                result["test"][result["selected"]]["top3_hit_rate"], path)
    return result


if __name__ == "__main__":
    main()
