# Card: claim reliability

Code: `_apply_in_place` (the rule; `apply_event` and `replay` call it) and `summarize` in [backend/app/services/claim_reliability.py](../../backend/app/services/claim_reliability.py),
backfill in [backend/app/data/backfill_claim_reliability.py](../../backend/app/data/backfill_claim_reliability.py).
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

1. Every stored event is read in date order: dose answers, refills, ER visits.
2. A check happens when:
   - a refill closes a refill period in which the patient claimed doses, every claimed day fitted the previous
     refill's supply, and no related ER visit fell in it: one check that confirms the claims;
   - the patient claims doses on more days than the last refill could supply (plus a grace of a few days): one check
     that contradicts them;
   - the patient lands in the ER with a complaint one of their medicines treats, after saying "Taken" for that
     medicine on most answers of the 14 days before: one check that contradicts them.
3. Reliability starts as a coin flip, Beta(1, 1). Each confirming check adds 1 to the first number, each
   contradicting one adds 1 to the second. Older checks fade: every check loses half its weight each half-life.
4. The reliability is the average of that Beta; the 90 % interval is its 5th to 95th percentile.
5. The label compares the interval with a coin flip: low end above one half is Consistent, high end below one half is
   Not consistent, an interval across the middle with checks both ways is Mixed, and fewer than the minimum checks or a
   one-sided interval that still crosses the middle is Not enough data, with what is missing in plain words.
6. Effective adherence = w x claimed adherence + (1 - w) x refill-based adherence, where w is the low end of the
   interval. Few or mixed checks keep w small, so refills decide; a long run of confirmed claims raises w, so the
   patient's own answers count more (and clinicians can trust them, making room for emergencies).

One rule, `_apply_in_place`, does all of this one event at a time. The backfill replays a patient's whole history through
it; a new dose answer applies one more event to the saved state. A test replays random histories both ways and checks
the states are equal. An event that sorts before the last one applied (backdated) triggers a full replay instead.

## Constants (all in one place, each with its reason in the code)

| Name | Value | Why |
|---|---|---|
| `PRIOR_A`, `PRIOR_B` | 1, 1 | Uninformative: before any check a claim is as likely true as false |
| `HALF_LIFE_DAYS` | 180 | Two 90-day refill cycles; with 60 days a 90-day-refill patient could never reach Consistent |
| `ER_LOOKBACK_DAYS` | 14 | Claims close enough to the visit to be about the same illness |
| `ER_CLAIMED_SHARE` | 0.8 | The patient said "Taken" on most answers (4 in 5) before the visit |
| `REFILL_GRACE_DAYS` | 3 | Spare tablets, an early pickup, a refill logged a day late |
| `MIN_EVIDENCE` | 3 | Fewer checks than this are not labelled |
| `INTERVAL` | 0.90 | A 1-in-20 chance on each side |
| `ER_TREATS` | 2 complaints | The data has no indication column; this table links an ER complaint to the medicines that treat it |

Not enough data comes from the patient's own checks (their count and the interval they produce), not from a global
rule about history length.

## Running the backfill

Read and derive only. It reads `adherence_events`, `pharmacy_refills` and `encounters`, writes only
`claim_reliability_state` (creating it if missing), and never changes or deletes a source row. It is idempotent: a
second run writes the same states.

```bash
cd backend
python -m app.data.backfill_claim_reliability --dry-run   # label counts by history depth, nothing written
python -m app.data.backfill_claim_reliability             # write the states, then print the same table
```

Production, after review and merge: deploy the API (its start creates the table), take the backup in
[docs/ops/staging-and-backups.md](../ops/staging-and-backups.md), then run the dry run and the backfill inside the
production API service (`railway ssh -e production -s predictive-care-api -- python -m app.data.backfill_claim_reliability --dry-run`,
then without `--dry-run`). Compare the printed table with the staging one below. To undo, `DROP TABLE
claim_reliability_state`: nothing else depends on it, and the API replays a patient in memory when no saved state
exists.

### Staging run, 2026-11-29

Ran on staging 2026-11-29 inside the staging API service (the branch's two modules sent over `railway ssh`, nothing deployed): 10,000 patients, 11,225,023 dose answers, 315,749 refills, 12,014 ER encounters read; only `claim_reliability_state` written (10,000 rows); no source row changed. History depth = years between a patient's first and last stored event.

| history | Consistent | Mixed | Not consistent | Not enough data | total |
|---|---:|---:|---:|---:|---:|
| 1y | 258 | 56 | 0 | 1686 | 2000 |
| 2y | 869 | 127 | 0 | 4004 | 5000 |
| 5y | 657 | 75 | 0 | 2268 | 3000 |
| all | 1784 | 258 | 0 | 7958 | 10000 |

Why most are Not enough data (reasons the API returns, counted on staging): for 6,369 patients the refills on record are for different medicines than the ones they answer about (the synthetic generator draws the two medicine lists independently), so no claim can be checked against supply; 6,031 have 0 checks, 375 have 1 or 2, and 1,513 have enough checks that all point one way but too few recent ones to clear the interval. This is the data, not a cut-off: a patient whose refills match their medicines gets labelled.

## Limits

- Refill checks need refills for the same medicine the patient answers about. Patients whose refills are for other
  medicines get Not enough data, and say so.
- The ER link is a small complaint-to-medicine table. A complaint not in it never counts against a claim; the table is
  a clinical choice to review, not something learned from data.
- The refill-based number counts only closed refill periods; the current one counts once the next refill arrives.
- Encounters and refills written outside the API (ingest, the pharmacy) reach the saved state at the next dose answer
  for that patient (if it sorts after them) or at the next backfill; the patient detail reads the saved state.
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
    A[STEP: decay weights to this event's date] --> K{DECISION: claim?}
    K -->|yes| C[count it; more days than supply = evidence against]
    K -->|no| R{DECISION: refill?}
    R -->|yes| F[close the period: covered days; clean claims = evidence for]
    R -->|no| E{DECISION: related ER after claimed doses?}
    E -->|yes| X[evidence against, keep the reason]
    C --> Z[RETURN: new state keyed by this event]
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
