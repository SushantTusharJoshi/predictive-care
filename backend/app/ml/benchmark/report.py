"""Build docs/benchmark/uci-diabetes.md from the metrics dict written by the benchmark run."""
from __future__ import annotations

from app.ml.benchmark import uci_diabetes as uci

MODEL_NAMES = {"logreg": "logistic regression", "xgboost": "XGBoost", "lightgbm": "LightGBM",
               "ensemble": "ensemble (XGBoost + LightGBM)"}

STATEMENT = ("This shows the pipeline on real de-identified data; it does not show clinical value. "
             "The data are hospital records from 1999 to 2008, the model was never tested prospectively or "
             "outside this dataset, and no clinician reviewed its output.")

# Published results, each checked against the linked paper on 2026-11-28.
PUBLISHED = [
    ("Strack et al., 2014, BioMed Research International (the dataset's introductory paper)",
     "https://doi.org/10.1155/2014/781670",
     "Inferential logistic regression on the first encounter per patient after removing discharges to hospice "
     "or death (69,984 encounters). It reports coefficients and adjusted readmission rates, no ROC-AUC."),
    ("Shang et al., 2021, BMC Medical Informatics and Decision Making 21(Suppl 2):57",
     "https://doi.org/10.1186/s12911-021-01423-y",
     "Average AUC 0.619 to 0.661 for readmission within 30 days (random forest, naive Bayes, tree ensemble; "
     "80/20 split, the training set over- or down-sampled). The paper does not say the split kept a "
     "patient's encounters together."),
    ("Emi-Johnson and Nkrumah, 2025, Cureus 17(4):e82437",
     "https://doi.org/10.7759/cureus.82437",
     "Test ROC-AUC 0.579 (neural network) to 0.667 (XGBoost), logistic regression 0.642, on 101,766 "
     "records with a stratified 80/20 split, not described as patient-level."),
    ("Sarthak, Shukla and Tripathi, 2020, arXiv:2002.11215 (EmbPred30)",
     "https://arxiv.org/abs/2002.11215",
     "AUROC 0.974 on data from the same 130 hospitals. The abstract does not describe how the data were "
     "split or whether a patient's encounters could fall on both sides."),
]


def _f(v, d=3):
    return "n/a" if v is None else f"{v:.{d}f}"


def _pct(v):
    return "n/a" if v is None else f"{100 * v:.1f}%"


def dataset_block() -> dict:
    return {"name": "Diabetes 130-US Hospitals for Years 1999-2008", "uci_id": 296, "citation": uci.CITATION,
            "page": uci.DATASET_PAGE, "license": uci.LICENSE, "url": uci.URL, "sha256": uci.ARCHIVE_SHA256,
            "bytes": uci.ARCHIVE_BYTES}


def model_table(res: dict) -> list[str]:
    rows = ["| Model | ROC-AUC | PR-AUC | F1 at chosen threshold | Threshold | Precision | Recall | Brier |",
            "|---|---|---|---|---|---|---|---|"]
    for name, c in res["candidates"].items():
        t = c["test"]
        rows.append(f"| {MODEL_NAMES.get(name, name)}, uncalibrated | {_f(t['roc_auc'])} | {_f(t['pr_auc'])} "
                    f"| {_f(t['f1'])} | {_f(t['threshold'])} | {_f(t['precision'])} | {_f(t['recall'])} "
                    f"| {_f(t['brier'])} |")
    t = res["test"]
    cal = res["calibration"].get("method") or "no"
    rows.append(f"| selected: {MODEL_NAMES.get(res['selected'], res['selected'])} + {cal} calibration "
                f"| {_f(t['roc_auc'])} | {_f(t['pr_auc'])} | {_f(t['f1'])} | {_f(t['threshold'])} "
                f"| {_f(t['precision'])} | {_f(t['recall'])} | {_f(t['brier'])} |")
    return rows


def calibration_lines(res: dict) -> list[str]:
    t, c = res["test"], res["calibration"]
    how = c.get("method") or f"skipped ({c.get('reason')})"
    lines = ["| Calibration | Brier before | Brier after | Brier of the base rate | ECE before | ECE after "
             "| Calibrated metrics claimed |",
             "|---|---|---|---|---|---|---|",
             f"| {how} | {_f(t['brier_uncalibrated'], 4)} | {_f(t['brier'], 4)} | {_f(t.get('brier_base_rate'), 4)} "
             f"| {_f(t['ece_uncalibrated'], 4)} | {_f(t['ece'], 4)} | {'yes' if t['calibrated_metrics_valid'] else 'no'} |",
             "", "Reliability on the test slice (equal-width bins of the predicted probability):", "",
             "| Bin | Encounters | Mean predicted | Observed rate |", "|---|---|---|---|"]
    lines += [f"| {r['bin']} | {r['n']} | {_f(r['mean_predicted'])} | {_f(r['observed_rate'])} |"
              for r in t["reliability"]]
    return lines


def interval_sentence(res: dict) -> str:
    ci = res.get("test_intervals") or {}
    if not ci.get("roc_auc_95"):
        return ""
    a, p = ci["roc_auc_95"], ci["pr_auc_95"]
    return (f"Selected model, 95% interval from {ci['rounds']} bootstrap resamples of test patients: ROC-AUC "
            f"{_f(a[0])} to {_f(a[1])}, PR-AUC {_f(p[0])} to {_f(p[1])}.")


def brier_sentence(res: dict) -> str:
    t = res["test"]
    if t.get("brier_base_rate") is None:
        return ""
    return (f"For scale: always predicting the training positive rate scores Brier {_f(t['brier_base_rate'], 4)} on "
            f"the test slice; the calibrated model scores {_f(t['brier'], 4)}. The tree models' raw scores are "
            "pushed up by class weighting (`scale_pos_weight`), which is why their uncalibrated Brier is high and "
            "calibration matters.")


def group_lines(res: dict) -> list[str]:
    out = []
    for g in res.get("groups", []):
        out += ["", f"By {g['by'].replace('_', ' ')} (test slice, threshold {_f(g['threshold'])}; a group needs "
                f"{g['min_positives_for_rates']} positives and negatives before its rates are compared):", "",
                "| Group | Encounters | Positives | Observed rate | Mean predicted | Flagged | Recall | FPR "
                "| ROC-AUC | Enough data |",
                "|---|---|---|---|---|---|---|---|---|---|"]
        out += [f"| {r['group']} | {r['n']} | {r['positives']} | {_pct(r['observed_rate'])} | "
                f"{_pct(r['mean_predicted'])} | {_pct(r['flagged_rate'])} | {_f(r['recall'])} "
                f"| {_f(r['false_positive_rate'])} | {_f(r['roc_auc'])} | {'yes' if r['enough_data'] else 'no'} |"
                for r in g["groups"]]
    return out


PUBLISHED_RANGE = (0.579, 0.667)   # lowest and highest test AUC in the two predictive papers above


def comparison_paragraph(m: dict) -> str:
    main, first = m["main"]["result"], m["first_encounter"]["result"]
    lo = min(c["test"]["roc_auc"] for c in main["candidates"].values())
    hi = max(c["test"]["roc_auc"] for c in main["candidates"].values())
    inside = PUBLISHED_RANGE[0] <= lo and hi <= PUBLISHED_RANGE[1]
    where = ("inside" if inside else "not inside")
    return (
        f"Our test ROC-AUC is {_f(lo)} to {_f(hi)} across the four candidates (selected model "
        f"{_f(main['test']['roc_auc'])}; {_f(first['test']['roc_auc'])} on the first-encounter cohort). That is "
        f"{where} the range the two predictive papers above report for 30-day readmission on this dataset "
        f"({_f(PUBLISHED_RANGE[0])} to {_f(PUBLISHED_RANGE[1])}), with a split that keeps every patient in one "
        "slice and no resampling. The records hold what a hospital stay records; much of what drives a "
        "readmission (support at home, follow-up care, what happens after discharge) is not in them, which is "
        "consistent with modest discrimination. We did not reproduce any of these papers, and their features "
        "and cohorts differ from ours, so this compares ranges, not a ranking. Results far above that range, "
        "such as the 0.974 AUROC in the arXiv preprint, come without a described split. A patient's encounters "
        "on both sides of a split, or resampling before splitting, can inflate scores in general; we have not "
        "checked that work and do not claim either happened there.")


def build(m: dict) -> str:
    ds, main, first = m["dataset"], m["main"], m["first_encounter"]
    res, data, split = main["result"], main["data"], main["split"]
    lines = [
        "# Real-data benchmark: UCI Diabetes 130-US Hospitals (1999-2008)", "",
        f"> {STATEMENT}", "",
        "Generated by `python -I backend/scripts/uci_diabetes.py run --data DATA_DIR` from "
        "[uci-diabetes.json](uci-diabetes.json). Edit the generator "
        "(`backend/app/ml/benchmark/report.py`), not this file.", "",
        "## Dataset", "",
        f"- {ds['citation']}",
        f"- Page: {ds['page']}",
        f"- License: {ds['license']}. The data are not stored in this repository; the fetch command downloads them.",
        f"- Archive: {ds['url']}, {ds['bytes']:,} bytes, sha256 `{ds['sha256']}`. The fetch command refuses "
        "any other file.",
        "- De-identified encounters of patients with diabetes at 130 US hospitals, 1999 to 2008; each row is "
        "one inpatient stay of 1 to 14 days.", "",
        "Reproduce (keep `DATA_DIR` outside the repository; `-I` keeps the current directory off the import "
        "path):", "",
        "```bash",
        "python -I backend/scripts/uci_diabetes.py fetch --dest DATA_DIR   # download, verify sha256, extract",
        "python -I backend/scripts/uci_diabetes.py run --data DATA_DIR     # train, rewrite this page",
        "```", "",
        "## Cohort and label", "",
        f"- Rows in the file: {data['rows_raw']:,}. Dropped: {data['dropped_expired_or_hospice']:,} discharged as "
        f"expired or to hospice (the label is undefined), {data['dropped_unknown_gender']} with gender "
        "`Unknown/Invalid`.",
        f"- Rows used: {data['rows_used']:,} encounters of {data['patients']:,} patients.",
        f"- Label: `readmitted == \"<30\"` (readmitted within 30 days of discharge) is positive; `>30` and `NO` "
        f"are negative. Positives: {data['positives']:,}, positive rate {_pct(data['positive_rate'])}.",
        "- Prediction point: discharge. Every feature is recorded during the stay or counts visits in the year "
        "before it.", "",
        "## Split", "",
        "The file has no dates, so the live pipeline's time-ordered split cannot be used. Instead, unique "
        f"`patient_nbr` values are shuffled with seed {split['seed']} and cut "
        f"{'/'.join(str(int(f * 100)) for f in split['fractions'])} into train, calibration and test; every "
        "encounter of a patient follows the patient, so no patient is in two slices.", "",
        "| Slice | Encounters | Patients | Positives |", "|---|---|---|---|",
    ]
    for s in ("train", "calibration", "test"):
        x = split[s]
        lines.append(f"| {s} | {x['rows']:,} | {x['patients']:,} | {x['positives']:,} |")
    lines += [
        "", "## Results (test slice, read once)", "",
        "Same machinery as the live demo (`app.ml.train`): four candidates fitted on train; the model chosen by "
        "ROC-AUC on the calibration slice, calibration chosen there by 5-fold CV Brier, and the decision "
        "threshold set there to maximise F1. Each uncalibrated row uses its own threshold from the calibration "
        "slice. F1 is at that threshold, not at 0.5.", "",
        *model_table(res), "",
        f"Selected by {res['selected_by']}. Positive rate on the test slice: {_pct(res['positive_rate']['test'])}, "
        f"so a model with no skill has PR-AUC about {_f(res['positive_rate']['test'])}. {interval_sentence(res)}", "",
        "### Calibration", "",
        *calibration_lines(res), "",
        brier_sentence(res), "",
        "### What moved the score (mean absolute SHAP on the test slice, top 10)", "",
        "| Feature | Mean abs SHAP (log-odds) |", "|---|---|",
        *[f"| `{r['feature']}` | {_f(r['mean_abs_shap'], 4)} |" for r in res["feature_importances"]],
        "", "SHAP describes what moved the model's score, not what causes readmission.", "",
        "### Rates by group", *group_lines(res), "",
        "### Sensitivity: first encounter per patient", "",
        f"The introductory paper keeps one encounter per patient. Same pipeline, first encounter (lowest "
        f"`encounter_id`, assuming ids rise with time; the dataset does not say) of each patient: "
        f"{first['data']['rows_in_cohort']:,} rows, positive rate {_pct(first['data']['positive_rate_in_cohort'])}.",
        "", *model_table(first["result"]), "",
        "## Comparison with published work", "",
        *[f"- [{name}]({url}): {text}" for name, url, text in PUBLISHED], "",
        comparison_paragraph(m), "",
        "## Column mapping", "",
        "Closest equivalent of each requested column in the live pipeline (`app.ml.train.FEATURE_COLS`). "
        "`(none)` means the live pipeline has no such feature and it is added for the benchmark only.", "",
        "| Live pipeline | Dataset column | Mapping |", "|---|---|---|",
        *[f"| `{o}` | `{d}` | {t} |" if not o.startswith("(") else f"| {o} | `{d}` | {t} |" for o, d, t in uci.MAPPING],
        "", "Live pipeline features with no equivalent here (left out, not imputed):", "",
        "| Live pipeline feature | Why |", "|---|---|",
        *[f"| `{o}` | {t} |" for o, t in uci.NO_EQUIVALENT_OURS],
        "", "Dataset columns not used:", "",
        "| Column | Why |", "|---|---|",
        *[f"| `{c}` | {t} |" for c, t in uci.UNUSED_DATASET_COLS],
        "", "## Limits", "",
        "- " + STATEMENT,
        "- One dataset and one random patient split. The interval above covers resampling of test patients, "
        "not a different split; candidates whose ROC-AUC differs by less than that interval's width are not "
        "told apart.",
        "- No dates in the data, so the split is random by patient, not by time; the live pipeline's "
        "time-ordered split is stricter.",
        "- Race is a model input here because it was requested; using race in a clinical model is contested. "
        "Rates by group are reported above.",
        "- Only the requested columns are used. Diagnosis codes, length of stay, admission source and the "
        "single drug columns are left out, so these numbers may not be the best this dataset allows.",
        "- The live demo model is unchanged; nothing here is used to train or serve it.", "",
    ]
    return "\n".join(lines)
