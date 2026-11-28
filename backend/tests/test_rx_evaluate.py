"""Rx eval harness: metric math, perfect and imperfect predictions, slices and the markdown report."""
import pytest

from app.ml.rx import evaluate as ev
from app.ml.rx.dataset import build_split_labels
from app.ml.rx.extract import tesseract_available
from app.ml.rx.rules import CLASSES


def _truth(lab):
    return {**lab["fields"], "allergies": lab["allergies"]}


def test_prf_math():
    m = ev.prf(["a", "a", "b", "b"], ["a", "b", "b", "b"], classes=("a", "b"))
    assert m["a"] == {"precision": 1.0, "recall": 0.5, "f1": pytest.approx(2 / 3), "support": 2}
    assert m["b"]["precision"] == pytest.approx(2 / 3) and m["b"]["recall"] == 1.0


def test_perfect_extraction_scores_one_everywhere():
    labels = build_split_labels(total=300)["test"]
    report = ev.evaluate(labels, {lab["uid"]: _truth(lab) for lab in labels})
    assert report["n"] == len(labels) and report["accuracy"] == 1.0 and report["all_fields"] == 1.0
    assert set(report["fields"]) == set(ev.SCORED_FIELDS) and all(v == 1.0 for v in report["fields"].values())
    assert all(report["classes"][c]["f1"] == 1.0 for c in CLASSES)
    assert set(report["slices"]["style"]) == {"handwritten", "printed"}
    assert set(report["slices"]["blur"]) == {"blurred", "sharp"}
    assert set(report["slices"]["rotation"]) == {"level", "rotated"}
    md = ev.to_markdown({**report, "meta": {"seed": 1, "total": 300, "ocr": "none", "python": "3"}})
    for heading in ("## Classification (per class)", "## Extraction (exact match per field)", "## Robustness slices"):
        assert heading in md


def test_lost_strength_becomes_needs_clarification_and_lowers_scores():
    labels = build_split_labels(total=300)["test"]
    pred = {lab["uid"]: {**_truth(lab), "strength": None} for lab in labels}
    report = ev.evaluate(labels, pred)
    assert report["fields"]["strength"] < 1.0 and report["fields"]["dose"] == 1.0
    assert report["classes"]["needs_clarification"]["recall"] == 1.0
    assert report["classes"]["needs_clarification"]["precision"] < 1.0
    assert report["confusion"]["valid"]["needs_clarification"] == report["classes"]["valid"]["support"]


def test_external_predictions_override_the_rules():
    labels = build_split_labels(total=300)["test"]
    pred = {lab["uid"]: _truth(lab) for lab in labels}
    report = ev.evaluate(labels, pred, predictions={lab["uid"]: ("valid", ["model"]) for lab in labels})
    assert report["classes"]["valid"]["recall"] == 1.0 and report["classes"]["expired"]["recall"] == 0.0


@pytest.mark.skipif(not tesseract_available(), reason="tesseract is not installed")
def test_end_to_end_smoke(tmp_path):
    report = ev.run_rules_eval(tmp_path, seed=9, total=90, split="test", workers=2)
    assert report["n"] == 30 and 0.0 <= report["accuracy"] <= 1.0
    assert (tmp_path / "test" / "ocr_cache.json").exists()
    assert "Prescription images: rules-only baseline" in ev.to_markdown(report)
