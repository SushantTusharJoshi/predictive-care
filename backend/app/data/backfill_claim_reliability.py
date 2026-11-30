"""Backfill the claim reliability state of every patient by replaying their stored history.

Reads adherence_events, pharmacy_refills and encounters; writes only claim_reliability_state (created here if
missing, and by init_db at API start).
Source rows are never changed or deleted. Idempotent: the replay is deterministic and the write is an upsert, so a
second run leaves the same rows. Live updates (app.services.claim_reliability.record_event) use the same
apply_event rule, so a backfilled patient continues exactly where a live one would be.

    cd backend && python -m app.data.backfill_claim_reliability            # every patient, prints the label counts
    cd backend && python -m app.data.backfill_claim_reliability --dry-run  # counts only, nothing written

Production: see docs/cards/claim-reliability.md ("Running the backfill").
"""
from __future__ import annotations

import argparse
import asyncio
import logging
from collections import Counter
from datetime import date

from sqlalchemy import text

from app.data.database_pg import get_async_engine, get_session
from app.data.models_pg import ClaimReliabilityState
from app.services.claim_reliability import load_events, replay, save_state, summarize
from app.services.med_knowledge import normalize_med

logger = logging.getLogger(__name__)
BATCH = 200


def history_depth(events: list[dict]) -> str:
    """Years between a patient's first and last dose answer, refill or visit, as the buckets the data was made with.
    Diagnoses and medicine start dates are context, not activity, so they do not stretch the history."""
    dates = [e["date"] for e in events if e["kind"] in ("claim", "refill", "er")]
    if not dates:
        return "none"
    days = (date.fromisoformat(max(dates)) - date.fromisoformat(min(dates))).days
    years = days / 365.25
    if years < 1.5:
        return "1y"
    if years < 3.5:
        return "2y"
    return "5y"


def naming_only_mismatch(events: list[dict]) -> bool:
    """Answers and refills share no medicine by their stored names, but do once names are normalized."""
    claims = {e["med"] for e in events if e["kind"] == "claim"}
    refills = {e["med"] for e in events if e["kind"] == "refill"}
    norm = {normalize_med(m) for m in claims} & {normalize_med(m) for m in refills}
    return bool(claims and refills and not claims & refills and norm)


async def backfill(dry_run: bool = False, batch: int = BATCH, attribution: Counter | None = None) -> Counter:
    """Replays every patient and saves the state. With `attribution`, also counts the labels without the partial
    refill evidence (key "no_partial") and the patients whose mismatch was naming only (key "naming_only")."""
    async with get_session() as session:
        ids = [r[0] for r in await session.execute(text("SELECT patient_id::text FROM patients ORDER BY patient_id"))]
    counts: Counter = Counter()
    for i in range(0, len(ids), batch):
        chunk = ids[i:i + batch]
        async with get_session() as session:
            events = await load_events(session, chunk)
            for pid in chunk:
                state = replay(events[pid])
                depth = history_depth(events[pid])
                counts[(depth, summarize(state)["label"])] += 1
                if attribution is not None:
                    attribution[("no_partial", depth, summarize(replay(events[pid], partial=False))["label"])] += 1
                    attribution[("naming_only", depth)] += naming_only_mismatch(events[pid])
                if not dry_run:
                    await save_state(session, pid, state)
        logger.info("claim reliability: %s of %s patients", min(i + batch, len(ids)), len(ids))
    return counts


def report(counts: Counter) -> str:
    labels = ("consistent", "mixed", "inconsistent", "not_enough_data")
    depths = sorted({d for d, _ in counts})
    lines = ["| history | " + " | ".join(labels) + " | total |", "|---" * (len(labels) + 2) + "|"]
    for d in depths + ["all"]:
        row = [sum(v for (dd, lab), v in counts.items() if lab == label and (d == "all" or dd == d)) for label in labels]
        lines.append(f"| {d} | " + " | ".join(map(str, row)) + f" | {sum(row)} |")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="count labels only, write nothing")
    parser.add_argument("--batch", type=int, default=BATCH)
    parser.add_argument("--attribution", action="store_true",
                        help="also print the labels without partial refill evidence and the naming-only mismatches")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)

    async def run():
        if not args.dry_run:
            # creates claim_reliability_state if it is not there yet; touches no other table
            async with get_async_engine().begin() as conn:
                await conn.run_sync(lambda c: ClaimReliabilityState.__table__.create(c, checkfirst=True))
        return await backfill(args.dry_run, args.batch, extra)

    extra: Counter | None = Counter() if args.attribution else None
    print(report(asyncio.run(run())))
    if extra is not None:
        print("\nWithout partial refill evidence:")
        print(report(Counter({(d, lab): v for (k, d, *rest), v in extra.items() if k == "no_partial" for lab in rest})))
        named = {d: v for (k, d, *_), v in extra.items() if k == "naming_only"}
        print(f"\nNaming-only mismatches (answers and refills match once names are normalized): {named}")


if __name__ == "__main__":
    main()
