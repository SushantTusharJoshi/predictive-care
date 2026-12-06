"""With TRAIN_HORIZON_TARGETS, TRAIN_SERVING_INPUTS and TRAIN_STACKED_CANDIDATE unset, training and serving are
byte-identical to main before them (64b77c7, after #146).

What is compared: train.run on the in-memory cohort (metrics.json without its created_at, and the pickled bundle),
then that bundle served: /predict and the risk card (_predict_with_shap), the follow-up scores (_predict), the nightly
batch scores, the admin list's risk and the alert sweep's inputs.

- Bytes: every output's sha256 must equal main's on a machine whose digests were recorded from main's own code
  (MAIN_DIGESTS, keyed by system, architecture and CPU model). The models' floats depend on the CPU: two CI runs of
  one commit on the same image gave different bytes (and a near tie can then pick another calibration), so a CI
  runner with a CPU not listed skips this check and says which CPU it had.
- Structure, on every machine: the targets, candidates, inputs and fields of every output equal main's
  (fixtures/settings_off_main_skeleton.json, from main's own outputs). This is what a setting leaking into the
  default path would change, and what a float difference never does.
"""
import asyncio
import hashlib
import json
import platform
from pathlib import Path
from unittest.mock import patch

import pytest

import app.main as m
from app.config import Settings
from app.ml import artifacts, batch_score
from app.ml import train as tr
from tests.test_unservable_inputs import restore_served_globals as _restore  # noqa: F401  (fixture)


def cpu_model() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor()


FINGERPRINT = (platform.system(), platform.machine(), cpu_model())
# Recorded from main 64b77c7 with the pinned requirements: macOS locally, Linux from CI runs of main on the runner
# CPUs seen (throwaway draft PR #150; each CPU gave the same digests on every job it ran).
MAIN_DIGESTS = {
    ("Darwin", "arm64", "arm"): {
        "metrics": "1e5fa0241e8e12373c3e983cd11766727aaef1c561541da31860c93e1e678d0b",
        "bundle_pickle": "e7d6b61724522808e8d8f2fa80c845766ace5f3b7a2fe9130328ef7c815b8c77",
        "predict": "60b0863a2f04b033184bc24d21c1d02c209f4284b27f006ec2fb2570da0c2a6b",
        "follow_up": "f1db1440b5dc3694474019da89133cbf8935726b7f488b5eaf94011182e7686f",
        "batch": "2c03bcc91e20212fc405384e2b7d864f27936f1c0505e29cf6cdbe3530516ff8",
        "list": "f451c995bf6ca5eaca642cd5bd24f9a32b00832a5e880cfab3d892c5f79dc51c",
        "alerts": "70bb4fc213fc3579f3cded91174fe09fae28dcf0f5d68780051907ba65a210d8",
    },
    ("Linux", "x86_64", "AMD EPYC 7763 64-Core Processor"): {
        "metrics": "3cdc5017c01bf9f18d19e54afb72b5e3324628d9b23d7285a18dcc8982c02b74",
        "bundle_pickle": "9fc061754e05880959b34630c3d3cea1cc873bbc11c1455a36999782e679f996",
        "predict": "f6dbb61f987a46a28ec190dfceb0ad12be48d3fbcb57ca6df3d1d2a2c77fe1c8",
        "follow_up": "5bcd0dbc77325b8a8dc13a8153a4c2704e32df30df67eef6e1f25951e8162aa0",
        "batch": "eb13de7d9e6bca976d06c6c5c589c08383ece626af6a1974f5b7b3e62417539b",
        "list": "82ecf8cdb9c25c29b83a3e21b64b9e5c6c34a84f8a5a8e52e3cedfbf34fe9ae5",
        "alerts": "ca137a7360b513db8ea217b60e73b416df06e2bd86c666b211c6afc6194f22f7",
    },
    ("Linux", "x86_64", "AMD EPYC 9V45 96-Core Processor"): {
        "metrics": "20c92b475096abe881e52f18c21c89f4f1118123cfbb91907e753ca713b24652",
        "bundle_pickle": "c1461edc24ba7a563b0ce4402198e00cc722f448676ca9c1f56306ff59cc34be",
        "predict": "f6dbb61f987a46a28ec190dfceb0ad12be48d3fbcb57ca6df3d1d2a2c77fe1c8",
        "follow_up": "5bcd0dbc77325b8a8dc13a8153a4c2704e32df30df67eef6e1f25951e8162aa0",
        "batch": "a6b790cc810a9282b65ed9eab5f9d02bf2303ff36566839fca554cf8c5634d51",
        "list": "82ecf8cdb9c25c29b83a3e21b64b9e5c6c34a84f8a5a8e52e3cedfbf34fe9ae5",
        "alerts": "6c13a19c1f2c4520ca10932f4e8e55d4f347c0c7ad04e82104e238e1d9eeb7c7",
    },
    ("Linux", "x86_64", "AMD EPYC 9V74 80-Core Processor"): {
        "metrics": "20c92b475096abe881e52f18c21c89f4f1118123cfbb91907e753ca713b24652",
        "bundle_pickle": "c1461edc24ba7a563b0ce4402198e00cc722f448676ca9c1f56306ff59cc34be",
        "predict": "f6dbb61f987a46a28ec190dfceb0ad12be48d3fbcb57ca6df3d1d2a2c77fe1c8",
        "follow_up": "5bcd0dbc77325b8a8dc13a8153a4c2704e32df30df67eef6e1f25951e8162aa0",
        "batch": "a6b790cc810a9282b65ed9eab5f9d02bf2303ff36566839fca554cf8c5634d51",
        "list": "82ecf8cdb9c25c29b83a3e21b64b9e5c6c34a84f8a5a8e52e3cedfbf34fe9ae5",
        "alerts": "6c13a19c1f2c4520ca10932f4e8e55d4f347c0c7ad04e82104e238e1d9eeb7c7",
    },
    ("Linux", "x86_64", "Intel(R) Xeon(R) 6973P-C"): {
        "metrics": "20c92b475096abe881e52f18c21c89f4f1118123cfbb91907e753ca713b24652",
        "bundle_pickle": "c1461edc24ba7a563b0ce4402198e00cc722f448676ca9c1f56306ff59cc34be",
        "predict": "f6dbb61f987a46a28ec190dfceb0ad12be48d3fbcb57ca6df3d1d2a2c77fe1c8",
        "follow_up": "5bcd0dbc77325b8a8dc13a8153a4c2704e32df30df67eef6e1f25951e8162aa0",
        "batch": "a6b790cc810a9282b65ed9eab5f9d02bf2303ff36566839fca554cf8c5634d51",
        "list": "82ecf8cdb9c25c29b83a3e21b64b9e5c6c34a84f8a5a8e52e3cedfbf34fe9ae5",
        "alerts": "6c13a19c1f2c4520ca10932f4e8e55d4f347c0c7ad04e82104e238e1d9eeb7c7",
    },
    ("Linux", "x86_64", "Intel(R) Xeon(R) 6975P-C"): {
        "metrics": "20c92b475096abe881e52f18c21c89f4f1118123cfbb91907e753ca713b24652",
        "bundle_pickle": "c1461edc24ba7a563b0ce4402198e00cc722f448676ca9c1f56306ff59cc34be",
        "predict": "f6dbb61f987a46a28ec190dfceb0ad12be48d3fbcb57ca6df3d1d2a2c77fe1c8",
        "follow_up": "5bcd0dbc77325b8a8dc13a8153a4c2704e32df30df67eef6e1f25951e8162aa0",
        "batch": "a6b790cc810a9282b65ed9eab5f9d02bf2303ff36566839fca554cf8c5634d51",
        "list": "82ecf8cdb9c25c29b83a3e21b64b9e5c6c34a84f8a5a8e52e3cedfbf34fe9ae5",
        "alerts": "6c13a19c1f2c4520ca10932f4e8e55d4f347c0c7ad04e82104e238e1d9eeb7c7",
    },
    ("Linux", "x86_64", "Intel(R) Xeon(R) Platinum 8370C CPU @ 2.80GHz"): {
        "metrics": "20c92b475096abe881e52f18c21c89f4f1118123cfbb91907e753ca713b24652",
        "bundle_pickle": "c1461edc24ba7a563b0ce4402198e00cc722f448676ca9c1f56306ff59cc34be",
        "predict": "f6dbb61f987a46a28ec190dfceb0ad12be48d3fbcb57ca6df3d1d2a2c77fe1c8",
        "follow_up": "5bcd0dbc77325b8a8dc13a8153a4c2704e32df30df67eef6e1f25951e8162aa0",
        "batch": "a6b790cc810a9282b65ed9eab5f9d02bf2303ff36566839fca554cf8c5634d51",
        "list": "82ecf8cdb9c25c29b83a3e21b64b9e5c6c34a84f8a5a8e52e3cedfbf34fe9ae5",
        "alerts": "6c13a19c1f2c4520ca10932f4e8e55d4f347c0c7ad04e82104e238e1d9eeb7c7",
    },
}
DIGESTS = MAIN_DIGESTS.get(FINGERPRINT)
MAIN_SKELETON = json.loads((Path(__file__).parent / "fixtures" / "settings_off_main_skeleton.json").read_text())
needs_main_digests = pytest.mark.skipif(DIGESTS is None, reason=f"no digests recorded from main on {FINGERPRINT}")


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def skeleton(out: dict) -> dict:
    """The structure of the outputs, without any number."""
    out = json.loads(json.dumps(out, sort_keys=True, default=str))
    m_ = out["metrics"]
    targets = m_["targets"]
    first = out["predict"][0]
    return {
        "metrics_keys": sorted(m_),
        "targets": list(targets),
        "target_keys": {t: sorted(v) for t, v in targets.items()},
        "candidates": {t: list(v["candidates"]) for t, v in targets.items()},
        "test_keys": {t: sorted(v["test"]) for t, v in targets.items()},
        "feature_cols": list(m_["feature_cols"]),
        "drift_features": sorted(m_["drift_baseline"]["features"]),
        "drift_scores": sorted(m_["drift_baseline"]["scores"]),
        "predict_targets": [list(row) for row in out["predict"]],
        "predict_keys": {t: sorted(p) for t, p in first.items()},
        "factor_keys": {t: sorted(p["explanation"]["factors"][0]) for t, p in first.items()},
        "follow_up": [sorted(r) for r in out["follow_up"]],
        "batch_patients": len(out["batch"]["scores"]),
        "batch_targets": sorted({t for s in out["batch"]["scores"].values() for t in s}),
        "batch_calibrated": sorted(out["batch"]["calibrated"]),
        "list_keys": sorted(out["list"][0]),
        "list_risk_targets": sorted(out["list"][0]["risk_scores"] or {}),
        "alert_calls": len(out["alerts"]),
        "alert_targets": sorted({t for s, _, _ in out["alerts"] for t in s}),
    }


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
def trained(tmp_path_factory):
    df, info = tr.load_memory(n=800, seed=11)
    model_dir = tmp_path_factory.mktemp("parity")
    metrics = tr.run(df, info, model_dir, version="parity-v1")
    metrics.pop("created_at")
    bundle, stored, manifest = artifacts.load_bundle(model_dir)
    return df, metrics, (model_dir / manifest["file"]).read_bytes(), (bundle, stored, manifest)


@pytest.fixture()
def outputs(trained, request) -> dict:
    """The metrics and the five serving outputs of the trained bundle, as the API computes them."""
    df, metrics, _, (bundle, stored, manifest) = trained
    request.getfixturevalue("_restore")
    m.apply_bundle(bundle, stored, manifest)
    rows = [{c: float(df.iloc[i][c]) for c in tr.FEATURE_COLS} for i in range(5)]
    out = {"metrics": metrics, "predict": [m._predict_with_shap(r) for r in rows],
           "follow_up": [m._predict(r) for r in rows]}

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
    out["batch"] = {"scores": store.scores, "calibrated": store.calibrated}
    out["list"] = listed

    seen = []
    with patch("app.ml.drift.load_live", return_value=df.head(50)), \
            patch("app.services.care_alerts.assess", lambda s, c, t: seen.append([s, c, t]) or {}):
        m._alert_assessments()
    out["alerts"] = seen
    return out


def test_the_settings_are_off_by_default():
    for name in ("train_horizon_targets", "train_serving_inputs", "train_stacked_candidate"):
        assert Settings.model_fields[name].default is False


def test_the_structure_of_every_output_is_mains(outputs):
    got = skeleton(outputs)
    assert got["targets"] == sorted(tr.TARGETS) and got["feature_cols"] == tr.FEATURE_COLS   # keys sorted as stored
    assert got == MAIN_SKELETON


@needs_main_digests
def test_every_output_is_byte_identical_to_mains(outputs, trained):
    for name, value in outputs.items():
        assert _sha(value) == DIGESTS[name], name
    assert hashlib.sha256(trained[2]).hexdigest() == DIGESTS["bundle_pickle"]


def test_the_structure_check_catches_a_setting_turned_on(trained, outputs):
    """The same check on a run with the stacked candidate on fails, so it can fail."""
    df, info = tr.load_memory(n=800, seed=11)
    on = tr.run(df, info, None, version="parity-v1", stacked=True)
    on.pop("created_at")
    assert skeleton({**outputs, "metrics": on}) != MAIN_SKELETON
