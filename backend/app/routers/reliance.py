"""Research seed: the admin's Reliance panel (app.services.reliance).

    GET /oversight/reliance   admin (the same roles as GET /oversight): aggregates only, no patient or clinician

Override rate with and without the explanation viewed, median decision seconds per group, and how often the model
was followed when it was right and when it was wrong. Study data: nothing here feeds retraining.
"""
from fastapi import APIRouter, Depends, Request

import app.data.database_pg as db
from app.services import oversight
from app.services import reliance as svc
from app.services.auth import require_role, roles_with
from app.services.rate_limit import READ, limiter

router = APIRouter(tags=["oversight"])


@router.get("/oversight/reliance")
@limiter.limit(READ)
async def reliance_view(request: Request, user=Depends(require_role(roles_with("flag_decisions")))):
    from app import main  # the served bundle lives in main; imported late to avoid a cycle

    decisions, recs, encounters, data_latest = await svc.load_reliance_inputs()
    result = svc.summarize(decisions, recs, encounters, data_latest, oversight.model_thresholds(dict(main.MODELS)))
    await db.log_audit(user["username"], user["role"], "view_reliance", "oversight",
                       details={"outcome": "allowed", "decisions": result["total_decisions"]})
    return result
