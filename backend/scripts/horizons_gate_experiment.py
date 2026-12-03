"""7 and 14-day horizons, the missed-appointments input and the promotion gate rule (2026-12-03 experiment).

    cd backend
    python -I scripts/horizons_gate_experiment.py horizons   # FR-3.1.1: the four candidate horizons + ceiling
    python -I scripts/horizons_gate_experiment.py missed     # missed_appts_90d, before and after (simulated clinic DB)
    python -I scripts/horizons_gate_experiment.py gate       # today's gate rule and the softer one on those candidates
    python -I scripts/horizons_gate_experiment.py gate --inputs history   # the same on PR #118's history inputs

Local Postgres only (DATABASE_URL_SYNC). Nothing here changes the live pipeline: no model file, current.json or
metrics.json is written, and `python -m app.ml.train` still trains app.ml.train.TARGETS on FEATURE_COLS. Selection
and calibration use the calibration (validation) slice only, with the live rule (app.ml.train / fr314_experiment);
the test slice is read once for the report, with 95% patient bootstrap intervals. Writes
docs/metrics/<mode>-2026-12-03.json (or --out).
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
from app.ml import retrain  # noqa: E402
from app.ml import train as tr  # noqa: E402

logger = logging.getLogger("horizons_gate_experiment")
ALGORITHMS = ("logreg", "xgboost", "lightgbm", "ensemble")


def _capture(store: dict):
    """A fit function for fx.evaluate that keeps the fitted candidates (the selected one gets calibrated in place)."""
    def fit(X, y):
        store.clear()
        store.update(tr.fit_candidates(X, y))
        return store
    return fit


def _ceiling(test, target, risk) -> dict:
    y = test[target].astype(int).to_numpy()
    return {"what": "the planted rule's risk itself, scored on the test patients (no training)",
            "test_roc_auc": fx._auc(y, risk), "test_roc_auc_95": fx._interval(test["patient_id"], y, risk)}


def _positives(train, cal, test, target) -> dict:
    return {s: int(d[target].sum()) for s, d in (("train", train), ("calibration", cal), ("test", test))}


# ━━━ step 1: 7 and 14-day horizons ━━━

def run_horizons(args) -> dict:
    df, info = hz.load("postgres")
    df[tr.FEATURE_COLS] = df[tr.FEATURE_COLS].astype(float).fillna(0)
    train, cal, test = tr.time_split(df)
    risk = fx.planted_risk_for(test["patient_id"], info["index_date"]).to_numpy()
    out = {"mode": "horizons", "data": {**info, "n_patients": len(df)},
           "split": {"method": "time-ordered by patient_time (app.ml.train.time_split)", "fractions": list(tr.SPLIT),
                     "train": len(train), "calibration": len(cal), "test": len(test)},
           "feature_cols": tr.FEATURE_COLS, "label_windows": info["candidate_label_windows"], "targets": {}}
    for target in hz.CANDIDATE_TARGETS:
        res, _ = fx.evaluate(train, cal, test, tr.FEATURE_COLS, target)
        out["targets"][target] = {"ceiling": _ceiling(test, target, risk), **res}
        logger.info("%s: positives %s, ceiling %s, selected %s %s", target, res["positives"],
                    out["targets"][target]["ceiling"]["test_roc_auc"], res["selected"], res["selected_test_roc_auc"])
    return out


# ━━━ step 2: missed appointments in the 90 days before the index date ━━━

def _appointment_coverage(df, info, train, cal, test) -> dict:
    """Which patients and days have appointment rows in the feature window [index - 90 days, index)."""
    from sqlalchemy import text

    from app.data.database_pg import get_sync_engine
    idx = pd.Timestamp(info["index_date"])
    start = idx - pd.Timedelta(days=tr.MISSED_APPT_DAYS)
    with get_sync_engine().connect() as conn:
        if conn.execute(text("SELECT to_regclass('appointment_history')")).scalar() is None:
            return {"table": "missing (the simulated clinic never ran)"}
        appts = pd.read_sql(text("SELECT patient_id::text AS patient_id, appointment_date, status "
                                 "FROM appointment_history"), conn)
        sim = conn.execute(text("SELECT MIN(day), MAX(day), COUNT(*) FROM sim_days")).one()
    appts["appointment_date"] = pd.to_datetime(appts["appointment_date"])
    win = appts[(appts["appointment_date"] >= start) & (appts["appointment_date"] < idx)]
    first = appts["appointment_date"].min()
    covered = max(0, (idx - max(start, first)).days) if pd.notna(first) else 0

    def per_slice(s):
        ids = set(s["patient_id"].astype(str))
        w = win[win["patient_id"].isin(ids)]
        return {"patients": len(ids), "with_an_appointment_in_window": int(w["patient_id"].nunique()),
                "with_a_missed_appointment_in_window": int(w.loc[w["status"] == "missed", "patient_id"].nunique()),
                "appointments_in_window": len(w), "missed_in_window": int((w["status"] == "missed").sum())}
    return {"table": "appointment_history (simulated clinic only)",
            "simulated_days": {"first": str(sim[0]), "last": str(sim[1]), "count": int(sim[2])},
            "first_appointment": str(first.date()) if pd.notna(first) else None,
            "all_rows": {"patients": int(appts["patient_id"].nunique()), "appointments": len(appts),
                         "missed": int((appts["status"] == "missed").sum())},
            "feature_window": [str(start.date()), str(idx.date())],
            "window_days_with_appointment_history": covered, "window_days": tr.MISSED_APPT_DAYS,
            "slices": {"train": per_slice(train), "calibration": per_slice(cal), "test": per_slice(test)}}


# the candidate inputs the gate can compare: step 2's missed appointments, or PR #118's history inputs
INPUTS = {"missed": tr.APPOINTMENT_FEATURE_COLS, "history": tr.HISTORY_FEATURE_COLS}


def load_frame(inputs="missed"):
    df, info = tr.load_postgres()
    load_extra = tr.load_appointments if inputs == "missed" else tr.load_history
    df = df.merge(load_extra(df["patient_id"], info["index_date"]), left_on="patient_id", right_index=True, how="left")
    cols = tr.FEATURE_COLS + INPUTS[inputs]
    df[cols] = df[cols].astype(float).fillna(0)
    return df, info


def missed_models(train, cal, test, target, extra=tr.APPOINTMENT_FEATURE_COLS) -> tuple[dict, dict]:
    """before (FEATURE_COLS) and after (+ extra, default missed_appts_90d): the report and the fitted candidates."""
    before_models, after_models = {}, {}
    b, sb = fx.evaluate(train, cal, test, tr.FEATURE_COLS, target, _capture(before_models))
    a, sa = fx.evaluate(train, cal, test, tr.FEATURE_COLS + list(extra), target,
                        _capture(after_models))
    report = {"before": b, "after": a, "after_minus_before_roc_auc_95": fx.compare(test, target, sb, sa)}
    return report, {"before": dict(before_models), "after": dict(after_models),
                    "selected": {"before": b["selected"], "after": a["selected"]}}


def run_missed(args) -> dict:
    df, info = load_frame("missed")
    train, cal, test = tr.time_split(df)
    risk = fx.planted_risk_for(test["patient_id"], info["index_date"]).to_numpy()
    out = {"mode": "missed", "data": {**info, "n_patients": len(df)},
           "split": {"method": "time-ordered by patient_time (app.ml.train.time_split)", "fractions": list(tr.SPLIT),
                     "train": len(train), "calibration": len(cal), "test": len(test)},
           "appointment_features": tr.APPOINTMENT_FEATURE_COLS,
           "coverage": _appointment_coverage(df, info, train, cal, test), "targets": {}}
    for target in tr.TARGETS:
        report, _ = missed_models(train, cal, test, target)
        report["ceiling"] = _ceiling(test, target, risk)
        report["single_feature_train_roc_auc"] = {c: fx._auc(train[target].astype(int), train[c])
                                                  for c in tr.APPOINTMENT_FEATURE_COLS}
        out["targets"][target] = report
        logger.info("%s: before %s %s, after %s %s, diff %s", target, report["before"]["selected"],
                    report["before"]["selected_test_roc_auc"], report["after"]["selected"],
                    report["after"]["selected_test_roc_auc"], report["after_minus_before_roc_auc_95"]["selected"])
    return out


# ━━━ step 3: the promotion gate's bias rule, today's and the softer one ━━━

def run_gate(args) -> dict:
    df, info = load_frame(args.inputs)
    train, cal, test = tr.time_split(df)
    models = {t: missed_models(train, cal, test, t, INPUTS[args.inputs])[1] for t in tr.TARGETS}
    # the incumbent: what the live rule would serve before the new input (the selected, calibrated model per target)
    incumbent = {t: {"model": m["before"][m["selected"]["before"]]} for t, m in models.items()}
    candidates = {f"after {a}": {t: {"model": m["after"][a]} for t, m in models.items()} for a in ALGORITHMS}
    candidates["after selected"] = {t: {"model": m["after"][m["selected"]["after"]]} for t, m in models.items()}
    out = {"mode": "gate", "inputs": INPUTS[args.inputs], "data": {**info, "n_patients": len(df)},
           "incumbent": {t: f"before (FEATURE_COLS), {m['selected']['before']}, calibrated" for t, m in models.items()},
           "candidates": {k: (f"FEATURE_COLS + {', '.join(INPUTS[args.inputs])}, " +
                              ("the selected model per target, calibrated" if k == "after selected" else
                               f"{k.removeprefix('after ')} as fitted (calibrated only where it is the selected model)"))
                          for k in candidates},
           "selected_after": {t: m["selected"]["after"] for t, m in models.items()},
           "rules": {"pair (today)": f"no stable group pair's AUC gap wider than the current model's by more than "
                                     f"{retrain.BIAS_GAP_WIDENING} (point estimate)",
                     "max_gap_interval (softer)": "per dimension, the largest gap between stable groups; block only "
                                                  "when the 95% bootstrap interval of its widening lies wholly above "
                                                  f"{retrain.BIAS_GAP_WIDENING}"},
           "bootstrap_rounds": args.rounds, "results": {}}
    for name, cand in candidates.items():
        today = retrain.promotion_gate(cand, incumbent, test, override_targets=(), rule="pair")
        soft = retrain.promotion_gate(cand, incumbent, test, override_targets=(), rule="max_gap_interval",
                                      rounds=args.rounds)
        auc_reasons = [r for r in today["reasons"] if "ROC-AUC" in r or "one class" in r]
        today_bias = [r for r in today["reasons"] if r not in auc_reasons]
        soft_bias = [r for r in soft["reasons"] if r not in auc_reasons]
        out["results"][name] = {
            "pair (today)": {"promote": today["promote"], "bias_check_passes": not today_bias,
                             "bias_blocks": today_bias},
            "max_gap_interval (softer)": {"promote": soft["promote"], "bias_check_passes": not soft_bias,
                                          "bias_blocks": soft_bias,
                                          "widening": {t: e.get("max_gap_by_dimension") for t, e in
                                                       soft["targets"].items()}},
            "auc_check_blocks": auc_reasons,
            "per_target": {t: {k: today["targets"][t].get(k) for k in ("candidate_roc_auc", "current_roc_auc",
                                                                       "positives", "max_gap_widening")}
                           for t in today["targets"]}}
        logger.info("%s: today %s, softer %s", name, today["promote"], soft["promote"])
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=["horizons", "missed", "gate"])
    ap.add_argument("--rounds", type=int, default=retrain.BIAS_BOOTSTRAP_ROUNDS, help="gate bootstrap rounds")
    ap.add_argument("--inputs", choices=list(INPUTS), default="missed", help="gate: the candidates' added inputs")
    ap.add_argument("--out", help="output directory (default docs/metrics)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    result = {"horizons": run_horizons, "missed": run_missed, "gate": run_gate}[args.mode](args)
    result["created_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    out_dir = Path(args.out) if args.out else REPO / "docs" / "metrics"
    name = "gate-history" if args.mode == "gate" and args.inputs == "history" else args.mode
    path = out_dir / f"{name}-2026-12-03.json"
    path.write_text(json.dumps(result, indent=2, default=str) + "\n")
    logger.info("wrote %s", path)
    return result


if __name__ == "__main__":
    main()
