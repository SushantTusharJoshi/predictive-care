"""Background retraining with a verified hot-swap (POST /ops/retrain).

One run at a time per process: `start()` returns False while a run is going, which
the route turns into a 409. A run trains with the existing pipeline (the same code as
`python -m app.ml.train`), then loads the new artifact back through the hash check.
Only a bundle that verifies, and whose hash equals the one training computed in
memory, replaces the loaded models. Otherwise the previous manifest and metrics.json
are restored, so a restart still loads the old model.

The result of every run is kept in memory and in retrain-status.json in MODEL_DIR
(the Railway volume), so GET /ops/retrain survives a restart. A run cut off by a
restart is reported as failed.

Promotion gate (PC-F6, owner decision 2026-12-02: every retrain): whenever a current
model exists, a candidate replaces it only when `promotion_gate` passes on the
candidate's held-out test slice, which holds observed outcomes only and patients no
override row came from (app/ml/feedback.py). Both models are scored on those rows:

- every target trained with override labels has a higher test ROC-AUC than the
  current model's, and no other target's is lower;
- in the bias audit (app.ml.train.bias_audit), no pair of groups with a stable AUC
  in any dimension has an AUC gap more than BIAS_GAP_WIDENING wider than the
  current model's gap for that pair.

Agreement with overrides plays no part. The decision is made before anything is
written: a rejected candidate gets only its versioned files (models-<version>.pkl,
its .sha256, metrics-<version>.json); current.json and metrics.json are never
written for it, nothing is swapped, and the status says why. The existing checks (hash
verification, MODEL_VERSION pin) still apply on top. Only a first model, with no
current one to compare with, is promoted without the comparison.
"""
from __future__ import annotations

import json
import logging
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from app.ml import artifacts

logger = logging.getLogger(__name__)

STATUS_FILE = "retrain-status.json"
RESTORE = (artifacts.MANIFEST, "metrics.json")
BIAS_GAP_WIDENING = 0.01   # most a group pair's AUC gap may widen against the current model


def _now() -> str:
    return datetime.now(UTC).isoformat()


def snapshot(model_dir: Path | str) -> dict[str, bytes]:
    model_dir = Path(model_dir)
    return {n: (model_dir / n).read_bytes() for n in RESTORE if (model_dir / n).exists()}


def restore(model_dir: Path | str, saved: dict[str, bytes]):
    """Put the saved files back; a file that already holds the saved bytes is not rewritten."""
    model_dir = Path(model_dir)
    for name in RESTORE:
        path = model_dir / name
        if name in saved:
            if not path.exists() or path.read_bytes() != saved[name]:
                path.write_bytes(saved[name])
        elif path.exists():
            path.unlink()


def _gaps(audit: dict) -> dict[tuple, float]:
    return {(dim, *p["groups"]): p["gap"] for dim, d in audit["dimensions"].items() for p in d["pairs"]}


# What it does: decides whether a candidate trained with override labels may replace the current model.
# Catch it: "Clinicians overrode the model 300 times. How do you learn from that without fooling yourself?"
def promotion_gate(candidate: dict, incumbent: dict | None, test: pd.DataFrame, override_targets) -> dict:
    """Both models on the candidate's held-out test slice (observed outcomes only). Returns promote and why."""
    from app.ml.train import bias_audit, score_metrics

    override_targets = set(override_targets)
    out = {"applied": True, "slice": "test (observed outcomes, no override rows)",
           "rule": "targets trained with override labels: test ROC-AUC above the current model's; other targets: "
                   f"not below it; no bias-audit group pair's AUC gap wider by more than {BIAS_GAP_WIDENING}",
           "override_targets": sorted(override_targets), "targets": {}, "reasons": []}
    # DECISION: nothing to compare with (first model) means nothing to protect
    if not incumbent:
        out.update(promote=True, reasons=["no current model to compare with"])
        return out
    reasons = []
    for target in sorted(set(candidate) | set(incumbent)):
        cand, inc = (candidate.get(target) or {}).get("model"), (incumbent.get(target) or {}).get("model")
        if cand is None:
            reasons.append(f"{target}: the candidate has no model and the current one does")
            continue
        if inc is None:
            out["targets"][target] = {"note": "no current model for this target"}
            continue
        y = test[target].astype(int).to_numpy()
        p_c = cand.predict_proba(test[cand.feature_cols].astype(float))[:, 1]
        p_i = inc.predict_proba(test[inc.feature_cols].astype(float))[:, 1]
        auc_c, auc_i = score_metrics(y, p_c)["roc_auc"], score_metrics(y, p_i)["roc_auc"]
        entry = {"candidate_roc_auc": auc_c, "current_roc_auc": auc_i, "n": len(y), "positives": int(y.sum()),
                 "trained_with_override_labels": target in override_targets, "bias_widened": []}
        # STEP: discrimination on held-out outcomes
        if auc_c is None or auc_i is None:
            reasons.append(f"{target}: the test slice has one class, so the candidate cannot be judged")
        elif target in override_targets and not auc_c > auc_i:
            reasons.append(f"{target}: test ROC-AUC {auc_c} does not beat the current model's {auc_i}")
        elif target not in override_targets and auc_c < auc_i:
            reasons.append(f"{target}: test ROC-AUC {auc_c} is below the current model's {auc_i}")
        # STEP: the bias audit of both models on the same rows; a pair stable in both is compared
        gaps_c = _gaps(bias_audit(test, y, p_c, cand.threshold))
        gaps_i = _gaps(bias_audit(test, y, p_i, inc.threshold))
        for key in sorted(set(gaps_c) & set(gaps_i)):
            widened = round(gaps_c[key] - gaps_i[key], 4)
            if widened > BIAS_GAP_WIDENING:
                entry["bias_widened"].append({"dimension": key[0], "groups": list(key[1:]), "candidate_gap": gaps_c[key],
                                              "current_gap": gaps_i[key], "widened_by": widened})
                reasons.append(f"{target}: {key[0]} AUC gap {key[1]} vs {key[2]} widens from {gaps_i[key]} to "
                               f"{gaps_c[key]} (more than {BIAS_GAP_WIDENING})")
        entry["max_gap_widening"] = max((round(gaps_c[k] - gaps_i[k], 4) for k in set(gaps_c) & set(gaps_i)),
                                        default=None)
        out["targets"][target] = entry
    out.update(promote=not reasons, reasons=reasons)
    return out


class Retrainer:
    def __init__(self, model_dir: Path | str, train_fn: Callable[[], dict],
                 apply_fn: Callable[[dict, dict, dict], None], current_version: Callable[[], str | None],
                 pinned_version: str | None = None):
        self.model_dir = Path(model_dir)
        self.train_fn = train_fn
        self.apply_fn = apply_fn
        self.current_version = current_version
        self.pinned_version = pinned_version or None
        self._lock = threading.Lock()
        self.thread: threading.Thread | None = None
        self._status = self._load_status()

    def _load_status(self) -> dict:
        try:
            status = json.loads((self.model_dir / STATUS_FILE).read_text())
        except (OSError, ValueError):
            return {"state": "idle"}
        if status.get("state") == "running":
            status.update(state="failed", error="interrupted by a restart", finished_at=None)
        return status

    def _save_status(self):
        try:
            self.model_dir.mkdir(parents=True, exist_ok=True)
            (self.model_dir / STATUS_FILE).write_text(json.dumps(self._status, indent=2))
        except OSError as e:
            logger.warning("Could not write %s (%s)", STATUS_FILE, type(e).__name__)

    def status(self) -> dict:
        return {**self._status, "running": self._lock.locked()}

    def start(self, trigger: str = "api") -> dict | None:
        """Start a run in a background thread, or return None if one is running."""
        if not self._lock.acquire(blocking=False):
            return None
        self._status = {"state": "running", "run_id": uuid.uuid4().hex[:12], "trigger": trigger,
                        "started_at": _now(), "finished_at": None, "previous_version": self.current_version(),
                        "new_version": None, "verified": None, "swapped": False, "error": None}
        self._save_status()
        self.thread = threading.Thread(target=self._run, name="retrain", daemon=True)
        self.thread.start()
        return dict(self._status)

    def _snapshot(self) -> dict[str, bytes]:
        return snapshot(self.model_dir)

    def _restore(self, saved: dict[str, bytes]):
        restore(self.model_dir, saved)

    def _verify(self, metrics: dict, version: str | None = None) -> tuple[dict, dict, dict]:
        """Load the new artifact the way the API does; refuse anything that does not match.

        version: load that version's own files instead of the one current.json names (a candidate
        the promotion gate kept out, whose current.json was put back)."""
        expected = metrics.get("artifact") or {}
        bundle, loaded_metrics, manifest = artifacts.load_bundle(self.model_dir, version)
        if manifest.get("version") != expected.get("version") or manifest.get("sha256") != expected.get("sha256"):
            raise artifacts.ArtifactError("manifest does not name the artifact this run trained")
        if not bundle.get("models"):
            raise artifacts.ArtifactError("the new bundle has no trained targets")
        return bundle, loaded_metrics, manifest

    def _run(self):
        saved = self._snapshot()
        result: dict = {}
        try:
            metrics = self.train_fn()
            result["new_version"] = (metrics.get("artifact") or {}).get("version")
            promotion = metrics.get("promotion")
            rejected = bool(promotion) and promotion.get("promote") is False
            if rejected:  # the gate kept the current model; train_fn left the current files alone, this re-checks
                self._restore(saved)
            try:
                bundle, loaded_metrics, manifest = self._verify(metrics, result["new_version"] if rejected else None)
            except artifacts.ArtifactError as e:
                self._restore(saved)
                result.update(state="failed", verified=False, error=f"verification failed: {e}")
            else:
                result.update(verified=True, sha256=manifest["sha256"],
                              override_feedback=metrics.get("override_feedback"))
                if promotion:
                    result["promotion"] = promotion
                if rejected:
                    result.update(state="succeeded", swapped=False,
                                  note="promotion gate kept the current model: " + "; ".join(promotion["reasons"]))
                elif self.pinned_version:
                    result.update(state="succeeded", swapped=False,
                                  note=f"MODEL_VERSION pins {self.pinned_version}; not swapped")
                else:
                    self.apply_fn(bundle, loaded_metrics, manifest)
                    result.update(state="succeeded", swapped=True)
                    artifacts.upload(self.model_dir, manifest)  # no-op unless MODEL_S3_URI is set
        except Exception as e:  # training itself failed
            logger.exception("Retrain failed")
            self._restore(saved)
            result.update(state="failed", verified=False, error=f"{type(e).__name__}: {str(e)[:300]}")
        finally:
            self._status = {**self._status, **result, "finished_at": _now()}
            self._save_status()
            logger.info("Retrain %s: %s (%s -> %s)", self._status["run_id"], self._status["state"],
                        self._status["previous_version"], self._status.get("new_version"))
            self._lock.release()
