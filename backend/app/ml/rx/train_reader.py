"""Train the sliding-window reader (reader.py) on generated forms, with character centres traced from the renderer.

Training images come from the train split of the deterministic 3000-image set (dataset.py), rendered in memory.
The renderer is replayed with its own random stream and a tracing copy of its glyph writer, so every value
character's centre is known exactly (traced_render; a test checks the traced image equals render()). Windows
centred on a character are labelled with it, windows between characters with "none", and an MLP
(scikit-learn, one hidden layer) is fitted on them. The weights are saved as reader_model.npz (float16, no pickle).

Usage (from backend/, needs Pillow, numpy and scikit-learn; CPU only, a few minutes on a laptop):
    python -m app.ml.rx.train_reader                       # 2100 train images -> app/ml/rx/reader_model.npz
    python -m app.ml.rx.train_reader --images 300 --out /tmp/reader.npz
"""
from __future__ import annotations

import argparse
import contextlib
import math
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from app.data.prescriptions.spec import DEFAULT_SEED
from app.ml.rx import dataset
from app.ml.rx.reader import MODEL_PATH, NONE, ROWS, SCRIBBLE, SPACE, STRIP_H, WIN, GlyphNet, Row

# Rows read only for training: more handwriting-style glyphs (names, IDs), never used for a decision
EXTRA_ROWS = (Row("patient", 196, 28, 200), Row("patient_id", 241, 28, 200))
TRAIN_ROWS = ROWS + EXTRA_ROWS
NEG_MIN_DIST = 2.0      # strip pixels: a window this far from every centre is "none"
EXTRA_OFFSET = 100_000  # extra training chunks are seeded from seed + EXTRA_OFFSET
OLD_DATE_OFFSET = 600_000  # chunks for the old-date (expired) forms are seeded from seed + OLD_DATE_OFFSET
NEG_PER_ROW = 24        # random "none" windows per row, besides the midpoints between characters
LAYOUT_MODEL_PATH = Path(__file__).with_name("reader_layout.npz")


# ---------------------------------------------------------------- traced rendering

@contextlib.contextmanager
def _tracing(calls: list):
    """Swap render._write and render._scribble for copies that record what they draw, then restore them."""
    from PIL import Image, ImageDraw

    from app.data.prescriptions import render as R

    def hand(draw, img, xy, text, size, rng, glyphs):
        # same random draws, in the same order, as render._hand
        x, y = xy
        slant = rng.uniform(-6, 2)
        for ch in text:
            s = max(10, int(size * rng.uniform(0.88, 1.12)))
            font = R._font(s)
            if ch == " ":
                adv = int(font.getlength(" ") * rng.uniform(0.9, 1.4))
                glyphs.append((x + adv / 2, ch))
                x += adv
                continue
            w = int(font.getlength(ch)) + 8
            tile = Image.new("L", (w + 8, s + 16), 0)
            ImageDraw.Draw(tile).text((4, 4), ch, font=font, fill=255, stroke_width=rng.choice([0, 1]),
                                      stroke_fill=255)
            tile = tile.rotate(slant + rng.uniform(-7, 7), resample=Image.BICUBIC, expand=True)
            img.paste(R.INK_HAND, (x, y + rng.randint(-3, 3) + (size - s)), tile)
            box = tile.getbbox()
            glyphs.append((x + ((box[0] + box[2]) / 2 if box else tile.width / 2), ch))
            x += int(font.getlength(ch) * rng.uniform(0.86, 1.0))
        return x

    def write(draw, img, xy, text, size, style, rng, fill=R.INK_PRINT):
        glyphs: list = []
        if style == "handwritten":
            end = hand(draw, img, xy, text, size, rng, glyphs)
        else:
            draw.text(xy, text, font=R._font(size), fill=fill)
            glyphs = printed_glyphs(xy[0], text, size)
            end = xy[0] + int(R._font(size).getlength(text))
        calls.append({"kind": "text", "x": xy[0], "y": xy[1], "end": end, "glyphs": glyphs, "size": size})
        return end

    def scribble(draw, x, y, width, height, rng, color):
        calls.append({"kind": "scribble", "x": x, "y": y, "end": x + width,
                      "glyphs": [(x + width * (k + 0.5) / 4, SCRIBBLE) for k in range(4)]})
        return original_scribble(draw, x, y, width, height, rng, color)

    original_write, original_scribble = R._write, R._scribble
    R._write, R._scribble = write, scribble
    try:
        yield
    finally:
        R._write, R._scribble = original_write, original_scribble


def printed_glyphs(x: float, text: str, size: int) -> list[tuple[float, str]]:
    from app.data.prescriptions import render as R

    font = R._font(size)
    return [(x + font.getlength(text[:i]) + font.getlength(ch) / 2, ch) for i, ch in enumerate(text)]


def traced_render(label: dict):
    """render(label) plus, per row name, the characters written on it as (x centre before degrading, char)."""
    from app.data.prescriptions import render as R

    calls: list = []
    with _tracing(calls):
        image = R.render(label)
    by_y = {r.y: r.name for r in TRAIN_ROWS}
    items: dict[str, list] = {r.name: [] for r in TRAIN_ROWS}
    for call in calls:
        name = by_y.get(call["y"]) or by_y.get(call["y"] - 2)   # the dose scribble sits 2 px below the sig row
        if name:
            items[name].append(call)
    # printed text the renderer draws directly: the prescriber line and the blank-strength placeholder
    header = f"{label['fields']['prescriber']}   Synthetic prescriber ID {label['prescriber_id']}"
    items["header"].append({"x": 60, "end": 60 + R._font(20).getlength(header), "glyphs": printed_glyphs(60, header, 20)})
    drug = items["drug"]
    if label["fields"]["strength"] is None and label["render"]["style"] == "printed" and drug:
        x = drug[0]["end"] + 16
        text = "Strength: ________"
        drug.append({"x": x, "end": x + R._font(26).getlength(text), "glyphs": printed_glyphs(x, text, 26)})
    rows = {}
    for name, row_calls in items.items():
        row_calls.sort(key=lambda c: c["x"])
        glyphs: list = []
        for prev, call in zip([None] + row_calls[:-1], row_calls, strict=True):
            if prev is not None and call["x"] - prev["end"] > 4:
                glyphs.append(((prev["end"] + call["x"]) / 2, SPACE))
            glyphs += call["glyphs"]
        rows[name] = glyphs
    return image, rows


# ---------------------------------------------------------------- training windows

def _rotate_x(x: float, y: float, deg: float, cx: float = 600.0, cy: float = 450.0) -> float:
    """x after PIL's Image.rotate(deg) about (cx, cy) (counter-clockwise on screen, y pointing down)."""
    a = math.radians(deg)
    return cx + (x - cx) * math.cos(a) + (y - cy) * math.sin(a)


def _blur(a, sigma: float):
    """Separable Gaussian blur of a strip (edges repeated)."""
    import numpy as np

    r = 3
    k = np.exp(-np.arange(-r, r + 1) ** 2 / (2 * sigma ** 2))
    k /= k.sum()
    p = np.pad(a, r, mode="edge")
    v = sum(k[j] * p[j:j + a.shape[0], :] for j in range(2 * r + 1))
    return sum(k[j] * v[:, j:j + a.shape[1]] for j in range(2 * r + 1))


def year_digit_windows(strip, centers, chars: list[str], year: str, rng, copies: int):
    """Degraded windows on the date row's last year digit, labelled with the digit written.

    They reproduce the shapes of the year misreads (docs/rx/reader.md, "Year misreads"): the digit before it pressed
    2 to 4 pixels into it, the window 1 or 2 columns off the centre, blur, low contrast and thinner strokes. Used
    only to train the year model (reader_year.npz), which is asked about that one column.
    """
    import numpy as np

    from app.ml.rx.reader import windows

    text = "".join(chars)
    i = text.rfind(year) + 3
    if i < 4 or i >= len(centers):
        return None, []
    c, prev, width = centers[i], centers[i - 1], strip.shape[1]
    feats = []
    for _ in range(copies):
        s = strip.copy()
        if rng.random() < 0.5:   # the previous digit overlapping this one
            lo, hi, d = max(int(prev - (c - prev) / 2), 0), min(int((prev + c) / 2), width), int(rng.integers(2, 5))
            end = min(hi + d, width)
            if end > lo + d:
                s[:, lo + d:end] = np.maximum(s[:, lo + d:end], strip[:, lo:end - d])
        if rng.random() < 0.4:
            s = _blur(s, rng.uniform(0.6, 1.4))
        if rng.random() < 0.3:   # thinner strokes
            s = np.minimum(s, np.roll(s, 1, axis=1))
        if rng.random() < 0.4:   # low contrast, with some noise
            s = np.clip(s * rng.uniform(0.35, 0.7) + rng.normal(0, 0.04, s.shape), 0, 1)
        col = int(round(c)) + int(rng.integers(-2, 3))
        feats.append(min(max(col, 0), width - 1))
        feats[-1] = (windows(s, [feats[-1]]) * 255).round().astype(np.uint8)
    return np.concatenate(feats), [chars[i]] * copies


def image_samples(label: dict, seed: int, year_aug: int = 0):
    """(features uint8, labels) for one image: windows on every character centre and on gaps between them, plus
    `year_aug` degraded windows on the year's last digit (year_digit_windows)."""
    import numpy as np

    from app.ml.rx.reader import normalized_ink, row_strip, windows

    image, traced = traced_render(label)
    ink, est = normalized_ink(image)
    net = label["render"]["rotation_deg"] - est
    rng = np.random.default_rng(seed)
    feats, labs = [], []
    for row in TRAIN_ROWS:
        glyphs = traced[row.name]
        if not glyphs:
            continue
        strip, scale = row_strip(ink, row)
        cy = row.y + row.size / 2
        centers = np.array([(_rotate_x(x, cy, net) - row.x0) * scale for x, _ in glyphs])
        chars = [c for _, c in glyphs]
        width = strip.shape[1]
        cols, ys = [], []
        for c, ch in zip(centers, chars, strict=True):
            col = int(round(c + rng.integers(-1, 2) * (ch != SPACE)))
            if 0 <= col < width:
                cols.append(col)
                ys.append(ch)
        # negatives: midpoints between neighbours plus random columns, all far enough from every centre
        mids = (centers[:-1] + centers[1:]) / 2
        cand = np.concatenate([mids, rng.uniform(0, width, NEG_PER_ROW)])
        for c in cand:
            if 0 <= c < width and np.abs(centers - c).min() >= NEG_MIN_DIST:
                cols.append(int(c))
                ys.append(NONE)
        feats.append((windows(strip, cols) * 255).round().astype(np.uint8))
        labs += ys
        if year_aug and row.name == "date" and label["fields"].get("date"):
            # its own random stream, so the windows above are the same with or without it
            x_aug, y_aug = year_digit_windows(strip, centers, chars, label["fields"]["date"][:4],
                                              np.random.default_rng((seed, 1)), year_aug)
            if y_aug:
                feats.append(x_aug)
                labs += y_aug
    return np.concatenate(feats), labs


def layout_samples(label: dict, seed: int):
    """(features uint8, labels) for one layouts-set image, cut the way layout.py reads a page.

    The sheet is drawn with its traces (layouts.render_layout) and captured (a "perspective" capture is trained as
    "photo": the page finder undoes the geometry at read time; "crumpled" and "lowlight" are trained as they are), the light is flattened (page.flatten_light) and the
    page is segmented into phrases (layout.phrase_boxes). Each phrase strip's windows are labelled with the traced
    characters inside the phrase box (spaces are traced by the renderer too).
    """
    import numpy as np

    from app.data.prescriptions.layouts import capture, render_layout, rotate_point
    from app.ml.rx import layout as L
    from app.ml.rx.page import flatten_light
    from app.ml.rx.reader import windows

    img, glyphs = render_layout(label)
    capture_kind = label["layout"]["capture"]
    kind = capture_kind if capture_kind in ("flat", "crumpled", "lowlight") else "photo"
    rgb, k = L.canonical(flatten_light(capture(img, label, kind)))
    ink, angle = L.ink_map(rgb)
    cx, cy = rgb.width / 2, rgb.height / 2
    pts = [(*rotate_point(x * k, y * k, -angle, cx, cy), ch) for x, y, ch in glyphs]
    rng = np.random.default_rng(seed)
    feats, labs = [], []
    for box in L.phrase_boxes(ink):
        x0, y0, x1, y1 = box
        seq = sorted((x, ch) for x, y, ch in pts if x0 - 3 <= x <= x1 + 3 and y0 - 3 <= y <= y1 + 3)
        while seq and seq[0][1] == SPACE:
            seq.pop(0)
        while seq and seq[-1][1] == SPACE:
            seq.pop()
        strip, x_origin, scale, row = L.phrase_strip(ink, box)
        width = strip.shape[1]
        centers = np.array([(x - x_origin) * scale for x, _ in seq])
        cols, ys = [], []
        for c, (_, ch) in zip(centers, seq, strict=True):
            col = int(round(c + rng.integers(-1, 2) * (ch != SPACE)))
            if 0 <= col < width:
                cols.append(col)
                ys.append(ch)
        mids = (centers[:-1] + centers[1:]) / 2 if len(centers) > 1 else np.zeros(0)
        cand = np.concatenate([mids, rng.uniform(0, width, NEG_PER_ROW)])
        for c in cand:
            if 0 <= c < width and (not len(centers) or np.abs(centers - c).min() >= NEG_MIN_DIST):
                cols.append(int(c))
                ys.append(NONE)
        if cols:
            feats.append((windows(strip, cols) * 255).round().astype(np.uint8))
            labs += ys
    return np.concatenate(feats), labs


def _layout_job(args):
    return layout_samples(*args)


def build_layout_samples(labels: list[dict], workers: int | None = None):
    import numpy as np

    with ProcessPoolExecutor(max_workers=workers) as pool:
        parts = list(pool.map(_layout_job, [(lab, i) for i, lab in enumerate(labels)], chunksize=4))
    return np.concatenate([p[0] for p in parts]), [y for p in parts for y in p[1]]


def _samples_job(args):
    label, seed, year_aug = args
    return image_samples(label, seed, year_aug)


def build_samples(labels: list[dict], workers: int | None = None, year_aug: int = 0):
    import numpy as np

    with ProcessPoolExecutor(max_workers=workers) as pool:
        parts = list(pool.map(_samples_job, [(lab, i, year_aug) for i, lab in enumerate(labels)], chunksize=4))
    return np.concatenate([p[0] for p in parts]), [y for p in parts for y in p[1]]


def train(x, y, hidden: tuple[int, ...] = (512,), epochs: int = 12, seed: int = 0,
          chunk: int = 65536) -> GlyphNet:
    """Adam on shuffled chunks of the uint8 windows (scaled per chunk, so the full set never becomes float)."""
    import numpy as np
    from sklearn.neural_network import MLPClassifier

    y = np.asarray(y, dtype=object)
    classes = np.array(sorted(set(y)), dtype=object)
    clf = MLPClassifier(hidden_layer_sizes=hidden, alpha=1e-4, batch_size=512, learning_rate_init=1e-3,
                        random_state=seed)
    rng = np.random.default_rng(seed)
    for _ in range(epochs):
        order = rng.permutation(len(y))
        for i in range(0, len(order), chunk):
            idx = np.sort(order[i:i + chunk])
            clf.partial_fit(x[idx].astype(np.float32) / 255.0, y[idx], classes=classes)
    return GlyphNet([w.astype(np.float32) for w in clf.coefs_], [b.astype(np.float32) for b in clf.intercepts_],
                    [str(c) for c in clf.classes_], {"hidden": list(hidden), "epochs": epochs,
                                                     "strip_h": STRIP_H, "win": WIN})


def training_labels(seed: int = DEFAULT_SEED, total: int = dataset.DEFAULT_TOTAL, extra: int = 0,
                    old_dates: int = 0) -> list[dict]:
    """The train split, plus `extra` images from generator chunks seeded past the split (seed + EXTRA_OFFSET + k),
    plus `old_dates` expired forms (dates 400 to 800 days old, so a year before the reference year) from chunks
    seeded at seed + OLD_DATE_OFFSET + k.

    The split uses chunk seeds seed .. seed + total / 30 - 1, so the extra chunks never repeat a validation or test
    image. The old-date forms exist because nine forms in ten carry a date from the last 60 days: the network sees
    "2026" far more often than "2025", and on validation a "5" pressed against the "2" before it reads as "6"
    (docs/rx/reader.md, "Year misreads").
    """
    from app.data.prescriptions.spec import build_labels

    labels = dataset.build_split_labels(seed, total)["train"]
    for k in range((extra + dataset.CHUNK - 1) // dataset.CHUNK):
        for lab in build_labels(seed=seed + EXTRA_OFFSET + k, count=dataset.CHUNK):
            labels.append({**lab, "uid": f"x{k:03d}_{lab['id']}", "split": "train-extra"})
    k, old = 0, []
    while len(old) < old_dates:
        old += [{**lab, "uid": f"o{k:03d}_{lab['id']}", "split": "train-old-dates"}
                for lab in build_labels(seed=seed + OLD_DATE_OFFSET + k, count=dataset.CHUNK)
                if lab["class_label"] == "expired"]
        k += 1
    return labels + old[:old_dates]


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--total", type=int, default=dataset.DEFAULT_TOTAL)
    parser.add_argument("--extra", type=int, default=2900, help="generated images beyond the train split")
    parser.add_argument("--old-dates", type=int, default=0, help="extra expired forms (a year before the reference)")
    parser.add_argument("--year-aug", type=int, default=0,
                        help="degraded windows per image on the year's last digit (for reader_year.npz only)")
    parser.add_argument("--layouts", action="store_true",
                        help="train the layout-free reader (reader_layout.npz) on the layouts set's train split")
    parser.add_argument("--layout-extra", type=int, default=0, help="--layouts: images from chunks past the split")
    parser.add_argument("--fonts", action="store_true",
                        help="--layouts: add the training-font set's train split (TRAIN fonts only)")
    parser.add_argument("--font-extra", type=int, default=0, help="--fonts: font images from chunks past the split")
    parser.add_argument("--images", type=int, default=None, help="use only the first N training images")
    parser.add_argument("--hidden", type=int, nargs="+", default=[512])   # the committed reader_model.npz
    parser.add_argument("--epochs", type=int, default=12)
    parser.add_argument("--workers", type=int, default=None)
    parser.add_argument("--out", type=Path, default=MODEL_PATH)
    args = parser.parse_args(argv)
    if args.layouts:
        return main_layouts(args)
    labels = training_labels(args.seed, args.total, args.extra, args.old_dates)[:args.images]
    t0 = time.time()
    x, y = build_samples(labels, args.workers, args.year_aug)
    print(f"{len(labels)} training images -> {len(y)} windows, {len(set(y))} classes ({time.time() - t0:.0f}s)",
          flush=True)
    model = train(x, y, tuple(args.hidden), args.epochs)
    model.meta.update({"train_images": len(labels), "windows": len(y), "seed": args.seed, "total": args.total,
                       "extra": args.extra, "old_dates": args.old_dates, "year_aug": args.year_aug})
    model.save(args.out)
    print(f"saved {args.out} ({args.out.stat().st_size / 1e6:.2f} MB) {model.meta} ({time.time() - t0:.0f}s)")


def layout_training_labels(seed: int = DEFAULT_SEED, total: int = dataset.DEFAULT_TOTAL, extra: int = 0,
                           fonts: bool = False, font_extra: int = 0) -> list[dict]:
    """The layouts set's train split, plus `extra` images from layout chunks past the whole split (never val or
    test); with fonts also the training-font set's train split and `font_extra` images from font chunks past it.
    The font set uses the TRAIN fonts of fonts/split.json only; the TEST fonts are never drawn here."""
    from app.data.prescriptions.layouts import build_font_labels, build_layout_labels, font_split

    labels = dataset.build_layout_split_labels(seed, total)["train"]
    first = max(3, total // dataset.CHUNK)
    for k in range((extra + dataset.CHUNK - 1) // dataset.CHUNK):
        for lab in build_layout_labels(seed=seed + dataset.LAYOUT_OFFSET + first + k, count=dataset.CHUNK):
            labels.append({**lab, "uid": f"Lx{k:03d}_{lab['id']}", "split": "train-extra"})
    if fonts:
        labels += dataset.build_font_split_labels(seed, total)["train"]
        for k in range((font_extra + dataset.CHUNK - 1) // dataset.CHUNK):
            for lab in build_font_labels(seed=seed + dataset.FONT_OFFSET + first + k, count=dataset.CHUNK):
                labels.append({**lab, "uid": f"Fx{k:03d}_{lab['id']}", "split": "train-extra"})
    held_out = set(font_split()["test"]) | set(font_split().get("val", []))
    if any(lab["layout"].get("font") in held_out for lab in labels):
        raise ValueError("a TEST or VAL font is in the training labels")
    return labels


def main_layouts(args) -> None:
    out = args.out if args.out != MODEL_PATH else LAYOUT_MODEL_PATH
    labels = layout_training_labels(args.seed, args.total, args.layout_extra, args.fonts, args.font_extra)[:args.images]
    t0 = time.time()
    x, y = build_layout_samples(labels, args.workers)
    print(f"{len(labels)} layout training images -> {len(y)} windows, {len(set(y))} classes "
          f"({time.time() - t0:.0f}s)", flush=True)
    model = train(x, y, tuple(args.hidden), args.epochs)
    model.meta.update({"train_images": len(labels), "windows": len(y), "seed": args.seed, "total": args.total,
                       "layouts": True, "layout_extra": args.layout_extra, "fonts": args.fonts,
                       "font_extra": args.font_extra})
    model.save(out)
    print(f"saved {out} ({out.stat().st_size / 1e6:.2f} MB) {model.meta} ({time.time() - t0:.0f}s)")


if __name__ == "__main__":
    main()
