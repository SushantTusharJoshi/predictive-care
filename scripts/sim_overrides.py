"""Simulated clinician overrides for local and staging demos of PC-F6. Never for production.

    cd backend
    python -I ../scripts/sim_overrides.py --target-host 127.0.0.1 --dry-run     # what would be written, nothing written
    python -I ../scripts/sim_overrides.py --target-host 127.0.0.1 --n 300       # add 300 (DATABASE_URL_SYNC)
    python -I ../scripts/sim_overrides.py --target-host 127.0.0.1 --n 300 --adversarial   # backwards (gate demo)
    python -I ../scripts/sim_overrides.py --target-host HOST --staging-host HOST --n 300   # a named staging database

What a simulated clinician does: for a patient of the live population (drift.load_live, signup
patients excluded) they see the served model's score for one target and form their own estimate
from a noisy version of the patient's true risk. The true risk is the planted rule that generated
the outcomes (app.data.rearrange_outcomes.planted_risk on features from before the serving anchor):

    clinician score = sigmoid(intercept[target] + STRENGTH x planted_risk + Normal(0, noise))

intercept[target] is set so the mean clinician score equals the target's observed rate in the
training window. The clinician overrides when their score and the model's sit on different sides
of the model's threshold, or differ by more than --margin on the log-odds scale; other cases are
left alone. Patients are visited in a seeded random order until --n overrides are collected.
--adversarial flips the sign of the true risk (clinicians who rank patients backwards); it exists
only to show that the promotion gate keeps such a model out.

Every row is marked simulated: clinician_username "sim-clinician-NN" and a reason that starts with
"[simulated]" and names the run key. Add-only: the script only inserts into hitl_actions, never
updates or deletes. Idempotent: a run whose key (seed, n, noise, margin, adversarial, anchor and the
served model version) already has rows writes nothing. created_at is the serving anchor, the
simulated day on which the clinician saw the score.

It refuses to run unless ENVIRONMENT is development, test, local or staging, and never when the
environment is production (including a Railway production environment with ENVIRONMENT unset).
It also checks the database it would write to, before reading anything: --target-host is required
and must equal the host in the database URL; the host must be localhost, 127.0.0.1 or ::1, or the
staging host named with --staging-host; and any host that contains "production" or looks like the
production Railway host in docs/ops/staging-and-backups.md is refused, whatever the flags say. So a
laptop with ENVIRONMENT unset and DATABASE_URL pointing at a remote production database is refused.
Run with -I so neither the current directory nor PYTHON* variables reach the import path; this file
adds only the repository's backend/ directory.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import sys
from datetime import datetime, time, timedelta
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

logger = logging.getLogger("sim_overrides")

ALLOWED_ENVIRONMENTS = {"development", "test", "local", "staging"}
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
# any host naming production, and the production API host pattern of docs/ops/staging-and-backups.md
PRODUCTION_HOST = re.compile(r"production|-production-[0-9a-f]+\.up\.railway\.app$", re.IGNORECASE)
SEED = 20261202
N_CLINICIANS = 5
TARGETS = ("er_visit_30d", "care_need_90d", "care_need_30d")


class RefusedEnvironment(RuntimeError):
    pass


class RefusedHost(RefusedEnvironment):
    pass


def check_environment(settings) -> str:
    """The environment name, or RefusedEnvironment for production or anything not on the allow list."""
    env = (settings.environment or "").strip().lower()
    railway = (getattr(settings, "railway_environment_name", "") or "").strip().lower()
    if env in ("production", "prod") or railway == "production":
        raise RefusedEnvironment("simulated overrides are never written in production")
    if env not in ALLOWED_ENVIRONMENTS:
        raise RefusedEnvironment(f"ENVIRONMENT={env!r} is not one of {sorted(ALLOWED_ENVIRONMENTS)}")
    return env


def check_database_host(url, target_host: str | None, staging_host: str | None = None) -> str:
    """The database host, or RefusedHost unless it is local or the named staging host and equals --target-host."""
    from sqlalchemy.engine import make_url

    host = (make_url(str(url)).host or "").strip().lower()
    if not host:
        raise RefusedHost("the database URL names no host; give one (for example 127.0.0.1)")
    if not target_host:
        raise RefusedHost(f"--target-host is required and must equal the database host ({host})")
    if target_host.strip().lower() != host:
        raise RefusedHost(f"--target-host {target_host!r} is not the database host {host!r}")
    if PRODUCTION_HOST.search(host):
        raise RefusedHost(f"{host!r} looks like a production host; simulated overrides are never written there")
    if host in LOCAL_HOSTS:
        return host
    if staging_host and staging_host.strip().lower() == host:
        return host
    raise RefusedHost(f"{host!r} is not local and was not named with --staging-host")


def _sigmoid(x):
    return 1.0 / (1.0 + np.exp(-np.asarray(x, dtype=float)))


def _logit(p):
    p = np.clip(np.asarray(p, dtype=float), 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


def intercept_for_rate(z, rate: float) -> float:
    """a with mean(sigmoid(a + z)) == rate (bisection; the mean grows with a)."""
    lo, hi = -30.0, 30.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if float(np.mean(_sigmoid(np.asarray(z) + mid))) < rate:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def simulate(patient_ids, risk, model_scores: dict, thresholds: dict, rates: dict, n: int, seed: int = SEED,
             noise: float = 0.5, margin: float = 1.0, adversarial: bool = False, strength: float = 1.5) -> pd.DataFrame:
    """Pure part: which (patient, target) pairs a simulated clinician overrides, and with what score.

    patient_ids and risk are aligned arrays (planted risk, logit scale); model_scores[target] is aligned with
    them too. Returns columns patient_id, prediction_type, original_value, overridden_value, clinician.
    """
    rng = np.random.default_rng(seed)
    risk = np.asarray(risk, dtype=float)
    z = (-1.0 if adversarial else 1.0) * strength * (risk - risk.mean())
    # STEP: each clinician's estimate for every (patient, target): noisy true risk at the target's base rate
    estimate = {t: _sigmoid(intercept_for_rate(z, rates[t]) + z + rng.normal(0, noise, len(z))) for t in model_scores}
    # STEP: visit (patient, target) pairs in a seeded order; override where clinician and model disagree
    pairs = [(i, t) for i in range(len(z)) for t in sorted(model_scores)]
    order = rng.permutation(len(pairs))
    rows = []
    for k in order:
        i, t = pairs[k]
        model, clin, thr = float(model_scores[t][i]), float(estimate[t][i]), float(thresholds[t])
        disagrees = (model >= thr) != (clin >= thr) or abs(float(_logit(clin) - _logit(model))) > margin
        if not disagrees:
            continue
        rows.append({"patient_id": str(patient_ids[i]), "prediction_type": t, "original_value": round(model, 6),
                     "overridden_value": round(clin, 6), "clinician": f"sim-clinician-{len(rows) % N_CLINICIANS + 1:02d}"})
        if len(rows) >= n:
            break
    return pd.DataFrame(rows, columns=["patient_id", "prediction_type", "original_value", "overridden_value",
                                       "clinician"])


def run_key(**params) -> str:
    return hashlib.sha256(json.dumps(params, sort_keys=True, default=str).encode()).hexdigest()[:12]


def write(engine, rows: pd.DataFrame, key: str, created_at: datetime, params: dict) -> int:
    """Insert only; nothing when this run key already has rows. Returns the rows written."""
    from sqlalchemy import text

    reason = f"[simulated] scripts/sim_overrides.py run {key} " + json.dumps(params, sort_keys=True, default=str)
    with engine.begin() as conn:
        done = conn.execute(text("SELECT COUNT(*) FROM hitl_actions WHERE action_type = 'override_prediction' "
                                 "AND reason LIKE :k"), {"k": f"[simulated] scripts/sim_overrides.py run {key} %"})
        if done.scalar():
            return 0
        conn.execute(text(
            "INSERT INTO hitl_actions (patient_id, clinician_username, action_type, prediction_type, original_value,"
            " overridden_value, reason, feedback_rating, created_at) VALUES (CAST(:pid AS uuid), :clin,"
            " 'override_prediction', :t, :orig, :over, :reason, '', :created)"),
            [{"pid": r.patient_id, "clin": r.clinician, "t": r.prediction_type, "orig": float(r.original_value),
              "over": float(r.overridden_value), "reason": reason, "created": created_at}
             for r in rows.itertuples()])
    return len(rows)


def main(argv=None, engine=None, settings=None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--n", type=int, default=300, help="overrides to add")
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--noise", type=float, default=0.5, help="sd of the clinician's error on the log-odds scale")
    ap.add_argument("--margin", type=float, default=1.0, help="log-odds difference that also counts as disagreeing")
    ap.add_argument("--adversarial", action="store_true", help="clinicians rank patients backwards (gate demo)")
    ap.add_argument("--model-dir", default=None)
    ap.add_argument("--target-host", default=None, help="required: the database host you mean to write to")
    ap.add_argument("--staging-host", default=None, help="a non-local staging database host to allow")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    from sqlalchemy import text

    from app.config import get_settings
    from app.data import rearrange_outcomes as ro
    from app.data.database_pg import _DATA_AS_OF_SQL, get_sync_engine
    from app.ml import artifacts, drift
    from app.ml.train import load_postgres

    settings = settings or get_settings()
    env = check_environment(settings)
    engine = engine or get_sync_engine()
    host = check_database_host(engine.url, args.target_host, args.staging_host)   # before any read
    bundle, _, manifest = artifacts.load_bundle(Path(args.model_dir or settings.model_dir))
    models = {t: e["model"] for t, e in bundle["models"].items() if t in TARGETS}

    with engine.connect() as conn:
        latest = conn.execute(text(_DATA_AS_OF_SQL)).scalar()
        anchor = latest + timedelta(days=1)
        planted = pd.read_sql(text(ro._FEATURES_SQL), conn, params={"idx": anchor})
    live = drift.load_live(engine)
    live["patient_id"] = live["patient_id"].astype(str)
    risk = ro.planted_risk(planted).reindex(live["patient_id"]).fillna(0).to_numpy()
    train_frame, _ = load_postgres(engine)   # the training window's observed rates set each target's base rate
    rates = {t: float(train_frame[t].mean()) for t in models}
    scores = {t: m.predict_proba(live[m.feature_cols])[:, 1] for t, m in models.items()}
    thresholds = {t: float(m.threshold) for t, m in models.items()}

    params = {"seed": args.seed, "n": args.n, "noise": args.noise, "margin": args.margin,
              "adversarial": args.adversarial, "anchor": str(anchor), "model_version": manifest["version"]}
    rows = simulate(live["patient_id"].to_numpy(), risk, scores, thresholds, rates, args.n, seed=args.seed,
                    noise=args.noise, margin=args.margin, adversarial=args.adversarial)
    key = run_key(**params)
    summary = {"environment": env, "database_host": host, "run_key": key, **params, "generated": len(rows),
               "by_target": rows["prediction_type"].value_counts().sort_index().to_dict() if len(rows) else {},
               "mean_clinician_score": round(float(rows["overridden_value"].mean()), 4) if len(rows) else None}
    if args.dry_run:
        summary["written"] = 0
    else:
        summary["written"] = write(engine, rows, key, datetime.combine(anchor, time(12, 0)), params)
    logger.info("sim_overrides: %s", summary)
    return summary


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        print(json.dumps(main(), indent=2, default=str))
    except RefusedEnvironment as e:
        print(f"refused: {e}", file=sys.stderr)
        raise SystemExit(2) from None
