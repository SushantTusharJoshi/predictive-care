# Prescription images: real handwriting fonts

Until this change the reader had only seen one font (Pillow's default, drawn with jitter or as thinned pen
strokes), so real cursive read as scribble. This adds 17 real handwriting fonts: 9 to train a layout-free network,
3 held out for validation (where every threshold of the layout path is fitted) and 5 held out for the external
test set, which nothing in training, calibration, floors or gates ever sees. Synthetic data only; the dose table is
illustrative, not clinical ([rules.md](rules.md)).

The change went through three versions:
- First version (33af55a): the fonts network alone on the layout path.
- c633ea1: main's network kept for the sheets main answered, plausibility checks, per-field floors and a date gate.
- New (this version), after an independent review:
  - the base network's date keeps main's 0.9 bound, also when both networks agree;
  - the fonts network is retrained on 9 fonts, and its floors and calibration are fitted on 3 fonts it never saw;
  - handwriting fonts are laid out with Pillow's BASIC engine, so the renders reproduce on any machine;
  - missing or mismatched calibration and floors files fail closed;
  - `--xval` refuses any folder but the validation twin;
  - CI fails when a safety number rises.

Every choice was made on validation, and each test set was scored once after everything was frozen.

## Summary

| Set | main | PR first version | c633ea1 | New |
|---|---|---|---|---|
| (a) Own form test, 450 | 447 (99.3%), expired called valid 0, flagged called valid 0 | the same, all rows identical | the same, all rows identical | the same, all rows identical |
| (b) Layouts test, 450 | 79.1%, flagged called valid 7 (expired 1), wrong and not reviewed 0 | 76.9%, 10 (6), 0 | 78.0%, 5 (0), 0 | 72.4%, 0 (0), 0 |
| (b) fields marked read but wrong (nine scored fields) | 13 of 1844 (0.7%) | 19 of 1885 (1.0%) | 7 of 2051 (0.3%) | 5 of 1985 (0.3%) |
| (c) External, 5 held-out fonts, 1000 | 30.7%, answered 39, right 10, flagged called valid 0 | 36.1%, 153, 104, 6 | 32.8%, 140, 69, 0 | 32.5%, 129, 55, 2 (both sent to review) |
| (c) fields marked read but wrong | 86 of 1019 (8.4%) | 72 of 1525 (4.7%) | 22 of 1870 (1.2%) | 16 of 1741 (0.9%) |
| (c) wrong and not reviewed | 0 | 0 | 0 | 0 |
| Font test split, training fonts on unseen sheets, 450 | not measured | 41.3%, flagged called valid 4 (12 fonts) | 31.3%, 0 (12 fonts) | 32.2%, 2, wrong and not reviewed 0 (9 fonts) |
| Validation: layouts val split, 450 | 80.0%, flagged called valid 14 (expired 3), wrong and not reviewed 0 | 76.9%, 15 (5), 0 | 79.3%, 11 (3), 0 | 73.6%, 7 (2), 0 |
| Validation: external twin, 1000 | 28.0% (TRAIN-font twin) | 41.0% (TRAIN-font twin) | 34.8%, read but wrong 3 of 2932 (TRAIN-font twin) | 28.7%, answered 92 (36 right), flagged called valid 0, wrong and not reviewed 0, read but wrong 3 of 1719 (VAL-font twin) |
| Owner's two photos (smoke test) | no made-up value, both abstain | the same, field for field | the same | the same |

The twin changed between c633ea1 and new. Before, it was drawn in fonts the network had trained on; now it is drawn
in the 3 VAL fonts the network never saw. Its numbers cannot be compared across that line. The font test split also
changed: it now uses 9 fonts instead of 12, and every font render changed with the BASIC engine.

Targets, new against main:
- (a) holds.
- (b): flagged called valid 0 (main 7), expired called valid 0 (main 1), wrong and not reviewed 0. Accuracy
  72.4%, 6.7 points under main.
- (c): fields marked read but wrong 0.9%, under the 1% target. 55 forms answered right (main 10). 2 flagged forms
  were answered `valid` and both were sent to review (main 0).

The accuracy cost on (b) comes from the date gate on the sheets main's network reads. Main's network now marks a
date read only at main's 0.9 or above, and a `valid` answer needs a date marked read. On validation, removing the
gate would give 82.2% on the layouts split, but 15 flagged forms called valid (4 of them expired), over main's
validation counts of 14 and 3. So the gate stays (below).

## What was added (first version)

- Fonts: 17 `.ttf` files from google/fonts (commit in `backend/app/data/prescriptions/fonts/SOURCE.txt`), 15 under
  the SIL OFL 1.1 and 2 under Apache 2.0, with the licence texts beside them ([fonts/README.md](../../backend/app/data/prescriptions/fonts/README.md)).
  `split.json`: TEST = Kalam, JustAnotherHand, Cedarville-Cursive, HomemadeApple, ReenieBeanie; VAL = IndieFlower, LaBelleAurore, NothingYouCouldDo (this version); TRAIN = the other 9 (12 in the first version and c633ea1).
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
## The layout path now

- Two networks (`classifier.read_routed`).
  - Main's layouts-only network is `reader_layout_base.npz`, byte for byte, with main's calibration in
    `reader_layout_base_calibration.json` (threshold 0.45; only the model's sha256 was added to its meta).
  - The fonts network is `reader_layout.npz`, retrained in this version on the 9 training fonts.
  - The page is cut into phrases once and read by both networks.
  - `classifier.use_base` picks the base network's reading when it finds the form and main's calibration reaches
    main's threshold. Otherwise the fonts network's reading is used. Each reading keeps the other network's fields.
- Plausibility checks (`classifier.plausible`, domain rules, not fitted). A value that fails one is "unsure":
  - an allergy note must be NKDA / NKA / none or a known drug, drug class or allergen;
  - a strength must be one of the drug's catalogue strengths;
  - a tablet count must be 1 to 12;
  - the quantity must equal tablets x times a day x a common days supply (7, 10, 14, 30, 60 or 90), exactly;
  - refills must be 0 to 11;
  - the drug, frequency, route and prescriber must be catalogue values, and the date a real date.
- Floors (`reader_layout_floors.json`): per network and field, a floor alone and a floor for a value both
  networks read the same way.
- Date gate (`classifier.date_gate`): on the layout path a `valid` answer needs the date marked read. Otherwise
  the form abstains (needs_clarification) and goes to review. Our own form keeps its date re-read, validated before
  ([reader.md](reader.md)): on the own-form validation split the gate would have turned 9 right `valid` answers of
  10 into abstentions.
- `classifier.answer` runs decide, the field status and the date gate together. The API, `evaluate_layouts` and
  `external` use it. `evaluate_trained` (our own form) calls `decide` only: on the fixed path the gate never
  applies, and statuses do not change labels.
- Fail closed (`classifier.ArtifactError`). The layout path refuses to read when any of these holds:
  - `reader_layout_base.npz` is missing, or either layout calibration is missing (never a fallback to another
    network's calibration);
  - the floors file is missing, lacks a field for either network, or names another model file.
  - Every calibration file (our form's included) and the floors file records the sha256 of the model it was fitted
    for, and loading checks it.
- On our own form the plausibility checks change field status but no label and no field value. On the own-form
  test split 70 sheets change: quantity goes from read to unsure on 69 (mostly where the tablet count came from a
  re-read), strength on 2. 2 more sheets are sent to review. On the own-form validation split it is 65 sheets and
  0 more reviews.

## Fonts held out for validation

`fonts/split.json` now has three groups:
- 9 TRAIN fonts: ArchitectsDaughter, Caveat, DawningofaNewDay, GloriaHallelujah, MrDafoe, PatrickHand,
  Sacramento, ShadowsIntoLight, Zeyada.
- 3 VAL fonts: IndieFlower, LaBelleAurore, NothingYouCouldDo.
- The 5 TEST fonts, unchanged.

The 3 VAL fonts were picked by style, before anything was scored, to span what handwriting looks like: a casual
print (IndieFlower), a cursive (LaBelleAurore) and a scrawl (NothingYouCouldDo). The training fonts still hold
neat print (PatrickHand, ArchitectsDaughter), round print (GloriaHallelujah), narrow print (ShadowsIntoLight),
casual hands (Caveat), cursive (Sacramento, MrDafoe) and scrawls (Zeyada, DawningofaNewDay).
`train_reader.layout_training_labels` refuses TEST and VAL fonts.

## Validation set mirroring (c) (`app/data/prescriptions/external_val.py`)

- Keys: 1000 new answer keys from the owner's prompt generator, ported line for line. With the owner's seed
  20261130 the port reproduces all 1000 keys of prompts.jsonl exactly. It runs with a new seed (31000000), and no
  key equals an owner key.
- Drawing: render_external's mapping (layouts L0 to L5, captures, legibility jitter, papers, inks), every
  handwritten value in one of the 3 VAL fonts, drawing seeds 31000000 + i.
- `external_val_manifest.jsonl` holds each row's plan, PNG SHA-256 and the render environment (Pillow 13.0.0,
  FreeType 2.14.3, BASIC layout engine).
- `evaluate_layouts --xval` refuses any folder whose ids are not all `xval_`, whose fonts are not all VAL fonts, or
  whose image hashes do not match this manifest.

## Rendering that reproduces

- `render._ttf` lays out every handwriting font with `ImageFont.Layout.BASIC`, so whether raqm is installed no
  longer matters. This changed every font render, so these were all rendered again for this version:
  - the training-font set the network was retrained on;
  - the twin;
  - the external set (its manifest is regenerated with the same plans);
  - the font validation and test splits.
- What reproduces where:
  - Plans (seed, layout, font, capture, ink, jitter, paper, rotation, ...) reproduce on every machine. Each manifest
    row and each sidecar carries the plan's sha256 (`render_external.plan_sha256`).
  - Image bytes reproduce only on the same platform: OS, CPU, Pillow and FreeType versions. Resampling and blur
    round differently elsewhere, so on CI's Linux x86_64 even our own form, drawn with the default font exactly as
    on main, gives different bytes than on the Mac.
  - The manifests record the platform they were rendered on (macOS arm64, Pillow 13.0.0, FreeType 2.14.3, BASIC).
- What the checks compare:
  - `--check` and the tests compare plan hashes everywhere. They compare image bytes only on the recorded
    platform, and say why when they skip.
  - On the recorded platform: `--check` matches 1000 of 1000 for both manifests; our own form and the layouts set
    draw main's pixels (`test_without_a_font_the_own_form_and_the_layouts_draw_as_on_main`); a refit from a clean
    render of the twin gives byte-identical floors and calibration files.
  - On CI: all 1000 twin plans are checked against their manifest hashes; the byte checks are skipped with the
    platform printed.
- The `--xval` guard checks ids, VAL fonts and plan hashes everywhere, and image bytes on the recorded platform.

## Choices, on validation only (layouts val split + the VAL-font twin)

- The routing between the two networks and the network size (MLP 1024, 12 epochs) were chosen on validation in the
  earlier versions and kept. Earlier comparison, layouts val accuracy and twin answered and right:
  - main's network alone: 80.0%, 15
  - fonts network alone: 76.9%, 266
  - mixes of the two networks' probabilities: 82.7% / 80.0% / 78.0%
  - routing: 82.4%, 252
- The fonts network was retrained on the 9 training fonts: 8010 images, 8128500 windows, 30 min 14 s.
- Its calibration was refitted on the 1064 validation sheets it reads: threshold 0.40 by validation macro F1.
- Floors (`python -m app.ml.rx.evaluate_layouts --xval <twin> --fit-calibration --fit-floors --fit-only`):
  1. Every field, per network: the lowest floor alone, then the lowest floor when both networks agree, of 0.3 to
     0.995 (or never), at which at least 99.5% of the fields marked read are right on each validation set. 99.5%
     is half the 1% goal.
  2. On the base network's sheets every floor is at least main's 0.9, the date included, alone and when the
     networks agree. Agreement is weak evidence there, because both networks read the same phrase boxes.
  3. The date floors of both networks are chosen with the answers. A pair qualifies when the gated layouts
     validation answers call at most 14 flagged and 3 expired forms valid (main's validation counts) and no
     validation set has more than 0.5% of its fields marked read but wrong. Among those, the pair with the highest
     layouts validation accuracy is chosen, then the fewest wrong reads. 2052 of 2548 pairs qualified.
  4. Floors are raised until no validation sheet is answered wrong without a review. None needed raising.

| Field | Base network, alone / both agree | Fonts network, alone / both agree |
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

The fonts network's low floors hold on handwriting it never saw. On validation (the layouts split and the VAL-font
twin), 0 of 1286 prescribers, 0 of 334 routes and 0 of 315 allergies marked read were wrong. Those fields are
checked against a fixed list.

Validation result, frozen before any test set was read:
- layouts split: 73.6%, flagged called valid 7 (expired 2), wrong and not reviewed 0, fields marked read wrong
  8 of 2173;
- twin: 28.7%, answered 92 (36 right), flagged called valid 0, wrong and not reviewed 0, fields marked read wrong
  3 of 1719.

## CI safety gate

`python -m app.ml.rx.safety_gate` runs after the evaluations and fails the job when any of these happens:
- on the layouts test, a wrong answer is not sent to review;
- on the layouts test, more expired forms are called valid than now (0);
- on the layouts test, more flagged forms are called valid than main's 7;
- on our own form, an expired form is called valid.

The layouts eval step in CI reads the test split only (`--no-validation`) with one BLAS thread per worker.

## Training the fonts network (committed command)

```
cd backend
python -m app.ml.rx.train_reader --layouts --layout-extra 2900 --fonts --font-extra 900 --hidden 1024
```

8010 images: the old 2100 layouts train split and 2900 extra layouts images, both unchanged, plus the 2100-image
font train split and 900 font images from chunks past the split, all in the 9 TRAIN fonts. 8128500 windows,
70 classes, MLP 1024, 12 epochs, 1.65 MB. Wall time 30 min 14 s on the owner's Mac (14 cores). The own-form
reader, its year model and its calibration are unchanged.

## (b) Layouts test split (each version scored once)

| | main | PR first version | c633ea1 | New |
|---|---:|---:|---:|---:|
| Accuracy | 79.1% | 76.9% | 78.0% | 72.4% |
| Macro F1 | 0.810 | 0.784 | 0.804 | 0.779 |
| Flagged called valid (expired) | 7 (1) | 10 (6) | 5 (0) | 0 (0) |
| Answered (right) | 367 (317) | 359 (310) | 370 (320) | 334 (290) |
| Wrong and not sent to review | 0 | 0 | 0 | 0 |
| Sent to review | 394 | 387 | 394 | 394 |
| Nine scored fields marked read, wrong | 13 of 1844 | 19 of 1885 | 7 of 2051 | 5 of 1985 |

Accuracy by slice, main / first / c633ea1 / new:

| Slice | Accuracy |
|---|---|
| discharge | 75.8% / 74.7% / 75.8% / 68.1% |
| own2 | 69.7% / 73.7% / 67.1% / 67.1% |
| pad | 86.6% / 83.5% / 84.5% / 76.3% |
| table | 82.8% / 77.8% / 81.8% / 76.8% |
| tearoff | 78.2% / 73.6% / 78.2% / 72.4% |
| flat | 86.1% / 81.8% / 84.7% / 80.3% |
| photo | 80.0% / 80.0% / 77.3% / 69.3% |
| perspective | 72.4% / 69.9% / 73.0% / 68.7% |
| printed | 93.8% / 93.8% / 93.8% / 93.8% |
| jitter | 68.4% / 64.3% / 67.3% / 63.3% |
| pen | 75.2% / 72.5% / 73.4% / 64.0% |

By network (new): base 367 sheets, 76.0%, 0 flagged called valid; fonts 83 sheets, 56.6%.

Fields read exactly (main / first / c633ea1 / new): date 90.9% / 87.1% / 90.7% / 92.2%, drug 88.0% / 87.8% /
89.6% / 89.6%, strength 78.9% / 78.4% / 80.4% / 79.6%, quantity 85.8% / 81.1% / 86.0% / 85.3%.

Per field, new, marked read and of them wrong: drug 104, 0; strength 110, 0; dose 145, 0; route 161, 0;
frequency 141, 0; quantity 248, 1; refills 414, 0; prescriber 344, 0; date 318, 4; allergies 241, 1. Full tables:
[eval-layouts.md](eval-layouts.md).

## (c) External set in held-out fonts

The 1000 answer keys of the owner's `portfolio-docs/rx-gpt/prompts.jsonl` (sha256 4dfe451e...e7d) are drawn by
`app.data.prescriptions.render_external`, every handwritten value in one of the 5 TEST fonts (200 sheets each,
seeded shuffle). The images are not committed (722 MB). `external_fonts_manifest.jsonl` holds each row's seed,
font, mapping, jitter, capture, paper, ink, rotation, PNG SHA-256 and render environment, regenerated for the BASIC
engine with the same plans. `--check` re-renders and compares.

| Key | Drawn as |
|---|---|
| L0 our own form | our form (`render.py`) |
| L1 classic pad / L2 table form / L3 tear-off pad / L4 discharge sheet | `pad` / `table` / `tearoff` / `discharge` |
| L5 letterhead only, no printed labels | `own2` with every field label handwritten in the row's font |
| flat_scan / phone_straight / phone_tilted / crumpled_or_folded / low_light_shadow_glare | flat / photo / perspective / crumpled / lowlight |
| clear / average / messy / illegible_scrawl | jitter 0.5 / 1.0 / 1.8 / 3.0 |

The reader scores the first medication line only, and every problem in these keys is on the first line. An
abstained form is answered `needs_clarification` and sent to review, so "answered and right" is the fairer number.
New: all 1000 sheets on the layout path (956 read by the fonts network, 44 by the base network), every one sent to
review.

Overall, main / first / c633ea1 / new:
- accuracy 30.7% / 36.1% / 32.8% / 32.5%
- answered 39 / 153 / 140 / 129
- answered and right 10 / 104 / 69 / 55
- flagged called valid 0 / 6 / 0 / 2
- wrong and not sent to review 0 / 0 / 0 / 0
- date exact 1.9% / 28.2% / 25.3% / 24.8%

### Fields

| Field | Exact main / first / c633ea1 / new | Marked read, wrong: main | first | c633ea1 | new |
|---|---:|---:|---:|---:|---:|
| `drug_name` | 13.3% / 37.8% / 37.7% / 34.9% | 0, 0 | 1, 0 | 2, 0 | 2, 0 |
| `strength` | 6.0% / 16.3% / 13.5% / 13.7% | 0, 0 | 1, 0 | 1, 0 | 2, 0 |
| `dose` | 7.2% / 30.1% / 27.9% / 31.6% | 0, 0 | 1, 0 | 12, 0 | 10, 0 |
| `route` | 14.9% / 40.1% / 40.1% / 37.2% | 0, 0 | 1, 0 | 214, 0 | 172, 0 |
| `frequency` | 8.9% / 30.8% / 30.2% / 28.0% | 0, 0 | 1, 0 | 25, 0 | 18, 0 |
| `quantity` | 2.0% / 16.7% / 13.4% / 16.1% | 18, 7 | 77, 13 | 5, 0 | 49, 0 |
| `refills` | 41.5% / 68.0% / 67.0% / 58.6% | 378, 63 | 590, 20 | 562, 18 | 389, 8 |
| `prescriber` | 94.3% / 94.2% / 94.2% / 94.5% | 597, 0 | 710, 0 | 913, 0 | 927, 0 |
| `date` | 1.9% / 28.2% / 25.3% / 24.8% | 1, 1 | 96, 12 | 16, 3 | 47, 6 |
| `allergies` | 7.7% / 18.0% / 16.8% / 17.8% | 25, 15 | 47, 27 | 120, 1 | 125, 2 |
| All fields | | 1019, 86 (8.4%) | 1525, 72 (4.7%) | 1870, 22 (1.2%) | 1741, 16 (0.9%) |

Read after the test was scored, only to describe it:
- The 2 flagged forms answered `valid` are both in Kalam and both read by the fonts network: one expired form whose
  date was read as 2026-10-26, and one unsafe dose. Both were sent to review, because drug, strength and dose were
  unsure.
- The refills floor fitted on VAL fonts (0.99 alone) cut the refills misreads from 18 to 8.

### By layout, capture, legibility, number of medications, font and class

| layout | Images | Accuracy main / first / c633ea1 / new | Answered and right main / first / c633ea1 / new | Flagged called valid first / c633ea1 / new | Read but wrong, first / c633ea1 / new |
|---|---:|---:|---:|---:|---:|
| L0 | 293 | 29.0% / 35.2% / 31.7% / 31.4% | 3 / 35 / 23 / 19 | 3 / 0 / 0 | 19 of 501 / 6 of 609 / 4 of 542 |
| L1 | 143 | 30.1% / 40.6% / 33.6% / 34.3% | 1 / 21 / 12 / 11 | 0 / 0 / 0 | 9 of 222 / 4 of 281 / 3 of 289 |
| L2 | 132 | 34.1% / 38.6% / 36.4% / 35.6% | 2 / 17 / 14 / 10 | 0 / 0 / 1 | 11 of 173 / 5 of 237 / 3 of 215 |
| L3 | 144 | 34.0% / 41.0% / 37.5% / 35.4% | 3 / 22 / 15 / 12 | 2 / 0 / 1 | 9 of 254 / 1 of 305 / 4 of 279 |
| L4 | 149 | 32.2% / 35.6% / 32.2% / 32.9% | 1 / 9 / 5 / 3 | 1 / 0 / 0 | 20 of 236 / 6 of 281 / 1 of 252 |
| L5 | 139 | 26.6% / 26.6% / 26.6% / 26.6% | 0 / 0 / 0 / 0 | 0 / 0 / 0 | 4 of 139 / 0 of 157 / 1 of 164 |

| capture | Images | Accuracy main / first / c633ea1 / new | Answered and right main / first / c633ea1 / new | Flagged called valid first / c633ea1 / new | Read but wrong, first / c633ea1 / new |
|---|---:|---:|---:|---:|---:|
| crumpled_or_folded | 169 | 32.5% / 35.5% / 33.1% / 32.5% | 3 / 15 / 10 / 6 | 1 / 0 / 1 | 16 of 250 / 0 of 306 / 3 of 306 |
| flat_scan | 148 | 27.0% / 34.5% / 31.1% / 27.7% | 0 / 15 / 9 / 3 | 2 / 0 / 0 | 16 of 295 / 6 of 322 / 2 of 300 |
| low_light_shadow_glare | 155 | 31.0% / 33.5% / 32.3% / 33.5% | 2 / 10 / 7 / 8 | 1 / 0 / 0 | 6 of 127 / 1 of 173 / 1 of 168 |
| phone_straight | 271 | 30.6% / 38.7% / 33.2% / 35.1% | 3 / 34 / 19 / 23 | 2 / 0 / 1 | 19 of 461 / 6 of 556 / 5 of 498 |
| phone_tilted | 257 | 31.5% / 36.2% / 33.5% / 31.9% | 2 / 30 / 24 / 15 | 0 / 0 / 0 | 15 of 392 / 9 of 513 / 5 of 469 |

| legibility | Images | Accuracy main / first / c633ea1 / new | Answered and right main / first / c633ea1 / new | Flagged called valid first / c633ea1 / new | Read but wrong, first / c633ea1 / new |
|---|---:|---:|---:|---:|---:|
| average | 385 | 29.6% / 36.4% / 31.2% / 32.2% | 2 / 50 / 29 / 27 | 3 / 0 / 0 | 31 of 604 / 8 of 728 / 9 of 703 |
| clear | 312 | 28.5% / 34.6% / 31.4% / 29.5% | 5 / 34 / 22 / 15 | 2 / 0 / 2 | 21 of 502 / 6 of 606 / 4 of 554 |
| illegible_scrawl | 100 | 32.0% / 37.0% / 35.0% / 35.0% | 0 / 8 / 6 / 6 | 0 / 0 / 0 | 5 of 138 / 1 of 189 / 2 of 176 |
| messy | 203 | 35.5% / 37.4% / 36.9% / 36.5% | 3 / 12 / 12 / 7 | 1 / 0 / 0 | 15 of 281 / 7 of 347 / 1 of 308 |

| n_meds | Images | Accuracy main / first / c633ea1 / new | Answered and right main / first / c633ea1 / new | Flagged called valid first / c633ea1 / new | Read but wrong, first / c633ea1 / new |
|---|---:|---:|---:|---:|---:|
| 1 | 623 | 30.2% / 36.1% / 33.4% / 32.6% | 8 / 70 / 49 / 40 | 6 / 0 / 1 | 46 of 953 / 14 of 1151 / 11 of 1079 |
| 2 | 271 | 30.3% / 34.7% / 30.6% / 31.4% | 2 / 23 / 14 / 10 | 0 / 0 / 1 | 21 of 404 / 6 of 507 / 5 of 471 |
| 3 | 106 | 34.9% / 39.6% / 34.9% / 34.9% | 0 / 11 / 6 / 5 | 0 / 0 / 0 | 5 of 168 / 2 of 212 / 0 of 191 |

| font | Images | Accuracy main / first / c633ea1 / new | Answered and right main / first / c633ea1 / new | Flagged called valid first / c633ea1 / new | Read but wrong, first / c633ea1 / new |
|---|---:|---:|---:|---:|---:|
| Kalam (print-like) | 200 | 29.0% / 56.5% / 40.0% / 37.0% | 10 / 85 / 49 / 41 | 5 / 0 / 2 | 11 of 426 / 1 of 501 / 3 of 525 |
| ReenieBeanie (scrawl) | 200 | 31.0% / 31.0% / 31.0% / 32.5% | 0 / 9 / 9 / 7 | 0 / 0 / 0 | 17 of 299 / 2 of 360 / 1 of 339 |
| Cedarville-Cursive (cursive) | 200 | 40.0% / 39.5% / 39.5% / 39.5% | 0 / 10 / 11 / 7 | 1 / 0 / 0 | 14 of 305 / 1 of 357 / 5 of 316 |
| JustAnotherHand (narrow) | 200 | 29.0% / 29.0% / 29.0% / 29.0% | 0 / 0 / 0 / 0 | 0 / 0 / 0 | 20 of 261 / 14 of 330 / 7 of 322 |
| HomemadeApple (messy cursive) | 200 | 24.5% / 24.5% / 24.5% / 24.5% | 0 / 0 / 0 / 0 | 0 / 0 / 0 | 10 of 234 / 4 of 322 / 0 of 239 |

| True class (problem) | Images | Accuracy main / first / c633ea1 / new | Answered and right main / first / c633ea1 / new | Flagged called valid first / c633ea1 / new |
|---|---:|---:|---:|---:|
| valid | 389 | 0.0% / 8.2% / 0.5% / 0.8% | 0 / 32 / 2 / 3 | 0 / 0 / 0 |
| needs_clarification | 304 | 98.4% / 96.7% / 97.0% / 95.4% | 2 / 37 / 36 / 20 | 5 / 0 / 0 |
| (allergy_conflict) | 45 | 97.8% / 95.6% / 97.8% / 95.6% | 0 / 6 / 7 / 3 | 2 / 0 / 0 |
| (future_date) | 110 | 98.2% / 96.4% / 94.5% / 93.6% | 2 / 12 / 11 / 8 | 0 / 0 / 0 |
| (illegible_dose) | 48 | 100.0% / 97.9% / 100.0% / 97.9% | 0 / 8 / 8 / 5 | 1 / 0 / 0 |
| (missing_strength) | 47 | 97.9% / 100.0% / 97.9% / 95.7% | 0 / 6 / 5 / 3 | 0 / 0 / 0 |
| (off_catalogue_drug) | 54 | 98.1% / 94.4% / 98.1% / 96.3% | 0 / 5 / 5 / 1 | 2 / 0 / 0 |
| unsafe_dose | 163 | 0.6% / 8.0% / 5.5% / 4.9% | 1 / 13 / 9 / 8 | 0 / 0 / 1 |
| expired | 144 | 4.9% / 15.3% / 15.3% / 16.7% | 7 / 22 / 22 / 24 | 1 / 0 / 1 |

L5 (no printed labels) still answers nothing: handwritten label words are not found reliably. JustAnotherHand and
HomemadeApple are still not read.

### Future-dated forms (110)

| | main | first | c633ea1 | new |
|---|---:|---:|---:|---:|
| Predicted `needs_clarification` | 108 | 106 | 104 | 103 |
| Predicted `valid` | 0 | 0 | 0 | 0 |
| Date read exactly | 1 | 15 | 12 | 18 |
| Read as a date after the reference date | 10 | 29 | 27 | 35 |
| Sent to review | 110 | 110 | 110 | 110 |
| Other forms read as future-dated | 4 | 7 | 8 | 9 |

## (d) The owner's two photos (smoke test only; never trained on, not committed)

Every version gives the same result, field for field.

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

## Commands (from backend/, Python 3.12+, `pip install -r requirements.txt -r app/ml/rx/requirements.txt`)

```
# validation twin, then the fit (validation only; rewrites the fonts calibration and the floors)
python -m app.data.prescriptions.external_val --out /tmp/rx-xval
python -m app.data.prescriptions.external_val --out /tmp/rx-xval-check --check --limit 40
python -m app.ml.rx.evaluate_layouts --total 3000 --out /tmp/rx-layouts --xval /tmp/rx-xval --fit-calibration --fit-floors --fit-only
# (a) own form
python -m app.ml.rx.evaluate_trained --use-committed --total 3000 --out /tmp/rx --report /tmp/eval-trained.md --json /tmp/eval-trained.json
# (b) layouts test split, committed weights, calibrations and floors
python -m app.ml.rx.evaluate_layouts --use-committed --total 3000 --out /tmp/rx-layouts --report ../docs/rx/eval-layouts.md --json /tmp/eval-layouts.json
python -m app.ml.rx.safety_gate --layouts /tmp/eval-layouts.json --own /tmp/eval-trained.json
# (c) external set in held-out fonts
python -m app.data.prescriptions.render_external --prompts <portfolio-docs/rx-gpt/prompts.jsonl> --out /tmp/rx-ext
python -m app.data.prescriptions.render_external --prompts <prompts.jsonl> --out /tmp/rx-ext-check --check --limit 40
python -m app.ml.rx.external --dir /tmp/rx-ext --score --report /tmp/eval-external.md --json /tmp/eval-external.json
```

Where the columns come from:
- "main" is from the same commands on main (9520649), "first version" from 33af55a, "c633ea1" from c633ea1, each
  scored once.
- The new renders and the fit were made from fresh output folders.
- Pillow 13.0.0, scikit-learn 1.9.1 and numpy 2.5.5, as pinned.

## Limits and next steps

- (b) accuracy is 72.4%, 6.7 points under main. The date gate on main's sheets, at main's 0.9 date bound, turns
  right `valid` answers into abstentions, all sent to review. Validation shows that without the gate the safety
  counts go over main's. Whether that trade is right is the owner's call.
- `valid` answers stay rare on held-out fonts (3 of 389 valid forms answered), because their dates are seldom read
  confidently.
- On our own form a re-read date can still support `valid`, always with a review reason, as validated before.
- JustAnotherHand, HomemadeApple and handwritten labels (L5) are still not read. Joins between cursive letters come
  only from each font's own shapes.
- Image bytes reproduce only on the platform that rendered them (recorded in the manifests); plans reproduce
  everywhere. A refit or a test score on another platform uses slightly different pixels. The external set needs
  the owner's prompts file, so CI cannot re-render it.
