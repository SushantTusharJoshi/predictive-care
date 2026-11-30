# Card: claim reliability

Code: `_apply_in_place` (the rule; `apply_event` and `replay` call it) and `summarize` in [backend/app/services/claim_reliability.py](../../backend/app/services/claim_reliability.py),
backfill in [backend/app/data/backfill_claim_reliability.py](../../backend/app/data/backfill_claim_reliability.py),
clinical reference tables in [backend/app/services/med_knowledge.py](../../backend/app/services/med_knowledge.py).
Tests: [backend/tests/test_claim_reliability.py](../../backend/tests/test_claim_reliability.py).

## What it does

A patient answers "Taken" or "Not taken" to dose reminders. Those answers are claims. This model checks the claims
against two things the patient does not type in: pharmacy refills and ER visits. From the checks it estimates how
often this patient's claims hold up (the reliability), and gives clinicians an effective adherence number that leans on
the patient's own answers only as far as they have earned it.

Who sees it: physician and nurse, as `claim_reliability` in `GET /patients/{ref}` (field group `model` in
`app/services/visibility.py`). The pharmacist sees adherence as before. Coordinator, admin and the patient never get
the field; the patient portal shows only their own taken and not-taken counts.

## The math in plain words

1. Every stored event is read in date order: diagnoses, medicines on the list, dose answers, refills, ER visits.
   Medicine names are first reduced to one ingredient (no strength, salt, form or brand: "Glucophage 500 MG Oral
   Tablet" and "metformin" are the same medicine).
2. A check happens when:
   - a refill closes a refill period in which the patient claimed doses, every claimed day fitted the previous
     refill's supply, and no related ER visit fell in it: one check that confirms the claims;
   - the patient claims doses on more days than the last refill could supply (plus a grace of a few days): one check
     that contradicts them;
   - the patient lands in the ER for a reason that relates to a condition they actually have (from their diagnoses),
     after saying "Taken" on most answers of the 14 days before for a medicine that treats that condition: one check
     against. A direct link (chest pain with coronary disease, shortness of breath with asthma) counts in full; a
     risk-factor link (chest pain with high blood pressure or diabetes) counts half. Injuries, infections, check-ups
     and any reason not in the table never count;
   - a medicine the patient answers about has never been refilled, but another medicine for the same condition is:
     each refill of that other medicine is a half-weight check, for the claims when it came on time, against them when
     the supply lapsed while the answers said "Taken". Refills of medicines for other conditions are not evidence.
3. Reliability starts as a coin flip, Beta(1, 1). Each confirming check adds its weight (1, or 0.5 for a partial
   check) to the first number, each contradicting one to the second. Older checks fade: every check loses half its weight each half-life.
4. The reliability is the average of that Beta; the 90 % interval is its 5th to 95th percentile.
5. The label compares the interval with a coin flip: low end above one half is Consistent, high end below one half is
   Not consistent, an interval across the middle with checks both ways is Mixed, and fewer than the minimum checks or a
   one-sided interval that still crosses the middle is Not enough data, with what is missing in plain words.
6. Effective adherence = w x claimed adherence + (1 - w) x refill-based adherence, where w is the low end of the
   interval. Few or mixed checks keep w small, so refills decide; a long run of confirmed claims raises w, so the
   patient's own answers count more (and clinicians can trust them, making room for emergencies).

One rule, `_apply_in_place`, does all of this one event at a time. The backfill replays a patient's whole history through
it; a new dose answer, a refill recorded by a pharmacist (`POST /patients/{id}/refills`), a visit recorded by a
physician or nurse (`POST /patients/{id}/encounters`) and a confirmed prescription each apply one more event to the
saved state, in the same transaction that writes the row. A test replays random histories both ways and checks
the states are equal. An event that sorts before the last one applied (backdated) triggers a full replay instead.

## Constants (all in one place, each with its reason in the code)

| Name | Value | Why |
|---|---|---|
| `PRIOR_A`, `PRIOR_B` | 1, 1 | Uninformative: before any check a claim is as likely true as false |
| `HALF_LIFE_DAYS` | 180 | Two 90-day refill cycles; with 60 days a 90-day-refill patient could never reach Consistent |
| `ER_LOOKBACK_DAYS` | 14 | Claims close enough to the visit to be about the same illness |
| `ER_CLAIMED_SHARE` | 0.8 | The patient said "Taken" on most answers (4 in 5) before the visit |
| `REFILL_GRACE_DAYS` | 3 | Spare tablets, an early pickup, a refill logged a day late |
| `ER_PARTIAL_WEIGHT` | 0.5 | A risk-factor link is weaker evidence than the condition's own emergency |
| `PARTIAL_REFILL_WEIGHT` | 0.5 | Another medicine's refill shows the condition is treated, not that this medicine was taken |
| `MIN_EVIDENCE` | 3 | Less evidence than this (partial checks count half) is not labelled |
| `INTERVAL` | 0.90 | A 1-in-20 chance on each side |
| `med_knowledge.INDICATIONS` | 10 ingredients | What each medicine treats, by class, with a source per row (FDA label, BNF) |
| `med_knowledge.ER_REASONS` | 8 reasons | Which conditions an ER reason is an emergency of, or a risk-factor link to (ACC/AHA, GINA, GOLD, ADA) |

Not enough data comes from the patient's own checks (their count and the interval they produce), not from a global
rule about history length.

## Running the backfill

Read and derive only. It reads `adherence_events`, `pharmacy_refills`, `encounters`, `diagnoses` and `medications`,
writes only
`claim_reliability_state` (creating it if missing), and never changes or deletes a source row. It is idempotent: a
second run writes the same states.

```bash
cd backend
python -m app.data.backfill_claim_reliability --dry-run   # label counts by history depth, nothing written
python -m app.data.backfill_claim_reliability             # write the states, then print the same table
python -m app.data.backfill_claim_reliability --attribution   # also: labels without partial checks, naming-only mismatches
```

Production, after review and merge: deploy the API (its start creates the table), take the backup in
[docs/ops/staging-and-backups.md](../ops/staging-and-backups.md), then run the dry run and the backfill inside the
production API service (`railway ssh -e production -s predictive-care-api -- python -m app.data.backfill_claim_reliability --dry-run`,
then without `--dry-run`). Compare the printed table with the staging one below. To undo, `DROP TABLE
claim_reliability_state`: nothing else depends on it, and the API replays a patient in memory when no saved state
exists.

### Linked refills (synthetic, owner approved 2026-11-29)

Script: [backend/app/data/add_linked_refills.py](../../backend/app/data/add_linked_refills.py).
Tests: [backend/tests/test_add_linked_refills.py](../../backend/tests/test_add_linked_refills.py).

Why: most answers could not be checked because the generator drew the refill medicines independently of the
medicine list. The script adds refills for each patient's existing active medicines, so their answers have something
to be checked against.

Where the timing comes from (not from the answers). In the generator (`app/data/ingest_synthea.py`) a dose answer is
"Taken" exactly when the simulated dose was taken: on staging `adherence_events.taken` equals
`patient_response = 'YES'` on all 11,225,023 rows, so the data has no "truly taken" flag apart from the answer. The
one piece of ground truth that is not an answer is the adherence archetype stored on each patient, whose
`(rate, spread)` in `ARCHETYPE_RATES` is what the generator drew the doses from. The script reads only that, the
active medicines (id, name, start, end) and the dates of the patient's stored activity (dose answers of any response,
the original refills, ER visits) for their history window. It never reads `taken` or `patient_response`; a test
flips every answer and checks the planned refills are identical. Because the simulated patients answer truthfully
by construction, answers and refills share a cause (the archetype), the way an honest patient's would; they are
still drawn separately, period by period, so they can disagree.

Pharmacy behaviour, per medicine, seeded by patient and medication id:

| Rule | Value |
|---|---|
| Days supply | one of 30, 60, 90 (the generator's catalogue, read by `load_catalogue`), fixed per medicine |
| First fill | the medicine's start date, or a random point within one supply after the history starts if the patient was already on it |
| Next fill | when the supply runs out: supply / share of doses taken that period, share drawn from Gauss(archetype rate, spread), at least 0.10 |
| Pickup lag | -2 to +5 days; never before 75 % of the supply has passed (refill too soon) |
| Missed refill | chance per refill 2 % excellent, 5 % good, 10 % moderate, 20 % poor, 25 % erratic; a lapse of 14 to 60 days |
| Window | only between the patient's first and last stored activity and the medicine's start and end, so 1y, 2y and 5y keep their depth and sparse patients stay sparse |

Safety: additive only. It adds a nullable `source` column to `pharmacy_refills` if missing (no existing row is
rewritten), inserts rows tagged `source = 'synthetic_linked_v1'` with deterministic ids (uuid5 of patient, medicine,
index) in one transaction, and never updates or deletes a row. A medicine that already has tagged rows is skipped, so
a rerun adds nothing. It prints the row counts of every source table before and after.

```bash
cd backend
python -m app.data.add_linked_refills --dry-run   # what would be added, nothing written
python -m app.data.add_linked_refills             # add, then print the same report
python -m app.data.backfill_claim_reliability     # replay every patient with the new refills
```

To remove everything it added (then rerun the backfill):

```sql
DELETE FROM pharmacy_refills WHERE source = 'synthetic_linked_v1';
```

Run 2026-11-29 (the script sent to `/tmp` in the API service over `railway ssh`, nothing deployed; the deployed
backfill and reliability modules are identical to this branch):

| | staging | production |
|---|---:|---:|
| Medicines linked | 24,844 | 24,844 |
| Refill rows added | 210,518 | 210,514 |
| Rerun adds | 0 | 0 |
| Refills per medicine-year (excellent / good / moderate / poor / erratic) | 6.5 / 5.8 / 4.5 / 2.6 / 3.1 | 6.5 / 5.8 / 4.5 / 2.6 / 3.1 |
| Other tables before = after (patients, medications, adherence_events, encounters, diagnoses) | yes | yes |
| Original refills (untagged) before = after | 315,749 = 315,749 | 315,749 = 315,749 |

Production first took a fresh backup (`railway cron run -s backup-cron -e production --yes`; log `backup ok file
predictive-care-20261130T011901Z.dump bytes 420921234 ... counts_stable yes`).

Claim reliability after the backfill, staging:

| history | Consistent | Mixed | Not consistent | Not enough data | total |
|---|---:|---:|---:|---:|---:|
| 1y | 396 | 561 | 13 | 1030 | 2000 |
| 2y | 1262 | 1626 | 57 | 2055 | 5000 |
| 5y | 844 | 1012 | 32 | 1112 | 3000 |
| all | 2502 | 3199 | 102 | 4197 | 10000 |

Production: the same rows for the 10,000 synthetic patients (1y 396 / 561 / 13 / 1030, 2y 1262 / 1626 / 57 / 2055,
5y 844 / 1012 / 32 / 1112), plus one patient with no stored activity (Not enough data, no rows added): all 2502 /
3199 / 102 / 4198 of 10,001. Production has 2 fewer dose answers than staging, which shortens one window and gives 4
fewer refill rows.

Against version 2 (1478 / 2087 / 51 / 6384): Not enough data falls by 2,187, the depth totals (2000 / 5000 / 3000)
are unchanged. Mixed stays large because answers and refills are drawn separately each period, so a patient's
claimed days and their supply often differ by more than the grace. The 4,197 left are patients who answer about
medicines that are not on their active medicine list (the generator drew those lists independently too, and only
about a quarter of answered medicines are on it); the script does not add refills for those, as it links only
existing active medicines.

### Staging run, version 2 (2026-11-29)

Ran on staging 2026-11-29 inside the staging API service (the branch's modules sent over `railway ssh`, nothing deployed), `--attribution`: 10,000 patients read; only `claim_reliability_state` rewritten (10,000 rows, version 2); no source row changed or deleted.

| history | Consistent | Mixed | Not consistent | Not enough data | total |
|---|---:|---:|---:|---:|---:|
| 1y | 213 | 343 | 5 | 1439 | 2000 |
| 2y | 725 | 1085 | 25 | 3165 | 5000 |
| 5y | 540 | 659 | 21 | 1780 | 3000 |
| all | 1478 | 2087 | 51 | 6384 | 10000 |

What moved it, against the first version (1784 / 258 / 0 / 7958):

| Step | Consistent | Mixed | Not consistent | Not enough data |
|---|---:|---:|---:|---:|
| (a) name normalization | 0 | 0 | 0 | 0 (0 naming-only mismatches: the synthetic names are already one generic per ingredient) |
| ER visits only for the patient's own conditions | -2 | -35 | 0 | +37 |
| (b) partial checks from same-condition refills | -304 | +1864 | +51 | -1611 |

Reading it: (b) gives 1,611 patients who could not be checked at all something to go on, and most of them land Mixed, because in the synthetic data the answers and the refills are drawn independently, so same-condition refills agree with the answers about as often as they do not. 304 patients who were Consistent on their own medicines' refills move to Mixed because a same-condition medicine lapsed while they reported "Taken". 6,384 remain Not enough data, mostly because their refilled medicines treat other conditions than the ones they answer about (general pharmacy activity is not counted as proof).

### Staging run, first version (2026-11-29)

Ran on staging 2026-11-29 inside the staging API service (the branch's two modules sent over `railway ssh`, nothing deployed): 10,000 patients, 11,225,023 dose answers, 315,749 refills, 12,014 ER encounters read; only `claim_reliability_state` written (10,000 rows); no source row changed. History depth = years between a patient's first and last stored event.

| history | Consistent | Mixed | Not consistent | Not enough data | total |
|---|---:|---:|---:|---:|---:|
| 1y | 258 | 56 | 0 | 1686 | 2000 |
| 2y | 869 | 127 | 0 | 4004 | 5000 |
| 5y | 657 | 75 | 0 | 2268 | 3000 |
| all | 1784 | 258 | 0 | 7958 | 10000 |

Why most are Not enough data (reasons the API returns, counted on staging): for 6,369 patients the refills on record are for different medicines than the ones they answer about (the synthetic generator draws the two medicine lists independently), so no claim can be checked against supply; 6,031 have 0 checks, 375 have 1 or 2, and 1,513 have enough checks that all point one way but too few recent ones to clear the interval. This is the data, not a cut-off: a patient whose refills match their medicines gets labelled.

## Limits

- Refill checks need refills for the same medicine the patient answers about, or, at half weight, for another medicine
  treating the same condition. A patient whose refills are all for unrelated medicines gets Not enough data and is
  told so in plain words.
- The links between medicines, conditions and ER reasons are reviewed reference tables in `med_knowledge.py`, not
  learned from data. An ER reason not in the table never counts against a claim. A visit counts only for a condition
  on the patient's own diagnosis list with an onset on or before the visit, so a patient with sparse diagnoses gets
  few ER checks.
- The refill-based number counts only closed refill periods; the current one counts once the next refill arrives.
- Diagnoses written outside the API (ingest) reach the saved state at the next replay (a backdated event or the
  backfill). Refills, visits, dose answers and confirmed prescriptions recorded through the API update it at once.
- Decay is measured to the patient's own latest event, so a patient with no recent activity keeps the label they last
  earned.

## The question

"A patient says they took every dose, then lands in the ER. Next month the refills match. Then another ER visit.
How much should the clinician believe the next 'Taken'?"

## How to catch it in an interview

Listen for: self-report, trust, verify, sparse versus rich history, "the same result from a replay". It is a
Beta-Bernoulli update with exponential forgetting, run as a left fold over events in time order.

```mermaid
flowchart TD
    A[STEP: decay weights to this event's date] --> D{DECISION: diagnosis or medicine?}
    D -->|yes| H[remember the condition or the medicine]
    D -->|no| K{DECISION: claim?}
    K -->|yes| C[count it; more days than supply = evidence against]
    K -->|no| R{DECISION: refill?}
    R -->|yes| F[close the period: clean claims = evidence for; same-condition medicines = half weight]
    R -->|no| E{DECISION: ER for one of the patient's conditions after claimed doses?}
    E -->|yes| X[evidence against, full or half weight, keep the reason]
    H --> Z[RETURN: new state keyed by this event]
    C --> Z
    F --> Z
    E -->|no| Z
    X --> Z
```

## Slips

- Pinning: without decay and a prior, one early contradiction or a long early streak fixes the score for good.
  The half-life lets the recent pattern win; the prior keeps three checks from looking certain.
- Two code paths: a backfill with its own formula drifts from live updates. Both use `_apply_in_place`.
- Same-day order: a refill opens the period its own day belongs to, so a refill sorts before that day's answers,
  and an incremental event that sorts earlier than the last applied one forces a replay.

## Interviewer questions and how the code answers

| Question | Answer in the code |
|---|---|
| Time and space? | O(n log n) to sort a history, O(1) per new event; state is a few numbers per medicine. |
| Why the low end of the interval as the weight? | It shrinks with few or mixed checks and grows only with many consistent ones. |
| Why not a fixed history cut-off for "not enough data"? | Rich but contradictory and sparse but clean patients differ; the interval sees both. |

## Twists

- Weight an ER visit more than a refill check (a second number per event kind).
- Per-medicine reliability instead of per patient.
- Use pill-bottle or smart-pillbox events as stronger confirming checks.
