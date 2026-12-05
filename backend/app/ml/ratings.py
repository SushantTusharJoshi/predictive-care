"""FR-3.4.3: clinician ratings of a score (correct, partially correct, incorrect) in the monitoring report.

A rating is a hitl_actions row with action_type 'feedback' (POST /patients/{id}/feedback). From this change on it
also stores the model version the API serves when the rating is saved (hitl_actions.model_version; after a hot swap
between page load and save, that is the new version); ratings saved before that have no version and are counted under
"unknown". The summary gives, per target and model version, the count of each rating
and its share of that group's ratings. It is reported only: it is not a drift flag, opens no issue and starts no
retrain, and training does not read ratings.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping

RATINGS = ("correct", "partially_correct", "incorrect")
UNKNOWN_VERSION = "unknown"

RATINGS_SQL = """
SELECT prediction_type, model_version, feedback_rating
FROM hitl_actions
WHERE action_type = 'feedback'
"""


def load_ratings(engine=None) -> list[dict]:
    from sqlalchemy import text

    if engine is None:
        from app.data.database_pg import get_sync_engine
        engine = get_sync_engine()
    with engine.connect() as conn:
        return [dict(r._mapping) for r in conn.execute(text(RATINGS_SQL))]


def summarize(rows: Iterable[Mapping]) -> dict:
    """{"total", "targets": {target: {version: {counts..., "total", "<rating>_rate"...}}}}, sorted by name.

    Rows with an unknown rating or no target are left out (the API accepts only the three ratings and a known
    target, so these are old or hand-made rows); "skipped" counts them.
    """
    groups: dict[str, dict[str, dict[str, int]]] = {}
    skipped = 0
    for r in rows:
        target, rating = r.get("prediction_type"), r.get("feedback_rating")
        if not target or rating not in RATINGS:
            skipped += 1
            continue
        version = r.get("model_version") or UNKNOWN_VERSION
        counts = groups.setdefault(target, {}).setdefault(version, dict.fromkeys(RATINGS, 0))
        counts[rating] += 1
    targets = {}
    for target in sorted(groups):
        targets[target] = {}
        for version in sorted(groups[target]):
            counts = groups[target][version]
            total = sum(counts.values())
            targets[target][version] = {**counts, "total": total,
                                        **{f"{k}_rate": round(counts[k] / total, 4) for k in RATINGS}}
    total = sum(v["total"] for t in targets.values() for v in t.values())
    return {"total": total, "skipped": skipped, "targets": targets}
