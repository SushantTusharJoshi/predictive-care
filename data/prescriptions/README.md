# Synthetic prescription images

SYNTHETIC - NOT A VALID PRESCRIPTION. Every image carries that banner, a watermark and a footer. No real patients,
prescribers, NPI or DEA numbers: patient pseudonyms, drug names, dosages, frequencies, route and supply days come
from the app's synthetic catalogue (`backend/app/data/ingest_synthea.py`, read with `ast`), prescribers and the clinic
are invented, and IDs use a `SYN-` prefix that matches no real format. Used by the local reader and rules
classifier and its evals ([docs/rx/](../../docs/rx/)); an Amazon Nova classifier is planned but not wired yet.

## What is here

| Path | Content |
|---|---|
| `images/rx_NNN.png` | 1200x900 PNG |
| `labels/rx_NNN.json` | Ground truth for one image |
| `manifest.jsonl` | One label per line, same content as `labels/` |

The full set is 60 images (46 valid, 8 needs_clarification, 3 unsafe_dose, 3 expired), but at 42 MB it is over the
25 MB budget, so 15 picked images are committed (7.9 MB): 8 valid, 3 needs_clarification (one of each problem type),
2 unsafe_dose, 2 expired, covering every render variation. The manifest lists only the committed images.

## Classes

Labels are judged against a fixed reference date, `2026-11-01` (`reference_date` in each label).

| Class | Problem in the image | Rule |
|---|---|---|
| `valid` | none | All fields legible, daily dose within the drug's plausible maximum, written within 365 days |
| `needs_clarification` | `illegible_dose`, `missing_strength`, `allergy_conflict` | Dose scribbled out, strength absent, or the allergy line names the drug's class |
| `unsafe_dose` | `dose_above_max` | Tablets x strength x times per day above `max_daily_mg` (table in `spec.py`) |
| `expired` | `expired_date` | Written more than 365 days before the reference date |

The plausibility table (tablet strengths and daily maxima per drug) is a labelling rule for synthetic data, not
clinical guidance.

## Label fields

`fields` is what a reader can extract from the image: `drug_name`, `strength`, `dose`, `route`, `frequency`,
`quantity`, `refills`, `prescriber`, `date`. A field that is illegible or missing on the image is `null` there, and its
real value is in `true_values`. `frequency` and `route` use the catalogue codes (`once_daily`, `twice_daily`, `oral`)
while the image may print `BID`, `PO` or `by mouth`; `date` is ISO while the image uses one of three formats.
`render` records the variations: `style` (printed, or handwriting-style: Pillow's bundled Aileron drawn glyph by glyph
with seeded jitter, no downloaded fonts), rotation, blur, noise, low contrast, stamp and a crossed-out quantity
(the corrected quantity is the label).

## How a Nova eval will score it

- Extraction: exact match per field against `fields`, after lowercasing and collapsing whitespace; `null` must be
  returned as `null`. Report accuracy per field and the share of images with all nine fields right. The prompt
  should give the allowed `frequency` and `route` codes and ask for an ISO date.
- Classification: the model returns one of the four classes, given the reference date. Report accuracy per class
  (recall within each class) and overall accuracy; with this few problem images, show the counts next to each rate.

## Regenerate

Deterministic: fixed seed `20261128`, fixed reference date, render randomness seeded from the seed and image id.
Same seed gives the same labels; with the same Pillow version (13.0.0 here) the same PNG bytes.

```bash
cd backend
pip install pillow
python -m app.data.prescriptions.generate --samples 15           # the committed set
python -m app.data.prescriptions.generate --out /tmp/rx-full     # all 60 images (42 MB)
python -m app.data.prescriptions.generate --labels-only --out /tmp/rx-labels   # labels only, no Pillow
```

`backend/tests/test_prescription_images.py` checks that the labels are deterministic, follow the class rules, use
catalogue values, and that every committed image has a label and a manifest row.
