# Prescription images: other layouts and photo captures

The routed local classifier (fixed rows for our own form, rows found by their printed labels otherwise; `classifier.read_routed`) on the generated layouts set (`app/data/prescriptions/layouts.py`): five fictional layouts, three capture types, three handwriting styles. On the layout path main's layouts-only network (`reader_layout_base.npz`) answers the sheets it is sure of by main's own calibration, the network trained with handwriting fonts (`reader_layout.npz`) the rest. Synthetic data only; the dose table is illustrative, not clinical. Calibration and field-status floors fitted on validation, test scored once.

Test: 450 images. accuracy 72.4%, macro F1 0.779, flagged forms predicted `valid` 0 (expired 0), answered 334 (right 290), wrong and not sent to review 0, fields marked read 2226, of them wrong 6 (0.3%). Sent to review: 394.

Validation: 450 images. accuracy 73.6%, macro F1 0.774, flagged forms predicted `valid` 7 (expired 2), answered 341 (right 298), wrong and not sent to review 0, fields marked read 2173, of them wrong 8 (0.4%).

Abstain thresholds: fonts network 0.40 (fitted on validation), base network 0.45 (main's). Field-status floors, alone / when both networks read the same value:

| Field | Base network | Fonts network |
|---|---:|---:|
| `drug_name` | 0.9 / 0.9 | 0.9 / 0.7 |
| `strength` | 0.9 / 0.9 | 0.7 / 0.3 |
| `dose` | 0.9 / 0.9 | 0.8 / 0.4 |
| `route` | 0.9 / 0.9 | 0.3 / 0.3 |
| `frequency` | 0.9 / 0.9 | 0.7 / 0.5 |
| `quantity` | 0.9 / 0.9 | 0.6 / 0.3 |
| `refills` | 0.99 / 0.9 | 0.99 / 0.95 |
| `date` | 0.97 / 0.9 | 0.95 / 0.3 |
| `allergies` | 0.9 / 0.9 | 0.4 / 0.3 |
| `prescriber` | 0.9 / 0.9 | 0.3 / 0.3 |

## By layout

| layout | Images | Accuracy | Flagged predicted valid | Abstained | Sent to review | Date exact | Drug exact |
|---|---:|---:|---:|---:|---:|---:|---:|
| discharge | 91 | 68.1% | 0 | 30 | 82 | 94.5% | 79.1% |
| own2 | 76 | 67.1% | 0 | 16 | 68 | 90.8% | 89.5% |
| pad | 97 | 76.3% | 0 | 22 | 86 | 96.9% | 94.8% |
| table | 99 | 76.8% | 0 | 28 | 81 | 85.9% | 89.9% |
| tearoff | 87 | 72.4% | 0 | 20 | 77 | 93.1% | 94.3% |

## By capture

| capture | Images | Accuracy | Flagged predicted valid | Abstained | Sent to review | Date exact | Drug exact |
|---|---:|---:|---:|---:|---:|---:|---:|
| flat | 137 | 80.3% | 0 | 20 | 114 | 97.1% | 95.6% |
| perspective | 163 | 68.7% | 0 | 54 | 151 | 89.0% | 86.5% |
| photo | 150 | 69.3% | 0 | 42 | 129 | 91.3% | 87.3% |

## By hand

| hand | Images | Accuracy | Flagged predicted valid | Abstained | Sent to review | Date exact | Drug exact |
|---|---:|---:|---:|---:|---:|---:|---:|
| jitter | 98 | 63.3% | 0 | 28 | 98 | 87.8% | 88.8% |
| pen | 222 | 64.0% | 0 | 70 | 222 | 91.0% | 87.4% |
| printed | 130 | 93.8% | 0 | 18 | 74 | 97.7% | 93.8% |

## By path

| path | Images | Accuracy | Flagged predicted valid | Abstained | Sent to review | Date exact | Drug exact |
|---|---:|---:|---:|---:|---:|---:|---:|
| layout | 450 | 72.4% | 0 | 116 | 394 | 92.2% | 89.6% |

## By model

| model | Images | Accuracy | Flagged predicted valid | Abstained | Sent to review | Date exact | Drug exact |
|---|---:|---:|---:|---:|---:|---:|---:|
| base | 367 | 76.0% | 0 | 49 | 311 | 96.2% | 96.2% |
| fonts | 83 | 56.6% | 0 | 67 | 83 | 74.7% | 60.2% |

## By set

| set | Images | Accuracy | Flagged predicted valid | Abstained | Sent to review | Date exact | Drug exact |
|---|---:|---:|---:|---:|---:|---:|---:|
| layouts | 450 | 72.4% | 0 | 116 | 394 | 92.2% | 89.6% |

## Per class (test)

| Class | Support | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| `valid` | 240 | 1.000 | 0.554 | 0.713 |
| `needs_clarification` | 120 | 0.502 | 1.000 | 0.669 |
| `unsafe_dose` | 45 | 0.889 | 0.711 | 0.790 |
| `expired` | 45 | 0.976 | 0.911 | 0.943 |

Confusion matrix (rows true, columns predicted):

| true \ pred | `valid` | `needs_clarification` | `unsafe_dose` | `expired` |
|---|---:|---:|---:|---:|
| `valid` | 133 | 102 | 4 | 1 |
| `needs_clarification` | 0 | 120 | 0 | 0 |
| `unsafe_dose` | 0 | 13 | 32 | 0 |
| `expired` | 0 | 4 | 0 | 41 |

## Fields (test)

| Field | Exact | Marked read | Read but wrong |
|---|---:|---:|---:|
| `drug_name` | 89.6% | 104 | 0 |
| `strength` | 79.6% | 110 | 0 |
| `dose` | 91.1% | 145 | 0 |
| `route` | 95.8% | 161 | 0 |
| `frequency` | 94.7% | 141 | 0 |
| `quantity` | 85.3% | 248 | 1 |
| `refills` | 95.1% | 414 | 0 |
| `date` | 92.2% | 318 | 4 |
| `allergies` | - | 241 | 1 |
| `prescriber` | 98.9% | 344 | 0 |
