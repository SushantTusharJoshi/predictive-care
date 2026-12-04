"""FR-3.2.3 device signal (2026-12-04 measurement): trust scores off against on, held-out patients only.

    cd backend
    python -I scripts/trust_device_experiment.py            # writes docs/metrics/trust-device-2026-12-04.json

Local Postgres only (DATABASE_URL, DATABASE_URL_SYNC). Read only: each trust score is computed in a session that is
rolled back, so no trust_scores row is written, and TRUST_DEVICE_SIGNAL is switched on in this process only.
Held-out patients: the test slice of the live time split (app.ml.train.load_postgres and time_split, the newest 20%).
Pairs: every held-out patient-medication pair with a dose in the last 90 days (the pairs compute_all_trust_scores
scores). Bands: high 0.85 and above, middle 0.60 up to 0.85, low below 0.60 (THRESHOLD_HIGH, THRESHOLD_LOW).
The signal's constants (app/services/trust_device.py) were fixed before this ran; nothing is tuned here.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
REPO = BACKEND.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from sqlalchemy import text  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.data import database_pg as db  # noqa: E402
from app.ml import train as tr  # noqa: E402
from app.services import trust_device as td  # noqa: E402
from app.services import trust_score as ts  # noqa: E402

PAIRS_SQL = """SELECT DISTINCT CAST(patient_id AS text), medication_name FROM adherence_events
               WHERE event_date >= CURRENT_DATE - 90 AND medication_name IS NOT NULL"""


def band(score: float) -> str:
    return "high" if score >= ts.THRESHOLD_HIGH else "middle" if score >= ts.THRESHOLD_LOW else "low"


@asynccontextmanager
async def rolled_back_session():
    """Like database_pg.get_session, but never commits: the trust score's insert is discarded."""
    async with db.get_async_session_factory()() as session:
        try:
            yield session
        finally:
            await session.rollback()


async def score_pairs(pairs: list[tuple[str, str]], on: bool) -> list[dict]:
    get_settings().trust_device_signal = on
    out = []
    for pid, med in pairs:
        r = ts.with_archetype(await ts.compute_trust_score(pid, med))
        out.append({"score": r["score"], "archetype": r["archetype"]["key"], "components": r["components"]})
    return out


def held_out_pairs() -> tuple[list[tuple[str, str]], dict]:
    df, info = tr.load_postgres()
    _, _, test = tr.time_split(df)
    held = set(test["patient_id"].astype(str))
    with db.get_sync_engine().connect() as conn:
        pairs = sorted((p, m) for p, m in conn.execute(text(PAIRS_SQL)) if p in held)
    return pairs, {"as_of": info["as_of"], "patients_in_cohort": len(df), "held_out_patients": len(held),
                   "held_out_from": str(test["patient_time"].min())[:10], "held_out_to": str(test["patient_time"].max())[:10]}


def summarise(pairs, off, on) -> dict:
    deltas = [b["score"] - a["score"] for a, b in zip(off, on, strict=True)]
    moved = [(p, a, b) for p, a, b in zip(pairs, off, on, strict=True) if band(a["score"]) != band(b["score"])]
    with_bonus = [d for d, b in zip(deltas, on, strict=True) if b["components"]["device_bonus"] > 0]
    covered = [b for b in on if b["components"]["device_yes_days_covered"] > 0]
    return {
        "pairs": len(pairs), "patients": len({p for p, _ in pairs}),
        "pairs_with_any_wearable_day": len(covered),
        "pairs_with_a_bonus": len(with_bonus),
        "patients_with_a_bonus": len({p for (p, _), b in zip(pairs, on, strict=True) if b["components"]["device_bonus"] > 0}),
        "pairs_changing_band": len(moved),
        "patients_changing_band": len({p for (p, _), _a, _b in moved}),
        "band_transitions": dict(Counter(f"{band(a['score'])} to {band(b['score'])}" for _, a, b in moved)),
        "archetype_changes": sum(a["archetype"] != b["archetype"] for a, b in zip(off, on, strict=True)),
        "mean_change_all_pairs": round(sum(deltas) / len(deltas), 4) if deltas else None,
        "mean_change_pairs_with_a_bonus": round(sum(with_bonus) / len(with_bonus), 4) if with_bonus else None,
        "largest_change": round(max(deltas), 3) if deltas else None,
        "smallest_change": round(min(deltas), 3) if deltas else None,
        "mean_corroboration_with_a_bonus": round(sum(
            b["components"]["device_yes_days_active"] / b["components"]["device_yes_days_covered"]
            for b in on if b["components"]["device_bonus"] > 0) / len(with_bonus), 4) if with_bonus else None,
        "bands_off": dict(Counter(band(a["score"]) for a in off)),
        "bands_on": dict(Counter(band(b["score"]) for b in on)),
    }


async def run() -> dict:
    pairs, cohort = held_out_pairs()
    ts.get_session = rolled_back_session
    off = await score_pairs(pairs, on=False)
    on = await score_pairs(pairs, on=True)
    get_settings().trust_device_signal = False
    return {"created_at": datetime.now(UTC).isoformat(), "today": date.today().isoformat(), "cohort": cohort,
            "signal": {"active_steps": td.DEVICE_ACTIVE_STEPS, "max_bonus": td.DEVICE_MAX_BONUS,
                       "min_covered_yes_days": td.DEVICE_MIN_COVERED, "window_days": td.WINDOW_DAYS},
            "result": summarise(pairs, off, on)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", help="output directory (default docs/metrics)")
    args = ap.parse_args(argv)
    result = asyncio.run(run())
    path = (Path(args.out) if args.out else REPO / "docs" / "metrics") / "trust-device-2026-12-04.json"
    path.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result["result"], indent=2))


if __name__ == "__main__":
    main()
