# Prescription images: other layouts and photo captures

The routed local classifier (fixed rows for our own form, rows found by their printed labels otherwise; `classifier.read_routed`) on the generated layouts set (`app/data/prescriptions/layouts.py`): five fictional layouts, three capture types, three handwriting styles. Synthetic data only; the dose table is illustrative, not clinical. Calibration and field-status floors fitted on validation, test scored once.

Test: 450 images. Accuracy 76.9% (rules on the read fields 78.0%), macro F1 0.784. Flagged forms predicted `valid`: 10. Wrong and not sent to review: 0. Sent to review: 387. Fields marked read that are right: 1866 of 1885 (99.0%). Validation: accuracy 76.9%, flagged predicted `valid` 15.

Layout path abstain threshold 0.50; field-status floors used fixed 0.3, layout 0.9 (validation picks fixed 0.3, layout 0.9).

## By layout

| layout | Images | Accuracy | Flagged predicted valid | Abstained | Sent to review | Date exact | Drug exact |
|---|---:|---:|---:|---:|---:|---:|---:|
| discharge | 91 | 74.7% | 3 | 23 | 83 | 90.1% | 76.9% |
| own2 | 76 | 73.7% | 2 | 10 | 67 | 85.5% | 92.1% |
| pad | 97 | 83.5% | 1 | 14 | 84 | 94.8% | 94.8% |
| table | 99 | 77.8% | 2 | 27 | 79 | 80.8% | 86.9% |
| tearoff | 87 | 73.6% | 2 | 17 | 74 | 83.9% | 88.5% |

## By capture

| capture | Images | Accuracy | Flagged predicted valid | Abstained | Sent to review | Date exact | Drug exact |
|---|---:|---:|---:|---:|---:|---:|---:|
| flat | 137 | 81.8% | 3 | 22 | 110 | 90.5% | 91.2% |
| perspective | 163 | 69.9% | 4 | 43 | 148 | 83.4% | 85.9% |
| photo | 150 | 80.0% | 3 | 26 | 129 | 88.0% | 86.7% |

## By hand

| hand | Images | Accuracy | Flagged predicted valid | Abstained | Sent to review | Date exact | Drug exact |
|---|---:|---:|---:|---:|---:|---:|---:|
| jitter | 98 | 64.3% | 9 | 22 | 98 | 81.6% | 84.7% |
| pen | 222 | 72.5% | 1 | 51 | 222 | 83.3% | 85.6% |
| printed | 130 | 93.8% | 0 | 18 | 67 | 97.7% | 93.8% |

## By path

| path | Images | Accuracy | Flagged predicted valid | Abstained | Sent to review | Date exact | Drug exact |
|---|---:|---:|---:|---:|---:|---:|---:|
| layout | 450 | 76.9% | 10 | 91 | 387 | 87.1% | 87.8% |

## By set

| set | Images | Accuracy | Flagged predicted valid | Abstained | Sent to review | Date exact | Drug exact |
|---|---:|---:|---:|---:|---:|---:|---:|
| layouts | 450 | 76.9% | 10 | 91 | 387 | 87.1% | 87.8% |

## Per class (test)

| Class | Support | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| `valid` | 240 | 0.944 | 0.696 | 0.801 |
| `needs_clarification` | 120 | 0.558 | 0.967 | 0.707 |
| `unsafe_dose` | 45 | 0.939 | 0.689 | 0.795 |
| `expired` | 45 | 1.000 | 0.711 | 0.831 |

Confusion matrix (rows true, columns predicted):

| true \ pred | `valid` | `needs_clarification` | `unsafe_dose` | `expired` |
|---|---:|---:|---:|---:|
| `valid` | 167 | 72 | 1 | 0 |
| `needs_clarification` | 3 | 116 | 1 | 0 |
| `unsafe_dose` | 1 | 13 | 31 | 0 |
| `expired` | 6 | 7 | 0 | 32 |

## Fields (exact match, test)

| Field | Exact |
|---|---:|
| `drug_name` | 87.8% |
| `strength` | 78.4% |
| `dose` | 88.9% |
| `route` | 93.3% |
| `frequency` | 91.6% |
| `quantity` | 81.1% |
| `refills` | 95.1% |
| `prescriber` | 99.3% |
| `date` | 87.1% |
