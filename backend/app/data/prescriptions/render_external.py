"""Render the owner's 1000 external answer keys (portfolio-docs/rx-gpt/prompts.jsonl) as images in the 5 TEST fonts.

The keys say what each sheet holds and how it looks (variety: layout L0 to L5, capture, legibility, paper, ink,
n_meds). This draws them with our own renderers, every handwritten value in one of the held-out TEST fonts of
fonts/split.json (never used for training, calibration or thresholds), and writes <out>/<id>.png plus an <id>.json
sidecar (the key, with the drawing choices added under "variety") in the format app.ml.rx.external reads.

Mapping (recorded per row in external_fonts_manifest.jsonl):
    L0 our own form      -> render.py (our form, read by the fixed path when it can)
    L1 classic pad       -> layouts "pad"
    L2 table form        -> layouts "table"
    L3 tear-off pad      -> layouts "tearoff"
    L4 discharge sheet   -> layouts "discharge"
    L5 letterhead only   -> layouts "own2" (letterhead, banner and Rx printed) with every field label written by
                            hand in the row's font: no printed field labels
    capture: flat_scan -> flat, phone_straight -> photo, phone_tilted -> perspective,
             crumpled_or_folded -> crumpled, low_light_shadow_glare -> lowlight (layouts.capture)
    legibility: clear, average, messy, illegible_scrawl -> jitter 0.5, 1.0, 1.8, 3.0 (render.JITTER)
    paper and ink: PAPER_RGB and layouts.INKS

Our form has one Rx line, so L0 sheets draw the first medication only; the other layouts draw the extra lines
(as "1 tab", the generator's wording). The reader scores the first line only. Fonts are assigned so each TEST font
gets 200 rows (seeded shuffle); each row's drawing seed is SEED + its index.

Usage (from backend/):
    python -m app.data.prescriptions.render_external --prompts <prompts.jsonl> --out <folder>
    python -m app.data.prescriptions.render_external --prompts <prompts.jsonl> --out <folder> --check
        # --check: fail unless every image's SHA-256 matches the committed manifest
    python -m app.ml.rx.external --dir <folder>          # validate the keys and images
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

SEED = 20261130
MANIFEST = Path(__file__).with_name("external_fonts_manifest.jsonl")
LAYOUT_MAP = {"L0": "own", "L1": "pad", "L2": "table", "L3": "tearoff", "L4": "discharge", "L5": "own2"}
CAPTURE_MAP = {"flat_scan": "flat", "phone_straight": "photo", "phone_tilted": "perspective",
               "crumpled_or_folded": "crumpled", "low_light_shadow_glare": "lowlight"}
PAPER_RGB = {"white": (252, 252, 250), "off-white": (250, 248, 240), "pale pink": (250, 228, 232),
             "pale blue": (234, 241, 250), "pale yellow": (252, 246, 210), "pale green": (236, 246, 236)}


def assign_fonts(n: int, seed: int = SEED, split: str = "test") -> list[str]:
    """n fonts of fonts/split.json's `split` ("test" for the external set, "train" for its validation twin), each
    used equally often, in a seeded shuffle."""
    from app.data.prescriptions.layouts import font_split

    pool = font_split()[split]
    fonts = [pool[i % len(pool)] for i in range(n)]
    random.Random(f"external-fonts-{seed}").shuffle(fonts)
    return fonts


def plan(rows: list[dict], seed: int = SEED, split: str = "test") -> list[dict]:
    """One drawing plan per key: seed, font, mapped layout, jitter, capture kind, paper, ink, rotation."""
    from app.data.prescriptions.render import JITTER

    out = []
    for i, (rec, font) in enumerate(zip(rows, assign_fonts(len(rows), seed, split), strict=True)):
        v = rec["variety"]
        rng = random.Random(f"external-plan-{seed + i}")
        out.append({"id": rec["id"], "seed": seed + i, "font": font, "layout": v["layout"],
                    "drawn_as": LAYOUT_MAP[v["layout"]], "hand_labels": v["layout"] == "L5",
                    "jitter": JITTER[v["legibility"]], "capture": v["capture"],
                    "capture_kind": CAPTURE_MAP[v["capture"]], "paper": v["paper"], "ink": v["ink"],
                    "rotation_deg": round(rng.uniform(-2.5, 2.5), 2) if rng.random() < 0.5 else 0.0,
                    "tint": [rng.randint(-4, 3) for _ in range(3)], "stamp": rng.random() < 0.3,
                    "patient_id": f"SYN-PT-{rng.randint(10000, 99999)}"})
    return out


def _label(rec: dict, p: dict) -> dict:
    """The renderer's label for one key and its plan (layouts.py format, or render.py's for our form)."""
    from app.data.prescriptions.layouts import INKS, format_date
    from app.data.prescriptions.spec import PRESCRIBERS

    key = rec["answer_key"]
    m0 = key["medications"][0]
    written = {"drug_name": m0["drug_name"], "strength": m0["strength"], "dose": m0["dose"] or "1 tablet",
               "route": "oral", "frequency": m0["frequency"], "quantity": m0["quantity"], "refills": m0["refills"],
               "prescriber": key["prescriber"], "date": key["date_written"]}
    fields = {**written, "strength": m0["strength"], "dose": m0["dose"]}   # None: left blank / scribbled out
    ids = dict(PRESCRIBERS)
    color, stroke, alpha = INKS[p["ink"]]
    paper = [max(0, min(255, c + d)) for c, d in zip(PAPER_RGB[p["paper"]], p["tint"], strict=True)]
    base = {"id": rec["id"], "seed": p["seed"], "fields": fields, "true_values": written, "patient": key["patient"],
            "patient_id": p["patient_id"], "allergies": key["allergies"],
            "prescriber_id": ids.get(key["prescriber"], "SYN-PR-0000"), "synthetic": True}
    if p["drawn_as"] == "own":
        base["render"] = {"style": "handwritten", "rotation_deg": p["rotation_deg"], "blur_radius": 0.0, "noise": 0.0,
                          "low_contrast": False, "stamp": p["stamp"], "crossed_out": False, "font": p["font"],
                          "jitter": p["jitter"], "ink": list(color), "stroke": stroke, "alpha": alpha, "paper": paper,
                          "date_text": format_date(key["date_written"], key["date_format"])}
    else:
        extra = [{"drug_name": m["drug_name"], "strength": m["strength"] or "", "dose": m["dose"] or "1 tablet",
                  "frequency": m["frequency"]} for m in key["medications"][1:]]
        base["layout"] = {"layout": p["drawn_as"], "date_format": key["date_format"], "hand": "font",
                          "font": p["font"], "jitter": p["jitter"], "ink": p["ink"], "pen": list(color),
                          "paper": PAPER_RGB[p["paper"]], "tint": p["tint"], "extra_drugs": extra,
                          "capture": p["capture_kind"], "rotation_deg": p["rotation_deg"],
                          "hand_labels": p["hand_labels"]}
    return base


def render_row(rec: dict, p: dict):
    """The RGB image for one key."""
    from app.data.prescriptions.layouts import capture, render_layout
    from app.data.prescriptions.render import render

    label = _label(rec, p)
    if p["drawn_as"] == "own":
        return capture(render(label), label, p["capture_kind"])
    img, _ = render_layout(label)
    return capture(img, label, p["capture_kind"])


PLAN_EXCLUDE = ("sha256", "plan_sha256", "render_env")


def plan_sha256(p: dict) -> str:
    """sha256 of a row's drawing plan (seed, font, layout, capture, ink, jitter, paper, rotation, ...): the same on
    every machine, unlike the PNG bytes."""
    return hashlib.sha256(json.dumps({k: v for k, v in p.items() if k not in PLAN_EXCLUDE},
                                     sort_keys=True).encode()).hexdigest()


def _job(args) -> str:
    rec, p, out = args
    path = Path(out) / f"{rec['id']}.png"
    render_row(rec, p).save(path, format="PNG")
    sidecar = {k: rec[k] for k in ("id", "answer_key", "reference_date", "synthetic")}
    sidecar["image_file"] = path.name
    sidecar["variety"] = {**rec["variety"], "font": p["font"], "drawn_as": p["drawn_as"], "jitter": p["jitter"],
                          "capture_kind": p["capture_kind"], "seed": p["seed"], "plan_sha256": plan_sha256(p)}
    (Path(out) / f"{rec['id']}.json").write_text(json.dumps(sidecar, indent=1, sort_keys=True))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def render_env() -> dict:
    """What the PNG bytes depend on besides the plan: OS and machine, Pillow and FreeType versions, and the layout
    engine (handwriting fonts always use Pillow's BASIC engine, render._ttf). Resampling and blur round differently
    across machines and wheel builds, so image bytes reproduce only where all of these match; plans reproduce
    everywhere."""
    import platform

    import PIL
    from PIL import features

    return {"pillow": PIL.__version__, "freetype": features.version("freetype2"), "layout_engine": "basic",
            "raqm_installed": bool(features.check("raqm")), "system": platform.system().lower(),
            "machine": platform.machine()}


BYTES_ENV_KEYS = ("system", "machine", "pillow", "freetype", "layout_engine")


def same_render_env(recorded: dict | None) -> bool:
    """Whether image bytes recorded under `recorded` can be compared on this machine."""
    here = render_env()
    return bool(recorded) and all(recorded.get(k) == here[k] for k in BYTES_ENV_KEYS)


def check_against(entries: list[dict], manifest: Path) -> list[str]:
    """Ids whose plan hash differs from the committed manifest and, when this machine matches the manifest's
    render environment, whose PNG SHA-256 differs: plans are compared everywhere, image bytes on the same platform
    only (the reason is printed)."""
    committed = {e["id"]: e for e in map(json.loads, manifest.read_text().splitlines())}
    bad = [e["id"] for e in entries if e["id"] not in committed or committed[e["id"]]["plan_sha256"] != e["plan_sha256"]]
    recorded = next(iter(committed.values())).get("render_env")
    if same_render_env(recorded):
        bad += [e["id"] for e in entries if e["id"] not in bad and committed[e["id"]]["sha256"] != e["sha256"]]
        how = "plans and image bytes"
    else:
        how = f"plans only; image bytes not compared: recorded on {recorded}, this machine is {render_env()}"
    print(f"check: {len(entries) - len(bad)} of {len(entries)} match {manifest.name} ({how})")
    return bad


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--prompts", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=None, help="only the first N rows")
    parser.add_argument("--check", action="store_true",
                        help="compare plans (and, on the recorded platform, image hashes) with the committed manifest")
    parser.add_argument("--write-manifest", action="store_true", help="rewrite external_fonts_manifest.jsonl")
    parser.add_argument("--workers", type=int, default=None)
    args = parser.parse_args(argv)
    raw = args.prompts.expanduser().read_bytes()
    rows = [json.loads(line) for line in raw.decode().splitlines() if line.strip()]
    plans = plan(rows)[:args.limit]
    rows = rows[:args.limit]
    args.out.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        hashes = list(pool.map(_job, [(r, p, str(args.out)) for r, p in zip(rows, plans, strict=True)], chunksize=4))
    env = render_env()
    entries = [{**p, "plan_sha256": plan_sha256(p), "sha256": h, "render_env": env}
               for p, h in zip(plans, hashes, strict=True)]
    print(f"{len(entries)} images in {args.out} (prompts.jsonl sha256 {hashlib.sha256(raw).hexdigest()})")
    if args.write_manifest:
        MANIFEST.write_text("".join(json.dumps(e, sort_keys=True) + "\n" for e in entries))
        print(f"wrote {MANIFEST}")
    if args.check:
        bad = check_against(entries, MANIFEST)
        if bad:
            raise SystemExit(f"differ: {bad[:20]}")


if __name__ == "__main__":
    main()
