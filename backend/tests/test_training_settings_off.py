"""With TRAIN_HORIZON_TARGETS, TRAIN_SERVING_INPUTS and TRAIN_STACKED_CANDIDATE unset, training and serving are
byte-identical to main before them (c72eb88).

The digests below were recorded on main with this same code, per platform (CI runs Linux x86_64): train.run on the
in-memory cohort (metrics.json without its created_at, and the pickled bundle), then that bundle served: /predict and the risk card (_predict_with_shap), the
follow-up scores (_predict), the nightly batch scores, the admin list's risk and the alert sweep's inputs.
"""
import asyncio
import hashlib
import json
import platform
from unittest.mock import patch

import pytest

import app.main as m
from app.config import Settings
from app.ml import artifacts, batch_score
from app.ml import train as tr
from tests.test_unservable_inputs import restore_served_globals as _restore  # noqa: F401  (fixture)

# Recorded on main (c72eb88) with the pinned requirements. The models' floats differ between platforms, so each
# platform has its own: macOS arm64 locally, Linux x86_64 from a CI run of main (the CI runner).
GOT = {}
MAIN_BY_PLATFORM = {
    ("Darwin", "arm64"): {
        "metrics": "1e5fa0241e8e12373c3e983cd11766727aaef1c561541da31860c93e1e678d0b",
        "bundle_pickle": "e7d6b61724522808e8d8f2fa80c845766ace5f3b7a2fe9130328ef7c815b8c77",
        "predict": "8d90be7e1ebf99777deb1747af0d1815f7355a9e60c77be6753db8e2c83a7698",
        "follow_up": "f1db1440b5dc3694474019da89133cbf8935726b7f488b5eaf94011182e7686f",
        "batch": "2c03bcc91e20212fc405384e2b7d864f27936f1c0505e29cf6cdbe3530516ff8",
        "list": "f451c995bf6ca5eaca642cd5bd24f9a32b00832a5e880cfab3d892c5f79dc51c",
        "alerts": "70bb4fc213fc3579f3cded91174fe09fae28dcf0f5d68780051907ba65a210d8",
    },
    ("Linux", "x86_64"): {
        "metrics": "20c92b475096abe881e52f18c21c89f4f1118123cfbb91907e753ca713b24652",
        "bundle_pickle": "c1461edc24ba7a563b0ce4402198e00cc722f448676ca9c1f56306ff59cc34be",
        "predict": "b3e469dafe1b310e70cd140f42179442a2b490f514618adaffa0365c3e7fe44a",
        "follow_up": "5bcd0dbc77325b8a8dc13a8153a4c2704e32df30df67eef6e1f25951e8162aa0",
        "batch": "a6b790cc810a9282b65ed9eab5f9d02bf2303ff36566839fca554cf8c5634d51",
        "list": "82ecf8cdb9c25c29b83a3e21b64b9e5c6c34a84f8a5a8e52e3cedfbf34fe9ae5",
        "alerts": "6c13a19c1f2c4520ca10932f4e8e55d4f347c0c7ad04e82104e238e1d9eeb7c7",
    },
}
PLATFORM = (platform.system(), platform.machine())
MAIN = MAIN_BY_PLATFORM.get(PLATFORM, {})
needs_main_digests = pytest.mark.skipif(not MAIN, reason=f"no digests recorded from main on {PLATFORM}")


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


class _Store:
    def start_run(self, trigger, version):
        return "r1"

    def store_scores(self, run_id, version, at, scores, calibrated):
        self.scores, self.calibrated = scores, calibrated
        return sum(len(s) for s in scores.values())

    def fail_run(self, *a):
        raise AssertionError(a)

    def get_run(self, run_id):
        return {"run_id": run_id}


@pytest.fixture(scope="module")
def outputs(tmp_path_factory):
    df, info = tr.load_memory(n=800, seed=11)
    model_dir = tmp_path_factory.mktemp("parity")
    metrics = tr.run(df, info, model_dir, version="parity-v1")
    metrics.pop("created_at")
    bundle, stored, manifest = artifacts.load_bundle(model_dir)
    return df, metrics, (model_dir / manifest["file"]).read_bytes(), (bundle, stored, manifest)


def test_the_settings_are_off_by_default():
    for name in ("train_horizon_targets", "train_serving_inputs", "train_stacked_candidate"):
        assert Settings.model_fields[name].default is False


def test_training_output_is_mains(outputs):
    _, metrics, pickled, _ = outputs
    assert list(metrics["targets"]) == tr.TARGETS and metrics["feature_cols"] == tr.FEATURE_COLS
    GOT["metrics"] = _sha(metrics)
    GOT["bundle_pickle"] = hashlib.sha256(pickled).hexdigest()


def test_serving_output_is_mains(outputs, request):
    df, _, _, (bundle, stored, manifest) = outputs
    request.getfixturevalue("_restore")
    m.apply_bundle(bundle, stored, manifest)
    rows = [{c: float(df.iloc[i][c]) for c in tr.FEATURE_COLS} for i in range(5)]
    GOT["predict"] = _sha([m._predict_with_shap(r) for r in rows])
    GOT["follow_up"] = _sha([m._predict(r) for r in rows])

    store = _Store()
    from app.data import models_scores

    async def features(_pid):
        return rows[0]

    async def no_stored(_ids):
        return {}

    with patch.object(models_scores, "start_run", store.start_run), \
            patch.object(models_scores, "store_scores", store.store_scores), \
            patch.object(models_scores, "fail_run", store.fail_run), \
            patch.object(models_scores, "get_run", store.get_run), \
            patch("app.ml.drift.load_live", return_value=df.head(100)):
        batch_score.run("cli")
        with patch.object(m, "get_patient_features", features), patch.object(m, "stored_scores_for", no_stored):
            listed = [{"patient_id": "x"}]
            asyncio.run(m._attach_list_risk(listed))
    GOT["batch"] = _sha({"scores": store.scores, "calibrated": store.calibrated})
    GOT["list"] = _sha(listed)

    seen = []
    with patch("app.ml.drift.load_live", return_value=df.head(50)), \
            patch("app.services.care_alerts.assess", lambda s, c, t: seen.append([s, c, t]) or {}):
        m._alert_assessments()
    GOT["alerts"] = _sha(seen)
    raise AssertionError("PROBE " + PLATFORM[0] + " " + PLATFORM[1] + " " + json.dumps(GOT, sort_keys=True))
