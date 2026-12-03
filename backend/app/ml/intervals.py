"""FR-3.1.3: for each calibrated prediction, how often held-out patients with similar scores had the outcome.

Method: training records, per target, the reliability table of the calibrated score on the held-out test slice
(`targets.<target>.test.reliability` in metrics.json: ten equal-width score bins cut as app.ml.train.reliability cuts
them, each with its patient count n and observed outcome rate). For a patient scored p, the block reports the
observed rate k/n of the bin p falls in and its Wilson 95% interval: "patients with similar scores: 31% had the
outcome (95%: 24-39%, n=180)". It is an interval for that group's outcome rate, not for this patient's own risk.
A bin with fewer than MIN_BIN_N patients is joined with its two adjacent bins only; if that is still too few, the
block says "too few similar patients" instead of pooling scores further away.

Nothing here changes the model, its calibration, its threshold or its selection: it reads the stored table only.
An uncalibrated score is not a probability, so it gets no block.
"""
from __future__ import annotations

import math

import numpy as np

Z95 = 1.959964
BINS = 10   # app.ml.train.reliability's default
EDGES = np.linspace(0, 1, BINS + 1)   # the same edges, so p = 0.3 or 0.7 lands in the same bin as in training
MIN_BIN_N = 30   # held-out patients a score window needs before its rate is shown
METHOD = ("observed outcome rate among held-out test patients in the same score bin of the model's reliability "
          f"table, with its Wilson 95% interval (adjacent bins joined when the bin has fewer than {MIN_BIN_N})")


def wilson(k: float, n: int, z: float = Z95) -> tuple[float, float]:
    """Wilson score interval for k events out of n."""
    p = min(max(float(k) / n, 0.0), 1.0)
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def bin_index(p: float) -> int:
    """The bin app.ml.train.reliability puts p in (np.digitize on the inner edges)."""
    return int(np.clip(np.digitize([float(p)], EDGES[1:-1]), 0, BINS - 1)[0])


def bin_label(b: int) -> str:
    return f"{EDGES[b]:.1f}-{EDGES[b + 1]:.1f}"


def prediction_interval(p: float, reliability: list[dict] | None, calibrated: bool = True) -> dict:
    """The similar-patients block for one prediction, or a reason when there is none."""
    if not calibrated:
        return {"available": False, "reason": "uncalibrated score: it ranks patients and is not a probability"}
    rows = {r.get("bin"): r for r in (reliability or [])}
    if not rows:
        return {"available": False, "reason": "this model's metrics have no reliability table"}
    counts = [int((rows.get(bin_label(b)) or {}).get("n") or 0) for b in range(BINS)]
    events = [round(float((rows.get(bin_label(b)) or {}).get("observed_rate") or 0) * c) for b, c in enumerate(counts)]
    b = bin_index(p)
    lo_b = hi_b = b
    if counts[b] < MIN_BIN_N:   # join the adjacent bins, never further ones
        lo_b, hi_b = max(b - 1, 0), min(b + 1, BINS - 1)
    n = sum(counts[lo_b:hi_b + 1])
    if n < MIN_BIN_N:
        return {"available": False, "reason": f"too few similar patients (fewer than {MIN_BIN_N} held-out patients "
                                              f"scored {EDGES[lo_b]:.1f} to {EDGES[hi_b + 1]:.1f})"}
    k = sum(events[lo_b:hi_b + 1])
    lo, hi = wilson(k, n)
    return {
        "available": True, "level": 0.95, "observed_rate": round(k / n, 4), "low": round(lo, 4), "high": round(hi, 4),
        "n": n, "bin": f"{EDGES[lo_b]:.1f}-{EDGES[hi_b + 1]:.1f}", "method": METHOD,
    }
