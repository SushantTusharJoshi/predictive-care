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
