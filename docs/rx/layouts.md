# Prescription images: photos, other layouts, future dates and field status

What this adds to the stage B2 reader ([reader.md](reader.md)): the reader no longer needs our own form lying flat.
Synthetic data only; the dose table is illustrative, not clinical ([rules.md](rules.md)). Full test tables:
[eval-layouts.md](eval-layouts.md).

## How an image is read (`classifier.read_routed`)

1. `page.find_page` looks for the paper against a background (brightness as the largest of the three channels,
   Otsu threshold lowered halfway to the background, ink holes closed, background flood-filled from the border,
   corners at the extremes of x + y and x - y). A page counts only when background covers at least 60% of the
   image border, the page covers 20% to 97% of the image and the background is at most 0.7 as bright as the page
   (on validation: generated photos 0.21 to 0.69, shaded flat sheets 0.75 and up). On the layouts validation split
   it finds all 141 sheets photographed on a table and none of the 309 flat or shaded sheets; it finds none of 100
   generated own-form test images.
2. When found, the page is warped flat (`page.dewarp`, Pillow perspective transform, 1200 px wide) and its light
   flattened (`page.flatten_light`: each channel divided by a max-filtered, blurred copy, so shadows and folds turn
   white and ink keeps its contrast).
3. The fixed-layout reader (`reader.read_image`) reads it. If it finds our form's printed header and its calibrated
   confidence reaches the abstain threshold, that is the answer. On the own-form test split this is every image,
   and the 450 test rows (labels, confidences, reasons, rows read) are identical to before this change.
4. Otherwise the layout-free reader (`layout.read_layout_free`) reads the light-flattened page:
   - ink map (red channel, deskewed), straight rules erased (runs of 90 px across or 70 px down, looked for on two
     rows at a time so an antialiased line is caught), connected ink joined across gaps under 18 px into phrases;
   - each phrase cut into a 32 px strip and read by two networks (the same GlyphNet and decoder): main's
     layouts-only `reader_layout_base.npz` and `reader_layout.npz`, trained with 9 handwriting fonts (below). The
     page is cut into phrases once for both. The base network's reading is used when it finds the form and main's
     own calibration (`reader_layout_base_calibration.json`, threshold 0.45) would answer it; otherwise the fonts
     network's, with its own calibration. Each reading keeps the other network's fields, for the field status;
   - a phrase whose first word is a printed label (Date, Pt / Patient / Name, DOB, All / Allergies, Rx /
     Medication, Sig / Directions, Disp / Qty / Quantity, Ref / Refills; Ht, Wt, F/U end a value) starts that
     field; words of four letters or more may be a near miss (similarity 0.75), a split label ("D irections") is
     tried joined. The value is the rest of the phrase plus the phrases on its right on the same row, up to the next
     label; a label with nothing on its right takes the row just below it in its column (a table header). A wrapped
     sig takes the next row down. With no Rx label (a red one is invisible in the red channel) the drug is the
     first unlabelled row between the patient block and the Sig; an "Rx" found below the Sig (a checkbox's
     "RF x") is ignored;
   - the values go through the fixed reader's cleaners and `parse_fields`; the date is re-read over every layout's
     formats (`reread_date(..., extended=True)`: MM/DD/YYYY, M/D/YY, DD-Mon-YYYY and the old three); a strength
     whose "mg" was not read is taken from the number after the drug name only when it is a catalogue strength;
   - a row the rules need that gives no value (date, drug, frequency, allergies) has confidence 0, a raw
     confidence of 0 always calibrates to 0 and always abstains, and fewer than 3 labels found means "not a form".
   When neither reader finds a form, the fixed reading is kept (it abstains).

## Future dates (`reader.reread_date`, `rules.classify_rules`)

The date re-read now also considers dates after today, up to the end of today's year + 5 (`FUTURE_YEARS`). A date
after today must beat the best date up to today by 2.0 in summed log probability (`FUTURE_MARGIN`), so a doubtful
digit does not turn a recent date into a future one; the keep-margin rule only keeps a first read up to today. A
row whose first read holds fewer than 4 digits is not re-read as a date at all (`DATE_MIN_DIGITS`), and when no
date is read the fixed reader gives the date row confidence 0. The rules add: a date after the reference date is
`needs_clarification` with the reason "dated in the future: written ..., after ..."; such a form is never `valid`
and the classifier always adds a review reason.

On the own-form validation split none of the 450 dates was read as a future date with the margin at 0, 1, 2 or 4,
and no label changed (448 of 450 either way). On 40 own-form test images redrawn with the date 2028-10-28, 37 read
it exactly (`test_a_future_date_on_our_form_is_read_and_flagged` checks a printed one).

## Field status (`classifier.field_status`) and the page

Every answer carries, per field, `read`, `unsure` or `unreadable` with the reader's raw confidence: unreadable
when nothing was read or the value holds the scribble mark "~"; unsure when the value fails its plausibility check,
came from a re-read or its row's confidence is under the floor; read otherwise. Plausibility (`classifier.plausible`,
domain rules, not fitted): an allergy note is NKDA / NKA / none or a known drug, drug class or allergen; a strength
is one of the drug's catalogue strengths; a tablet count is 1 to 12; the quantity is exactly tablets x times a day x
a common days supply (7, 10, 14, 30, 60 or 90); refills are 0 to 11; drug, frequency, route and prescriber are
catalogue values and the date a real date. Floors: 0.3 on our form (the lowest of 0.3 to 0.9 at which 99% of the
fields marked read are right on its validation split: 99.6%); on the layout path one pair per network and field in
`reader_layout_floors.json`: a floor alone and a lower one for a value both networks read the same way, never under
main's 0.9 on the base network's sheets (`python -m app.ml.rx.evaluate_layouts --xval <folder> --fit-floors`, fitted
on validation in 3 fonts held out of training, rule in [eval-handwriting-fonts.md](eval-handwriting-fonts.md)). On
the layout path a `valid` answer needs its date marked read (`classifier.date_gate`), otherwise it abstains and goes
to review; our form keeps its validated date re-read. A missing or mismatched calibration or floors file stops the
layout path (`classifier.ArtifactError`). On the layouts test split 2220 of the 2226 fields marked read are right
(99.7%). A field the rules use that is not
read adds a review reason ("Could not read: drug. Check the paper."). The prescriptions page shows a sentence such as
"Prescriber: read. Refills 0: read. Drug: unreadable, check the paper." and a Status column with words and an icon
per field (never colour alone; covered by an axe check in `frontend/__tests__/prescriptions.test.tsx`). The route
also accepts WebP, since phone photos often are.

## Provider chain (`classifier.ChainRxClassifier`, `NovaRxReader`)

`RxReader` is the protocol for a reader the chain may call first (`name`, `available`, `classify`).
`NovaRxReader` is a stub: available only when `RX_NOVA_ENABLED=1`, `RX_BEDROCK_MODEL_ID` is set and AWS credentials
are in the environment (checked by variable name; no SDK import, no AWS call), and even then it raises
`NovaNotConfigured` until the Bedrock call is written. When the primary is available the chain runs it with a
timeout (20 s) and a call budget (500 per day per process), runs the local classifier too, and marks the primary's
result for review, naming the fields, when the two disagree on any field the rules use or on the label
(`cross_check`). On error, timeout or a spent budget the local result is used with `fallback_reason`. All of this
is tested with fakes in `tests/test_rx_classifier.py`.

## The layouts set (`app/data/prescriptions/layouts.py`)

Five fictional layouts, every one with the red SYNTHETIC banner and 555 numbers: `own2` (our clinic header, Date
top right, numbered Rx lines), `pad` (classic pad: Pt / DOB / All left, Date / Ht / Wt right, Rx, Sig, Disp, Ref,
F/U, checkboxes, pink), `table` (label and value cells, pale blue), `tearoff` (narrow portrait pad, wrapped sig,
yellow) and `discharge` (patient block, then a medication table with column headers, values below them). Labels
start from `spec.build_labels`, so each chunk of 30 keeps 16 valid, 8 needs_clarification, 3 unsafe_dose and 3
expired; per chunk one missing strength becomes a future date and one illegible dose an illegible drug name. Zero
to two extra drug lines (always within the table, never an allergy conflict; the class is the first drug's), date
formats MM/DD/YYYY, M/D/YY and DD-Mon-YYYY, handwriting printed, jitter (render.py's) or pen (glyph skeletons
thinned, bent by a jittered mesh, slanted, drawn 1 to 3 px wide, sometimes joined like cursive), captures flat,
photo (uneven light, vignette, fold shading, glare, blur, noise, JPEG or WebP at quality 35 to 85) and perspective
(the photo warped onto a dark table). Chunks are seeded at seed + 300000 + k and split 70 / 15 / 15 by chunk, so no
image is in two splits and none is an own-form image (`test_no_layout_image_is_in_two_splits`).

A training-font set (`build_font_labels`, chunks at seed + 900000 + k, the same 70 / 15 / 15 split) draws the same
labels with every value in one of 9 real handwriting fonts (the TRAIN fonts of `fonts/split.json`; 3 VAL fonts
draw the validation twin of the external set and the 5 TEST fonts the external set), with per-glyph jitter, five inks, five captures (adding crumpled and low
light) and, on 15%, handwritten field labels. Details and results: [eval-handwriting-fonts.md](eval-handwriting-fonts.md).

Training (`python -m app.ml.rx.train_reader --layouts --layout-extra 2900 --fonts --font-extra 900 --hidden 1024`,
about 30 minutes on a laptop): the 2100-image layouts train split plus 2900 images from chunks past it, the
2100-image font train split plus 900 font images past it, perspective captures trained as photos (the page finder
undoes the geometry), windows cut exactly as `layout.py` reads (phrase boxes on the light-flattened page) and
labelled with the renderer's traces of every printed and handwritten character (spaces included). 8128500
windows, MLP 1024, 12 epochs, 1.65 MB. Calibration (`reader_layout_calibration.json`, `python -m
app.ml.rx.evaluate_layouts --xval <twin> --fit-calibration --fit-floors --fit-only`): the same logistic fit on the
validation sheets the fonts network reads (layouts val split and the VAL-font twin), threshold 0.40 by validation
macro F1 ([eval-handwriting-fonts.md](eval-handwriting-fonts.md)). The own-form reader, its year model and its calibration are
unchanged. The earlier model (layouts only, MLP 512, 5017071 windows) is kept as `reader_layout_base.npz` with its
calibration and reads the sheets it is sure of.

A model trained on the same data with the earlier rule eraser (one row at a time) scored 82.0% on validation
against 79.1% for this one when both were read with the same code (before the last drug-row fix); it is not shipped because the committed
command could not reproduce it.

## Results (test splits, scored once)

| Set | Images | Accuracy | Flagged predicted `valid` | Wrong and not sent to review |
|---|---:|---:|---:|---:|
| Own form, as generated (fixed path; before / after) | 450 | 447 / 447 (99.3%) | 0 / 0 (expired: 0 / 0) | 0 |
| Own form, photo capture (light, folds, glare, compression) | 450 | 379 (84.2%) | 1 | 0 |
| Own form, photographed on a table (perspective) | 450 | 353 (78.4%) | 3 | 0 |
| Layouts set, all captures (main / first version / c633ea1 / now) | 450 | 356 (79.1%) / 346 (76.9%) / 351 (78.0%) / 326 (72.4%) | 7 / 10 / 5 / 0 (expired 1 / 6 / 0 / 0) | 0 / 0 / 0 / 0 |
| Training-font set, TRAIN fonts on unseen sheets (now: 9 fonts) | 450 | 145 (32.2%) | 2 | 0 |
| External set in 5 held-out fonts ([eval-handwriting-fonts.md](eval-handwriting-fonts.md); main / first version / c633ea1 / now) | 1000 | 307 / 361 / 328 / 325, answered and right 10 / 104 / 69 / 55 | 0 / 6 / 0 / 2 | 0 / 0 / 0 / 0 |

The own-form capture rows come from rendering the own-form test split and applying `layouts.capture` (a scratch
script, not committed): with photo captures 328 stay on the fixed path and 122 go to the layout path; with
perspective the page is found on 448 of 450 and 313 go to the layout path.

Layouts set, by layout: discharge, own2, pad, table, tearoff; by capture: flat, photo, perspective; by handwriting:
printed, jitter, pen; see [eval-layouts.md](eval-layouts.md) (after the fonts). Printed values read best and pen and jitter
handwriting worst; strength and quantity are the weakest fields. Every flagged form answered `valid` was sent to a
pharmacist's review with the unsure fields named.

## Two owner photos (smoke test only, never trained on, not committed)

| Field | Photo A: our form, crumpled, cursive, date 10/28/2028 top right | Photo B: other clinic, pink paper |
|---|---|---|
| Path | fixed (the layout reader found 1 of the 3 labels it needs: Date) | layout (found Pt, Date, DOB) |
| Prescriber | read: Dr. Avery Placeholder, MD (0.94) | unreadable (only a signature) |
| Date | unreadable (before: read as 2020-02-07) | unreadable (the Date label is found, its handwritten value is read as a scribble) |
| Drug, strength, dose, frequency | unreadable | unreadable |
| Quantity, refills | unreadable | unreadable |
| Allergies | unreadable (read as "1~", a scribble) | unreadable |
| Answer | needs_clarification, confidence 0%, abstained, review: check every field | needs_clarification, confidence 0%, abstained, review: check every field |

Before this change photo A answered with a confidence of 16% and a date of 2020-02-07, and photo B with 0%. Now
neither shows a made-up value, but neither date is read: the network has only seen Pillow's one font drawn with
jitter or as thinned pen strokes, not real cursive, so real handwriting is mostly read as scribble. The external
set (below) is the way to measure and later fix that. After training on the handwriting fonts both photos read
exactly as above, field for field, and still do with the two networks, the plausibility checks and the date gate
([eval-handwriting-fonts.md](eval-handwriting-fonts.md)).

## External held-out set (`python -m app.ml.rx.external --dir <folder>`)

Reads the images and their answer keys (a `<id>.json` sidecar per image or a `prompts.jsonl` in the folder, the
format of the owner's portfolio-docs/rx-gpt/README.md), checks every key (required fields, known classes,
problems, drugs and daily frequencies, real dates, a class that agrees with the problem and with the rules on the
first medication line, `synthetic: true`) and that its image opens, and writes `<out>/external/manifest.jsonl`
pointing at the images where they are. All 1000 keys of the current prompts.jsonl pass. `--score` scores the
routed classifier on it per layout, capture, legibility, number of medications, class, problem, font and path,
with per-field "read" accuracy and the future-dated forms, using each key's own reference date (`--json` keeps
every row). `python -m app.data.prescriptions.render_external --prompts <prompts.jsonl> --out <folder>` draws the
keys in the 5 held-out TEST fonts, with the per-row plan in `external_fonts_manifest.jsonl`. The split is for
evaluation only: nothing in `train_reader.py` reads it.

## Limits

- Real handwriting: see the photos above. The generated handwriting is now 9 real training fonts plus the default
  one; on 5 held-out fonts the reader answers 129 of 1000 forms (55 right) and a field marked read is wrong 16 of
  1741 times (0.9%) ([eval-handwriting-fonts.md](eval-handwriting-fonts.md)). Real cursive still needs
  real examples or a provider such as Nova.
- The reader scores the first medication line only; extra lines are not read.
- The page finder needs a background clearly darker than the paper; a white sheet on a white desk is read as it
  is, without straightening.
- Label matching knows the label words listed above; a form whose labels are other words, or that has none (the
  external set's L5), is not read as a form and abstains.
