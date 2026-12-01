"""Score the routed local classifier on the other layouts (app/data/prescriptions/layouts.py), per layout and capture.

Steps (deterministic by seed): render the layouts set's validation and test splits (dataset.write_layout_split; the
test captures are flat scans, photos, and photos of the sheet on a table with perspective), read every image the way
the API does (classifier.read_routed: fixed rows when they fit, rows found by label otherwise), fit the layout
path's calibration and abstain threshold on validation only (or load reader_layout_calibration.json with
--use-committed), choose each path's field-status floor on validation, then score the test split once.

Usage (from backend/, needs Pillow, numpy and scikit-learn):
    python -m app.ml.rx.evaluate_layouts --report ../docs/rx/eval-layouts.md --json /tmp/eval-layouts.json
    python -m app.ml.rx.evaluate_layouts --fit-calibration      # also rewrite reader_layout_calibration.json
"""
from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from app.ml.rx import dataset
from app.ml.rx import evaluate as ev
from app.ml.rx.classifier import LAYOUT_CALIBRATION_PATH, Calibration, decide, field_status
from app.ml.rx.rules import CLASSES

STATUS_FLOORS = [0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]
READ_TARGET = 0.99      # a "read" field must be exactly right on at least this share of validation reads


def _read_one(args) -> dict:
    from app.ml.rx.classifier import read_routed
    from app.ml.rx.reader import GlyphNet, default_model

    path, layout_path = args
    lay = _LAYOUT.setdefault(layout_path, GlyphNet.load(Path(layout_path)))
    r = read_routed(path, default_model(), layout_model=lay)
    return {"fields": r.fields, "raw_confidence": r.confidence, "path": r.path, "page_found": r.page_found,
            "field_confidence": r.field_confidence, "rereads": list(r.rereads), "labels": list(r.labels_found)}


_LAYOUT: dict = {}


def read_split(labels: list[dict], root: Path, layout_path: Path, workers: int | None = None) -> dict:
    jobs = [(str(root / lab["image"]), str(layout_path)) for lab in labels]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        out = list(pool.map(_read_one, jobs, chunksize=4))
    return {lab["uid"]: o for lab, o in zip(labels, out, strict=True)}


def status_floors(labels: list[dict], readings: dict) -> dict:
    """Per path, the lowest STATUS_FLOORS value at which the fields called "read" are exactly right on READ_TARGET
    of validation reads (and that share at each floor)."""
    out = {}
    for path in ("fixed", "layout"):
        rows = []
        for floor in STATUS_FLOORS:
            right = total = 0
            for lab in labels:
                r = readings[lab["uid"]]
                if r["path"] != path:
                    continue
                for f, ok in ev.field_matches(r["fields"], lab["fields"]).items():
                    conf = r["field_confidence"].get(f, 0.0)
                    if r["fields"].get(f) is not None and conf >= floor and f not in r["rereads"]:
                        total += 1
                        right += ok
            rows.append({"floor": floor, "read": total, "right": right, "share": right / total if total else 1.0})
        chosen = next((r for r in rows if r["share"] >= READ_TARGET), rows[-1])
        out[path] = {"chosen": chosen["floor"], "sweep": rows}
    return out


def _slice(rows: list[dict], key) -> dict:
    out = {}
    for value in sorted({key(r) for r in rows}):
        sub = [r for r in rows if key(r) == value]
        out[value] = {"n": len(sub), "accuracy": sum(r["pred"] == r["true"] for r in sub) / len(sub),
                      "flagged_valid": sum(r["pred"] == "valid" and r["true"] != "valid" for r in sub),
                      "abstained": sum(r["abstained"] for r in sub),
                      "review": sum(r["review"] for r in sub),
                      "date": sum(r["fields"]["date"] for r in sub) / len(sub),
                      "drug_name": sum(r["fields"]["drug_name"] for r in sub) / len(sub)}
    return out


def score(labels: list[dict], readings: dict, calibrations: dict) -> dict:
    from app.ml.rx.classifier import review_outcome, status_review

    rows = []
    for lab in labels:
        r = readings[lab["uid"]]
        cal = calibrations[r["path"]]
        label, reasons, conf, abstained, rules_label = decide(r["fields"], r["raw_confidence"], cal)
        status = field_status(r["fields"], r["field_confidence"], r["rereads"], r["path"])
        review = review_outcome(conf, cal.threshold, r["rereads"]) + status_review(r["fields"], status)
        rows.append({"uid": lab["uid"], "true": lab["class_label"], "pred": label, "rules": rules_label,
                     "abstained": abstained, "review": bool(review), "path": r["path"], "page": r["page_found"],
                     "layout": lab["layout"]["layout"], "capture": lab["layout"]["capture"],
                     "hand": lab["layout"]["hand"], "confidence": conf,
                     "set": "fonts" if lab["uid"].startswith("F") else "layouts",
                     "fields": ev.field_matches(r["fields"], lab["fields"]),
                     "status": {f: s["status"] for f, s in status.items()}})
    y_true, y_pred = [r["true"] for r in rows], [r["pred"] for r in rows]
    classes = ev.prf(y_true, y_pred)
    read_right = sum(r["fields"].get(f, False) for r in rows for f, s in r["status"].items() if s == "read"
                     and f in ev.SCORED_FIELDS)
    read_total = sum(1 for r in rows for f, s in r["status"].items() if s == "read" and f in ev.SCORED_FIELDS)
    return {
        "n": len(rows), "accuracy": sum(a == b for a, b in zip(y_true, y_pred, strict=True)) / len(rows),
        "rules_accuracy": sum(r["rules"] == r["true"] for r in rows) / len(rows),
        "macro_f1": sum(c["f1"] for c in classes.values()) / len(classes), "classes": classes,
        "confusion": {t: {p: sum(r["true"] == t and r["pred"] == p for r in rows) for p in CLASSES} for t in CLASSES},
        "flagged_valid": sum(r["pred"] == "valid" and r["true"] != "valid" for r in rows),
        "confident_wrong": sum(r["pred"] != r["true"] and not r["review"] for r in rows),
        "review": sum(r["review"] for r in rows),
        "read_fields_right": (read_right, read_total),
        "fields": {f: sum(r["fields"][f] for r in rows) / len(rows) for f in ev.SCORED_FIELDS},
        "slices": {"layout": _slice(rows, lambda r: r["layout"]), "capture": _slice(rows, lambda r: r["capture"]),
                   "hand": _slice(rows, lambda r: r["hand"]), "path": _slice(rows, lambda r: r["path"]),
                   "set": _slice(rows, lambda r: r["set"])},
        "rows": rows,
    }


def run(out: Path, seed: int, total: int, layout_path: Path, use_committed: bool, workers: int | None = None,
        fonts: bool = False):
    from app.ml.rx.classifier import default_calibration
    from app.ml.rx.evaluate_trained import fit_calibration

    labels = dataset.write_layout_split(out, seed, total, ("val", "test"), workers, fonts)
    val = read_split(labels["val"], out, layout_path, workers)
    if use_committed:
        layout_cal = Calibration.load(LAYOUT_CALIBRATION_PATH)
    else:
        on_layout = [lab for lab in labels["val"] if val[lab["uid"]]["path"] == "layout"]
        layout_cal = fit_calibration(on_layout, val)
    floors = status_floors(labels["val"], val)
    if not use_committed:     # score with the floors validation picks; --use-committed keeps classifier.READ_MIN
        import app.ml.rx.classifier as C

        C.READ_MIN.update({p: v["chosen"] for p, v in floors.items()})
    test = read_split(labels["test"], out, layout_path, workers)
    cals = {"fixed": default_calibration(), "layout": layout_cal}
    report = score(labels["test"], test, cals)
    report["validation"] = score(labels["val"], val, cals)
    report["validation"].pop("rows")
    report["status_floors"] = floors
    import app.ml.rx.classifier as C

    report["read_min"] = dict(C.READ_MIN)
    report["calibration"] = {"threshold": layout_cal.threshold, "meta": {k: v for k, v in layout_cal.meta.items()
                                                                         if k != "validation_sweep"}}
    return report, layout_cal


def _pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def to_markdown(report: dict) -> str:
    v = report["validation"]
    rr, rt = report["read_fields_right"]
    lines = [
        "# Prescription images: other layouts and photo captures",
        "",
        "The routed local classifier (fixed rows for our own form, rows found by their printed labels otherwise; "
        "`classifier.read_routed`) on the generated layouts set (`app/data/prescriptions/layouts.py`): five "
        "fictional layouts, three capture types, three handwriting styles. Synthetic data only; the dose table is "
        "illustrative, not clinical. Calibration and field-status floors fitted on validation, test scored once.",
        "",
        f"Test: {report['n']} images. Accuracy {_pct(report['accuracy'])} (rules on the read fields "
        f"{_pct(report['rules_accuracy'])}), macro F1 {report['macro_f1']:.3f}. Flagged forms predicted `valid`: "
        f"{report['flagged_valid']}. Wrong and not sent to review: {report['confident_wrong']}. Sent to review: "
        f"{report['review']}. Fields marked read that are right: {rr} of {rt} ({_pct(rr / rt if rt else 1)}). "
        f"Validation: accuracy {_pct(v['accuracy'])}, flagged predicted `valid` {v['flagged_valid']}.",
        "",
        f"Layout path abstain threshold {report['calibration']['threshold']:.2f}; field-status floors used "
        + ", ".join(f"{p} {v:.1f}" for p, v in report["read_min"].items()) + " (validation picks "
        + ", ".join(f"{p} {f['chosen']:.1f}" for p, f in report["status_floors"].items()) + ").",
        "",
    ]
    for name in ("layout", "capture", "hand", "path", "set"):
        lines += [f"## By {name}", "", f"| {name} | Images | Accuracy | Flagged predicted valid | Abstained | "
                  "Sent to review | Date exact | Drug exact |", "|---|---:|---:|---:|---:|---:|---:|---:|"]
        for value, m in report["slices"][name].items():
            lines.append(f"| {value} | {m['n']} | {_pct(m['accuracy'])} | {m['flagged_valid']} | {m['abstained']} | "
                         f"{m['review']} | {_pct(m['date'])} | {_pct(m['drug_name'])} |")
        lines.append("")
    lines += ["## Per class (test)", "", "| Class | Support | Precision | Recall | F1 |", "|---|---:|---:|---:|---:|"]
    for c, m in report["classes"].items():
        lines.append(f"| `{c}` | {m['support']} | {m['precision']:.3f} | {m['recall']:.3f} | {m['f1']:.3f} |")
    lines += ["", "Confusion matrix (rows true, columns predicted):", "",
              "| true \\ pred | " + " | ".join(f"`{c}`" for c in CLASSES) + " |", "|---|" + "---:|" * len(CLASSES)]
    for t, row in report["confusion"].items():
        lines.append(f"| `{t}` | " + " | ".join(str(row[p]) for p in CLASSES) + " |")
    lines += ["", "## Fields (exact match, test)", "", "| Field | Exact |", "|---|---:|"]
    lines += [f"| `{f}` | {_pct(x)} |" for f, x in report["fields"].items()]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> None:
    from app.ml.rx.layout import MODEL_PATH

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=dataset.DEFAULT_LAYOUT_OUT)
    parser.add_argument("--seed", type=int, default=dataset.DEFAULT_SEED)
    parser.add_argument("--total", type=int, default=dataset.DEFAULT_TOTAL)
    parser.add_argument("--layout-model", type=Path, default=MODEL_PATH)
    parser.add_argument("--use-committed", action="store_true")
    parser.add_argument("--fit-calibration", action="store_true")
    parser.add_argument("--fonts", action="store_true",
                        help="add the training-font set's val and test splits (TRAIN fonts, chunks never trained on)")
    parser.add_argument("--workers", type=int, default=None)
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--json", type=Path, default=None)
    args = parser.parse_args(argv)
    report, cal = run(args.out, args.seed, args.total, args.layout_model, args.use_committed, args.workers,
                      args.fonts)
    if args.fit_calibration and not args.use_committed:
        cal.save(LAYOUT_CALIBRATION_PATH)
    md = to_markdown(report)
    if args.report:
        args.report.write_text(md)
    if args.json:
        args.json.write_text(json.dumps(report, indent=1, sort_keys=True, default=str))
    print(md)


if __name__ == "__main__":
    main()
