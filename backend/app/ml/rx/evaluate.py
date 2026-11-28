"""Evaluation harness: per-field exact match, per-class precision / recall / F1, and robustness slices.

Usage (from backend/, needs Pillow, numpy, pytesseract and tesseract):
    python -m app.ml.rx.evaluate                                   # 3000-image split, rules-only, test split
    python -m app.ml.rx.evaluate --total 600 --report ../docs/rx/eval-rules-only.md

evaluate() is generic: pass any extract (image path -> fields) and classify (fields -> (label, reasons)), so a
trained classifier can be scored on the same split and slices.
"""
import argparse
import json
import os
import platform
from collections.abc import Callable, Iterable
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from app.ml.rx import dataset
from app.ml.rx.extract import PREPROCESS_VERSION, TESSERACT_CONFIG, parse_fields
from app.ml.rx.rules import CLASSES, classify_rules

SCORED_FIELDS = ("drug_name", "strength", "dose", "route", "frequency", "quantity", "refills", "prescriber", "date")
SLICES: dict[str, Callable[[dict], str]] = {
    "style": lambda r: r["style"],
    "blur": lambda r: "blurred" if r["blur_radius"] else "sharp",
    "rotation": lambda r: "rotated" if r["rotation_deg"] else "level",
    "noise": lambda r: "noisy" if r["noise"] else "clean",
    "contrast": lambda r: "low" if r["low_contrast"] else "normal",
    "stamp": lambda r: "stamp" if r["stamp"] else "no stamp",
    "crossed_out": lambda r: "crossed-out qty" if r["crossed_out"] else "single qty",
}


def normalize(value) -> str | None:
    """Lowercase, collapse whitespace; None stays None (an expected null must be returned as null)."""
    return None if value is None else " ".join(str(value).lower().split())


def field_matches(predicted: dict, expected: dict) -> dict[str, bool]:
    return {f: normalize(predicted.get(f)) == normalize(expected.get(f)) for f in SCORED_FIELDS}


def prf(y_true: list[str], y_pred: list[str], classes: Iterable[str] = CLASSES) -> dict[str, dict]:
    out = {}
    for c in classes:
        tp = sum(t == c and p == c for t, p in zip(y_true, y_pred, strict=True))
        fp = sum(t != c and p == c for t, p in zip(y_true, y_pred, strict=True))
        fn = sum(t == c and p != c for t, p in zip(y_true, y_pred, strict=True))
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        out[c] = {"precision": precision, "recall": recall, "f1": f1, "support": tp + fn}
    return out


def _ocr_one(path: str) -> str:
    from app.ml.rx.extract import ocr_text

    return ocr_text(path)


def ocr_split(labels: list[dict], root: Path, cache_path: Path | None = None, workers: int | None = None) -> dict:
    """OCR text per uid, cached in a JSON keyed by Tesseract version and preprocessing version."""
    import pytesseract

    key = f"tesseract {pytesseract.get_tesseract_version()} | {TESSERACT_CONFIG} | preprocess {PREPROCESS_VERSION}"
    cache: dict = {}
    if cache_path and cache_path.exists():
        stored = json.loads(cache_path.read_text())
        cache = stored.get("texts", {}) if stored.get("key") == key else {}
    todo = [lab for lab in labels if lab["uid"] not in cache]
    if todo:
        os.environ.setdefault("OMP_THREAD_LIMIT", "1")
        with ProcessPoolExecutor(max_workers=workers) as pool:
            texts = pool.map(_ocr_one, [str(root / lab["image"]) for lab in todo], chunksize=4)
            cache.update({lab["uid"]: t for lab, t in zip(todo, texts, strict=True)})
        if cache_path:
            cache_path.write_text(json.dumps({"key": key, "texts": cache}, sort_keys=True))
    return {"key": key, "texts": {lab["uid"]: cache[lab["uid"]] for lab in labels}}


def evaluate(labels: list[dict], predicted_fields: dict[str, dict],
             classify: Callable[[dict], tuple[str, list[str]]] = classify_rules,
             predictions: dict[str, tuple[str, list[str]]] | None = None) -> dict:
    """Score predicted fields (uid -> fields dict) and class predictions against the ground truth.

    Class predictions come from classify(fields) per image, or from predictions (uid -> (label, reasons)) when a
    model predicts from the image itself.

    Returns {"n", "fields": {field: exact-match rate}, "all_fields": rate, "accuracy", "classes": {class: {precision,
    recall, f1, support}}, "macro_f1", "confusion": {true: {pred: n}}, "slices": {slice: {value: {...}}},
    "rows": [per-image results]}.
    """
    rows = []
    for lab in labels:
        pred = predicted_fields[lab["uid"]]
        match = field_matches(pred, lab["fields"])
        label, reasons = predictions[lab["uid"]] if predictions is not None else classify(pred)
        rows.append({"uid": lab["uid"], "true": lab["class_label"], "pred": label, "reasons": reasons,
                     "match": match, "render": lab["render"], "problem": lab["problem"]})
    report = _summary(rows)
    report["slices"] = {
        name: {value: _summary([r for r in rows if fn(r["render"]) == value], brief=True)
               for value in sorted({fn(r["render"]) for r in rows})}
        for name, fn in SLICES.items()
    }
    report["rows"] = rows
    return report


def _summary(rows: list[dict], brief: bool = False) -> dict:
    n = len(rows)
    y_true, y_pred = [r["true"] for r in rows], [r["pred"] for r in rows]
    per_class = prf(y_true, y_pred)
    out = {
        "n": n,
        "fields": {f: sum(r["match"][f] for r in rows) / n for f in SCORED_FIELDS} if n else {},
        "all_fields": sum(all(r["match"].values()) for r in rows) / n if n else 0.0,
        "accuracy": sum(t == p for t, p in zip(y_true, y_pred, strict=True)) / n if n else 0.0,
        "macro_f1": sum(c["f1"] for c in per_class.values()) / len(per_class),
    }
    if not brief:
        out["classes"] = per_class
        out["confusion"] = {t: {p: sum(r["true"] == t and r["pred"] == p for r in rows) for p in CLASSES}
                            for t in CLASSES}
    return out


def run_rules_eval(out: Path = dataset.DEFAULT_OUT, seed: int = dataset.DEFAULT_SEED,
                   total: int = dataset.DEFAULT_TOTAL, split: str = "test", workers: int | None = None) -> dict:
    """Render the split (if needed), OCR it (cached), extract fields and score the rules-only classifier."""
    labels = dataset.write_split(out, seed, total, (split,), workers)[split]
    ocr = ocr_split(labels, out, out / split / "ocr_cache.json", workers)
    predicted = {uid: parse_fields(text) for uid, text in ocr["texts"].items()}
    report = evaluate(labels, predicted)
    report["meta"] = {"seed": seed, "total": total, "split": split, "ocr": ocr["key"],
                      "python": platform.python_version()}
    return report


def _pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def to_markdown(report: dict) -> str:
    meta = report["meta"]
    lines = [
        "# Prescription images: rules-only baseline",
        "",
        "Tesseract OCR, field extraction and deterministic rules (`backend/app/ml/rx/`), scored on the held-out "
        f"test split of a {meta['total']}-image synthetic set (seed {meta['seed']}, {report['n']} test images). "
        "Synthetic data only; the dose table is illustrative, not clinical (see [rules.md](rules.md)).",
        "",
        f"OCR: {meta['ocr']}. Python {meta['python']}. Regenerate with "
        f"`python -m app.ml.rx.evaluate --total {meta['total']} --report ../docs/rx/eval-rules-only.md` "
        "from `backend/`.",
        "",
        f"Overall: accuracy {_pct(report['accuracy'])}, macro F1 {report['macro_f1']:.3f}, all nine fields right "
        f"on {_pct(report['all_fields'])} of images.",
        "",
        "## Classification (per class)",
        "",
        "| Class | Support | Precision | Recall | F1 |",
        "|---|---:|---:|---:|---:|",
    ]
    for c, m in report["classes"].items():
        lines.append(f"| `{c}` | {m['support']} | {m['precision']:.3f} | {m['recall']:.3f} | {m['f1']:.3f} |")
    lines += ["", "Confusion matrix (rows true, columns predicted):", "",
              "| true \\ pred | " + " | ".join(f"`{c}`" for c in CLASSES) + " |",
              "|---|" + "---:|" * len(CLASSES)]
    for t, row in report["confusion"].items():
        lines.append(f"| `{t}` | " + " | ".join(str(row[p]) for p in CLASSES) + " |")
    lines += ["", "## Extraction (exact match per field)", "",
              "Normalised as in `data/prescriptions/README.md`: lowercase, collapsed whitespace, null must be null.",
              "", "| Field | Exact match |", "|---|---:|"]
    lines += [f"| `{f}` | {_pct(v)} |" for f, v in report["fields"].items()]
    lines += ["", "## Robustness slices", "",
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
    parser.add_argument("--out", type=Path, default=dataset.DEFAULT_OUT, help="split directory (images, cache)")
    parser.add_argument("--seed", type=int, default=dataset.DEFAULT_SEED)
    parser.add_argument("--total", type=int, default=dataset.DEFAULT_TOTAL)
    parser.add_argument("--split", choices=dataset.SPLITS, default="test")
    parser.add_argument("--workers", type=int, default=None)
    parser.add_argument("--report", type=Path, default=None, help="write the markdown report here")
    parser.add_argument("--json", type=Path, default=None, help="write the full report (with rows) here")
    args = parser.parse_args(argv)
    report = run_rules_eval(args.out, args.seed, args.total, args.split, args.workers)
    md = to_markdown(report)
    if args.report:
        args.report.write_text(md)
    if args.json:
        args.json.write_text(json.dumps(report, indent=1, sort_keys=True))
    print(md)


if __name__ == "__main__":
    main()
