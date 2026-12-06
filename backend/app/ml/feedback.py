"""PC-F6: clinician overrides, as evaluation feedback and, from 200 on, as down-weighted training labels.

An override (hitl_actions, action_type 'override_prediction') stores the model's
score (original_value) and the clinician's score (overridden_value), both 0 to 1.
The clinician and the model agree when both sit on the same side of the model's
decision threshold.

Overrides are always reported as agreement (live in /ops/drift, and for the new
model in metrics.json after every training run). Below MIN_OVERRIDES_FOR_LABELS
that is all: training reads no override and behaves exactly as before.

From MIN_OVERRIDES_FOR_LABELS on, an override is still a clinician's judgment, not
an outcome, so it becomes a label only where no outcome exists yet (override_labels):

- One case per patient and target: the clinician's latest override for it.
- The case's anchor is the day the clinician saw the score: the override's date, or
  the serving anchor (the day after the data's latest encounter) when the data ends
  earlier, because serving scored features from before that anchor.
- Outcome first: when the target's label window after the anchor has closed in the
  data (drift.label_window_closed), the observed outcome in that window is the
  label, at full weight, and the override is not used.
- Otherwise the clinician's score is a soft label at OVERRIDE_LABEL_WEIGHT: the row
  (features from before the anchor) enters twice, as label 1 with weight w * score
  and as label 0 with weight w * (1 - score). That is the log loss against the
  clinician's probability, so no threshold is needed to turn a score into a label.
- The rows join the train slice only, and only for patients outside the calibration
  and test slices (app.ml.train.train_target). Model selection, calibration, the
  threshold and every reported metric stay on observed outcomes, and a candidate
  trained with override labels replaces the current model only when it beats it on
  held-out outcomes (app.ml.retrain.promotion_gate).
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd

from app.ml import drift

MIN_OVERRIDES_FOR_LABELS = 200
OVERRIDE_LABEL_WEIGHT = 0.5   # an override row counts half as much as an observed outcome
LABEL_RULE = (f"below {MIN_OVERRIDES_FOR_LABELS} overrides: evaluation feedback only, never training labels. "
              f"From {MIN_OVERRIDES_FOR_LABELS}: the latest override per patient and target is a soft training "
              f"label (weight {OVERRIDE_LABEL_WEIGHT}) only where no observed outcome exists yet; an observed "
              "outcome always wins. Train slice only; selection, calibration, threshold, metrics and promotion "
              "use observed outcomes only.")
COLUMNS = ["patient_id", "prediction_type", "original_value", "overridden_value", "created_at"]
LABEL_COLUMNS = ["patient_id", "target", "anchor", "label", "weight", "label_source"]

OVERRIDES_SQL = """
SELECT patient_id::text AS patient_id, prediction_type, original_value, overridden_value, created_at
FROM hitl_actions
WHERE action_type = 'override_prediction'
"""


def load_overrides(engine=None) -> pd.DataFrame:
    from sqlalchemy import text

    if engine is None:
        from app.data.database_pg import get_sync_engine
        engine = get_sync_engine()
    with engine.connect() as conn:
        return pd.read_sql(text(OVERRIDES_SQL), conn)


class OverrideLabelError(RuntimeError):
    """Override labels were due (200 or more overrides) but could not be built; the retrain stops."""


def label_policy(n_overrides: int, used_as_labels: bool = False) -> dict:
    """The rule and the count. used_as_labels is true only for a training run that trained on override rows."""
    return {
        "rule": LABEL_RULE,
        "min_overrides_for_labels": MIN_OVERRIDES_FOR_LABELS,
        "override_label_weight": OVERRIDE_LABEL_WEIGHT,
        "n_overrides": int(n_overrides),
        "used_as_labels": bool(used_as_labels),
        "eligible_as_labels": n_overrides >= MIN_OVERRIDES_FOR_LABELS,
    }


# ━━━ Overrides as labels (from MIN_OVERRIDES_FOR_LABELS on) ━━━

def label_cases(overrides: pd.DataFrame) -> pd.DataFrame:
    """The latest override per patient and known target, with its score clipped to 0..1."""
    df = overrides.dropna(subset=["patient_id", "prediction_type", "overridden_value"]).copy()
    df = df[df["prediction_type"].isin(drift.LABEL_WINDOW_DAYS)]
    df["created_at"] = pd.to_datetime(df["created_at"], errors="coerce")
    df = df.dropna(subset=["created_at"])
    df["patient_id"] = df["patient_id"].astype(str)
    df["overridden_value"] = df["overridden_value"].astype(float).clip(0, 1)
    df = df.sort_values(["created_at", "patient_id"], kind="stable")
    return df.groupby(["patient_id", "prediction_type"], sort=True).tail(1).reset_index(drop=True)


def override_labels(overrides: pd.DataFrame, frame_at: Callable[[date], pd.DataFrame], data_latest: date | None,
                    serving_anchor: date, feature_cols: list[str],
                    weight: float = OVERRIDE_LABEL_WEIGHT) -> tuple[pd.DataFrame, dict]:
    """Training rows from overrides, and a summary for metrics.json.

    frame_at(anchor) returns one row per patient: feature_cols from before the anchor and
    each target's observed outcome in its window from the anchor (app.ml.train.load_postgres
    with as_of = anchor + 90 days). Returns rows with LABEL_COLUMNS plus feature_cols.
    """
    n = len(overrides)
    summary = {"policy": label_policy(n), "weight": weight, "data_latest": str(data_latest) if data_latest else None,
               "serving_anchor": str(serving_anchor), "n_cases": 0, "by_target": {}}
    empty = pd.DataFrame(columns=LABEL_COLUMNS + list(feature_cols))
    # DECISION: below the minimum, overrides never reach training
    if n < MIN_OVERRIDES_FOR_LABELS:
        summary["reason"] = f"{n} overrides; labels need {MIN_OVERRIDES_FOR_LABELS}"
        return empty, summary
    cases = label_cases(overrides)
    # STEP: the day the clinician saw the score, never after the data's serving anchor
    cases["anchor"] = [min(c.date(), serving_anchor) for c in cases["created_at"]]
    summary["n_cases"] = len(cases)
    counts = {t: {"cases": 0, "override_labels": 0, "outcome_labels": 0, "no_features": 0}
              for t in drift.LABEL_WINDOW_DAYS}
    rows = []
    # LOOP: one feature frame per anchor date
    for anchor, group in cases.groupby("anchor", sort=True):
        frame = frame_at(anchor).copy()
        frame["patient_id"] = frame["patient_id"].astype(str)
        merged = group.merge(frame, on="patient_id", how="left", indicator=True)
        for _, case in merged.iterrows():
            target = case["prediction_type"]
            counts[target]["cases"] += 1
            if case["_merge"] != "both":
                counts[target]["no_features"] += 1
                continue
            base = {"patient_id": case["patient_id"], "target": target, "anchor": anchor,
                    **{c: float(case[c]) for c in feature_cols}}
            # DECISION: a closed label window means an observed outcome exists, and it wins
            if drift.label_window_closed(target, anchor, data_latest):
                counts[target]["outcome_labels"] += 1
                rows.append({**base, "label": int(case[target]), "weight": 1.0, "label_source": "outcome"})
                continue
            counts[target]["override_labels"] += 1
            p = float(case["overridden_value"])
            # STEP: the clinician's score as a soft label: two weighted rows, zero-weight rows dropped
            for label, w in ((1, weight * p), (0, weight * (1 - p))):
                if w > 0:
                    rows.append({**base, "label": label, "weight": w, "label_source": "override"})
    summary["by_target"] = counts
    out = pd.DataFrame(rows, columns=LABEL_COLUMNS + list(feature_cols)) if rows else empty
    return out, summary


def load_override_labels(overrides: pd.DataFrame, engine=None, as_of: date | None = None,
                         candidates: bool = False) -> tuple[pd.DataFrame, dict]:
    """override_labels on the database: features and outcomes come from app.ml.train.load_postgres.

    candidates (TRAIN_SERVING_INPUTS): each row also gets the 16 candidate inputs from before its anchor
    (train.with_candidate_inputs), so the rows carry all of train.SERVING_INPUT_COLS.

    as_of (train --as-of, a backtest): the data counts as ending on that day, so it sets the serving anchor
    and which label windows have closed, and overrides recorded after it are left out (they did not exist yet).
    """
    from sqlalchemy import text

    from app.data.database_pg import _DATA_AS_OF_SQL, get_sync_engine
    from app.ml.train import FEATURE_COLS, SERVING_INPUT_COLS, load_postgres, with_candidate_inputs

    engine = engine or get_sync_engine()
    with engine.connect() as conn:
        latest = conn.execute(text(_DATA_AS_OF_SQL)).scalar()
    if as_of is not None:
        latest = min(as_of, latest) if latest else as_of
        created = pd.to_datetime(overrides["created_at"], errors="coerce")
        overrides = overrides[(created.dt.date <= as_of).fillna(False).astype(bool)]
    anchor = (latest + timedelta(days=1)) if latest else date.today()

    def frame_at(day: date) -> pd.DataFrame:
        df, info = load_postgres(engine, as_of=day + timedelta(days=90))
        df[FEATURE_COLS] = df[FEATURE_COLS].astype(float).fillna(0)
        return with_candidate_inputs(df, info["index_date"], engine) if candidates else df

    return override_labels(overrides, frame_at, latest, anchor, SERVING_INPUT_COLS if candidates else FEATURE_COLS)


def rows_for_target(labels: pd.DataFrame | None, target: str, exclude_patients) -> pd.DataFrame | None:
    """The label rows of one target, without the patients in `exclude_patients` (the held-out slices)."""
    if labels is None or labels.empty:
        return None
    d = labels[(labels["target"] == target) & ~labels["patient_id"].astype(str).isin(set(map(str, exclude_patients)))]
    return d.reset_index(drop=True) if len(d) else None


# ━━━ Agreement (always reported) ━━━


def _agreement(model_scores, clinician_scores, threshold: float) -> float | None:
    m, c = np.asarray(model_scores, dtype=float), np.asarray(clinician_scores, dtype=float)
    if not len(m):
        return None
    return round(float(np.mean((m >= threshold) == (c >= threshold))), 4)


def live_agreement(overrides: pd.DataFrame, thresholds: dict[str, float], now: datetime | None = None) -> dict:
    """Counts and agreement of the recorded model score with the clinician, per target."""
    now = now or datetime.now(UTC).replace(tzinfo=None)  # created_at is a naive UTC column
    created = pd.to_datetime(overrides["created_at"], errors="coerce")
    out = {"n": len(overrides), "n_last_30d": int((created >= now - timedelta(days=30)).sum()), "by_target": {}}
    df = overrides.dropna(subset=["original_value", "overridden_value"])
    for target, t in thresholds.items():
        d = df[df["prediction_type"] == target]
        out["by_target"][target] = {"n": len(d), "threshold": round(float(t), 4),
                                    "agreement": _agreement(d["original_value"], d["overridden_value"], t)}
    scored = [(v["n"], v["agreement"]) for v in out["by_target"].values() if v["agreement"] is not None]
    n = sum(k for k, _ in scored)
    out["agreement"] = round(sum(k * a for k, a in scored) / n, 4) if n else None
    out["policy"] = label_policy(len(overrides))
    return out


def model_agreement(models: dict, overrides: pd.DataFrame, features: pd.DataFrame, feature_cols: list[str],
                    used_as_labels: bool = False) -> dict:
    """For metrics.json: how often the newly trained model agrees with each clinician override.

    features holds one row per patient (patient_id plus feature_cols), as of today. When the run trained
    on override labels, this agreement is no longer independent of training; it is reported, never gated on.
    """
    report = {"policy": label_policy(len(overrides), used_as_labels), "by_target": {}}
    if not len(overrides):
        return report
    df = overrides.dropna(subset=["overridden_value"]).merge(features, on="patient_id", how="inner")
    for target, entry in models.items():
        d = df[df["prediction_type"] == target]
        model = entry["model"]
        if not len(d):
            report["by_target"][target] = {"n": 0, "agreement": None, "previous_model_agreement": None}
            continue
        scores = model.predict_proba(d[feature_cols].astype(float))[:, 1]
        prev = d.dropna(subset=["original_value"])
        report["by_target"][target] = {
            "n": len(d), "threshold": round(float(model.threshold), 4),
            "agreement": _agreement(scores, d["overridden_value"], model.threshold),
            # the score the clinician saw, judged at the new threshold
            "previous_model_agreement": _agreement(prev["original_value"], prev["overridden_value"], model.threshold)
            if len(prev) else None,
        }
    return report
