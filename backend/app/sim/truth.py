"""Ground truth of the simulated clinic: each patient's hidden risk and the outcome draw.

Why it is independent of the deployed model: nothing here reads a model, a score, a threshold or metrics.json
(tests/test_clinic_sim.py checks that app.sim imports nothing from app.ml or app.main). The hidden risk is the
documented planted rule the original data was built with (app.data.rearrange_outcomes.planted_risk: age, chronic
diagnoses, smoking, SDOH count, BMI extremes, poor and erratic adherence), evaluated on the patient's own data as of
each simulated day, plus SDOH_WEIGHT for each new social risk factor the simulation gave the patient
(app.sim.models.SdohEvent). The model never sees those new factors directly (patients.n_sdoh_risks is not updated),
only their effect on adherence, so they are a real, documented source of error the AUC check can pick up. The
model was fitted to labels drawn from the same rule, so it is an estimate of this truth; the live AUC measures how
well that estimate ranks outcomes it never saw, drawn fresh with their own noise.

How outcomes relate to the risk, as in the original data: rearrange_outcomes makes an encounter acute when
STRENGTH x risk + Gumbel noise is among the top K keys, the same number of acute rows as before. For a large table
that is a threshold on the key, so an encounter of a patient with risk r is acute with probability

    q(r) = P(STRENGTH x r + G > tau) = 1 - exp(-exp(STRENGTH x r - tau)),   G ~ standard Gumbel

with tau set so the visit-weighted mean of q equals the acute share of the original encounters. Among acute rows
the more serious type went to the higher keys of a second, independent Gumbel draw; here an acute visit is an ER
visit with probability q2(r) = 1 - exp(-exp(STRENGTH x r - tau_er)), tau_er set so the ER share among acute
visits matches the original data. The rest are urgent care (the original fallback data has no inpatient rows).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from app.data.rearrange_outcomes import SDOH_WEIGHT, STRENGTH, planted_risk

_MAX_EXPONENT = 50.0


def hidden_risk(features: pd.DataFrame, new_sdoh: np.ndarray) -> np.ndarray:
    """Planted risk (logit scale) per row of `features` (rearrange_outcomes.RISK_INPUTS, rates in percent), plus
    SDOH_WEIGHT per new social risk factor."""
    return planted_risk(features).to_numpy(dtype=float) + SDOH_WEIGHT * np.asarray(new_sdoh, dtype=float)


def threshold_probability(risk, tau: float, strength: float = STRENGTH) -> np.ndarray:
    """P(strength x risk + Gumbel noise > tau)."""
    z = np.clip(strength * np.asarray(risk, dtype=float) - tau, -_MAX_EXPONENT, _MAX_EXPONENT)
    return -np.expm1(-np.exp(z))


def solve_tau(risk, weights, share: float, strength: float = STRENGTH) -> float:
    """tau such that the weighted mean of threshold_probability(risk, tau) equals `share` (bisection)."""
    risk, w = np.asarray(risk, dtype=float), np.asarray(weights, dtype=float)
    if not len(risk) or w.sum() <= 0 or not 0 < share < 1:
        raise ValueError("need risks, positive weights and a share strictly between 0 and 1")
    lo, hi = float(strength * risk.min() - 60), float(strength * risk.max() + 60)
    for _ in range(200):   # the weighted mean falls as tau rises
        mid = (lo + hi) / 2
        if np.average(threshold_probability(risk, mid, strength), weights=w) > share:
            lo = mid
        else:
            hi = mid
    return round((lo + hi) / 2, 6)
