"""A synthetic clinic that moves the existing synthetic patients forward one day at a time.

    cd backend
    python -m app.sim.clinic status                       # ledger: first and last simulated day, rows written
    python -m app.sim.clinic catchup                      # every day from the data's end through yesterday
    python -m app.sim.clinic catchup --to 2026-10-01      # or through a given day (never today or later)
    python -m app.sim.clinic daily                        # the cron job: catch up through yesterday (one day)
    python -m app.sim.clinic catchup --dry-run            # simulate and print the counts, write nothing

Why: the demo database stops at the day it was generated, so the drift check compares a population with itself
and the AUC check never gets a labelled outcome. This adds, for existing synthetic patients only (never sign-up
patients), per simulated day: dose self-reports with their timing (adherence_events), refills (pharmacy_refills),
vitals (vitals), booked visits that are attended or missed (appointment_history; an attended one is an encounter),
a simulated wearables feed (wearable_daily) and outcome visits, ER and urgent care (encounters), which close the
30 and 90 day label windows. Outcomes come from app.sim.truth, never from the model.

Add-only: no existing row is updated or deleted. Every row added to an existing table can be told apart (those
tables have no provenance column): its id is a hash of the ledger's seed, the day and the patient, recomputed by
app.sim.provenance.is_simulated (days written before that are listed in sim_rows); the new tables carry
source = 'simulated'. Seeded and idempotent: every draw is a
hash of (seed, stream, day, patient), see app.sim.draws, and every simulated day is written in one transaction
together with its ledger row in sim_days. A day already in the ledger is never simulated again, so running the same
day twice adds nothing. Days run in order from the day after the data's last original encounter (`origin`); a run
holds a Postgres advisory lock so two runs cannot interleave.

Generative assumptions, the same as app.data.ingest_synthea unless marked new:
- Cohort: patients of the original ingest: source other than 'signup', at least one dose report in the 365 days
  before origin, and not created by staff through POST /patients (no create_patient audit row).
- Doses: each patient keeps the medications and the reporting cadence (every 1, 2 or 3 days) of their last 90 days.
  A day's rate is gauss(archetype rate, archetype spread) clipped to 0..1 (ARCHETYPE_RATES), each medication is
  taken with that probability, latency abs(gauss(15, 10)) minutes, taken time 06:00 to 22:59, response YES when
  taken or one of NO / NO_RESPONSE / SNOOZE, channel one of app / sms / smart_pillbox / manual, confidence
  archetype rate + gauss(0, 0.1), 90% missed alerts, 5% clinician verified.
- Refills: per medication, the gap after a fill is supply + archetype gap (0 / 2 / 7 / 15 days, 0 to 20 for
  erratic) + randint(-3, 10) days, as in the generator.
- Vitals (patients that have vitals): about every 30 +- 5 days, the generator's uniform ranges.
- Visits: each patient visits on a day with probability (their original encounters / days of their history). A
  visit is acute with the planted-rule probability in app.sim.truth; an acute visit is ER or urgent care. Other
  visits are booked office (3 in 4) or telehealth visits, as the generator's type mix. New: a booked visit is
  missed with probability 0.5 x (1 - the day's adherence propensity) + 0.15 per new social risk factor.
- Wearables (new, simulated, 40% of patients own one): steps, resting heart rate and sleep hours from age,
  diagnosis count, smoking, social risk factors and the season. Not a model feature, not read by the truth.

Drift (new, all scaled by --drift-scale, 0 turns it off; the defaults are modest):
- Seasonal adherence dip: the dose-taking propensity drops by up to 10 points, a raised cosine 120 days either side
  of 25 December.
- Gradual decline: minus 3 points of propensity per year since origin.
- Gradual SDOH shift: each day a patient gains a new social risk factor with probability 0.0005 (about 1.5% of
  patients a month, at most 3 each), recorded in sdoh_events. Each one lowers propensity by 10 points, adds 10
  minutes of response latency, 7 days to refill gaps and 0.15 to the chance of missing a visit, and adds
  SDOH_WEIGHT (0.35) to the hidden risk, as the planted rule weighs an SDOH factor.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import os
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import text

from app.data.ingest_synthea import ARCHETYPE_RATES, PHARMACIES, SDOH_FACTORS
from app.data.models_pg import AdherenceEvent, Encounter, PharmacyRefill, Vital
from app.data.rearrange_outcomes import _FEATURES_SQL as ORIGIN_FEATURES_SQL
from app.sim import draws, provenance
from app.sim.models import (
    SIMULATED,
    AppointmentHistory,
    SdohEvent,
    SimDay,
    SimRow,
    WearableDaily,
    ensure_schema,
)
from app.sim.truth import hidden_risk, solve_tau, threshold_probability

logger = logging.getLogger(__name__)

DEFAULT_SEED = 20261202
# How a new day records which rows of the existing tables it wrote (app.sim.provenance). Days already in the ledger
# keep the form they were written with; FORM_ROWS here only writes old-form days for the tests that read them.
PROVENANCE_FORM = provenance.FORM_SEEDED
LOCK_KEY = 2026120201          # pg_advisory_lock key: one simulator run at a time
ACUTE_TYPES = ("er", "inpatient", "urgent_care")
COMPLAINTS = ["routine_checkup", "medication_review", "chest_pain", "shortness_of_breath",
              "follow_up", "vaccination", "lab_review", "acute_illness"]        # as the generator, any visit type
RESPONSES_NOT_TAKEN = ("NO", "NO_RESPONSE", "SNOOZE")
CHANNELS = ("app", "sms", "smart_pillbox", "manual")
GAP_FACTOR = {"excellent": 0, "good": 2, "moderate": 7, "poor": 15}          # erratic: 0 to 20 per patient
DEFAULT_GAP_FACTOR = 5
OFFICE_SHARE = 0.75                    # office_visit : telehealth = 3 : 1 in the generator's type list
MIN_HISTORY_DAYS = 30

# Effects of one new social risk factor (new assumptions, documented in the header)
BARRIER_ADHERENCE = 0.10
BARRIER_LATENCY_MIN = 10.0
BARRIER_REFILL_DAYS = 7
BARRIER_MISSED = 0.15
MISSED_PER_NON_ADHERENCE = 0.5
MAX_NEW_SDOH = 3


@dataclass(frozen=True)
class Drift:
    scale: float = 1.0
    seasonal_dip: float = 0.10
    seasonal_low: str = "12-25"            # month-day of the deepest dip
    seasonal_half_width_days: int = 120
    decline_per_year: float = 0.03
    new_sdoh_per_day: float = 0.0005


@dataclass(frozen=True)
class Config:
    seed: int = DEFAULT_SEED
    drift: Drift = field(default_factory=Drift)
    wearable_share: float = 0.4

    def as_dict(self) -> dict:
        return asdict(self)


def season_shape(day: date, drift: Drift) -> float:
    """0 to 1: a raised cosine around the nearest seasonal low, 0 beyond the half width."""
    month, dom = (int(x) for x in drift.seasonal_low.split("-"))
    t = min(abs((day - date(y, month, dom)).days) for y in (day.year - 1, day.year, day.year + 1))
    if t >= drift.seasonal_half_width_days:
        return 0.0
    return (1 + math.cos(math.pi * t / drift.seasonal_half_width_days)) / 2


def seasonal_dip(day: date, drift: Drift) -> float:
    """Propensity points lost to the season on `day`."""
    return max(drift.scale, 0.0) * drift.seasonal_dip * season_shape(day, drift)


def decline(day: date, origin: date, drift: Drift) -> float:
    return drift.scale * drift.decline_per_year * max((day - origin).days, 0) / 365.0


def _name_key(name: str) -> np.uint64:   # FROZEN: part of the refill id (see draws.ID_SCHEME)
    return np.uint64(int.from_bytes(hashlib.blake2b(name.encode(), digest_size=8).digest(), "little"))


# ━━━ State read from the database at the start of a run ━━━

# Original ingest only. The ingest leaves no batch marker of its own (created_at and the MRN order reflect when rows
# were copied, not where they came from), and a patient staff create through POST /patients keeps the default
# source 'synthetic'. So two tests together: a dose history from before the simulation starts (which a new record
# does not have), and no create_patient row in the audit log (POST /patients always writes one).
_COHORT_SQL = """
SELECT p.patient_id::text AS patient_id, COALESCE(p.adherence_archetype, 'moderate') AS archetype
FROM patients p
WHERE COALESCE(p.source, 'synthetic') <> 'signup'
  AND NOT EXISTS (SELECT 1 FROM audit_log l WHERE l.action = 'create_patient'
                  AND l.patient_id_accessed = p.patient_id::text)
  AND EXISTS (SELECT 1 FROM adherence_events a WHERE a.patient_id = p.patient_id
              AND a.event_date >= CAST(:origin AS date) - 365 AND a.event_date < CAST(:origin AS date))
ORDER BY p.patient_id
"""

_CADENCE_SQL = """
WITH d AS (
    SELECT DISTINCT patient_id, event_date FROM adherence_events
    WHERE event_date >= CAST(:origin AS date) - 90 AND event_date < CAST(:origin AS date)
), g AS (
    SELECT patient_id, event_date - LAG(event_date) OVER (PARTITION BY patient_id ORDER BY event_date) AS gap
    FROM d
)
SELECT patient_id::text AS patient_id, COALESCE(MIN(gap), 1) AS step FROM g GROUP BY patient_id
"""

# The last dose report of each patient on any date: the cadence continues from it and no day up to it gets another
_LAST_DOSE_SQL = """
SELECT patient_id::text AS patient_id, MAX(event_date) AS last_date FROM adherence_events GROUP BY patient_id
"""

_MEDS_SQL = """
SELECT patient_id::text AS patient_id, ARRAY_AGG(DISTINCT medication_name) AS meds
FROM adherence_events
WHERE event_date >= CAST(:origin AS date) - 90 AND event_date < CAST(:origin AS date) AND medication_name IS NOT NULL
GROUP BY patient_id
"""

_ENCOUNTERS_SQL = """
SELECT patient_id::text AS patient_id, COUNT(*) AS n,
       COUNT(*) FILTER (WHERE encounter_type IN ('er', 'inpatient', 'urgent_care')) AS acute,
       COUNT(*) FILTER (WHERE encounter_type = 'er') AS er, MIN(encounter_date) AS first_date
FROM encounters WHERE encounter_date < CAST(:origin AS date) GROUP BY patient_id
"""

# Every dose report already in the window, also any dated on or after the run's first day (original rows past the
# origin): a later run reads them from the table, so this run must count them too, or split runs would differ
_COUNTS_SQL = """
SELECT patient_id::text AS patient_id, event_date, COUNT(*) FILTER (WHERE taken) AS taken, COUNT(*) AS total
FROM adherence_events
WHERE event_date >= CAST(:start AS date) AND event_date <= CAST(:end AS date)
GROUP BY patient_id, event_date
"""

# Latest vital and latest fill on any date, so the next one always comes after it, whichever run writes it
_VITALS_SQL = """
SELECT patient_id::text AS patient_id, MAX(vital_date) AS last_date FROM vitals GROUP BY patient_id
"""

_REFILLS_SQL = """
SELECT DISTINCT ON (patient_id, medication_name) patient_id::text AS patient_id, medication_name, refill_date,
       COALESCE(supply_days, 30) AS supply_days
FROM pharmacy_refills
WHERE medication_name IS NOT NULL
ORDER BY patient_id, medication_name, refill_date DESC
"""

_SDOH_SQL = """
SELECT patient_id::text AS patient_id, COUNT(*) AS n FROM sdoh_events
WHERE event_date < CAST(:first AS date) GROUP BY patient_id
"""


def find_origin(conn, has_ledger: bool = True, given: date | None = None) -> date | None:
    """The first simulated day: the ledger's, else `given` (--origin), else the day after the last encounter of a
    synthetic patient. That last one is refused when it lies past the ingested data: the latest vital not written
    by the simulator (only the ingest writes vitals), plus one day. An encounter the app recorded later (a visit
    dated today, say) would otherwise skip the whole catch-up without a word."""
    origin = conn.execute(text("SELECT MIN(origin) FROM sim_days")).scalar() if has_ledger else None
    if origin:
        if given and given != origin:
            raise SystemExit(f"the ledger starts at {origin}; refusing --origin {given}")
        return origin
    if given:
        return given
    last = conn.execute(text(
        "SELECT MAX(e.encounter_date) FROM encounters e JOIN patients p ON p.patient_id = e.patient_id "
        "WHERE COALESCE(p.source, 'synthetic') <> 'signup'")).scalar()
    if last is None:
        return None
    # Only reached with an empty ledger, so any simulated rows are old-form ones in sim_rows
    not_simulated = "WHERE vital_id NOT IN (SELECT row_id FROM sim_rows)" if conn.execute(
        text("SELECT to_regclass('sim_rows')")).scalar() is not None else ""
    ingested = conn.execute(text(f"SELECT MAX(vital_date) FROM vitals {not_simulated}")).scalar()
    if ingested is not None and last > ingested:
        raise SystemExit(f"the latest encounter ({last}) is after the ingested data, which ends {ingested} (latest "
                         "vital); an app-recorded visit would move the start past the catch-up. Check the dates and "
                         f"pass --origin (for example --origin {ingested + timedelta(days=1)})")
    return last + timedelta(days=1)


@dataclass
class State:
    origin: date
    first_day: date
    end: date
    config: Config
    patients: pd.DataFrame          # one row per cohort patient, positional index
    keys: np.ndarray
    taken: np.ndarray               # [patient, day since window_start]
    total: np.ndarray
    window_start: date
    refills: pd.DataFrame
    calibration: dict


def load_state(conn, origin: date, first_day: date, end: date, config: Config) -> State:
    """Everything a run needs, read once. Calibration and per-patient parameters come from rows dated before origin
    only (never changed, never simulated), so they are the same in every run."""
    cohort = pd.read_sql(text(_COHORT_SQL), conn, params={"origin": origin})
    if cohort.empty:
        raise RuntimeError("no synthetic patients with dose reports in the year before the simulation starts")
    feats = pd.read_sql(text(ORIGIN_FEATURES_SQL), conn, params={"idx": origin})
    cadence = pd.read_sql(text(_CADENCE_SQL), conn, params={"origin": origin})
    last_dose = pd.read_sql(text(_LAST_DOSE_SQL), conn)
    meds = pd.read_sql(text(_MEDS_SQL), conn, params={"origin": origin})
    enc = pd.read_sql(text(_ENCOUNTERS_SQL), conn, params={"origin": origin})
    vit = pd.read_sql(text(_VITALS_SQL), conn)
    sdoh = pd.read_sql(text(_SDOH_SQL), conn, params={"first": first_day})
    p = (cohort.merge(feats, on="patient_id", how="left").merge(cadence, on="patient_id", how="left")
         .merge(last_dose, on="patient_id", how="left")
         .merge(meds, on="patient_id", how="left").merge(enc, on="patient_id", how="left")
         .merge(vit.rename(columns={"last_date": "last_vital"}), on="patient_id", how="left")
         .merge(sdoh.rename(columns={"n": "new_sdoh"}), on="patient_id", how="left"))
    keys = draws.patient_keys(p["patient_id"])
    seed = config.seed
    rates = p["archetype"].map(lambda a: ARCHETYPE_RATES.get(a, (0.65, 0.12)))
    p["base"], p["spread"] = rates.map(lambda r: r[0]), rates.map(lambda r: r[1])
    p["step"] = p["step"].fillna(1).astype(int).clip(1, 7)
    p["last_dose_ord"] = p["last_date"].map(lambda d: d.toordinal() if pd.notna(d) else origin.toordinal() - 1)
    p["meds"] = p["meds"].map(lambda m: sorted(m) if isinstance(m, list) else [])
    p["n_conditions"] = p["conditions"].map(lambda c: len(c) if isinstance(c, list) else 0)
    for c in ("n", "acute", "er"):
        p[c] = p[c].fillna(0).astype(int)
    span = p["first_date"].map(lambda d: (origin - d).days if pd.notna(d) else 0).clip(lower=MIN_HISTORY_DAYS)
    p["visit_rate"] = (p["n"] / span).clip(upper=1.0)
    p["new_sdoh"] = p["new_sdoh"].fillna(0).astype(int)
    erratic_gap = draws.integers(seed, "refill-gap-erratic", None, keys, 0, 20)
    p["gap_factor"] = [int(erratic_gap[i]) if a == "erratic" else GAP_FACTOR.get(a, DEFAULT_GAP_FACTOR)
                       for i, a in enumerate(p["archetype"])]
    p["wearable"] = draws.uniform(seed, "wearable-owner", None, keys) < config.wearable_share
    has_vital = p["last_vital"].notna().to_numpy()
    last_vital = np.array([d.toordinal() if pd.notna(d) else 0 for d in p["last_vital"]], dtype=np.int64)
    gap = draws.integers(seed, "vital-gap-after", None, draws.mix(keys, last_vital), -5, 5)
    p["has_vital"] = has_vital
    p["next_vital"] = np.where(has_vital, np.maximum(last_vital + 30 + gap, origin.toordinal()), 0)

    # Truth calibration from the original encounters (app.sim.truth): acute share and ER share among acute
    risk0 = hidden_risk(p, np.zeros(len(p)))
    w = p["visit_rate"].to_numpy(dtype=float)
    n_all, n_acute, n_er = int(p["n"].sum()), int(p["acute"].sum()), int(p["er"].sum())
    if not n_all or not 0 < n_acute < n_all or n_er <= 0:
        raise RuntimeError("the original encounters have no acute or no ER visits to calibrate the outcomes on")
    acute_share, er_share = n_acute / n_all, n_er / n_acute
    tau = solve_tau(risk0, w, acute_share)
    q0 = threshold_probability(risk0, tau)
    tau_er = solve_tau(risk0, w * q0, min(er_share, 0.999))
    calibration = {"acute_share": round(acute_share, 6), "er_share_of_acute": round(er_share, 6),
                   "tau": tau, "tau_er": tau_er, "cohort": len(p)}

    # Rolling dose counts for the hidden risk's adherence windows
    window_start = first_day - timedelta(days=365)
    n_days = (end - window_start).days + 1
    taken = np.zeros((len(p), n_days), dtype=np.int32)
    total = np.zeros((len(p), n_days), dtype=np.int32)
    counts = pd.read_sql(text(_COUNTS_SQL), conn, params={"start": window_start, "end": end})
    pos = pd.Series(np.arange(len(p)), index=p["patient_id"])
    counts = counts[counts["patient_id"].isin(pos.index)]
    if len(counts):
        rows = pos[counts["patient_id"]].to_numpy()
        cols = counts["event_date"].map(lambda d: (d - window_start).days).to_numpy()
        taken[rows, cols] = counts["taken"].to_numpy()
        total[rows, cols] = counts["total"].to_numpy()

    refills = pd.read_sql(text(_REFILLS_SQL), conn)
    refills = refills[refills["patient_id"].isin(pos.index)].reset_index(drop=True)
    refills["pidx"] = pos[refills["patient_id"]].to_numpy()
    refills["last_ord"] = refills["refill_date"].map(lambda d: d.toordinal())
    med_keys = np.array([_name_key(m) for m in refills["medication_name"]], dtype=np.uint64)
    refills["key"] = (keys[refills["pidx"].to_numpy()] ^ med_keys) if len(refills) else np.array([], np.uint64)
    return State(origin, first_day, end, config, p, keys, taken, total, window_start, refills, calibration)


# ━━━ One simulated day ━━━

def _rate(taken: np.ndarray, total: np.ndarray, lo: int, hi: int) -> np.ndarray:
    lo, hi = max(lo, 0), max(hi, 0)
    t, n = taken[:, lo:hi].sum(axis=1), total[:, lo:hi].sum(axis=1)
    return np.where(n > 0, 100.0 * t / np.maximum(n, 1), 0.0)


def simulate_day(s: State, day: date) -> dict[str, list[dict]]:
    """Rows for one day, keyed by table name. Updates the in-memory state (dose counts, refills, vitals, SDOH)."""
    p, keys, seed, drift = s.patients, s.keys, s.config.seed, s.config.drift
    rows: dict[str, list[dict]] = {k: [] for k in ("adherence_events", "encounters", "vitals", "pharmacy_refills",
                                                   "appointment_history", "wearable_daily", "sdoh_events")}
    pids = p["patient_id"].tolist()
    t = (day - s.window_start).days

    # STEP: the slow SDOH shift, new social risk factors
    new_sdoh = p["new_sdoh"].to_numpy()
    hazard = drift.scale * drift.new_sdoh_per_day
    gain = (draws.uniform(seed, "sdoh", day, keys) < hazard) & (new_sdoh < MAX_NEW_SDOH)
    if gain.any():
        factor = draws.integers(seed, "sdoh-factor", day, keys, 0, len(SDOH_FACTORS) - 1)
        ids = draws.row_ids(seed, "sdoh", day, keys[gain])
        for k, i in enumerate(np.flatnonzero(gain)):
            rows["sdoh_events"].append({"event_id": ids[k], "patient_id": pids[i], "event_date": day,
                                        "factor": SDOH_FACTORS[int(factor[i])], "source": SIMULATED})
        new_sdoh = new_sdoh + gain
        p["new_sdoh"] = new_sdoh

    # STEP: the day's dose-taking propensity, with the seasonal dip, the gradual decline and the SDOH shift
    base = p["base"].to_numpy(dtype=float)
    propensity = np.clip(base - seasonal_dip(day, drift) - decline(day, s.origin, drift)
                         - BARRIER_ADHERENCE * new_sdoh, 0, 1)

    # STEP: hidden risk from data before today (app.sim.truth), then the outcome and booked visits
    feats = p[["patient_id", "age", "bmi", "smoker", "n_sdoh_risks", "conditions"]].copy()
    feats["adherence_rate_90d"] = _rate(s.taken, s.total, t - 90, t)
    feats["adherence_rate_1y_ago"] = _rate(s.taken, s.total, t - 365, t - 275)
    risk = hidden_risk(feats, new_sdoh)
    visit = draws.uniform(seed, "visit", day, keys) < p["visit_rate"].to_numpy()
    acute = visit & (draws.uniform(seed, "acute", day, keys)
                     < threshold_probability(risk, s.calibration["tau"]))
    er = draws.uniform(seed, "er", day, keys) < threshold_probability(risk, s.calibration["tau_er"])
    office = draws.uniform(seed, "visit-type", day, keys) < OFFICE_SHARE
    missed = draws.uniform(seed, "missed", day, keys) < np.clip(
        MISSED_PER_NON_ADHERENCE * (1 - propensity) + BARRIER_MISSED * new_sdoh, 0, 0.95)
    complaint = draws.integers(seed, "complaint", day, keys, 0, len(COMPLAINTS) - 1)
    enc_ids = draws.row_ids(seed, draws.ID_STREAM["encounters"], day, keys)
    appt_ids = draws.row_ids(seed, "appointment", day, keys)
    for i in np.flatnonzero(visit):
        if acute[i]:
            kind = "er" if er[i] else "urgent_care"
        else:
            kind = "office_visit" if office[i] else "telehealth"
            rows["appointment_history"].append({
                "appointment_id": appt_ids[i], "patient_id": pids[i], "appointment_date": day, "visit_type": kind,
                "status": "missed" if missed[i] else "attended",
                "encounter_id": None if missed[i] else enc_ids[i], "source": SIMULATED})
            if missed[i]:
                continue
        rows["encounters"].append({"encounter_id": enc_ids[i], "patient_id": pids[i], "encounter_date": day,
                                   "encounter_type": kind, "chief_complaint": COMPLAINTS[int(complaint[i])]})

    # STEP: dose self-reports on each patient's own cadence, as the generator draws them
    last_dose = p["last_dose_ord"].to_numpy()
    on = (day.toordinal() > last_dose) & (((day.toordinal() - last_dose) % p["step"].to_numpy()) == 0)
    spread = p["spread"].to_numpy(dtype=float)
    daily_rate = np.clip(propensity + spread * draws.normal(seed, "daily-rate", day, keys), 0, 1)
    meds = p["meds"].tolist()
    max_meds = max((len(m) for m in meds), default=0)
    for j in range(max_meds):
        has = on & np.array([len(m) > j for m in meds])
        if not has.any():
            continue
        took = draws.uniform(seed, "dose", day, keys, j) < daily_rate
        latency = np.abs(15 + 10 * draws.normal(seed, "latency", day, keys, j)) + BARRIER_LATENCY_MIN * new_sdoh
        hour = draws.integers(seed, "hour", day, keys, 6, 22, j)
        minute = draws.integers(seed, "minute", day, keys, 0, 59, j)
        resp = draws.integers(seed, "response", day, keys, 0, 2, j)
        chan = draws.integers(seed, "channel", day, keys, 0, 3, j)
        conf = np.clip(base + 0.1 * draws.normal(seed, "confidence", day, keys, j), 0, 1)
        alert = draws.uniform(seed, "missed-alert", day, keys, j) < 0.9
        verified = draws.uniform(seed, "verified", day, keys, j) < 0.05
        ids = draws.row_ids(seed, draws.ID_STREAM["adherence_events"], day, keys, j)
        for i in np.flatnonzero(has):
            ok = bool(took[i])
            rows["adherence_events"].append({
                "event_id": ids[i], "patient_id": pids[i], "medication_name": meds[i][j], "event_date": day,
                "taken": ok, "taken_time": f"{int(hour[i]):02d}:{int(minute[i]):02d}" if ok else None,
                "reminder_15min_sent": True, "reminder_5min_sent": True,
                "missed_alert_sent": (not ok) and bool(alert[i]),
                "patient_response": "YES" if ok else RESPONSES_NOT_TAKEN[int(resp[i])],
                "response_latency_min": round(float(latency[i]), 1) if ok else None,
                "source": CHANNELS[int(chan[i])], "system_confidence": round(float(conf[i]), 3),
                "clinician_verified": bool(verified[i])})
            s.total[i, t] += 1
            s.taken[i, t] += int(ok)

    # STEP: vitals about every 30 days, the generator's ranges
    next_vital = p["next_vital"].to_numpy().copy()
    due = p["has_vital"].to_numpy() & (next_vital <= day.toordinal())
    if due.any():
        sbp, dbp = draws.integers(seed, "sbp", day, keys, 100, 160), draws.integers(seed, "dbp", day, keys, 60, 100)
        hr = draws.integers(seed, "hr", day, keys, 55, 100)
        temp, spo2 = draws.normal(seed, "temp", day, keys), draws.normal(seed, "spo2", day, keys)
        weight = draws.normal(seed, "weight", day, keys)
        gap = draws.integers(seed, "vital-gap-after", None, draws.mix(keys, np.full(len(keys), day.toordinal())), -5, 5)
        ids = draws.row_ids(seed, draws.ID_STREAM["vitals"], day, keys)
        for i in np.flatnonzero(due):
            rows["vitals"].append({"vital_id": ids[i], "patient_id": pids[i], "vital_date": day,
                                   "systolic_bp": int(sbp[i]), "diastolic_bp": int(dbp[i]), "heart_rate": int(hr[i]),
                                   "temperature": round(98.6 + 0.5 * float(temp[i]), 1),
                                   "spo2": round(97 + 2 * float(spo2[i]), 1),
                                   "weight_lbs": round(170 + 30 * float(weight[i]), 1)})
            next_vital[i] = day.toordinal() + 30 + int(gap[i])
        p["next_vital"] = next_vital

    # STEP: refills when the supply plus the patient's usual gap has run out
    r = s.refills
    if len(r):
        last = r["last_ord"].to_numpy()
        gap_factor = p["gap_factor"].to_numpy()[r["pidx"].to_numpy()]
        sdoh_r = new_sdoh[r["pidx"].to_numpy()]
        jitter = draws.integers(seed, "refill-jitter", None, draws.mix(r["key"].to_numpy(), last), -3, 10)
        due_ord = last + r["supply_days"].to_numpy() + gap_factor + jitter + BARRIER_REFILL_DAYS * sdoh_r
        late = draws.integers(seed, "refill-late", None, r["key"].to_numpy(), 0, 13)
        due_ord = np.where(due_ord < s.origin.toordinal(), s.origin.toordinal() + late, due_ord)
        fill = due_ord <= day.toordinal()
        if fill.any():
            pharmacy = draws.integers(seed, "pharmacy", day, r["key"].to_numpy(), 0, len(PHARMACIES) - 1)
            ids = draws.row_ids(seed, draws.ID_STREAM["pharmacy_refills"], day, r["key"].to_numpy())
            for k in np.flatnonzero(fill):
                supply = int(r.at[k, "supply_days"])
                rows["pharmacy_refills"].append({
                    "refill_id": ids[k], "patient_id": r.at[k, "patient_id"], "medication_name": r.at[k, "medication_name"],
                    "refill_date": day, "supply_days": supply, "expected_gap_days": supply,
                    "actual_gap_days": day.toordinal() - int(last[k]), "pharmacy_name": PHARMACIES[int(pharmacy[k])]})
            r.loc[fill, "last_ord"] = day.toordinal()

    # STEP: the simulated wearables feed (not a model feature, not read by the truth)
    own = p["wearable"].to_numpy()
    if own.any():
        season = season_shape(day, drift)
        age = p["age"].fillna(45).to_numpy(dtype=float)
        n_cond = p["n_conditions"].to_numpy(dtype=float)
        smoker = p["smoker"].fillna(0).to_numpy(dtype=float)
        sdoh_all = p["n_sdoh_risks"].fillna(0).to_numpy(dtype=float) + new_sdoh
        steps = np.maximum(200, 9000 - 60 * np.maximum(age - 40, 0) - 400 * n_cond - 1500 * season
                           + 2500 * draws.normal(seed, "steps", day, keys))
        rhr = np.clip(64 + 0.1 * (age - 45) + 4 * smoker + 1.5 * n_cond + 3 * draws.normal(seed, "rhr", day, keys),
                      42, 120)
        sleep = np.clip(7.1 - 0.2 * sdoh_all + 0.9 * draws.normal(seed, "sleep", day, keys), 3, 11)
        for i in np.flatnonzero(own):
            rows["wearable_daily"].append({"patient_id": pids[i], "day": day, "steps": int(round(steps[i])),
                                           "resting_hr": int(round(rhr[i])), "sleep_hours": round(float(sleep[i]), 1),
                                           "source": SIMULATED})
    return rows


# ━━━ Writing ━━━

_TABLES = {"adherence_events": AdherenceEvent.__table__, "encounters": Encounter.__table__,
           "vitals": Vital.__table__, "pharmacy_refills": PharmacyRefill.__table__,
           "appointment_history": AppointmentHistory.__table__, "wearable_daily": WearableDaily.__table__,
           "sdoh_events": SdohEvent.__table__}
_ID_COLUMN = {"adherence_events": "event_id", "encounters": "encounter_id", "vitals": "vital_id",
              "pharmacy_refills": "refill_id"}


def write_day(conn, day: date, s: State, rows: dict[str, list[dict]]) -> dict:
    """Insert one day's rows and the ledger row, in the caller's transaction. Provenance for the existing tables is
    the ledger row itself (seeded-ids, see app.sim.provenance): no row per simulated row."""
    for name, table in _TABLES.items():
        if rows[name]:
            conn.execute(table.insert(), rows[name])
    if PROVENANCE_FORM == provenance.FORM_ROWS:      # the per-row form of days written before seeded-ids
        listed = [{"row_id": r[col], "table_name": name, "sim_day": day}
                  for name, col in _ID_COLUMN.items() for r in rows[name]]
        if listed:
            conn.execute(SimRow.__table__.insert(), listed)
    counts = {k: len(v) for k, v in rows.items()}
    conn.execute(SimDay.__table__.insert(), [{
        "day": day, "origin": s.origin, "seed": s.config.seed, "counts": counts,
        "config": {**s.config.as_dict(), "calibration": s.calibration, "provenance": PROVENANCE_FORM,
                   "id_scheme": draws.ID_SCHEME}}])
    return counts


def _ledger_config(conn) -> dict | None:
    row = conn.execute(text("SELECT seed, config FROM sim_days ORDER BY day DESC LIMIT 1")).first()
    if row is None:
        return None
    cfg = row[1] if isinstance(row[1], dict) else json.loads(row[1])
    return {"seed": row[0], "drift": cfg.get("drift") or {}, "wearable_share": cfg.get("wearable_share")}


def resolve_config(conn, seed: int | None = None, drift_scale: float | None = None) -> Config:
    """Settings not given on the command line carry over from the ledger's last day, so the cron job continues the
    same simulation. A different seed from the ledger's is refused: it would no longer be the same clinic."""
    last = _ledger_config(conn)
    if last and seed is not None and seed != last["seed"]:
        raise SystemExit(f"the ledger was written with seed {last['seed']}; refusing seed {seed}")
    drift = Drift(**last["drift"]) if last and last["drift"] else Drift()
    if drift_scale is not None:
        drift = Drift(**{**asdict(drift), "scale": float(drift_scale)})
    return Config(seed=last["seed"] if last else (seed if seed is not None else DEFAULT_SEED), drift=drift,
                  wearable_share=(last or {}).get("wearable_share") or Config.wearable_share)


def advance(engine, to: date | None = None, seed: int | None = None, drift_scale: float | None = None,
            dry_run: bool = False, today: date | None = None, origin: date | None = None) -> dict:
    """Simulate every day after the ledger's last (or from origin) through `to` (default yesterday). Never today or
    later: a day is simulated only once it is over. Returns a summary: the days written, the days already there,
    and the rows per table."""
    today = today or date.today()
    yesterday = today - timedelta(days=1)
    to = to or yesterday
    if to > yesterday:
        raise SystemExit(f"refusing to simulate {to}: only days before today ({today}) are simulated")
    if not dry_run:
        ensure_schema(engine)
    with engine.connect() as lock_conn:
        if not dry_run and not lock_conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": LOCK_KEY}).scalar():
            raise SystemExit("another simulator run holds the lock; try again when it ends")
        try:
            with engine.connect() as conn:
                has_ledger = conn.execute(text("SELECT to_regclass('sim_days')")).scalar() is not None
                origin = find_origin(conn, has_ledger, given=origin)
                if origin is None:
                    raise SystemExit("no encounters in the database: nothing to continue from")
                last = conn.execute(text("SELECT MAX(day) FROM sim_days")).scalar() if has_ledger else None
                config = resolve_config(conn, seed, drift_scale) if has_ledger else Config(
                    seed=seed if seed is not None else DEFAULT_SEED,
                    drift=Drift(scale=drift_scale) if drift_scale is not None else Drift())
            first = (last + timedelta(days=1)) if last else origin
            summary = {"origin": str(origin), "first_day": str(first), "to": str(to), "dry_run": dry_run,
                       "seed": config.seed, "drift": asdict(config.drift), "days_written": 0,
                       "already_simulated_through": str(last) if last else None, "rows": {}}
            logger.info("clinic sim: origin %s (check it: the first simulated day), first day %s, through %s%s",
                        origin, first, to, " (dry run)" if dry_run else "")
            if first > to:
                logger.info("clinic sim: nothing to do, simulated through %s", last)
                return summary
            with engine.connect() as conn:
                state = load_state(conn, origin, first, to, config)
            summary["calibration"] = state.calibration
            day = first
            while day <= to:
                rows = simulate_day(state, day)
                if dry_run:
                    counts = {k: len(v) for k, v in rows.items()}
                else:
                    with engine.begin() as conn:
                        counts = write_day(conn, day, state, rows)
                for k, v in counts.items():
                    summary["rows"][k] = summary["rows"].get(k, 0) + v
                summary["days_written"] += 1
                if day.day == 1 or day == to:
                    logger.info("clinic sim: %s done (%s)", day, ", ".join(f"{k} {v}" for k, v in counts.items()))
                day += timedelta(days=1)
            return summary
        finally:
            if not dry_run:
                lock_conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_KEY})
                lock_conn.commit()


def status(engine) -> dict | None:
    """The ledger in brief, for /ops/drift: None when the simulator never ran (no sim_days table)."""
    with engine.connect() as conn:
        if conn.execute(text("SELECT to_regclass('sim_days')")).scalar() is None:
            return None
        rows = conn.execute(text("SELECT day, origin, seed, config, counts FROM sim_days ORDER BY day")).all()
    if not rows:
        return {"active": False, "days": 0}
    totals: dict[str, int] = {}
    for r in rows:
        counts = r[4] if isinstance(r[4], dict) else json.loads(r[4])
        for k, v in counts.items():
            totals[k] = totals.get(k, 0) + int(v)
    cfg = rows[-1][3] if isinstance(rows[-1][3], dict) else json.loads(rows[-1][3])
    return {"active": True, "origin": str(rows[0][1]), "first_day": str(rows[0][0]), "last_day": str(rows[-1][0]),
            "days": len(rows), "seed": rows[-1][2], "drift": cfg.get("drift"), "rows": totals,
            "note": "rows dated from origin on are simulated by app.sim.clinic: new tables carry source "
                    "'simulated', rows in existing tables are listed in sim_rows (days before seeded-ids) or "
                    "recomputed from the seed (app.sim.provenance)",
            "provenance": {f: sum(1 for r in rows if provenance.day_form(r[3]) == f)
                           for f in (provenance.FORM_ROWS, provenance.FORM_SEEDED)}}


def status_section(engine=None) -> dict:
    """`simulation` for the drift report; never raises."""
    try:
        if engine is None:
            from app.data.database_pg import get_sync_engine
            engine = get_sync_engine()
        return {"simulation": status(engine)}
    except Exception as e:
        logger.warning("Simulation status failed: %s", e)
        return {"simulation": None, "simulation_reason": f"status query failed ({type(e).__name__})"}


LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1", "")   # "" is a Unix socket


def _production_guard(engine) -> None:
    """Refuse to write unless CLINIC_SIM_ENABLED=true when this could be production: ENVIRONMENT production or prod
    (any case, also as inferred from Railway), RAILWAY_ENVIRONMENT_NAME production, or a database that is not on
    this machine. A local database in a non-production environment needs nothing."""
    from app.config import get_settings

    if os.environ.get("CLINIC_SIM_ENABLED", "").strip().lower() == "true":
        return
    reasons = []
    envs = {os.environ.get("ENVIRONMENT", "").strip().lower(), str(get_settings().environment).strip().lower()}
    if envs & {"production", "prod"}:
        reasons.append("ENVIRONMENT is production")
    if os.environ.get("RAILWAY_ENVIRONMENT_NAME", "").strip().lower() == "production":
        reasons.append("RAILWAY_ENVIRONMENT_NAME is production")
    host = (engine.url.host or "").strip().lower()
    if host not in LOCAL_HOSTS:
        reasons.append(f"the database host {host!r} is not this machine")
    if reasons:
        raise SystemExit("; ".join(reasons) + ": set CLINIC_SIM_ENABLED=true (the cron service does) to write")


def main(argv=None, engine=None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    for name in ("catchup", "daily"):
        c = sub.add_parser(name)
        c.add_argument("--seed", type=int, default=None, help=f"first run only (default {DEFAULT_SEED})")
        c.add_argument("--drift-scale", type=float, default=None,
                       help="multiplies every drift term; 0 turns drift off (default: the ledger's, else 1)")
        c.add_argument("--dry-run", action="store_true", help="simulate and print the counts, write nothing")
        c.add_argument("--origin", type=date.fromisoformat, default=None,
                       help="first run only: the first simulated day, when the computed one is refused")
        if name == "catchup":
            c.add_argument("--to", type=date.fromisoformat, default=None, help="last day (default yesterday)")
    args = ap.parse_args(argv)
    if engine is None:
        from app.data.database_pg import get_sync_engine
        engine = get_sync_engine()
    if args.cmd == "status":
        out = status(engine) or {"active": False, "days": 0}
    else:
        if not args.dry_run:
            _production_guard(engine)
        out = advance(engine, to=getattr(args, "to", None), seed=args.seed, drift_scale=args.drift_scale,
                      dry_run=args.dry_run, origin=args.origin)
    print(json.dumps(out, indent=2, default=str))
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    main()
