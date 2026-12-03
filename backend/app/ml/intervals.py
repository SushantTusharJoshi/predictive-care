"""FR-3.1.3: a 95% interval for each calibrated prediction, from the model's own held-out reliability table.

Method: training already records, per target, the reliability table of the calibrated score on the held-out test
slice (`targets.<target>.test.reliability` in metrics.json: ten equal-width score bins, each with its patient count n,
mean predicted rate and observed rate). For a patient scored p, the interval is the Wilson 95% score interval of an
event rate p measured on the n test patients in p's bin: how precisely a rate like this one is known from patients
the model never trained, calibrated or chose a threshold on. A bin with fewer than MIN_BIN_N test patients is widened
by neighbouring bins, one at a time, until the window has MIN_BIN_N, and the returned `bin` names the whole window. The window's
observed rate is returned beside it, and `observed_in_interval` says whether that rate falls inside the interval (a
check on the calibration of that window).

Nothing here changes the model, its calibration, its threshold or its selection: it reads the stored table only.
An uncalibrated score is not a probability, so it gets no interval.
"""
from __future__ import annotations

import math

Z95 = 1.959964
BINS = 10   # app.ml.train.reliability's default: equal-width bins over 0 to 1
MIN_BIN_N = 30   # test patients a score window needs before its interval is given
METHOD = ("Wilson 95% interval for the predicted rate, with n = the test-slice patients in the same score bin of the "
          f"model's reliability table (widened by neighbouring bins to at least {MIN_BIN_N} patients)")


def wilson(p: float, n: int, z: float = Z95) -> tuple[float, float]:
    """Wilson score interval for a proportion p observed on n cases."""
    p = min(max(float(p), 0.0), 1.0)
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def bin_label(p: float, bins: int = BINS) -> str:
    """The reliability table's label for the bin p falls in ("0.0-0.1" ... "0.9-1.0")."""
    b = min(max(int(float(p) * bins), 0), bins - 1)
    return f"{b / bins:.1f}-{(b + 1) / bins:.1f}"


def _window(b: int, counts: list[int]) -> tuple[int, int]:
    """Bins lo..hi around b, grown one bin at a time toward the fuller neighbour (lower on a tie) to MIN_BIN_N patients."""
    lo = hi = b
    while sum(counts[lo:hi + 1]) < MIN_BIN_N and (lo > 0 or hi < len(counts) - 1):
        down = counts[lo - 1] if lo > 0 else -1
        up = counts[hi + 1] if hi < len(counts) - 1 else -1
        if lo > 0 and (down >= up or hi == len(counts) - 1):
            lo -= 1
        else:
            hi += 1
    return lo, hi


def prediction_interval(p: float, reliability: list[dict] | None, calibrated: bool = True) -> dict:
    """The interval block for one prediction, or a reason when there is none."""
    if not calibrated:
        return {"available": False, "reason": "uncalibrated score: it ranks patients and is not a probability"}
    rows = {r.get("bin"): r for r in (reliability or [])}
    if not rows:
        return {"available": False, "reason": "this model's metrics have no reliability table"}
    labels = [bin_label((b + 0.5) / BINS) for b in range(BINS)]
    counts = [int((rows.get(lb) or {}).get("n") or 0) for lb in labels]
    events = [float((rows.get(lb) or {}).get("observed_rate") or 0) * c for lb, c in zip(labels, counts, strict=True)]
    lo_b, hi_b = _window(labels.index(bin_label(p)), counts)
    n = sum(counts[lo_b:hi_b + 1])
    if n < MIN_BIN_N:
        return {"available": False, "reason": f"fewer than {MIN_BIN_N} test-slice patients in the reliability table"}
    lo, hi = wilson(p, n)
    observed = round(sum(events[lo_b:hi_b + 1]) / n, 4)
    return {
        "available": True, "level": 0.95, "low": round(lo, 4), "high": round(hi, 4),
        "bin": f"{lo_b / BINS:.1f}-{(hi_b + 1) / BINS:.1f}", "bin_n": n, "bin_observed_rate": observed,
        "observed_in_interval": bool(lo <= observed <= hi),
        "method": METHOD,
    }
