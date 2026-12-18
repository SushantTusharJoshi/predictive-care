"""NFR-4.1.5 quarterly bias audit.

    GET /ops/bias-audit    the served models' bias audit on live labelled outcomes (app/ml/live_bias_audit.py);
                           machine token (OPS_TOKEN), like /ops/drift. .github/workflows/bias-audit.yml calls it
                           once a quarter. Reporting only: it changes no model, threshold or gate.
"""
import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, Request

from app.services.auth import require_ops_token
from app.services.rate_limit import limiter

logger = logging.getLogger(__name__)

router = APIRouter(tags=["ops"])


def _audit() -> dict:
    """Runs in a worker thread: the labelled outcomes come from the sync engine."""
    from app import main  # the served bundle lives in main; imported late to avoid a cycle
    from app.ml.live_bias_audit import live_bias_audit

    # a model refused at load (main.UNSERVABLE_INPUTS) is left out, and so are 7 and 14-day ones (live targets only)
    models = main.live_targets_only(main.scorable_models())
    report = live_bias_audit(models, list(main.FEATURE_COLS), main.MODEL_INFO.get("as_of"),
                             main.MODEL_INFO.get("source"))
    return {"model_version": main.MODEL_INFO.get("version"), **report}


@router.get("/ops/bias-audit")
@limiter.limit("5/minute")
async def ops_bias_audit(request: Request, ops=Depends(require_ops_token)):
    from app import main

    if not main.MODELS or not main.FEATURE_COLS:
        raise HTTPException(503, "Models not loaded")
    report = await asyncio.to_thread(_audit)
    await main.log_audit(ops["username"], ops["role"], "view_bias_audit", "ops/bias-audit",
                         details={"status": report["status"], "model_version": report["model_version"],
                                  "review_needed": report["review_needed"]})
    return report
