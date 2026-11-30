# Prescription images: other layouts and photo captures

The routed local classifier (fixed rows for our own form, rows found by their printed labels otherwise; `classifier.read_routed`) on the generated layouts set (`app/data/prescriptions/layouts.py`): five fictional layouts, three capture types, three handwriting styles. Synthetic data only; the dose table is illustrative, not clinical. Calibration and field-status floors fitted on validation, test scored once.

Test: 450 images. Accuracy 79.1% (rules on the read fields 80.0%), macro F1 0.810. Flagged forms predicted `valid`: 7. Wrong and not sent to review: 0. Sent to review: 394. Fields marked read that are right: 1831 of 1844 (99.3%). Validation: accuracy 80.0%, flagged predicted `valid` 14.

Layout path abstain threshold 0.45; field-status floors used fixed 0.3, layout 0.9 (validation picks fixed 0.3, layout 0.9).

## By layout

| layout | Images | Accuracy | Flagged predicted valid | Abstained | Sent to review | Date exact | Drug exact |
|---|---:|---:|---:|---:|---:|---:|---:|
| discharge | 91 | 75.8% | 0 | 27 | 82 | 90.1% | 78.0% |
| own2 | 76 | 69.7% | 4 | 8 | 68 | 90.8% | 90.8% |
| pad | 97 | 86.6% | 0 | 13 | 86 | 96.9% | 91.8% |
| table | 99 | 82.8% | 0 | 24 | 81 | 86.9% | 86.9% |
| tearoff | 87 | 78.2% | 3 | 11 | 77 | 89.7% | 93.1% |

## By capture

| capture | Images | Accuracy | Flagged predicted valid | Abstained | Sent to review | Date exact | Drug exact |
|---|---:|---:|---:|---:|---:|---:|---:|
| flat | 137 | 86.1% | 1 | 13 | 114 | 96.4% | 94.9% |
| perspective | 163 | 72.4% | 5 | 45 | 151 | 87.1% | 84.7% |
| photo | 150 | 80.0% | 1 | 25 | 129 | 90.0% | 85.3% |

## By hand

| hand | Images | Accuracy | Flagged predicted valid | Abstained | Sent to review | Date exact | Drug exact |
|---|---:|---:|---:|---:|---:|---:|---:|
| jitter | 98 | 68.4% | 3 | 20 | 98 | 89.8% | 86.7% |
| pen | 222 | 75.2% | 4 | 45 | 222 | 87.4% | 85.1% |
| printed | 130 | 93.8% | 0 | 18 | 74 | 97.7% | 93.8% |

## By path

| path | Images | Accuracy | Flagged predicted valid | Abstained | Sent to review | Date exact | Drug exact |
|---|---:|---:|---:|---:|---:|---:|---:|
| layout | 450 | 79.1% | 7 | 83 | 394 | 90.9% | 88.0% |

## Per class (test)

| Class | Support | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| `valid` | 240 | 0.960 | 0.708 | 0.815 |
| `needs_clarification` | 120 | 0.586 | 0.967 | 0.730 |
| `unsafe_dose` | 45 | 0.889 | 0.711 | 0.790 |
| `expired` | 45 | 0.974 | 0.844 | 0.905 |

Confusion matrix (rows true, columns predicted):

| true \ pred | `valid` | `needs_clarification` | `unsafe_dose` | `expired` |
|---|---:|---:|---:|---:|
| `valid` | 170 | 65 | 4 | 1 |
| `needs_clarification` | 4 | 116 | 0 | 0 |
| `unsafe_dose` | 2 | 11 | 32 | 0 |
| `expired` | 1 | 6 | 0 | 38 |

## Fields (exact match, test)

| Field | Exact |
|---|---:|
| `drug_name` | 88.0% |
| `strength` | 78.9% |
| `dose` | 89.8% |
| `route` | 94.7% |
| `frequency` | 94.0% |
| `quantity` | 85.8% |
| `refills` | 95.8% |
| `prescriber` | 98.9% |
| `date` | 90.9% |
