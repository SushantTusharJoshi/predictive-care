"""Write the synthetic prescription set: PNG images, one label JSON per image, and manifest.jsonl.

Usage (from backend/, needs Pillow: pip install pillow):
    python -m app.data.prescriptions.generate                      # 60 images into ../data/prescriptions
    python -m app.data.prescriptions.generate --samples 15         # the committed set: 15 picked images
    python -m app.data.prescriptions.generate --labels-only        # labels and manifest, no Pillow needed

Same seed and count give the same labels, and with the same Pillow version the same image bytes.
"""
import argparse
import json
from pathlib import Path

from app.data.prescriptions.spec import DEFAULT_COUNT, DEFAULT_SEED, build_labels

DEFAULT_OUT = Path(__file__).resolve().parents[4] / "data" / "prescriptions"


def label_json(label: dict) -> str:
    return json.dumps(label, indent=2, sort_keys=True) + "\n"


SAMPLE_QUOTA = {"valid": 8, "needs_clarification": 3, "unsafe_dose": 2, "expired": 2}


def _features(label: dict) -> set[str]:
    r = label["render"]
    on = {k for k in ("rotation_deg", "blur_radius", "noise", "low_contrast", "stamp", "crossed_out") if r[k]}
    return on | {r["style"], f"problem:{label['problem']}"}


def pick_samples(labels: list[dict], n: int) -> list[dict]:
    """A deterministic subset with every class, every problem type and every render variation, when n allows."""
    if n >= len(labels):
        return list(labels)
    quota = {c: round(q * n / 15) for c, q in SAMPLE_QUOTA.items()}
    picked: list[dict] = []
    covered: set[str] = set()
    for _ in range(n):
        pool = [lab for lab in labels if lab not in picked and quota.get(lab["class_label"], 0) > 0] or \
               [lab for lab in labels if lab not in picked]
        # most uncovered features first; ties go to the earliest id, so the pick is stable
        best = max(pool, key=lambda lab: len(_features(lab) - covered))
        picked.append(best)
        covered |= _features(best)
        quota[best["class_label"]] = quota.get(best["class_label"], 0) - 1
    return sorted(picked, key=lambda lab: lab["id"])


def write_set(out: Path, seed: int = DEFAULT_SEED, count: int = DEFAULT_COUNT, samples: int | None = None,
              labels_only: bool = False) -> list[dict]:
    labels = build_labels(seed=seed, count=count)
    rendered = [] if labels_only else pick_samples(labels, samples or len(labels))
    (out / "labels").mkdir(parents=True, exist_ok=True)
    if rendered:
        from app.data.prescriptions.render import render

        (out / "images").mkdir(parents=True, exist_ok=True)
        for label in rendered:
            render(label).save(out / label["image"], format="PNG", optimize=True)
    # With images, the manifest lists only the images written here, so every manifest row has its image
    keep = {lab["id"] for lab in (labels if labels_only else rendered)}
    with open(out / "manifest.jsonl", "w") as fh:
        for label in labels:
            if label["id"] in keep:
                (out / "labels" / f"{label['id']}.json").write_text(label_json(label))
                fh.write(json.dumps(label, sort_keys=True) + "\n")
    return [lab for lab in labels if lab["id"] in keep]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--count", type=int, default=DEFAULT_COUNT)
    parser.add_argument("--samples", type=int, default=None, help="render only N picked images (all classes and variations)")
    parser.add_argument("--labels-only", action="store_true")
    args = parser.parse_args(argv)
    written = write_set(args.out, args.seed, args.count, args.samples, args.labels_only)
    print(f"wrote {len(written)} labels to {args.out}")


if __name__ == "__main__":
    main()
