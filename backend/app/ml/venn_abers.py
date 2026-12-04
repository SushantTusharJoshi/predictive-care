"""FR-3.1.3 and FR-3.3.1: a calibrated range (p0, p1) per prediction, by inductive Venn-Abers.

Method (Vovk and Petej, "Venn-Abers predictors", UAI 2014, https://arxiv.org/abs/1211.0025; inductive form in Vovk,
Petej and Fedorova, NeurIPS 2015, https://arxiv.org/abs/1511.00213): keep the uncalibrated scores and outcomes of the
calibration slice. For a new score s, fit isotonic regression twice on those points plus (s, 0) and plus (s, 1); p0
and p1 are the two fits read at s. Under exchangeability of the calibration slice and the new patient, one of the two
is a perfectly calibrated probability (the one for the outcome that happens), so the gap p1 - p0 shows how much the
calibration itself is uncertain at that score. It is a calibrated range, not a confidence interval: it says nothing
about errors the calibration slice cannot see, such as drift.

Nothing here changes the model, its calibration, its threshold or its selection: training stores the calibration
slice's raw scores and outcomes on the model (`RiskModel.venn_abers`), and serving only reads them. A model trained
before this has none, and the block says so.
"""
from __future__ import annotations

import numpy as np
from sklearn.isotonic import IsotonicRegression

METHOD = ("inductive Venn-Abers on the calibration slice: isotonic regression on its scores and outcomes plus this "
          "score with outcome 0 (p0) and with outcome 1 (p1)")
NOT_STORED = "this model was trained before calibrated ranges were stored; the next retrain adds them"


def fit(raw_scores, labels) -> dict:
    """What a model keeps: the calibration slice's uncalibrated scores and outcomes (float and 0/1 arrays)."""
    s = np.asarray(raw_scores, dtype=float)
    y = np.asarray(labels, dtype=int)
    if s.shape != y.shape or s.ndim != 1 or not len(s):
        raise ValueError("raw_scores and labels must be equal-length 1-d arrays")
    return {"scores": s.round(6), "labels": y.astype(np.int8)}


def p0_p1(store: dict, score: float) -> tuple[float, float]:
    """The Venn-Abers pair for one uncalibrated score; p0 <= p1. The score is rounded as the stored ones are, so
    a score equal to a calibration score ties with it."""
    score = round(float(score), 6)
    x = np.append(store["scores"], score)
    out = []
    for label in (0, 1):
        y = np.append(store["labels"], label).astype(float)
        iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip").fit(x, y)
        out.append(float(iso.predict([score])[0]))
    return out[0], out[1]


def calibrated_range(store: dict | None, raw_score: float, calibrated: bool = True) -> dict:
    """The calibrated-range block for one prediction; p0 and p1 are None with a reason when there is none."""
    if not calibrated:
        return {"available": False, "p0": None, "p1": None,
                "reason": "uncalibrated score: it ranks patients and is not a probability"}
    if not store or not len(store.get("scores", ())):
        return {"available": False, "p0": None, "p1": None, "reason": NOT_STORED}
    p0, p1 = p0_p1(store, raw_score)
    return {"available": True, "p0": round(p0, 4), "p1": round(p1, 4), "width": round(p1 - p0, 4),
            "n_calibration": int(len(store["scores"])), "method": METHOD}


MAX_WIDTH_SAMPLE = 1000   # test patients the reported mean width reads (two isotonic fits each)


def mean_width(store: dict, raw_scores, max_n: int = MAX_WIDTH_SAMPLE) -> float | None:
    """Average p1 - p0 over a set of uncalibrated scores (training reports it on the test slice). Above max_n
    scores it reads max_n of them evenly spaced in their given order, so a large retrain stays quick."""
    s = np.asarray(raw_scores, dtype=float)
    if len(s) > max_n:
        s = s[np.linspace(0, len(s) - 1, max_n).round().astype(int)]
    widths = [np.subtract(*p0_p1(store, x)[::-1]) for x in s]
    return round(float(np.mean(widths)), 4) if widths else None
