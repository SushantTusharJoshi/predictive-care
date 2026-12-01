"""Ingest an external set of prescription images with answer keys, as a held-out "external" evaluation split.

The images come from outside the generator (for example the GPT photo-style set described in the owner's
portfolio-docs/rx-gpt/README.md). Each image's answer key is either a JSON sidecar next to it (gpt_0001.png +
gpt_0001.json) or one line of a prompts.jsonl in the folder (same "id"). A key looks like:

    {"id": "gpt_0001", "image_file": "gpt_0001.png", "reference_date": "2026-11-30", "synthetic": true,
     "answer_key": {"class_label": ..., "problem": ..., "date_written": "YYYY-MM-DD", "allergies": ...,
                    "prescriber": ..., "medications": [{"drug_name", "strength", "dose", "route", "frequency",
                                                        "days", "quantity", "refills"}, ...]},
     "variety": {"layout", "capture", "legibility", "n_meds", ...}}

Ingest validates every key (required fields, known classes, problems, drugs and frequencies, real dates, a class
that agrees with the problem, the class the rules give the first medication line, synthetic: true) and that its
image exists and opens, then writes the valid ones to <out>/external/manifest.jsonl. Nothing is copied or
committed: the manifest points at the images where they are. This split is for evaluation only; train_reader.py
never reads it, so it joins training only by a deliberate code change.

Usage (from backend/):
    python -m app.ml.rx.external --dir ~/Downloads/rx-gpt-images                 # validate and write the manifest
    python -m app.ml.rx.external --dir ~/Downloads/rx-gpt-images --score --report /tmp/eval-external.md
"""
from __future__ import annotations

import argparse
import json
import tempfile
from datetime import date
from pathlib import Path

from app.data.prescriptions.spec import PLAUSIBILITY, TIMES_PER_DAY
from app.ml.rx.rules import CLASSES

DEFAULT_OUT = Path(tempfile.gettempdir()) / "predictive-care-rx-external"
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
PROBLEMS = {None: "valid", "missing_strength": "needs_clarification", "illegible_dose": "needs_clarification",
            "off_catalogue_drug": "needs_clarification", "allergy_conflict": "needs_clarification",
            "dose_above_max": "unsafe_dose", "expired_date": "expired", "future_date": "needs_clarification"}
MED_KEYS = ("drug_name", "strength", "dose", "frequency", "quantity", "refills")


def _iso(value) -> date | None:
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def load_keys(folder: Path) -> dict[str, dict]:
    """id -> key, from <id>.json sidecars and any prompts.jsonl in the folder (a sidecar wins)."""
    keys: dict[str, dict] = {}
    for jl in sorted(folder.glob("*.jsonl")):
        for line in jl.read_text().splitlines():
            if line.strip():
                rec = json.loads(line)
                if "id" in rec:
                    keys[rec["id"]] = rec
    for js in sorted(folder.glob("*.json")):
        rec = json.loads(js.read_text())
        keys[rec.get("id") or js.stem] = rec
    return keys


def validate(rec: dict) -> list[str]:
    """Every problem with one key, in plain words (empty when it is valid)."""
    from app.ml.rx.rules import classify_rules

    errors = []
    key = rec.get("answer_key")
    if rec.get("synthetic") is not True:
        errors.append("synthetic is not true")
    if not isinstance(key, dict):
        return errors + ["answer_key missing"]
    ref = _iso(rec.get("reference_date"))
    if ref is None:
        errors.append("reference_date is not a date")
    label = key.get("class_label")
    if label not in CLASSES:
        errors.append(f"class_label {label!r} is not one of {CLASSES}")
    problem = key.get("problem")
    if problem not in PROBLEMS:
        errors.append(f"problem {problem!r} is unknown")
    elif label in CLASSES and PROBLEMS[problem] != label:
        errors.append(f"class_label {label} does not match problem {problem}")
    written = _iso(key.get("date_written"))
    if written is None:
        errors.append("date_written is not a date")
    meds = key.get("medications")
    if not isinstance(meds, list) or not meds:
        return errors + ["medications missing"]
    for i, med in enumerate(meds):
        missing = [k for k in MED_KEYS if k not in med]
        if missing:
            errors.append(f"medication {i + 1} lacks {', '.join(missing)}")
            continue
        if med["frequency"] not in TIMES_PER_DAY:
            errors.append(f"medication {i + 1} frequency {med['frequency']!r} is not a daily schedule")
        if problem != "off_catalogue_drug" and med["drug_name"] not in PLAUSIBILITY:
            errors.append(f"medication {i + 1} drug {med['drug_name']!r} is not in the catalogue")
        for k in ("quantity", "refills"):
            if not isinstance(med[k], int):
                errors.append(f"medication {i + 1} {k} is not a whole number")
    if not errors and ref is not None:
        # the rules on the first line must give the key's class when that line carries the problem
        fields = expected_fields(rec)
        rules_label, _ = classify_rules(fields, ref)
        first_carries = problem in (None, "expired_date", "future_date") or _line_has_problem(meds[0], key, ref)
        if first_carries and rules_label != label:
            errors.append(f"the rules give {rules_label} for the first medication line, the key says {label}")
    return errors


def _line_has_problem(med: dict, key: dict, ref: date) -> bool:
    from app.ml.rx.rules import classify_rules

    fields = {**_med_fields(med), "date": key.get("date_written"), "allergies": key.get("allergies"),
              "prescriber": key.get("prescriber")}
    return classify_rules(fields, ref)[0] != "valid"


def _med_fields(med: dict) -> dict:
    return {"drug_name": med.get("drug_name") if med.get("drug_name") in PLAUSIBILITY else None,
            "strength": med.get("strength"), "dose": med.get("dose"), "route": med.get("route"),
            "frequency": med.get("frequency"), "quantity": med.get("quantity"), "refills": med.get("refills")}


def expected_fields(rec: dict) -> dict:
    """The fields of the first medication line, the date, prescriber and allergies, in the reader's format."""
    key = rec["answer_key"]
    return {**_med_fields(key["medications"][0]), "date": key.get("date_written"), "prescriber": key.get("prescriber"),
            "allergies": key.get("allergies")}


def ingest(folder: Path, out: Path = DEFAULT_OUT) -> dict:
    """Validate the folder and write <out>/external/manifest.jsonl; returns counts and the problems found."""
    from PIL import Image

    folder = folder.expanduser()
    keys = load_keys(folder)
    images = {p.stem: p for p in folder.iterdir() if p.suffix.lower() in IMAGE_SUFFIXES}
    rows, invalid, unreadable = [], {}, []
    for uid in sorted(keys):
        rec = keys[uid]
        path = folder / rec["image_file"] if rec.get("image_file") and (folder / rec["image_file"]).exists() \
            else images.get(uid)
        if path is None:
            continue
        errors = validate(rec)
        if errors:
            invalid[uid] = errors
            continue
        try:
            with Image.open(path) as im:
                im.verify()
        except Exception:
            unreadable.append(uid)
            continue
        key, variety = rec["answer_key"], rec.get("variety", {})
        rows.append({"uid": uid, "image": str(path.resolve()), "split": "external",
                     "class_label": key["class_label"], "problem": key["problem"], "fields": expected_fields(rec),
                     "reference_date": rec["reference_date"], "n_meds": len(key["medications"]),
                     "layout": variety.get("layout", "?"), "capture": variety.get("capture", "?"),
                     "legibility": variety.get("legibility", "?"), "font": variety.get("font", "?"),
                     "synthetic": True})
    missing = sorted(uid for uid in keys if uid not in {r["uid"] for r in rows} | set(invalid) | set(unreadable))
    no_key = sorted(set(images) - set(keys))
    (out / "external").mkdir(parents=True, exist_ok=True)
    with open(out / "external" / "manifest.jsonl", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    return {"keys": len(keys), "images": len(images), "valid": len(rows), "invalid": invalid,
            "unreadable": unreadable, "missing_image": missing, "image_without_key": no_key,
            "manifest": str(out / "external" / "manifest.jsonl")}


def _score_one(args) -> dict:
    from app.ml.rx.classifier import LocalRxClassifier

    path, ref = args
    clf = _CLF.setdefault("c", LocalRxClassifier())
    reading = clf.read(path)
    return {"fields": reading.fields, "raw": reading.confidence, "path": reading.path,
            "field_confidence": reading.field_confidence, "rereads": list(reading.rereads),
            "form_found": reading.form_found, "layout_model": reading.layout_model, "second": reading.second_fields}


_CLF: dict = {}


SLICES = ("layout", "capture", "legibility", "n_meds", "true", "problem", "font", "path", "model")
FIELDS = ("drug_name", "strength", "dose", "route", "frequency", "quantity", "refills", "prescriber", "date",
          "allergies")


def score(rows: list[dict], workers: int | None = None) -> dict:
    """The routed local classifier on the external split, overall and per layout, capture, legibility, number of
    medications, true class, problem, font and reader path; per field, how often it is right, how often it is
    marked "read" and how often a field marked read is wrong; and the future-dated forms. The rules use each
    key's own reference date."""
    from concurrent.futures import ProcessPoolExecutor

    from app.ml.rx import evaluate as ev
    from app.ml.rx.classifier import LocalRxClassifier, answer, status_review
    from app.ml.rx.rules import is_future

    with ProcessPoolExecutor(max_workers=workers) as pool:
        reads = list(pool.map(_score_one, [(r["image"], r["reference_date"]) for r in rows], chunksize=2))
    clf = LocalRxClassifier()
    out = []
    for r, rd in zip(rows, reads, strict=True):
        ref = date.fromisoformat(r["reference_date"])
        cal = clf.calibration_for(rd["path"], rd["layout_model"])
        label, _, conf, abstained, _, status = answer(rd["fields"], rd["raw"], rd["field_confidence"], rd["rereads"],
                                                      rd["path"], cal, ref, rd["layout_model"], rd["second"])
        review = abstained or bool(status_review(rd["fields"], status, ref)) or bool(rd["rereads"])
        matches = ev.field_matches(rd["fields"], r["fields"])
        matches["allergies"] = ev.normalize(rd["fields"].get("allergies")) == ev.normalize(r["fields"].get("allergies"))
        out.append({"uid": r["uid"], "true": r["class_label"], "pred": label, "review": review,
                    "abstained": abstained, "layout": r["layout"], "capture": r["capture"],
                    "legibility": r["legibility"], "n_meds": str(r.get("n_meds", "?")), "problem": str(r["problem"]),
                    "font": r.get("font", "?"), "path": rd["path"], "form_found": rd["form_found"],
                    "model": rd["layout_model"] or "-",
                    "fields": matches, "status": {f: status[f]["status"] for f in FIELDS if f in status},
                    "date_read": rd["fields"].get("date"), "future_read": is_future(rd["fields"], ref)})

    def summary(sub):
        n = len(sub)
        return {"n": n, "accuracy": sum(x["true"] == x["pred"] for x in sub) / n if n else 0.0,
                "flagged_valid": sum(x["pred"] == "valid" and x["true"] != "valid" for x in sub),
                "expired_valid": sum(x["pred"] == "valid" and x["true"] == "expired" for x in sub),
                "wrong_not_reviewed": sum(x["pred"] != x["true"] and not x["review"] for x in sub),
                "review": sum(x["review"] for x in sub),
                "date": sum(x["fields"]["date"] for x in sub) / n if n else 0.0,
                "abstained": sum(x["abstained"] for x in sub),
                "answered_right": sum(x["true"] == x["pred"] and not x["abstained"] for x in sub),
                "wrong_read": sum(1 for x in sub for f, st in x["status"].items() if st == "read" and not x["fields"][f]),
                "read": sum(1 for x in sub for st in x["status"].values() if st == "read")}

    fields = {}
    for f in FIELDS:
        read = [x for x in out if x["status"].get(f) == "read"]
        wrong = [x for x in read if not x["fields"][f]]
        fields[f] = {"exact": sum(x["fields"][f] for x in out) / len(out), "read": len(read),
                     "read_right": len(read) - len(wrong), "read_wrong": len(wrong),
                     "read_wrong_not_reviewed": sum(not x["review"] for x in wrong)}
    fut = [x for x in out if x["problem"] == "future_date"]
    future = {"n": len(fut), "needs_clarification": sum(x["pred"] == "needs_clarification" for x in fut),
              "valid": sum(x["pred"] == "valid" for x in fut), "date_exact": sum(x["fields"]["date"] for x in fut),
              "read_as_future": sum(x["future_read"] for x in fut), "review": sum(x["review"] for x in fut),
              "others_read_as_future": sum(x["future_read"] for x in out if x["problem"] != "future_date")}
    return {"overall": summary(out), "fields": fields, "future": future,
            **{k: {v: summary([x for x in out if x[k] == v]) for v in sorted({x[k] for x in out})}
               for k in SLICES}, "rows": out}


def to_markdown(report: dict) -> str:
    o = report["overall"]
    lines = ["# Prescription images: external held-out set", "",
             f"{o['n']} images. Accuracy {100 * o['accuracy']:.1f}%, flagged predicted valid {o['flagged_valid']}, "
             f"wrong and not sent to review {o['wrong_not_reviewed']}, sent to review {o['review']}, abstained "
             f"{o['abstained']} (answered {o['n'] - o['abstained']}, right {o['answered_right']}), date exact {100 * o['date']:.1f}%. Fields marked read: {o['read']}, of them wrong: "
             f"{o['wrong_read']}. The reader reads the first medication line only; an abstained form is "
             "answered needs_clarification and sent to review, so accuracy counts it right on that class.", "",
             "| Field | Exact | Marked read | Read and right | Read but wrong | Read but wrong, form not reviewed |",
             "|---|---:|---:|---:|---:|---:|"]
    for f, m in report["fields"].items():
        lines.append(f"| `{f}` | {100 * m['exact']:.1f}% | {m['read']} | {m['read_right']} | {m['read_wrong']} | "
                     f"{m['read_wrong_not_reviewed']} |")
    fu = report["future"]
    lines += ["", f"Future-dated forms: {fu['n']}; predicted needs_clarification {fu['needs_clarification']}, "
              f"predicted valid {fu['valid']}, date read exactly {fu['date_exact']}, read as a future date "
              f"{fu['read_as_future']}, sent to review {fu['review']}. Other forms read as future-dated: "
              f"{fu['others_read_as_future']}.", ""]
    for k in SLICES:
        lines += [f"| {k} | Images | Accuracy | Flagged predicted valid | Wrong, not reviewed | Abstained | "
                  "Answered and right | Date exact | Read but wrong / marked read |",
                  "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for v, m in report[k].items():
            lines.append(f"| {v} | {m['n']} | {100 * m['accuracy']:.1f}% | {m['flagged_valid']} | "
                         f"{m['wrong_not_reviewed']} | {m['abstained']} | {m['answered_right']} | "
                         f"{100 * m['date']:.1f}% | "
                         f"{m['wrong_read']} / {m['read']} |")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dir", type=Path, required=True, help="folder with the images and their keys")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--score", action="store_true", help="also score the routed local classifier on it")
    parser.add_argument("--workers", type=int, default=None)
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--json", type=Path, default=None, help="also write the full report (rows included)")
    args = parser.parse_args(argv)
    result = ingest(args.dir, args.out)
    print(f"{result['valid']} valid of {result['keys']} keys ({result['images']} images) -> {result['manifest']}")
    for name in ("invalid", "unreadable", "missing_image", "image_without_key"):
        items = result[name]
        if items:
            shown = list(items.items())[:20] if isinstance(items, dict) else items[:20]
            print(f"{name}: {len(items)}", *(f"  {x}" for x in shown), sep="\n")
    if args.score and result["valid"]:
        rows = [json.loads(line) for line in Path(result["manifest"]).read_text().splitlines()]
        report = score(rows, args.workers)
        md = to_markdown(report)
        if args.json:
            args.json.write_text(json.dumps(report, indent=1, sort_keys=True, default=str))
        if args.report:
            args.report.write_text(md)
        print(md)


if __name__ == "__main__":
    main()
