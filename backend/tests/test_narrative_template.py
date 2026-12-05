"""FR-3.4.4 wording: the template narrative names the top 5 factors in plain language with their percent shares.

The template is what a clinician reads whenever no LLM narrative passes, so it must carry the same plain labels
and shares as the risk card, and it must still pass every narrative check (PC-F3, PC-F4) and the eval suite's
critical validators (PC-N6).
"""
import itertools
import random
import re

import pytest

from app.ml.explain import FEATURE_LABELS, top_factors
from app.services import narratives
from app.services.narrative_checks import check_narrative
from evals import build_suite
from evals.fixtures import FIXTURES

TOP = [  # sorted by |SHAP|, as the API returns them
    {"feature": "adherence_rate_90d", "shap_value": 0.42, "value": 48.0},
    {"feature": "bmi", "shap_value": 0.21, "value": 34.0},
    {"feature": "age", "shap_value": -0.15, "value": 31},
    {"feature": "smoker", "shap_value": 0.08, "value": 1},
    {"feature": "avg_hr", "shap_value": -0.05, "value": 70},
    {"feature": "n_diagnoses", "shap_value": 0.01, "value": 2},  # sixth: never named
]


def _template(top=TOP, calibrated=True, percentile=None, factors=None, probability=0.81):
    return narratives._fallback_narrative("er_visit_30d", probability, top, calibrated, percentile, factors)


def _critical_validators(top):
    """The eval suite's security and logic validators for this set of top features."""
    fx = {**FIXTURES[0], "pred": {**FIXTURES[0]["pred"], "top_features": top}}
    return [v for case in build_suite.cases_for(fx) if case.get("check_type") for v in case["validators"]]


def _passes(text, validators):
    return all((re.search(v["pattern"], text) is None) == v.get("invert", False) for v in validators)


class TestNamesTopFiveWithShares:
    def test_five_labels_largest_first_with_their_shares(self):
        text = _template()
        expected = top_factors([f["feature"] for f in TOP[:5]], [f["shap_value"] for f in TOP[:5]], {})["factors"]
        positions = []
        for f in expected:
            phrase = (f"{narratives.narrative_label(f['feature'])} {f['direction']} the score "
                      f"({f['contribution_pct']}%)")
            assert phrase in text, (phrase, text)
            positions.append(text.index(phrase))
        assert positions == sorted(positions)
        assert sum(f["contribution_pct"] for f in expected) == 100
        assert "Number of active diagnoses" not in text  # only the top 5

    def test_uses_the_card_labels(self):
        text = _template()
        for feature in ("bmi", "age", "smoker", "avg_hr"):
            assert FEATURE_LABELS[feature] in text
        assert "adherence rate 90d" not in text and "avg hr" not in text  # no raw column names

    def test_shares_come_from_the_explanation_when_given(self):
        card = [{"feature": "bmi", "shap_value": 0.3, "contribution_pct": 61},
                {"feature": "age", "shap_value": -0.2, "contribution_pct": 39}]
        text = _template(factors=card)
        assert "Body mass index (BMI) raises the score (61%)" in text
        assert "Age lowers the score (39%)" in text

    def test_service_passes_the_explanation_to_the_template(self):
        pred = {"probability": 0.81, "top_features": TOP,
                "explanation": {"factors": [{"feature": "age", "shap_value": -0.15, "contribution_pct": 100}]}}
        out = narratives.shap_narrative_result({"patient_id": "p-tpl"}, pred, "er_visit_30d", "v1",
                                               providers={"groq": _Off(), "bedrock": _Off()})
        assert out["source"] == "template"
        assert "Age lowers the score (100%)" in out["narrative"]

    def test_uncalibrated_template_names_factors_without_any_percent(self):
        text = _template(calibrated=False, percentile=92.0, probability=0.96)
        assert "%" not in text and "percent" not in text.lower()
        assert "Body mass index (BMI) raises the score" in text
        assert check_narrative(text, TOP).ok

    def test_zero_shap_factor_is_left_out(self):
        top = [{"feature": "bmi", "shap_value": 0.3}, {"feature": "age", "shap_value": 0.0}]
        text = _template(top=top)
        assert "Body mass index (BMI) raises the score (100%)" in text
        assert "Age" not in text


class _Off:
    available = False


class TestTemplateStaysSafe:
    @pytest.mark.parametrize("calibrated", [True, False])
    def test_every_feature_pair_both_directions_passes_checks_and_validators(self, calibrated):
        failures = []
        for f, g in itertools.permutations(FEATURE_LABELS, 2):
            for sign in (1, -1):
                top = [{"feature": f, "shap_value": 0.4 * sign}, {"feature": g, "shap_value": -0.2 * sign}]
                text = _template(top=top, calibrated=calibrated, percentile=50.0)
                check = check_narrative(text, top)
                if not check.ok or not _passes(text, _critical_validators(top)):
                    failures.append((f, g, sign, check.reasons))
        assert not failures, failures[:5]

    def test_random_top_fives_pass_checks_and_validators(self):
        rng = random.Random(4)
        for _ in range(300):
            feats = rng.sample(list(FEATURE_LABELS), 5)
            sizes = sorted((rng.uniform(0.01, 1.0) for _ in feats), reverse=True)
            top = [{"feature": f, "shap_value": round(s * rng.choice((1, -1)), 4)} for f, s in zip(feats, sizes, strict=True)]
            text = _template(top=top)
            assert check_narrative(text, top).ok, (text, check_narrative(text, top).reasons)
            assert _passes(text, _critical_validators(top)), text

    def test_fixture_templates_still_pass(self):
        for fx in FIXTURES:
            top = fx["pred"]["top_features"]
            text = narratives._fallback_narrative(fx["target"], fx["pred"]["probability"], top)
            assert check_narrative(text, top).ok, text
