"""Retrain candidates on every target with every input set, a stacked meta-learner, and the promotion gate (2026-12-05).

    cd backend
    python -I scripts/retrain_candidates_experiment.py train                    # every candidate, target and input set
    python -I scripts/retrain_candidates_experiment.py gate --model-dir DIR     # finished candidates, stored extras, gate
    python -I scripts/retrain_candidates_experiment.py gate --out-file PATH     # the same gate run, written to PATH

Local Postgres only (DATABASE_URL_SYNC). Nothing here changes the live pipeline: `python -m app.ml.train` still trains
app.ml.train.TARGETS on FEATURE_COLS with the four live candidates, and nothing writes current.json or metrics.json
(--model-dir writes versioned candidate bundles only). Targets: the live 30 and 90-day targets and the 7 and 14-day
candidates (app.ml.horizons). Input sets: `live` (FEATURE_COLS), `prior` (+ the PR #118 history inputs and PR #122
missed appointments) and `all` (+ the trend inputs, TREND_FEATURE_COLS). Candidates: the four live ones plus the
stacked meta-learner (app.ml.train.fit_stacked). Selection is the live rule on the calibration (validation) slice
only (best ROC-AUC, ties to the simpler model); the test slice is read once for the report, with 95% patient
bootstrap intervals, and the ceiling is the planted rule's own risk on the test patients. Writes
docs/metrics/retrain-<mode>-2026-12-05.json (or --out, or --out-file). The gate run also records, per target,
which bias dimensions each rule can judge on the test slice (judged_dimensions; 2026-12-05 gate blind spots).
"""
from __future__ import annotations

import argparse
import copy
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
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from sklearn.metrics import brier_score_loss  # noqa: E402

from app.ml import artifacts, drift, retrain, venn_abers  # noqa: E402
from app.ml import horizons as hz  # noqa: E402
from app.ml import train as tr  # noqa: E402

logger = logging.getLogger("retrain_candidates_experiment")
ALL_TARGETS = tr.TARGETS + hz.CANDIDATE_TARGETS
PRIOR_COLS = tr.FEATURE_COLS + tr.HISTORY_FEATURE_COLS + tr.APPOINTMENT_FEATURE_COLS
INPUT_SETS = {"live": tr.FEATURE_COLS, "prior": PRIOR_COLS, "all": PRIOR_COLS + tr.TREND_FEATURE_COLS}
ALGORITHMS = ("logreg", "xgboost", "lightgbm", "ensemble", "stacked")   # in order of simplicity
GATE_RULES = {"pair (live default)": {"rule": "pair"},
              "soft + cap + minimum + fallback": {"rule": "max_gap_interval", "point_cap": retrain.BIAS_POINT_CAP,
                                                  "min_positives": retrain.BIAS_MIN_POSITIVES}}
TARGET_GROUPS = {"live targets": tr.TARGETS, "7 and 14-day targets": hz.CANDIDATE_TARGETS}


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


def judged_dimensions(test: pd.DataFrame, target: str,
                      min_positives: int = GATE_RULES["soft + cap + minimum + fallback"]["min_positives"]) -> dict:
    """Which bias-audit dimensions (app.ml.train.demographic_groups) each gate rule can judge on this test slice. It
    depends on group sizes only (positives and negatives per group), not on any model's scores. `pair`: two or more
    groups with MIN_GROUP_FOR_AUC positives and negatives (the pair rule). Under the soft rule, as app.ml.retrain
    promotion_gate applies it: `soft` has two or more such groups that also reach min_positives; a dimension with
    fewer than two of them falls back to the pair rule and is `pair_fallback` when that has a pair to compare; the
    rest is `neither`."""
    y = test[target].astype(int).to_numpy()
    out = {"pair": [], "soft": [], "pair_fallback": [], "neither": []}
    for dim, groups in tr.demographic_groups(test).items():
        g = np.asarray(groups).astype(str)
        sizes = [(int(y[g == n].sum()), int((g == n).sum()) - int(y[g == n].sum())) for n in sorted(set(g.tolist()))]
        stable = [pos for pos, neg in sizes if pos >= tr.MIN_GROUP_FOR_AUC and neg >= tr.MIN_GROUP_FOR_AUC]
        if len(stable) >= 2:
            out["pair"].append(dim)
        if sum(pos >= min_positives for pos in stable) >= 2:
            out["soft"].append(dim)
        else:
            out["pair_fallback" if len(stable) >= 2 else "neither"].append(dim)
    return out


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


# ━━━ gate: finished candidates (as live training stores them) and the promotion gate ━━━

def candidate_table(models: dict, Xcal, ycal, Xte, yte) -> dict:
    """Every candidate's raw scores on calibration and test, as train_target's `candidates` table."""
    table = {}
    for name, m in models.items():
        p_cal, p_te = m.raw_proba(Xcal), m.raw_proba(Xte)
        t = tr.best_f1_threshold(ycal, p_cal)
        table[name] = {"calibration": tr.score_metrics(ycal, p_cal),
                       "test": {**tr.score_metrics(yte, p_te), **tr.threshold_metrics(yte, p_te, t)}}
    return table


def select_on_calibration(table: dict) -> str:
    """The live rule: best calibration-slice ROC-AUC, ties to the earlier (simpler) candidate."""
    return max(table, key=lambda n: -1 if table[n]["calibration"]["roc_auc"] is None else table[n]["calibration"]["roc_auc"])


def finish_candidate(model, target, train, cal, test, table: dict, selected_by: str) -> tuple[object, dict]:
    """Everything app.ml.train.train_target does after it picks a model, on a copy of `model`: calibration on the
    calibration slice (or the prior shift), the F1 threshold there, one test report with the calibrated range
    (Venn-Abers) and the CBPE reference, the train-score quantiles, the fairness table, the bias audit with its
    parity rates, and SHAP importances. The metrics have train_target's shape, so app.main.metrics_view reads them."""
    model = copy.deepcopy(model)
    cols = model.feature_cols
    Xtr, Xcal, Xte = train[cols].astype(float), cal[cols].astype(float), test[cols].astype(float)
    ytr, ycal, yte = train[target].astype(int), cal[target].astype(int), test[target].astype(int)
    info = {"positive_rate": {"train": round(float(ytr.mean()), 4), "calibration": round(float(ycal.mean()), 4),
                              "test": round(float(yte.mean()), 4)},
            "positives": {"train": int(ytr.sum()), "calibration": int(ycal.sum()), "test": int(yte.sum())},
            "candidates": table, "selected": model.algorithm, "selected_by": selected_by,
            "feature_cols": cols}
    info["calibration"] = tr.fit_calibration(model, Xcal, ycal)
    applied = info["calibration"]["status"] == "applied"
    if not applied:
        info["calibration"]["prior_shift"] = tr.prior_shift(model, Xtr, ytr)
    info["calibrated"] = applied
    model.threshold = tr.best_f1_threshold(ycal, model.predict_proba(Xcal)[:, 1])
    info["threshold"] = {"value": model.threshold, "rule": "max F1", "chosen_on": "calibration slice",
                         "valid": bool(ycal.sum() > 0)}
    raw_te, p_te = model.raw_proba(Xte), model.predict_proba(Xte)[:, 1]
    rel_raw, ece_raw = tr.reliability(yte, raw_te)
    rel_cal, ece_cal = tr.reliability(yte, p_te)
    test_m = {**tr.score_metrics(yte, p_te), **tr.threshold_metrics(yte, p_te, model.threshold),
              "f1_at_0_5": tr.threshold_metrics(yte, p_te, 0.5)["f1"],
              "brier_uncalibrated": round(float(brier_score_loss(yte, raw_te)), 4),
              "ece_uncalibrated": ece_raw, "ece": ece_cal,
              "reliability": rel_cal if model.calibrator else rel_raw}
    test_m["calibrated_metrics_valid"] = bool(applied and ece_cal is not None and ece_raw is not None
                                              and ece_cal <= ece_raw)
    if applied and not test_m["calibrated_metrics_valid"]:
        info["calibration"]["note"] = "calibration did not lower test ECE; calibrated metrics are not claimed"
    if applied:
        model.venn_abers = venn_abers.fit(model.raw_proba(Xcal), ycal)
        test_m["calibrated_range"] = {"mean_width": venn_abers.mean_width(model.venn_abers, raw_te),
                                      "n": min(len(Xte), venn_abers.MAX_WIDTH_SAMPLE), "method": venn_abers.METHOD}
    else:
        test_m["calibrated_range"] = None
    test_m["cbpe_reference"] = (drift.cbpe_reference(p_te, model.threshold, yte)
                                if applied and test_m["calibrated_metrics_valid"] else None)
    info["test"] = test_m
    model.score_quantiles = np.quantile(model.predict_proba(Xtr)[:, 1], np.linspace(0, 1, 101)).round(6)
    if tr.FAIRNESS_GROUP in test.columns:
        info["fairness"] = tr.fairness_by_group(test[tr.FAIRNESS_GROUP], yte, p_te, model.threshold)
    info["bias_audit"] = tr.bias_audit(test, yte, p_te, model.threshold)
    shap_abs = np.abs(model.shap_values(Xte)).mean(axis=0)
    order = np.argsort(-shap_abs)
    info["feature_importances"] = [{"feature": cols[i], "mean_abs_shap": round(float(shap_abs[i]), 4)}
                                   for i in order[:10]]
    if model.algorithm == "stacked":
        info["stack"] = model.stack
    return model, info


def stored_summary(info: dict, test: pd.DataFrame, target: str, model=None) -> dict:
    """What the committed json keeps of one finished candidate (the bundle's metrics keep everything). With the model,
    also its test ROC-AUC's 95% patient bootstrap interval and the test ROC-AUC of every group stable for the gate."""
    t, audit = info["test"], info["bias_audit"]
    interval = {}
    if model is not None:
        y, p = test[target].astype(int).to_numpy(), model.predict_proba(test[model.feature_cols].astype(float))[:, 1]
        interval = {"test_roc_auc_95": fx._interval(test["patient_id"], y, p),
                    "group_roc_auc": {f"{d}: {g}": round(a, 4) for (d, g), a in
                                      sorted(retrain._group_aucs(test, y, p)[0].items())}}
    return {"algorithm": info["selected"], "calibration": info["calibration"].get("method") or info["calibration"]["status"],
            "threshold": info["threshold"]["value"], "test_roc_auc": t["roc_auc"], **interval, "test_pr_auc": t["pr_auc"],
            "calibrated_metrics_valid": t["calibrated_metrics_valid"], "calibrated_range": t["calibrated_range"],
            "cbpe_reference": t["cbpe_reference"], **({"stack": info["stack"]} if "stack" in info else {}),
            "bias_audit": {"review_needed": audit["review_needed"], "review_flags": audit["review_flags"],
                           "parity_flags": audit["parity_flags"],
                           "parity_gaps": {d: {k: v.get("parity", {}).get(f"{k}_gap") for k in tr.PARITY_RATES}
                                           for d, v in audit["dimensions"].items() if "parity" in v}},
            "group_positives": {f"{d}: {g}": n for (d, g), n in
                                sorted(retrain._group_positives(test, test[target].astype(int).to_numpy()).items())}}


def gate_decisions(bundle: dict, incumbent: dict, test: pd.DataFrame, rounds: int) -> dict:
    """The real app.ml.retrain.promotion_gate under each GATE_RULES rule, per target group (live targets, then the 7
    and 14-day targets against what live training gives for them), on the test slice."""
    out = {}
    for group, targets in TARGET_GROUPS.items():
        cand = {t: bundle[t] for t in targets if t in bundle}
        inc = {t: incumbent[t] for t in targets if t in incumbent}
        out[group] = {}
        for rname, kw in GATE_RULES.items():
            g = retrain.promotion_gate(cand, inc, test, override_targets=(), rounds=rounds, **kw)
            auc_reasons = [r for r in g["reasons"] if "ROC-AUC" in r or "one class" in r]
            out[group][rname] = {
                "promote": g["promote"], "auc_blocks": auc_reasons,
                "bias_blocks": [r for r in g["reasons"] if r not in auc_reasons],
                "per_target": {t: {k: e.get(k) for k in ("candidate_roc_auc", "current_roc_auc", "positives",
                                                        "too_small_to_judge", "pair_fallback", "not_judged",
                                                        "max_gap_by_dimension", "max_gap_widening") if k in e}
                               for t, e in g["targets"].items()}}
    return out


def minus_current(model, current, test: pd.DataFrame, target: str) -> list | None:
    """Candidate minus current test ROC-AUC, 95% paired patient bootstrap (both scored on the same resampled rows)."""
    y = test[target].astype(int).to_numpy()
    p_c, p_i = (m.predict_proba(test[m.feature_cols].astype(float))[:, 1] for m in (model, current))
    return fx.bp.paired_bootstrap(test["patient_id"], y, p_i, p_c)["roc_auc_diff_95"]


# the bundles the gate judges: every candidate (and the calibration-slice pick) on the `all` and `prior` input sets,
# and the stacked model on the live inputs, the one candidate that serving can score today (serving builds only
# FEATURE_COLS)
GATE_SETS = {"all": (*ALGORITHMS, "selected"), "prior": (*ALGORITHMS, "selected"), "live": ("stacked",)}


def run_gate(args) -> dict:
    df, info = load_frame()
    train, cal, test = tr.time_split(df)
    incumbent, inc_info, bundles, infos, selected = {}, {}, {}, {}, {}
    for target in ALL_TARGETS:
        # the current model: what live training (train_target, FEATURE_COLS, four candidates) gives on this data
        model, inc_info[target] = tr.train_target(target, train, cal, test)
        incumbent[target] = {"model": model, "explainer": model}
        for set_name, names in GATE_SETS.items():
            cols = INPUT_SETS[set_name]
            fitted = fit_all(train[cols], train[target].astype(int))
            table = candidate_table(fitted, cal[cols], cal[target].astype(int), test[cols], test[target].astype(int))
            pick = selected.setdefault(set_name, {})[target] = select_on_calibration(table)
            done = {}
            for name in names:
                alg = pick if name == "selected" else name
                if alg not in done:
                    by = f"candidate bundle: {name} on the {set_name} inputs" + (
                        " (the calibration-slice pick)" if alg == pick else "")
                    done[alg] = finish_candidate(fitted[alg], target, train, cal, test, table, by)
                key = f"{set_name}: {name}"
                bundles.setdefault(key, {})[target] = {"model": done[alg][0], "explainer": done[alg][0]}
                infos.setdefault(key, {})[target] = done[alg][1]
        logger.info("%s: current %s %s; candidates %s", target, inc_info[target]["selected"],
                    inc_info[target]["test"]["roc_auc"], {k: v[target]["test"]["roc_auc"] for k, v in infos.items()})
    risk = fx.planted_risk_for(test["patient_id"], info["index_date"]).to_numpy()
    out = {"mode": "gate", "data": {**info, "n_patients": len(df)},
           "split": {"train": len(train), "calibration": len(cal), "test": len(test)},
           "ceiling": {t: _ceiling(test, t, risk) for t in ALL_TARGETS},
           "judged_dimensions": {t: judged_dimensions(test, t) for t in ALL_TARGETS},
           "input_sets": {k: INPUT_SETS[k] for k in GATE_SETS}, "selected_on_calibration": selected,
           "current_model": {t: {"algorithm": i["selected"], "test_roc_auc": i["test"]["roc_auc"],
                                 "stored": stored_summary(i, test, t, incumbent[t]["model"])}
                             for t, i in inc_info.items()},
           "rules": GATE_RULES, "target_groups": TARGET_GROUPS, "bootstrap_rounds": args.rounds, "candidates": {}}
    for name, bundle in bundles.items():
        res = {"stored": {t: stored_summary(infos[name][t], test, t, bundle[t]["model"]) for t in ALL_TARGETS},
               "minus_current_roc_auc_95": {t: minus_current(bundle[t]["model"], incumbent[t]["model"], test, t)
                                            for t in ALL_TARGETS},
               "gate": gate_decisions(bundle, incumbent, test, args.rounds)}
        logger.info("%s: %s", name, {g: {r: v["promote"] for r, v in d.items()} for g, d in res["gate"].items()})
        out["candidates"][name] = res
    if args.model_dir:
        out["candidate_bundles"] = {}
        for name, bundle in [("current model", incumbent), *bundles.items()]:
            version = "candidate-2026-12-05-" + name.replace(": ", "-").replace(" ", "-")
            feature_cols = tr.FEATURE_COLS if name == "current model" else INPUT_SETS[name.split(":")[0]]
            metrics = {"version": version, "label": "candidate", "data": out["data"], "feature_cols": feature_cols,
                       "targets": inc_info if name == "current model" else infos[name]}
            manifest = artifacts.save_bundle(Path(args.model_dir), version,
                                             {"version": version, "models": bundle, "feature_cols": feature_cols},
                                             metrics, make_current=False)
            out["candidate_bundles"][name] = {k: manifest[k] for k in ("file", "sha256")}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=["train", "gate"])
    ap.add_argument("--rounds", type=int, default=retrain.BIAS_BOOTSTRAP_ROUNDS, help="gate bootstrap rounds")
    ap.add_argument("--model-dir", help="gate: also write each candidate's versioned bundle here (never current.json)")
    ap.add_argument("--out", help="output directory (default docs/metrics)")
    ap.add_argument("--out-file", help="output file (instead of --out and the default name)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    result = {"train": run_train, "gate": run_gate}[args.mode](args)
    result["created_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    path = Path(args.out_file) if args.out_file else (
        (Path(args.out) if args.out else REPO / "docs" / "metrics") / f"retrain-{args.mode}-2026-12-05.json")
    path.write_text(json.dumps(result, indent=2, default=str) + "\n")
    logger.info("wrote %s", path)
    return result


if __name__ == "__main__":
    main()
