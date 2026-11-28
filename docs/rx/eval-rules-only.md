# Prescription images: rules-only baseline

Tesseract OCR, field extraction and deterministic rules (`backend/app/ml/rx/`), scored on the held-out test split of a 3000-image synthetic set (seed 20261128, 450 test images). Synthetic data only; the dose table is illustrative, not clinical (see [rules.md](rules.md)).

OCR: tesseract 5.5.0 | --psm 4 | preprocess 1. Python 3.12.16. Regenerate with `python -m app.ml.rx.evaluate --total 3000 --report ../docs/rx/eval-rules-only.md` from `backend/`.

Overall: accuracy 62.9%, macro F1 0.667, all nine fields right on 36.9% of images.

## Classification (per class)

| Class | Support | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| `valid` | 240 | 0.965 | 0.463 | 0.625 |
| `needs_clarification` | 120 | 0.429 | 0.975 | 0.595 |
| `unsafe_dose` | 45 | 0.931 | 0.600 | 0.730 |
| `expired` | 45 | 0.848 | 0.622 | 0.718 |

Confusion matrix (rows true, columns predicted):

| true \ pred | `valid` | `needs_clarification` | `unsafe_dose` | `expired` |
|---|---:|---:|---:|---:|
| `valid` | 111 | 125 | 2 | 2 |
| `needs_clarification` | 1 | 117 | 0 | 2 |
| `unsafe_dose` | 0 | 17 | 27 | 1 |
| `expired` | 3 | 14 | 0 | 28 |

## Extraction (exact match per field)

Normalised as in `data/prescriptions/README.md`: lowercase, collapsed whitespace, null must be null.

| Field | Exact match |
|---|---:|
| `drug_name` | 98.0% |
| `strength` | 84.9% |
| `dose` | 72.0% |
| `route` | 69.1% |
| `frequency` | 64.0% |
| `quantity` | 63.8% |
| `refills` | 69.3% |
| `prescriber` | 95.8% |
| `date` | 49.8% |

## Robustness slices

| Slice | Value | Images | All fields right | Accuracy | Macro F1 | drug | strength | dose | date |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| style | handwritten | 235 | 0.4% | 32.8% | 0.289 | 96.2% | 71.1% | 47.2% | 13.6% |
| style | printed | 215 | 76.7% | 95.8% | 0.957 | 100.0% | 100.0% | 99.1% | 89.3% |
| blur | blurred | 153 | 26.1% | 58.8% | 0.591 | 94.8% | 80.4% | 66.0% | 34.6% |
| blur | sharp | 297 | 42.4% | 65.0% | 0.695 | 99.7% | 87.2% | 75.1% | 57.6% |
| rotation | level | 256 | 40.6% | 64.5% | 0.677 | 98.4% | 86.3% | 72.3% | 51.6% |
| rotation | rotated | 194 | 32.0% | 60.8% | 0.654 | 97.4% | 83.0% | 71.6% | 47.4% |
| noise | clean | 311 | 37.3% | 62.1% | 0.666 | 97.7% | 84.2% | 71.1% | 50.8% |
| noise | noisy | 139 | 36.0% | 64.7% | 0.668 | 98.6% | 86.3% | 74.1% | 47.5% |
| contrast | low | 110 | 39.1% | 64.5% | 0.637 | 97.3% | 82.7% | 70.0% | 48.2% |
| contrast | normal | 340 | 36.2% | 62.4% | 0.675 | 98.2% | 85.6% | 72.6% | 50.3% |
| stamp | no stamp | 265 | 36.2% | 60.8% | 0.635 | 98.1% | 84.5% | 73.2% | 47.9% |
| stamp | stamp | 185 | 37.8% | 65.9% | 0.715 | 97.8% | 85.4% | 70.3% | 52.4% |
| crossed_out | crossed-out qty | 131 | 42.7% | 70.2% | 0.724 | 98.5% | 89.3% | 77.9% | 58.0% |
| crossed_out | single qty | 319 | 34.5% | 59.9% | 0.631 | 97.8% | 83.1% | 69.6% | 46.4% |

## Reading the numbers

- Printed forms are close to solved: 95.8% accuracy, drug and strength 100%, date 89.3%. The gap is handwriting-style
  text, where Tesseract reads only 13.6% of dates and 47.2% of doses.
- An unreadable date or dose is a `needs_clarification` by rule, so handwriting errors land there: 125 of the 240
  valid images (precision 0.429 for that class), and most of the missed `unsafe_dose` and `expired` images. With true
  fields the rules reproduce every label (`test_rules_reproduce_every_label_from_true_fields`), so all of the gap is
  extraction.
- Tried on CI and not adopted: no median filter, 1.5x and 2x upscaling, `--psm 6` and `--psm 11`, and a separate
  single-line OCR of the date zone (with and without a character whitelist). None moved handwritten dates by more
  than a few images, so the simplest pipeline stays.
- Blur costs more than rotation (deskew recovers most of it); noise, low contrast, stamps and the crossed-out
  quantity barely matter after the red-channel grayscale and Otsu threshold.
- Stage B2 targets: handwriting-style fields (a trained reader or a vision model) and a confidence score, so a
  low-confidence read can be told apart from a truly illegible dose.
