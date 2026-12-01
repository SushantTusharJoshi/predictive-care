"""Photos and other layouts (app/ml/rx/page.py, layout.py, app/data/prescriptions/layouts.py, external.py).

Page finding and straightening, light flattening, label matching, the layouts generator, routing between the
fixed-layout and layout-free readers, and the external set's key checks. Needs Pillow and numpy; runs in test-rx.
"""
import json

import numpy as np
import pytest

pytest.importorskip("PIL")

from PIL import Image, ImageDraw  # noqa: E402

from app.data.prescriptions import layouts as LY  # noqa: E402
from app.ml.rx import dataset  # noqa: E402
from app.ml.rx import layout as L  # noqa: E402
from app.ml.rx import page as P  # noqa: E402


@pytest.fixture(scope="module")
def layout_labels():
    return dataset.build_layout_split_labels(total=300)


def _first(labels, **want):
    return next(lab for lab in labels if all(lab["layout"][k] == v for k, v in want.items()))


# ---------- page.py

def test_a_photo_of_a_sheet_on_a_table_is_found_and_straightened(layout_labels):
    lab = _first(layout_labels["test"], capture="perspective")
    img = LY.render_capture(lab)
    page = P.find_page(img)
    assert page is not None and 0.4 < page.area < 0.9 and page.background_border > 0.9
    flat = P.dewarp(img, page)
    assert flat.width == P.CANONICAL_WIDTH
    sheet_w, sheet_h = LY.SIZE.get(lab["layout"]["layout"], (1200, 900))
    assert abs(flat.height / flat.width - sheet_h / sheet_w) < 0.08   # the sheet's shape comes back


def test_a_scan_or_a_generated_form_has_no_page_to_find():
    from app.data.prescriptions.render import render

    lab = dataset.build_split_labels()["test"][0]
    assert P.find_page(render(lab)) is None
    assert P.find_page(Image.new("RGB", (800, 600), "white")) is None


def test_a_shaded_sheet_filling_the_frame_is_not_taken_for_a_page():
    yy, xx = np.mgrid[0:600, 0:800]
    shade = (250 - 120 * (xx / 800) * (yy / 600)).astype(np.uint8)    # one corner much darker
    img = Image.fromarray(np.stack([shade] * 3, axis=2), "RGB")
    ImageDraw.Draw(img).text((100, 100), "Date: 10/28/2028", fill=(20, 40, 140))
    assert P.find_page(img) is None


def test_flatten_light_evens_out_a_shadow_and_keeps_the_ink():
    yy, xx = np.mgrid[0:600, 0:800]
    paper = 250 - 110 * (xx / 800)                                     # light falls off to the right
    arr = np.stack([paper] * 3, axis=2)
    arr[290:300, 100:700] = 30                                         # a dark pen line across the shadow
    flat = np.asarray(P.flatten_light(Image.fromarray(arr.astype(np.uint8), "RGB")), dtype=float)[..., 0]
    assert flat[100, 50:750].std() < 6                                 # paper is even again
    assert flat[295, 120:680].max() < 120                              # the line is still ink


# ---------- layout.py

@pytest.mark.parametrize("text,field", [("Date:", "date"), ("Pt.:", "patient"), ("DOB:", "dob"), ("All:", "allergies"),
                                        ("Rx", "drug"), ("Sig:", "sig"), ("Disp:", "disp"), ("Qty:", "disp"),
                                        ("Ref:", "refills"), ("Refills:", "refills"), ("Allergles:", "allergies"),
                                        ("Date of birth", "dob"), ("Directions", "sig"), ("Medication", "drug")])
def test_printed_labels_are_matched(text, field):
    assert L.match_label(text)[0] == field


@pytest.mark.parametrize("text", ["Take 2 tablets", "10/28/2028", "Dt:", "Metformin", "Rk", ""])
def test_values_are_not_taken_for_labels(text):
    assert L.match_label(text) is None


def test_components_find_separate_blobs():
    b = np.zeros((40, 60), dtype=bool)
    b[5:10, 5:20] = True
    b[10:15, 19:22] = True       # touches the first one
    b[20:30, 40:50] = True
    assert sorted(L.components(b)) == [[5, 5, 22, 15], [40, 20, 50, 30]]


def test_values_belong_to_the_label_on_their_left_or_the_header_above():
    def ph(box, text):
        return L.Phrase(box, text, 0.9, [(i, ch, 0.9) for i, ch in enumerate(text)])

    phrases = [ph((50, 200, 80, 216), "Pt.:"), ph((120, 196, 300, 222), "Lisa Green"),
               ph((740, 206, 790, 222), "Date:"), ph((810, 202, 950, 230), "10/19/2026"),
               ph((50, 245, 90, 261), "DOB:"), ph((120, 241, 230, 267), "4/7/64"),
               ph((900, 300, 950, 316), "Qty"), ph((905, 340, 960, 366), "180")]
    values = L.find_values(phrases)
    assert L.value_text(values["patient"]) == "Lisa Green"
    assert L.value_text(values["date"]) == "10/19/2026"       # not the DOB row just below, nor the patient's
    assert L.value_text(values["dob"]) == "4/7/64"
    assert L.value_text(values["disp"]) == "180"              # a column header: the value is below it


def test_clean_drug_drops_numbering_and_the_word_tablet_and_never_guesses_a_scrawl():
    assert L.clean_drug("1) Metformin 500 mg tablet") == "Metformin 500 mg"
    assert L.clean_drug("~~~ 100mg tabet") == "100mg"


# ---------- the layouts generator

def test_layout_chunks_keep_the_class_plan(layout_labels):
    for k in range(10):
        chunk = [lab for split in layout_labels.values() for lab in split if lab["chunk"] == k]
        counts = {c: sum(lab["class_label"] == c for lab in chunk) for c in ("valid", "needs_clarification",
                                                                               "unsafe_dose", "expired")}
        assert counts == {"valid": 16, "needs_clarification": 8, "unsafe_dose": 3, "expired": 3}
        assert {lab["problem"] for lab in chunk} >= {"future_date", "illegible_drug"}


def test_no_layout_image_is_in_two_splits(layout_labels):
    chunks = {s: {lab["chunk"] for lab in labs} for s, labs in layout_labels.items()}
    assert not (chunks["train"] & chunks["val"]) and not (chunks["train"] & chunks["test"]) \
        and not (chunks["val"] & chunks["test"])
    own = {lab["seed"] for labs in dataset.build_split_labels(total=300).values() for lab in labs}
    assert not own & {lab["seed"] for labs in layout_labels.values() for lab in labs}


def test_every_layout_draws_and_traces_its_text(layout_labels):
    labs = layout_labels["train"]
    for name in LY.LAYOUTS:
        lab = _first(labs, layout=name)
        img, glyphs = LY.render_layout(lab)
        assert img.size == LY.SIZE.get(name, (1200, 900))
        text = "".join(ch for _, _, ch in glyphs)
        assert lab["patient"].split()[0] in text.replace(" ", " ")
        assert all(0 <= x <= img.width and 0 <= y <= img.height for x, y, _ in glyphs)


def test_render_layout_is_deterministic(layout_labels):
    lab = layout_labels["val"][3]
    a, b = LY.render_capture(lab), LY.render_capture(lab)
    assert np.array_equal(np.asarray(a), np.asarray(b))


@pytest.mark.parametrize("fmt,text", [("MM/DD/YYYY", "03/05/2027"), ("M/D/YY", "3/5/27"),
                                      ("DD-Mon-YYYY", "05-Mar-2027")])
def test_date_formats(fmt, text):
    assert LY.format_date("2027-03-05", fmt) == text


def test_pen_thinning_leaves_one_pixel_strokes():
    b = np.zeros((20, 30), dtype=bool)
    b[8:13, 2:28] = True                       # a bar 5 pixels thick
    t = LY.thin(b)
    assert t.sum() > 15 and t[:, 10].sum() == 1


# ---------- routing

def test_our_own_form_stays_on_the_fixed_path():
    from app.data.prescriptions.render import render
    from app.ml.rx.classifier import read_routed

    lab = next(lab for lab in dataset.build_split_labels()["test"] if lab["render"]["style"] == "printed")
    reading = read_routed(render(lab))
    assert reading.path == "fixed" and not reading.page_found
    assert reading.fields["date"] == lab["fields"]["date"]


@pytest.mark.skipif(not L.MODEL_PATH.exists(), reason="reader_layout.npz not trained")
def test_other_layouts_are_read_by_their_labels():
    from app.ml.rx.classifier import LocalRxClassifier

    clf = LocalRxClassifier()
    picked = [lab for lab in dataset.build_layout_split_labels()["test"]
              if lab["layout"]["hand"] == "printed" and lab["layout"]["capture"] == "flat"][:6]
    right = 0
    for lab in picked:
        result = clf.classify(LY.render_capture(lab))
        assert result.path == "layout" and set(result.field_status) >= {"drug_name", "date", "refills"}
        reading = clf.read(LY.render_capture(lab))
        assert reading.layout_model in ("base", "fonts") and reading.second_fields is not None
        right += result.fields["date"] == lab["fields"]["date"] and \
            result.fields["drug_name"] == lab["fields"]["drug_name"]
    assert right >= 5, right


# ---------- external.py

def _key(**changes):
    rec = {"id": "gpt_0001", "image_file": "gpt_0001.png", "reference_date": "2026-11-30", "synthetic": True,
           "answer_key": {"class_label": "valid", "problem": None, "date_written": "2026-11-02",
                          "allergies": "NKDA", "prescriber": "Dr. Avery Placeholder, MD", "patient": "Sam Mockley",
                          "medications": [{"drug_name": "metformin", "strength": "500 mg", "dose": "1 tablet",
                                           "route": "oral", "frequency": "twice_daily", "days": 30, "quantity": 60,
                                           "refills": 1}]},
           "variety": {"layout": "L1", "capture": "phone_tilted", "legibility": "clear", "n_meds": 1}}
    rec["answer_key"].update(changes)
    return rec


def test_external_keys_are_validated():
    from app.ml.rx.external import validate

    assert validate(_key()) == []
    assert "class_label expired does not match problem None" in validate(_key(class_label="expired"))
    assert any("rules give expired" in e for e in validate(_key(class_label="valid", problem=None,
                                                                 date_written="2024-01-01")))
    assert validate(_key(problem="future_date", class_label="needs_clarification", date_written="2027-05-01")) == []
    assert "medications missing" in validate(_key(medications=[]))
    assert "synthetic is not true" in validate({**_key(), "synthetic": False})


def test_external_ingest_writes_a_held_out_manifest(tmp_path):
    from app.ml.rx.external import ingest

    src = tmp_path / "in"
    src.mkdir()
    Image.new("RGB", (1200, 900), "white").save(src / "gpt_0001.png")
    Image.new("RGB", (1200, 900), "white").save(src / "gpt_0003.png")          # no key
    bad = _key(class_label="expired")
    bad["id"], bad["image_file"] = "gpt_0002", "gpt_0002.png"
    Image.new("RGB", (1200, 900), "white").save(src / "gpt_0002.png")
    (src / "prompts.jsonl").write_text(json.dumps(_key()) + "\n" + json.dumps(bad) + "\n")
    result = ingest(src, tmp_path / "out")
    assert result["valid"] == 1 and list(result["invalid"]) == ["gpt_0002"]
    assert result["image_without_key"] == ["gpt_0003"]
    rows = [json.loads(x) for x in (tmp_path / "out" / "external" / "manifest.jsonl").read_text().splitlines()]
    assert rows[0]["split"] == "external" and rows[0]["fields"]["drug_name"] == "metformin"
    assert rows[0]["reference_date"] == "2026-11-30"
