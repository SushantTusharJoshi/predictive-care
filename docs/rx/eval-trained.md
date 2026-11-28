# Prescription images: trained reader + rules

Stage B2. A sliding-window character reader (`backend/app/ml/rx/reader.py`, trained by `train_reader.py`) reads the value rows, the B1 rules classify the fields, and a calibrated confidence decides whether to answer or abstain (`classifier.py`). Scored on the same held-out test split as the rules-only baseline (450 images, seed 20261128, 3000-image set). Synthetic data only; the dose table is illustrative, not clinical (see [rules.md](rules.md)).

Model: 0.88 MB, MLP [512] on 5010 generated training images (2592077 windows). Python 3.12.14. Regenerate with `python -m app.ml.rx.evaluate_trained --use-committed --report ../docs/rx/eval-trained.md` from `backend/`.

Overall: accuracy 85.3%, macro F1 0.863, all nine fields right on 73.3% of images. Abstained on 0 images (threshold 0.55); accuracy on the 100.0% answered is 85.3%.

## Against the rules-only baseline (same 450 test images)

| Metric | Rules-only (B1, Tesseract) | Trained reader + rules | + abstain path (final) |
|---|---:|---:|---:|
| Accuracy | 62.9% | 85.3% | 85.3% |
| Macro F1 | 0.667 | 0.863 | 0.863 |
| Accuracy, printed | 95.8% | 100.0% | 100.0% |
| Accuracy, handwriting-style | 32.8% | 71.9% | 71.9% |
| Macro F1, handwriting-style | 0.289 | 0.717 | 0.717 |
| F1 `valid` | 0.625 | 0.877 | 0.877 |
| F1 `needs_clarification` | 0.595 | 0.796 | 0.796 |
| F1 `unsafe_dose` | 0.730 | 0.850 | 0.850 |
| F1 `expired` | 0.718 | 0.929 | 0.929 |
| Handwriting-style `date` read | 13.6% | 88.1% | 88.1% |
| Handwriting-style `dose` read | 47.2% | 83.8% | 83.8% |
| Handwriting-style `strength` read | 71.1% | 97.0% | 97.0% |
| Handwriting-style `frequency` read | 31.5% | 86.8% | 86.8% |

## Classification (per class, final decision)

| Class | Support | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| `valid` | 240 | 0.947 | 0.817 | 0.877 |
| `needs_clarification` | 120 | 0.680 | 0.958 | 0.796 |
| `unsafe_dose` | 45 | 0.971 | 0.756 | 0.850 |
| `expired` | 45 | 1.000 | 0.867 | 0.929 |

Confusion matrix (rows true, columns predicted):

| true \ pred | `valid` | `needs_clarification` | `unsafe_dose` | `expired` |
|---|---:|---:|---:|---:|
| `valid` | 196 | 43 | 1 | 0 |
| `needs_clarification` | 5 | 115 | 0 | 0 |
| `unsafe_dose` | 6 | 5 | 34 | 0 |
| `expired` | 0 | 6 | 0 | 39 |

## Confidence calibration

Confidence is the isotonic-calibrated probability that the rules' label on the read fields is right (fitted on the 450 validation images, never on test). Below 0.55 the answer is `needs_clarification` with reason "low confidence"; the threshold maximised validation macro F1 (highest among ties). Below the lowest raw confidence seen on validation the map falls linearly to 0, so an unfamiliar image abstains.

Test: expected calibration error 0.023 (10 bins), Brier score 0.107.

| Confidence bin | Images | Mean confidence | Accuracy |
|---|---:|---:|---:|
| 0.5-0.6 | 10 | 0.581 | 60.0% |
| 0.6-0.7 | 19 | 0.666 | 68.4% |
| 0.7-0.8 | 147 | 0.735 | 70.1% |
| 0.8-0.9 | 29 | 0.806 | 79.3% |
| 0.9-1.0 | 245 | 0.993 | 97.6% |

Abstained: 0 images, true labels `valid` 0, `needs_clarification` 0, `unsafe_dose` 0, `expired` 0.

Threshold sweep on validation (the selection data):

| Threshold | Accuracy | Macro F1 | Answered | Accuracy when answered |
|---:|---:|---:|---:|---:|
| 0.00 | 88.0% | 0.901 | 100.0% | 88.0% |
| 0.30 | 88.0% | 0.901 | 100.0% | 88.0% |
| 0.50 | 88.0% | 0.901 | 100.0% | 88.0% |
| 0.55 | 88.0% | 0.901 | 100.0% | 88.0% |
| 0.60 | 87.1% | 0.893 | 97.3% | 88.8% |
| 0.70 | 85.8% | 0.878 | 93.3% | 89.8% |
| 0.80 | 74.7% | 0.782 | 65.6% | 96.9% |
| 0.90 | 70.0% | 0.726 | 57.6% | 99.2% |

## Extraction (exact match per field)

| Field | Exact match |
|---|---:|
| `drug_name` | 99.6% |
| `strength` | 98.4% |
| `dose` | 91.6% |
| `route` | 92.7% |
| `frequency` | 93.1% |
| `quantity` | 95.3% |
| `refills` | 99.8% |
| `prescriber` | 100.0% |
| `date` | 93.8% |

## Robustness slices (final decision)

| Slice | Value | Images | All fields right | Accuracy | Macro F1 | drug | strength | dose | date |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| style | handwritten | 235 | 49.4% | 71.9% | 0.717 | 99.1% | 97.0% | 83.8% | 88.1% |
| style | printed | 215 | 99.5% | 100.0% | 1.000 | 100.0% | 100.0% | 100.0% | 100.0% |
| blur | blurred | 153 | 72.5% | 85.6% | 0.856 | 100.0% | 98.7% | 93.5% | 92.2% |
| blur | sharp | 297 | 73.7% | 85.2% | 0.863 | 99.3% | 98.3% | 90.6% | 94.6% |
| rotation | level | 256 | 78.5% | 88.3% | 0.878 | 100.0% | 98.4% | 92.6% | 95.7% |
| rotation | rotated | 194 | 66.5% | 81.4% | 0.843 | 99.0% | 98.5% | 90.2% | 91.2% |
| noise | clean | 311 | 74.0% | 85.2% | 0.869 | 99.4% | 98.4% | 92.3% | 93.6% |
| noise | noisy | 139 | 71.9% | 85.6% | 0.852 | 100.0% | 98.6% | 89.9% | 94.2% |
| contrast | low | 110 | 68.2% | 82.7% | 0.843 | 99.1% | 98.2% | 90.0% | 91.8% |
| contrast | normal | 340 | 75.0% | 86.2% | 0.869 | 99.7% | 98.5% | 92.1% | 94.4% |
| stamp | no stamp | 265 | 73.2% | 85.7% | 0.852 | 99.2% | 97.4% | 92.8% | 92.5% |
| stamp | stamp | 185 | 73.5% | 84.9% | 0.880 | 100.0% | 100.0% | 89.7% | 95.7% |
| crossed_out | crossed-out qty | 131 | 74.0% | 86.3% | 0.857 | 99.2% | 99.2% | 94.7% | 90.8% |
| crossed_out | single qty | 319 | 73.0% | 85.0% | 0.866 | 99.7% | 98.1% | 90.3% | 95.0% |

## Reading the numbers

- Accuracy 62.9% to 85.3% and macro F1 0.667 to 0.863 on the same 450 test images. The gain is all on
  handwriting-style forms (32.8% to 71.9%); printed forms go from 95.8% to 100%. Handwritten dates are read
  88.1% of the time (13.6% with Tesseract), doses 83.8% (47.2%).
- The test split was scored once, after every choice (window size, space threshold, date cleanup, training size,
  calibration, threshold) had been made on the validation split; see [reader.md](reader.md) for that history.
  Test is 2.7 points below validation (88.0%), within what 450 images allow.
- The confidence is well calibrated on test (ECE 0.023): 245 images above 0.9 are right 97.6% of the time, the
  147 between 0.7 and 0.8 only 70.1%. The threshold that maximised validation macro F1 is 0.55, which no test
  image falls below, so on this in-distribution split the abstain path changes nothing. Abstaining more costs
  more than it saves, because the abstain label is `needs_clarification` and most low-confidence images are
  valid ones (validation sweep above: at 0.80 the answered images are 96.9% right, but accuracy falls to 74.7%).
  The path is there for images unlike the training forms: below the lowest validation confidence the calibrated
  value falls to 0.
- What is still wrong: 43 valid handwriting-style forms are sent to `needs_clarification` (a field read as
  missing), and 11 flagged forms are called `valid`: 6 `unsafe_dose` (a dropped zero in the strength, for
  example "Gabapentin 30 mg" for 300 mg, makes the daily total look safe) and 5 allergy conflicts (the allergy
  row misread). Those 11 have confidence 0.58 to 0.81, below the 0.9 band, so a pharmacist sees a moderate
  confidence. A next step: check the strength against the drug's tablet strengths in the rules (30 mg is not a
  gabapentin tablet), and route `valid` below 0.9 to review.
- Robustness: blur no longer costs accuracy (85.6% blurred, 85.2% sharp); rotation costs 7 points (81.4%
  against 88.3% level), low contrast 3.5 points. Stamps and crossed-out quantities do not matter.

## CI gate

`tests/test_rx_reader.py::test_accuracy_gate_on_a_fixed_test_subset` runs in the test-rx job on the first 60
images of this test split (rendered in the test, committed weights and calibration). Measured: accuracy 0.900
(54/60), macro F1 0.935, handwriting-style accuracy 0.806 (25/31). Floors: each measured value less 3 images
(accuracy 0.85, handwriting-style 0.70) and macro F1 less 0.05 (0.88), so a few borderline images flipping on
another CPU do not fail the job and a real regression does. The job also reruns this full evaluation and adds
it to the run summary.
