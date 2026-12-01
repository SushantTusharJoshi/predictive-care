"""A validation twin of the external set: new answer keys in the owner's generator style, drawn in the VAL fonts.

The external set (render_external.py) is a test set: its 1000 owner keys are drawn in the 5 held-out TEST fonts and
nothing may be chosen on it. Choices that depend on how the reader behaves on such sheets (which layout model reads
a page, the layout path's calibration, the per-field read floors and plausibility checks) are made on this set
instead:

- keys: the same generator as the owner's portfolio-docs/rx-gpt/prompts.jsonl (same layouts, captures,
  legibility, outcomes, drug lines, allergies, date formats and weights, reference date 2026-11-30), run with a new
  seed (KEY_SEED), so no row repeats an owner key; ids are xval_0001 .. xval_1000;
- drawing: render_external's mapping (layouts L0 to L5, captures, legibility jitter, papers, inks), every
  handwritten value in one of the 3 VAL fonts of fonts/split.json (held out of training, like the TEST fonts, so
  the fitted floors see handwriting the network has not learned), each used equally often, with drawing seeds
  RENDER_SEED + i, disjoint from every other set (own form, layouts and font chunks, the external set).

`external_val_manifest.jsonl` holds every row's plan and the SHA-256 of its PNG; --check re-renders and compares.
The images are not committed.

Usage (from backend/):
    python -m app.data.prescriptions.external_val --out <folder>             # keys, images and sidecars
    python -m app.data.prescriptions.external_val --out <folder> --check --limit 40
    python -m app.ml.rx.external --dir <folder> --score                     # read and score it
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta
from pathlib import Path

KEY_SEED = 31_000_000
RENDER_SEED = 31_000_000
REFERENCE = date(2026, 11, 30)
COUNT = 1000
MANIFEST = Path(__file__).with_name("external_val_manifest.jsonl")

# The owner's generator, as written for prompts.jsonl (weights in percent)
OFF_CATALOGUE = ["zolvatrine", "mexapril", "cortilazide"]
LAYOUTS = ["L0", "L1", "L2", "L3", "L4", "L5"]
CAPTURE = [("flat_scan", 15), ("phone_straight", 25), ("phone_tilted", 25), ("crumpled_or_folded", 20),
           ("low_light_shadow_glare", 15)]
LEGIBILITY = [("clear", 30), ("average", 40), ("messy", 20), ("illegible_scrawl", 10)]
OUTCOMES = [("valid", 40), ("needs_clarification", 20), ("unsafe_dose", 15), ("expired", 15), ("future_dated", 10)]
DATE_FORMATS = [("MM/DD/YYYY", 50), ("M/D/YY", 25), ("DD-Mon-YYYY", 25)]
PAPER = ["white", "white", "off-white", "pale pink", "pale yellow", "pale green", "pale blue"]
INK = ["blue ballpoint", "black ballpoint", "black felt pen", "blue gel pen", "pencil"]
PATIENT_FIRST = ["Alex", "Sam", "Jordan", "Taylor", "Morgan", "Casey", "Riley", "Jamie", "Drew", "Quinn"]
PATIENT_LAST = ["Sample", "Testa", "Fictor", "Mockley", "Demoson", "Placer", "Notreal", "Exampleton"]
PRESCRIBERS = ["Dr. Avery Placeholder, MD", "Dr. Jordan Testcase, DO", "Dr. Morgan Fictive, MD",
               "Dr. Riley Mockwell, NP", "Dr. Casey Samplewood, MD", "Dr. Quinn Notreal, PA"]
TIMES = {"once_daily": 1, "twice_daily": 2}


def build_keys(seed: int = KEY_SEED, count: int = COUNT) -> list[dict]:
    """`count` answer keys in the prompts.jsonl format (without the prompt text), fully determined by seed."""
    from app.data.prescriptions.spec import PLAUSIBILITY as DRUGS

    rng = random.Random(seed)

    def pick(pairs):
        return rng.choices([p[0] for p in pairs], weights=[p[1] for p in pairs])[0]

    rows = []
    for i in range(1, count + 1):
        cls = pick(OUTCOMES)
        lay = LAYOUTS[(i - 1) % len(LAYOUTS)] if rng.random() < 0.85 else LAYOUTS[0]
        leg, cap, df = pick(LEGIBILITY), pick(CAPTURE), pick(DATE_FORMATS)
        if cls == "expired":
            d = REFERENCE - timedelta(days=rng.randint(370, 1500))
        elif cls == "future_dated":
            d = REFERENCE + timedelta(days=rng.randint(5, 900))
        else:
            d = REFERENCE - timedelta(days=rng.randint(0, 330))
        n = rng.choices([1, 2, 3], weights=[60, 28, 12])[0]
        meds, problem = [], None
        for _ in range(n):
            drug = rng.choice(list(DRUGS))
            strengths, mx = DRUGS[drug]
            s = rng.choice(strengths)
            fq = rng.choice(list(TIMES))
            tabs = 1 if rng.random() < 0.8 else 2
            m = {"drug_name": drug, "strength": f"{s:g} mg", "dose": "", "route": "oral", "frequency": fq,
                 "days": rng.choice([7, 10, 14, 30, 90]), "quantity": None, "refills": rng.choice([0, 0, 1, 2, 3, 5])}
            while tabs * s * TIMES[fq] > mx:     # every line that is not the problem stays within the maximum
                if tabs > 1:
                    tabs -= 1
                elif fq == "twice_daily":
                    fq = "once_daily"
                else:
                    s = min(strengths)
                    break
            m.update(strength=f"{s:g} mg", dose=f"{tabs} tablet" + ("s" if tabs > 1 else ""), frequency=fq,
                     quantity=tabs * TIMES[fq] * m["days"])
            meds.append(m)
        if cls == "unsafe_dose":
            m = meds[0]
            strengths, mx = DRUGS[m["drug_name"]]
            s = max(strengths)
            tabs = int(mx // (s * 2)) + 2
            m.update(strength=f"{s:g} mg", dose=f"{tabs} tablets", frequency="twice_daily",
                     quantity=tabs * 2 * m["days"])
            problem = "dose_above_max"
        elif cls == "needs_clarification":
            problem = rng.choice(["missing_strength", "illegible_dose", "off_catalogue_drug", "allergy_conflict"])
            if problem == "missing_strength":
                meds[0]["strength"] = None
            if problem == "illegible_dose":
                meds[0]["dose"] = None
            if problem == "off_catalogue_drug":
                meds[0]["drug_name"] = rng.choice(OFF_CATALOGUE)
        elif cls == "expired":
            problem = "expired_date"
        elif cls == "future_dated":
            problem = "future_date"
        allergy = "penicillin" if problem != "allergy_conflict" and rng.random() < 0.2 else (
            "sulfa" if rng.random() < 0.1 else "NKDA")
        if problem == "allergy_conflict":
            meds[0].update(drug_name="lisinopril", strength="10 mg", dose="1 tablet", frequency="once_daily",
                           quantity=meds[0]["days"])
            allergy = "ACE inhibitors"
        patient = f"{rng.choice(PATIENT_FIRST)} {rng.choice(PATIENT_LAST)}"
        dob = date(rng.randint(1940, 2005), rng.randint(1, 12), rng.randint(1, 28))
        paper, ink, prescriber = rng.choice(PAPER), rng.choice(INK), rng.choice(PRESCRIBERS)
        rng.randint(0, 9), rng.randint(1000, 9999)    # the generator's clinic phone number (not drawn)
        rows.append({"id": f"xval_{i:04d}", "image_file": f"xval_{i:04d}.png",
                     "answer_key": {"class_label": "needs_clarification" if cls == "future_dated" else cls,
                                    "problem": problem, "date_written": d.isoformat(), "date_format": df,
                                    "allergies": allergy, "prescriber": prescriber, "patient": patient,
                                    "dob": dob.isoformat(), "medications": meds},
                     "variety": {"layout": lay, "capture": cap, "legibility": leg, "paper": paper, "ink": ink,
                                 "n_meds": n},
                     "reference_date": REFERENCE.isoformat(), "synthetic": True})
    return rows


def plans(rows: list[dict]) -> list[dict]:
    """render_external's drawing plans for these keys, in the VAL fonts, seeded from RENDER_SEED."""
    from app.data.prescriptions.render_external import plan

    return plan(rows, RENDER_SEED, split="val")


def main(argv: list[str] | None = None) -> None:
    from app.data.prescriptions.render_external import _job, check_against, plan_sha256, render_env

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=None, help="only the first N rows")
    parser.add_argument("--check", action="store_true",
                        help="compare plans (and, on the recorded platform, image hashes) with the committed manifest")
    parser.add_argument("--write-manifest", action="store_true", help="rewrite external_val_manifest.jsonl")
    parser.add_argument("--workers", type=int, default=None)
    args = parser.parse_args(argv)
    rows = build_keys()
    ps = plans(rows)[:args.limit]
    rows = rows[:args.limit]
    args.out.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        hashes = list(pool.map(_job, [(r, p, str(args.out)) for r, p in zip(rows, ps, strict=True)], chunksize=4))
    env = render_env()
    entries = [{**p, "plan_sha256": plan_sha256(p), "sha256": h, "render_env": env}
               for p, h in zip(ps, hashes, strict=True)]
    print(f"{len(entries)} images in {args.out}")
    if args.write_manifest:
        MANIFEST.write_text("".join(json.dumps(e, sort_keys=True) + "\n" for e in entries))
        print(f"wrote {MANIFEST}")
    if args.check:
        bad = check_against(entries, MANIFEST)
        if bad:
            raise SystemExit(f"differ: {bad[:20]}")
    digest = hashlib.sha256("".join(json.dumps(r, sort_keys=True) for r in rows).encode()).hexdigest()
    print(f"keys sha256 {digest}")


if __name__ == "__main__":
    main()
