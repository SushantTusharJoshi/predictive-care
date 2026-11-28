"""Rx extraction: text parsing (pure), preprocessing, and OCR on the 15 committed samples (needs tesseract).

The OCR tests skip when tesseract is missing, unless RX_REQUIRE_TESSERACT=1 (set in CI), where they must run.
"""
import json
import os

import pytest

from app.data.prescriptions.generate import DEFAULT_OUT as SAMPLES
from app.ml.rx.extract import parse_date, parse_fields, parse_frequency, tesseract_available

PRINTED = """SYNTHETIC - NOT A VALID PRESCRIPTION
Example Valley Synthetic Clinic
100 Sample Street, Testville Tel (555) 010-0199
Dr. Jordan Testcase, DO Synthetic prescriber ID SYN-PR-0102
Patient: Test Person
Patient ID: SYN-PT-12345
Allergies: statins (myopathy)
Date: 2026-10-05
Rx Atorvastatin 40 mg tablet
Sig: Take 2 tablets orally twice daily
Disp: 15O tablets 120 tablets
Refills: 4
Prescriber signature (synthetic)
Valid for 1 year from the date written. SYNTHETIC - NOT A VALID PRESCRIPTION. For model evaluation only.
"""


def test_parse_printed_text():
    assert parse_fields(PRINTED) == {
        "drug_name": "atorvastatin", "strength": "40 mg", "dose": "2 tablets", "route": "oral",
        "frequency": "twice_daily", "quantity": 120, "refills": 4, "prescriber": "Dr. Jordan Testcase, DO",
        "date": "2026-10-05", "allergies": "statins (myopathy)",
    }


def test_parse_noisy_text_with_missing_values():
    text = PRINTED.replace("Atorvastatin 40 mg tablet", "Atorvastatn Strength: ________ tablet") \
                  .replace("Take 2 tablets", "Take ~~ tablets").replace("Refills: 4", "Refills: O")
    f = parse_fields(text)
    assert f["drug_name"] == "atorvastatin"  # fuzzy match against the catalogue
    assert f["strength"] is None and f["dose"] is None and f["refills"] == 0


@pytest.mark.parametrize(("text", "iso"), [
    ("Date: 09/24/2026", "2026-09-24"), ("Date: Sep 24, 2026", "2026-09-24"), ("Date: 2026-09-24", "2026-09-24"),
    ("Date: 13/40/2026", None), ("no date", None),
])
def test_parse_date_formats(text, iso):
    assert parse_date(text) == iso


@pytest.mark.parametrize(("text", "code"), [
    ("PO BID", "twice_daily"), ("by mouth two times a day", "twice_daily"), ("orally twice daily", "twice_daily"),
    ("PO once a day", "once_daily"), ("by mouth daily", "once_daily"), ("orally once daily", "once_daily"),
])
def test_parse_frequency(text, code):
    assert parse_frequency(text) == code


def test_preprocess_deskews_and_binarises():
    pytest.importorskip("PIL")
    import numpy as np

    from app.ml.rx.extract import estimate_skew, preprocess

    rows = [json.loads(line) for line in (SAMPLES / "manifest.jsonl").read_text().splitlines()]
    rotated = [r for r in rows if abs(r["render"]["rotation_deg"]) > 1][:3]
    assert rotated
    from PIL import Image

    for r in rotated:
        red = np.asarray(Image.open(SAMPLES / r["image"]).convert("RGB").getchannel("R"))
        assert abs(estimate_skew(red) - r["render"]["rotation_deg"]) <= 0.25
    out = np.asarray(preprocess(SAMPLES / rotated[0]["image"]))
    assert set(np.unique(out)) <= {0, 255}


def _need_tesseract():
    if not tesseract_available():
        if os.environ.get("RX_REQUIRE_TESSERACT") == "1":
            pytest.fail("RX_REQUIRE_TESSERACT=1 but tesseract is not installed")
        pytest.skip("tesseract is not installed")


@pytest.fixture(scope="module")
def sample_extractions():
    _need_tesseract()
    from app.ml.rx import extract_fields

    rows = [json.loads(line) for line in (SAMPLES / "manifest.jsonl").read_text().splitlines()]
    return [(r, extract_fields(SAMPLES / r["image"])) for r in rows]


def test_extraction_on_committed_samples(sample_extractions):
    """Exact floors measured on CI (ubuntu-26.04, Tesseract 5.5.0); Tesseract output is deterministic there.

    Printed forms must read fully on drug, strength and date. Handwriting-style dates are Tesseract's weak spot
    (about 1 in 6 on the test split, see docs/rx/eval-rules-only.md), so they carry no floor here; the drug name
    must still be found on every sample.
    """
    import pytesseract

    version = str(pytesseract.get_tesseract_version())
    assert len(sample_extractions) == 15
    for _, fields in sample_extractions:
        assert set(fields) >= {"drug_name", "strength", "dose", "frequency", "quantity", "refills", "date"}
    misses = [(r["id"], f["drug_name"]) for r, f in sample_extractions if f["drug_name"] != r["fields"]["drug_name"]]
    assert not misses, (version, misses)
    printed = [(r, f) for r, f in sample_extractions if r["render"]["style"] == "printed"]
    assert len(printed) == 6
    for field in ("drug_name", "strength", "date"):
        wrong = [(r["id"], f[field], r["fields"][field]) for r, f in printed if f[field] != r["fields"][field]]
        assert not wrong, (version, field, wrong)
