"""With TRAIN_HORIZON_TARGETS, TRAIN_SERVING_INPUTS and TRAIN_STACKED_CANDIDATE unset, training and serving are
byte-identical to main before them (64b77c7, after #146).

What is compared: train.run on the in-memory cohort (metrics.json without its created_at, and the pickled bundle),
then that bundle served: /predict and the risk card (_predict_with_shap), the follow-up scores (_predict), the nightly
batch scores, the admin list's risk and the alert sweep's inputs.

- On macOS arm64 (where main's outputs were recorded) every output must match main's sha256 digest exactly.
- On every platform, CI's Linux runners included, every output must match main's recorded outputs
  (fixtures/settings_off_main_outputs.json, written by main's own code): the same keys, strings, counts and
  choices, and every number within FLOAT_TOLERANCE. Exact digests cannot be kept for Linux: two CI runs of the same
  commit on the same image gave different last float bits from XGBoost and LightGBM.
"""
import asyncio
import hashlib
import json
import math
import platform
from pathlib import Path
from unittest.mock import patch

import pytest

import app.main as m
from app.config import Settings
from app.ml import artifacts, batch_score
from app.ml import train as tr
from tests.test_unservable_inputs import restore_served_globals as _restore  # noqa: F401  (fixture)

# Recorded on main (64b77c7) with the pinned requirements, macOS arm64.
MAIN_BY_PLATFORM = {
    ("Darwin", "arm64"): {
        "metrics": "1e5fa0241e8e12373c3e983cd11766727aaef1c561541da31860c93e1e678d0b",
        "bundle_pickle": "e7d6b61724522808e8d8f2fa80c845766ace5f3b7a2fe9130328ef7c815b8c77",
        "predict": "60b0863a2f04b033184bc24d21c1d02c209f4284b27f006ec2fb2570da0c2a6b",
        "follow_up": "f1db1440b5dc3694474019da89133cbf8935726b7f488b5eaf94011182e7686f",
        "batch": "2c03bcc91e20212fc405384e2b7d864f27936f1c0505e29cf6cdbe3530516ff8",
        "list": "f451c995bf6ca5eaca642cd5bd24f9a32b00832a5e880cfab3d892c5f79dc51c",
        "alerts": "70bb4fc213fc3579f3cded91174fe09fae28dcf0f5d68780051907ba65a210d8",
    },
}
PLATFORM = (platform.system(), platform.machine())
DIGESTS = MAIN_BY_PLATFORM.get(PLATFORM, {})
MAIN_OUTPUTS = json.loads((Path(__file__).parent / "fixtures" / "settings_off_main_outputs.json").read_text())
FLOAT_TOLERANCE = 5e-4   # metrics are rounded to 4 decimals, so a last-bit difference can move the 4th by one
NOT_COMPARED = {("artifact", "sha256")}   # the pickle's hash: exact on macOS only (DIGESTS["bundle_pickle"])


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def _plain(obj):
    """The output as JSON would store it (the fixture's form)."""
    return json.loads(json.dumps(obj, sort_keys=True, default=str))


def differences(got, want, path=()) -> list[str]:
    """Where got and want differ: a key, a length, a string, a bool, or a number by more than FLOAT_TOLERANCE."""
    if path[-2:] in NOT_COMPARED:
        return []
    where = "/".join(map(str, path)) or "(root)"
    if isinstance(want, dict):
        if not isinstance(got, dict) or set(got) != set(want):
            return [f"{where}: keys {sorted(got) if isinstance(got, dict) else type(got).__name__} != {sorted(want)}"]
        return [d for k in want for d in differences(got[k], want[k], (*path, k))]
    if isinstance(want, list):
        if not isinstance(got, list) or len(got) != len(want):
            return [f"{where}: length {len(got) if isinstance(got, list) else type(got).__name__} != {len(want)}"]
        return [d for i, (g, w) in enumerate(zip(got, want, strict=True)) for d in differences(g, w, (*path, i))]
    numbers = (int, float)
    if isinstance(want, numbers) and not isinstance(want, bool) and isinstance(got, numbers) \
            and not isinstance(got, bool):
        if isinstance(want, int) and isinstance(got, int):
            return [] if got == want else [f"{where}: {got} != {want}"]
        ok = (math.isnan(got) and math.isnan(want)) or abs(got - want) <= FLOAT_TOLERANCE
        return [] if ok else [f"{where}: {got} != {want}"]
    return [] if got == want and type(got) is type(want) else [f"{where}: {got!r} != {want!r}"]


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
def served(trained, request) -> dict:
    """The five serving outputs of the trained bundle, as the API computes them."""
    df, _, _, (bundle, stored, manifest) = trained
    request.getfixturevalue("_restore")
    m.apply_bundle(bundle, stored, manifest)
    rows = [{c: float(df.iloc[i][c]) for c in tr.FEATURE_COLS} for i in range(5)]
    out = {"predict": [m._predict_with_shap(r) for r in rows], "follow_up": [m._predict(r) for r in rows]}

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


def test_training_output_matches_mains(trained):
    _, metrics, pickled, _ = trained
    assert list(metrics["targets"]) == tr.TARGETS and metrics["feature_cols"] == tr.FEATURE_COLS
    assert differences(_plain(metrics), MAIN_OUTPUTS["metrics"]) == []
    if DIGESTS:
        assert _sha(metrics) == DIGESTS["metrics"]
        assert hashlib.sha256(pickled).hexdigest() == DIGESTS["bundle_pickle"]


def test_serving_output_matches_mains(served):
    for name, got in served.items():
        assert differences(_plain(got), MAIN_OUTPUTS[name]) == [], name
        if DIGESTS:
            assert _sha(got) == DIGESTS[name], name


def test_the_comparison_catches_a_change():
    want = MAIN_OUTPUTS["metrics"]
    moved = json.loads(json.dumps(want))
    moved["targets"]["er_visit_30d"]["test"]["roc_auc"] += 0.001
    assert differences(moved, want) == ["targets/er_visit_30d/test/roc_auc: "
                                        f"{moved['targets']['er_visit_30d']['test']['roc_auc']} != "
                                        f"{want['targets']['er_visit_30d']['test']['roc_auc']}"]
    renamed = json.loads(json.dumps(want))
    renamed["targets"]["er_visit_30d"]["selected"] = "stacked"
    assert differences(renamed, want)
    extra = json.loads(json.dumps(MAIN_OUTPUTS["predict"]))
    extra[0]["care_need_7d"] = extra[0]["care_need_30d"]
    assert differences(extra, MAIN_OUTPUTS["predict"])
    assert differences(json.loads(json.dumps(MAIN_OUTPUTS["batch"])), MAIN_OUTPUTS["batch"]) == []
