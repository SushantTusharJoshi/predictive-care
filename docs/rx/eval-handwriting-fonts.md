# Prescription images: real handwriting fonts

Until this change the reader had only seen one font (Pillow's default, drawn with jitter or as thinned pen
strokes), so real cursive read as scribble. This adds 17 real handwriting fonts, trains the layout-free reader on
12 of them and measures it on the other 5, which nothing in training, calibration or thresholds ever sees.
Synthetic data only; the dose table is illustrative, not clinical ([rules.md](rules.md)).

Summary: the own-form fixed path is unchanged (447 of 450). On the 1000 external sheets in held-out fonts the
reader now answers 153 forms instead of 39 and gets 104 of them right instead of 10, and reads the date exactly on
28.2% instead of 1.9%; every one of the 1000 is still sent to a pharmacist's review. The price is the old layouts
test split: 76.9% instead of 79.1%, and 6 expired forms predicted `valid` instead of 1 (all 6 sent to review).
On held-out fonts a field marked "read" is wrong 4.7% of the time (72 of 1525), well above the 1% target the
floors were chosen for on validation; allergies are the worst (27 of 47).

## What was added

- Fonts: 17 `.ttf` files from google/fonts (commit in `backend/app/data/prescriptions/fonts/SOURCE.txt`), 15 under
  the SIL OFL 1.1 and 2 under Apache 2.0, with the licence texts beside them ([fonts/README.md](../../backend/app/data/prescriptions/fonts/README.md)).
  `split.json`: TEST = Kalam, JustAnotherHand, Cedarville-Cursive, HomemadeApple, ReenieBeanie; TRAIN = the other 12.
- `render.font_text`: a value written glyph by glyph in a handwriting font, each glyph jittered in size
  (1 +/- 0.06 j), angle (+/- 4 j degrees), baseline (+/- 1.5 j px) and advance (-6 j% to +3 j%), on a baseline that
  drifts up to 1.2 j% of the run, where j is the jitter level: clear 0.5, average 1.0, messy 1.8, illegible scrawl
  3.0 (`render.JITTER`). Each font is scaled so its "x" and "0" are as tall as the default font's. Inks
  (`layouts.INKS`): blue ballpoint, blue gel pen (stroke 1), pencil (grey, 80% opacity), black felt pen (stroke 1),
  black ballpoint. Our form (`render.py`) takes `font`, `jitter`, `ink`, `stroke`, `alpha`, `paper` and
  `date_text` in its render options; without them it draws exactly as before (checked: 30 own-form and 30 layouts
  test images re-rendered byte-identical, and the 450 own-form test rows are identical, see (a)).
- `layouts.py`: a "font" hand, `hand_labels` (field labels written by hand instead of printed), a `paper` override
  and two captures: `crumpled` (3 to 5 folds, finer crumple shading) and `lowlight` (light at 0.45 to 0.7, a soft
  shadow over one side, a glare spot). They draw from a second random stream, so flat, photo and perspective are
  unchanged.
- Training-font set (`layouts.build_font_labels`, `dataset.build_font_split_labels`): the layouts labels (same
  16 / 8 / 3 / 3 class plan per chunk of 30) with every value in a TRAIN font, a jitter level, an ink, one of five
  captures and, on 15%, handwritten labels. Chunks are seeded at seed + 900000 + k and split 70 / 15 / 15 by chunk.
  `train_reader.layout_training_labels` raises if a TEST font reaches its labels
  (`test_training_labels_never_hold_a_test_font`).

## Training (committed command)

```
cd backend
python -m app.ml.rx.train_reader --layouts --layout-extra 2900 --fonts --font-extra 900 --hidden 1024
python -m app.ml.rx.evaluate_layouts --fonts --fit-calibration --report /tmp/eval-layouts-fonts.md
```

8010 images (the old 2100 layouts train split + 2900 extra layouts images, both unchanged, + the 2100-image font
train split + 900 font images from chunks past the split), 8165009 windows, 70 classes, MLP 1024, 12 epochs,
1.66 MB. Wall time 32 min 48 s on the owner's Mac (14 cores, 24 GB; windows cut in 147 s, the MLP is single
threaded), including about 4 minutes when a second training run shared the machine.

Model choice, on validation only (900 images: the 450 layouts val images and the 450 font val images in TRAIN
fonts): a first run with the old size (MLP 512, 19 min 51 s) scored 56.3% on validation (layouts 74.4%, fonts
38.2%); MLP 1024 scored 58.2% (layouts 76.9%, fonts 39.6%), so MLP 1024 is shipped. No test set was scored with
the 512 model. Calibration (`reader_layout_calibration.json`): the same logistic fit on that validation split,
abstain threshold 0.50 by validation macro F1 (before: 0.45). Field-status floors chosen on the same split stay at
0.3 (fixed) and 0.9 (layout), so `classifier.READ_MIN` is unchanged. The own-form reader, its year model and its
calibration are unchanged.

## Results (each test set scored once, after training and calibration were frozen)

| Set | Images | Before | After |
|---|---:|---:|---:|
| (a) Own form, test split (fixed path) | 450 | 447 (99.3%), expired called valid 0, flagged called valid 0 | 447 (99.3%), expired called valid 0, flagged called valid 0; all 450 rows identical |
| (b) Layouts test split | 450 | 356 (79.1%), macro F1 0.810, flagged called valid 7 (expired 1), wrong and not reviewed 0, read fields right 1831 of 1844 (99.3%) | 346 (76.9%), macro F1 0.784, flagged called valid 10 (expired 6), wrong and not reviewed 0, read fields right 1866 of 1885 (99.0%) |
| Font test split, TRAIN fonts on unseen sheets | 450 | not measured | 186 (41.3%), flagged called valid 4, wrong and not reviewed 0, read fields right 800 of 813 (98.4%) |
| (c) External, held-out TEST fonts | 1000 | 307 (30.7%); answered 39, right 10 | 361 (36.1%); answered 153, right 104 |

(a) is unchanged because every own-form test image stays on the fixed path. (b) is worse: the same network now
also has to read twelve handwriting fonts. Full (b) tables: [eval-layouts.md](eval-layouts.md); by layout after
(before): discharge 74.7% (75.8%), own2 73.7% (69.7%), pad 83.5% (86.6%), table 77.8% (82.8%), tearoff 73.6%
(78.2%); by capture: flat 81.8% (86.1%), photo 80.0% (80.0%), perspective 69.9% (72.4%); by hand: printed 93.8%
(93.8%), jitter 64.3% (68.4%), pen 72.5% (75.2%). Fields exact after (before): date 87.1% (90.9%), drug 87.8%
(88.0%), strength 78.4% (78.9%), quantity 81.1% (85.8%).

## (c) External set in held-out fonts

The 1000 answer keys of the owner's `portfolio-docs/rx-gpt/prompts.jsonl` (sha256 4dfe451e...e7d), drawn by
`app.data.prescriptions.render_external`, every handwritten value in one of the 5 TEST fonts (200 sheets each,
seeded shuffle). `python -m app.ml.rx.external --dir <folder>` accepts all 1000 keys and images. The images are
not committed (722 MB); `backend/app/data/prescriptions/external_fonts_manifest.jsonl` holds every row's seed,
font, mapping, jitter, capture, paper, ink, rotation and the SHA-256 of its PNG; `--check` re-renders and compares
(40 of 40 checked here).

Mapping:

| Key | Drawn as |
|---|---|
| L0 our own form | our form (`render.py`) |
| L1 classic pad / L2 table form / L3 tear-off pad / L4 discharge sheet | `pad` / `table` / `tearoff` / `discharge` |
| L5 letterhead only, no printed labels | `own2` with every field label handwritten in the row's font (letterhead, banner and Rx printed) |
| flat_scan / phone_straight / phone_tilted / crumpled_or_folded / low_light_shadow_glare | flat / photo / perspective / crumpled / lowlight |
| clear / average / messy / illegible_scrawl | jitter 0.5 / 1.0 / 1.8 / 3.0 |

Our form has one Rx line, so L0 sheets draw the first medication only; the other layouts draw the extra lines in
the generator's wording ("1 tab"). The sig wording is the generator's (for example "once daily" for QD). The
reader scores the first line only, and every problem in these keys is on the first line.

Overall after (before): accuracy 36.1% (30.7%), abstained 847 (961), answered and right 104 of 153 (10 of 39),
flagged forms predicted `valid` 6 (0), wrong and not sent to review 0 (0), sent to review 1000 (1000). An abstained
form is answered `needs_clarification` and sent to review, so accuracy counts it right on that class; "answered and
right" is the fairer number. All 1000 sheets, L0 included, ended on the layout path: on our form in these fonts the
fixed reader's confidence never reached its threshold.

### Fields

| Field | Exact before | Exact after | Marked read (after) | Read but wrong (after) | Read but wrong, form not reviewed |
|---|---:|---:|---:|---:|---:|
| `drug_name` | 13.3% | 37.8% | 1 | 0 | 0 |
| `strength` | 6.0% | 16.3% | 1 | 0 | 0 |
| `dose` | 7.2% | 30.1% | 1 | 0 | 0 |
| `route` | 14.9% | 40.1% | 1 | 0 | 0 |
| `frequency` | 8.9% | 30.8% | 1 | 0 | 0 |
| `quantity` | 2.0% | 16.7% | 77 | 13 | 0 |
| `refills` | 41.5% | 68.0% | 590 | 20 | 0 |
| `prescriber` | 94.3% | 94.2% | 710 | 0 | 0 |
| `date` | 1.9% | 28.2% | 96 | 12 | 0 |
| `allergies` | 7.7% | 18.0% | 47 | 27 | 0 |

Fields marked read: 1525 after (1019 before), of them wrong 72 (86 before): 4.7% (8.4% before). Every form with a
wrong read field was sent to review. The floors were picked
for 99% right on TRAIN-font validation and do not carry over to unseen fonts: allergies read as short strings
("740", "tll", "NDh") and quantities missing a digit ("26" for 126) are marked read. Drug, strength, dose and
frequency are almost never marked read, so they always send the form to review.

### By layout, capture, legibility, number of medications, class and font

| layout | Images | Accuracy before / after | Answered and right before / after | Flagged predicted valid after | Wrong, not reviewed after | Date exact before / after |
|---|---:|---:|---:|---:|---:|---:|
| L0 | 293 | 29.0% / 35.2% | 3 / 35 | 3 | 0 | 2.0% / 32.1% |
| L1 | 143 | 30.1% / 40.6% | 1 / 21 | 0 | 0 | 1.4% / 26.6% |
| L2 | 132 | 34.1% / 38.6% | 2 / 17 | 0 | 0 | 1.5% / 28.0% |
| L3 | 144 | 34.0% / 41.0% | 3 / 22 | 2 | 0 | 3.5% / 37.5% |
| L4 | 149 | 32.2% / 35.6% | 1 / 9 | 1 | 0 | 2.7% / 26.8% |
| L5 | 139 | 26.6% / 26.6% | 0 / 0 | 0 | 0 | 0.0% / 13.7% |

| capture | Images | Accuracy before / after | Answered and right before / after | Flagged predicted valid after | Wrong, not reviewed after | Date exact before / after |
|---|---:|---:|---:|---:|---:|---:|
| flat_scan | 148 | 27.0% / 34.5% | 0 / 15 | 2 | 0 | 0.7% / 29.7% |
| phone_straight | 271 | 30.6% / 38.7% | 3 / 34 | 2 | 0 | 1.5% / 31.4% |
| phone_tilted | 257 | 31.5% / 36.2% | 2 / 30 | 0 | 0 | 2.7% / 29.2% |
| crumpled_or_folded | 169 | 32.5% / 35.5% | 3 / 15 | 1 | 0 | 3.0% / 27.8% |
| low_light_shadow_glare | 155 | 31.0% / 33.5% | 2 / 10 | 1 | 0 | 1.3% / 20.0% |

| legibility | Images | Accuracy before / after | Answered and right before / after | Flagged predicted valid after | Wrong, not reviewed after | Date exact before / after |
|---|---:|---:|---:|---:|---:|---:|
| clear | 312 | 28.5% / 34.6% | 5 / 34 | 2 | 0 | 2.9% / 34.0% |
| average | 385 | 29.6% / 36.4% | 2 / 50 | 3 | 0 | 1.6% / 28.6% |
| messy | 203 | 35.5% / 37.4% | 3 / 12 | 1 | 0 | 1.5% / 24.1% |
| illegible_scrawl | 100 | 32.0% / 37.0% | 0 / 8 | 0 | 0 | 1.0% / 17.0% |

| n_meds | Images | Accuracy before / after | Answered and right before / after | Flagged predicted valid after | Wrong, not reviewed after | Date exact before / after |
|---|---:|---:|---:|---:|---:|---:|
| 1 | 623 | 30.2% / 36.1% | 8 / 70 | 6 | 0 | 1.8% / 28.3% |
| 2 | 271 | 30.3% / 34.7% | 2 / 23 | 0 | 0 | 2.2% / 26.2% |
| 3 | 106 | 34.9% / 39.6% | 0 / 11 | 0 | 0 | 1.9% / 33.0% |

| True class (problem) | Images | Accuracy before / after | Answered and right before / after | Flagged predicted valid after | Wrong, not reviewed after |
|---|---:|---:|---:|---:|---:|
| valid | 389 | 0.0% / 8.2% | 0 / 32 | - | 0 |
| needs_clarification, all | 304 | 98.4% / 96.7% | 2 / 37 | 5 | 0 |
| (allergy_conflict) | 45 | 97.8% / 95.6% | 0 / 6 | 2 | 0 |
| (future_date) | 110 | 98.2% / 96.4% | 2 / 12 | 0 | 0 |
| (illegible_dose) | 48 | 100.0% / 97.9% | 0 / 8 | 1 | 0 |
| (missing_strength) | 47 | 97.9% / 100.0% | 0 / 6 | 0 | 0 |
| (off_catalogue_drug) | 54 | 98.1% / 94.4% | 0 / 5 | 2 | 0 |
| unsafe_dose | 163 | 0.6% / 8.0% | 1 / 13 | 0 | 0 |
| expired | 144 | 4.9% / 15.3% | 7 / 22 | 1 | 0 |

| Font (held out) | Images | Accuracy before / after | Answered and right before / after | Flagged predicted valid after | Wrong, not reviewed after | Date exact before / after |
|---|---:|---:|---:|---:|---:|---:|
| Kalam (print-like) | 200 | 29.0% / 56.5% | 10 / 85 | 5 | 0 | 5.0% / 69.0% |
| ReenieBeanie (scrawl) | 200 | 31.0% / 31.0% | 0 / 9 | 0 | 0 | 3.0% / 45.5% |
| Cedarville-Cursive (cursive) | 200 | 40.0% / 39.5% | 0 / 10 | 1 | 0 | 1.5% / 24.5% |
| JustAnotherHand (narrow) | 200 | 29.0% / 29.0% | 0 / 0 | 0 | 0 | 0.0% / 0.0% |
| HomemadeApple (messy cursive) | 200 | 24.5% / 24.5% | 0 / 0 | 0 | 0 | 0.0% / 2.0% |

Kalam, the most print-like hand, carries most of the gain; JustAnotherHand and HomemadeApple are still not read
at all. L5 (no printed labels) answers nothing, as before: handwritten label words are not found reliably.

### Future-dated forms (110)

| | Before | After |
|---|---:|---:|
| Predicted `needs_clarification` | 108 | 106 |
| Predicted `valid` | 0 | 0 |
| Date read exactly | 1 | 15 |
| Read as a date after the reference date | 10 | 29 |
| Sent to review | 110 | 110 |
| Other forms read as future-dated | 4 | 7 |

No future-dated form is answered `valid`; the 4 not answered `needs_clarification` were answered `expired` (the date misread as an
older one) and sent to review.

## (d) The owner's two photos (smoke test only; never trained on, not committed)

Read with the committed models after this change; the result is the same as before, field for field.

| Field (what the paper shows) | Photo A, our form, crumpled, cursive (2.webp) | Photo B, other clinic, pink (3.webp) |
|---|---|---|
| Path | fixed | layout |
| Prescriber (A: printed Dr. Avery Placeholder, MD; B: signature only) | read, right (0.94) | unreadable |
| Date (A: 10/28/2028; B: 10/28/2026) | unreadable | unreadable |
| Drug, strength, dose, frequency (scrawl on both) | unreadable | unreadable |
| Quantity (scrawl) | unreadable | unreadable |
| Refills (A: 0) | unreadable | unreadable |
| Allergies (A: none written; B: a slashed zero) | unreadable ("1~") | unreadable |
| Answer | needs_clarification, confidence 0%, abstained, review | needs_clarification, confidence 0%, abstained, review |

Neither photo shows a made-up value, and neither date is read yet.

## Commands (from backend/, Python 3.12+, `pip install -r requirements.txt -r app/ml/rx/requirements.txt`)

```
# (a) own form
python -m app.ml.rx.evaluate_trained --use-committed --total 3000 --out /tmp/rx --report /tmp/eval-trained.md --json /tmp/eval-trained.json
# (b) layouts test split, committed weights and calibration
python -m app.ml.rx.evaluate_layouts --use-committed --total 3000 --out /tmp/rx-layouts --report ../docs/rx/eval-layouts.md --json /tmp/eval-layouts.json
# training-font test split (and the calibration fit, with --fit-calibration)
python -m app.ml.rx.evaluate_layouts --fonts --total 3000 --out /tmp/rx-layouts --report /tmp/eval-layouts-fonts.md
# (c) external set in held-out fonts
python -m app.data.prescriptions.render_external --prompts <portfolio-docs/rx-gpt/prompts.jsonl> --out /tmp/rx-ext
python -m app.data.prescriptions.render_external --prompts <prompts.jsonl> --out /tmp/rx-ext-check --check --limit 40
python -m app.ml.rx.external --dir /tmp/rx-ext --score --report /tmp/eval-external.md --json /tmp/eval-external.json
```

The "before" numbers come from the same commands on main (9520649) with the earlier `reader_layout.npz` and
`reader_layout_calibration.json`; the external "before" used the same 1000 rendered images. Pillow 13.0.0,
scikit-learn 1.9.1 and numpy 2.5.5, as pinned.

## Limits and next steps

- The old layouts set lost 2.2 points and gained five expired forms answered `valid` (all sent to review). Keeping
  the earlier layout model for sheets it reads confidently, or a larger network, are the next things to try; both
  must be chosen on validation.
- On unseen fonts the "read" status is too trusting for allergies, quantity and date. A floor fitted per field, or
  an allergy value that must match known allergy words, would need a new validation split in held-out-style fonts;
  it was not tuned here because the external set is the test.
- JustAnotherHand and HomemadeApple, and handwritten labels (L5), are still not read.
- The fonts are still drawn glyph by glyph: joins between cursive letters come only from the font's own shapes.
