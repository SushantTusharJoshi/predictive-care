"""Prescription image classification, stage B1: OCR field extraction, deterministic rules and an eval harness.

Synthetic data only (app/data/prescriptions). Public interface:

    extract_fields(image) -> dict                      app.ml.rx.extract   (Pillow, pytesseract, tesseract)
    parse_fields(ocr_text: str) -> dict                app.ml.rx.extract   (pure Python)
    classify_rules(fields, reference_date) -> (label, reasons)   app.ml.rx.rules (pure Python)
    evaluate(labels, predicted_fields, classify=..., predictions=None) -> report    app.ml.rx.evaluate
    run_rules_eval(out, seed, total, split) -> report  app.ml.rx.evaluate
    build_split_labels(seed, total) / write_split(out, ...)       app.ml.rx.dataset

Stage B2 (docs/rx/reader.md, docs/rx/eval-trained.md):

    read_image(image) -> Reading                       app.ml.rx.reader        trained sliding-window reader
    LocalRxClassifier / NovaRxClassifier / ChainRxClassifier   app.ml.rx.classifier   (RxClassifier protocol)
    python -m app.ml.rx.train_reader                   rebuilds reader_model.npz
    python -m app.ml.rx.evaluate_trained               scores it on the B1 test split

Photos and other layouts (docs/rx/layouts.md):

    find_page / dewarp / flatten_light                 app.ml.rx.page          paper in a photo, straightened
    read_layout_free(image) -> Reading                 app.ml.rx.layout        rows found by their printed labels
    read_routed(image) -> Reading                      app.ml.rx.classifier    fixed rows, else layout-free (two networks)
    python -m app.ml.rx.train_reader --layouts         rebuilds reader_layout.npz (reader_layout_base.npz is main's)
    python -m app.ml.rx.evaluate_layouts               scores it on the layouts test split (--fit-floors: refits)
    python -m app.ml.rx.external --dir <folder>        held-out external set (evaluation only)
    python -m app.data.prescriptions.external_val      its validation twin in TRAIN fonts (for fitting)

extract_fields is imported lazily so the rules work without Pillow or Tesseract installed.
"""
from app.ml.rx.rules import CLASSES, classify_rules

__all__ = ["CLASSES", "classify_rules", "extract_fields", "parse_fields"]


def extract_fields(image) -> dict:
    """See app.ml.rx.extract.extract_fields."""
    from app.ml.rx.extract import extract_fields as _extract

    return _extract(image)


def parse_fields(text: str) -> dict:
    """See app.ml.rx.extract.parse_fields."""
    from app.ml.rx.extract import parse_fields as _parse

    return _parse(text)
