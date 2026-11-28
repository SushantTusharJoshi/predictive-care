# Prescription images: trained reader + rules

Stage B2. A sliding-window character reader (`backend/app/ml/rx/reader.py`, trained by `train_reader.py`) reads the value rows, the B1 rules classify the fields, and a calibrated confidence decides whether to answer or abstain (`classifier.py`). Scored on the same held-out test split as the rules-only baseline (450 images, seed 20261128, 3000-image set). Synthetic data only; the dose table is illustrative, not clinical (see [rules.md](rules.md)).

Model: 0.88 MB, MLP [512] on 5010 generated training images (2592077 windows). Python 3.12.14. Regenerate with `python -m app.ml.rx.evaluate_trained --use-committed --report ../docs/rx/eval-trained.md` from `backend/`.

Overall: accuracy 96.2%, macro F1 0.955, all nine fields right on 88.7% of images. Abstained on 1 images (threshold 0.55); accuracy on the 99.8% answered is 96.4%.

## Before and after the constrained re-reads (same 450 test images)

Before: the reader as merged in PR #62 (same weights, no re-reads, its calibration). After: this version, calibration refitted on validation.

| Metric | Before | After |
|---|---:|---:|
| Accuracy | 85.3% | 96.2% |
| Macro F1 | 0.863 | 0.955 |
| Accuracy, printed | 100.0% | 100.0% |
| Accuracy, handwriting-style | 71.9% | 92.8% |
| F1 `valid` | 0.877 | 0.973 |
| F1 `needs_clarification` | 0.796 | 0.952 |
| F1 `unsafe_dose` | 0.850 | 0.966 |
| F1 `expired` | 0.929 | 0.929 |
| Recall `unsafe_dose` | 0.756 | 0.956 |
| Flagged forms predicted `valid` | 11 | 4 |
| Calibration: ECE / Brier | 0.023 / 0.107 | 0.028 / 0.036 |
| Field `strength` exact | 98.4% | 99.8% |
| Field `dose` exact | 91.6% | 99.3% |
| Field `frequency` exact | 93.1% | 100.0% |
| Field `date` exact | 93.8% | 93.8% |

## Against the rules-only baseline (same 450 test images)

| Metric | Rules-only (B1, Tesseract) | Trained reader + rules | + abstain path (final) |
|---|---:|---:|---:|
| Accuracy | 62.9% | 96.4% | 96.2% |
| Macro F1 | 0.667 | 0.956 | 0.955 |
| Accuracy, printed | 95.8% | 100.0% | 100.0% |
| Accuracy, handwriting-style | 32.8% | 93.2% | 92.8% |
| Macro F1, handwriting-style | 0.289 | 0.904 | 0.901 |
| F1 `valid` | 0.625 | 0.975 | 0.973 |
| F1 `needs_clarification` | 0.595 | 0.956 | 0.952 |
| F1 `unsafe_dose` | 0.730 | 0.966 | 0.966 |
| F1 `expired` | 0.718 | 0.929 | 0.929 |
| Handwriting-style `date` read | 13.6% | 88.1% | 88.1% |
| Handwriting-style `dose` read | 47.2% | 98.7% | 98.7% |
| Handwriting-style `strength` read | 71.1% | 99.6% | 99.6% |
| Handwriting-style `frequency` read | 31.5% | 100.0% | 100.0% |

## Classification (per class, final decision)

| Class | Support | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| `valid` | 240 | 0.983 | 0.963 | 0.973 |
| `needs_clarification` | 120 | 0.909 | 1.000 | 0.952 |
| `unsafe_dose` | 45 | 0.977 | 0.956 | 0.966 |
| `expired` | 45 | 1.000 | 0.867 | 0.929 |

Confusion matrix (rows true, columns predicted):

| true \ pred | `valid` | `needs_clarification` | `unsafe_dose` | `expired` |
|---|---:|---:|---:|---:|
| `valid` | 231 | 8 | 1 | 0 |
| `needs_clarification` | 0 | 120 | 0 | 0 |
| `unsafe_dose` | 2 | 0 | 43 | 0 |
| `expired` | 2 | 4 | 0 | 39 |

## Confidence calibration

Confidence is the isotonic-calibrated probability that the rules' label on the read fields is right (fitted on the 450 validation images, never on test). Below 0.55 the answer is `needs_clarification` with reason "low confidence"; threshold kept at 0.55 (validation macro F1 would pick 0.75). Below the lowest raw confidence seen on validation the map falls linearly to 0, so an unfamiliar image abstains.

Test: expected calibration error 0.028 (10 bins), Brier score 0.036.

| Confidence bin | Images | Mean confidence | Accuracy |
|---|---:|---:|---:|
| 0.3-0.4 | 1 | 0.348 | 100.0% |
| 0.7-0.8 | 10 | 0.769 | 100.0% |
| 0.9-1.0 | 439 | 0.986 | 96.4% |

Abstained: 1 images, true labels `valid` 1, `needs_clarification` 0, `unsafe_dose` 0, `expired` 0.

Threshold sweep on validation (the selection data):

| Threshold | Accuracy | Macro F1 | Answered | Accuracy when answered |
|---:|---:|---:|---:|---:|
| 0.00 | 98.0% | 0.982 | 100.0% | 98.0% |
| 0.30 | 98.0% | 0.982 | 100.0% | 98.0% |
| 0.50 | 98.0% | 0.982 | 100.0% | 98.0% |
| 0.55 | 98.0% | 0.982 | 100.0% | 98.0% |
| 0.60 | 98.0% | 0.982 | 100.0% | 98.0% |
| 0.70 | 98.0% | 0.982 | 100.0% | 98.0% |
| 0.80 | 96.4% | 0.969 | 97.1% | 98.6% |
| 0.90 | 96.4% | 0.969 | 97.1% | 98.6% |

## Extraction (exact match per field)

| Field | Exact match |
|---|---:|
| `drug_name` | 99.6% |
| `strength` | 99.8% |
| `dose` | 99.3% |
| `route` | 99.8% |
| `frequency` | 100.0% |
| `quantity` | 95.3% |
| `refills` | 99.8% |
| `prescriber` | 100.0% |
| `date` | 93.8% |

## Robustness slices (final decision)

| Slice | Value | Images | All fields right | Accuracy | Macro F1 | drug | strength | dose | date |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| style | handwritten | 235 | 78.7% | 92.8% | 0.901 | 99.1% | 99.6% | 98.7% | 88.1% |
| style | printed | 215 | 99.5% | 100.0% | 1.000 | 100.0% | 100.0% | 100.0% | 100.0% |
| blur | blurred | 153 | 86.9% | 96.7% | 0.964 | 100.0% | 100.0% | 99.3% | 92.2% |
| blur | sharp | 297 | 89.6% | 96.0% | 0.950 | 99.3% | 99.7% | 99.3% | 94.6% |
| rotation | level | 256 | 91.4% | 96.5% | 0.958 | 100.0% | 99.6% | 98.8% | 95.7% |
| rotation | rotated | 194 | 85.1% | 95.9% | 0.952 | 99.0% | 100.0% | 100.0% | 91.2% |
| noise | clean | 311 | 88.4% | 96.1% | 0.951 | 99.4% | 99.7% | 100.0% | 93.6% |
| noise | noisy | 139 | 89.2% | 96.4% | 0.965 | 100.0% | 100.0% | 97.8% | 94.2% |
| contrast | low | 110 | 81.8% | 94.5% | 0.938 | 99.1% | 100.0% | 98.2% | 91.8% |
| contrast | normal | 340 | 90.9% | 96.8% | 0.960 | 99.7% | 99.7% | 99.7% | 94.4% |
| stamp | no stamp | 265 | 87.2% | 95.5% | 0.939 | 99.2% | 99.6% | 99.2% | 92.5% |
| stamp | stamp | 185 | 90.8% | 97.3% | 0.978 | 100.0% | 100.0% | 99.5% | 95.7% |
| crossed_out | crossed-out qty | 131 | 85.5% | 94.7% | 0.940 | 99.2% | 99.2% | 99.2% | 90.8% |
| crossed_out | single qty | 319 | 90.0% | 96.9% | 0.962 | 99.7% | 100.0% | 99.4% | 95.0% |

## Reading the numbers

- The change since PR #62 is in what the reader does with the network's output, not in the network: the weights
  are the same file. Four constrained re-reads (see [reader.md](reader.md), "Constrained re-reads") take accuracy
  from 85.3% to 96.2% and macro F1 from 0.863 to 0.955 on the same 450 test images. Every step was chosen on the
  validation split (88.0% to 98.0%); the test split was scored once at the end. Before and after use the same
  abstain threshold, 0.55: the validation sweep would now pick 0.75 (a tie on validation), and it was kept at 0.55
  so no part of the gain comes from abstaining. One test image (a `valid` form) falls below it.
- Flagged forms predicted `valid`: 11 to 4. The 6 unsafe doses become 2 (`unsafe_dose` recall 0.756 to 0.956), the
  5 misread allergy notes become 0 (`needs_clarification` recall 1.000). Strength is read exactly on 99.8% of
  images (98.4%), dose 99.3% (91.6%), frequency 100% (93.1%). The 43 valid handwriting-style forms sent to
  `needs_clarification` become 8.
- What is still wrong: the date row. All four remaining flagged forms called `valid` are a single misread digit
  with high confidence (0.946): two expired forms whose year 2025 is read as 2026, and two unsafe doses whose
  tablet count is read as a smaller digit ("Take 1 tablets" on an albuterol 4 mg twice-daily form, where only 5
  or more tablets is unsafe). The date read is unchanged at 93.8%, and a misread date causes 6 of the 8 valid forms
  sent to `needs_clarification`. A constrained re-read of the date row (digits only in
  the layout's digit slots, with the "tablet" / "tablets" plural as a check on the count) is the next step.
- Calibration: ECE 0.028 and Brier 0.036 (0.023 and 0.107 before). The Brier score drops because far fewer answers
  are wrong; the confidence is now concentrated in the 0.9 to 1.0 bin (439 images, 96.4% right at a mean of
  0.986), so it is slightly overconfident at the top and separates right from wrong answers less than before.
  The validation split, now 98% right, gives the isotonic map few errors to learn from.
- Robustness: rotation no longer costs accuracy (95.9% rotated, 96.5% level, against 81.4% and 88.3% before); low
  contrast still costs 2 points (94.5% against 96.8%).

## CI gate

`tests/test_rx_reader.py::test_accuracy_gate_on_a_fixed_test_subset` runs in the test-rx job on the first 60
images of this test split (rendered in the test, committed weights and calibration). Measured: accuracy 0.983
(59/60), macro F1 0.988, handwriting-style accuracy 0.968 (30/31); before the re-reads 0.900, 0.935 and 0.806.
Floors: each measured value less 3 images (accuracy 0.93, handwriting-style 0.87) and macro F1 less 0.05 (0.93),
so a few borderline images flipping on another CPU do not fail the job and a real regression does. The job also
reruns this full evaluation and adds it to the run summary.
