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
4. The rows are assembled as a form and parsed by B1's `parse_fields`, then B1's `classify_rules` decides.
5. Confidence: the weakest character probability over the rows the rules use (allergies, date, drug, sig),
   mapped by an isotonic calibration fitted on the validation split (`reader_calibration.json`). Below the
   threshold chosen on validation the answer is `needs_clarification` with the reason "low confidence" (the
   reader's own suggestion follows as a second reason). When the printed header names none of the form's
   prescribers (read on every validation and test image) the raw confidence is 0, and below the lowest
   validation confidence the calibrated value falls linearly to 0, so noise, a blank page or another document
   abstains (`test_an_unfamiliar_image_reads_with_low_confidence_and_abstains`).

No Tesseract at inference: CPU only, numpy and Pillow. The API image still installs Tesseract for the B1 path.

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

Test split, scored once at the end: 85.3% accuracy, macro F1 0.863 (B1: 62.9%, 0.667).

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
- The handwriting style is Pillow's bundled font with jitter, not real handwriting. These numbers say nothing
  about real prescriptions; that is the job of the Nova path.
