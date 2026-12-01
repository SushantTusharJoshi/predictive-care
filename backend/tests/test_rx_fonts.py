"""Handwriting fonts (app/data/prescriptions/fonts, render.font_text, layouts.build_font_labels, render_external.py).

The font files and their licences are in the repo, the TEST fonts never reach training, the default drawing is
unchanged, and the external renderer turns an answer key into an image and sidecar that external.py accepts.
Needs Pillow and numpy; runs in test-rx.
"""
import json
import random

import numpy as np
import pytest

pytest.importorskip("PIL")

from app.data.prescriptions import layouts as LY  # noqa: E402
from app.data.prescriptions import render as R  # noqa: E402
from app.data.prescriptions import render_external as RE  # noqa: E402
from app.ml.rx import dataset  # noqa: E402


def test_the_fonts_their_licences_and_the_split_are_in_the_repo():
    split = LY.font_split()
    assert len(split["train"]) == 12 and len(split["test"]) == 5
    assert not set(split["train"]) & set(split["test"])
    for name in split["train"] + split["test"]:
        assert (R.FONT_DIR / name).stat().st_size > 10_000
    for name in ("OFL-sample.txt", "APACHE-LICENSE-2.0.txt", "SOURCE.txt", "README.md"):
        assert (R.FONT_DIR / name).exists()


def test_font_text_writes_every_glyph_and_traces_it():
    from PIL import Image

    img = Image.new("RGB", (900, 120), (255, 255, 255))
    hand = R.FontHand("Caveat-wght.ttf", 1.0)
    end, glyphs = R.font_text(img, (20, 30), "Metformin 500 mg", 32, random.Random(1), hand)
    assert "".join(ch for _, _, ch in glyphs) == "Metformin 500 mg"
    assert 200 < end < 880 and all(20 <= x <= end + 10 and 0 < y < 120 for x, y, _ in glyphs)
    assert np.asarray(img.convert("L")).min() < 120


def test_more_jitter_moves_the_glyphs_more():
    from PIL import Image

    def spread(j):
        ys = []
        for seed in range(5):
            _, g = R.font_text(Image.new("RGB", (900, 120)), (20, 30), "oooooooooo", 32, random.Random(seed),
                               R.FontHand("PatrickHand-Regular.ttf", j))
            ys += [y for _, y, _ in g]
        return max(ys) - min(ys)

    assert spread(3.0) > spread(0.5)


def test_without_a_font_the_own_form_draws_as_before():
    lab = dataset.build_split_labels(total=90)["test"][0]
    assert R.hand_of(lab["render"]) is None
    with_font = {**lab, "render": {**lab["render"], "font": "Caveat-wght.ttf"}}
    assert R.render(lab).tobytes() == R.render(lab).tobytes()
    assert R.render(with_font).tobytes() != R.render(lab).tobytes()


def test_font_labels_use_train_fonts_only_and_keep_the_class_plan():
    split = LY.font_split()
    for k in range(3):
        labels = LY.build_font_labels(seed=1000 + k)
        counts = {c: sum(lab["class_label"] == c for lab in labels) for c in
                  ("valid", "needs_clarification", "unsafe_dose", "expired")}
        assert counts == {"valid": 16, "needs_clarification": 8, "unsafe_dose": 3, "expired": 3}
        assert all(lab["layout"]["font"] in split["train"] for lab in labels)
    img, glyphs = LY.render_layout(labels[0])
    assert glyphs and img.size[0] >= 900


def test_training_labels_never_hold_a_test_font():
    from app.ml.rx.train_reader import layout_training_labels

    labels = layout_training_labels(total=90, fonts=True, font_extra=30)
    test = set(LY.font_split()["test"])
    fonts = {lab["layout"].get("font") for lab in labels}
    assert fonts - {None} and not fonts & test


@pytest.mark.parametrize("kind", ["crumpled", "lowlight"])
def test_the_new_captures_darken_the_sheet_without_moving_it(kind):
    lab = LY.build_font_labels(seed=7)[0]
    img, _ = LY.render_layout(lab)
    out = LY.capture(img, lab, kind)
    assert out.size == img.size
    assert np.asarray(out.convert("L")).mean() < np.asarray(img.convert("L")).mean()


def _key(layout="L1", problem=None, **med):
    m = {"drug_name": "metformin", "strength": "500 mg", "dose": "1 tablet", "route": "oral",
         "frequency": "twice_daily", "days": 30, "quantity": 60, "refills": 1, **med}
    return {"id": "gpt_0001", "image_file": "gpt_0001.png", "reference_date": "2026-11-30", "synthetic": True,
            "answer_key": {"class_label": "valid" if problem is None else "needs_clarification", "problem": problem,
                           "date_written": "2026-11-02", "date_format": "M/D/YY", "allergies": "NKDA",
                           "prescriber": "Dr. Avery Placeholder, MD", "patient": "Sam Mockley", "dob": "1990-01-01",
                           "medications": [m]},
            "variety": {"layout": layout, "capture": "phone_tilted", "legibility": "messy", "paper": "pale pink",
                        "ink": "pencil", "n_meds": 1}}


def test_external_fonts_are_balanced_and_held_out():
    fonts = RE.assign_fonts(1000)
    test = LY.font_split()["test"]
    assert sorted(set(fonts)) == sorted(test) and all(fonts.count(f) == 200 for f in test)


@pytest.mark.parametrize("layout", sorted(RE.LAYOUT_MAP))
def test_an_external_key_renders_into_a_sidecar_external_accepts(tmp_path, layout):
    from app.ml.rx.external import ingest

    rec = _key(layout)
    p = RE.plan([rec])[0]
    assert p["drawn_as"] == RE.LAYOUT_MAP[layout] and p["font"] in LY.font_split()["test"]
    RE._job((rec, p, str(tmp_path)))
    side = json.loads((tmp_path / "gpt_0001.json").read_text())
    assert side["variety"]["font"] == p["font"] and side["answer_key"] == rec["answer_key"]
    result = ingest(tmp_path, tmp_path / "out")
    assert result["valid"] == 1, result


def test_the_committed_external_manifest_covers_every_row_once():
    rows = [json.loads(line) for line in RE.MANIFEST.read_text().splitlines()]
    assert len(rows) == 1000 and len({r["id"] for r in rows}) == 1000
    assert {r["font"] for r in rows} == set(LY.font_split()["test"])
    assert all(len(r["sha256"]) == 64 and r["drawn_as"] == RE.LAYOUT_MAP[r["layout"]] for r in rows)


def test_the_external_validation_twin_has_new_keys_in_train_fonts_only():
    from collections import Counter

    from app.data.prescriptions import external_val as XV

    keys = XV.build_keys()
    assert len(keys) == 1000 and len({k["id"] for k in keys}) == 1000 and keys == XV.build_keys()
    assert all(k["reference_date"] == "2026-11-30" and k["synthetic"] for k in keys)
    classes = Counter(k["answer_key"]["class_label"] for k in keys)
    assert set(classes) == {"valid", "needs_clarification", "unsafe_dose", "expired"} and classes["valid"] > 300
    plans = XV.plans(keys[:60])
    train = set(LY.font_split()["train"])
    assert {p["font"] for p in plans} <= train and not {p["font"] for p in plans} & set(LY.font_split()["test"])
    # drawing seeds clear of the own-form, layouts, font and external sets
    owner = RE.plan([{**k, "id": f"gpt_{i:04d}"} for i, k in enumerate(keys[:3], 1)])
    assert all(p["seed"] >= XV.RENDER_SEED for p in plans) and all(p["seed"] < XV.RENDER_SEED for p in owner)


def test_the_committed_validation_twin_manifest_covers_every_row_once():
    from app.data.prescriptions import external_val as XV

    rows = [json.loads(line) for line in XV.MANIFEST.read_text().splitlines()]
    assert len(rows) == 1000 and len({r["id"] for r in rows}) == 1000
    assert {r["font"] for r in rows} == set(LY.font_split()["train"])
    assert all(len(r["sha256"]) == 64 and r["drawn_as"] == RE.LAYOUT_MAP[r["layout"]] for r in rows)


def test_a_validation_twin_key_renders_into_a_sidecar_external_accepts(tmp_path):
    from app.data.prescriptions import external_val as XV
    from app.ml.rx.external import ingest

    rec = XV.build_keys(count=1)[0]
    RE._job((rec, XV.plans([rec])[0], str(tmp_path)))
    assert ingest(tmp_path, tmp_path / "out")["valid"] == 1
