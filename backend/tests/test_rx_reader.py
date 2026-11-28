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
# accuracy 0.900 (54/60), macro F1 0.935, handwriting-style accuracy 0.806 (25/31). Each floor is the measured
# value less a margin of 3 images, so a few borderline images flipping on another CPU or BLAS do not fail CI
# while a real regression does: 51/60 = 0.85, 22/31 = 0.709 (floor 0.70), macro F1 less 0.05.
GATE_IMAGES = 60
GATE = {"accuracy": 0.85, "macro_f1": 0.88, "handwritten_accuracy": 0.70}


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
