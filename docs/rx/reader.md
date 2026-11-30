# Prescription images, stage B2: the trained reader

The local classifier that Amazon Nova will later replace as primary. Results on the held-out test split are in
[eval-trained.md](eval-trained.md); the B1 baseline is [eval-rules-only.md](eval-rules-only.md). Photos, other
layouts, future dates, field status and the provider chain: [layouts.md](layouts.md). Synthetic data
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
3. The date row is re-read as a real calendar date (`reread_date`, section "Date re-read
   and dose check" below), and the year's last digit gets a second opinion from `reader_year.npz` (section
   "Year misreads"); when the peak read of step 2 is already a real date and the re-read beats it only
   weakly (`DATE_KEEP_MARGIN`), the peak read is kept. Only when that re-read cannot place a date on the row does the older snap to the
   form's three strftime layouts (`clean_date`) stand: spaces inside the date are ignored, a letter is read as
   the digit it resembles or as a separator, a month name goes to the single closest abbreviation, and a string
   that is not a real calendar date stays unreadable.
4. Constrained re-reads of the sig, allergy and drug rows (next sections): a missing tablet count, a tablet
   count that disagrees with the quantity dispensed (`check_dose`) and a strength that is not one of the drug's
   catalogue strengths are re-read from the network's column probabilities, and the sig wording and allergy note
   are snapped to the form's vocabulary.
5. The rows are assembled as a form and parsed by B1's `parse_fields`, then B1's `classify_rules` decides.
6. Confidence: the weakest character probability over the rows the rules use (allergies, date, drug, sig, and
   any digit a re-read chose; for the date row, the weakest digit of the date chosen at the re-read's columns),
   mapped by a logistic calibration fitted on the validation split (`reader_calibration.json`). Below the
   abstain threshold (0.55, kept fixed; validation macro F1 alone would pick 0.95) the answer is `needs_clarification` with the reason "low confidence" (the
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

## Date re-read and dose check (what changed after PR #65, and why)

After PR #65 every flagged form called `valid` on test was one misread digit at high confidence: two expired
forms whose year 2025 was read as 2026, and two unsafe doses whose tablet count was read smaller. Validation
said the same thing in more volume: all 9 errors on the 450 validation images were date reads (one 2025 read as
2026, the rest dates the layout snap could not parse, sent to `needs_clarification`), and the date was read
exactly on 94.9% of them. On 1200 more validation forms (chunk seeds + 200000, never used for training or test)
the date caused 28 of 39 errors. No threshold or rule changed; the abstain threshold stays at 0.55.

Root cause of the year misread, on the validation form `c070_rx_028`: the "5" of 2025 overlaps the bold "2"
before it. The peak picker reads each character at the column where P(character) peaks; that column (41) sees
part of the "2" and says "6" at 0.998, while the two columns to its right say "5" at 0.85 and 0.78. The digit is
right in the probabilities and wrong in where it was read.

- `place`: the constrained Viterbi under `reread`, generalised from one character per slot to a set of allowed
  characters per slot (`reread` now calls it; its results are unchanged, checked image by image on validation).
- Date (`reread_date`): each of the form's layouts (MM/DD/YYYY, YYYY-MM-DD, and "Mon DD, YYYY" once per month
  name) is placed on the date row with digit slots, and the best-scoring layout is kept. With the slots' columns
  fixed, every real calendar date from 2000-01-01 to today in that layout is scored by the network's digit
  probabilities at those columns, and the best is the read. So a digit is read where the whole date puts it, and
  impossible reads are out of the race: a day 39, a month 00 and a year after today (today is the rules'
  reference date, `rules.REFERENCE_DATE`). Since the layout-free reader, dates up to five years after today are in
  the race too, when the pixels clearly say so, and the rules flag them as dated in the future
  ([layouts.md](layouts.md), "Future dates"). There is no
  prior on how old a date is: the pixels decide between possible dates. The date row's confidence becomes the
  weakest digit of the chosen date.
- On the plausibility checks proposed for the date: the form prints one date (written) and no issue or expiry
  date (the footer only says "Valid for 1 year from the date written"), so there is no second date to check the
  year against. A check that only fires on an implausible date (after today, or unparseable) misses the case
  above, since 2026-04-22 is a plausible date; it was measured (below) and the re-read on every form is better.
- Dose (`check_dose`): the form prints no days supply, but the quantity dispensed is tablets x times a day x a
  days supply of the app's synthetic catalogue (30, 60 or 90 days, `app/data/ingest_synthea.py`, the same
  catalogue the strength check uses). When the count read between "Take" and "tablet(s)" gives no catalogue
  supply with the quantity and frequency read, the gap is re-read over 1 to 12 with `reread`, the counts that do
  give one get a prior of 5 in log-odds (`DOSE_QUANTITY_PRIOR`, the strength check's value), and the re-read is
  used only if it is one of them with a probability of at least 0.02. The quantity is the less reliable field
  (95.6% exact on validation, crossed-out attempts), so a count the network reads clearly is not moved by it: of
  the 43 validation forms whose quantity as read fits no catalogue supply with the true count, 42 keep the right
  count and the other was unreadable before the check as well.
  A scribbled dose has no count to re-read and stays illegible.

Validation, one step at a time (same weights). "Stress" is 450 unsafe-dose forms from chunk seeds + 300000
(validation only), made because a tablet count read smaller never happens in the 1650 forms above:

| Step | Validation (450) | Second validation set (1200) | Stress: `unsafe_dose` recall | Flagged called `valid` (val / second / stress) |
|---|---:|---:|---:|---:|
| PR #65 reader | 98.0% | 96.8% | 0.980 | 1 / 0 / 1 |
| + date re-read only when the date is implausible | 99.3% | 99.0% | 0.978 | 2 / 0 / 1 |
| + date re-read on every form | 99.6% | 99.1% | 0.978 | 1 / 0 / 1 |
| + dose check only | 98.0% | 96.9% | 0.991 | 1 / 0 / 0 |
| date re-read + dose check (shipped) | 99.6% | 99.3% | 0.989 | 1 / 0 / 0 |

Date read exactly: 94.9% to 98.4% on validation, 94.2% to 98.1% on the second set. Across the 2100 validation forms
the re-read fixes 90 date reads and breaks 9 that the peak picker had right (5 with the keep margin below). The one
flagged form still called `valid` on validation is `c077_rx_028`, an expired 01/12/2025 whose "5" sits under the
"2": the network says 6 (0.82 to 0.92) or s, and 5 at most 0.06, so no re-read of these probabilities finds it;
before, the day was unreadable and it went to `needs_clarification`. The dose prior is not sensitive: 2, 5 or 8
give the same results; 0 loses the stress form it is for.

Tried and not shipped:

- Deciding each peak's character from the mean probability over its column and the two beside it (all rows):
  validation 98.0% to 98.4%, but the overlapping "5" above stays a 6, since the peak column itself is off.
- In the date re-read, counting a letter's probability for the digit it resembles (o, O, D for 0; l, I, i for
  1; s, S for 5; z, Z for 2; B for 8): no gain on validation (99.6% either way) and a new error on the second
  set (a "D"-shaped left edge of a 6 read as 0). Not used.
- Scoring the dates on the mean probability over each digit's column and its neighbours: the date read improves
  (98.4% to 99.3% on validation) but two expired forms on the second set read 2025 as 2026 (a 6 next door bleeds
  into the 5). Flagged forms called `valid` is the costly error, so not used.

Keep margin (`DATE_KEEP_MARGIN`; looked for after the draft of this PR was scored on test, chosen on validation
only). All 9 reads the re-read broke on validation are a real date read right by the peak picker and moved by the
re-read, each by one digit of the day (28 to 26, 16 to 10, 05 to 06, ...); none of them is a year. So when the peak
read (after `clean_date`) is a real date up to today and the re-read's best date beats it by less than a margin in
summed log probability of the digits at the re-read's columns, the peak read is kept, and the date row's confidence
is its weakest digit at those columns. On the 24 validation forms where both reads are real dates and disagree, the
re-read's lead is 0.0 to 0.6 on four broken reads, 1.5 to 3.6 on the other five, and 1.7 or more on all 15 it fixes
(the smallest is `c070_rx_028`, the overlapping "5" above, at 1.7). Margin 1.0 keeps 4 of the 9 and loses none of
the 90 fixes; every margin from 0.6 to 1.4 gives the same reads, 1.5 keeps a fifth, and 2.0 loses `c070_rx_028` (an
expired form back to `valid`). The margin only moves reads that the rules label the same way, so validation
accuracy and flagged forms called `valid` do not change:

| Date re-read | Validation (450) | Second set (1200) | Stress: `unsafe_dose` recall | Date read exactly (val / second / stress) |
|---|---:|---:|---:|---:|
| Always replaces the peak read (PR #73 draft) | 99.6% | 99.3% | 0.989 | 98.4% / 98.1% / 98.9% |
| Keeps a real peak read it beats by less than 1.0 (shipped) | 99.6% | 99.3% | 0.989 | 98.4% / 98.4% / 98.9% |

A margin on the year digits only, as first proposed for the test form whose 2025 became 2026, changes nothing on
validation: no validation read had its year moved by the re-read. That test form is not held by the margin either
(eval-trained.md).

Calibration. The isotonic map refitted on validation for this PR (450 forms, 2 wrong rules labels) is a step: 0.92
for a raw confidence from 0.0005 to 0.31 and 1.0 above, so almost every image gets the same value and right and
wrong answers are tied. It is replaced by a logistic map, P(right) = sigmoid(a x logit(raw) + b), fitted by maximum
likelihood on the same 450 validation forms (a = 0.69, so a temperature of 1.44 with a bias b = 5.46), strictly
increasing, so it keeps the reader's ranking. A temperature alone (no bias) cannot fit: it keeps a raw confidence
of 0.5 at 0.5, while 98.5% of the validation forms with a raw confidence from 0.4 to 0.6 are right (ECE 0.196 on
the second set). The floor is unchanged: below the lowest raw confidence seen on validation the map falls linearly
to 0. Scored on the validation sets it was not fitted on (shipped reader, threshold 0.55 for both):

| Map, fitted on the 450 validation forms | Scored on | ECE | Brier | AUROC (right above wrong) | Abstained (wrong / right) |
|---|---|---:|---:|---:|---:|
| Isotonic (PR #73 draft) | second set, 1200, 9 wrong | 0.006 | 0.0085 | 0.484 | 0 / 1 |
| Logistic (shipped) | second set, 1200, 9 wrong | 0.006 | 0.0081 | 0.779 | 0 / 1 |
| Isotonic (PR #73 draft) | stress set, 450, 5 wrong | 0.009 | 0.0109 | 0.588 | 0 / 0 |
| Logistic (shipped) | stress set, 450, 5 wrong | 0.010 | 0.0110 | 0.878 | 0 / 0 |

Reliability on the second set: isotonic puts 1199 forms in the 0.9 to 1.0 bin (mean 0.998, 99.2% right) and one in
0.0 to 0.1; the logistic map does the same, with that one form at 0.16. Fitted the other way round (on the second
set, scored on the 450), the logistic map gives ECE 0.005 and AUROC 0.987 against 0.003 and 0.913. So the
calibration error is the same and the ranking is kept, and the logistic map is shipped. What it does not do is make
the abstain path catch the errors left: the least confident validation forms are still almost all right, so every
wrong rules label on the held-out sets is calibrated at 0.99 or more and the 0.55 threshold (kept) answers them. A
stricter threshold would need errors that the raw confidence sees; these are misreads the network makes with
confidence.

## Pharmacist review (what changed after PR #73, and why)

PR #73 left two open items: three expired test forms read with a 2026 year and called `valid`, and an abstain
path that does not separate right from wrong (every wrong rules label on the held-out sets is calibrated at 0.96
or more). This version adds a review outcome next to the label and keeps every label as it was.

- `needs_review` (`classifier.review_outcome`): a pharmacist must confirm the result when any of these hold: the
  calibrated confidence is under the abstain threshold (0.55); the date row's re-read disagreed with its first
  read (`Reading.rereads` holds "date", and `Reading.first_date` the first read); or the tablet count or the
  strength came from a re-read (`clean_dose`, `check_dose`, or `clean_strength` off the catalogue). Snapping the
  sig wording and the allergy note to the form's vocabulary does not count. Each cause comes with a plain sentence
  saying what to check (`review_reasons`), and the API returns `needs_review`, `review_reasons` and `rereads`; the
  audit row records `needs_review` only.
- Measured on validation first (rules labels, same reader and calibration; a wrong label is one the rules get
  wrong before the abstain path):

| Set | Wrong labels | Wrong sent to review | Right sent to review | By cause (right sent): low / date / dose / strength |
|---|---:|---:|---:|---:|
| Validation (450) | 2 | 2 | 35 of 448 (7.8%) | 1 / 18 / 11 / 7 |
| Second validation set (1200) | 9 | 1 | 105 of 1191 (8.8%) | 1 / 66 / 23 / 19 |
| Test (450, scored once at the end) | 6 | 3 | 41 of 444 (9.2%) | 0 / 21 / 17 / 4 |

  (Causes overlap, so the by-cause counts add up to more than the total.) Every right answer sent to review is a
  handwriting-style form; no printed form is. On validation both wrong labels are caught: `c077_rx_028` (expired
  01/12/2025 read as 2026) by the date disagreement, and a valid form whose year 2026 was read as 2006 by the
  date disagreement and the low confidence. The 9 wrong labels on the second set are not date errors: 8 are
  valid or unsafe-dose forms called `needs_clarification` (a field the rules could not read cleanly, read on the
  first pass with high confidence) and one valid form called `unsafe_dose`; the review catches one of them (a
  re-read tablet count). None of the 9 is a flagged form called `valid`. On test the review catches 3 of 6: one of
  the three expired forms called `valid` (`05/15/2025` whose first read was right and whose re-read moved it to
  2026) and the two forms whose year the re-read made older (2020, 2006). The other two expired forms called
  `valid` were read as 2026 on the first pass and by the re-read alike, so nothing disagrees and the review cannot
  see them.
- The root fix for the expired misreads was tried and not shipped. On the overlapping "5" (the peak column sees
  the "2" before it), the date re-read was scored with each digit's best probability over its column and the
  columns beside it (a local maximum instead of the placed column; the mean was tried for PR #73), for every
  digit and for the year's last two digits only. Neither holds on validation:

| Date re-read scoring | Validation: date exact / rules wrong / flagged called `valid` | Second set: same |
|---|---:|---:|
| Placed column (shipped) | 443 / 2 / 1 | 1181 / 9 / 0 |
| Best of column and neighbours, every digit | 443 / 2 / 2 | 1175 / 11 / 1 |
| Best of column and neighbours, year's last two digits | 443 / 1 / 1 | 1180 / 10 / 1 |

  The year-only variant fixes the 2056-to-2006 form on validation but not `c077_rx_028`, and adds a flagged form
  called `valid` on the second set (a neighbouring 6 bleeds into a 5, as with the mean). The test split was not
  scored with either variant. The weights, the keep margin and the threshold are unchanged, so test accuracy
  (98.7%) and the CI floors are unchanged.

## Year misreads (diagnosis after PR #91)

Every year misread on the validation sets, plus a third validation set made for this: 450 expired forms from chunk
seeds + 400000 (never used for training or test; the second set has no year misreads, so it cannot show the
problem). Columns: the wrong digit, the network's probability of the true digit at the column the date re-read
placed it on, its best probability within 3 columns, the gap to the previous digit's column against the mean
digit advance (9.7 strip pixels), and how much better the misread string scores than the true string when each
is placed freely on the row (positive: the decoding prefers the misread). The test rows are listed for the
diagnosis only; no choice was made on them.

| Set | Form | True date | Read | Digit | P(true) at column | Best P(true) within 3 (offset) | Gap to previous digit | Lead of misread |
|---|---|---|---|---|---:|---:|---:|---:|
| validation | `c077_rx_028` | 2025-01-12 | 2026-01-12 | 5 as 6 | 0.056 | 0.056 (0) | 10 | 2.79 |
| validation | `c081_rx_022` | 2026-09-30 | 2006-09-30 | 2 as 0 | 0.000 | 0.164 (+1) | 7 | -2.87 |
| expired set | `estress017_rx_016` | 2025-08-31 | 2026-08-31 | 5 as 6 | 0.001 | 0.763 (+1) | 10 | 0.27 |
| expired set | `estress019_rx_020` | 2025-09-06 | 2026-09-06 | 5 as 6 | 0.212 | 0.763 (+1) | 9 | 1.31 |
| expired set | `estress023_rx_022` | 2025-07-15 | 2026-07-15 | 5 as 6 | 0.009 | 0.202 (+2) | 8 | 1.75 |
| expired set | `estress036_rx_025` | 2025-07-31 | 2026-07-31 | 5 as 6 | 0.020 | 0.719 (+1) | 10 | 2.94 |
| expired set | `estress050_rx_015` | 2025-04-13 | 2026-04-13 | 5 as 6 | 0.068 | 0.394 (+2) | 9 | 1.93 |
| expired set | `estress088_rx_002` | 2025-04-04 | 2026-04-04 | 5 as 6 | 0.614 | 0.692 (+1) | 9 | -0.27 |
| expired set | `estress096_rx_029` | 2025-03-11 | 2026-03-11 | 5 as 6 | 0.082 | 0.960 (+1) | 8 | 2.42 |
| expired set | `estress131_rx_028` | 2025-05-06 | 2026-05-06 | 5 as 6 | 0.286 | 0.597 (-1) | 7 | 0.61 |
| test | `c087_rx_005` | 2025-05-15 | 2026-05-15 | 5 as 6 | 0.012 | 0.487 (-1) | 10 | 0.56 |
| test | `c088_rx_002` | 2025-02-20 | 2026-02-20 | 5 as 6 | 0.060 | 0.825 (-1) | 7 | 2.06 |
| test | `c088_rx_006` | 2026-10-04 | 2020-10-04 | 6 as 0 | 0.003 | 0.008 (+1) | 10 | 4.23 |
| test | `c099_rx_005` | 2026-10-31 | 2006-10-31 | 2 as 0 | 0.000 | 0.005 (-1) | 8 | 1.81 |
| test | `c099_rx_024` | 2025-08-29 | 2026-08-29 | 5 as 6 | 0.004 | 0.883 (+2) | 10 | 3.74 |

Read: every expired form called `valid` is the last year digit, a 5 read as 6. At the column where the date is
placed the network gives the 5 little probability (under 0.1 on 9 of the 12), and the misread string wins the free
placement too (lead above 0 on 11 of 12), so this is the network, not the placement: it says 6 where a 5 is
written. A 5 usually does show one or two columns away (best 0.49 to 0.96 on 9 of 12), the trace of a glyph whose
left part the network takes for a 6. The expired set reads 8 of 450 forms (1.8%) with a 2026 year. In training,
nine forms in ten carry a date from the last 60 days, so "2026" is far more common than "2025"; the fix tried is
in the training data (next section).

Tried and not shipped: retraining with 900 extra expired forms (`train_reader.py --old-dates 900`, chunks seeded
at seed + 600000, 5910 images in all; same seed, size and epochs as the committed weights). Rules labels on the
validation sets, committed weights against the retrained ones:

| Set | Accuracy | Flagged called `valid` | Year misreads | Date read exactly |
|---|---:|---:|---:|---:|
| Validation (450) | 448 -> 447 | 1 -> 0 | 2 -> 0 | 443 -> 444 |
| Second validation set (1200) | 1191 -> 1191 | 0 -> 0 | 0 -> 1 | 1181 -> 1183 |
| Expired set (450) | 442 -> 445 | 8 -> 4 | 8 -> 5 | 432 -> 438 |

It fixes `c077_rx_028` and halves the expired forms called `valid` on the expired set, but the acceptance rule
(on both validation sets: flagged called `valid` does not rise, year misreads fall, accuracy does not drop) fails
twice: validation accuracy drops by one (three valid forms become `needs_clarification` from other fields while
the two year errors are fixed), and the second set gains a year misread (a 2026 read as 2025, so a
`needs_clarification` form becomes `expired`) along with label churn in both directions on 16 forms. Retraining
moves every row, not only the year, as the augmentation for PR #65 did. The committed weights stay; the test split
was not scored with the retrained reader.

Shipped: the retrained network as a second opinion on the year's last digit only (`reader_year.npz`,
`year_second_opinion` in reader.py). The committed `reader_model.npz` still reads every row; after the date re-read
has placed the date, the year model is run on the date row and asked only about the column of the year's last
digit. If its probability for another digit (one that keeps a real date no later than today) leads the digit as
read by at least 0.3 (`YEAR_MARGIN`), that digit replaces it; the date row's confidence becomes the lower of the two
and the date counts as re-read, so the result goes to a pharmacist's review. No other digit, field or row can
change. The margin was chosen on the validation sets (0.3, 0.5, 0.7 and 0.9 tried; looking one or two columns
either side changed nothing):

| Set | Accuracy | Flagged called `valid` | Year misreads | Overrides right / wrong | Labels changed on forms whose year was already right |
|---|---:|---:|---:|---:|---:|
| Validation (450) | 448 -> 448 | 1 -> 1 | 2 -> 2 | 0 / 0 | 0 |
| Second validation set (1200) | 1191 -> 1191 | 0 -> 0 | 0 -> 0 | 0 / 0 | 0 |
| Expired set (450) | 442 -> 444 | 8 -> 6 | 8 -> 6 | 2 / 0 | 0 |
| Test (450, scored once at the end) | 444 -> 445 (98.9%) | 3 -> 2 | 5 -> 4 | 1 / 0 | 0 |

(Rules labels, before the abstain path.) At 0.5 and above it makes one override on the expired set, also right.
Of the three expired test forms called `valid`, `c099_rx_024` (08/29/2025) is now read right and labelled
`expired`; `c087_rx_005` and `c088_rx_002` are still read as 2026: the year model, asked at the column the re-read
placed the digit on, does not lead by 0.3 there. `c077_rx_028` on validation is the same case. It is a small gain
(2 of 8 on the expired set, 1 of 3 on test) with no measured cost; the cases left need a reader that sees the 5
where the date is placed, which the full retrain did and could not keep the other rows unchanged.

Retrained after PR #97: the year model only, on year-digit crops that reproduce the failure shapes in the table
above (`train_reader.py --old-dates 900 --year-aug 16`). Every training image (the same 5910 forms) adds 16
degraded windows on its date row's last year digit, labelled with the digit written: the digit before it pressed 2
to 4 pixels into it, the window 1 or 2 columns off the centre, blur, low contrast with noise, and thinner strokes
(`year_digit_windows`). They come from their own random stream, so all other windows are the same as before. The
committed `reader_model.npz`, the rules and the 0.3 margin are unchanged (0.2 and 0.5 tried on validation: same on
the first two sets; on the expired set 0.2 fixes one more form, 0.5 is the same as 0.3). Shipped year model
against the retrained one, rules labels:

| Set | Accuracy | Flagged called `valid` | Year misreads | Overrides right / wrong | Labels changed on forms whose year was already right |
|---|---:|---:|---:|---:|---:|
| Validation (450) | 448 -> 448 | 1 -> 1 | 2 -> 2 | 0 / 0 | 0 |
| Second validation set (1200) | 1191 -> 1191 | 0 -> 0 | 0 -> 0 | 0 / 0 | 0 |
| Expired set (450) | 444 -> 449 | 6 -> 1 | 6 -> 1 | 7 / 0 (was 2 / 0) | 0 |
| Test (450, scored once at the end) | 445 -> 447 (99.3%) | 2 -> 0 | 4 -> 2 | 3 / 0 (was 1 / 0) | 0 |

All three expired test forms are now read with a 2025 year and labelled `expired` (`c087_rx_005`, `c088_rx_002`,
`c099_rx_024`). The two test year misreads left are not 5 as 6 (`c088_rx_006` 6 as 0, `c099_rx_005` 2 as 0).
`c077_rx_028` on validation is still read as 2026, and on the expired set `estress096_rx_029` still is.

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
re-reads above (validation 98.0%): 96.2%, macro F1 0.955. With the date re-read and the dose check (validation
99.6%): 98.7%, macro F1 0.977. With the keep margin and the logistic calibration (validation 99.6%): 98.7%, macro
F1 0.977, date read exactly 97.8% (97.6%).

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

- This reader knows this synthetic form's layout: row positions, fonts and date layouts. Other forms and photos
  go to the layout-free reader ([layouts.md](layouts.md)). An unknown image is resized to 1200 x 900 and will usually read with
  low confidence, which the abstain path turns into `needs_clarification`.
- The date re-read has no prior on a date's age, so a year it cannot see well can come out older than written
  (two test forms read 2020 and 2006 become `expired`), and it overrides a correct peak read now and then: 9 of
  2100 validation forms, 5 with the keep margin, which holds only weak disagreements; one test form whose 2025
  became 2026 is past the margin. It also assumes 2000-01-01 or later.
- The dose check relies on the catalogue's days supply (30, 60, 90); a quantity written for another supply never
  triggers it, and the count is kept as read.
- The re-reads know this form's vocabulary too: its route and frequency wordings, its allergy notes and the
  catalogue's tablet strengths. Text outside that vocabulary is kept as read (a wording that matches nothing, an
  off-catalogue strength the network reads clearly), so it reaches the rules unchanged rather than guessed.
- The handwriting style is Pillow's bundled font with jitter, not real handwriting. These numbers say nothing
  about real prescriptions; that is the job of the Nova path.
