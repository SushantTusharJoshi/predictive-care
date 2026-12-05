"""Seed pending follow-up recommendations from existing patients and the live model.

    python -m app.data.seed_recommendations --n 250

Nothing synthetic is regenerated. The script reads the live population with the
serving feature definitions (app.ml.drift.load_live), scores it with the verified
model bundle, picks n patients spread across risk bands (seeded, deterministic),
explains each pick with SHAP, applies app.services.recommendation_rules and inserts
through database_pg.create_scheduling_recommendation, the function behind the
"Suggest follow-up" button, so the rows have the same shape.

Idempotent: the selection is fixed by the seed, and a selected patient that already
has a pending recommendation is skipped, so a second run inserts nothing.
"""
from __future__ import annotations

import argparse
import asyncio
import random
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path

import pandas as pd
from sqlalchemy import select

import app.data.database_pg as db
from app.data.models_pg import SchedulingRecommendation
from app.services import recommendation_rules as rules

BANDS = ("high", "medium", "low")
MEDIUM_RATIO = 0.5   # at least half of a threshold
TOP_DRIVERS = 8      # same as the predict path
SEED = 42


def risk_band(scores: Mapping[str, float], thresholds: Mapping[str, float]) -> str:
    """high: any target at or above its threshold; medium: within half of one; else low."""
    ratios = [float(p) / (float(thresholds.get(t, 0.5)) or 0.5) for t, p in scores.items()]
    best = max(ratios, default=0.0)
    if best >= 1.0:
        return "high"
    return "medium" if best >= MEDIUM_RATIO else "low"


def select_spread(bands: Mapping[str, str], n: int, seed: int = SEED) -> list[str]:
    """n patient ids spread across bands: each band is shuffled with the seed, then the
    bands are taken in turn (high, medium, low) until n are chosen or all run out."""
    rng = random.Random(seed)
    pools = {}
    for band in BANDS:
        ids = sorted(pid for pid, b in bands.items() if b == band)
        rng.shuffle(ids)
        pools[band] = ids
    chosen: list[str] = []
    while len(chosen) < n and any(pools.values()):
        for band in BANDS:
            if pools[band] and len(chosen) < n:
                chosen.append(pools[band].pop(0))
    return chosen


def score(frame: pd.DataFrame, models: Mapping, feature_cols: Sequence[str]) -> dict[str, list[float]]:
    X = frame[list(feature_cols)].astype(float).fillna(0)
    return {t: [float(p) for p in data["model"].predict_proba(X)[:, 1]] for t, data in models.items()}


def top_drivers(frame: pd.DataFrame, models: Mapping, feature_cols: Sequence[str]) -> list[dict[str, list[dict]]]:
    """Per row, per target: the TOP_DRIVERS largest |SHAP| features, as the predict path returns them."""
    cols = list(feature_cols)
    X = frame[cols].astype(float).fillna(0)
    out: list[dict[str, list[dict]]] = [{} for _ in range(len(X))]
    for target, data in models.items():
        explainer = data.get("explainer") or data["model"]
        values = explainer.shap_values(X)
        for i, row in enumerate(values):
            ranked = sorted(zip(cols, row, strict=True), key=lambda x: (-abs(float(x[1])), x[0]))
            out[i][target] = [{"feature": f, "shap_value": round(float(v), 4), "value": float(X.iloc[i][f])}
                              for f, v in ranked[:TOP_DRIVERS]]
    return out


async def signup_patient_ids() -> set[str]:
    """Self-registered patients (patients.source = 'signup'): never seeded, even if a frame carries them."""
    from app.data.models_pg import Patient
    async with db.get_session() as session:
        rows = await session.execute(select(Patient.patient_id).where(Patient.source == "signup"))
        return {str(r[0]) for r in rows}


async def pending_patient_ids() -> set[str]:
    async with db.get_session() as session:
        rows = await session.execute(select(SchedulingRecommendation.patient_id).where(
            SchedulingRecommendation.status == "pending").distinct())
        return {str(r[0]) for r in rows}


def load_live_model() -> tuple[dict, list[str]]:
    """The served bundle, verified by sha256 exactly as the API loads it."""
    from app.config import get_settings
    from app.ml import artifacts

    settings = get_settings()
    bundle, _, _ = artifacts.load_bundle(Path(settings.model_dir), settings.model_version or None)
    return bundle["models"], list(bundle["feature_cols"])


def load_live_frame(candidates: bool = False) -> pd.DataFrame:
    """The live population. With candidates, also the 16 candidate inputs, for a bundle that reads them (this CLI
    loads the bundle without app.main.apply_bundle, so the serving switch is off here)."""
    from app.ml.drift import load_live
    return load_live(candidates=True) if candidates else load_live()


def reads_candidate_inputs(feature_cols: Sequence[str] | None) -> bool:
    from app.ml.train import CANDIDATE_INPUT_COLS
    return bool(set(feature_cols or ()) & set(CANDIDATE_INPUT_COLS))


async def seed(n: int = 250, seed: int = SEED, *, frame: pd.DataFrame | None = None,
               models: Mapping | None = None, feature_cols: Sequence[str] | None = None,
               today: date | None = None) -> dict:
    if models is None:
        models, feature_cols = load_live_model()
    if frame is None:
        frame = load_live_frame(candidates=True) if reads_candidate_inputs(feature_cols) else load_live_frame()
    today = today or date.today()
    thresholds = {t: float(getattr(d["model"], "threshold", 0.5)) for t, d in models.items()}

    frame = frame.drop_duplicates("patient_id").reset_index(drop=True)
    frame["patient_id"] = frame["patient_id"].astype(str)
    # load_live already leaves signup patients out; this keeps any other frame from seeding them
    frame = frame[~frame["patient_id"].isin(await signup_patient_ids())].reset_index(drop=True)
    scores = score(frame, models, feature_cols)
    targets = list(scores)
    per_patient = {pid: {t: scores[t][i] for t in targets} for i, pid in enumerate(frame["patient_id"])}
    bands = {pid: risk_band(s, thresholds) for pid, s in per_patient.items()}

    chosen = select_spread(bands, n, seed)
    already = await pending_patient_ids()
    todo = [pid for pid in chosen if pid not in already]
    rows = frame.set_index("patient_id").loc[todo].reset_index() if todo else frame.iloc[0:0]
    drivers = top_drivers(rows, models, feature_cols) if todo else []

    inserted = []
    for i, pid in enumerate(todo):
        feats = rows.iloc[i]
        rec = rules.recommend(per_patient[pid], thresholds, drivers[i], today,
                              features={"adherence_rate_90d": float(feats["adherence_rate_90d"]),
                                        "n_sdoh_risks": float(feats["n_sdoh_risks"])})
        # the same function the "Suggest follow-up" button calls, looked up at call time
        await db.create_scheduling_recommendation(pid, rec.prediction_type, rec.predicted_probability,
                                                  rec.visit_type, rec.window_start, rec.window_end)
        inserted.append((pid, rec))

    return {
        "candidates": len(frame), "selected": len(chosen), "inserted": len(inserted),
        "skipped_pending": len(chosen) - len(todo),
        "by_band": dict(Counter(bands[pid] for pid, _ in inserted)),
        "by_visit_type": dict(Counter(r.visit_type for _, r in inserted)),
        "by_prediction_type": dict(Counter(r.prediction_type for _, r in inserted)),
    }


def _print_summary(s: dict) -> None:
    print(f"candidates {s['candidates']}, selected {s['selected']}, inserted {s['inserted']}, "
          f"skipped (already pending) {s['skipped_pending']}")
    for key in ("by_band", "by_visit_type", "by_prediction_type"):
        print(key.replace("_", " ") + ":")
        for name, count in sorted(s[key].items()):
            print(f"  {name:24s} {count}")


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(description="Seed pending follow-up recommendations from the live model.")
    ap.add_argument("--n", type=int, default=250, help="patients to select")
    ap.add_argument("--seed", type=int, default=SEED)
    args = ap.parse_args(argv)

    async def run():
        try:
            return await seed(args.n, args.seed)
        finally:
            await db.close_db()

    summary = asyncio.run(run())
    _print_summary(summary)
    return summary


if __name__ == "__main__":
    main()
