"""Trained reader (app/ml/rx/reader.py, train_reader.py): traced rendering, decoding, date cleanup, the committed
weights, and an accuracy gate on a fixed subset of the held-out test split.

Needs Pillow, numpy (and scikit-learn for the small training run); no Tesseract. Runs in the test-rx CI job.
"""
import numpy as np
import pytest

pytest.importorskip("PIL")

from app.data.prescriptions.render import render  # noqa: E402
from app.ml.rx import dataset  # noqa: E402
from app.ml.rx import reader as R  # noqa: E402
from app.ml.rx.classifier import LocalRxClassifier, decide  # noqa: E402
from app.ml.rx.train_reader import image_samples, traced_render  # noqa: E402

# CI accuracy gate: the first GATE_IMAGES images of the 450-image test split (seed 20261128, 3000-image set).
# Measured on exactly these images with the committed weights and calibration (docs/rx/eval-trained.md, "CI gate"):
# accuracy 0.983 (59/60), macro F1 0.988, handwriting-style accuracy 0.968 (30/31), with the constrained re-reads
# (before them: 0.900, 0.935, 0.806). Each floor is the measured value less a margin of 3 images, so a few
# borderline images flipping on another CPU or BLAS do not fail CI while a real regression does: 56/60 = 0.933
# (floor 0.93), 27/31 = 0.871 (floor 0.87), macro F1 less 0.05 (0.938, floor 0.93).
GATE_IMAGES = 60
GATE = {"accuracy": 0.93, "macro_f1": 0.93, "handwritten_accuracy": 0.87}


@pytest.fixture(scope="module")
def labels():
    return dataset.build_split_labels()


def test_traced_render_draws_exactly_what_render_draws(labels):
    picked = {lab["render"]["style"]: lab for lab in labels["train"][:20]}
    assert set(picked) == {"printed", "handwritten"}
    for lab in picked.values():
        image, rows = traced_render(lab)
        assert np.array_equal(np.asarray(image), np.asarray(render(lab)))
        assert "".join(ch for _, ch in rows["refills"]) == str(lab["fields"]["refills"])
        drug = "".join(ch for _, ch in rows["drug"])
        assert drug.startswith(lab["fields"]["drug_name"].capitalize())


def test_traced_rows_mark_the_illegible_dose_as_scribble(labels):
    lab = next(lab for lab in labels["train"] if lab["problem"] == "illegible_dose")
    _, rows = traced_render(lab)
    sig = "".join(ch for _, ch in rows["sig"])
    assert sig.startswith("Take " + R.SCRIBBLE)


def test_training_windows_have_the_reader_shape(labels):
    x, y = image_samples(labels["train"][0], seed=0)
    assert x.dtype == np.uint8 and x.shape == (len(y), R.STRIP_H * R.WIN)
    assert R.NONE in y and "T" in y


def test_decode_reads_peaks_and_spaces():
    classes = [R.NONE, R.SPACE, "1", "a"]
    probs = np.zeros((30, 4))
    probs[:, 0] = 1.0
    for col, k in ((3, 2), (10, 1), (17, 3)):
        probs[col] = 0.0
        probs[col, k] = 0.9
        probs[col, 0] = 0.1
    text, conf, peaks = R.decode(probs, classes, 0, np.full(4, 5.0))
    assert text == "1 a" and conf == pytest.approx(0.9)
    assert [c for c, _, _ in peaks] == [3, 10, 17]


@pytest.mark.parametrize("raw, iso", [
    ("10/0 1/2026", "2026-10-01"), ("2026 -10 --25", "2026-10-25"), ("09i06/2026", "2026-09-06"),
    ("Oc t 28 2024", "2024-10-28"), ("Sep 27 2026", "2026-09-27"), ("202609-16", "2026-09-16"),
])
def test_clean_date_snaps_to_the_form_layouts(raw, iso):
    assert R.clean_date(raw) == iso


@pytest.mark.parametrize("raw", ["2026-10-ts", "Oo 07,2026", "13/45/2026", "", "J0n 13 ,2025"])
def test_clean_date_leaves_what_it_cannot_read(raw):
    assert R.clean_date(raw) == raw


def test_committed_weights_are_small_and_load_without_pickle():
    assert R.MODEL_PATH.stat().st_size < 20 * 1024 * 1024
    model = R.GlyphNet.load()
    assert R.NONE in model.classes and R.SPACE in model.classes and R.SCRIBBLE in model.classes
    probs = model.predict_proba(np.zeros((3, R.STRIP_H * R.WIN), dtype=np.float32))
    assert probs.shape == (3, len(model.classes)) and np.allclose(probs.sum(axis=1), 1.0)


def test_glyphnet_round_trip(tmp_path):
    rng = np.random.default_rng(0)
    net = R.GlyphNet([rng.normal(size=(4, 3)).astype(np.float32), rng.normal(size=(3, 2)).astype(np.float32)],
                     [np.zeros(3, np.float32), np.zeros(2, np.float32)], [R.NONE, "a"], {"hidden": [3]})
    net.save(tmp_path / "m.npz")
    back = R.GlyphNet.load(tmp_path / "m.npz")
    x = rng.normal(size=(5, 4))
    assert back.classes == net.classes and back.meta == {"hidden": [3]}
    assert np.allclose(back.predict_proba(x), net.predict_proba(x), atol=2e-2)   # weights stored as float16


def test_reads_a_printed_form_exactly(labels):
    lab = next(lab for lab in labels["test"] if lab["render"]["style"] == "printed" and not lab["render"]["blur_radius"])
    reading = R.read_image(render(lab))
    for field in ("drug_name", "strength", "dose", "frequency", "date"):
        assert reading.fields[field] == lab["fields"][field], (field, reading.rows)


def test_local_classifier_takes_png_bytes(labels):
    import io

    lab = labels["test"][0]
    buf = io.BytesIO()
    render(lab).save(buf, format="PNG")
    result = LocalRxClassifier().classify(buf.getvalue())
    assert result.label in ("valid", "needs_clarification", "unsafe_dose", "expired")
    assert 0.0 <= result.confidence <= 1.0 and result.provider == "local"
    assert set(result.field_confidence) >= {"date", "dose", "drug_name"}


def test_accuracy_gate_on_a_fixed_test_subset(labels):
    """The CI gate: final decisions (reader + rules + abstain) on the first GATE_IMAGES test images."""
    from app.ml.rx import evaluate as ev

    subset = labels["test"][:GATE_IMAGES]
    clf = LocalRxClassifier()
    preds, fields = {}, {}
    for lab in subset:
        reading = R.read_image(render(lab), clf.model)
        label, reasons, *_ = decide(reading.fields, reading.confidence, clf.calibration)
        preds[lab["uid"]], fields[lab["uid"]] = (label, reasons), reading.fields
    report = ev.evaluate(subset, fields, predictions=preds)
    hand = report["slices"]["style"]["handwritten"]
    measured = {"accuracy": report["accuracy"], "macro_f1": report["macro_f1"], "handwritten_accuracy": hand["accuracy"]}
    print("gate subset:", measured)
    for key, floor in GATE.items():
        assert measured[key] >= floor, (key, measured)


def test_an_unfamiliar_image_reads_with_low_confidence_and_abstains():
    from PIL import Image

    rng = np.random.default_rng(3)
    noise = Image.fromarray(rng.integers(0, 255, size=(300, 400, 3), dtype=np.uint8), "RGB")
    result = LocalRxClassifier().classify(noise)
    assert result.abstained and result.label == "needs_clarification"
    assert result.reasons[0] == "low confidence"


def test_a_blank_image_does_not_crash_and_abstains():
    from PIL import Image

    result = LocalRxClassifier().classify(Image.new("RGB", (800, 600), "white"))
    assert result.abstained and result.confidence == 0.0


# ---------- constrained re-reads (strength, dose) and the allergy and sig snaps

def _probs(width: int, classes: list[str], marks: list[tuple[int, str, float]]):
    """Column probabilities: paper everywhere, each mark a 3-column plateau of P(char) = p (rest is none)."""
    probs = np.zeros((width, len(classes)))
    probs[:, classes.index(R.NONE)] = 1.0
    for col, ch, p in marks:
        for c in (col - 1, col, col + 1):
            probs[c] = 0.0
            probs[c, classes.index(ch)] = p
            probs[c, classes.index(R.NONE)] = 1.0 - p
    return probs


DIGIT_CLASSES = [R.NONE, R.SPACE] + list("0123456789")
DIGIT_ADV = np.array([0.0, 6.0] + [10.0] * 10)


def test_reread_picks_the_catalogue_strength_the_probabilities_support():
    # "300" with the last zero too weak to be a peak: the free read says 30, the re-read sees the third digit
    probs = _probs(60, DIGIT_CLASSES, [(15, "3", 0.95), (25, "0", 0.9), (35, "0", 0.45)])
    scored = R.reread(probs, DIGIT_CLASSES, DIGIT_ADV, 8, 45, ["100", "300", "30"])
    assert scored[0][1] == "300" and scored[0][2] == pytest.approx(0.45)


def test_reread_does_not_invent_a_digit_where_the_network_sees_paper():
    probs = _probs(60, DIGIT_CLASSES, [(15, "3", 0.95), (25, "0", 0.9)])
    assert R.reread(probs, DIGIT_CLASSES, DIGIT_ADV, 8, 45, ["300", "30"])[0][1] == "30"


def _drug_row(marks, width=120):
    classes = DIGIT_CLASSES + list("Gabpentimg")
    adv = np.concatenate([DIGIT_ADV, np.full(len(classes) - len(DIGIT_CLASSES), 10.0)])
    probs = _probs(width, classes, marks)
    peaks = [(c, ch, p) for c, ch, p in marks if p >= 0.5]
    return peaks, probs, classes, adv


def test_clean_strength_rereads_a_dropped_zero_against_the_catalogue():
    # gabapentin is made in 100 and 300 mg (the app's synthetic catalogue): "30 mg" is re-read as 300, the
    # catalogue prior outweighing a third digit this faint (on its own, reread would keep 30)
    word = [(5 + 10 * i, ch, 0.95) for i, ch in enumerate("Gabapentin")]
    marks = word + [(115 - 10, "3", 0.95), (125 - 10, "0", 0.9), (135 - 10, "0", 0.3), (150, "m", 0.95),
                    (160, "g", 0.95)]
    text, conf = R.clean_strength(*_drug_row(marks, 180), "gabapentin")
    assert text == "Gabapentin 300 mg" and conf == pytest.approx(0.3)


def test_clean_strength_keeps_a_strength_really_written_off_the_catalogue():
    word = [(5 + 10 * i, ch, 0.95) for i, ch in enumerate("Gabapentin")]
    marks = word + [(105, "4", 0.95), (115, "0", 0.95), (125, "0", 0.95), (140, "m", 0.95), (150, "g", 0.95)]
    assert R.clean_strength(*_drug_row(marks, 170), "gabapentin") == (None, None)


def test_clean_strength_joins_a_split_number_and_skips_an_unknown_drug():
    word = [(5 + 10 * i, ch, 0.95) for i, ch in enumerate("Gabapentin")]
    marks = word + [(105, "1", 0.95), (115, "0", 0.95), (131, "0", 0.95), (145, "m", 0.95), (155, "g", 0.95)]
    row = _drug_row(marks, 170)
    row[0].insert(12, (123, R.SPACE, 1.0))   # "10 0 mg"
    assert R.clean_strength(*row, "gabapentin")[0] == "Gabapentin 100 mg"
    assert R.clean_strength(*row, None) == (None, None)


def test_clean_dose_rereads_a_missing_count_but_never_a_scribble():
    classes = DIGIT_CLASSES + list("Takeblts") + [R.SCRIBBLE]
    adv = np.concatenate([DIGIT_ADV, np.full(len(classes) - len(DIGIT_CLASSES), 10.0)])
    take = [(5 + 10 * i, ch, 0.95) for i, ch in enumerate("Take")]
    tablets = [(70 + 10 * i, ch, 0.95) for i, ch in enumerate("tablets")]
    probs = _probs(150, classes, take + [(52, "2", 0.2)] + tablets)
    text, conf = R.clean_dose(take + [(52, R.SPACE, 1.0)] + tablets, probs, classes, adv)
    assert text == "Take 2 tablets" and conf == pytest.approx(0.2)
    scribble = take + [(52, R.SCRIBBLE, 0.9)] + tablets
    assert R.clean_dose(scribble, _probs(150, classes, scribble), classes, adv) == (None, None)


@pytest.mark.parametrize("raw, clean", [
    ("Taike 1 tablet PO oncedally", "Take 1 tablet PO once daily"),
    ("Take 7tablets PO BD", "Take 7 tablets PO BID"),
    ("Talk e 2 tablets by mouth once daily", "Take 2 tablets by mouth once daily"),
    ("Take 3 tablets PO twioe daily", "Take 3 tablets PO twice daily"),
    ("Take ~ ~ ~ orally two times a day", "Take ~ ~ ~ orally two times a day"),
])
def test_clean_sig_snaps_route_and_frequency_to_the_form_wordings(raw, clean):
    assert R.clean_sig(raw) == clean


@pytest.mark.parametrize("raw, clean", [
    ("AC inhibltors (angbedera)", "ACE inhibitors (angioedema)"),
    ("gabapentinolos raa h)", "gabapentinoids (rash)"),
    ("shelifish", "shellfish"),
    ("NKDA", "NKDA"),
    ("qwzx", "qwzx"),
])
def test_clean_allergies_snaps_to_the_known_notes(raw, clean):
    assert R.clean_allergies(raw) == clean


@pytest.mark.parametrize("raw, drug, term", [
    ("sulfa and gabapentinoid rash, also latex", "gabapentin", "gabapentinoid"),
    ("penicillin, statns", "atorvastatin", "statin"),   # snapped to "penicillin", the statin is still kept
])
def test_clean_allergies_never_drops_a_class_term_it_reads(raw, drug, term):
    from app.ml.rx.rules import allergy_conflict

    assert allergy_conflict(drug, R.clean_allergies(raw)) == term


def test_a_printed_off_catalogue_strength_is_read_as_written(labels):
    """400 mg omeprazole is not a catalogue tablet: the read must not be moved to 40 mg (that would hide a dose)."""
    lab = next(lab for lab in labels["test"] if lab["render"]["style"] == "printed" and not lab["render"]["blur_radius"]
               and lab["fields"]["strength"])
    fields, true = dict(lab["fields"]), dict(lab["true_values"])
    fields.update(drug_name="omeprazole", strength="400 mg")
    true.update(drug_name="omeprazole", strength="400 mg")
    reading = R.read_image(render({**lab, "fields": fields, "true_values": true}))
    assert reading.fields["drug_name"] == "omeprazole" and reading.fields["strength"] == "400 mg"
