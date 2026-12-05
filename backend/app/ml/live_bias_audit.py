"""NFR-4.1.5: the quarterly bias audit on outcomes the served model never saw.

The same audit training runs on its test slice (app.ml.train.bias_audit: subgroup AUC by archetype, age band, gender,
insurance, race and ethnicity, selection and true positive rate gaps), run here on the live labelled patients the AUC
check uses (app.ml.drift.load_labelled: features from before the model's data end, outcomes in the windows after it),
scored by the served models at their own thresholds. A pair of stable groups whose AUC differs by more than 0.05
(train.BIAS_AUC_GAP) sets review_needed. Reporting only: no model, threshold or gate changes, and nothing is retrained.
"""
from __future__ import annotations

from collections.abc import Callable
from datetime import date


def live_bias_audit(models: dict, cols: list[str], model_as_of: str | None, model_source: str | None,
                    load: Callable | None = None) -> dict:
    """{"status", "review_needed", "review_flags", "targets": {target: audit or reason}}.

    status: review_needed (a flagged AUC gap), ok (at least one target audited, none flagged), not_enough_labels
    (no target's label window has closed yet) or unknown (the model was not trained on this database, or the data
    could not be loaded). A target whose window is still open says so and is not audited.
    """
    from app.ml import drift
    from app.ml.train import BIAS_AUC_GAP, bias_audit

    base = {"max_auc_gap": BIAS_AUC_GAP, "model_as_of": model_as_of, "slice": "live labelled outcomes"}
    if model_source != "postgres" or not model_as_of:
        return {**base, "status": "unknown", "review_needed": False, "review_flags": [], "targets": {},
                "reason": "the loaded model was not trained on the database (metrics.json has no Postgres as_of)"}
    try:
        as_of = date.fromisoformat(model_as_of)
        df, latest = (load or drift.load_labelled)(as_of)
        targets: dict[str, dict] = {}
        for t, m in sorted(models.items()):
            if df.empty or t not in df.columns or not drift.label_window_closed(t, as_of, latest):
                targets[t] = {"status": "not_enough_labels", "reason": "the outcome window has not closed in the data"}
                continue
            p = m.predict_proba(df[cols])[:, 1]
            audit = bias_audit(df, df[t].to_numpy(), p, float(getattr(m, "threshold", 0.5)))
            targets[t] = {"status": "review_needed" if audit["review_needed"] else "ok", "n": len(df), **audit}
    except Exception as e:   # the scheduled job reports the reason instead of failing on a data problem
        return {**base, "status": "unknown", "review_needed": False, "review_flags": [], "targets": {},
                "reason": f"labelled outcomes could not be loaded ({type(e).__name__})"}
    flags = [f"{t}: {f}" for t, a in targets.items() for f in a.get("review_flags", [])]
    audited = [a for a in targets.values() if a["status"] != "not_enough_labels"]
    status = "review_needed" if flags else ("ok" if audited else "not_enough_labels")
    return {**base, "data_latest": str(latest) if latest else None, "status": status, "review_needed": bool(flags),
            "review_flags": flags, "targets": targets}
