# Prescription images: other layouts and photo captures

The routed local classifier (fixed rows for our own form, rows found by their printed labels otherwise; `classifier.read_routed`) on the generated layouts set (`app/data/prescriptions/layouts.py`): five fictional layouts, three capture types, three handwriting styles. On the layout path main's layouts-only network (`reader_layout_base.npz`) answers the sheets it is sure of by main's own calibration, the network trained with handwriting fonts (`reader_layout.npz`) the rest. Synthetic data only; the dose table is illustrative, not clinical. Calibration and field-status floors fitted on validation, test scored once.

Test: 450 images. accuracy 78.0%, macro F1 0.804, flagged forms predicted `valid` 5 (expired 0), answered 370 (right 320), wrong and not sent to review 0, fields marked read 2295, of them wrong 7 (0.3%). Sent to review: 394.

Validation: 450 images. accuracy 79.3%, macro F1 0.799, flagged forms predicted `valid` 11 (expired 3), answered 378 (right 329), wrong and not sent to review 0, fields marked read 2234, of them wrong 11 (0.5%).

Abstain thresholds: fonts network 0.35 (fitted on validation), base network 0.45 (main's). Field-status floors, alone / when both networks read the same value:

| Field | Base network | Fonts network |
|---|---:|---:|
| `drug_name` | 0.9 / 0.9 | 0.9 / 0.8 |
| `strength` | 0.9 / 0.9 | 0.8 / 0.6 |
| `dose` | 0.9 / 0.9 | 0.7 / 0.3 |
| `route` | 0.9 / 0.9 | 0.3 / 0.3 |
| `frequency` | 0.9 / 0.9 | 0.8 / 0.4 |
| `quantity` | 0.9 / 0.9 | 0.99 / 0.3 |
| `refills` | 0.95 / 0.9 | 0.97 / 0.8 |
| `date` | 0.995 / 0.4 | 0.995 / 0.3 |
| `allergies` | 0.9 / 0.9 | 0.3 / 0.3 |
| `prescriber` | 0.9 / 0.9 | 0.3 / 0.3 |

## By layout

| layout | Images | Accuracy | Flagged predicted valid | Abstained | Sent to review | Date exact | Drug exact |
|---|---:|---:|---:|---:|---:|---:|---:|
| discharge | 91 | 75.8% | 0 | 23 | 82 | 92.3% | 79.1% |
| own2 | 76 | 67.1% | 2 | 12 | 68 | 89.5% | 90.8% |
| pad | 97 | 84.5% | 0 | 14 | 86 | 96.9% | 92.8% |
| table | 99 | 81.8% | 0 | 22 | 81 | 84.8% | 89.9% |
| tearoff | 87 | 78.2% | 3 | 9 | 77 | 89.7% | 95.4% |

## By capture

| capture | Images | Accuracy | Flagged predicted valid | Abstained | Sent to review | Date exact | Drug exact |
|---|---:|---:|---:|---:|---:|---:|---:|
| flat | 137 | 84.7% | 1 | 12 | 114 | 96.4% | 95.6% |
| perspective | 163 | 73.0% | 3 | 43 | 151 | 85.3% | 87.1% |
| photo | 150 | 77.3% | 1 | 25 | 129 | 91.3% | 86.7% |

## By hand

| hand | Images | Accuracy | Flagged predicted valid | Abstained | Sent to review | Date exact | Drug exact |
|---|---:|---:|---:|---:|---:|---:|---:|
| jitter | 98 | 67.3% | 3 | 16 | 98 | 87.8% | 88.8% |
| pen | 222 | 73.4% | 2 | 46 | 222 | 87.8% | 87.4% |
| printed | 130 | 93.8% | 0 | 18 | 74 | 97.7% | 93.8% |

## By path

| path | Images | Accuracy | Flagged predicted valid | Abstained | Sent to review | Date exact | Drug exact |
|---|---:|---:|---:|---:|---:|---:|---:|
| layout | 450 | 78.0% | 5 | 80 | 394 | 90.7% | 89.6% |

## By model

| model | Images | Accuracy | Flagged predicted valid | Abstained | Sent to review | Date exact | Drug exact |
|---|---:|---:|---:|---:|---:|---:|---:|
| base | 367 | 83.4% | 5 | 13 | 311 | 96.2% | 96.2% |
| fonts | 83 | 54.2% | 0 | 67 | 83 | 66.3% | 60.2% |

## By set

| set | Images | Accuracy | Flagged predicted valid | Abstained | Sent to review | Date exact | Drug exact |
|---|---:|---:|---:|---:|---:|---:|---:|
| layouts | 450 | 78.0% | 5 | 80 | 394 | 90.7% | 89.6% |

## Per class (test)

| Class | Support | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| `valid` | 240 | 0.971 | 0.688 | 0.805 |
| `needs_clarification` | 120 | 0.567 | 0.958 | 0.712 |
| `unsafe_dose` | 45 | 0.865 | 0.711 | 0.780 |
| `expired` | 45 | 0.975 | 0.867 | 0.918 |

Confusion matrix (rows true, columns predicted):

| true \ pred | `valid` | `needs_clarification` | `unsafe_dose` | `expired` |
|---|---:|---:|---:|---:|
| `valid` | 165 | 70 | 4 | 1 |
| `needs_clarification` | 4 | 115 | 1 | 0 |
| `unsafe_dose` | 1 | 12 | 32 | 0 |
| `expired` | 0 | 6 | 0 | 39 |

## Fields (test)

| Field | Exact | Marked read | Read but wrong |
|---|---:|---:|---:|
| `drug_name` | 89.6% | 98 | 0 |
| `strength` | 80.4% | 100 | 0 |
| `dose` | 90.7% | 152 | 0 |
| `route` | 95.6% | 162 | 0 |
| `frequency` | 94.4% | 152 | 0 |
| `quantity` | 86.0% | 246 | 1 |
| `refills` | 95.6% | 421 | 0 |
| `date` | 90.7% | 376 | 6 |
| `allergies` | - | 244 | 0 |
| `prescriber` | 99.1% | 344 | 0 |
