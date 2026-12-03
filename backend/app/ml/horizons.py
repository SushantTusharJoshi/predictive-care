"""FR-3.1.1 / FR-3.1.3: 7 and 14-day outcome labels as candidate targets, and their training pipeline.

The live model trains app.ml.train.TARGETS (er_visit_30d, care_need_30d, care_need_90d); nothing here changes that,
the served models, serving or drift. This module adds the shorter horizons as candidates:

    care_need_7d   ER, inpatient or urgent care in [index, index+7d)
    care_need_14d  ER, inpatient or urgent care in [index, index+14d)
    er_visit_7d    ER visit in [index, index+7d)
    er_visit_14d   ER visit in [index, index+14d)

Same definitions as the live labels (app.ml.train.POSTGRES_SQL), shorter windows. A label reads only encounters on
or after the index date and before the end of its window; the features are the live FEATURE_COLS, built strictly
before the index date by load_postgres. load_postgres puts the index date 90 days before the data's end, so every
7 and 14-day window has closed.

    cd backend
    python -m app.ml.horizons --source memory --out /tmp/horizons     # in-memory cohort, a quick check
    python -m app.ml.horizons --source postgres --out /tmp/horizons   # DATABASE_URL_SYNC, the real training run

`run_candidates` trains each candidate target with app.ml.train.train_target (the live candidates, selection on
the calibration slice, calibration, threshold and test metrics, the same code as the live targets) and returns a
report; main writes it as horizons-<source>.json in --out. It never writes a model file, current.json or
metrics.json, so the live model and the retrain path are untouched.
"""
from __future__ import annotations

import argparse
import json
import logging
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from app.ml import train as tr

logger = logging.getLogger(__name__)

HORIZONS = {"care_need_7d": 7, "care_need_14d": 14, "er_visit_7d": 7, "er_visit_14d": 14}
CANDIDATE_TARGETS = list(HORIZONS)
CARE_NEED_TYPES = tr.ACUTE_TYPES   # ('er', 'inpatient', 'urgent_care'), the live care_need label's types
LONGEST = max(HORIZONS.values())
assert not set(CANDIDATE_TARGETS) & set(tr.TARGETS), "a candidate target is already a live target"
assert not set(CANDIDATE_TARGETS) & set(tr.FEATURE_COLS), "label leakage: a candidate target is a feature"


def _types(target: str) -> tuple[str, ...]:
    return ("er",) if target.startswith("er_visit") else CARE_NEED_TYPES


def horizon_labels(patient_ids, encounters: pd.DataFrame, index_date) -> pd.DataFrame:
    """CANDIDATE_TARGETS per patient (0 or 1) from encounters in [index_date, index_date + horizon). Rows before the
    index date or after the window are ignored. encounters: patient_id, encounter_date, encounter_type."""
    idx = pd.Timestamp(index_date)
    out = pd.DataFrame(index=pd.Index(pd.Series(patient_ids).astype(str), name="patient_id"))
    e = encounters.assign(patient_id=encounters["patient_id"].astype(str),
                          encounter_date=pd.to_datetime(encounters["encounter_date"]))
    for target, days in HORIZONS.items():
        hit = e[(e["encounter_date"] >= idx) & (e["encounter_date"] < idx + pd.Timedelta(days=days))
                & e["encounter_type"].isin(_types(target))]
        out[target] = out.index.isin(hit["patient_id"].unique()).astype(int)
    return out


_LABEL_ENCOUNTERS_SQL = """
SELECT patient_id::text AS patient_id, encounter_date, encounter_type FROM encounters
WHERE encounter_date >= CAST(:idx AS date) AND encounter_date < CAST(:idx AS date) + :days
"""


def load_horizon_labels(patient_ids, index_date, engine=None) -> pd.DataFrame:
    """horizon_labels from Postgres; the query reads only encounters inside the longest window."""
    from sqlalchemy import text

    if engine is None:
        from app.data.database_pg import get_sync_engine
        engine = get_sync_engine()
    with engine.connect() as conn:
        enc = pd.read_sql(text(_LABEL_ENCOUNTERS_SQL), conn, params={"idx": index_date, "days": LONGEST})
    return horizon_labels(patient_ids, enc, index_date)


def memory_horizon_labels(df: pd.DataFrame, seed: int = tr.SEED) -> pd.DataFrame:
    """Candidate labels for app.ml.train.load_memory's cohort, which has 30-day labels but no dates: each positive
    30-day label gets a first-event day drawn uniformly in [0, 30), and a horizon is positive when that day falls
    inside it. So care_need_7d implies care_need_14d implies care_need_30d (the same for er_visit), and a horizon's
    rate is about horizon / 30 of the 30-day rate."""
    rng = np.random.default_rng(seed + 714)
    out = pd.DataFrame(index=pd.Index(df["patient_id"].astype(str), name="patient_id"))
    for kind, base in (("care_need", "care_need_30d"), ("er_visit", "er_visit_30d")):
        day = np.where(df[base].to_numpy() == 1, rng.integers(0, 30, len(df)), 30)
        for target, days in HORIZONS.items():
            if target.startswith(kind):
                out[target] = (day < days).astype(int)
    return out[CANDIDATE_TARGETS]


def label_rates(labels: pd.DataFrame) -> dict:
    return {t: {"positives": int(labels[t].sum()), "rate": round(float(labels[t].mean()), 4)}
            for t in CANDIDATE_TARGETS}


def with_labels(df: pd.DataFrame, labels: pd.DataFrame) -> pd.DataFrame:
    """The feature frame with the candidate labels joined by patient (a patient without a label row gets 0)."""
    out = df.drop(columns=[c for c in CANDIDATE_TARGETS if c in df.columns]).copy()
    lab = labels.reindex(out["patient_id"].astype(str).to_numpy())[CANDIDATE_TARGETS].fillna(0).astype(int)
    for t in CANDIDATE_TARGETS:
        out[t] = lab[t].to_numpy()
    return out


def run_candidates(df: pd.DataFrame, info: dict) -> dict:
    """Train every candidate target the way app.ml.train.run trains a live one (train_target on the same time split
    and FEATURE_COLS) and report it. No model or metrics file is written."""
    df = df.copy()
    df[tr.FEATURE_COLS] = df[tr.FEATURE_COLS].astype(float).fillna(0)
    train, cal, test = tr.time_split(df)
    report = {"what": "candidate 7 and 14-day targets (FR-3.1.1); not served, not in the live model",
              "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
              "data": {**info, "n_patients": len(df)}, "feature_cols": tr.FEATURE_COLS,
              "label_windows": {t: f"{'ER visit' if t.startswith('er') else 'ER, inpatient or urgent care'} in "
                                   f"[index, index+{d}d)" for t, d in HORIZONS.items()},
              "label_rates": label_rates(df[CANDIDATE_TARGETS]), "targets": {}}
    for target in CANDIDATE_TARGETS:
        _, metrics = tr.train_target(target, train, cal, test)
        report["targets"][target] = metrics
        t = metrics.get("test") or {}
        logger.info("%s: %s roc_auc=%s positives=%s", target, metrics.get("selected"), t.get("roc_auc"),
                    metrics["positives"])
    return report


def load(source: str, n: int = 2000, as_of: date | None = None) -> tuple[pd.DataFrame, dict]:
    """The live features plus the candidate labels, from Postgres or the in-memory cohort."""
    if source == "memory":
        df, info = tr.load_memory(n)
        labels = memory_horizon_labels(df)
    else:
        df, info = tr.load_postgres(as_of=as_of)
        labels = load_horizon_labels(df["patient_id"], info["index_date"])
    info = {**info, "candidate_label_windows": {t: f"[index, index+{d}d)" for t, d in HORIZONS.items()}}
    return with_labels(df, labels), info


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source", choices=["postgres", "memory"], default="postgres")
    ap.add_argument("--n", type=int, default=2000, help="patients for --source memory")
    ap.add_argument("--as-of", type=date.fromisoformat, default=None)
    ap.add_argument("--out", required=True, help="directory for horizons-<source>.json (never the model directory)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    df, info = load(args.source, args.n, args.as_of)
    report = run_candidates(df, info)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"horizons-{args.source}.json"
    path.write_text(json.dumps(report, indent=2, default=str) + "\n")
    logger.info("wrote %s", path)
    return report


if __name__ == "__main__":
    main()
