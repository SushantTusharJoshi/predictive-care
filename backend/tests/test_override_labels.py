"""PC-F6: clinician overrides as training labels (from 200 on) and the promotion gate that guards them.

Below 200 nothing changes; at 200 the labels are used; an observed outcome beats an override; a candidate that
only wins on overrides is not promoted; the bias gate blocks a widening AUC gap.
"""
import importlib.util
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd
import pytest

from app.ml import artifacts, drift, feedback, retrain
from app.ml import train as tr
from app.ml.retrain import STATUS_FILE, Retrainer

ANCHOR = date(2026, 12, 1)
REPO = Path(__file__).resolve().parents[2]


def _sim():
    spec = importlib.util.spec_from_file_location("sim_overrides", REPO / "scripts" / "sim_overrides.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def cohort():
    df, info = tr.load_memory(n=3000, seed=7)
    df[tr.FEATURE_COLS] = df[tr.FEATURE_COLS].astype(float)
    # the planted logit load_memory draws its outcomes from (without the target's intercept)
    risk = (3.0 * (1 - df.adherence_rate_90d / 100) + 0.5 * df.n_diagnoses / 2 + 0.7 * df.smoker
            + 0.4 * df.n_sdoh_risks / 2 + 0.03 * np.maximum(0, df.age - 50) + 0.5 * df.insurance_uninsured)
    return df, info, risk.to_numpy()


@pytest.fixture(scope="module")
def current(cohort, tmp_path_factory):
    """The model being served: trained on outcomes only."""
    df, info, _ = cohort
    model_dir = tmp_path_factory.mktemp("current")
    tr.run(df, info, model_dir, version="v1")
    return model_dir, artifacts.load_bundle(model_dir)[0]["models"]


def _overrides(df, risk, n_patients, sign=1.0, seed=1, created="2026-12-01"):
    """Clinicians who see the true risk with noise (sign=1) or rank patients backwards (sign=-1)."""
    rng = np.random.default_rng(seed)
    idx = rng.choice(len(df), n_patients, replace=False)
    z = sign * (risk[idx] - risk.mean()) + risk.mean()
    out = []
    for target, intercept in (("er_visit_30d", -3.2), ("care_need_90d", -2.2), ("care_need_30d", -3.4)):
        p = 1 / (1 + np.exp(-(intercept + z + rng.normal(0, 0.3, n_patients))))
        out.append(pd.DataFrame({"patient_id": df.patient_id.iloc[idx].to_numpy(), "prediction_type": target,
                                 "original_value": 0.2, "overridden_value": p, "created_at": pd.Timestamp(created)}))
    return pd.concat(out, ignore_index=True)


def _labels(overrides, df, data_latest=None):
    return feedback.override_labels(overrides, lambda anchor: df, data_latest, ANCHOR, tr.FEATURE_COLS)


def _copy(src, dst):
    for f in src.iterdir():
        (dst / f.name).write_bytes(f.read_bytes())
    return dst


def _scores(models, df):
    return {t: e["model"].predict_proba(df[tr.FEATURE_COLS])[:, 1] for t, e in models.items()}


# ━━━ Below 200: nothing changes ━━━

class TestBelowTheMinimum:
    def test_199_overrides_give_no_label_rows(self, cohort):
        df, _, risk = cohort
        ov = _overrides(df, risk, 70).iloc[:199]
        rows, summary = _labels(ov, df)
        assert rows.empty and summary["n_cases"] == 0 and "need 200" in summary["reason"]
        assert summary["policy"]["used_as_labels"] is False and summary["policy"]["eligible_as_labels"] is False

    def test_the_model_is_the_same_with_199_overrides(self, cohort, current, tmp_path):
        df, info, risk = cohort
        model_dir, served = current
        ov = _overrides(df, risk, 70).iloc[:199]
        _copy(model_dir, tmp_path)
        metrics = tr.run(df, info, tmp_path, version="v2", overrides=ov, override_labels=_labels(ov, df),
                         incumbent=served)
        new = artifacts.load_bundle(tmp_path)[0]["models"]
        for t in tr.TARGETS:
            assert np.array_equal(_scores(new, df)[t], _scores(served, df)[t])
            assert "override_labels" not in metrics["targets"][t]
        assert metrics["override_feedback"]["policy"]["used_as_labels"] is False
        # every retrain is gated (owner decision 2026-12-02); the same model ties and passes
        assert metrics["promotion"]["promote"] is True and metrics["promotion"]["override_targets"] == []
        assert artifacts.read_manifest(tmp_path)["version"] == "v2"

    def test_main_never_builds_labels_below_200(self, cohort, tmp_path):
        df, info, risk = cohort
        ov = _overrides(df, risk, 70).iloc[:199]
        with (patch.object(tr, "load_postgres", return_value=(df, {**info, "source": "postgres"})),
              patch.object(drift, "load_live", return_value=df),
              patch.object(feedback, "load_overrides", return_value=ov),
              patch.object(feedback, "load_override_labels", side_effect=AssertionError("must not run")) as build):
            metrics = tr.main(["--source", "postgres", "--model-dir", str(tmp_path), "--no-knn"])
        build.assert_not_called()
        assert "override_labels" not in metrics and "promotion" not in metrics


# ━━━ At 200: the labels are used ━━━

class TestAtTheMinimum:
    def test_200_overrides_become_soft_label_rows(self, cohort):
        df, _, risk = cohort
        ov = _overrides(df, risk, 67).iloc[:200]
        rows, summary = _labels(ov, df)
        assert summary["policy"]["eligible_as_labels"] is True and summary["n_cases"] == 200
        one = rows[(rows.patient_id == ov.patient_id.iloc[0]) & (rows.target == ov.prediction_type.iloc[0])]
        assert sorted(one["label"]) == [0, 1] and set(one["label_source"]) == {"override"}
        p = ov.overridden_value.iloc[0]
        assert one.set_index("label")["weight"].to_dict() == pytest.approx(
            {1: feedback.OVERRIDE_LABEL_WEIGHT * p, 0: feedback.OVERRIDE_LABEL_WEIGHT * (1 - p)})

    def test_the_latest_override_per_patient_and_target_counts(self, cohort):
        df, _, risk = cohort
        ov = _overrides(df, risk, 200)
        pid, target = ov.patient_id.iloc[0], ov.prediction_type.iloc[0]
        later = ov.iloc[[0]].assign(overridden_value=0.99, created_at=pd.Timestamp("2026-12-02"))
        rows, summary = _labels(pd.concat([ov, later], ignore_index=True), df)
        assert summary["n_cases"] == len(ov)
        one = rows[(rows.patient_id == pid) & (rows.target == target)]
        assert one.set_index("label")["weight"][1] == pytest.approx(feedback.OVERRIDE_LABEL_WEIGHT * 0.99)

    def test_the_training_run_uses_them_on_the_train_slice_only(self, cohort, current):
        df, info, risk = cohort
        _, served = current
        ov = _overrides(df, risk, 600)
        metrics = tr.run(df, info, overrides=ov, override_labels=_labels(ov, df), incumbent=served)
        train, cal, test = tr.time_split(df)
        held_out = set(cal.patient_id) | set(test.patient_id)
        for t in tr.TARGETS:
            used = metrics["targets"][t]["override_labels"]
            assert used["override_rows"] > 0 and used["used_in"] == "train-slice fit only"
            # only patients outside the calibration and test slices
            n_train_cases = ov[(ov.prediction_type == t) & ~ov.patient_id.isin(held_out)].patient_id.nunique()
            assert used["override_patients"] == n_train_cases
            # selection, calibration and the threshold still come from outcomes on the same slices
            assert metrics["targets"][t]["positives"]["test"] == int(test[t].sum())
        assert metrics["override_labels"]["held_out_cases_left_out"] == int(ov.patient_id.isin(held_out).sum())
        assert metrics["override_feedback"]["policy"]["used_as_labels"] is True
        assert metrics["override_labels"]["policy"]["used_as_labels"] is True
        assert metrics["promotion"]["applied"] is True

    def test_honest_overrides_are_promoted(self, cohort, current, tmp_path):
        df, info, risk = cohort
        model_dir, served = current
        _copy(model_dir, tmp_path)
        ov = _overrides(df, risk, 600)
        metrics = tr.run(df, info, tmp_path, version="v2", overrides=ov, override_labels=_labels(ov, df),
                         incumbent=served)
        gate = metrics["promotion"]
        assert gate["promote"] is True, gate["reasons"]
        for t in tr.TARGETS:
            assert gate["targets"][t]["candidate_roc_auc"] > gate["targets"][t]["current_roc_auc"]
        assert artifacts.read_manifest(tmp_path)["version"] == "v2"


# ━━━ Every retrain is gated once a current model exists (owner decision 2026-12-02) ━━━

class TestEveryRetrainIsGated:
    def test_overrides_that_add_only_outcome_rows_are_gated(self, cohort, current, tmp_path):
        df, info, risk = cohort
        model_dir, served = current
        _copy(model_dir, tmp_path)
        ov = _overrides(df, risk, 600)
        labels = _labels(ov, df, data_latest=ANCHOR + timedelta(days=100))   # every window closed
        assert set(labels[0]["label_source"]) == {"outcome"}
        metrics = tr.run(df, info, tmp_path, version="v2", overrides=ov, override_labels=labels, incumbent=served)
        gate = metrics["promotion"]
        assert gate["applied"] is True and gate["override_targets"] == []
        assert artifacts.read_manifest(tmp_path)["version"] == ("v2" if gate["promote"] else "v1")

    def test_a_worse_outcome_only_retrain_is_kept_out(self, cohort, current, tmp_path):
        df, info, _ = cohort
        model_dir, served = current
        _copy(model_dir, tmp_path)
        # no overrides at all; the train slice's labels are shuffled, the held-out outcomes stay real
        train, _, _ = tr.time_split(df)
        worse = df.copy()
        rng = np.random.default_rng(0)
        for t in tr.TARGETS:
            rows = worse.index[worse.patient_id.isin(set(train.patient_id))]
            worse.loc[rows, t] = rng.permutation(worse.loc[rows, t].to_numpy())
        metrics = tr.run(worse, info, tmp_path, version="v2", incumbent=served)
        gate = metrics["promotion"]
        assert gate["promote"] is False and any("is below the current model's" in r for r in gate["reasons"])
        assert artifacts.read_manifest(tmp_path)["version"] == "v1"


# ━━━ An observed outcome beats an override ━━━

class TestOutcomeFirst:
    def test_a_closed_window_takes_the_outcome_not_the_override(self, cohort):
        df, _, risk = cohort
        ov = _overrides(df, risk, 200)
        no_er_patients = set(df[df.er_visit_30d == 0].patient_id)
        row = ov.index[(ov.prediction_type == "er_visit_30d") & ov.patient_id.isin(no_er_patients)][0]
        no_er = ov.at[row, "patient_id"]
        ov.at[row, "overridden_value"] = 0.97   # the clinician is sure; the observed outcome says no ER visit
        # data runs 40 days past the anchor: the 30-day windows have closed, the 90-day one has not
        rows, summary = _labels(ov, df, data_latest=ANCHOR + timedelta(days=40))
        er = rows[(rows.patient_id == no_er) & (rows.target == "er_visit_30d")]
        assert len(er) == 1 and er.iloc[0]["label"] == 0 and er.iloc[0]["weight"] == 1.0
        assert er.iloc[0]["label_source"] == "outcome"
        assert summary["by_target"]["er_visit_30d"]["outcome_labels"] == summary["by_target"]["er_visit_30d"]["cases"]
        assert summary["by_target"]["er_visit_30d"]["override_labels"] == 0
        assert summary["by_target"]["care_need_90d"]["outcome_labels"] == 0
        assert set(rows[rows.target == "care_need_90d"]["label_source"]) == {"override"}

    def test_an_open_window_takes_the_override(self, cohort):
        df, _, risk = cohort
        ov = _overrides(df, risk, 200)
        rows, summary = _labels(ov, df, data_latest=ANCHOR + timedelta(days=29))
        assert set(rows["label_source"]) == {"override"}
        assert all(v["outcome_labels"] == 0 for v in summary["by_target"].values())

    def test_the_anchor_is_never_after_the_serving_anchor(self, cohort):
        df, _, risk = cohort
        ov = _overrides(df, risk, 200, created="2027-03-01")   # recorded after the data ends
        seen = []
        feedback.override_labels(ov, lambda a: seen.append(a) or df, ANCHOR - timedelta(days=1), ANCHOR,
                                 tr.FEATURE_COLS)
        assert seen == [ANCHOR]


class TestAsOfBacktest:
    """train --as-of: the cut-off sets the serving anchor and the closed windows, and later overrides do not exist yet."""

    @staticmethod
    def _engine(latest):
        engine = MagicMock()
        engine.connect.return_value.__enter__.return_value.execute.return_value.scalar.return_value = latest
        return engine

    def test_as_of_sets_the_windows_and_drops_later_overrides(self, cohort):
        df, _, risk = cohort
        early = _overrides(df, risk, 100, created="2026-12-01")                 # 300 cases before the cut-off
        late = _overrides(df, risk, 100, seed=2, created="2027-01-15")          # recorded after it
        both = pd.concat([early, late], ignore_index=True)
        engine = self._engine(date(2027, 3, 1))                                # the data really runs to March
        with patch.object(tr, "load_postgres", return_value=(df, {})) as load:
            rows, summary = feedback.load_override_labels(both, engine=engine, as_of=date(2026, 12, 20))
            assert summary["data_latest"] == "2026-12-20" and summary["serving_anchor"] == "2026-12-21"
            assert summary["policy"]["n_overrides"] == len(early)
            assert set(rows["label_source"]) == {"override"}                  # no window closed by Dec 20
            assert {c.kwargs["as_of"] for c in load.call_args_list} == {date(2026, 12, 1) + timedelta(days=90)}
            # without the cut-off the same overrides meet closed windows and their outcomes win
            rows_now, summary_now = feedback.load_override_labels(early, engine=engine)
        assert summary_now["data_latest"] == "2027-03-01" and set(rows_now["label_source"]) == {"outcome"}

    def test_before_200_existed_nothing_is_a_label(self, cohort):
        df, _, risk = cohort
        ov = pd.concat([_overrides(df, risk, 50, created="2026-11-01"),
                        _overrides(df, risk, 100, seed=2, created="2026-12-10")], ignore_index=True)
        with patch.object(tr, "load_postgres", return_value=(df, {})):
            rows, summary = feedback.load_override_labels(ov, engine=self._engine(date(2026, 12, 31)),
                                                          as_of=date(2026, 11, 30))
        assert rows.empty and summary["policy"]["n_overrides"] == 150

    def test_main_passes_as_of(self, cohort, tmp_path):
        df, info, risk = cohort
        ov = _overrides(df, risk, 100)
        with (patch.object(tr, "load_postgres", return_value=(df, {**info, "source": "postgres"})),
              patch.object(drift, "load_live", return_value=df),
              patch.object(feedback, "load_overrides", return_value=ov),
              patch.object(feedback, "load_override_labels", return_value=_labels(ov, df)) as build):
            tr.main(["--source", "postgres", "--model-dir", str(tmp_path), "--no-knn", "--as-of", "2026-12-20"])
        assert build.call_args.kwargs["as_of"] == date(2026, 12, 20)


class TestLabelFailureStopsTheRetrain:
    """Owner decision 2026-12-02: when override labels are due but cannot be built, the retrain fails and says why."""

    def test_main_raises_with_the_reason(self, cohort, tmp_path):
        df, info, risk = cohort
        ov = _overrides(df, risk, 100)
        with (patch.object(tr, "load_postgres", return_value=(df, {**info, "source": "postgres"})),
              patch.object(drift, "load_live", return_value=df),
              patch.object(feedback, "load_overrides", return_value=ov),
              patch.object(feedback, "load_override_labels", side_effect=ConnectionError("database went away")),
              pytest.raises(feedback.OverrideLabelError, match="override labels could not be built from 300"
                                                                " overrides .ConnectionError: database went away.")):
            tr.main(["--source", "postgres", "--model-dir", str(tmp_path), "--no-knn"])
        assert not (tmp_path / "current.json").exists()

    def test_the_retrainer_reports_failed_and_keeps_the_current_model(self, cohort, current, tmp_path):
        df, info, risk = cohort
        model_dir, _ = current
        _copy(model_dir, tmp_path)
        before = (tmp_path / "current.json").read_bytes()
        ov = _overrides(df, risk, 100)
        apply = MagicMock()
        with (patch.object(tr, "load_postgres", return_value=(df, {**info, "source": "postgres"})),
              patch.object(drift, "load_live", return_value=df),
              patch.object(feedback, "load_overrides", return_value=ov),
              patch.object(feedback, "load_override_labels", side_effect=ConnectionError("database went away"))):
            r = Retrainer(tmp_path, lambda: tr.main(["--source", "postgres", "--model-dir", str(tmp_path), "--no-knn"]),
                          apply, lambda: "v1")
            r.start()
            r.thread.join(timeout=300)
        status = r.status()
        assert status["state"] == "failed" and status["swapped"] is False
        assert status["error"].startswith("OverrideLabelError: override labels could not be built")
        apply.assert_not_called()
        assert (tmp_path / "current.json").read_bytes() == before


# ━━━ A candidate that only wins on overrides is not promoted ━━━

class TestOnlyWinsOnOverrides:
    def test_backwards_clinicians_do_not_replace_the_model(self, cohort, current, tmp_path):
        df, info, risk = cohort
        model_dir, served = current
        _copy(model_dir, tmp_path)
        before = {n: (tmp_path / n).read_bytes() for n in ("current.json", "metrics.json")}
        ov = _overrides(df, risk, 900, sign=-1.0)
        metrics = tr.run(df, info, tmp_path, version="v2", overrides=ov, override_labels=_labels(ov, df),
                         incumbent=served)
        new = artifacts.load_bundle(tmp_path, "v2")[0]["models"]
        # it does win on the overrides: its scores follow the clinicians more closely than the current model's
        d = ov.merge(df, on="patient_id")
        for t in tr.TARGETS:
            dt = d[d.prediction_type == t]
            follow_new = np.corrcoef(new[t]["model"].predict_proba(dt[tr.FEATURE_COLS])[:, 1], dt.overridden_value)[0, 1]
            follow_old = np.corrcoef(served[t]["model"].predict_proba(dt[tr.FEATURE_COLS])[:, 1],
                                     dt.overridden_value)[0, 1]
            assert follow_new > follow_old
        gate = metrics["promotion"]
        assert gate["promote"] is False and any("does not beat" in r for r in gate["reasons"])
        # the current model stays: current.json and metrics.json are back, the candidate stays on disk by version
        assert {n: (tmp_path / n).read_bytes() for n in before} == before
        assert artifacts.read_manifest(tmp_path)["version"] == "v1" and (tmp_path / "models-v2.pkl").exists()

    def test_a_rejected_candidate_never_writes_the_current_files(self, cohort, current, tmp_path, monkeypatch):
        """Promote is decided before writing: any write to current.json or metrics.json would raise here."""
        df, info, risk = cohort
        model_dir, served = current
        _copy(model_dir, tmp_path)
        ov = _overrides(df, risk, 900, sign=-1.0)
        labels = _labels(ov, df)
        real_text, real_bytes = Path.write_text, Path.write_bytes

        def guard(real):
            def write(self, *a, **k):
                if self.parent == tmp_path and self.name in ("current.json", "metrics.json"):
                    raise AssertionError(f"{self.name} written for a rejected candidate")
                return real(self, *a, **k)
            return write

        monkeypatch.setattr(Path, "write_text", guard(real_text))
        monkeypatch.setattr(Path, "write_bytes", guard(real_bytes))
        metrics = tr.run(df, info, tmp_path, version="v2", overrides=ov, override_labels=labels, incumbent=served)
        assert metrics["promotion"]["promote"] is False
        assert (tmp_path / "models-v2.pkl").exists() and (tmp_path / "metrics-v2.json").exists()
        # the Retrainer path: the same candidate, and still no write to the current files
        r = Retrainer(tmp_path, lambda: tr.run(df, info, tmp_path, version="v3", overrides=ov,
                                               override_labels=labels, incumbent=served), MagicMock(), lambda: "v1")
        r.start()
        r.thread.join(timeout=300)
        assert r.status()["state"] == "succeeded" and r.status()["swapped"] is False, r.status()
        assert artifacts.read_manifest(tmp_path)["version"] == "v1"

    def test_main_gates_against_the_model_current_json_names(self, cohort, current, tmp_path):
        """main() at 200+ overrides with a current model on disk: the gate must compare with it (not promote blind)."""
        df, info, risk = cohort
        model_dir, _ = current
        _copy(model_dir, tmp_path)
        before = (tmp_path / "current.json").read_bytes()
        ov = _overrides(df, risk, 900, sign=-1.0)
        with (patch.object(tr, "load_postgres", return_value=(df, {**info, "source": "postgres"})),
              patch.object(drift, "load_live", return_value=df),
              patch.object(feedback, "load_overrides", return_value=ov),
              patch.object(feedback, "load_override_labels", return_value=_labels(ov, df))):
            metrics = tr.main(["--source", "postgres", "--model-dir", str(tmp_path), "--no-knn"])
        gate = metrics["promotion"]
        assert gate["reasons"] != ["no current model to compare with"]
        assert set(gate["targets"]) == set(tr.TARGETS) and all("current_roc_auc" in v for v in gate["targets"].values())
        assert gate["promote"] is False and (tmp_path / "current.json").read_bytes() == before

    def test_a_dangling_current_json_trains_without_the_gate_and_says_why(self, cohort, current, tmp_path):
        """current.json names a model file that is not on disk: the documented recovery retrain must still work."""
        df, info, _ = cohort
        model_dir, _ = current
        _copy(model_dir, tmp_path)
        (tmp_path / "models-v1.pkl").unlink()
        apply = MagicMock()
        with (patch.object(tr, "load_postgres", return_value=(df, {**info, "source": "postgres"})),
              patch.object(drift, "load_live", return_value=df),
              patch.object(feedback, "load_overrides", return_value=pd.DataFrame(columns=feedback.COLUMNS))):
            r = Retrainer(tmp_path, lambda: tr.main(["--source", "postgres", "--model-dir", str(tmp_path), "--no-knn"]),
                          apply, lambda: "v1")
            r.start()
            r.thread.join(timeout=300)
        status = r.status()
        assert status["state"] == "succeeded" and status["swapped"] is True, status
        assert "could not be loaded" in status["promotion"]["gate_skipped"] and status["promotion"]["applied"] is False
        on_disk = json.loads((tmp_path / "metrics.json").read_text())
        assert "model file missing" in on_disk["promotion"]["gate_skipped"]
        assert artifacts.read_manifest(tmp_path)["version"] == status["new_version"]

    def test_the_retrainer_keeps_the_current_model_and_says_why(self, cohort, current, tmp_path):
        df, info, risk = cohort
        model_dir, served = current
        _copy(model_dir, tmp_path)
        ov = _overrides(df, risk, 900, sign=-1.0)
        apply = MagicMock()
        r = Retrainer(tmp_path, lambda: tr.run(df, info, tmp_path, version="v2", overrides=ov,
                                               override_labels=_labels(ov, df), incumbent=served),
                      apply, lambda: "v1")
        r.start()
        r.thread.join(timeout=300)
        status = r.status()
        assert status["state"] == "succeeded" and status["verified"] is True and status["swapped"] is False
        assert "promotion gate kept the current model" in status["note"] and status["promotion"]["promote"] is False
        apply.assert_not_called()
        assert artifacts.read_manifest(tmp_path)["version"] == "v1"
        assert json.loads((tmp_path / STATUS_FILE).read_text())["swapped"] is False

    def test_the_retrainer_swaps_a_promoted_candidate(self, cohort, current, tmp_path):
        df, info, risk = cohort
        model_dir, served = current
        _copy(model_dir, tmp_path)
        ov = _overrides(df, risk, 600)
        apply = MagicMock()
        r = Retrainer(tmp_path, lambda: tr.run(df, info, tmp_path, version="v2", overrides=ov,
                                               override_labels=_labels(ov, df), incumbent=served),
                      apply, lambda: "v1")
        r.start()
        r.thread.join(timeout=300)
        status = r.status()
        assert status["state"] == "succeeded" and status["swapped"] is True and status["promotion"]["promote"]
        assert apply.call_args.args[2]["version"] == "v2"


# ━━━ The bias gate blocks a widening gap ━━━

class _Fixed:
    """A stand-in model whose scores are fixed per row (the gate only calls predict_proba)."""
    feature_cols = ["row"]
    threshold = 0.5

    def __init__(self, scores):
        self.scores = np.asarray(scores, dtype=float)

    def predict_proba(self, X):
        p = self.scores[X["row"].astype(int).to_numpy()]
        return np.column_stack([1 - p, p])


def _gate_frame(n=4000, seed=3):
    rng = np.random.default_rng(seed)
    test = pd.DataFrame({"row": np.arange(n), "gender_m": rng.integers(0, 2, n), "age": rng.integers(18, 90, n),
                         "er_visit_30d": (rng.random(n) < 0.3).astype(int)})
    y = test.er_visit_30d.to_numpy()
    noise = rng.normal(0, 1, n)
    return test, y, noise


def _score(y, noise, signal):
    return 1 / (1 + np.exp(-(signal * (y - 0.5) + noise)))


class TestBiasGate:
    @pytest.fixture(autouse=True)
    def _todays_rule(self, monkeypatch):
        """These tests pin today's pair rule; a PROMOTION_BIAS_RULE in the shell must not switch them."""
        monkeypatch.delenv("PROMOTION_BIAS_RULE", raising=False)

    def test_a_better_auc_with_a_wider_group_gap_is_blocked(self):
        test, y, noise = _gate_frame()
        noisy = _score(y, noise, 1.0)
        # the candidate is much sharper for men only: higher AUC overall, a much wider gap by gender
        cand = np.where(test.gender_m == 1, _score(y, noise, 4.0), noisy)
        gate = retrain.promotion_gate({"er_visit_30d": {"model": _Fixed(cand)}},
                                      {"er_visit_30d": {"model": _Fixed(noisy)}}, test, {"er_visit_30d"})
        entry = gate["targets"]["er_visit_30d"]
        assert entry["candidate_roc_auc"] > entry["current_roc_auc"]
        widened = [w for w in entry["bias_widened"] if w["dimension"] == "gender"]
        assert widened and widened[0]["widened_by"] > retrain.BIAS_GAP_WIDENING
        assert gate["promote"] is False and any("gender AUC gap" in r for r in gate["reasons"])

    def test_a_uniform_improvement_passes(self):
        test, y, noise = _gate_frame()
        noisy, better = _score(y, noise, 1.0), _score(y, noise, 1.3)
        gate = retrain.promotion_gate({"er_visit_30d": {"model": _Fixed(better)}},
                                      {"er_visit_30d": {"model": _Fixed(noisy)}}, test, {"er_visit_30d"})
        assert gate["promote"] is True, gate["reasons"]
        assert gate["targets"]["er_visit_30d"]["max_gap_widening"] <= retrain.BIAS_GAP_WIDENING

    def test_an_unrounded_widening_just_over_001_blocks(self, monkeypatch):
        """True widening 0.01008; rounded to 4 places both gaps would read 0.1100 and 0.1000, a widening of 0.0100."""
        test, y, noise = _gate_frame()
        cand = {("gender", "M"): 0.800035, ("gender", "not M"): 0.69}          # gap 0.110035
        cur = {("gender", "M"): 0.799955, ("gender", "not M"): 0.70}           # gap 0.099955
        monkeypatch.setattr(retrain, "_group_aucs", MagicMock(side_effect=[(cand, []), (cur, [])]))
        gate = retrain.promotion_gate({"er_visit_30d": {"model": _Fixed(_score(y, noise, 1.3))}},
                                      {"er_visit_30d": {"model": _Fixed(_score(y, noise, 1.0))}}, test, {"er_visit_30d"})
        widened = gate["targets"]["er_visit_30d"]["bias_widened"]
        assert gate["promote"] is False and widened[0]["widened_by"] == pytest.approx(0.01008)

    def test_small_groups_are_listed_and_the_test_slice_use_is_noted(self):
        test, y, noise = _gate_frame()
        test["age"] = 50
        test.loc[test.index[:30], "age"] = 85                                  # a band too small to compare
        gate = retrain.promotion_gate({"er_visit_30d": {"model": _Fixed(_score(y, noise, 1.3))}},
                                      {"er_visit_30d": {"model": _Fixed(_score(y, noise, 1.0))}}, test, {"er_visit_30d"})
        small = gate["targets"]["er_visit_30d"]["groups_too_small"]
        assert any(g.startswith("age_band: 80 and over") for g in small)
        assert "test slice" in gate["decided_on"] and "no longer an untouched estimate" in gate["decided_on"]

    def test_a_tie_is_not_a_win_and_no_current_model_promotes(self):
        test, y, noise = _gate_frame()
        same = {"er_visit_30d": {"model": _Fixed(_score(y, noise, 1.0))}}
        tie = retrain.promotion_gate(same, same, test, {"er_visit_30d"})
        assert tie["promote"] is False and "does not beat" in tie["reasons"][0]
        # a target without override labels only must not get worse
        assert retrain.promotion_gate(same, same, test, set())["promote"] is True
        assert retrain.promotion_gate(same, None, test, {"er_visit_30d"})["promote"] is True


# ━━━ scripts/sim_overrides.py ━━━

class TestSimulatedClinicians:
    @pytest.mark.parametrize("env,railway", [("production", ""), ("prod", ""), ("development", "production"),
                                             ("qa-unknown", "")])
    def test_refuses_production_and_unknown_environments(self, env, railway):
        sim = _sim()
        with pytest.raises(sim.RefusedEnvironment):
            sim.check_environment(SimpleNamespace(environment=env, railway_environment_name=railway))
        with pytest.raises(sim.RefusedEnvironment):
            sim.main(["--dry-run"], engine=MagicMock(),
                     settings=SimpleNamespace(environment=env, railway_environment_name=railway, model_dir="x"))

    def test_staging_and_local_are_allowed(self):
        sim = _sim()
        for env in ("staging", "development", "test", "local"):
            assert sim.check_environment(SimpleNamespace(environment=env, railway_environment_name="")) == env

    @pytest.mark.parametrize("url,target,staging", [
        ("postgresql://u@predictive-care-api-production-4b9ed00b.up.railway.app/db",
         "predictive-care-api-production-4b9ed00b.up.railway.app", "predictive-care-api-production-4b9ed00b.up.railway.app"),
        ("postgresql://u@db-production.example.com/db", "db-production.example.com", "db-production.example.com"),
        ("postgresql://u@abc.proxy.rlwy.net:5432/railway", "abc.proxy.rlwy.net", None),   # remote, not named
        ("postgresql://u@127.0.0.1:5467/ci", None, None),                                   # no --target-host
        ("postgresql://u@127.0.0.1:5467/ci", "localhost", None),                            # not the URL's host
        ("postgresql:///ci", "localhost", None),                                            # no host in the URL
    ])
    def test_refuses_hosts_off_the_allow_list(self, url, target, staging):
        sim = _sim()
        with pytest.raises(sim.RefusedHost):
            sim.check_database_host(url, target, staging)

    def test_local_and_named_staging_hosts_are_allowed(self):
        sim = _sim()
        assert sim.check_database_host("postgresql://ci@127.0.0.1:5467/ci", "127.0.0.1") == "127.0.0.1"
        assert sim.check_database_host("postgresql://ci@LOCALHOST/ci", "localhost") == "localhost"
        assert sim.check_database_host("postgresql://u@abc.proxy.rlwy.net:5432/railway", "abc.proxy.rlwy.net",
                                       "abc.proxy.rlwy.net") == "abc.proxy.rlwy.net"

    def test_unset_environment_and_a_remote_database_write_nothing(self):
        """A laptop with ENVIRONMENT unset (development) and DATABASE_URL at a remote host: refused before any read."""
        from sqlalchemy.engine import make_url

        sim = _sim()
        engine = MagicMock(url=make_url("postgresql://u:secret@prod-db.proxy.rlwy.net:5432/railway"))
        settings = SimpleNamespace(environment="development", railway_environment_name="", model_dir="x")
        with pytest.raises(sim.RefusedHost):
            sim.main(["--n", "5", "--target-host", "prod-db.proxy.rlwy.net"], engine=engine, settings=settings)
        engine.connect.assert_not_called()
        engine.begin.assert_not_called()

    def test_clinicians_override_disagreements_with_a_noisy_true_risk(self):
        sim = _sim()
        rng = np.random.default_rng(0)
        risk = rng.normal(2, 1, 2000)
        model = {"er_visit_30d": rng.uniform(0, 0.4, 2000)}
        rows = sim.simulate(np.arange(2000), risk, model, {"er_visit_30d": 0.15}, {"er_visit_30d": 0.1}, n=300)
        again = sim.simulate(np.arange(2000), risk, model, {"er_visit_30d": 0.15}, {"er_visit_30d": 0.1}, n=300)
        assert len(rows) == 300 and rows.equals(again)                          # seeded
        assert rows["clinician"].str.match(r"^sim-clinician-\d\d$").all()
        ids = rows.patient_id.astype(int)
        honest = np.corrcoef(rows.overridden_value, risk[ids])[0, 1]
        backwards = sim.simulate(np.arange(2000), risk, model, {"er_visit_30d": 0.15}, {"er_visit_30d": 0.1},
                                 n=300, adversarial=True)
        assert honest > 0.5 and np.corrcoef(backwards.overridden_value,
                                            risk[backwards.patient_id.astype(int)])[0, 1] < -0.5


@pytest.mark.postgres
def test_override_labels_and_simulated_rows_on_postgres(pg_db):
    """Real SQL: simulated rows are marked and add-only, and an outcome replaces the override once its window closes."""
    from sqlalchemy import text

    sim = _sim()
    pid = "00000000-0000-0000-0000-0000000000a1"
    with pg_db.sync.begin() as conn:
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, age) VALUES (:p, 'F', 'L', 70)"),
                     {"p": pid})
        for day, kind in (("2026-01-10", "office"), ("2026-08-21", "office")):
            conn.execute(text("INSERT INTO encounters (encounter_id, patient_id, encounter_date, encounter_type) "
                              "VALUES (gen_random_uuid(), :p, :d, :k)"), {"p": pid, "d": day, "k": kind})
    rows = pd.DataFrame({"patient_id": [pid] * 200, "prediction_type": ["er_visit_30d"] * 200,
                         "original_value": 0.1, "overridden_value": np.linspace(0.5, 0.9, 200),
                         "clinician": "sim-clinician-01"})
    created = datetime(2026, 8, 22, 12)
    assert sim.write(pg_db.sync, rows, "key1", created, {"seed": 1}) == 200
    assert sim.write(pg_db.sync, rows, "key1", created, {"seed": 1}) == 0          # same run key: nothing added
    stored = feedback.load_overrides(pg_db.sync)
    assert len(stored) == 200
    with pg_db.sync.connect() as conn:
        marks = conn.execute(text("SELECT DISTINCT clinician_username, LEFT(reason, 11) FROM hitl_actions")).all()
    assert marks == [("sim-clinician-01", "[simulated]")]

    labels, summary = feedback.load_override_labels(stored, engine=pg_db.sync)
    assert summary["serving_anchor"] == "2026-08-22" and summary["n_cases"] == 1
    assert set(labels["label_source"]) == {"override"}
    assert labels.set_index("label")["weight"][1] == pytest.approx(feedback.OVERRIDE_LABEL_WEIGHT * 0.9)

    # the data moves on past the 30-day window, with an ER visit in it: the outcome wins
    with pg_db.sync.begin() as conn:
        for day, kind in (("2026-09-01", "er"), ("2026-09-25", "office")):
            conn.execute(text("INSERT INTO encounters (encounter_id, patient_id, encounter_date, encounter_type) "
                              "VALUES (gen_random_uuid(), :p, :d, :k)"), {"p": pid, "d": day, "k": kind})
    labels, summary = feedback.load_override_labels(stored, engine=pg_db.sync)
    assert len(labels) == 1 and labels.iloc[0]["label_source"] == "outcome" and labels.iloc[0]["label"] == 1
    assert labels.iloc[0]["anchor"] == date(2026, 8, 22) and labels.iloc[0]["weight"] == 1.0
