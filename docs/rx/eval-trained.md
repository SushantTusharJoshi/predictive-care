# Prescription images: trained reader + rules

Stage B2. A sliding-window character reader (`backend/app/ml/rx/reader.py`, trained by `train_reader.py`) reads the value rows, the B1 rules classify the fields, and a calibrated confidence decides whether to answer or abstain (`classifier.py`). Scored on the same held-out test split as the rules-only baseline (450 images, seed 20261128, 3000-image set). Synthetic data only; the dose table is illustrative, not clinical (see [rules.md](rules.md)).

Model: 0.88 MB, MLP [512] on 5010 generated training images (2592077 windows). Python 3.12.14. Regenerate with `python -m app.ml.rx.evaluate_trained --use-committed --baseline <rules-only report JSON> --previous <earlier trained report JSON> --report ../docs/rx/eval-trained.md` from `backend/` (without `--baseline` and `--previous` the two comparison sections are left out).

Since this report, the year's last digit gets a second opinion (reader.md, "Year misreads"): test accuracy 98.9% (445 of 450 rules labels), flagged forms predicted `valid` 3 to 2; regenerate this report to update every table.

Overall: accuracy 98.7%, macro F1 0.977, all nine fields right on 92.9% of images. Abstained on 0 images (threshold 0.55); accuracy on the 100.0% answered is 98.7%.

## Before and after the date re-read and the dose check (same 450 test images)

Before: the reader as merged in PR #65 (same weights, its calibration). After: this version, calibration refitted on validation, same abstain threshold.

| Metric | Before | After |
|---|---:|---:|
| Accuracy | 96.2% | 98.7% |
| Macro F1 | 0.955 | 0.977 |
| Accuracy, printed | 100.0% | 100.0% |
| Accuracy, handwriting-style | 92.8% | 97.4% |
| F1 `valid` | 0.973 | 0.992 |
| F1 `needs_clarification` | 0.952 | 0.996 |
| F1 `unsafe_dose` | 0.966 | 0.978 |
| F1 `expired` | 0.929 | 0.944 |
| Recall `unsafe_dose` | 0.956 | 0.978 |
| Recall `expired` | 0.867 | 0.933 |
| Flagged forms predicted `valid` | 4 | 3 |
| Calibration: ECE / Brier | 0.028 / 0.036 | 0.011 / 0.013 |
| Field `strength` exact | 99.8% | 99.8% |
| Field `dose` exact | 99.3% | 100.0% |
| Field `quantity` exact | 95.3% | 95.3% |
| Field `date` exact | 93.8% | 97.8% |

## Against the rules-only baseline (same 450 test images)

| Metric | Rules-only (B1, Tesseract) | Trained reader + rules | + abstain path (final) |
|---|---:|---:|---:|
| Accuracy | 62.9% | 98.7% | 98.7% |
| Macro F1 | 0.667 | 0.977 | 0.977 |
| Accuracy, printed | 95.8% | 100.0% | 100.0% |
| Accuracy, handwriting-style | 32.8% | 97.4% | 97.4% |
| Macro F1, handwriting-style | 0.289 | 0.949 | 0.949 |
| F1 `valid` | 0.625 | 0.992 | 0.992 |
| F1 `needs_clarification` | 0.595 | 0.996 | 0.996 |
| F1 `unsafe_dose` | 0.730 | 0.978 | 0.978 |
| F1 `expired` | 0.718 | 0.944 | 0.944 |
| Handwriting-style `date` read | 13.6% | 95.7% | 95.7% |
| Handwriting-style `dose` read | 47.2% | 100.0% | 100.0% |
| Handwriting-style `strength` read | 71.1% | 99.6% | 99.6% |
| Handwriting-style `frequency` read | 31.5% | 100.0% | 100.0% |

## Classification (per class, final decision)

| Class | Support | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| `valid` | 240 | 0.988 | 0.996 | 0.992 |
| `needs_clarification` | 120 | 1.000 | 0.992 | 0.996 |
| `unsafe_dose` | 45 | 0.978 | 0.978 | 0.978 |
| `expired` | 45 | 0.955 | 0.933 | 0.944 |

Confusion matrix (rows true, columns predicted):

| true \ pred | `valid` | `needs_clarification` | `unsafe_dose` | `expired` |
|---|---:|---:|---:|---:|
| `valid` | 239 | 0 | 1 | 0 |
| `needs_clarification` | 0 | 119 | 0 | 1 |
| `unsafe_dose` | 0 | 0 | 44 | 1 |
| `expired` | 3 | 0 | 0 | 42 |

## Confidence calibration

Confidence is the calibrated probability (a logistic map of the raw confidence) that the rules' label on the read fields is right (fitted on the 450 validation images, never on test). Below 0.55 the answer is `needs_clarification` with reason "low confidence"; threshold kept at 0.55 (validation macro F1 would pick 0.95). Below the lowest raw confidence seen on validation the map falls linearly to 0, so an unfamiliar image abstains.

Test: expected calibration error 0.011 (10 bins), Brier score 0.013.

| Confidence bin | Images | Mean confidence | Accuracy |
|---|---:|---:|---:|
| 0.8-0.9 | 1 | 0.871 | 100.0% |
| 0.9-1.0 | 449 | 0.998 | 98.7% |

Abstained: 0 images, true labels `valid` 0, `needs_clarification` 0, `unsafe_dose` 0, `expired` 0.

Threshold sweep on validation (the selection data):

| Threshold | Accuracy | Macro F1 | Answered | Accuracy when answered |
|---:|---:|---:|---:|---:|
| 0.00 | 99.6% | 0.993 | 100.0% | 99.6% |
| 0.30 | 99.6% | 0.993 | 100.0% | 99.6% |
| 0.50 | 99.6% | 0.995 | 99.6% | 99.8% |
| 0.55 | 99.6% | 0.995 | 99.6% | 99.8% |
| 0.60 | 99.6% | 0.995 | 99.6% | 99.8% |
| 0.70 | 99.6% | 0.995 | 99.6% | 99.8% |
| 0.80 | 99.6% | 0.995 | 99.6% | 99.8% |
| 0.90 | 99.6% | 0.995 | 99.3% | 99.8% |

## Extraction (exact match per field)

| Field | Exact match |
|---|---:|
| `drug_name` | 99.6% |
| `strength` | 99.8% |
| `dose` | 100.0% |
| `route` | 99.8% |
| `frequency` | 100.0% |
| `quantity` | 95.3% |
| `refills` | 99.8% |
| `prescriber` | 100.0% |
| `date` | 97.8% |

## Robustness slices (final decision)

| Slice | Value | Images | All fields right | Accuracy | Macro F1 | drug | strength | dose | date |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| style | handwritten | 235 | 86.8% | 97.4% | 0.949 | 99.1% | 99.6% | 100.0% | 95.7% |
| style | printed | 215 | 99.5% | 100.0% | 1.000 | 100.0% | 100.0% | 100.0% | 100.0% |
| blur | blurred | 153 | 92.2% | 98.7% | 0.971 | 100.0% | 100.0% | 100.0% | 96.7% |
| blur | sharp | 297 | 93.3% | 98.7% | 0.980 | 99.3% | 99.7% | 100.0% | 98.3% |
| rotation | level | 256 | 94.5% | 98.8% | 0.978 | 100.0% | 99.6% | 100.0% | 98.0% |
| rotation | rotated | 194 | 90.7% | 98.5% | 0.976 | 99.0% | 100.0% | 100.0% | 97.4% |
| noise | clean | 311 | 92.0% | 99.0% | 0.985 | 99.4% | 99.7% | 100.0% | 98.1% |
| noise | noisy | 139 | 95.0% | 97.8% | 0.959 | 100.0% | 100.0% | 100.0% | 97.1% |
| contrast | low | 110 | 88.2% | 98.2% | 0.970 | 99.1% | 100.0% | 100.0% | 96.4% |
| contrast | normal | 340 | 94.4% | 98.8% | 0.979 | 99.7% | 99.7% | 100.0% | 98.2% |
| stamp | no stamp | 265 | 92.5% | 98.5% | 0.974 | 99.2% | 99.6% | 100.0% | 97.7% |
| stamp | stamp | 185 | 93.5% | 98.9% | 0.985 | 100.0% | 100.0% | 100.0% | 97.8% |
| crossed_out | crossed-out qty | 131 | 90.1% | 97.7% | 0.961 | 99.2% | 99.2% | 100.0% | 96.2% |
| crossed_out | single qty | 319 | 94.0% | 99.1% | 0.983 | 99.7% | 100.0% | 100.0% | 98.4% |

## Reading the numbers

- Same weights as PR #62 and #65; the change is in how the date and the tablet count are read
  ([reader.md](reader.md), "Date re-read and dose check") and in the calibration map. Every choice was made on
  validation data; the test split was scored once, at the end. The abstain threshold stays at 0.55, so none of the
  gain comes from abstaining (no test image abstains).
- Accuracy 96.2% to 98.7%, macro F1 0.955 to 0.977, handwriting-style accuracy 92.8% to 97.4%. The date is read
  exactly on 97.8% of images (93.8%), the dose on 100% (99.3%). The 8 valid forms sent to `needs_clarification`
  (6 by an unreadable date) become 0, and so do the 4 expired ones; `expired` recall goes from 0.867 to 0.933.
- Flagged forms predicted `valid`: 4 to 3. Both unsafe doses are fixed: "Take 1 tablets" with 600 tablets twice a
  day (albuterol 4 mg) is re-read as 5 tablets because 1 tablet fits no catalogue days supply, and the furosemide
  count is re-read the same way. All three left are expired forms read with a 2026 year. Two were already wrong
  before (the year read as 2026 by the peak picker and the re-read alike); one comes from the re-read: a correct
  "05/15/2025" whose last digit the re-read placed on a column where the network sees a 6. The keep margin
  (reader.md) does not hold it: the re-read's lead over the read there is at least the margin of 1.0.
- The keep margin changed one test read and no label: a valid form whose date the re-read had moved by a day is
  read right again (date exact 97.6% to 97.8% against the version before the margin).
- Two other test errors change class without reaching `valid`: a `needs_clarification` form and an `unsafe_dose`
  form become `expired` because an unclear year is re-read as an older one (2020, 2006). The re-read has no prior
  on how old a date is, by design (see Limits in reader.md).
- Calibration: a logistic map of the raw confidence's logit, fitted on validation, replaces the isotonic map
  (reader.md, "Calibration"). On test: ECE 0.011 and Brier 0.013 (isotonic: 0.010 and 0.013), and the calibrated
  confidence ranks right above wrong answers with AUROC 0.765 (isotonic: 0.563, since it gave the 450 test images
  only two distinct values). The 6 wrong rules labels on test still score 0.96 or more, so the 0.55 threshold does
  not catch them: the raw confidence does not see these misreads. The abstain path still catches unfamiliar images
  (raw confidence 0).

## CI gate

`tests/test_rx_reader.py::test_accuracy_gate_on_a_fixed_test_subset` runs in the test-rx job on the first 60
images of this test split (rendered in the test, committed weights and calibration). Measured with this version:
accuracy 1.000 (60/60), macro F1 1.000, handwriting-style accuracy 1.000 (31/31), the same as before the keep
margin and the logistic map; with PR #65 0.983, 0.988 and 0.968. Floors: each measured value less 3 images
(accuracy 57/60 = 0.95, handwriting-style 28/31, floor 0.90) and macro F1 less 0.05 (0.95), so a few borderline
images flipping on another CPU do not fail the job and a real regression does. The job also reruns this full
evaluation and adds it to the run summary.
