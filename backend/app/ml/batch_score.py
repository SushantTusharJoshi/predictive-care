"""NFR-4.4.2: nightly batch scoring. Scores every live patient for every loaded target with the live model and
stores the scores (app/data/models_scores.py) with the model version and the run's time.

    python -m app.ml.batch_score        the CLI: loads the live bundle as the API does, runs once, prints the run
    POST /ops/scores/run                the same run inside the API, for the machine token (batch-score.yml calls it)

The scores come from the same path the list's risk sort uses (app.main._population_scores: drift.load_live and the
loaded models), here over every patient instead of the newest DRIFT_MAX_PATIENTS. A failure marks the run failed
(score_runs.status) and the CLI exits nonzero; the previous scores stay as they were.
"""
import argparse
import json
import logging
import sys
from datetime import UTC, datetime

logger = logging.getLogger(__name__)


class BatchScoreError(RuntimeError):
    """A run that must not store anything (no models, no patients, the model changed mid-run)."""


class BatchScoreFailed(RuntimeError):
    """Raised after a failed run is recorded; `run` is that run's score_runs row."""

    def __init__(self, run: dict | None):
        super().__init__(f"batch scoring failed: {(run or {}).get('error')}")
        self.run = run


def run(trigger: str) -> dict:
    """One batch run (sync: call it from a worker thread inside the API). The succeeded run's score_runs row;
    BatchScoreFailed (with the failed row) on any error."""
    import app.main as m
    from app.data import models_scores as store

    version = m.MODEL_INFO["version"]
    targets = sorted(t for t, e in dict(m.MODELS).items() if e.get("model"))
    run_id = store.start_run(trigger, version)
    try:
        if not targets or not m.FEATURE_COLS or not version:
            raise BatchScoreError("models not loaded")
        calibrated = {t: m._is_calibrated(m.MODELS[t]) for t in targets}
        population = m._population_scores(every_patient=True)
        if m.MODEL_INFO["version"] != version:
            raise BatchScoreError("the model changed during the run")
        if not population:
            raise BatchScoreError("no live patients to score")
        scores = {pid: {t: s[t] for t in targets if t in s} for pid, s in population.items()}
        store.store_scores(run_id, version, datetime.now(UTC), scores, calibrated)
    except Exception as e:
        logger.exception("Batch scoring run %s failed", run_id)
        try:
            store.fail_run(run_id, str(e) if isinstance(e, BatchScoreError) else type(e).__name__)
        except Exception:
            logger.exception("Could not record batch scoring run %s as failed", run_id)
        raise BatchScoreFailed(_safe_get(store, run_id)) from e
    return store.get_run(run_id)


def _safe_get(store, run_id: str) -> dict | None:
    try:
        return store.get_run(run_id)
    except Exception:
        return {"run_id": run_id, "status": "failed", "error": "the run row could not be read"}


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(prog="python -m app.ml.batch_score", description=__doc__.splitlines()[0]).parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    import app.main as m
    from app.data import models_scores as store
    from app.data.database_pg import get_sync_engine

    store.ensure_tables(get_sync_engine())
    m.load_models()
    try:
        result = run("cli")
    except BatchScoreFailed as e:
        print(json.dumps(e.run))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
