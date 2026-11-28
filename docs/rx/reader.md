# Prescription images, stage B2: the trained reader

The local classifier that Amazon Nova will later replace as primary. Results on the held-out test split are in
[eval-trained.md](eval-trained.md); the B1 baseline is [eval-rules-only.md](eval-rules-only.md). Synthetic data
only, and the dose table is illustrative, not clinical ([rules.md](rules.md)).

## What runs

1. `reader.py`: the red channel (drops the banner, watermark and stamp), deskewed with B1's projection-profile
   estimate, ink and paper levels stretched from percentiles (undoes low contrast).
2. Each value row of the form (prescriber line, allergies, date, drug line, sig, dispense, refills) is cut at its
   known position, resized to a 32-pixel strip, and a 28-pixel window centred on every column goes through a
   small MLP (`reader_model.npz`, under 1 MB, float16, loaded with `np.load(allow_pickle=False)`). It answers
   "which character is centred here", "space", "scribble" or "none". Peaks of P(character), with overlapping
   peaks suppressed by the expected glyph widths, give the row text; a space is inserted where the network gives
   a space at least `SPACE_P` between two characters.
3. The date row is snapped to the form's three strftime layouts (`clean_date`): spaces inside the date are
   ignored, a letter is read as the digit it resembles or as a separator, a month name goes to the single
   closest abbreviation. A string that is not a real calendar date stays unreadable.
4. Constrained re-reads of the sig, allergy and drug rows (next section): a missing tablet count and a strength
   that is not one of the drug's catalogue strengths are re-read from the network's column probabilities, and the
   sig wording and allergy note are snapped to the form's vocabulary.
5. The rows are assembled as a form and parsed by B1's `parse_fields`, then B1's `classify_rules` decides.
6. Confidence: the weakest character probability over the rows the rules use (allergies, date, drug, sig, and
   any digit a re-read chose),
   mapped by an isotonic calibration fitted on the validation split (`reader_calibration.json`). Below the
   threshold chosen on validation the answer is `needs_clarification` with the reason "low confidence" (the
   reader's own suggestion follows as a second reason). When the printed header names none of the form's
   prescribers (read on every validation and test image) the raw confidence is 0, and below the lowest
   validation confidence the calibrated value falls linearly to 0, so noise, a blank page or another document
   abstains (`test_an_unfamiliar_image_reads_with_low_confidence_and_abstains`).

No Tesseract at inference: CPU only, numpy and Pillow. The API image still installs Tesseract for the B1 path.

## Constrained re-reads (what changed after PR #62, and why)

PR #62's test errors were reads, not rules: 6 unsafe doses called `valid`, mostly a strength that lost a zero
("Gabapentin 30 mg" for 300 mg), and 5 allergy conflicts called `valid` because the allergy row was misspelled
past the rules' exact match. The error analysis on validation (88.0%) found the same two causes plus two more:
the sig's route and frequency wordings misread ("twioe daily", "BD", "oncedally") and the word "Take" misread
("Taike", "1ake"), which made `parse_fields` miss a dose; and a tablet count that the peak picker missed
("Take tablets by mouth"). The fixes make the read right instead of abstaining on it: no threshold or label
rule changed, and the abstain threshold stays at 0.55.

- `reread`: a constrained Viterbi read of a span of the strip with the network's own column probabilities. Each
  candidate string is placed at increasing columns (consecutive centres 0.55 to 1.5 of their mean advance apart,
  the renderer's handwriting jitter), scoring log P(character) at each centre and log P(none or space) at every
  column no character claims. A candidate that leaves a digit-shaped peak unexplained pays for it and one that
  invents a digit on paper pays too, so the number of digits is decided by the same probabilities as their values.
  This is the digit-count check: it needs no separate length head.
- Strength (`clean_strength`): the digits between the drug name and "mg" are checked against the drug's tablet
  strengths in the app's synthetic medication catalogue (`rules.TABLET_STRENGTHS_MG`, from the plausibility table
  in `app/data/prescriptions/spec.py`; illustrative synthetic data, not clinical data). On the list, the read
  stands (a space inside it is dropped: "50 0" is 500). Off the list, the span is re-read with the drug's
  strengths and the digits as read as candidates; a catalogue strength gets a prior of 5 in log-odds
  (`CATALOGUE_PRIOR`) and must have a weakest digit of at least 0.02 (`REREAD_MIN_P`). The digits as read stay
  in the race so a strength really written off the catalogue is not silently moved to the nearest one: on 150
  validation forms re-rendered with off-catalogue strengths (400 mg omeprazole and the like), every printed one
  is read as written with the prior at 0, 2 or 5 (at 0 and without the read as a candidate, 400 became 40, which
  would hide an unsafe dose). `test_a_printed_off_catalogue_strength_is_read_as_written` keeps that.
- Dose (`clean_dose`): when "Take" is followed directly by "tablet(s)", the gap is re-read with 1 to 12 as
  candidates. A scribbled (illegible) dose has no "tablet" after it, so it is never re-read.
- Sig (`clean_sig`): the last one to five words are snapped to the single closest route + frequency wording the
  form uses (`render.ROUTE_TEXT`, `FREQ_TEXT`; similarity at least 0.6), the first word to "Take", and a digit
  glued to "tablets" is split off.
- Allergies (`clean_allergies`): the row is snapped to the closest allergy note the generator writes (the
  drug-class conflicts and the harmless ones; similarity at least 0.6), and every allergy term of the rules of 5
  letters or more found as a near match (0.8) in the read row is appended if the snap did not give it, so a note
  listing two allergies never loses one. The rules' existing check then matches the term against the drug's
  class (`rules.allergy_conflict`).

Validation, one step at a time (same weights; each step alone and then together):

| Step | Validation accuracy | Flagged forms called `valid` |
|---|---:|---:|
| PR #62 reader | 88.0% | 13 |
| + strength check and re-read only | 89.1% | 13 |
| + sig snap (wording and "Take") only | 92.9% | 12 |
| + allergy snap only | 90.4% | 2 |
| strength + sig + allergies | 96.7% | 1 |
| + dose re-read (shipped) | 98.0% | 1 |

On validation the flagged forms called `valid` were mostly allergy notes (11 of 13), on test mostly strengths;
both are fixed at the source. The thresholds (0.6, 0.8, 0.02) were set before the runs and checked for
sensitivity, not tuned: moving any one of them (0.5 or 0.7 for the snaps, 0.005 or 0.1 for the re-read floor)
changes validation accuracy by at most one image.

Tried and not shipped (no validation gain):

- Targeted augmentation: retraining with 450 or 1500 extra handwriting-style forms that write zero-heavy
  strengths (10 to 2000 mg, trailing and doubled zeros) and the generator's drug-class allergy notes. Strength
  and allergy reads improved (strength errors 11 to 6), but dose reads got worse (28 to 65 errors) and validation
  accuracy fell: 84.0% for both without the re-reads (88.0% for the shipped weights), 95.8% and 97.1% with them
  (98.0%). The committed weights are unchanged.
- Taking the month name of a date only from the letters before the first digit (`clean_date`): no change on
  validation, reverted.
- A separate digit-count head: not trained, since the constrained re-read already decides the digit count from
  the network's none probabilities and the strength errors on validation went from 11 to 1 without it.

## Training (`train_reader.py`)

- Images: the 2100-image train split of B1's 3000-image set plus 2910 more from generator chunks seeded past the
  split (seed + 100000 + k), 5010 in all. The validation and test splits are never used for training.
- Labels: the renderer is replayed with a tracing copy of its glyph writer (same random draws in the same order),
  so the centre of every character is known exactly; `test_traced_render_draws_exactly_what_render_draws` checks
  the traced image equals `render()` pixel for pixel. Windows on a centre (plus or minus one pixel) carry that
  character; midpoints between characters and random columns at least 2 pixels from any centre are "none".
- Model: scikit-learn `MLPClassifier`, one hidden layer of 512, Adam, 12 epochs over about 2.6 million windows,
  trained in chunks so the uint8 windows never become one float array. About 5 minutes on a laptop CPU.
  The weights are exported as plain arrays and the forward pass is numpy, so serving does not need scikit-learn
  to match the training version.

## Choices, by validation results

All comparisons below are on the 450-image validation split; the test split was scored once, at the end.

| Step | Validation accuracy | Handwriting-style accuracy | Handwriting-style date read |
|---|---:|---:|---:|
| Pilot: 400 images, 24-pixel strips, 256 hidden, greedy peaks | 50.0% (150 images) | 31.3% | 9.6% |
| Best-path (CTC-style) decoding instead of peaks | 36.7% (150 images) | 30.1% | 0.0% |
| 2100 images, 32-pixel strips, 512 hidden, peaks with width-aware suppression | 65.1% | 35.6% | 42.3% |
| + spaces where P(space) at least 0.3 between two characters | 76.2% | 56.5% | 43.9% |
| + date row snapped to the form's layouts | 82.4% | 67.8% | 80.3% |
| + 5010 training images, 12 epochs (shipped) | 88.0% | 77.4% | 90.4% |

Tried and not adopted: geometric space insertion from glyph gaps (helped handwriting, broke printed dates:
validation accuracy 38% to 54%, against 76% with the network's spaces); best-path decoding (needs a model trained on every column); a two-layer
512-256 network on 5010 images (stopped: training on one CPU core was too slow to iterate on).

Test split, scored once at the end: 85.3% accuracy, macro F1 0.863 (B1: 62.9%, 0.667). With the constrained
re-reads above (validation 98.0%): 96.2%, macro F1 0.955.

## Options considered

- Better Tesseract preprocessing: B1 already tried upscaling, median filters, other page segmentation modes and
  a date-only pass; none moved handwritten dates by more than a few images. The failure is the per-glyph jitter
  and overlap, not the image quality.
- A CNN or gradient-boosted model classifying the whole image into the four labels: the label depends on
  arithmetic across fields (strength x tablets x times per day against a per-drug maximum, a date against a
  reference date), which a direct classifier would have to learn from a few thousand images, and it would give
  no fields to show or explain. Reading the fields and keeping the rules keeps every decision explainable.
- Combining OCR text with the reader: the reader alone reads printed forms at least as well as Tesseract on
  validation (printed accuracy 100.0%, against 95.8% for OCR on test in B1), so OCR adds a Tesseract
  dependency without a measured gain. It stays as the B1 path.
- Pretrained OCR or handwriting models: excluded (no downloaded weights).

## Limits

- The reader knows this synthetic form's layout: row positions, fonts and date layouts. A different form
  needs new row positions and retraining. An unknown image is resized to 1200 x 900 and will usually read with
  low confidence, which the abstain path turns into `needs_clarification`.
- The re-reads know this form's vocabulary too: its route and frequency wordings, its allergy notes and the
  catalogue's tablet strengths. Text outside that vocabulary is kept as read (a wording that matches nothing, an
  off-catalogue strength the network reads clearly), so it reaches the rules unchanged rather than guessed.
- The handwriting style is Pillow's bundled font with jitter, not real handwriting. These numbers say nothing
  about real prescriptions; that is the job of the Nova path.
