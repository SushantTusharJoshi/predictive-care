"""Production drift: PSI of the live population against the training baseline.

At training time `build_baseline` stores, in metrics.json, decile bin edges and bin
shares for every model feature and for each target's predicted score. Both come from
one reference frame: the population /ops/drift will score, built the way it builds
it. For a Postgres retrain that is `load_live` itself (every patient, features
anchored on the day after the data's latest encounter), and the scores are the new
model's predict_proba on that frame, exactly as the live check computes them. So a
retrain followed by /ops/drift on unchanged data compares a population with itself.
Taking scores from one time slice (say the newest patients) or features at another
anchor would read as drift on day one. `drift_report` bins the live population with
the same edges and computes the population stability index per item:

    PSI = sum over bins of (live share - baseline share) * ln(live share / baseline share)

Status bands: ok below 0.1, watch from 0.1 to 0.25, drift above 0.25.

Next to PSI, every numeric item (a feature whose baseline has 3 or more distinct bin edges, so not a 0/1 column,
and every predicted score) gets a two-sample Kolmogorov-Smirnov test (NFR-4.1.4). The baseline keeps decile
histograms, not raw values, so the statistic is read at the baseline's own bin edges, where both cumulative shares
are exact: D = max over the edges of |F_baseline(e) - F_live(e)|. That is the exact two-sample statistic restricted
to those points, so it can only be smaller than the full one, and its p-value (the asymptotic Kolmogorov
distribution with the effective size n*m/(n+m)) can only be larger: the test errs toward not flagging. An item is
flagged when p < 0.01 and D >= 0.1 (with tens of thousands of rows a tiny shift is already significant, so the size
floor keeps the flag to shifts that matter). A KS flag opens the drift issue for a person to look at; it does not
change `status`, which stays the PSI answer, and it never starts a retrain.

`auc_check` compares live discrimination with the model's own test ROC-AUC (metrics.json) once outcomes the model
never saw exist: features from before the model's data end (`as_of`), outcomes in the label window after it. Until
the window has closed in the data and there are at least 200 labelled patients with 50 positives and 50 negatives,
a target reports `not_enough_labels` with its counts, never a number. A drop is flagged only when it is more than
0.03 and a bootstrap 95% interval of live minus test AUC (200 resamples of the labelled patients, seeded) lies
entirely below 0. Like KS, an AUC drop opens the issue and never starts a retrain.

`cbpe_check` adds a label-free performance estimate per target (NFR-4.1.4, see CBPE below): estimated F1 at the
live threshold and estimated ROC-AUC from the live calibrated scores, flagged as `possible_quality_drop` when either
is more than 0.03 below the model's test value, or below the estimate training stored on the test slice
(`cbpe_reference`) when the loaded model has one, so the method's own bias cancels. It needs no outcomes, so it speaks before the AUC check can; it
does not open the issue or start a retrain, and the AUC check on real outcomes stays the final word.

`storage_report` adds an estimate of the database volume in use: pg_database_size plus
the WAL directory (pg_ls_waldir), against DB_VOLUME_LIMIT_MB. It leaves out the other
files Postgres keeps on the volume, so the host's volume page stays the authoritative number.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

import numpy as np
import pandas as pd

BINS = 10
KS_ALPHA, KS_MIN_STATISTIC = 0.01, 0.1
AUC_DROP = 0.03
MIN_LABELLED, MIN_CLASS = 200, 50
AUC_BOOTSTRAP, AUC_BOOTSTRAP_SEED = 200, 20261201
LABEL_WINDOW_DAYS = {"er_visit_30d": 30, "care_need_30d": 30, "care_need_90d": 90}
EPS = 1e-4  # floor for an empty bin, so ln() stays finite
WATCH, DRIFT = 0.1, 0.25
STATUS_ORDER = ("ok", "watch", "drift")
STORAGE_WATCH, STORAGE_ALERT = 80.0, 90.0  # percent of the volume limit
MB = 1024 * 1024

logger = logging.getLogger(__name__)


def psi_status(value: float) -> str:
    if value > DRIFT:
        return "drift"
    return "watch" if value >= WATCH else "ok"


def bin_edges(values, bins: int = BINS) -> list[float]:
    """Interior decile edges. Repeated edges collapse (a 0/1 column gets edges [0, 1]);
    the last bin, above the top edge, catches live values beyond the training range."""
    v = np.asarray(values, dtype=float)
    v = v[~np.isnan(v)]
    if not len(v):
        return []
    qs = np.quantile(v, np.linspace(0, 1, bins + 1)[1:-1], method="nearest")  # edges are observed values
    return [round(float(e), 6) for e in np.unique(qs)]


def bin_shares(values, edges: list[float]) -> list[float]:
    """Share of values in each right-closed bin (-inf, e1], (e1, e2], ..., (ek, inf)."""
    v = np.asarray(values, dtype=float)
    v = v[~np.isnan(v)]
    counts = np.bincount(np.searchsorted(np.asarray(edges, dtype=float), v, side="left"),
                         minlength=len(edges) + 1)
    total = counts.sum()
    return [round(float(c / total), 6) if total else 0.0 for c in counts]


def psi(expected, actual) -> float:
    """PSI between two share vectors over the same bins."""
    e = np.clip(np.asarray(expected, dtype=float), EPS, None)
    a = np.clip(np.asarray(actual, dtype=float), EPS, None)
    e, a = e / e.sum(), a / a.sum()
    return round(float(np.sum((a - e) * np.log(a / e))), 4)


def _histogram(values) -> dict:
    edges = bin_edges(values)
    return {"edges": edges, "shares": bin_shares(values, edges), "n": int(np.isfinite(np.asarray(values, float)).sum())}


def score_population(models: dict, X: pd.DataFrame) -> dict[str, np.ndarray]:
    """Each target's predicted score for every row, the way /ops/drift scores the live frame."""
    return {t: m.predict_proba(X)[:, 1] for t, m in models.items()} if len(X) else {}


def build_baseline(features: pd.DataFrame, scores: dict[str, np.ndarray],
                   reference: str = "whole training population") -> dict:
    """Histograms written into metrics.json at training time. `features` and `scores`
    must describe the same rows: the population the live check will compare against."""
    return {
        "bins": BINS,
        "reference": {"features": reference, "scores": reference, "n": len(features)},
        "thresholds": {"watch": WATCH, "drift": DRIFT},
        "features": {c: _histogram(features[c]) for c in features.columns},
        "scores": {t: _histogram(s) for t, s in scores.items()},
    }


def ks_binned(baseline: dict, live) -> dict | None:
    """Two-sample KS statistic at the baseline's bin edges and its asymptotic p-value; None for a 0/1 column."""
    from scipy.special import kolmogorov

    edges = baseline.get("edges") or []
    if len(edges) < 3:
        return None
    live = np.asarray(live, dtype=float)
    n, m = int(baseline.get("n") or 0), int(np.isfinite(live).sum())
    if not n or not m:
        return None
    base_cdf = np.cumsum(np.asarray(baseline["shares"], dtype=float))[:-1]
    live_cdf = np.cumsum(np.asarray(bin_shares(live, edges), dtype=float))[:-1]
    d = float(np.max(np.abs(base_cdf - live_cdf)))
    p = float(kolmogorov(np.sqrt(n * m / (n + m)) * d)) if d > 0 else 1.0
    return {"statistic": round(d, 4), "p_value": round(min(max(p, 0.0), 1.0), 6),
            "status": "drift" if p < KS_ALPHA and d >= KS_MIN_STATISTIC else "ok"}


def compare(baseline: dict, live, numeric: bool = True) -> dict:
    live = np.asarray(live, dtype=float)
    value = psi(baseline["shares"], bin_shares(live, baseline["edges"]))
    out = {"psi": value, "status": psi_status(value), "n_live": int(np.isfinite(live).sum()),
           "n_baseline": baseline.get("n")}
    ks = ks_binned(baseline, live) if numeric else None
    if ks:
        out["ks"] = ks
    return out


def drift_report(baseline: dict, live_features: pd.DataFrame, live_scores: dict[str, np.ndarray]) -> dict:
    """Per-item PSI and KS; `status` is the worst PSI band across features and scores, `ks.flagged` the KS flags."""
    features = {c: compare(h, live_features[c]) for c, h in baseline.get("features", {}).items()
                if c in live_features.columns}
    scores = {t: compare(h, live_scores[t]) for t, h in baseline.get("scores", {}).items() if t in live_scores}
    items = list(features.values()) + list(scores.values())
    named = {**features, **{f"score:{t}": s for t, s in scores.items()}}
    psi_worst = max((i["status"] for i in items), key=STATUS_ORDER.index, default="ok")
    ks_flagged = sorted(n for n, i in named.items() if i.get("ks", {}).get("status") == "drift")
    worst = sorted(((n, i["psi"]) for n, i in named.items()), key=lambda x: -x[1])[:5]
    # status stays the PSI answer (what starts a retrain); KS flags are listed for the issue only
    return {"status": psi_worst, "features": features, "scores": scores,
            "top": [{"item": n, "psi": p} for n, p in worst],
            "ks": {"flagged": ks_flagged, "alpha": KS_ALPHA, "min_statistic": KS_MIN_STATISTIC,
                   "method": "two-sample KS read at the baseline decile edges (a lower bound on the full "
                             "statistic); numeric items only"}}


# ── NFR-4.1.4: label-free performance estimate (CBPE) ─────────────────────────────────────────────────────────────
# Confidence-based performance estimation (Kivimaki, Bialek, Kuberski and Nurminen, "Performance Estimation in Binary
# Classification Using Calibrated Confidence", https://arxiv.org/abs/2505.05295; NannyML's description of the method
# and its assumptions, https://nannyml.readthedocs.io/en/stable/how_it_works/performance_estimation.html). If the
# live scores are calibrated, a patient scored p is a positive with probability p, so the expected confusion matrix
# at the live threshold t is: TP = sum of p over scores >= t, FP = sum of (1 - p) over them, FN = sum of p below t.
# Estimated F1 = 2 TP / (2 TP + FP + FN). Estimated ROC-AUC is the expected share of (positive, negative) pairs the
# scores order correctly, each pair weighted p_i (1 - p_j), ties counted half, a patient never paired with itself.
# Limits, stated: it cannot see concept drift (the link between features and outcome changing, for example a new
# treatment), it depends on the scores staying calibrated, and it is unreliable for inputs outside the training
# range. So it only flags a possible quality drop; the AUC check on real outcomes stays the final word.
CBPE_DROP = 0.03
CBPE_METHOD = ("confidence-based performance estimation: expected confusion matrix at the live threshold and expected "
               "ROC-AUC from the live calibrated scores, no outcomes needed")
CBPE_LIMITS = ("blind to concept drift (the feature-outcome link changing); valid only while the scores stay "
               "calibrated; unreliable for inputs outside the training range. The AUC check on real outcomes is the "
               "final word")


def expected_f1(p, threshold: float) -> float | None:
    p = np.asarray(p, dtype=float)
    on = p >= threshold
    tp, fp, fn = p[on].sum(), (1 - p[on]).sum(), p[~on].sum()
    denom = 2 * tp + fp + fn
    return round(float(2 * tp / denom), 4) if denom > 0 else None


def expected_auc(p) -> float | None:
    p = np.asarray(p, dtype=float)
    uniq, inv = np.unique(p, return_inverse=True)   # ascending score groups
    pos = np.bincount(inv, weights=p, minlength=len(uniq))           # expected positives per group
    neg = np.bincount(inv, weights=1 - p, minlength=len(uniq))       # expected negatives per group
    self_pairs = np.bincount(inv, weights=p * (1 - p), minlength=len(uniq))
    neg_below = np.concatenate([[0.0], np.cumsum(neg)[:-1]])
    correct = float((pos * neg_below).sum() + 0.5 * (pos * neg - self_pairs).sum())
    pairs = float(pos.sum() * neg.sum() - self_pairs.sum())
    return round(correct / pairs, 4) if pairs > 0 else None


def cbpe_reference(p, threshold: float, y) -> dict:
    """What training stores for CBPE (`cbpe_reference` in the test metrics): the estimate on the test slice's own
    calibrated scores, the realized values and the estimate's bias (estimated minus realized). A later live estimate
    can be compared with the stored estimate instead of the realized value, so its own bias cancels: cbpe_check
    does that when the loaded model has one."""
    from sklearn.metrics import f1_score, roc_auc_score

    p, y = np.asarray(p, dtype=float), np.asarray(y, dtype=int)
    est = {"f1": expected_f1(p, threshold), "auc": expected_auc(p)}
    real = {"f1": round(float(f1_score(y, (p >= threshold).astype(int), zero_division=0)), 4),
            "auc": round(float(roc_auc_score(y, p)), 4) if len(set(y.tolist())) == 2 else None}
    return {"estimated_f1": est["f1"], "estimated_auc": est["auc"], "test_f1": real["f1"], "test_auc": real["auc"],
            "bias": {k: (round(est[k] - real[k], 4) if est[k] is not None and real[k] is not None else None)
                     for k in est},
            "threshold": round(float(threshold), 4), "n": int(len(p)), "method": CBPE_METHOD}


def cbpe_check(scores: dict, thresholds: dict, test_values: dict) -> dict:
    """Per target: estimated F1 at the live threshold and estimated ROC-AUC from the live calibrated scores, the
    test values they are compared with, and `possible_quality_drop` when either estimate is more than CBPE_DROP
    below its test value. test_values: per target {"f1", "auc", "calibrated", "calibrated_metrics_valid"} from
    metrics.json, plus "reference": the model's stored `cbpe_reference` (cbpe_reference above) when it has one.

    With a reference, each estimate is compared with the reference's estimate for that metric instead of the test
    value, so the method's own bias on this model cancels. A metric uses the stored estimate only when the
    reference's realized test value equals the model's test value given here (the reference describes this model's
    test slice), and F1 only when the reference was taken at the live threshold. A metric the reference cannot serve
    uses the test value, and `compared_with` names which was used.
    Without a reference (a model trained before it was stored) the output is what it was before."""
    out = {}
    for target, p in scores.items():
        test = test_values.get(target) or {}
        if not test.get("calibrated"):
            out[target] = {"status": "unknown", "reason": "uncalibrated score: CBPE needs calibrated probabilities"}
            continue
        if test.get("calibrated_metrics_valid") is False:
            out[target] = {"status": "unknown", "reason": "calibration did not lower test ECE, so the scores are not "
                                                          "trusted as probabilities"}
            continue
        if not len(p):
            out[target] = {"status": "unknown", "reason": "no live scores"}
            continue
        est = {"f1": expected_f1(p, thresholds[target]), "auc": expected_auc(p)}
        if est["f1"] is None and est["auc"] is None:
            out[target] = {"status": "unknown", "reason": "the live scores give no estimate (one class expected)"}
            continue
        base = {k: test.get(k) for k in est}
        ref = test.get("reference") if isinstance(test.get("reference"), dict) and test.get("reference") else None
        used = {}
        if ref:
            same_threshold = (ref.get("threshold") is not None
                              and round(float(ref["threshold"]), 4) == round(float(thresholds[target]), 4))
            for k in est:
                stored = ref.get(f"estimated_{k}")
                same_slice = ref.get(f"test_{k}") is not None and ref.get(f"test_{k}") == test.get(k)
                usable = stored is not None and same_slice and (k != "f1" or same_threshold)
                used[k] = "stored_estimate" if usable else "test_value"
                if usable:
                    base[k] = stored
        drops = {k: round(float(base[k]) - v, 4) for k, v in est.items()
                 if v is not None and base[k] is not None}
        flagged = sorted(k for k, d in drops.items() if d > CBPE_DROP)
        out[target] = {"status": "possible_quality_drop" if flagged else "ok",
                       "estimated_f1": est["f1"], "test_f1": test.get("f1"),
                       "estimated_auc": est["auc"], "test_auc": test.get("auc"),
                       "drop": drops, "flagged_metrics": flagged, "threshold": round(float(thresholds[target]), 4),
                       "n_live": int(len(p))}
        if ref:
            out[target].update(compared_with=used, reference_f1=ref.get("estimated_f1"),
                               reference_auc=ref.get("estimated_auc"), reference_threshold=ref.get("threshold"))
    return out


def label_window_closed(target: str, model_as_of: date, data_latest: date | None) -> bool:
    """The outcome window after the model's data end is fully inside the data."""
    return data_latest is not None and data_latest >= model_as_of + timedelta(days=LABEL_WINDOW_DAYS[target])


def auc_check(test_auc: dict, labels: dict, scores: dict, closed: dict) -> dict:
    """Live ROC-AUC against the model's test ROC-AUC per target; `not_enough_labels` (with counts) otherwise.

    labels / scores: per target, the observed outcome and the model's score for each labelled patient.
    closed: per target, whether its label window has closed in the data.
    """
    from sklearn.metrics import roc_auc_score

    out = {}
    for target, base in test_auc.items():
        y = np.asarray(labels.get(target, []), dtype=int) if closed.get(target) else np.asarray([], dtype=int)
        n, pos = int(len(y)), int(y.sum())
        counts = {"n_labelled": n, "n_positive": pos, "n_negative": n - pos,
                  "required": {"labelled": MIN_LABELLED, "positive": MIN_CLASS, "negative": MIN_CLASS}}
        if not closed.get(target):
            out[target] = {"status": "not_enough_labels", **counts,
                           "reason": "the outcome window after the model's data end has not closed yet"}
        elif base is None or n < MIN_LABELLED or pos < MIN_CLASS or n - pos < MIN_CLASS:
            out[target] = {"status": "not_enough_labels", **counts,
                           "reason": "too few labelled outcomes" if base is not None else "no test ROC-AUC"}
        else:
            p = np.asarray(scores[target], dtype=float)
            live = float(roc_auc_score(y, p))
            drop = round(float(base) - live, 4)
            lo, hi = auc_difference_interval(y, p, float(base))
            flagged = drop > AUC_DROP and hi < 0
            out[target] = {"status": "drop" if flagged else "ok", "live_auc": round(live, 4),
                           "test_auc": round(float(base), 4), "drop": drop,
                           "live_minus_test_95ci": [lo, hi], **counts}
    return out


def auc_difference_interval(y, p, test_auc: float, n_boot: int = AUC_BOOTSTRAP,
                            seed: int = AUC_BOOTSTRAP_SEED) -> tuple[float, float]:
    """Bootstrap 95% interval of live AUC minus the test AUC: labelled patients resampled with replacement
    (seeded, so a rerun gives the same interval); a resample with one class only is skipped."""
    from sklearn.metrics import roc_auc_score

    rng = np.random.default_rng(seed)
    y, p = np.asarray(y, dtype=int), np.asarray(p, dtype=float)
    diffs = []
    for _ in range(n_boot):
        idx = rng.integers(0, len(y), len(y))
        if y[idx].min() == y[idx].max():
            continue
        diffs.append(roc_auc_score(y[idx], p[idx]) - test_auc)
    if not diffs:
        return (float("nan"), float("nan"))
    return (round(float(np.percentile(diffs, 2.5)), 4), round(float(np.percentile(diffs, 97.5)), 4))


def _with_candidates(candidates: bool | None) -> bool:
    """Whether a population load adds the 16 candidate inputs: `candidates`, or when None the served bundle's switch
    (database_pg.serve_candidate_inputs: on only when a served model reads one of them)."""
    from app.data.database_pg import candidate_inputs_served

    return candidate_inputs_served() if candidates is None else bool(candidates)


def load_labelled(model_as_of: date, engine=None, candidates: bool | None = None) -> tuple[pd.DataFrame, date | None]:
    """Patients with features from before the model's data end and outcomes in the windows after it, and the
    data's latest encounter date (which decides whether each window has closed). With candidates (see
    _with_candidates) the 16 candidate inputs as well, from rows before the same date."""
    from sqlalchemy import text

    from app.data.database_pg import get_sync_engine
    from app.ml.train import FEATURE_COLS, load_postgres, with_candidate_inputs

    engine = engine or get_sync_engine()
    with engine.connect() as conn:
        latest = conn.execute(text("SELECT MAX(encounter_date) FROM encounters")).scalar()
    if latest is None or latest < model_as_of + timedelta(days=min(LABEL_WINDOW_DAYS.values())):
        return pd.DataFrame(), latest
    # load_postgres puts the index date at as_of - 90 days, so this index date is the model's data end
    df, info = load_postgres(engine, as_of=model_as_of + timedelta(days=90))
    df[FEATURE_COLS] = df[FEATURE_COLS].astype(float).fillna(0)
    if _with_candidates(candidates):   # every servable input (train.SERVING_INPUT_COLS), before the same date
        df = with_candidate_inputs(df, info["index_date"], engine)
    return df, latest


def load_live(engine=None, limit: int | None = None, candidates: bool | None = None) -> pd.DataFrame:
    """The live population with the training feature definitions, as serving sees it.

    Serving anchors features on the day after the data's latest encounter (database_pg),
    not on today, so a database whose events stopped in the past does not read as
    all-zero adherence. load_postgres puts the index date at as_of - 90 days, so
    as_of = anchor + 90 days gives features from everything before the anchor. Its
    label columns look into the future and are ignored here. With candidates (see
    _with_candidates) the 16 candidate inputs as well, from rows before the anchor.
    """
    from sqlalchemy import text

    from app.data.database_pg import _DATA_AS_OF_SQL, get_sync_engine
    from app.ml.train import FEATURE_COLS, load_postgres, with_candidate_inputs

    engine = engine or get_sync_engine()
    with engine.connect() as conn:
        latest = conn.execute(text(_DATA_AS_OF_SQL)).scalar()
    anchor = (latest + timedelta(days=1)) if latest else date.today()
    df, _ = load_postgres(engine, as_of=anchor + timedelta(days=90), limit=limit)
    df[FEATURE_COLS] = df[FEATURE_COLS].astype(float).fillna(0)
    if _with_candidates(candidates):   # every servable input (train.SERVING_INPUT_COLS), before the anchor
        df = with_candidate_inputs(df, anchor, engine)
    return df


def storage_status(percent: float) -> str:
    if percent >= STORAGE_ALERT:
        return "alert"
    return "watch" if percent >= STORAGE_WATCH else "ok"


def storage_report(limit_mb: int, engine=None) -> dict:
    """Database size and WAL size against the volume limit. Raises when the size query fails;
    a WAL listing the role may not run (pg_ls_waldir needs superuser or pg_monitor) gives wal_mb null."""
    from sqlalchemy import text

    if engine is None:
        from app.data.database_pg import get_sync_engine
        engine = get_sync_engine()
    with engine.connect() as conn:
        database_mb = round(conn.execute(text("SELECT pg_database_size(current_database())")).scalar() / MB, 1)
    wal_mb, wal_reason = None, None
    try:
        with engine.connect() as conn:  # own connection: a refused call aborts its transaction
            wal_bytes = conn.execute(text("SELECT coalesce(sum(size), 0) FROM pg_ls_waldir()")).scalar()
        wal_mb = round(int(wal_bytes or 0) / MB, 1)   # sum() of bigint comes back as numeric (Decimal)
    except Exception as e:
        logger.warning("WAL size unavailable: %s", e)
        wal_reason = f"pg_ls_waldir() failed ({type(e).__name__}); the estimate excludes WAL"
    used = round(database_mb + (wal_mb or 0), 1)
    percent = round(100 * used / limit_mb, 1) if limit_mb > 0 else None
    out = {"database_mb": database_mb, "wal_mb": wal_mb, "estimated_used_mb": used,
           "estimate_note": "database + WAL only; excludes other Postgres files. "
                            "The host's volume page is the authoritative number.",
           "limit_mb": limit_mb, "percent": percent,
           "status": storage_status(percent) if percent is not None else "unknown",
           "bands": {"ok": "< 80%", "watch": "80% to 90%", "alert": ">= 90%"}}
    if wal_reason:
        out["wal_reason"] = wal_reason
    return out


def storage_section(limit_mb: int, engine=None) -> dict:
    """`storage` for the drift report, or `storage: null` with `storage_reason` when the query fails."""
    try:
        return {"storage": storage_report(limit_mb, engine)}
    except Exception as e:
        logger.warning("Storage check failed: %s", e)
        return {"storage": None, "storage_reason": f"storage query failed ({type(e).__name__})"}
