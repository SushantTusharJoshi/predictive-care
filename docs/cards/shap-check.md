# Card: SHAP check on LLM narratives

Code: `check_shap` in [backend/app/services/narrative_checks.py](../../backend/app/services/narrative_checks.py).
Tests: `TestShapCheck` in [backend/tests/test_narratives.py](../../backend/tests/test_narratives.py), and the eval suite in [backend/evals/](../../backend/evals/).

## The question

"The LLM says BMI lowers risk but SHAP says it raises it. How do you catch that before a clinician reads it?"

## How to catch it in an interview

Listen for: hallucination, faithfulness, explanation, grounding. Treat the SHAP output as ground truth and check
every claim the text makes against it; when unsure, show the template.

## Flowchart

```mermaid
flowchart TD
    A[STEP: rank the top 5 features by absolute SHAP] --> O[STEP: reject out-of-model terms such as HbA1c]
    O --> L[LOOP: each clause]
    L --> D{DECISION: named direction equals SHAP sign?}
    D -->|no| F[add a reason]
    D -->|yes| L
    L --> S{DECISION: named in SHAP size order?}
    S --> R[RETURN: ok if no reasons]
```

## Slips (what this change fixed)

- Before: the Groq text went straight to the page.
- "Lower adherence" is a value, not a direction; only direction cues count as a claim: verbs (raises, lowers, reduces) and phrases such as "more likely" or
  "higher risk".
- A segment (a feature and the words up to the next feature) that says both raises and lowers cannot be verified,
  so it fails rather than guessing.
- The first live Groq run in CI (2026-11-27) wrote "X lowers the score, Y lowers the score, Z raises the score" in
  one clause; reading direction per clause rejected two faithful narratives. Direction is now bound per feature
  segment, and those three narratives are regression tests.

## Interviewer questions and how the code answers

| Question | Answer in the code |
|---|---|
| What if the LLM names a feature outside the top 5? | "not in the top 5 SHAP features" reason; the template is shown. |
| Is a regex check enough? | It is strict and explainable; the prompt also asks for one factor per clause, largest first, so faithful text passes. |
| What does the clinician see on failure? | `_fallback_narrative`, built from the same SHAP list, which passes its own check (tested). |

## Twists

- Check numbers too: a stated probability must match the model's to the percent.
- Use an LLM judge as a second opinion, measured against human labels first.
