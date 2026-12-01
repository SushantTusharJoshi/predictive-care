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
    assert len(split["train"]) == 9 and len(split["val"]) == 3 and len(split["test"]) == 5
    assert len(set(split["train"]) | set(split["val"]) | set(split["test"])) == 17
    for name in split["train"] + split["val"] + split["test"]:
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


# sha256 of the raw pixels main (9520649) drew for the first own-form and layouts test images, and where: pixel bytes
# reproduce only on the same platform (resampling and blur round differently elsewhere)
MAIN_ENV = {"system": "darwin", "machine": "arm64", "pillow": "13.0.0", "freetype": "2.14.3", "layout_engine": "basic"}
MAIN_OWN = {
    "c085_rx_001": "4121c4e2c15eab7d31cfc00d2dd29c3302d1a3847cffe22fd68e063fd1b34e00",
    "c085_rx_002": "4caefa04bec4666d6ff213cdc7085489ed461c612d167a7e8cc8f4b0a7e9942d",
    "c085_rx_003": "cb5fddb22a6229f0491a56447aed08ccc5d02b5491af183bf5cd6c55934ac618",
    "c085_rx_004": "e28c9d5b22a48b47bda2f33265b2f69d4dd0968c88f1d4c1fad6b28c21ef2b45"
}
MAIN_LAYOUTS = {
    "L085_rx_001": "4c1164458025655e8ef229077504d3d6f57bdab81194d6d958598e86c77504c6",
    "L085_rx_002": "ded59f35412e90e1655232c290a9d6cb9fd3afb1b04bc1377699ca4193e1509a",
    "L085_rx_003": "346027953a0e4dd3650b50f10a7152c5a2cbd9a93215f445d7fc1494db41b95c",
    "L085_rx_004": "2bbe9616e3a7d66e4313cc92c7d1dce2b29199ec5009cb3375f6bd0bdb640f13"
}


def test_without_a_font_the_own_form_and_the_layouts_draw_as_on_main():
    import hashlib

    from app.data.prescriptions.layouts import render_layout

    own = dataset.build_split_labels()["test"][:4]
    assert all(R.hand_of(lab["render"]) is None for lab in own)
    with_font = {**own[0], "render": {**own[0]["render"], "font": "Caveat-wght.ttf"}}
    assert R.render(with_font).tobytes() != R.render(own[0]).tobytes()
    if not RE.same_render_env(MAIN_ENV):
        pytest.skip(f"main's pixel hashes were made on {MAIN_ENV}; this machine is {RE.render_env()}")
    assert {lab["uid"]: hashlib.sha256(R.render(lab).tobytes()).hexdigest() for lab in own} == MAIN_OWN
    lay = dataset.build_layout_split_labels()["test"][:4]
    assert {lab["uid"]: hashlib.sha256(render_layout(lab)[0].tobytes()).hexdigest() for lab in lay} == MAIN_LAYOUTS


def test_handwriting_fonts_use_the_basic_layout_engine():
    from PIL import ImageFont

    assert R._ttf("Caveat-wght.ttf", 30).layout_engine == ImageFont.Layout.BASIC


def test_every_validation_twin_plan_matches_its_committed_plan_hash():
    """Plans reproduce on every machine: all 1000 rows of external_val_manifest.jsonl."""
    from app.data.prescriptions import external_val as XV

    committed = {e["id"]: e for e in map(json.loads, XV.MANIFEST.read_text().splitlines())}
    plans = XV.plans(XV.build_keys())
    assert len(plans) == len(committed) == 1000
    assert all(RE.plan_sha256(p) == committed[p["id"]]["plan_sha256"] for p in plans)
    assert all(RE.plan_sha256(e) == e["plan_sha256"] for e in committed.values())


def test_a_sample_of_the_validation_twin_renders_to_its_committed_bytes(tmp_path):
    """Image bytes reproduce on the platform the manifest was rendered on: re-render a few rows."""
    from app.data.prescriptions import external_val as XV

    committed = {e["id"]: e for e in map(json.loads, XV.MANIFEST.read_text().splitlines())}
    recorded = next(iter(committed.values()))["render_env"]
    if not RE.same_render_env(recorded):
        pytest.skip(f"image bytes were recorded on {recorded}; this machine is {RE.render_env()}")
    keys = XV.build_keys()
    plans = XV.plans(keys)
    for i in range(0, 1000, 167):     # every layout and several fonts
        assert RE._job((keys[i], plans[i], str(tmp_path))) == committed[keys[i]["id"]]["sha256"], keys[i]["id"]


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


def test_training_labels_never_hold_a_test_or_val_font():
    from app.ml.rx.train_reader import layout_training_labels

    labels = layout_training_labels(total=90, fonts=True, font_extra=30)
    split = LY.font_split()
    fonts = {lab["layout"].get("font") for lab in labels}
    assert fonts - {None} and not fonts & (set(split["test"]) | set(split["val"]))
    assert len(split["train"]) == 9 and len(split["val"]) == 3 and len(split["test"]) == 5
    assert not set(split["train"]) & set(split["val"]) and not set(split["val"]) & set(split["test"])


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


def test_the_external_validation_twin_has_new_keys_in_val_fonts_only():
    from collections import Counter

    from app.data.prescriptions import external_val as XV

    keys = XV.build_keys()
    assert len(keys) == 1000 and len({k["id"] for k in keys}) == 1000 and keys == XV.build_keys()
    assert all(k["reference_date"] == "2026-11-30" and k["synthetic"] for k in keys)
    classes = Counter(k["answer_key"]["class_label"] for k in keys)
    assert set(classes) == {"valid", "needs_clarification", "unsafe_dose", "expired"} and classes["valid"] > 300
    plans = XV.plans(keys[:60])
    val = set(LY.font_split()["val"])
    assert {p["font"] for p in plans} <= val
    # drawing seeds clear of the own-form, layouts, font and external sets
    owner = RE.plan([{**k, "id": f"gpt_{i:04d}"} for i, k in enumerate(keys[:3], 1)])
    assert all(p["seed"] >= XV.RENDER_SEED for p in plans) and all(p["seed"] < XV.RENDER_SEED for p in owner)


def test_the_committed_validation_twin_manifest_covers_every_row_once():
    from app.data.prescriptions import external_val as XV

    rows = [json.loads(line) for line in XV.MANIFEST.read_text().splitlines()]
    assert len(rows) == 1000 and len({r["id"] for r in rows}) == 1000
    assert {r["font"] for r in rows} == set(LY.font_split()["val"])
    assert all(len(r["sha256"]) == 64 and r["drawn_as"] == RE.LAYOUT_MAP[r["layout"]] for r in rows)
    assert all(r["render_env"]["layout_engine"] == "basic" and r["render_env"]["pillow"] and r["render_env"]["system"]
               and r["render_env"]["machine"] for r in rows)


def test_a_fit_refuses_any_folder_but_the_validation_twin(tmp_path):
    from app.data.prescriptions import external_val as XV
    from app.ml.rx.evaluate_layouts import xval_labels

    for d in ("ext", "twin", "ok"):
        (tmp_path / d).mkdir()
    # an external-set key (gpt_ id, TEST font) in the folder: refused
    rec = _key("L1")
    RE._job((rec, RE.plan([rec])[0], str(tmp_path / "ext")))
    with pytest.raises(ValueError, match="refusing to fit"):
        xval_labels(tmp_path / "ext", tmp_path / "out1")
    # a twin row drawn from another plan (its plan hash differs from the manifest's): refused
    keys = XV.build_keys()
    twin, p = keys[0], XV.plans(keys)[0]
    RE._job((twin, {**p, "rotation_deg": p["rotation_deg"] + 1.0}, str(tmp_path / "twin")))
    with pytest.raises(ValueError, match="refusing to fit"):
        xval_labels(tmp_path / "twin", tmp_path / "out2")
    # the real row: accepted (id, font and plan hash checked everywhere; image bytes on the recorded platform)
    RE._job((twin, p, str(tmp_path / "ok")))
    assert [r["uid"] for r in xval_labels(tmp_path / "ok", tmp_path / "out3")] == ["xval_0001"]


def test_a_validation_twin_key_renders_into_a_sidecar_external_accepts(tmp_path):
    from app.data.prescriptions import external_val as XV
    from app.ml.rx.external import ingest

    rec = XV.build_keys(count=1)[0]
    RE._job((rec, XV.plans([rec])[0], str(tmp_path)))
    assert ingest(tmp_path, tmp_path / "out")["valid"] == 1
