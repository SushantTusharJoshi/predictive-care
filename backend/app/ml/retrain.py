"""Background retraining with a verified hot-swap (POST /ops/retrain).

One run at a time per process: `start()` returns False while a run is going, which
the route turns into a 409. A run trains with the existing pipeline (the same code as
`python -m app.ml.train`), then loads the new artifact back through the hash check.
Only a bundle that verifies, and whose hash equals the one training computed in
memory, replaces the loaded models. Otherwise the previous manifest and metrics.json
are restored, so a restart still loads the old model.

The result of every run is kept in memory and in retrain-status.json in MODEL_DIR
(the Railway volume), so GET /ops/retrain survives a restart. A run cut off by a
restart is reported as failed. The status also keeps the last HISTORY_KEPT finished
runs (`history`: run id, trigger, outcome) and `gate_rejections`: how many runs in a
row the promotion gate kept out, `repeated` from REPEATED_REJECTIONS on.

Promotion gate (PC-F6, owner decision 2026-12-02: every retrain): whenever a current
model exists, a candidate replaces it only when `promotion_gate` passes on the
candidate's held-out test slice, which holds observed outcomes only and patients no
override row came from (app/ml/feedback.py). Both models are scored on those rows:

- every target trained with override labels has a higher test ROC-AUC than the
  current model's, and no other target's is lower;
- in the bias audit (app.ml.train.bias_audit), no pair of groups with a stable AUC
  in any dimension has an AUC gap more than BIAS_GAP_WIDENING wider than the
  current model's gap for that pair.

PROMOTION_BIAS_RULE picks the bias check: `pair` (the default, the rule above) or
`max_gap_interval` (softer, owner-approved experiment 2026-12-03, off unless set): per
dimension, the largest AUC gap between stable groups, candidate minus current, with a
paired 95% patient bootstrap interval; it blocks when the whole interval is above
BIAS_GAP_WIDENING, or when the widening itself is above PROMOTION_BIAS_POINT_CAP (default
BIAS_POINT_CAP). Groups with fewer than PROMOTION_BIAS_MIN_POSITIVES test positives (default
BIAS_MIN_POSITIVES) are left out of it and listed as too small to judge; a dimension with no group at or above
that minimum is reported as not judged and falls back to the pair rule above (owner, 2026-12-04), and so does a
dimension with exactly one group at the minimum, where this rule has no gap to compare (owner, 2026-12-05; a group
counts only with MIN_GROUP_FOR_AUC test negatives too, so this rule can compare it);
`not_judged` names both kinds and says when even the pair rule has no stable pair there. Any other rule value falls
back to `pair`, which reads neither of the two settings.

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
import os
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from app.ml import artifacts

logger = logging.getLogger(__name__)

STATUS_FILE = "retrain-status.json"
RESTORE = (artifacts.MANIFEST, "metrics.json")
BIAS_GAP_WIDENING = 0.01   # most a group pair's AUC gap may widen against the current model
BIAS_RULES = ("pair", "max_gap_interval")   # PROMOTION_BIAS_RULE; the first is the default
BIAS_BOOTSTRAP_ROUNDS = 200                  # rounds for the max_gap_interval rule's interval
BIAS_POINT_CAP = 0.03      # max_gap_interval: a point widening above this blocks too (PROMOTION_BIAS_POINT_CAP)
BIAS_MIN_POSITIVES = 30    # max_gap_interval: groups with fewer test positives are not judged (PROMOTION_BIAS_MIN_POSITIVES)
HISTORY_KEPT = 10          # finished runs kept in the status (`history`), newest last
REPEATED_REJECTIONS = 3    # this many gate rejections in a row is called out in the status and the monitor summary


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _outcome(result: dict) -> str:
    """How a finished run ended, for the history: promoted, kept_out (by the promotion gate), pinned or failed."""
    if result.get("state") != "succeeded":
        return "failed"
    if result.get("swapped"):
        return "promoted"
    return "kept_out" if (result.get("promotion") or {}).get("promote") is False else "pinned"


def gate_rejections(history: list[dict]) -> dict:
    """The promotion gate's rejections in a row, counted back from the latest finished run. `repeated` when the last
    REPEATED_REJECTIONS runs were all kept out: retraining keeps producing models the gate refuses, so the live model
    is ageing and a person should look at the reasons."""
    in_a_row = 0
    for run in reversed(history):
        if run.get("outcome") != "kept_out":
            break
        in_a_row += 1
    out = {"in_a_row": in_a_row, "repeated": in_a_row >= REPEATED_REJECTIONS, "threshold": REPEATED_REJECTIONS}
    if out["repeated"]:
        runs = ", ".join(str(r.get("run_id")) for r in history[-in_a_row:])
        out["message"] = (f"The promotion gate kept out the last {in_a_row} retrains in a row (runs {runs}), so the "
                          "live model has not changed. Latest reasons: "
                          + ("; ".join(history[-1].get("reasons") or []) or "not recorded"))
    return out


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


def _auc(y, p) -> float | None:
    from sklearn.metrics import roc_auc_score

    return float(roc_auc_score(y, p)) if len(set(np.asarray(y).tolist())) == 2 else None


def _round4(v: float | None) -> float | None:
    return None if v is None else round(v, 4)


def _round6(v):
    if isinstance(v, list):
        return [round(x, 6) for x in v]
    return round(v, 6) if isinstance(v, float) else v


def _group_aucs(test: pd.DataFrame, y, p) -> tuple[dict[tuple[str, str], float], list[str]]:
    """Unrounded ROC-AUC per group of the bias audit's dimensions (app.ml.train.demographic_groups) that has
    MIN_GROUP_FOR_AUC positives and negatives, and the groups too small to compare."""
    from app.ml.train import MIN_GROUP_FOR_AUC, demographic_groups

    y, p = np.asarray(y), np.asarray(p)
    stable, small = {}, []
    for dim, groups in demographic_groups(test).items():
        g = np.asarray(groups).astype(str)
        for name in sorted(set(g.tolist())):
            m = g == name
            pos = int(y[m].sum())
            neg = int(m.sum()) - pos
            if pos >= MIN_GROUP_FOR_AUC and neg >= MIN_GROUP_FOR_AUC:
                stable[(dim, name)] = _auc(y[m], p[m])
            else:
                small.append(f"{dim}: {name} ({pos} positives, {neg} negatives)")
    return stable, small


def _pair_gaps(aucs: dict[tuple[str, str], float]) -> dict[tuple[str, str, str], float]:
    """|AUC a - AUC b| for every pair of groups in one dimension, unrounded."""
    by_dim: dict[str, list[tuple[str, float]]] = {}
    for (dim, name), auc in aucs.items():
        by_dim.setdefault(dim, []).append((name, auc))
    out = {}
    for dim, items in by_dim.items():
        items.sort()
        for i, (a, x) in enumerate(items):
            for b, z in items[i + 1:]:
                out[(dim, a, b)] = abs(x - z)
    return out


def bias_rule(env=None) -> str:
    """PROMOTION_BIAS_RULE, or `pair` when it is unset or not one of BIAS_RULES (a typo keeps today's rule)."""
    env = os.environ if env is None else env
    value = (env.get("PROMOTION_BIAS_RULE") or "").strip().lower()
    return value if value in BIAS_RULES else BIAS_RULES[0]


def bias_point_cap(env=None) -> float:
    """PROMOTION_BIAS_POINT_CAP, a number above 0; BIAS_POINT_CAP when unset or not one (a typo keeps the default)."""
    env = os.environ if env is None else env
    try:
        value = float((env.get("PROMOTION_BIAS_POINT_CAP") or "").strip())
    except ValueError:
        return BIAS_POINT_CAP
    return value if np.isfinite(value) and value > 0 else BIAS_POINT_CAP


def bias_min_positives(env=None) -> int:
    """PROMOTION_BIAS_MIN_POSITIVES, a whole number from 1; BIAS_MIN_POSITIVES when unset or not one."""
    env = os.environ if env is None else env
    try:
        value = int((env.get("PROMOTION_BIAS_MIN_POSITIVES") or "").strip())
    except ValueError:
        return BIAS_MIN_POSITIVES
    return value if value >= 1 else BIAS_MIN_POSITIVES


def _group_positives(test: pd.DataFrame, y) -> dict[tuple[str, str], int]:
    """Positives in the test slice per group of the bias audit's dimensions (app.ml.train.demographic_groups)."""
    from app.ml.train import demographic_groups

    y = np.asarray(y)
    out = {}
    for dim, groups in demographic_groups(test).items():
        g = np.asarray(groups).astype(str)
        for name in sorted(set(g.tolist())):
            out[(dim, name)] = int(y[g == name].sum())
    return out


def _max_gap(y, p, masks: dict[str, np.ndarray], w=None) -> float | None:
    """Largest |AUC a - AUC b| among the groups whose rows still hold both classes; None below two such groups."""
    from sklearn.metrics import roc_auc_score

    aucs = []
    for m in masks.values():
        keep = m if w is None else m & (w > 0)
        if len(set(y[keep].tolist())) == 2:
            aucs.append(roc_auc_score(y[keep], p[keep], sample_weight=None if w is None else w[keep]))
    return max(aucs) - min(aucs) if len(aucs) >= 2 else None


def max_gap_widening(test: pd.DataFrame, y, p_c, p_i, stable: dict, rounds: int = BIAS_BOOTSTRAP_ROUNDS,
                     seed: int | None = None) -> dict[str, dict]:
    """Per dimension with two or more stable groups: the largest AUC gap of each model and the candidate's widening
    (candidate minus current), with a paired 95% bootstrap interval over test rows (one row per patient), both
    models scored on the same resampled rows. stable: the (dimension, group) keys of _group_aucs."""
    from app.ml.train import SEED, demographic_groups

    y, p_c, p_i = np.asarray(y), np.asarray(p_c), np.asarray(p_i)
    seed = SEED if seed is None else seed
    groups = {dim: np.asarray(g).astype(str) for dim, g in demographic_groups(test).items()}
    rng = np.random.default_rng(seed)
    out = {}
    for dim in sorted({d for d, _ in stable}):
        masks = {name: groups[dim] == name for d, name in stable if d == dim}
        if len(masks) < 2:
            continue
        gap_c, gap_i = _max_gap(y, p_c, masks), _max_gap(y, p_i, masks)
        diffs = []
        for _ in range(rounds):
            w = np.bincount(rng.integers(0, len(y), len(y)), minlength=len(y))
            c, i = _max_gap(y, p_c, masks, w), _max_gap(y, p_i, masks, w)
            if c is not None and i is not None:
                diffs.append(c - i)
        ci = [float(np.percentile(diffs, 2.5)), float(np.percentile(diffs, 97.5))] if diffs else None
        out[dim] = {"candidate_gap": gap_c, "current_gap": gap_i, "widened_by": gap_c - gap_i,
                    "widened_by_95": ci, "rounds": len(diffs)}
    return out


# What it does: decides whether a candidate trained with override labels may replace the current model.
# Catch it: "Clinicians overrode the model 300 times. How do you learn from that without fooling yourself?"
def promotion_gate(candidate: dict, incumbent: dict | None, test: pd.DataFrame, override_targets,
                   rule: str | None = None, rounds: int = BIAS_BOOTSTRAP_ROUNDS, point_cap: float | None = None,
                   min_positives: int | None = None) -> dict:
    """Both models on the candidate's held-out test slice (observed outcomes only). Returns promote and why.

    rule: the bias check, `pair` or `max_gap_interval`; None reads PROMOTION_BIAS_RULE (default `pair`).
    point_cap and min_positives: the max_gap_interval rule's point cap and minimum group positives; None reads
    PROMOTION_BIAS_POINT_CAP and PROMOTION_BIAS_MIN_POSITIVES. The `pair` rule never reads them.
    Every comparison uses unrounded ROC-AUCs and gaps; the report shows them rounded."""
    override_targets = set(override_targets)
    if rule is None:
        rule = bias_rule()
    elif rule not in BIAS_RULES:
        raise ValueError(f"unknown bias rule {rule!r}; one of {BIAS_RULES}")
    if rule == "max_gap_interval":
        point_cap = bias_point_cap() if point_cap is None else point_cap
        min_positives = bias_min_positives() if min_positives is None else min_positives
        if not (np.isfinite(point_cap) and point_cap > 0) or int(min_positives) != min_positives or min_positives < 1:
            raise ValueError(f"point_cap must be above 0 and min_positives a whole number from 1, got "
                             f"{point_cap!r} and {min_positives!r}")
    bias_text = (f"no bias-audit group pair's AUC gap wider by more than {BIAS_GAP_WIDENING}" if rule == "pair" else
                 "per dimension, the largest bias-audit AUC gap between stable groups with at least "
                 f"{min_positives} test positives, candidate minus current: blocked when the whole paired 95% "
                 f"bootstrap interval ({rounds} rounds) of the widening is above {BIAS_GAP_WIDENING}, or when the "
                 f"widening itself is above {point_cap}; a dimension with fewer than two groups of at least "
                 f"{min_positives} test positives falls back to the pair rule")
    out = {"applied": True, "slice": "test (observed outcomes, no override rows)",
           "decided_on": "the candidate's test slice: the promote decision read it, so for a promoted model the test "
                         "metrics also took part in choosing it and are no longer an untouched estimate",
           "rule": "targets trained with override labels: test ROC-AUC above the current model's; other targets: "
                   f"not below it; {bias_text}", "bias_rule": rule,
           "override_targets": sorted(override_targets), "targets": {}, "reasons": []}
    if rule == "max_gap_interval":
        out.update(bias_point_cap=point_cap, bias_min_positives=min_positives)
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
        auc_c, auc_i = _auc(y, p_c), _auc(y, p_i)
        entry = {"candidate_roc_auc": _round4(auc_c), "current_roc_auc": _round4(auc_i), "n": len(y), "positives": int(y.sum()),
                 "trained_with_override_labels": target in override_targets, "bias_widened": []}
        # STEP: discrimination on held-out outcomes, unrounded
        if auc_c is None or auc_i is None:
            reasons.append(f"{target}: the test slice has one class, so the candidate cannot be judged")
        elif target in override_targets and not auc_c > auc_i:
            reasons.append(f"{target}: test ROC-AUC {auc_c:.4f} does not beat the current model's {auc_i:.4f}")
        elif target not in override_targets and auc_c < auc_i:
            reasons.append(f"{target}: test ROC-AUC {auc_c:.4f} is below the current model's {auc_i:.4f}")
        # STEP: per-group AUC of both models on the same rows (same labels, so the same stable groups), unrounded
        aucs_c, small = _group_aucs(test, y, p_c)
        aucs_i, _ = _group_aucs(test, y, p_i)
        gaps_c, gaps_i = _pair_gaps(aucs_c), _pair_gaps(aucs_i)
        entry["groups_too_small"] = small
        shared = sorted(set(gaps_c) & set(gaps_i))
        fallback: list[str] = []
        if rule == "max_gap_interval":
            # STEP: groups with too few test positives for their AUC to say much are left out, and listed
            positives = _group_positives(test, y)
            judged = {k: v for k, v in aucs_c.items() if positives.get(k, 0) >= min_positives}
            entry["too_small_to_judge"] = [f"{dim}: {name} ({pos} positives, fewer than {min_positives})"
                                           for (dim, name), pos in sorted(positives.items()) if pos < min_positives]
            entry["max_gap_by_dimension"] = widening = max_gap_widening(test, y, p_c, p_i, judged, rounds)
            entry["not_judged"] = [f"{dim}: no bootstrap round kept two groups with both classes"
                                   for dim, w in widening.items() if w["widened_by_95"] is None]
            # STEP: a dimension with fewer than two groups at the minimum has no gap this rule can compare (none, or
            # only one group, owner 2026-12-05); the pair rule checks it. A group counts only if this rule can compare
            # it: at the minimum and with MIN_GROUP_FOR_AUC negatives too (the `judged` groups above)
            from app.ml.train import MIN_GROUP_FOR_AUC

            at_min: dict[str, int] = {}
            for dim, name in positives:
                at_min[dim] = at_min.get(dim, 0) + ((dim, name) in judged)
            entry["not_judged"] += [f"{dim}: {name} has at least {min_positives} test positives but fewer than "
                                    f"{MIN_GROUP_FOR_AUC} negatives, so this rule does not count it"
                                    for (dim, name), pos in sorted(positives.items())
                                    if pos >= min_positives and (dim, name) not in judged]
            fallback = sorted(dim for dim, n in at_min.items() if n < 2)
            entry["pair_fallback"] = fallback
            with_pairs = {key[0] for key in shared}
            entry["not_judged"] += [
                f"{dim}: no group with at least {min_positives} test positives, so the pair rule judged it"
                if dim in with_pairs else
                f"{dim}: no group with at least {min_positives} test positives, and no two groups with "
                f"{MIN_GROUP_FOR_AUC} positives and {MIN_GROUP_FOR_AUC} negatives for the pair rule, so neither rule "
                "judged it" for dim in fallback if at_min[dim] == 0]
            entry["not_judged"] += [f"{dim}: only one group with at least {min_positives} test positives, so this "
                                    "rule has no gap to compare" for dim, n in sorted(at_min.items()) if n == 1]
            entry["not_judged"] += [
                f"{dim}: only one group with at least {min_positives} test positives, so the pair rule judged it"
                if dim in with_pairs else
                f"{dim}: only one group with at least {min_positives} test positives, and no two groups with "
                f"{MIN_GROUP_FOR_AUC} positives and {MIN_GROUP_FOR_AUC} negatives for the pair rule, so neither rule "
                "judged it" for dim in fallback if at_min[dim] == 1]
            for dim, w in widening.items():
                ci = w["widened_by_95"]
                over_interval = ci is not None and ci[0] > BIAS_GAP_WIDENING
                over_cap = w["widened_by"] > point_cap
                if not (over_interval or over_cap):
                    continue
                entry["bias_widened"].append({"dimension": dim, **{k: _round6(v) for k, v in w.items()},
                                              "blocked_by": [n for n, hit in (("interval", over_interval),
                                                                              ("point_cap", over_cap)) if hit]})
                interval = f"95% interval {ci[0]:.5f} to {ci[1]:.5f}" if ci is not None else "no interval"
                why = [f"{interval}, wholly above {BIAS_GAP_WIDENING}"] if over_interval else []
                if over_cap:
                    why.append(f"above the point cap {point_cap}" + ("" if over_interval else f"; {interval}"))
                reasons.append(f"{target}: {dim} largest AUC gap widens from {w['current_gap']:.4f} to "
                               f"{w['candidate_gap']:.4f} (by {w['widened_by']:.5f}, " + ", and ".join(why) + ")")
        for key in shared if rule == "pair" else [k for k in shared if k[0] in fallback]:
            widened = gaps_c[key] - gaps_i[key]
            if widened > BIAS_GAP_WIDENING:
                hit = {"dimension": key[0], "groups": list(key[1:]), "candidate_gap": round(gaps_c[key], 6),
                       "current_gap": round(gaps_i[key], 6), "widened_by": round(widened, 6)}
                why = f"more than {BIAS_GAP_WIDENING}"
                if rule != "pair":   # the pair rule's own output stays as it was
                    hit["blocked_by"] = ["pair_fallback"]
                    why += (f"; pair rule, as {'only one' if at_min[key[0]] else 'no'} {key[0]} group has at least "
                            f"{min_positives} test positives")
                entry["bias_widened"].append(hit)
                reasons.append(f"{target}: {key[0]} AUC gap {key[1]} vs {key[2]} widens from {gaps_i[key]:.4f} to "
                               f"{gaps_c[key]:.4f} (by {widened:.5f}, {why})")
        entry["max_gap_widening"] = round(max(gaps_c[k] - gaps_i[k] for k in shared), 6) if shared else None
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
            status["history"] = (status.get("history") or [])[-(HISTORY_KEPT - 1):] + [
                {"run_id": status.get("run_id"), "trigger": status.get("trigger"), "finished_at": None,
                 "outcome": "failed"}]
        return status

    def _save_status(self):
        try:
            self.model_dir.mkdir(parents=True, exist_ok=True)
            (self.model_dir / STATUS_FILE).write_text(json.dumps(self._status, indent=2))
        except OSError as e:
            logger.warning("Could not write %s (%s)", STATUS_FILE, type(e).__name__)

    def status(self) -> dict:
        return {**self._status, "running": self._lock.locked(),
                "gate_rejections": gate_rejections(self._status.get("history") or [])}

    def start(self, trigger: str = "api") -> dict | None:
        """Start a run in a background thread, or return None if one is running."""
        if not self._lock.acquire(blocking=False):
            return None
        self._status = {"state": "running", "run_id": uuid.uuid4().hex[:12], "trigger": trigger,
                        "started_at": _now(), "finished_at": None, "previous_version": self.current_version(),
                        "new_version": None, "verified": None, "swapped": False, "error": None,
                        "history": list(self._status.get("history") or [])}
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
            run = {"run_id": self._status["run_id"], "trigger": self._status.get("trigger"),
                   "finished_at": self._status["finished_at"], "outcome": _outcome(self._status)}
            if run["outcome"] == "kept_out":
                run["reasons"] = list(self._status["promotion"].get("reasons") or [])
            self._status["history"] = (self._status.get("history") or [])[-(HISTORY_KEPT - 1):] + [run]
            self._save_status()
            logger.info("Retrain %s: %s (%s -> %s)", self._status["run_id"], self._status["state"],
                        self._status["previous_version"], self._status.get("new_version"))
            self._lock.release()
