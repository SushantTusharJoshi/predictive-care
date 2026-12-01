# Prescription images: real handwriting fonts

Until this change the reader had only seen one font (Pillow's default, drawn with jitter or as thinned pen
strokes), so real cursive read as scribble. This adds 17 real handwriting fonts, trains a layout-free network on
12 of them and measures it on the other 5, which nothing in training, calibration, floors or gates ever sees.
Synthetic data only; the dose table is illustrative, not clinical ([rules.md](rules.md)).

The change came in two versions. The first trained the fonts network and used it alone on the layout path: it read
the held-out fonts much better, but lost 2.2 points on the old layouts test split, answered 6 expired forms
`valid` there, and on held-out fonts a field marked "read" was wrong 4.7% of the time. The second version (now)
keeps main's layouts-only network for the sheets main answered, uses the fonts network for the rest, checks every
value for plausibility, fits per-field floors on new validation data, and lets a `valid` answer stand on the
layout path only when its date is marked read. Every choice was made on validation; each test set was scored once
after everything was frozen.

## Summary

| Set | main | PR first version | PR now |
|---|---|---|---|
| (a) Own form test, 450 | 447 (99.3%), expired called valid 0, flagged called valid 0 | the same, all 450 rows identical | the same, all 450 rows identical |
| (b) Layouts test, 450 | 356 (79.1%), flagged called valid 7 (expired 1), wrong and not reviewed 0 | 346 (76.9%), flagged called valid 10 (expired 6), wrong and not reviewed 0 | 351 (78.0%), flagged called valid 5 (expired 0), wrong and not reviewed 0 |
| (c) External, 5 held-out fonts, 1000 | 30.7%, answered 39, right 10; read but wrong 86 of 1019 (8.4%) | 36.1%, answered 153, right 104, flagged called valid 6; read but wrong 72 of 1525 (4.7%) | 32.8%, answered 140, right 69, flagged called valid 0; read but wrong 22 of 1870 (1.2%) |
| Validation: layouts val split, 450 | 80.0%, flagged called valid 14 (expired 3), wrong and not reviewed 0 | 76.9%, flagged called valid 15 (expired 5), wrong and not reviewed 0 | 79.3%, flagged called valid 11 (expired 3), wrong and not reviewed 0 |
| Validation: external twin in TRAIN fonts, 1000 | 28.0%, answered 44, right 15; read but wrong 11.8% | 41.0%, answered 417, right 256, flagged called valid 20, wrong and not reviewed 1; read but wrong 3.1% | 34.8%, answered 363, right 190, flagged called valid 1, wrong and not reviewed 0; read but wrong 0.1% (3 of 2932) |
| Owner's two photos (smoke test) | no made-up value, both abstain | the same, field for field | the same, field for field |

Targets: (a) held. (b): at most 1 expired and at most 7 flagged forms called valid, met (0 and 5); accuracy 78.0%,
1.1 points under main's 79.1% (the ideal was at least 79.1%). Wrong and not reviewed stays 0 on every set. (c):
most of the gain kept (69 answered and right against main's 10 and the first version's 104; no flagged form called
valid, the first version had 6). Wrong-but-read on held-out fonts: 1.2%, not the 1% target; 18 of the 22 are
refills, 17 of those in JustAnotherHand and HomemadeApple, the two fonts the reader otherwise hardly reads (below).
Without the refills field it would be 4 of 1308 (0.3%). Nothing was tuned on the test set to close that gap.

## What was added (first version)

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

## Second version: what changed

- Two layout networks (`classifier.read_routed`). Main's layouts-only network is back as
  `reader_layout_base.npz`, byte for byte (sha1 173cf310...1ff6), with main's calibration as
  `reader_layout_base_calibration.json` (threshold 0.45). `reader_layout.npz` is the fonts network of the first
  version, unchanged. On the layout path the page is cut into phrases once (`layout.prepare_page`) and read by
  both; the base network's reading is used when it finds the form and main's calibration would answer it (the
  sheets main answered), the fonts network's otherwise. Each reading keeps the other network's fields.
- The fonts network's calibration (`reader_layout_calibration.json`) is refitted on the validation sheets it
  reads (1032 sheets of the layouts validation split and the external twin): the same logistic fit, threshold 0.35
  by validation macro F1.
- Plausibility checks (`classifier.plausible`, domain rules, not fitted): an allergy note must be NKDA / NKA /
  none or a known drug, drug class or allergen; a strength one of the drug's catalogue strengths; a tablet count 1
  to 12; the quantity exactly tablets x times a day x a common days supply (7, 10, 14, 30, 60 or 90, as the spec
  computes it, no tolerance); refills 0 to 11; the drug, frequency, route and prescriber catalogue values and the
  date a real date. A value that fails is "unsure".
- Per-network, per-field floors (`reader_layout_floors.json`): a floor alone and a lower one for a value both
  networks read the same way.
- Date gate (`classifier.date_gate`): on the layout path a `valid` answer needs the date marked read; otherwise
  the form abstains (needs_clarification, "the date was not read clearly enough to call the prescription valid")
  and goes to review. Our own form keeps its date re-read, validated before ([reader.md](reader.md)): on the
  own-form validation split the gate would have turned 9 right `valid` answers of 10 into abstentions, so it is
  not applied to the fixed path.
- `classifier.answer` runs decide, the field status and the gate in one place, for the API and every evaluation.

## Validation set mirroring (c) (`app/data/prescriptions/external_val.py`)

1000 new answer keys from the owner's prompt generator, ported line for line (with the owner's seed 20261130 the
port reproduces all 1000 keys of prompts.jsonl exactly), run with a new seed (31000000): no key equals an owner key.
They are drawn with render_external's mapping (layouts L0 to L5, captures, legibility jitter, papers, inks), every
handwritten value in one of the 12 TRAIN fonts, each used equally often, drawing seeds 31000000 + i, clear of every
other set. `external_val_manifest.jsonl` holds each row's plan and PNG SHA-256 (`--check` re-renders and compares).
Spread: L0 287, L1 147, L2 145, L3 142, L4 136, L5 143; valid 392, needs_clarification 178 plus 98 future-dated,
unsafe_dose 175, expired 157. With the layouts validation split it is the whole validation set; the owner's 1000
keys, their images and the two photos were never used for any choice.

## Choices, on validation only

Model, read on the layouts validation split and the twin, each option with a calibration fitted on that
validation set:

| Layout path reading | Layouts val accuracy | Flagged / expired called valid | Twin accuracy | Twin answered and right |
|---|---:|---:|---:|---:|
| Base network alone (main's) | 80.0% | 14 / 3 | 28.0% | 15 |
| Fonts network alone (first version) | 76.9% | 15 / 5 | 41.6% | 266 |
| Mean of both networks' probabilities, 50 / 50 | 82.7% | 13 / 5 | 35.2% | 164 |
| Mean, 30 / 70 | 80.0% | 14 / 6 | 40.2% | 254 |
| Mean, 15 / 85 | 78.0% | 13 / 5 | 41.8% | 270 |
| Base network when main's calibration answers, else fonts | 82.4% | 15 / 4 | 40.1% | 252 |

The routing (last row) is kept: second-best layouts accuracy, close to the fonts network on the twin, and main's
answers stay where main was sure. No option met the expired and flagged targets on its own; the gate and floors
below do. A larger network was not trained: the routing already keeps main's network where it is strong.

Floors (`python -m app.ml.rx.evaluate_layouts --xval <twin folder> --fit-calibration --fit-floors --fit-only`):

1. Every field but the date, per network: the lowest floor alone, then the lowest floor for a value both networks
   read the same way, of 0.3 to 0.995 (or never), at which at least 99.5% of the fields marked read are right on
   each validation set. 99.5% is half the 1% goal, a margin because the validation fonts were seen in training.
   On the base network's sheets no floor goes under main's 0.9 (main's validated floor), so they keep main's review
   behaviour.
2. The date decides whether `valid` stands, so both networks' date floors are chosen with the answers: of 8281
   pairs, those whose gated layouts validation answers call at most 14 flagged forms and 3 expired ones valid
   (main's validation counts) and keep every validation set's wrong-but-read share at or under 0.5%; then the
   highest layouts validation accuracy, then the fewest wrong fields marked read.
3. No validation sheet may be answered wrong without a review: floors are raised until none is. With step 1's 0.9
   bound nothing needed raising; without it 4 base-network sheets slipped through (three dates misread by a year,
   two of them read the same way by both networks, and one frequency), which is why the bound is there.

| Field | Base network, alone / both agree | Fonts network, alone / both agree |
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

Resulting validation numbers, frozen before any test set was read: layouts split 79.3%, flagged called valid 11
(expired 3), wrong and not reviewed 0, fields marked read 2234, wrong 11 (0.5%); twin 34.8%, answered 363, right
190, flagged called valid 1, wrong and not reviewed 0, fields marked read 2932, wrong 3 (0.1%). The twin scored
through `app.ml.rx.external` (the API's classifier) gives the same numbers as the fit.

## Training the fonts network (first version, unchanged)

```
cd backend
python -m app.ml.rx.train_reader --layouts --layout-extra 2900 --fonts --font-extra 900 --hidden 1024
```

8010 images (the old 2100 layouts train split + 2900 extra layouts images, both unchanged, + the 2100-image font
train split + 900 font images from chunks past the split), 8165009 windows, 70 classes, MLP 1024, 12 epochs,
1.66 MB. Wall time 32 min 48 s on the owner's Mac (14 cores, 24 GB; windows cut in 147 s, the MLP is single
threaded), including about 4 minutes when a second training run shared the machine.

Model choice, on validation only (900 images: the 450 layouts val images and the 450 font val images in TRAIN
fonts): a first run with the old size (MLP 512, 19 min 51 s) scored 56.3% on validation (layouts 74.4%, fonts
38.2%); MLP 1024 scored 58.2% (layouts 76.9%, fonts 39.6%), so MLP 1024 is shipped. No test set was scored with
the 512 model. Its first calibration (threshold 0.50) and floors (0.9) are replaced in the second version. The
own-form reader, its year model and its calibration are unchanged.

## (b) Layouts test split (each version scored once)

| | main | PR first version | PR now |
|---|---:|---:|---:|
| Accuracy | 79.1% | 76.9% | 78.0% |
| Macro F1 | 0.810 | 0.784 | 0.804 |
| Flagged called valid (expired) | 7 (1) | 10 (6) | 5 (0) |
| Answered (right) | 367 (317) | 359 (310) | 370 (320) |
| Wrong and not sent to review | 0 | 0 | 0 |
| Sent to review | 394 | 387 | 394 |
| Nine scored fields marked read, wrong | 13 of 1844 (0.7%) | 19 of 1885 (1.0%) | 7 of 2051 (0.3%) |

By layout (accuracy main / first / now): discharge 75.8% / 74.7% / 75.8%, own2 69.7% / 73.7% / 67.1%, pad 86.6% /
83.5% / 84.5%, table 82.8% / 77.8% / 81.8%, tearoff 78.2% / 73.6% / 78.2%. By capture: flat 86.1% / 81.8% / 84.7%,
photo 80.0% / 80.0% / 77.3%, perspective 72.4% / 69.9% / 73.0%. By hand: printed 93.8% / 93.8% / 93.8%, jitter
68.4% / 64.3% / 67.3%, pen 75.2% / 72.5% / 73.4%. By network now: base 367 sheets (83.4%, 5 flagged called valid),
fonts 83 (54.2%, 0). Fields exact main / first / now: date 90.9% / 87.1% / 90.7%, drug 88.0% / 87.8% / 89.6%,
strength 78.9% / 78.4% / 80.4%, quantity 85.8% / 81.1% / 86.0%.

Per field, marked read and read but wrong (main / first / now): drug 101, 0 / 108, 0 / 98, 0; strength 95, 1 /
101, 0 / 100, 0; dose 114, 0 / 125, 0 / 152, 0; route 114, 0 / 126, 0 / 162, 0; frequency 114, 0 / 126, 0 / 152, 0;
quantity 269, 5 / 244, 8 / 246, 1; refills 424, 4 / 419, 2 / 421, 0; prescriber 311, 0 / 348, 0 / 344, 0; date
302, 3 / 288, 9 / 376, 6; allergies (not scored before) 244, 0 now. Full tables: [eval-layouts.md](eval-layouts.md).

Font test split (TRAIN fonts on unseen sheets, 450): first version 186 right (41.3%), flagged called valid 4, read
fields right 800 of 813; now 141 (31.3%), answered 139 (62 right), flagged called valid 0, wrong and not reviewed
0, fields marked read 1228, wrong 2 (0.2%).

## (c) External set in held-out fonts

The 1000 answer keys of the owner's `portfolio-docs/rx-gpt/prompts.jsonl` (sha256 4dfe451e...e7d), drawn by
`app.data.prescriptions.render_external`, every handwritten value in one of the 5 TEST fonts (200 sheets each,
seeded shuffle). The images are not committed (722 MB); `backend/app/data/prescriptions/external_fonts_manifest.jsonl`
holds every row's seed, font, mapping, jitter, capture, paper, ink, rotation and PNG SHA-256; `--check` re-renders
and compares (40 of 40 checked again in this version).

| Key | Drawn as |
|---|---|
| L0 our own form | our form (`render.py`) |
| L1 classic pad / L2 table form / L3 tear-off pad / L4 discharge sheet | `pad` / `table` / `tearoff` / `discharge` |
| L5 letterhead only, no printed labels | `own2` with every field label handwritten in the row's font (letterhead, banner and Rx printed) |
| flat_scan / phone_straight / phone_tilted / crumpled_or_folded / low_light_shadow_glare | flat / photo / perspective / crumpled / lowlight |
| clear / average / messy / illegible_scrawl | jitter 0.5 / 1.0 / 1.8 / 3.0 |

Our form has one Rx line, so L0 sheets draw the first medication only; the other layouts draw the extra lines in
the generator's wording ("1 tab"). The reader scores the first line only, and every problem in these keys is on the
first line. An abstained form is answered `needs_clarification` and sent to review, so accuracy counts it right on
that class; "answered and right" is the fairer number. All 1000 sheets ended on the layout path (961 read by the
fonts network, 39 by the base network); every one was sent to review in all three versions.

Overall main / first / now: accuracy 30.7% / 36.1% / 32.8%, answered 39 / 153 / 140, answered and right 10 / 104 /
69, flagged called valid 0 / 6 / 0, wrong and not sent to review 0 / 0 / 0, date exact 1.9% / 28.2% / 25.3%.

### Fields

| Field | Exact main / first / now | Marked read, read but wrong: main | first | now |
|---|---:|---:|---:|---:|
| `drug_name` | 13.3% / 37.8% / 37.7% | 0, 0 | 1, 0 | 2, 0 |
| `strength` | 6.0% / 16.3% / 13.5% | 0, 0 | 1, 0 | 1, 0 |
| `dose` | 7.2% / 30.1% / 27.9% | 0, 0 | 1, 0 | 12, 0 |
| `route` | 14.9% / 40.1% / 40.1% | 0, 0 | 1, 0 | 214, 0 |
| `frequency` | 8.9% / 30.8% / 30.2% | 0, 0 | 1, 0 | 25, 0 |
| `quantity` | 2.0% / 16.7% / 13.4% | 18, 7 | 77, 13 | 5, 0 |
| `refills` | 41.5% / 68.0% / 67.0% | 378, 63 | 590, 20 | 562, 18 |
| `prescriber` | 94.3% / 94.2% / 94.2% | 597, 0 | 710, 0 | 913, 0 |
| `date` | 1.9% / 28.2% / 25.3% | 1, 1 | 96, 12 | 16, 3 |
| `allergies` | 7.7% / 18.0% / 16.8% | 25, 15 | 47, 27 | 120, 1 |
| All fields | | 1019, 86 (8.4%) | 1525, 72 (4.7%) | 1870, 22 (1.2%) |

Read after the test was scored, only to describe it: of the 18 refills read wrong, 13 are in JustAnotherHand, 4 in
HomemadeApple and 1 in ReenieBeanie. Refills have no cross-check besides the 0 to 11 range, so one digit misread as
another passes. The allergy vocabulary removed the garbage allergy reads (27 wrong of 47 before, 1 of 120 now) and
the quantity check the quantity misreads (13 of 77 before, 0 of 5 now). The date is marked read on few sheets (16),
so few `valid` answers stand: 2 of 389 valid forms are answered (32 in the first version). That is the cost of the
date gate on held-out fonts.

### By layout, capture, legibility, number of medications, font and class

| layout | Images | Accuracy main / first / now | Answered and right main / first / now | Flagged predicted valid first / now | Read but wrong / marked read, first / now |
|---|---:|---:|---:|---:|---:|
| L0 | 293 | 29.0% / 35.2% / 31.7% | 3 / 35 / 23 | 3 / 0 | 19 of 501 / 6 of 609 |
| L1 | 143 | 30.1% / 40.6% / 33.6% | 1 / 21 / 12 | 0 / 0 | 9 of 222 / 4 of 281 |
| L2 | 132 | 34.1% / 38.6% / 36.4% | 2 / 17 / 14 | 0 / 0 | 11 of 173 / 5 of 237 |
| L3 | 144 | 34.0% / 41.0% / 37.5% | 3 / 22 / 15 | 2 / 0 | 9 of 254 / 1 of 305 |
| L4 | 149 | 32.2% / 35.6% / 32.2% | 1 / 9 / 5 | 1 / 0 | 20 of 236 / 6 of 281 |
| L5 | 139 | 26.6% / 26.6% / 26.6% | 0 / 0 / 0 | 0 / 0 | 4 of 139 / 0 of 157 |

| capture | Images | Accuracy main / first / now | Answered and right main / first / now | Flagged predicted valid first / now | Read but wrong / marked read, first / now |
|---|---:|---:|---:|---:|---:|
| crumpled_or_folded | 169 | 32.5% / 35.5% / 33.1% | 3 / 15 / 10 | 1 / 0 | 16 of 250 / 0 of 306 |
| flat_scan | 148 | 27.0% / 34.5% / 31.1% | 0 / 15 / 9 | 2 / 0 | 16 of 295 / 6 of 322 |
| low_light_shadow_glare | 155 | 31.0% / 33.5% / 32.3% | 2 / 10 / 7 | 1 / 0 | 6 of 127 / 1 of 173 |
| phone_straight | 271 | 30.6% / 38.7% / 33.2% | 3 / 34 / 19 | 2 / 0 | 19 of 461 / 6 of 556 |
| phone_tilted | 257 | 31.5% / 36.2% / 33.5% | 2 / 30 / 24 | 0 / 0 | 15 of 392 / 9 of 513 |

| legibility | Images | Accuracy main / first / now | Answered and right main / first / now | Flagged predicted valid first / now | Read but wrong / marked read, first / now |
|---|---:|---:|---:|---:|---:|
| average | 385 | 29.6% / 36.4% / 31.2% | 2 / 50 / 29 | 3 / 0 | 31 of 604 / 8 of 728 |
| clear | 312 | 28.5% / 34.6% / 31.4% | 5 / 34 / 22 | 2 / 0 | 21 of 502 / 6 of 606 |
| illegible_scrawl | 100 | 32.0% / 37.0% / 35.0% | 0 / 8 / 6 | 0 / 0 | 5 of 138 / 1 of 189 |
| messy | 203 | 35.5% / 37.4% / 36.9% | 3 / 12 / 12 | 1 / 0 | 15 of 281 / 7 of 347 |

| n_meds | Images | Accuracy main / first / now | Answered and right main / first / now | Flagged predicted valid first / now | Read but wrong / marked read, first / now |
|---|---:|---:|---:|---:|---:|
| 1 | 623 | 30.2% / 36.1% / 33.4% | 8 / 70 / 49 | 6 / 0 | 46 of 953 / 14 of 1151 |
| 2 | 271 | 30.3% / 34.7% / 30.6% | 2 / 23 / 14 | 0 / 0 | 21 of 404 / 6 of 507 |
| 3 | 106 | 34.9% / 39.6% / 34.9% | 0 / 11 / 6 | 0 / 0 | 5 of 168 / 2 of 212 |

| font | Images | Accuracy main / first / now | Answered and right main / first / now | Flagged predicted valid first / now | Read but wrong / marked read, first / now |
|---|---:|---:|---:|---:|---:|
| Kalam (print-like) | 200 | 29.0% / 56.5% / 40.0% | 10 / 85 / 49 | 5 / 0 | 11 of 426 / 1 of 501 |
| ReenieBeanie (scrawl) | 200 | 31.0% / 31.0% / 31.0% | 0 / 9 / 9 | 0 / 0 | 17 of 299 / 2 of 360 |
| Cedarville-Cursive (cursive) | 200 | 40.0% / 39.5% / 39.5% | 0 / 10 / 11 | 1 / 0 | 14 of 305 / 1 of 357 |
| JustAnotherHand (narrow) | 200 | 29.0% / 29.0% / 29.0% | 0 / 0 / 0 | 0 / 0 | 20 of 261 / 14 of 330 |
| HomemadeApple (messy cursive) | 200 | 24.5% / 24.5% / 24.5% | 0 / 0 / 0 | 0 / 0 | 10 of 234 / 4 of 322 |

| True class (problem) | Images | Accuracy main / first / now | Answered and right main / first / now | Flagged predicted valid first / now |
|---|---:|---:|---:|---:|
| valid | 389 | 0.0% / 8.2% / 0.5% | 0 / 32 / 2 | 0 / 0 |
| needs_clarification | 304 | 98.4% / 96.7% / 97.0% | 2 / 37 / 36 | 5 / 0 |
| (allergy_conflict) | 45 | 97.8% / 95.6% / 97.8% | 0 / 6 / 7 | 2 / 0 |
| (future_date) | 110 | 98.2% / 96.4% / 94.5% | 2 / 12 / 11 | 0 / 0 |
| (illegible_dose) | 48 | 100.0% / 97.9% / 100.0% | 0 / 8 / 8 | 1 / 0 |
| (missing_strength) | 47 | 97.9% / 100.0% / 97.9% | 0 / 6 / 5 | 0 / 0 |
| (off_catalogue_drug) | 54 | 98.1% / 94.4% / 98.1% | 0 / 5 / 5 | 2 / 0 |
| unsafe_dose | 163 | 0.6% / 8.0% / 5.5% | 1 / 13 / 9 | 0 / 0 |
| expired | 144 | 4.9% / 15.3% / 15.3% | 7 / 22 / 22 | 1 / 0 |

L5 (no printed labels) answers nothing, as before: handwritten label words are not found reliably. JustAnotherHand
and HomemadeApple are still not read.

### Future-dated forms (110)

| | main | first | now |
|---|---:|---:|---:|
| Predicted `needs_clarification` | 108 | 106 | 104 |
| Predicted `valid` | 0 | 0 | 0 |
| Date read exactly | 1 | 15 | 12 |
| Read as a date after the reference date | 10 | 29 | 27 |
| Sent to review | 110 | 110 | 110 |
| Other forms read as future-dated | 4 | 7 | 8 |

No future-dated form is answered `valid`; the 6 not answered `needs_clarification` now were answered `expired`
(the date misread as an older one) and sent to review.

## (d) The owner's two photos (smoke test only; never trained on, not committed)

Read with the committed models of each version; all three give the same result, field for field.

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
# validation twin, then the fit (validation only; rewrites the fonts calibration and the floors)
python -m app.data.prescriptions.external_val --out /tmp/rx-xval
python -m app.data.prescriptions.external_val --out /tmp/rx-xval-check --check --limit 40
python -m app.ml.rx.evaluate_layouts --total 3000 --out /tmp/rx-layouts --xval /tmp/rx-xval --fit-calibration --fit-floors --fit-only
python -m app.ml.rx.external --dir /tmp/rx-xval --score --report /tmp/eval-xval.md
# (a) own form
python -m app.ml.rx.evaluate_trained --use-committed --total 3000 --out /tmp/rx --report /tmp/eval-trained.md --json /tmp/eval-trained.json
# (b) layouts test split, committed weights, calibrations and floors
python -m app.ml.rx.evaluate_layouts --use-committed --total 3000 --out /tmp/rx-layouts --report ../docs/rx/eval-layouts.md --json /tmp/eval-layouts.json
# (c) external set in held-out fonts
python -m app.data.prescriptions.render_external --prompts <portfolio-docs/rx-gpt/prompts.jsonl> --out /tmp/rx-ext
python -m app.data.prescriptions.render_external --prompts <prompts.jsonl> --out /tmp/rx-ext-check --check --limit 40
python -m app.ml.rx.external --dir /tmp/rx-ext --score --report /tmp/eval-external.md --json /tmp/eval-external.json
```

The "main" numbers come from the same commands on main (9520649), "first version" from 33af55a. The validation
columns for main and the first version use their own committed calibrations and floors on the same validation
readings. Pillow 13.0.0, scikit-learn 1.9.1 and numpy 2.5.5, as pinned.

## Limits and next steps

- (c) wrong-but-read is 1.2%, over the 1% target, almost all refills in two held-out fonts. Refills have no
  cross-field check; a refills floor fitted on handwriting the network has not seen (a validation font split held
  out of training), or a network that reads those fonts, is the next step. Nothing was tuned on the test set.
- (b) accuracy is 78.0%, 1.1 points under main: the date gate and the floors turn some right answers into
  abstentions (all sent to review).
- The date gate makes `valid` answers rare on held-out fonts (2 of 389), because their dates are seldom read with
  the confidence the gate asks for.
- On our own form a re-read date can still support `valid` (always with a review reason), as validated before.
- The layout path runs two networks on the same phrases (the page is cut once).
- JustAnotherHand and HomemadeApple, and handwritten labels (L5), are still not read. The fonts are drawn glyph by
  glyph: joins between cursive letters come only from the font's own shapes.
