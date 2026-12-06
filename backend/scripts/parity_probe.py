"""Settings-off parity: training output, /predict and risk card, follow-up scores, batch scores, list risk.

Run from a backend/ folder (main or the branch) with PYTHONPATH=. ; prints one JSON object of sha256 digests and
writes the full outputs to the folder given as argv[1] for a diff.
"""
import asyncio
import hashlib
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import app.main as m
from app.ml import artifacts, batch_score
from app.ml import train as tr


def sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def main(out_dir: str):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    df, info = tr.load_memory(n=800, seed=11)
    model_dir = Path(tempfile.mkdtemp())
    metrics = tr.run(df, info, model_dir, version="parity-v1")
    metrics.pop("created_at")
    bundle, stored, manifest = artifacts.load_bundle(model_dir)
    pkl = (model_dir / manifest["file"]).read_bytes()
    m.apply_bundle(bundle, stored, manifest)
    rows = [{c: float(df.iloc[i][c]) for c in tr.FEATURE_COLS} for i in range(5)]
    predict = [m._predict_with_shap(r) for r in rows]
    follow_up = [m._predict(r) for r in rows]

    class Store:
        def start_run(self, trigger, version): return "r1"
        def store_scores(self, run_id, version, at, scores, calibrated):
            self.scores, self.calibrated = scores, calibrated
            return sum(len(s) for s in scores.values())
        def fail_run(self, *a): raise AssertionError(a)
        def get_run(self, run_id): return {"run_id": run_id}

    store = Store()
    from app.data import models_scores
    with patch.object(models_scores, "start_run", store.start_run), \
            patch.object(models_scores, "store_scores", store.store_scores), \
            patch.object(models_scores, "fail_run", store.fail_run), \
            patch.object(models_scores, "get_run", store.get_run), \
            patch("app.ml.drift.load_live", return_value=df.head(100)):
        batch_score.run("cli")

        async def feats(pid):
            return rows[0]

        async def stored_scores(ids):
            return {}
        with patch.object(m, "get_patient_features", feats), patch.object(m, "stored_scores_for", stored_scores):
            listed = [{"patient_id": "x"}]
            asyncio.run(m._attach_list_risk(listed))
    alerts_seen = []
    with patch("app.ml.drift.load_live", return_value=df.head(50)), \
            patch("app.services.care_alerts.assess", lambda s, c, t: alerts_seen.append([s, c, t]) or {}):
        m._alert_assessments()
    result = {"metrics": metrics, "predict": predict, "follow_up": follow_up,
              "batch": {"scores": store.scores, "calibrated": store.calibrated}, "list": listed, "alerts": alerts_seen}
    for k, v in result.items():
        (out / f"{k}.json").write_text(json.dumps(v, sort_keys=True, indent=1, default=str))
    digests = {k: sha(v) for k, v in result.items()}
    digests["bundle_pickle"] = hashlib.sha256(pkl).hexdigest()
    import platform
    print("PROBE", json.dumps({"fingerprint": [platform.system(), platform.machine(), cpu_model()], "digests": digests}, sort_keys=True))


def cpu_model() -> str:
    try:
        for line in open("/proc/cpuinfo"):
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    import platform
    return platform.processor()


if __name__ == "__main__":
    main(sys.argv[1])
