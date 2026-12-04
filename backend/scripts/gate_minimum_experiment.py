"""The PR #126 gate candidates retrained, scored under four bias rules, with what #131 and #132 need stored (2026-12-04).

    cd backend
    python -I scripts/gate_minimum_experiment.py --inputs missed   # step 2's candidates (simulated clinic copy)
    python -I scripts/gate_minimum_experiment.py --inputs history  # PR #118's history inputs (original copy)
    python -I scripts/gate_minimum_experiment.py --inputs history --model-dir DIR   # also write candidate bundles

Local Postgres only (DATABASE_URL_SYNC). The candidates and the current model are those of
scripts/horizons_gate_experiment.py gate (same fit, same validation-only selection and calibration). Each is scored
through the real app.ml.retrain.promotion_gate under four rules: today's `pair`; the softer `max_gap_interval` as PR
#126 had it (no point cap, every stable group judged: point_cap 1.0, which no AUC gap widening can exceed, and
min_positives 1); with the 0.03 point cap; and with the cap plus the 30-positive group minimum. The saved results
carry the test positives of every bias-audit group, the bias audit itself (app.ml.train.bias_audit, with the
selection-rate and true-positive-rate parity gaps), and, per candidate, the Venn-Abers calibration slice
(app.ml.venn_abers) and the CBPE reference (app.ml.drift.cbpe_reference). Nothing here changes the live model, its
selection, thresholds or the gate default; --model-dir writes versioned bundles only (never current.json).
Writes docs/metrics/gate-min[-history]-2026-12-04.json.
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

import horizons_gate_experiment as hge  # noqa: E402

from app.ml import artifacts, drift, retrain, venn_abers  # noqa: E402
from app.ml import train as tr  # noqa: E402

logger = logging.getLogger("gate_minimum_experiment")
SOFT_NO_CAP = 1.0   # an AUC gap widening is at most 1, so this cap never blocks
RULES = {
    "pair (today)": {"rule": "pair"},
    "soft": {"rule": "max_gap_interval", "point_cap": SOFT_NO_CAP, "min_positives": 1},
    "soft + cap": {"rule": "max_gap_interval", "point_cap": retrain.BIAS_POINT_CAP, "min_positives": 1},
    "soft + cap + minimum": {"rule": "max_gap_interval", "point_cap": retrain.BIAS_POINT_CAP,
                             "min_positives": retrain.BIAS_MIN_POSITIVES},
}


def _bias_reasons(gate: dict) -> list[str]:
    return [r for r in gate["reasons"] if "ROC-AUC" not in r and "one class" not in r]


def stored_extras(model, train, cal, test, target) -> tuple[dict, object]:
    """What a training run stores for one candidate: the bias audit at its calibration-slice F1 threshold, and, on a
    calibrated copy (the gate scores the model as fitted), the Venn-Abers slice, its mean width on test and the CBPE
    reference. The copy is calibrated on the calibration slice as live training does (isotonic or sigmoid)."""
    cols = model.feature_cols
    Xcal, Xte = cal[cols].astype(float), test[cols].astype(float)
    ycal, yte = cal[target].astype(int).to_numpy(), test[target].astype(int).to_numpy()
    p_te = model.predict_proba(Xte)[:, 1]
    threshold = tr.best_f1_threshold(ycal, model.predict_proba(Xcal)[:, 1])
    audit = tr.bias_audit(test, yte, p_te, threshold)
    parity = {d: {k: v.get("parity", {}).get(f"{k}_gap") for k in tr.PARITY_RATES} for d, v in audit["dimensions"].items()
              if "parity" in v}
    cal_model = copy.deepcopy(model)
    if not cal_model.calibrated:
        cal_model.calibration_info = tr.fit_calibration(cal_model, Xcal, ycal)
    out = {"threshold": threshold, "parity_gaps": parity, "parity_flags": audit["parity_flags"],
           "review_flags": audit["review_flags"], "group_positives": {f"{d}: {g}": n for (d, g), n in
                                                                       sorted(retrain._group_positives(test, yte).items())}}
    if not cal_model.calibrated:
        out["calibrated_copy"] = {"status": "skipped", "reason": cal_model.calibration_info.get("reason")}
        return out, model
    cal_model.venn_abers = venn_abers.fit(cal_model.raw_proba(Xcal), ycal)
    p_cal_te = cal_model.predict_proba(Xte)[:, 1]
    t_cal = tr.best_f1_threshold(ycal, cal_model.predict_proba(Xcal)[:, 1])
    # as in train_target: the CBPE reference only when calibration lowered test ECE (scores trusted as probabilities)
    raw_te = cal_model.raw_proba(Xte)
    ece_raw, ece_cal = tr.reliability(yte, raw_te)[1], tr.reliability(yte, p_cal_te)[1]
    valid = bool(ece_cal is not None and ece_raw is not None and ece_cal <= ece_raw)
    out["calibrated_copy"] = {
        "method": cal_model.calibrator[0], "was_already_calibrated": model.calibrated,
        "calibrated_metrics_valid": valid,
        "calibrated_range": {"mean_width": venn_abers.mean_width(cal_model.venn_abers, raw_te),
                             "n_calibration": int(len(ycal)), "method": venn_abers.METHOD},
        "cbpe_reference": drift.cbpe_reference(p_cal_te, t_cal, yte) if valid else None}
    return out, cal_model


def run(args) -> dict:
    df, info = hge.load_frame(args.inputs)
    train, cal, test = tr.time_split(df)
    extra = hge.INPUTS[args.inputs]
    models = {t: hge.missed_models(train, cal, test, t, extra)[1] for t in tr.TARGETS}
    incumbent = {t: {"model": m["before"][m["selected"]["before"]]} for t, m in models.items()}
    candidates = {f"after {a}": {t: {"model": m["after"][a]} for t, m in models.items()} for a in hge.ALGORITHMS}
    candidates["after selected"] = {t: {"model": m["after"][m["selected"]["after"]]} for t, m in models.items()}
    out = {"mode": "gate-minimum", "inputs": extra, "data": {**info, "n_patients": len(df)},
           "split": {"train": len(train), "calibration": len(cal), "test": len(test)},
           "incumbent": {t: f"before (FEATURE_COLS), {m['selected']['before']}, calibrated" for t, m in models.items()},
           "selected_after": {t: m["selected"]["after"] for t, m in models.items()},
           "rules": {k: {kk: vv for kk, vv in v.items()} for k, v in RULES.items()},
           "soft_no_cap_note": f"point_cap {SOFT_NO_CAP}: no AUC gap widening can exceed it, so it never blocks",
           "bootstrap_rounds": args.rounds, "results": {}}
    bundles = {}
    for name, cand in [("current model", incumbent), *candidates.items()]:
        res = {"stored": {}}
        cal_models = {}
        for t, e in cand.items():
            res["stored"][t], cal_models[t] = stored_extras(e["model"], train, cal, test, t)
        if name != "current model":
            for rname, kw in RULES.items():
                gate = retrain.promotion_gate(cand, incumbent, test, override_targets=(), rounds=args.rounds, **kw)
                bias = _bias_reasons(gate)
                res[rname] = {"promote": gate["promote"], "bias_check_passes": not bias, "bias_blocks": bias,
                              "too_small_to_judge": {t: e.get("too_small_to_judge") for t, e in gate["targets"].items()
                                                     if e.get("too_small_to_judge")},
                              "widening": {t: e.get("max_gap_by_dimension") for t, e in gate["targets"].items()
                                           if e.get("max_gap_by_dimension") is not None}}
                if rname == "pair (today)":
                    res["auc_check_blocks"] = [r for r in gate["reasons"] if r not in bias]
                    res["per_target"] = {t: {k: e.get(k) for k in ("candidate_roc_auc", "current_roc_auc", "positives")}
                                         for t, e in gate["targets"].items()}
            logger.info("%s: %s", name, {r: res[r]["promote"] for r in RULES})
        out["results"][name] = res
        bundles[name] = cal_models
    if args.model_dir:
        out["candidate_bundles"] = {}
        for name, cal_models in bundles.items():
            version = f"candidate-{args.inputs}-{name.replace(' ', '-')}"
            bundle = {"version": version, "models": {t: {"model": m, "explainer": m} for t, m in cal_models.items()},
                      "feature_cols": tr.FEATURE_COLS + list(extra) if name != "current model" else tr.FEATURE_COLS}
            metrics = {"version": version, "targets": {t: out["results"][name]["stored"][t] for t in cal_models}}
            manifest = artifacts.save_bundle(Path(args.model_dir), version, bundle, metrics, make_current=False)
            out["candidate_bundles"][name] = {k: manifest[k] for k in ("file", "sha256")}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--inputs", choices=list(hge.INPUTS), default="missed")
    ap.add_argument("--rounds", type=int, default=retrain.BIAS_BOOTSTRAP_ROUNDS)
    ap.add_argument("--out", help="output directory (default docs/metrics)")
    ap.add_argument("--model-dir", help="also write each candidate's versioned bundle here (never current.json)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    result = run(args)
    result["created_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    name = "gate-min-history" if args.inputs == "history" else "gate-min"
    path = (Path(args.out) if args.out else REPO / "docs" / "metrics") / f"{name}-2026-12-04.json"
    path.write_text(json.dumps(result, indent=2, default=str) + "\n")
    logger.info("wrote %s", path)
    return result


if __name__ == "__main__":
    main()
