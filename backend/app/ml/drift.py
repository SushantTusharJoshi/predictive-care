"""Production drift: PSI of the live population against the training baseline.

At training time `build_baseline` stores, in metrics.json, decile bin edges and bin
shares for every model feature and for each target's predicted score. Both come from
one reference frame: the population /ops/drift will score, built the way it builds
it. For a Postgres retrain that is `load_live` itself (every patient, features
anchored on the day after the data's latest encounter), and the scores are the new
model's predict_proba on that frame, exactly as the live check computes them. So a
retrain followed by /ops/drift on unchanged data compares a population with itself.
Taking scores from one time slice (say the newest patients) or features at another
anchor would read as drift on day one. `drift_report` bins the live population with
the same edges and computes the population stability index per item:

    PSI = sum over bins of (live share - baseline share) * ln(live share / baseline share)

Status bands: ok below 0.1, watch from 0.1 to 0.25, drift above 0.25.

`storage_report` adds an estimate of the database volume in use: pg_database_size plus
the WAL directory (pg_ls_waldir), against DB_VOLUME_LIMIT_MB. It leaves out the other
files Postgres keeps on the volume, so the host's volume page stays the authoritative number.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

import numpy as np
import pandas as pd

BINS = 10
EPS = 1e-4  # floor for an empty bin, so ln() stays finite
WATCH, DRIFT = 0.1, 0.25
STATUS_ORDER = ("ok", "watch", "drift")
STORAGE_WATCH, STORAGE_ALERT = 80.0, 90.0  # percent of the volume limit
MB = 1024 * 1024

logger = logging.getLogger(__name__)


def psi_status(value: float) -> str:
    if value > DRIFT:
        return "drift"
    return "watch" if value >= WATCH else "ok"


def bin_edges(values, bins: int = BINS) -> list[float]:
    """Interior decile edges. Repeated edges collapse (a 0/1 column gets edges [0, 1]);
    the last bin, above the top edge, catches live values beyond the training range."""
    v = np.asarray(values, dtype=float)
    v = v[~np.isnan(v)]
    if not len(v):
        return []
    qs = np.quantile(v, np.linspace(0, 1, bins + 1)[1:-1], method="nearest")  # edges are observed values
    return [round(float(e), 6) for e in np.unique(qs)]


def bin_shares(values, edges: list[float]) -> list[float]:
    """Share of values in each right-closed bin (-inf, e1], (e1, e2], ..., (ek, inf)."""
    v = np.asarray(values, dtype=float)
    v = v[~np.isnan(v)]
    counts = np.bincount(np.searchsorted(np.asarray(edges, dtype=float), v, side="left"),
                         minlength=len(edges) + 1)
    total = counts.sum()
    return [round(float(c / total), 6) if total else 0.0 for c in counts]


def psi(expected, actual) -> float:
    """PSI between two share vectors over the same bins."""
    e = np.clip(np.asarray(expected, dtype=float), EPS, None)
    a = np.clip(np.asarray(actual, dtype=float), EPS, None)
    e, a = e / e.sum(), a / a.sum()
    return round(float(np.sum((a - e) * np.log(a / e))), 4)


def _histogram(values) -> dict:
    edges = bin_edges(values)
    return {"edges": edges, "shares": bin_shares(values, edges), "n": int(np.isfinite(np.asarray(values, float)).sum())}


def score_population(models: dict, X: pd.DataFrame) -> dict[str, np.ndarray]:
    """Each target's predicted score for every row, the way /ops/drift scores the live frame."""
    return {t: m.predict_proba(X)[:, 1] for t, m in models.items()} if len(X) else {}


def build_baseline(features: pd.DataFrame, scores: dict[str, np.ndarray],
                   reference: str = "whole training population") -> dict:
    """Histograms written into metrics.json at training time. `features` and `scores`
    must describe the same rows: the population the live check will compare against."""
    return {
        "bins": BINS,
        "reference": {"features": reference, "scores": reference, "n": len(features)},
        "thresholds": {"watch": WATCH, "drift": DRIFT},
        "features": {c: _histogram(features[c]) for c in features.columns},
        "scores": {t: _histogram(s) for t, s in scores.items()},
    }


def compare(baseline: dict, live) -> dict:
    live = np.asarray(live, dtype=float)
    value = psi(baseline["shares"], bin_shares(live, baseline["edges"]))
    return {"psi": value, "status": psi_status(value), "n_live": int(np.isfinite(live).sum()),
            "n_baseline": baseline.get("n")}


def drift_report(baseline: dict, live_features: pd.DataFrame, live_scores: dict[str, np.ndarray]) -> dict:
    """Per-item PSI and the worst status across features and scores."""
    features = {c: compare(h, live_features[c]) for c, h in baseline.get("features", {}).items()
                if c in live_features.columns}
    scores = {t: compare(h, live_scores[t]) for t, h in baseline.get("scores", {}).items() if t in live_scores}
    items = list(features.values()) + list(scores.values())
    status = max((i["status"] for i in items), key=STATUS_ORDER.index, default="ok")
    worst = sorted(((n, i["psi"]) for n, i in {**features, **{f"score:{t}": s for t, s in scores.items()}}.items()),
                   key=lambda x: -x[1])[:5]
    return {"status": status, "features": features, "scores": scores,
            "top": [{"item": n, "psi": p} for n, p in worst]}


def load_live(engine=None, limit: int | None = None) -> pd.DataFrame:
    """The live population with the training feature definitions, as serving sees it.

    Serving anchors features on the day after the data's latest encounter (database_pg),
    not on today, so a database whose events stopped in the past does not read as
    all-zero adherence. load_postgres puts the index date at as_of - 90 days, so
    as_of = anchor + 90 days gives features from everything before the anchor. Its
    label columns look into the future and are ignored here.
    """
    from sqlalchemy import text

    from app.data.database_pg import _DATA_AS_OF_SQL, get_sync_engine
    from app.ml.train import FEATURE_COLS, load_postgres

    engine = engine or get_sync_engine()
    with engine.connect() as conn:
        latest = conn.execute(text(_DATA_AS_OF_SQL)).scalar()
    anchor = (latest + timedelta(days=1)) if latest else date.today()
    df, _ = load_postgres(engine, as_of=anchor + timedelta(days=90), limit=limit)
    df[FEATURE_COLS] = df[FEATURE_COLS].astype(float).fillna(0)
    return df


def storage_status(percent: float) -> str:
    if percent >= STORAGE_ALERT:
        return "alert"
    return "watch" if percent >= STORAGE_WATCH else "ok"


def storage_report(limit_mb: int, engine=None) -> dict:
    """Database size and WAL size against the volume limit. Raises when the size query fails;
    a WAL listing the role may not run (pg_ls_waldir needs superuser or pg_monitor) gives wal_mb null."""
    from sqlalchemy import text

    if engine is None:
        from app.data.database_pg import get_sync_engine
        engine = get_sync_engine()
    with engine.connect() as conn:
        database_mb = round(conn.execute(text("SELECT pg_database_size(current_database())")).scalar() / MB, 1)
    wal_mb, wal_reason = None, None
    try:
        with engine.connect() as conn:  # own connection: a refused call aborts its transaction
            wal_bytes = conn.execute(text("SELECT coalesce(sum(size), 0) FROM pg_ls_waldir()")).scalar()
        wal_mb = round(int(wal_bytes or 0) / MB, 1)   # sum() of bigint comes back as numeric (Decimal)
    except Exception as e:
        logger.warning("WAL size unavailable: %s", e)
        wal_reason = f"pg_ls_waldir() failed ({type(e).__name__}); the estimate excludes WAL"
    used = round(database_mb + (wal_mb or 0), 1)
    percent = round(100 * used / limit_mb, 1) if limit_mb > 0 else None
    out = {"database_mb": database_mb, "wal_mb": wal_mb, "estimated_used_mb": used,
           "estimate_note": "database + WAL only; excludes other Postgres files. "
                            "The host's volume page is the authoritative number.",
           "limit_mb": limit_mb, "percent": percent,
           "status": storage_status(percent) if percent is not None else "unknown",
           "bands": {"ok": "< 80%", "watch": "80% to 90%", "alert": ">= 90%"}}
    if wal_reason:
        out["wal_reason"] = wal_reason
    return out


def storage_section(limit_mb: int, engine=None) -> dict:
    """`storage` for the drift report, or `storage: null` with `storage_reason` when the query fails."""
    try:
        return {"storage": storage_report(limit_mb, engine)}
    except Exception as e:
        logger.warning("Storage check failed: %s", e)
        return {"storage": None, "storage_reason": f"storage query failed ({type(e).__name__})"}
