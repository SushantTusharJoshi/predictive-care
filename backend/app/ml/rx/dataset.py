"""A train / validation / test split of synthetic prescription images, deterministic by seed (not committed).

The set is built from chunks of the PR #43 generator (app/data/prescriptions): chunk k is build_labels(seed + k,
CHUNK) and keeps that generator's classes, problem types and render variations (printed or handwriting-style,
rotation, blur, noise, low contrast, stamp, crossed-out quantity). Each chunk of 30 holds 16 valid,
8 needs_clarification, 3 unsafe_dose and 3 expired images, so every split gets every class. Whole chunks go to one
split (70 / 15 / 15), so no image appears in two splits.

Usage (from backend/, needs Pillow and numpy):
    python -m app.ml.rx.dataset                          # 3000 images into $TMPDIR/predictive-care-rx
    python -m app.ml.rx.dataset --total 300 --out /tmp/rx-small
    python -m app.ml.rx.dataset --splits test            # render only the test split
"""
import argparse
import json
import os
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from app.data.prescriptions.spec import DEFAULT_SEED, build_labels

CHUNK = 30
DEFAULT_TOTAL = 3000
SPLITS = ("train", "val", "test")
FRACTIONS = {"train": 0.70, "val": 0.15, "test": 0.15}
DEFAULT_OUT = Path(tempfile.gettempdir()) / "predictive-care-rx"


def split_of_chunk(k: int, n_chunks: int) -> str:
    """Chunks 0..69% go to train, the next 15% to val, the rest to test."""
    train_end = round(n_chunks * FRACTIONS["train"])
    val_end = train_end + round(n_chunks * FRACTIONS["val"])
    return "train" if k < train_end else "val" if k < val_end else "test"


def build_split_labels(seed: int = DEFAULT_SEED, total: int = DEFAULT_TOTAL) -> dict[str, list[dict]]:
    """Labels per split, fully determined by seed and total (rounded down to whole chunks of 30)."""
    n_chunks = max(3, total // CHUNK)
    out: dict[str, list[dict]] = {s: [] for s in SPLITS}
    for k in range(n_chunks):
        split = split_of_chunk(k, n_chunks)
        for lab in build_labels(seed=seed + k, count=CHUNK):
            # keep the generator's id (rx_NNN): the renderer seeds its noise from it and the chunk seed
            uid = f"c{k:03d}_{lab['id']}"
            out[split].append({**lab, "uid": uid, "chunk": k, "split": split, "image": f"{split}/{uid}.png"})
    return out


def _render_one(args: tuple[dict, str]) -> str:
    from app.data.prescriptions.render import render

    label, path = args
    if not os.path.exists(path):
        render(label).save(path, format="PNG", compress_level=1)
    return path


def write_split(out: Path = DEFAULT_OUT, seed: int = DEFAULT_SEED, total: int = DEFAULT_TOTAL,
                splits: tuple[str, ...] = SPLITS, workers: int | None = None) -> dict[str, list[dict]]:
    """Render the images of the chosen splits and write <split>/manifest.jsonl; existing PNGs are reused."""
    labels = build_split_labels(seed, total)
    jobs = []
    for split in splits:
        (out / split).mkdir(parents=True, exist_ok=True)
        with open(out / split / "manifest.jsonl", "w") as fh:
            for lab in labels[split]:
                fh.write(json.dumps(lab, sort_keys=True) + "\n")
        jobs += [(lab, str(out / lab["image"])) for lab in labels[split]]
    if jobs:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            list(pool.map(_render_one, jobs, chunksize=8))
    return {s: labels[s] for s in splits}


# ---------------------------------------------------------------- the other layouts (app/data/prescriptions/layouts.py)

LAYOUT_OFFSET = 300_000   # layout chunk k is build_layout_labels(seed + LAYOUT_OFFSET + k): never an own-form chunk
DEFAULT_LAYOUT_OUT = Path(tempfile.gettempdir()) / "predictive-care-rx-layouts"


def build_layout_split_labels(seed: int = DEFAULT_SEED, total: int = DEFAULT_TOTAL) -> dict[str, list[dict]]:
    """The same 70 / 15 / 15 chunk split for the layouts set; every chunk keeps the 16 / 8 / 3 / 3 class plan."""
    from app.data.prescriptions.layouts import build_layout_labels

    n_chunks = max(3, total // CHUNK)
    out: dict[str, list[dict]] = {s: [] for s in SPLITS}
    for k in range(n_chunks):
        split = split_of_chunk(k, n_chunks)
        for lab in build_layout_labels(seed=seed + LAYOUT_OFFSET + k, count=CHUNK):
            uid = f"L{k:03d}_{lab['id']}"
            out[split].append({**lab, "uid": uid, "chunk": k, "split": split, "image": f"{split}/{uid}.png"})
    return out


FONT_OFFSET = 900_000     # font chunk k is build_font_labels(seed + FONT_OFFSET + k): never a layouts or own-form chunk


def build_font_split_labels(seed: int = DEFAULT_SEED, total: int = DEFAULT_TOTAL) -> dict[str, list[dict]]:
    """The same 70 / 15 / 15 chunk split for the training-font set (layouts.build_font_labels: TRAIN fonts only)."""
    from app.data.prescriptions.layouts import build_font_labels

    n_chunks = max(3, total // CHUNK)
    out: dict[str, list[dict]] = {s: [] for s in SPLITS}
    for k in range(n_chunks):
        split = split_of_chunk(k, n_chunks)
        for lab in build_font_labels(seed=seed + FONT_OFFSET + k, count=CHUNK):
            uid = f"F{k:03d}_{lab['id']}"
            out[split].append({**lab, "uid": uid, "chunk": k, "split": split, "image": f"{split}/{uid}.png"})
    return out


def _render_layout_one(args: tuple[dict, str]) -> str:
    from app.data.prescriptions.layouts import render_capture

    label, path = args
    if not os.path.exists(path):
        render_capture(label).save(path, format="PNG", compress_level=1)
    return path


def write_layout_split(out: Path = DEFAULT_LAYOUT_OUT, seed: int = DEFAULT_SEED, total: int = DEFAULT_TOTAL,
                       splits: tuple[str, ...] = ("val", "test"), workers: int | None = None,
                       fonts: bool = False) -> dict[str, list[dict]]:
    """Render the layouts set's splits (with their photo captures) and write <split>/manifest.jsonl; with fonts,
    each split also holds the training-font set's split (build_font_split_labels)."""
    labels = build_layout_split_labels(seed, total)
    if fonts:
        extra = build_font_split_labels(seed, total)
        labels = {s: labels[s] + extra[s] for s in labels}
    jobs = []
    for split in splits:
        (out / split).mkdir(parents=True, exist_ok=True)
        with open(out / split / "manifest.jsonl", "w") as fh:
            for lab in labels[split]:
                fh.write(json.dumps(lab, sort_keys=True) + "\n")
        jobs += [(lab, str(out / lab["image"])) for lab in labels[split]]
    if jobs:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            list(pool.map(_render_layout_one, jobs, chunksize=8))
    return {s: labels[s] for s in splits}


def read_manifest(out: Path, split: str) -> list[dict]:
    return [json.loads(line) for line in (out / split / "manifest.jsonl").read_text().splitlines()]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--total", type=int, default=DEFAULT_TOTAL)
    parser.add_argument("--splits", nargs="+", choices=SPLITS, default=list(SPLITS))
    parser.add_argument("--workers", type=int, default=None)
    args = parser.parse_args(argv)
    written = write_split(args.out, args.seed, args.total, tuple(args.splits), args.workers)
    for split, labs in written.items():
        counts: dict[str, int] = {}
        for lab in labs:
            counts[lab["class_label"]] = counts.get(lab["class_label"], 0) + 1
        print(f"{split}: {len(labs)} images in {args.out / split}  {dict(sorted(counts.items()))}")


if __name__ == "__main__":
    main()
