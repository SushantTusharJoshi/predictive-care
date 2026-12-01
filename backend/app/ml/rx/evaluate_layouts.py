"""Score the routed local classifier on the other layouts (app/data/prescriptions/layouts.py), per layout and capture.

Steps (deterministic by seed): render the layouts set's validation and test splits (dataset.write_layout_split; the
test captures are flat scans, photos, and photos of the sheet on a table with perspective), read every image the way
the API does (classifier.read_routed: fixed rows when they fit, rows found by label otherwise, by main's layouts-only
network on the sheets it answers and by the fonts network on the rest), fit the fonts network's calibration and
abstain threshold and the layout path's field-status floors on validation only (or load the committed
reader_layout_calibration.json and reader_layout_floors.json with --use-committed), then score the test split once.

Validation is the layouts set's validation split plus, with --xval, the external set's validation twin
(app.data.prescriptions.external_val, TRAIN fonts). Floors (fit_floors): per network and field, the lowest floor
alone, then the lowest floor for a value both networks read the same way, at which at least READ_TARGET of the
fields marked read are right on each validation set (on the base network's sheets never under main's 0.9, except
the date); the date, which decides whether a `valid` answer stands
(classifier.date_gate), is chosen with the answers: DATE_LIMITS on the layouts validation split, then the highest
layouts validation accuracy, then the fewest wrong fields marked read. Last, no validation sheet may be answered
wrong without a review (review_every_wrong_answer raises floors until none is).

Usage (from backend/, needs Pillow, numpy and scikit-learn):
    python -m app.ml.rx.evaluate_layouts --use-committed --report ../docs/rx/eval-layouts.md --json /tmp/eval-layouts.json
    python -m app.ml.rx.evaluate_layouts --xval /tmp/rx-xval --fit-calibration --fit-floors --fit-only
        # fit on validation only and rewrite reader_layout_calibration.json and reader_layout_floors.json
"""
from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from app.ml.rx import dataset
from app.ml.rx import evaluate as ev
from app.ml.rx.classifier import (
    BASE_LAYOUT_CALIBRATION_PATH,
    LAYOUT_CALIBRATION_PATH,
    LAYOUT_FLOORS_PATH,
    STATUS_FIELDS,
    Calibration,
    answer,
)
from app.ml.rx.rules import CLASSES

FLOOR_SWEEP = [0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.97, 0.98, 0.99, 0.995, 1.01]   # 1.01: never
# A field marked read must be exactly right on at least this share of each validation set's reads: half the 1%
# goal, because the validation fonts were seen in training and unseen handwriting reads worse.
READ_TARGET = 0.995
# The date floors keep the gated layouts validation answers at main's validation counts (flagged forms answered
# valid 14, expired ones 3, docs/rx/eval-handwriting-fonts.md) and every validation set's wrong-but-read share at
# or under half the 1% goal.
DATE_LIMITS = {"flagged_valid": 14, "expired_valid": 3, "wrong_read": 0.005}
# On the sheets main's network answers, every field keeps at least main's floor, alone and when both networks agree
# (classifier.READ_MIN "layout", chosen on main's validation, where it sent every wrong answer to review). Agreement
# is weak evidence there: both networks read the same phrase boxes.
MAIN_FLOOR = 0.9


def _read_one(args) -> dict:
    from app.ml.rx.classifier import read_routed
    from app.ml.rx.reader import GlyphNet, default_model

    path, layout_path, base_path = args
    lay = _LAYOUT.setdefault(layout_path, GlyphNet.load(Path(layout_path)))
    base = _LAYOUT.setdefault(base_path, GlyphNet.load(Path(base_path))) if base_path else None
    r = read_routed(path, default_model(), layout_model=lay, base_model=base)
    return {"fields": r.fields, "raw_confidence": r.confidence, "path": r.path, "page_found": r.page_found,
            "field_confidence": r.field_confidence, "rereads": list(r.rereads), "labels": list(r.labels_found),
            "layout_model": r.layout_model, "second": r.second_fields}


_LAYOUT: dict = {}


def read_split(labels: list[dict], root: Path, layout_path: Path, workers: int | None = None,
               base_path: Path | None = None) -> dict:
    jobs = [(str(root / lab["image"]), str(layout_path), str(base_path) if base_path else None) for lab in labels]
    with ProcessPoolExecutor(max_workers=workers) as pool:
        out = list(pool.map(_read_one, jobs, chunksize=4))
    return {lab["uid"]: o for lab, o in zip(labels, out, strict=True)}


def xval_labels(folder: Path, out: Path) -> list[dict]:
    """The external set's validation twin (external_val.py) as rows: ingested and checked by app.ml.rx.external.

    Refuses (ValueError) any folder that is not exactly that twin, so a fit can never run on a test set: every id
    must start with "xval_", every font must be a VAL font of fonts/split.json, and every image's plan hash (in its
    sidecar) must match external_val_manifest.jsonl. On the platform the manifest was rendered on, every image's
    SHA-256 must match too (elsewhere the bytes differ by rounding and are not compared)."""
    import hashlib

    from app.data.prescriptions.external_val import MANIFEST
    from app.data.prescriptions.layouts import font_split
    from app.data.prescriptions.render_external import same_render_env
    from app.ml.rx.external import ingest

    result = ingest(folder, out)
    rows = [{**json.loads(line), "set": "xval"} for line in Path(result["manifest"]).read_text().splitlines()]
    committed = {e["id"]: e for e in map(json.loads, MANIFEST.read_text().splitlines())}
    val_fonts = set(font_split()["val"])
    same_bytes = same_render_env(next(iter(committed.values())).get("render_env"))

    def ok(r: dict) -> bool:
        side = Path(r["image"]).with_suffix(".json")
        plan = json.loads(side.read_text()).get("variety", {}).get("plan_sha256") if side.exists() else None
        return (r["uid"].startswith("xval_") and r["font"] in val_fonts and r["uid"] in committed
                and plan == committed[r["uid"]]["plan_sha256"]
                and (not same_bytes
                     or hashlib.sha256(Path(r["image"]).read_bytes()).hexdigest() == committed[r["uid"]]["sha256"]))

    bad = [r["uid"] for r in rows if not ok(r)]
    if not rows or bad:
        raise ValueError(f"--xval {folder} is not the validation twin of external_val_manifest.jsonl "
                         f"({len(bad)} of {len(rows)} rows fail: {bad[:5]}); refusing to fit on it")
    return rows


def _expected(lab: dict) -> dict:
    return {**lab["fields"], "allergies": lab["allergies"] if "allergies" in lab else lab["fields"].get("allergies")}


def _meta(lab: dict) -> tuple[str, str, str]:
    if isinstance(lab.get("layout"), dict):
        return lab["layout"]["layout"], lab["layout"]["capture"], lab["layout"]["hand"]
    return lab.get("layout", "?"), lab.get("capture", "?"), lab.get("legibility", "?")


def _set(lab: dict) -> str:
    return lab.get("set") or ("fonts" if lab["uid"].startswith("F") else "layouts")


def _cal(calibrations: dict, r: dict) -> Calibration:
    return calibrations[f"layout:{r['layout_model'] or 'fonts'}" if r["path"] == "layout" else "fixed"]


def matches(r: dict, lab: dict) -> dict:
    out = ev.field_matches(r["fields"], lab["fields"])
    out["allergies"] = ev.normalize(r["fields"].get("allergies")) == ev.normalize(_expected(lab).get("allergies"))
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
    from app.ml.rx.evaluate_trained import reference_date

    rows = []
    for lab in labels:
        r = readings[lab["uid"]]
        cal = _cal(calibrations, r)
        ref = reference_date(lab)
        label, reasons, conf, abstained, rules_label, status = answer(
            r["fields"], r["raw_confidence"], r["field_confidence"], r["rereads"], r["path"], cal, ref,
            r.get("layout_model"), r.get("second"))
        review = review_outcome(conf, cal.threshold, r["rereads"]) + status_review(r["fields"], status, ref)
        layout, capture, hand = _meta(lab)
        rows.append({"uid": lab["uid"], "true": lab["class_label"], "pred": label, "rules": rules_label,
                     "abstained": abstained, "review": bool(review) or abstained, "path": r["path"],
                     "page": r["page_found"], "layout": layout, "capture": capture, "hand": hand,
                     "confidence": conf, "set": _set(lab), "model": r.get("layout_model") or "-",
                     "fields": matches(r, lab), "status": {f: s["status"] for f, s in status.items()}})
    y_true, y_pred = [r["true"] for r in rows], [r["pred"] for r in rows]
    classes = ev.prf(y_true, y_pred)
    read = {f: [0, 0] for f in STATUS_FIELDS}
    for r in rows:
        for f, st in r["status"].items():
            if st == "read":
                read[f][0] += 1
                read[f][1] += not r["fields"][f]
    read_total = sum(v[0] for v in read.values())
    read_wrong = sum(v[1] for v in read.values())
    scored_total = sum(read[f][0] for f in ev.SCORED_FIELDS)
    scored_right = scored_total - sum(read[f][1] for f in ev.SCORED_FIELDS)
    return {
        "n": len(rows), "accuracy": sum(a == b for a, b in zip(y_true, y_pred, strict=True)) / len(rows),
        "rules_accuracy": sum(r["rules"] == r["true"] for r in rows) / len(rows),
        "macro_f1": sum(c["f1"] for c in classes.values()) / len(classes), "classes": classes,
        "confusion": {t: {p: sum(r["true"] == t and r["pred"] == p for r in rows) for p in CLASSES} for t in CLASSES},
        "flagged_valid": sum(r["pred"] == "valid" and r["true"] != "valid" for r in rows),
        "expired_valid": sum(r["pred"] == "valid" and r["true"] == "expired" for r in rows),
        "confident_wrong": sum(r["pred"] != r["true"] and not r["review"] for r in rows),
        "review": sum(r["review"] for r in rows),
        "answered": sum(not r["abstained"] for r in rows),
        "answered_right": sum(not r["abstained"] and r["pred"] == r["true"] for r in rows),
        "read_fields_right": (scored_right, scored_total),
        "read_wrong": (read_wrong, read_total), "read_by_field": {f: tuple(v) for f, v in read.items()},
        "fields": {f: sum(r["fields"][f] for r in rows) / len(rows) for f in ev.SCORED_FIELDS},
        "slices": {"layout": _slice(rows, lambda r: r["layout"]), "capture": _slice(rows, lambda r: r["capture"]),
                   "hand": _slice(rows, lambda r: r["hand"]), "path": _slice(rows, lambda r: r["path"]),
                   "set": _slice(rows, lambda r: r["set"]), "model": _slice(rows, lambda r: r["model"])},
        "rows": rows,
    }


# ---------------------------------------------------------------- fitting on validation

def fit_layout_calibration(labels: list[dict], readings: dict, model_path: Path) -> Calibration:
    """The fonts network's calibration and abstain threshold (evaluate_trained.fit_calibration), on the validation
    sheets it reads (layout path, not answered by the base network); it records the sha256 of model_path."""
    from app.ml.rx.classifier import file_sha256
    from app.ml.rx.evaluate_trained import fit_calibration

    on_fonts = [lab for lab in labels if readings[lab["uid"]]["path"] == "layout"
                and readings[lab["uid"]].get("layout_model") != "base"]
    cal = fit_calibration(on_fonts, readings)
    cal.meta["model_sha256"] = file_sha256(model_path)
    return cal


def _read_terms(r: dict, f: str) -> tuple[bool, float, bool]:
    """(the value may be read at all, its confidence, the other network read the same value) for field_status."""
    from app.ml.rx.classifier import _norm, plausible

    v = r["fields"].get(f)
    ok = not (v is None or "~" in str(v) or f in r["rereads"] or not plausible(f, r["fields"], r["rereads"]))
    second = r.get("second")
    return ok, float(r["field_confidence"].get(f, 0.0) or 0.0), second is not None and _norm(second.get(f)) == _norm(v)


def _field_read(r: dict, f: str, alone: float, agreed: float, terms=None) -> bool:
    """What classifier.field_status marks "read" with these two floors."""
    ok, conf, same = terms or _read_terms(r, f)
    return ok and (conf >= alone or (same and conf >= agreed))


def fit_floors(sets: dict[str, list[dict]], readings: dict, calibrations: dict) -> dict:
    """{"floors": network -> field -> [alone, agreed], "date": the date search}, from validation only.

    Every field but the date: per network, the lowest FLOOR_SWEEP value alone, then the lowest agreed floor (at or
    under it), at which at least READ_TARGET of the fields marked read are right on every validation set (sheets
    on the layout path read by that network). The date, for both networks at once: the pairs whose gated answers
    meet DATE_LIMITS (on the layouts validation split; the wrong-but-read share on every set), then the highest
    layouts validation accuracy, then the fewest wrong fields marked read over all validation sets."""
    import itertools

    from app.ml.rx.classifier import decide
    from app.ml.rx.evaluate_trained import reference_date

    names = sorted(sets)
    rows = [(name, lab, readings[lab["uid"]]) for name in names for lab in sets[name]]
    lay = [(n, lab, r, matches(r, lab)) for n, lab, r in rows if r["path"] == "layout"]
    pairs = [(a, g) for a in FLOOR_SWEEP for g in FLOOR_SWEEP if g <= a]
    floors: dict = {}
    for model in ("base", "fonts"):
        mine = [x for x in lay if (x[2].get("layout_model") or "fonts") == model]
        floors[model] = {}
        for f in STATUS_FIELDS:
            terms = [(n, m[f], _read_terms(r, f)) for n, _, r, m in mine]

            def ok(a, g, terms=terms):
                for name in names:
                    got = [right for n, right, t in terms if n == name and _field_read(None, "", a, g, t)]
                    if len(got) - sum(got) > (1 - READ_TARGET) * len(got):
                        return False
                return True
            alone = next((a for a in FLOOR_SWEEP if ok(a, 9.0)), FLOOR_SWEEP[-1])
            floors[model][f] = [alone, next((g for g in FLOOR_SWEEP if g <= alone and ok(alone, g)), alone)]
            if model == "base":
                floors[model][f] = [max(x, MAIN_FLOOR) for x in floors[model][f]]
    # fixed answers before the date gate, and what every field but the date contributes to the read counts
    base_rows = []
    other = {name: [0, 0] for name in names}
    for n, lab, r in rows:
        m = matches(r, lab)
        label, _, _, abstained, _ = decide(r["fields"], r["raw_confidence"], _cal(calibrations, r), reference_date(lab))
        model = r.get("layout_model") or "fonts"
        for f in STATUS_FIELDS:
            if f == "date" and r["path"] == "layout":
                continue
            a, g = floors[model][f] if r["path"] == "layout" else (0.3, 0.3)
            if r["path"] == "fixed":
                from app.ml.rx.classifier import field_status
                hit = field_status(r["fields"], r["field_confidence"], r["rereads"])[f]["status"] == "read"
            else:
                hit = _field_read(r, f, a, g)
            if hit:
                other[n][0] += 1
                other[n][1] += not m[f]
        base_rows.append((n, lab, r, m, label, abstained, model, _read_terms(r, "date")))
    best = None
    search = []
    base_pairs = [(a, g) for a, g in pairs if g >= MAIN_FLOOR]     # main's bound holds for the date too
    for (ba, bg), (fa, fg) in itertools.product(base_pairs, pairs):
        date_floor = {"base": (ba, bg), "fonts": (fa, fg)}
        right = {name: 0 for name in names}
        counts = {name: list(other[name]) for name in names}
        flagged = expired = 0
        for n, lab, r, m, label, _, model, terms in base_rows:
            if r["path"] == "layout":
                hit = _field_read(r, "date", *date_floor[model], terms)
                if hit:
                    counts[n][0] += 1
                    counts[n][1] += not m["date"]
                if label == "valid" and not hit:
                    label = "needs_clarification"
            right[n] += label == lab["class_label"]
            if n == "layouts" and label == "valid" and lab["class_label"] != "valid":
                flagged += 1
                expired += lab["class_label"] == "expired"
        share = {name: c[1] / c[0] if c[0] else 0.0 for name, c in counts.items()}
        accuracy = {name: right[name] / len(sets[name]) for name in names}
        meets = flagged <= DATE_LIMITS["flagged_valid"] and expired <= DATE_LIMITS["expired_valid"] and \
            all(v <= DATE_LIMITS["wrong_read"] for v in share.values())
        wrong = sum(c[1] for c in counts.values())
        search.append({"base": [ba, bg], "fonts": [fa, fg], "meets": meets, "accuracy": accuracy,
                       "flagged_valid": flagged, "expired_valid": expired, "wrong_read": share})
        key = (accuracy.get("layouts", 0.0), -wrong)
        if meets and (best is None or key > best[0]):
            best = (key, date_floor)
    if best is not None:
        for model in ("base", "fonts"):
            floors[model]["date"] = list(best[1][model])
    meeting = sorted((x for x in search if x["meets"]), key=lambda x: -x["accuracy"].get("layouts", 0.0))
    raised = review_every_wrong_answer(rows, floors, calibrations)
    return {"floors": floors, "date_pairs": len(search), "date_pairs_meeting": len(meeting),
            "date_best": meeting[:10], "raised_for_review": raised}


def _unreviewed_wrong(rows: list, calibrations: dict) -> list:
    """(label, reading, field status) of every validation sheet answered wrong and not sent to review."""
    from app.ml.rx.classifier import review_outcome, status_review
    from app.ml.rx.evaluate_trained import reference_date

    out = []
    for _, lab, r in rows:
        cal = _cal(calibrations, r)
        ref = reference_date(lab)
        label, _, conf, abstained, _, status = answer(r["fields"], r["raw_confidence"], r["field_confidence"],
                                                      r["rereads"], r["path"], cal, ref, r.get("layout_model"),
                                                      r.get("second"))
        review = abstained or review_outcome(conf, cal.threshold, r["rereads"]) or status_review(r["fields"], status,
                                                                                                    ref)
        if label != lab["class_label"] and not review:
            out.append((lab, r, status))
    return out


def review_every_wrong_answer(rows: list, floors: dict, calibrations: dict) -> list:
    """Raise floors until no validation sheet is answered wrong without a review (a hard constraint): for each such
    sheet on the layout path, the field the rules use that is marked read with the lowest confidence (a field
    other than the date first, since the date also decides `valid`) gets both its floors raised to the next
    FLOOR_SWEEP value above that confidence, so it reads "unsure" and sends the sheet to review. Returns the
    raises made, in order."""
    import app.ml.rx.classifier as C
    from app.ml.rx.classifier import DECISION_FIELDS

    raised = []
    for _ in range(200):
        C.LAYOUT_FLOORS.clear()
        C.LAYOUT_FLOORS.update({m: {f: tuple(v) for f, v in fl.items()} for m, fl in floors.items()})
        bad = [x for x in _unreviewed_wrong(rows, calibrations) if x[1]["path"] == "layout"]
        if not bad:
            break
        lab, r, st = bad[0]
        model = r.get("layout_model") or "fonts"
        read = [f for f in DECISION_FIELDS if st[f]["status"] == "read"]
        if not read:
            break
        f = min(read, key=lambda f: (f == "date", st[f]["confidence"]))
        up = next((x for x in FLOOR_SWEEP if x > st[f]["confidence"]), FLOOR_SWEEP[-1])
        floors[model][f] = [max(floors[model][f][0], up), max(floors[model][f][1], up)]
        raised.append({"sheet": lab["uid"], "network": model, "field": f, "to": floors[model][f]})
    return raised


def run(out: Path, seed: int, total: int, layout_path: Path, use_committed: bool, workers: int | None = None,
        fonts: bool = False, xval: Path | None = None, fit_only: bool = False, base_path: Path | None = None,
        validation: bool = True):
    import app.ml.rx.classifier as C
    from app.ml.rx.classifier import default_calibration
    from app.ml.rx.layout import BASE_MODEL_PATH

    base_path = base_path or BASE_MODEL_PATH
    validation = validation or not use_committed      # fitting needs the validation readings
    labels = dataset.write_layout_split(out, seed, total, ("val", "test") if validation else ("test",), workers,
                                        fonts)
    val_labels = list(labels["val"]) if validation else []
    if xval is not None and validation:
        val_labels += xval_labels(xval, out / "xval")
    val = read_split(val_labels, out, layout_path, workers, base_path) if validation else {}
    from app.ml.rx.classifier import _checked_calibration, load_layout_floors

    base_cal = _checked_calibration(BASE_LAYOUT_CALIBRATION_PATH, base_path)
    if use_committed:     # refuses files fitted for other model files than the ones read with
        layout_cal = _checked_calibration(LAYOUT_CALIBRATION_PATH, layout_path)
        floors = {"floors": load_layout_floors(LAYOUT_FLOORS_PATH, {"base": base_path, "fonts": layout_path})}
    else:
        layout_cal = fit_layout_calibration(val_labels, val, layout_path)
    cals = {"fixed": default_calibration(), "layout:fonts": layout_cal, "layout:base": base_cal}
    if not use_committed:
        sets: dict = {}
        for lab in val_labels:
            sets.setdefault(_set(lab), []).append(lab)
        floors = fit_floors(sets, val, cals)
    C.LAYOUT_FLOORS.clear()      # score with these floors (the fitted ones before they are written)
    C.LAYOUT_FLOORS.update({m: {f: tuple(v) for f, v in fl.items()} for m, fl in floors["floors"].items()})
    report = {}
    if validation:
        report["validation"] = score(val_labels, val, cals)
        report["validation"].pop("rows")
    if not fit_only:
        test = read_split(labels["test"], out, layout_path, workers, base_path)
        report.update(score(labels["test"], test, cals))
    report["floors"] = floors
    from app.ml.rx.classifier import file_sha256

    report["model_sha256"] = {"base": file_sha256(base_path), "fonts": file_sha256(layout_path)}
    report["calibration"] = {"threshold": layout_cal.threshold, "meta": {k: v for k, v in layout_cal.meta.items()
                                                                         if k != "validation_sweep"},
                             "base_threshold": base_cal.threshold}
    return report, layout_cal, floors


def _pct(x: float) -> str:
    return f"{100 * x:.1f}%"


def _summary_line(r: dict) -> str:
    rw, rt = r["read_wrong"]
    return (f"accuracy {_pct(r['accuracy'])}, macro F1 {r['macro_f1']:.3f}, flagged forms predicted `valid` "
            f"{r['flagged_valid']} (expired {r['expired_valid']}), answered {r['answered']} (right "
            f"{r['answered_right']}), wrong and not sent to review {r['confident_wrong']}, fields marked read "
            f"{rt}, of them wrong {rw} ({_pct(rw / rt if rt else 0)})")


def to_markdown(report: dict) -> str:
    v = report.get("validation")
    fl = report["floors"]["floors"]
    lines = [
        "# Prescription images: other layouts and photo captures",
        "",
        "The routed local classifier (fixed rows for our own form, rows found by their printed labels otherwise; "
        "`classifier.read_routed`) on the generated layouts set (`app/data/prescriptions/layouts.py`): five "
        "fictional layouts, three capture types, three handwriting styles. On the layout path main's layouts-only "
        "network (`reader_layout_base.npz`) answers the sheets it is sure of by main's own calibration, the network "
        "trained with handwriting fonts (`reader_layout.npz`) the rest. Synthetic data only; the dose table is "
        "illustrative, not clinical. Calibration and field-status floors fitted on validation, test scored once.",
        "",
    ]
    if "n" in report:
        lines += [f"Test: {report['n']} images. " + _summary_line(report) + f". Sent to review: {report['review']}.",
                  ""]
    if v:
        lines += [f"Validation: {v['n']} images. " + _summary_line(v) + ".", ""]
    lines += [f"Abstain thresholds: fonts network {report['calibration']['threshold']:.2f} (fitted on validation), "
              f"base network {report['calibration']['base_threshold']:.2f} (main's). Field-status floors, alone / "
              "when both networks read the same value:", "",
              "| Field | Base network | Fonts network |", "|---|---:|---:|"]
    for f in STATUS_FIELDS:
        cell = lambda a: "never" if a > 1 else f"{a:g}"  # noqa: E731
        lines.append(f"| `{f}` | {cell(fl['base'][f][0])} / {cell(fl['base'][f][1])} | "
                     f"{cell(fl['fonts'][f][0])} / {cell(fl['fonts'][f][1])} |")
    lines.append("")
    if "n" not in report:
        return "\n".join(lines) + "\n"
    for name in ("layout", "capture", "hand", "path", "model", "set"):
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
    lines += ["", "## Fields (test)", "", "| Field | Exact | Marked read | Read but wrong |", "|---|---:|---:|---:|"]
    for f in STATUS_FIELDS:
        exact = f"{_pct(report['fields'][f])}" if f in report["fields"] else "-"
        n, w = report["read_by_field"][f]
        lines.append(f"| `{f}` | {exact} | {n} | {w} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> None:
    from app.ml.rx.layout import BASE_MODEL_PATH, MODEL_PATH

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=dataset.DEFAULT_LAYOUT_OUT)
    parser.add_argument("--seed", type=int, default=dataset.DEFAULT_SEED)
    parser.add_argument("--total", type=int, default=dataset.DEFAULT_TOTAL)
    parser.add_argument("--layout-model", type=Path, default=MODEL_PATH)
    parser.add_argument("--base-model", type=Path, default=BASE_MODEL_PATH)
    parser.add_argument("--use-committed", action="store_true")
    parser.add_argument("--fit-calibration", action="store_true", help="rewrite reader_layout_calibration.json")
    parser.add_argument("--fit-floors", action="store_true", help="rewrite reader_layout_floors.json")
    parser.add_argument("--fit-only", action="store_true", help="fit and report validation; do not read the test split")
    parser.add_argument("--xval", type=Path, default=None,
                        help="folder of the external validation twin (app.data.prescriptions.external_val)")
    parser.add_argument("--fonts", action="store_true",
                        help="add the training-font set's val and test splits (TRAIN fonts, chunks never trained on)")
    parser.add_argument("--no-validation", action="store_true",
                        help="with --use-committed: read the test split only (CI)")
    parser.add_argument("--workers", type=int, default=None)
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--json", type=Path, default=None)
    args = parser.parse_args(argv)
    report, cal, floors = run(args.out, args.seed, args.total, args.layout_model, args.use_committed, args.workers,
                              args.fonts, args.xval, args.fit_only, args.base_model, not args.no_validation)
    if not args.use_committed:
        if args.fit_calibration:
            cal.save(LAYOUT_CALIBRATION_PATH)
        if args.fit_floors:
            import re

            LAYOUT_FLOORS_PATH.write_text(re.sub(r"\[\s+([\d.]+),\s+([\d.]+)\s+\]", r"[\1, \2]", json.dumps({
                "floors": floors["floors"], "read_target": READ_TARGET, "date_limits": DATE_LIMITS,
                "main_floor": MAIN_FLOOR, "model_sha256": report["model_sha256"],
                "fitted_on": "validation: layouts val split" + (" + external validation twin" if args.xval else ""),
                "date_pairs": floors["date_pairs"], "date_pairs_meeting": floors["date_pairs_meeting"]},
                indent=1, sort_keys=True)) + "\n")
    md = to_markdown(report)
    if args.report:
        args.report.write_text(md)
    if args.json:
        args.json.write_text(json.dumps(report, indent=1, sort_keys=True, default=str))
    print(md)


if __name__ == "__main__":
    main()
