"""Stage B2 evaluation: the trained reader + rules + abstain path, on the same held-out test split as B1.

Steps (all deterministic by seed): render the validation and test splits of the 3000-image set (dataset.py), read
every image the way the API does (classifier.read_routed), fit the confidence calibration and pick the abstain threshold on validation
only (or load the committed reader_calibration.json with --use-committed), then score the test split once.

Usage (from backend/, needs Pillow, numpy and scikit-learn; no Tesseract):
    python -m app.ml.rx.evaluate_trained --report ../docs/rx/eval-trained.md --json /tmp/eval-trained.json \\
        --baseline /tmp/eval-rules-only.json      # the rules-only report from app.ml.rx.evaluate --json
    python -m app.ml.rx.evaluate_trained --fit-calibration   # also rewrite app/ml/rx/reader_calibration.json
"""
from __future__ import annotations

import argparse
import json
import platform
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from app.ml.rx import dataset
from app.ml.rx import evaluate as ev
from app.ml.rx.classifier import CALIBRATION_PATH, Calibration, decide
from app.ml.rx.reader import MODEL_PATH
from app.ml.rx.rules import CLASSES, classify_rules

ECE_BINS = 10
CALIBRATION_POINTS = 400   # points the logistic calibration map is stored at (interpolated between)
THRESHOLDS = [round(0.05 * i, 2) for i in range(0, 20)]


# ---------------------------------------------------------------- reading a split

def _read_one(args: tuple[str, str]) -> dict:
    """One image read the way the API reads it (classifier.read_routed: the fixed rows, or the layout-free reader
    when they do not fit)."""
    from app.ml.rx.classifier import read_routed

    path, model_path = args
    reading = read_routed(path, _model(model_path))
    return {"fields": reading.fields, "raw_confidence": reading.confidence, "path": reading.path,
            "rows": {k: v["text"] for k, v in reading.rows.items()}, "text": reading.text}


_MODELS: dict = {}


def _model(path: str):
    from app.ml.rx.reader import GlyphNet

    if path not in _MODELS:
        _MODELS[path] = GlyphNet.load(Path(path))
    return _MODELS[path]


def read_split(labels: list[dict], root: Path, model_path: Path = MODEL_PATH, workers: int | None = None) -> dict:
    """uid -> {"fields", "raw_confidence", "rows"} for every image of the split."""
    jobs = [(str(root / lab["image"]), str(model_path)) for lab in labels]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        out = list(pool.map(_read_one, jobs, chunksize=4))
    return {lab["uid"]: o for lab, o in zip(labels, out, strict=True)}


# ---------------------------------------------------------------- calibration

def fit_calibration(labels: list[dict], readings: dict, threshold: float | None = None) -> Calibration:
    """Logistic (Platt) map raw confidence -> P(rules label correct), and the abstain threshold, from validation.

    P = sigmoid(a * logit(raw) + b): a temperature (1 / a) with a bias, fitted by maximum likelihood. It is strictly
    increasing, so it keeps the reader's ranking of right above wrong answers; an isotonic map fitted on a split
    with two errors is flat over almost the whole range and ties them (docs/rx/reader.md, "Calibration"). It is
    stored as CALIBRATION_POINTS points that Calibration interpolates. Below the lowest raw confidence seen on
    validation there is no evidence, so the map falls linearly to 0 at a raw confidence of 0: a reading worse than
    any validation image (an unfamiliar image) abstains. The threshold is the one with the best validation macro
    F1; among ties the highest, which abstains more at no measured cost. A given `threshold` is kept instead (the
    sweep is still recorded), so a reader change is not credited with answers an abstain threshold moved.
    """
    import numpy as np
    from sklearn.linear_model import LogisticRegression

    def logit(p):
        p = np.clip(p, 1e-6, 1 - 1e-6)
        return np.log(p / (1 - p))

    raw = np.array([readings[lab["uid"]]["raw_confidence"] for lab in labels])
    correct = np.array([classify_rules(readings[lab["uid"]]["fields"], reference_date(lab))[0] == lab["class_label"]
                        for lab in labels], dtype=float)
    platt = LogisticRegression(C=1e6, max_iter=10000).fit(logit(raw).reshape(-1, 1), correct)
    a, b = float(platt.coef_[0, 0]), float(platt.intercept_[0])
    grid = np.linspace(float(raw.min()), 1.0, CALIBRATION_POINTS)
    xs, ys = [float(x) for x in grid], [float(y) for y in 1.0 / (1.0 + np.exp(-(a * logit(grid) + b)))]
    if xs[0] > 0.0:
        xs, ys = [0.0] + xs, [0.0] + ys
    identity = Calibration(tuple(xs), tuple(ys), 0.0)
    sweep = threshold_sweep(labels, readings, identity)
    best = max(sweep, key=lambda r: (round(r["macro_f1"], 4), r["threshold"]))
    selected_by = "macro F1 on validation, highest threshold among ties"
    if threshold is not None:
        selected_by = f"kept at {threshold:.2f} (validation macro F1 would pick {best['threshold']:.2f})"
    return Calibration(identity.x, identity.y, best["threshold"] if threshold is None else threshold,
                       {"fitted_on": "validation", "n": len(labels), "method": "logistic on logit(raw)",
                        "a": a, "b": b, "selected_by": selected_by, "validation_sweep": sweep})


def reference_date(lab: dict):
    """The label's own reference date (the external keys and their validation twin use 2026-11-30), else the
    generator's REFERENCE_DATE (the own-form and layouts labels carry that same date)."""
    from datetime import date

    from app.data.prescriptions.spec import REFERENCE_DATE

    ref = lab.get("reference_date")
    return date.fromisoformat(ref) if ref else REFERENCE_DATE


def threshold_sweep(labels: list[dict], readings: dict, calibration: Calibration) -> list[dict]:
    rows = []
    for t in THRESHOLDS:
        cal = Calibration(calibration.x, calibration.y, t)
        preds = [decide(readings[lab["uid"]]["fields"], readings[lab["uid"]]["raw_confidence"], cal,
                        reference_date(lab)) for lab in labels]
        y_true = [lab["class_label"] for lab in labels]
        y_pred = [p[0] for p in preds]
        answered = [(t_, p[0]) for t_, p in zip(y_true, preds, strict=True) if not p[3]]
        per_class = ev.prf(y_true, y_pred)
        rows.append({"threshold": t, "accuracy": sum(a == b for a, b in zip(y_true, y_pred, strict=True)) / len(labels),
                     "macro_f1": sum(c["f1"] for c in per_class.values()) / len(per_class),
                     "coverage": len(answered) / len(labels),
                     "answered_accuracy": sum(a == b for a, b in answered) / len(answered) if answered else 0.0})
    return rows


def calibration_report(confidences: list[float], correct: list[bool], bins: int = ECE_BINS) -> dict:
    """Expected calibration error, Brier score and the reliability table (equal-width bins)."""
    n = len(confidences)
    table = []
    ece = 0.0
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        idx = [i for i, c in enumerate(confidences) if lo <= c < hi or (b == bins - 1 and c == 1.0)]
        if not idx:
            continue
        conf = sum(confidences[i] for i in idx) / len(idx)
        acc = sum(correct[i] for i in idx) / len(idx)
        ece += len(idx) / n * abs(conf - acc)
        table.append({"bin": f"{lo:.1f}-{hi:.1f}", "n": len(idx), "mean_confidence": conf, "accuracy": acc})
    brier = sum((c - float(k)) ** 2 for c, k in zip(confidences, correct, strict=True)) / n
    return {"ece": ece, "brier": brier, "bins": table}


# ---------------------------------------------------------------- the run

def run(out: Path = dataset.DEFAULT_OUT, seed: int = dataset.DEFAULT_SEED, total: int = dataset.DEFAULT_TOTAL,
        model_path: Path = MODEL_PATH, calibration: Calibration | None = None, workers: int | None = None,
        limit: int | None = None, threshold: float | None = None) -> tuple[dict, Calibration]:
    """Score the trained classifier on the test split; returns (report, calibration used).

    Without a calibration, one is fitted on the validation split first.
    """
    splits = ("test",) if calibration is not None else ("val", "test")
    labels = dataset.write_split(out, seed, total, splits, workers)
    if calibration is None:
        val = labels["val"]
        calibration = fit_calibration(val, read_split(val, out, model_path, workers), threshold)
    test = labels["test"][:limit]
    readings = read_split(test, out, model_path, workers)
    decisions = {lab["uid"]: decide(readings[lab["uid"]]["fields"], readings[lab["uid"]]["raw_confidence"],
                                    calibration) for lab in test}
    predicted = {uid: r["fields"] for uid, r in readings.items()}
    report = ev.evaluate(test, predicted, predictions={uid: (d[0], d[1]) for uid, d in decisions.items()})
    reader_only = ev.evaluate(test, predicted)   # rules on the read fields, no abstain path
    confidences = [decisions[lab["uid"]][2] for lab in test]
    correct = [decisions[lab["uid"]][4] == lab["class_label"] for lab in test]
    abstained = [lab for lab in test if decisions[lab["uid"]][3]]
    answered = [lab for lab in test if not decisions[lab["uid"]][3]]
    report["reader_only"] = {k: reader_only[k] for k in ("accuracy", "macro_f1", "classes", "slices")}
    report["calibration"] = {**calibration_report(confidences, correct), "threshold": calibration.threshold,
                             "fitted": calibration.meta}
    report["abstain"] = {
        "n": len(abstained),
        "true_labels": {c: sum(lab["class_label"] == c for lab in abstained) for c in CLASSES},
        "coverage": len(answered) / len(test),
        "answered_accuracy": (sum(decisions[lab["uid"]][0] == lab["class_label"] for lab in answered) / len(answered)
                              if answered else 0.0),
    }
    for row in report["rows"]:
        d = decisions[row["uid"]]
        row.update({"confidence": d[2], "abstained": d[3], "rules_label": d[4],
                    "read": readings[row["uid"]]["rows"]})
    meta = model_meta(model_path)
    report["meta"] = {"seed": seed, "total": total, "split": "test", "python": platform.python_version(),
                      "model": meta, "model_bytes": Path(model_path).stat().st_size}
    return report, calibration


def model_meta(model_path: Path) -> dict:
    from app.ml.rx.reader import GlyphNet

    return GlyphNet.load(Path(model_path)).meta


# ---------------------------------------------------------------- markdown

def _pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def flagged_called_valid(report: dict) -> int:
    """Flagged forms (unsafe_dose, needs_clarification, expired) whose final answer is valid: the costly error."""
    return sum(row["valid"] for true, row in report["confusion"].items() if true != "valid")


def before_after(previous: dict, report: dict) -> list[str]:
    """Markdown rows comparing an earlier report on the same test split with this one."""
    def style(r, s, key="accuracy"):
        return r["slices"]["style"][s][key]

    def f3(x):
        return f"{x:.3f}"

    rows = [("Accuracy", previous["accuracy"], report["accuracy"], _pct),
            ("Macro F1", previous["macro_f1"], report["macro_f1"], f3),
            ("Accuracy, printed", style(previous, "printed"), style(report, "printed"), _pct),
            ("Accuracy, handwriting-style", style(previous, "handwritten"), style(report, "handwritten"), _pct)]
    rows += [(f"F1 `{c}`", previous["classes"][c]["f1"], report["classes"][c]["f1"], f3) for c in CLASSES]
    rows += [(f"Recall `{c}`", previous["classes"][c]["recall"], report["classes"][c]["recall"], f3)
             for c in ("unsafe_dose", "expired")]
    rows += [("Flagged forms predicted `valid`", flagged_called_valid(previous), flagged_called_valid(report), str),
             ("Calibration: ECE / Brier", (previous["calibration"]["ece"], previous["calibration"]["brier"]),
              (report["calibration"]["ece"], report["calibration"]["brier"]), lambda x: f"{x[0]:.3f} / {x[1]:.3f}")]
    rows += [(f"Field `{f}` exact", previous["fields"][f], report["fields"][f], _pct)
             for f in ("strength", "dose", "quantity", "date")]
    return ["| Metric | Before | After |", "|---|---:|---:|"] + [f"| {n} | {fmt(a)} | {fmt(b)} |" for n, a, b, fmt in rows]


def to_markdown(report: dict, baseline: dict | None = None, previous: dict | None = None) -> str:
    meta = report["meta"]
    cal = report["calibration"]
    lines = [
        "# Prescription images: trained reader + rules",
        "",
        "Stage B2. A sliding-window character reader (`backend/app/ml/rx/reader.py`, trained by `train_reader.py`) "
        "reads the value rows, the B1 rules classify the fields, and a calibrated confidence decides whether to "
        "answer or abstain (`classifier.py`). Scored on the same held-out test split as the rules-only baseline "
        f"({report['n']} images, seed {meta['seed']}, {meta['total']}-image set). Synthetic data only; the dose table "
        "is illustrative, not clinical (see [rules.md](rules.md)).",
        "",
        f"Model: {meta['model_bytes'] / 1e6:.2f} MB, MLP {meta['model'].get('hidden')} on "
        f"{meta['model'].get('train_images')} generated training images "
        f"({meta['model'].get('windows')} windows). Python {meta['python']}. Regenerate with "
        "`python -m app.ml.rx.evaluate_trained --use-committed --baseline <rules-only report JSON> "
        "--previous <earlier trained report JSON> --report ../docs/rx/eval-trained.md` from `backend/` "
        "(without `--baseline` and `--previous` the two comparison sections are left out).",
        "",
        f"Overall: accuracy {_pct(report['accuracy'])}, macro F1 {report['macro_f1']:.3f}, all nine fields right on "
        f"{_pct(report['all_fields'])} of images. Abstained on {report['abstain']['n']} images "
        f"(threshold {cal['threshold']:.2f}); accuracy on the {_pct(report['abstain']['coverage'])} answered is "
        f"{_pct(report['abstain']['answered_accuracy'])}.",
        "",
    ]
    if previous:
        lines += ["## Before and after the date re-read and the dose check (same 450 test images)", "",
                  "Before: the reader as merged in PR #65 (same weights, its calibration). After: this version, "
                  "calibration refitted on validation, same abstain threshold.", ""] + before_after(previous, report) + [""]
    if baseline:
        lines += ["## Against the rules-only baseline (same 450 test images)", "",
                  "| Metric | Rules-only (B1, Tesseract) | Trained reader + rules | + abstain path (final) |",
                  "|---|---:|---:|---:|"]
        ro = report["reader_only"]

        def style(r, s, key="accuracy"):
            return r["slices"]["style"][s][key]

        rows = [("Accuracy", baseline["accuracy"], ro["accuracy"], report["accuracy"], _pct),
                ("Macro F1", baseline["macro_f1"], ro["macro_f1"], report["macro_f1"], lambda x: f"{x:.3f}"),
                ("Accuracy, printed", style(baseline, "printed"), style(ro, "printed"), style(report, "printed"), _pct),
                ("Accuracy, handwriting-style", style(baseline, "handwritten"), style(ro, "handwritten"),
                 style(report, "handwritten"), _pct),
                ("Macro F1, handwriting-style", style(baseline, "handwritten", "macro_f1"),
                 style(ro, "handwritten", "macro_f1"), style(report, "handwritten", "macro_f1"),
                 lambda x: f"{x:.3f}")]
        for name, a, b, c, fmt in rows:
            lines.append(f"| {name} | {fmt(a)} | {fmt(b)} | {fmt(c)} |")
        for c in CLASSES:
            lines.append(f"| F1 `{c}` | {baseline['classes'][c]['f1']:.3f} | {ro['classes'][c]['f1']:.3f} | "
                         f"{report['classes'][c]['f1']:.3f} |")
        hand = baseline["slices"]["style"]["handwritten"]["fields"]
        mine = report["slices"]["style"]["handwritten"]["fields"]
        for f in ("date", "dose", "strength", "frequency"):
            lines.append(f"| Handwriting-style `{f}` read | {_pct(hand[f])} | {_pct(mine[f])} | {_pct(mine[f])} |")
        lines.append("")
    lines += ["## Classification (per class, final decision)", "",
              "| Class | Support | Precision | Recall | F1 |", "|---|---:|---:|---:|---:|"]
    for c, m in report["classes"].items():
        lines.append(f"| `{c}` | {m['support']} | {m['precision']:.3f} | {m['recall']:.3f} | {m['f1']:.3f} |")
    lines += ["", "Confusion matrix (rows true, columns predicted):", "",
              "| true \\ pred | " + " | ".join(f"`{c}`" for c in CLASSES) + " |", "|---|" + "---:|" * len(CLASSES)]
    for t, row in report["confusion"].items():
        lines.append(f"| `{t}` | " + " | ".join(str(row[p]) for p in CLASSES) + " |")
    lines += ["", "## Confidence calibration", "",
              "Confidence is the calibrated probability (a logistic map of the raw confidence) that the rules' label on the read fields is right "
              f"(fitted on the {cal['fitted'].get('n', '?')} validation images, never on test). Below "
              f"{cal['threshold']:.2f} the answer is `needs_clarification` with reason \"low confidence\"; threshold "
              f"{cal['fitted'].get('selected_by', 'chosen on validation')}. Below the lowest raw confidence seen on "
              "validation the map falls linearly to 0, so an unfamiliar image abstains.", "",
              f"Test: expected calibration error {cal['ece']:.3f} ({ECE_BINS} bins), Brier score {cal['brier']:.3f}.",
              "", "| Confidence bin | Images | Mean confidence | Accuracy |", "|---|---:|---:|---:|"]
    for b in cal["bins"]:
        lines.append(f"| {b['bin']} | {b['n']} | {b['mean_confidence']:.3f} | {_pct(b['accuracy'])} |")
    ab = report["abstain"]
    lines += ["", f"Abstained: {ab['n']} images, true labels "
              + ", ".join(f"`{c}` {n}" for c, n in ab["true_labels"].items()) + ".", ""]
    sweep = cal["fitted"].get("validation_sweep")
    if sweep:
        lines += ["Threshold sweep on validation (the selection data):", "",
                  "| Threshold | Accuracy | Macro F1 | Answered | Accuracy when answered |", "|---:|---:|---:|---:|---:|"]
        for r in sweep:
            if r["threshold"] in (0.0, 0.3, 0.5, 0.6, 0.7, 0.8, 0.9) or r["threshold"] == cal["threshold"]:
                lines.append(f"| {r['threshold']:.2f} | {_pct(r['accuracy'])} | {r['macro_f1']:.3f} | "
                             f"{_pct(r['coverage'])} | {_pct(r['answered_accuracy'])} |")
        lines.append("")
    lines += ["## Extraction (exact match per field)", "", "| Field | Exact match |", "|---|---:|"]
    lines += [f"| `{f}` | {_pct(v)} |" for f, v in report["fields"].items()]
    lines += ["", "## Robustness slices (final decision)", "",
              "| Slice | Value | Images | All fields right | Accuracy | Macro F1 | drug | strength | dose | date |",
              "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for name, values in report["slices"].items():
        for value, m in values.items():
            f = m["fields"]
            lines.append(f"| {name} | {value} | {m['n']} | {_pct(m['all_fields'])} | {_pct(m['accuracy'])} | "
                         f"{m['macro_f1']:.3f} | {_pct(f['drug_name'])} | {_pct(f['strength'])} | "
                         f"{_pct(f['dose'])} | {_pct(f['date'])} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=dataset.DEFAULT_OUT, help="split directory (rendered images)")
    parser.add_argument("--seed", type=int, default=dataset.DEFAULT_SEED)
    parser.add_argument("--total", type=int, default=dataset.DEFAULT_TOTAL)
    parser.add_argument("--model", type=Path, default=MODEL_PATH)
    parser.add_argument("--use-committed", action="store_true", help="use reader_calibration.json, skip validation")
    parser.add_argument("--fit-calibration", action="store_true", help="write the fitted calibration file")
    parser.add_argument("--threshold", type=float, default=None, help="keep this abstain threshold when fitting")
    parser.add_argument("--baseline", type=Path, default=None, help="rules-only report JSON for the comparison")
    parser.add_argument("--previous", type=Path, default=None, help="an earlier trained report JSON (before/after)")
    parser.add_argument("--workers", type=int, default=None)
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--json", type=Path, default=None)
    args = parser.parse_args(argv)
    calibration = Calibration.load(CALIBRATION_PATH) if args.use_committed else None
    report, used = run(args.out, args.seed, args.total, args.model, calibration, args.workers,
                       threshold=args.threshold)
    if args.fit_calibration and not args.use_committed:
        used.save(CALIBRATION_PATH)
    baseline = json.loads(args.baseline.read_text()) if args.baseline else None
    previous = json.loads(args.previous.read_text()) if args.previous else None
    md = to_markdown(report, baseline, previous)
    if args.report:
        args.report.write_text(md)
    if args.json:
        args.json.write_text(json.dumps(report, indent=1, sort_keys=True, default=str))
    print(md)


if __name__ == "__main__":
    main()
