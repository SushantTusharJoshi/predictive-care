"""Add synthetic pharmacy refills linked to each patient's existing active medications, so claims can be checked.

    cd backend
    python -m app.data.add_linked_refills --dry-run   # what would be added, nothing written
    python -m app.data.add_linked_refills             # add the rows (one transaction), then print the same report

Why: the generator drew the refill medicines independently of the medicine list and the dose answers, so most
answers have no refill of the same medicine to be checked against (docs/cards/claim-reliability.md).

Additive only. It adds a nullable `source` column to pharmacy_refills if missing (no existing row is rewritten) and
inserts new rows tagged SOURCE; it never updates or deletes a row. To remove everything it added:

    DELETE FROM pharmacy_refills WHERE source = 'synthetic_linked_v1';

Not derived from the answers. A patient's answers (taken, patient_response) are never read. The timing comes from the
simulation's own ground truth: the adherence archetype stored on the patient when the data was generated, whose
(rate, spread) in app.data.ingest_synthea.ARCHETYPE_RATES is what the generator drew the doses from. The data has no
"truly taken" flag apart from the answer (adherence_events.taken equals patient_response = 'YES' on every synthetic
row; only a low-trust app Yes waiting for review differs, FR-3.2.4), so
the archetype is the only ground truth there is. What is read: the archetype, the active medicines (id, name, start
and end), and only the dates of the patient's stored activity (dose answers of any response, the original refills,
ER visits) to find their history window.

Pharmacy behaviour per medicine, seeded by patient and medication id:
  - days supply drawn once from the catalogue (30, 60 or 90, the values ingest_synthea uses);
  - first fill on the medicine's start date, or, when the patient was already on it before their history starts,
    at a random point of one supply into the window (the earlier fill is outside the data);
  - each period the patient takes a share of doses drawn from their archetype, Gauss(rate, spread), so the supply
    runs out after supply / share days and they refill then, plus a small pickup lag; a pharmacy will not refill
    before EARLY_REFILL_SHARE of the supply has passed;
  - with an archetype-specific chance a refill is missed altogether (a lapse of LAPSE_DAYS before the next one);
  - only inside the patient's own history window and the medicine's active dates, so 1y, 2y and 5y histories keep
    their depth and sparse patients stay sparse.

Deterministic (seeded per patient and medicine, ids are uuid5 of the same key) and idempotent: a medicine that already
has rows with this source is skipped, so a rerun adds nothing.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import math
import random
import uuid
from collections import Counter
from datetime import date, timedelta

from sqlalchemy import text

from app.data.database_pg import get_session
from app.data.ingest_synthea import ARCHETYPE_RATES, PHARMACIES
from app.data.prescriptions.spec import load_catalogue
from app.services.claim_reliability import ER_TYPES

logger = logging.getLogger(__name__)

SOURCE = "synthetic_linked_v1"
ID_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "predictive-care/pharmacy_refills/" + SOURCE)
SUPPLY_DAYS = tuple(load_catalogue()["supply_days"])   # (30, 60, 90), the generator's own catalogue
MIN_TAKEN_SHARE = 0.10        # even a poor adherer takes some doses; keeps supply / share finite
EARLY_REFILL_SHARE = 0.75     # pharmacies refuse a refill before about three quarters of the supply has passed
PICKUP_LAG_DAYS = (-2, 5)     # a pickup a day or two early or a few days late
LAPSE_DAYS = (14, 60)         # a missed refill: no medicine for two weeks to two months
MISSED_REFILL = {"excellent": 0.02, "good": 0.05, "moderate": 0.10, "poor": 0.20, "erratic": 0.25}
INSERT_CHUNK = 5000
SOURCE_TABLES = ("patients", "medications", "adherence_events", "encounters", "diagnoses", "pharmacy_refills")


def simulate(patient_id: str, archetype: str, med: dict, window: tuple[date, date]) -> list[dict]:
    """The refills of one active medicine inside the patient's window. Takes no answers, by design."""
    rate, spread = ARCHETYPE_RATES[archetype]
    rng = random.Random(f"{SOURCE}|{patient_id}|{med['medication_id']}")
    supply = rng.choice(SUPPLY_DAYS)
    start, end = window
    if med.get("end_date"):
        end = min(end, med["end_date"])
    med_start = med.get("start_date")
    day = med_start if med_start and med_start >= start else start + timedelta(days=rng.randrange(supply))
    rows: list[dict] = []
    prev = None
    while day <= end:
        rows.append({
            "refill_id": uuid.uuid5(ID_NAMESPACE, f"{patient_id}|{med['medication_id']}|{len(rows)}"),
            "patient_id": patient_id, "medication_id": med["medication_id"], "medication_name": med["medication_name"],
            "refill_date": day, "supply_days": supply, "expected_gap_days": supply,
            "actual_gap_days": (day - prev).days if prev else None, "pharmacy_name": rng.choice(PHARMACIES),
        })
        share = min(1.0, max(MIN_TAKEN_SHARE, rng.gauss(rate, spread)))
        gap = max(math.ceil(EARLY_REFILL_SHARE * supply), round(supply / share) + rng.randint(*PICKUP_LAG_DAYS))
        if rng.random() < MISSED_REFILL[archetype]:
            gap += rng.randint(*LAPSE_DAYS)
        prev, day = day, day + timedelta(days=gap)
    return rows


async def _has_source_column(session) -> bool:
    return bool((await session.execute(text(
        "SELECT 1 FROM information_schema.columns WHERE table_name = 'pharmacy_refills' AND column_name = 'source'"
    ))).first())


async def table_counts(session) -> dict[str, int]:
    out = {t: (await session.execute(text(f"SELECT COUNT(*) FROM {t}"))).scalar() for t in SOURCE_TABLES}
    if await _has_source_column(session):
        out["pharmacy_refills " + SOURCE] = (await session.execute(text(
            "SELECT COUNT(*) FROM pharmacy_refills WHERE source = :s"), {"s": SOURCE})).scalar()
    return out


async def plan(session) -> tuple[list[dict], Counter]:
    """Every row a run would add now, and counts for the report. Reads only."""
    tagged = await _has_source_column(session)
    not_ours = "AND source IS DISTINCT FROM :s" if tagged else ""
    windows = {r.pid: (r.a, r.b) for r in await session.execute(text(f"""
        SELECT pid, MIN(d) AS a, MAX(d) AS b FROM (
            SELECT patient_id::text AS pid, event_date AS d FROM adherence_events
            UNION ALL SELECT patient_id::text, refill_date FROM pharmacy_refills WHERE TRUE {not_ours}
            UNION ALL SELECT patient_id::text, encounter_date FROM encounters WHERE encounter_type = ANY(:er)
        ) x GROUP BY pid"""), {"s": SOURCE, "er": list(ER_TYPES)})}
    archetypes = {r.pid: r.a for r in await session.execute(text(
        "SELECT patient_id::text AS pid, adherence_archetype AS a FROM patients"))}
    done = set()
    if tagged:
        done = {r[0] for r in await session.execute(text(
            "SELECT DISTINCT medication_id::text FROM pharmacy_refills WHERE source = :s"), {"s": SOURCE})}
    meds = await session.execute(text(
        "SELECT patient_id::text AS pid, medication_id::text AS medication_id, medication_name, start_date, end_date "
        "FROM medications WHERE active IS TRUE AND medication_name IS NOT NULL ORDER BY patient_id, medication_id"))
    rows: list[dict] = []
    stats: Counter = Counter()
    for m in meds:
        med = dict(m._mapping)
        pid = med.pop("pid")
        arch = archetypes.get(pid)
        if med["medication_id"] in done:
            stats["skipped: already added"] += 1
            continue
        if pid not in windows or arch not in ARCHETYPE_RATES:
            stats["skipped: no history window or no archetype"] += 1
            continue
        new = simulate(pid, arch, med, windows[pid])
        if not all(windows[pid][0] <= r["refill_date"] <= windows[pid][1] for r in new):
            raise RuntimeError(f"refill outside the history window of {pid}")
        rows += new
        stats["medicines linked"] += 1
        stats[("rows", arch)] += len(new)
        a, b = windows[pid]
        stats[("med_years", arch)] += max((b - max(a, med["start_date"] or a)).days, 0) / 365.25
    return rows, stats


INSERT_SQL = """
INSERT INTO pharmacy_refills (refill_id, patient_id, medication_id, medication_name, refill_date, supply_days,
                              expected_gap_days, actual_gap_days, pharmacy_name, source)
VALUES (:refill_id, CAST(:patient_id AS uuid), CAST(:medication_id AS uuid), :medication_name, :refill_date,
        :supply_days, :expected_gap_days, :actual_gap_days, :pharmacy_name, :source)
ON CONFLICT (refill_id) DO NOTHING
"""


async def run(dry_run: bool = False) -> dict:
    """One transaction: add the column if missing, plan, insert. Returns counts before and after and the plan stats."""
    async with get_session() as session:
        before = await table_counts(session)
        if not dry_run:
            await session.execute(text("ALTER TABLE pharmacy_refills ADD COLUMN IF NOT EXISTS source VARCHAR(50)"))
        rows, stats = await plan(session)
        if not dry_run:
            for i in range(0, len(rows), INSERT_CHUNK):
                await session.execute(text(INSERT_SQL), [{**r, "source": SOURCE} for r in rows[i:i + INSERT_CHUNK]])
                logger.info("added %s of %s refills", min(i + INSERT_CHUNK, len(rows)), len(rows))
        after = await table_counts(session) if not dry_run else before
    return {"before": before, "after": after, "rows": len(rows), "stats": stats}


def report(result: dict, dry_run: bool) -> str:
    s = result["stats"]
    lines = [f"{'would add' if dry_run else 'added'} {result['rows']} refill rows tagged {SOURCE}",
             f"medicines linked {s['medicines linked']}, skipped (already added) {s['skipped: already added']}, "
             f"skipped (no history window or archetype) {s['skipped: no history window or no archetype']}",
             "| archetype | rows | refills per medicine-year |", "|---|---:|---:|"]
    for arch in ARCHETYPE_RATES:
        n, years = s[("rows", arch)], s[("med_years", arch)]
        lines.append(f"| {arch} | {n} | {n / years:.1f} |" if years else f"| {arch} | {n} | - |")
    lines += ["", "| table | before | after |", "|---|---:|---:|"]
    for t in sorted(result["after"].keys() | result["before"].keys()):
        lines.append(f"| {t} | {result['before'].get(t, 0)} | {result['after'].get(t, 0)} |")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="report what would be added, write nothing")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    print(report(asyncio.run(run(args.dry_run)), args.dry_run))


if __name__ == "__main__":
    main()
