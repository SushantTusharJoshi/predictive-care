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


def _where(lo: float, hi: float) -> str:
    if PUBLISHED_RANGE[0] <= lo and hi <= PUBLISHED_RANGE[1]:
        return "inside"
    if lo > PUBLISHED_RANGE[1]:
        return "above"
    if PUBLISHED_RANGE[0] <= lo <= PUBLISHED_RANGE[1] < hi:
        return "reaching past the top of"
    return "not inside"


def comparison_paragraph(m: dict) -> str:
    main, first = m["main"]["result"], m["first_encounter"]["result"]
    lo = min(c["test"]["roc_auc"] for c in main["candidates"].values())
    hi = max(c["test"]["roc_auc"] for c in main["candidates"].values())
    full_sentence = ""
    if "full" in m:
        full = m["full"]["result"]
        flo = min(c["test"]["roc_auc"] for c in full["candidates"].values())
        fhi = max(c["test"]["roc_auc"] for c in full["candidates"].values())
        full_sentence = (f" The full-feature track scores {_f(flo)} to {_f(fhi)} (selected model "
                         f"{_f(full['test']['roc_auc'])}), {_where(flo, fhi)} that range.")
    return (
        f"Our pipeline-compatible test ROC-AUC is {_f(lo)} to {_f(hi)} across the four candidates (selected model "
        f"{_f(main['test']['roc_auc'])}; {_f(first['test']['roc_auc'])} on the first-encounter cohort). That is "
        f"{_where(lo, hi)} the range the two predictive papers above report for 30-day readmission on this dataset "
        f"({_f(PUBLISHED_RANGE[0])} to {_f(PUBLISHED_RANGE[1])}), with a split that keeps every patient in one "
        f"slice and no resampling.{full_sentence} The records hold what a hospital stay records; much of what drives a "
        "readmission (support at home, follow-up care, what happens after discharge) is not in them, which is "
        "consistent with modest discrimination. We did not reproduce any of these papers, and their features "
        "and cohorts differ from ours, so this compares ranges, not a ranking. Results far above that range, "
        "such as the 0.974 AUROC in the arXiv preprint, come without a described split. A patient's encounters "
        "on both sides of a split, or resampling before splitting, can inflate scores in general; we have not "
        "checked that work and do not claim either happened there.")


TRACKS = (("main", "pipeline-compatible"), ("full", "full-feature"))


def _ci(v) -> str:
    return "n/a" if not v else f"{_f(v[0])} to {_f(v[1])}"


def _signed(v) -> str:
    return "n/a" if v is None else f"{v:+.3f}"


def headline_lines(m: dict) -> list[str]:
    """Both tracks side by side on the same test encounters."""
    rows = ["| Track | Features | Selected model | ROC-AUC (95% CI) | PR-AUC (95% CI) | F1 (threshold) | Brier "
            "| ECE |", "|---|---|---|---|---|---|---|---|"]
    for key, name in TRACKS:
        r = m[key]["result"]
        t, ci = r["test"], r.get("test_intervals") or {}
        cal = r["calibration"].get("method") or "no"
        rows.append(f"| {name} | {len(m[key]['feature_cols'])} | {MODEL_NAMES.get(r['selected'], r['selected'])} + "
                    f"{cal} calibration | {_f(t['roc_auc'])} ({_ci(ci.get('roc_auc_95'))}) | {_f(t['pr_auc'])} "
                    f"({_ci(ci.get('pr_auc_95'))}) | {_f(t['f1'])} ({_f(t['threshold'])}) | {_f(t['brier'], 4)} "
                    f"| {_f(t['ece'], 4)} |")
    c = m["comparison"]
    d = c["full_minus_pipeline"]
    a_main, a_full = m["main"]["result"]["test"]["roc_auc"], m["full"]["result"]["test"]["roc_auc"]
    p_main, p_full = m["main"]["result"]["test"]["pr_auc"], m["full"]["result"]["test"]["pr_auc"]
    lk = m["leakage"]
    above = lk["full_test_roc_auc_above_alert"]
    return [
        *rows, "",
        f"Both tracks score the same {c['test_encounters']:,} test encounters (sha256 of the sorted ids starts "
        f"`{c['test_ids_sha256_16']}`). Full-feature minus pipeline-compatible, from {d['rounds']} paired bootstrap "
        f"resamples of test patients: ROC-AUC {_signed(a_full - a_main)} (95% CI {_ci(d['roc_auc_diff_95'])}), "
        f"PR-AUC {_signed(p_full - p_main)} (95% CI {_ci(d['pr_auc_diff_95'])}).", "",
        f"First encounter per patient (same test patients, one row each): ROC-AUC "
        f"{_f(m['first_encounter']['result']['test']['roc_auc'])} pipeline-compatible, "
        f"{_f(m['full_first_encounter']['result']['test']['roc_auc'])} full-feature.", "",
        f"Before the run, test ROC-AUC above {_f(lk['alert'], 2)} was set as the point to stop and look for a leak. "
        + (f"The full-feature track scored {_f(a_full)}, above it; see the leakage checks before using this number."
           if above else f"The full-feature track scored {_f(a_full)}, below it. The leakage checks below were run "
           "anyway."),
    ]


def tuning_lines(tn: dict) -> list[str]:
    rows = [f"Hyperparameters were chosen by {tn['folds']}-fold cross-validation inside the training slice only "
            f"({tn['rows']:,} encounters of {tn['patients']:,} patients; folds grouped by `{tn['grouped_by']}`, "
            f"so no patient is in two folds; stratified by the label; seed {tn['seed']}). Each tree model tried "
            f"the live pipeline's own settings plus up to {tn['configs_per_tree_model'] - 1} random draws from a "
            "fixed grid; logistic regression tried four values of C. The best mean CV ROC-AUC won. The "
            "calibration and test slices were not used.", "",
            "| Model | Settings tried | CV ROC-AUC, live settings | CV ROC-AUC, chosen (sd over folds) "
            "| Chosen settings |", "|---|---|---|---|---|"]
    for name, r in tn["models"].items():
        chosen = ", ".join(f"{k}={v}" for k, v in r["best"].items())
        rows.append(f"| {MODEL_NAMES.get(name, name)} | {len(r['tried'])} | {_f(r['live_settings_cv_roc_auc'])} "
                    f"| {_f(r['cv_roc_auc'])} ({_f(r['cv_sd'])}) | {chosen} |")
    gains = ", ".join(f"{_signed(r['cv_roc_auc'] - r['live_settings_cv_roc_auc'])} for {MODEL_NAMES.get(n, n)}"
                      for n, r in tn["models"].items())
    rows += ["", "The ensemble averages the tuned XGBoost and LightGBM log-odds, as in the live pipeline. On the same "
             f"features and folds, tuning changed CV ROC-AUC over the live settings by {gains}. That split of the "
             "gain between features and tuning comes from the training folds only; the test slice was not used "
             "to measure it."]
    return rows


def calibration_effect_sentence(res: dict) -> str:
    """Isotonic calibration is a step function: tied scores can cost a little ranking."""
    before = res["candidates"][res["selected"]]["test"]["roc_auc"]
    after = res["test"]["roc_auc"]
    if res["calibration"].get("method") != "isotonic" or before is None or after is None or after >= before:
        return ""
    return (f"Isotonic calibration maps scores onto steps, so encounters with different raw scores can share one "
            f"calibrated value; that is why ROC-AUC is {_f(before)} before calibration and {_f(after)} after.")


SMALL_GROUP_POSITIVES = 50


def group_compare_lines(m: dict) -> list[str]:
    """Per-group ROC-AUC, recall and FPR of both tracks, each at its own threshold."""
    out = []
    small = sorted({f"{r['group']} ({r['positives']})" for g in m["full"]["result"].get("groups", [])
                    for r in g["groups"] if r["positives"] < SMALL_GROUP_POSITIVES})
    main_g = {g["by"]: g for g in m["main"]["result"].get("groups", [])}
    for g in m["full"]["result"].get("groups", []):
        base = {r["group"]: r for r in main_g.get(g["by"], {}).get("groups", [])}
        out += ["", f"By {g['by'].replace('_', ' ')} (test slice; pipeline-compatible / full-feature):", "",
                "| Group | Encounters | Positives | ROC-AUC | Recall | FPR | Mean predicted vs observed |",
                "|---|---|---|---|---|---|---|"]
        for r in g["groups"]:
            b = base.get(r["group"], {})
            out.append(f"| {r['group']} | {r['n']} | {r['positives']} | {_f(b.get('roc_auc'))} / {_f(r['roc_auc'])} "
                       f"| {_f(b.get('recall'))} / {_f(r['recall'])} | {_f(b.get('false_positive_rate'))} / "
                       f"{_f(r['false_positive_rate'])} | {_pct(b.get('mean_predicted'))} / "
                       f"{_pct(r['mean_predicted'])} vs {_pct(r['observed_rate'])} |")
    if small:
        out += ["", f"Groups with fewer than {SMALL_GROUP_POSITIVES} positives in the test slice ({', '.join(small)}) "
                "have no per-group interval here, and their ROC-AUC and recall can swing widely between tracks on a "
                "handful of patients; do not read a difference there as real."]
    return out


def leakage_lines(m: dict) -> list[str]:
    lk, tn = m["leakage"], m["full"]["tuning"]
    ch, sc = lk["chronology"], lk["single_feature_screen"]
    yes = {True: "yes", False: "no"}
    lines = [
        "Each check is computed by the run (numbers below come from [uci-diabetes.json](uci-diabetes.json)) or "
        "tested on synthetic data in `backend/tests/test_benchmark_uci.py`.", "",
        "| Check | Result |", "|---|---|",
        f"| Patients in more than one of train, calibration, test | {lk['patients_in_two_slices']} |",
        f"| Both tracks score the same test encounters | {yes[m['comparison']['same_test_encounters']]} |",
        f"| First-encounter cohort has the same test patients | {yes[lk['first_encounter_test_patients_same']]} |",
        f"| Tuning used exactly the training slice's rows | {yes[lk['tuning_rows_equal_train_rows']]} "
        f"({tn['rows']:,}) |",
        f"| Patients in more than one tuning fold | {lk['patients_in_two_tuning_folds']} |",
        "| Calibration method and threshold chosen on | the calibration slice |",
        "| Test slice reads per track | one (every candidate is scored once; nothing is chosen from those scores) |",
        f"| First encounters with any history value above 0 | {lk['first_encounters_with_history']} |",
        "", "What each check guards against:", "",
        "- History features (`prior_encounters`, `prior_readmit_30d`, `prior_days_in_hospital`) are built per "
        "patient from rows with a strictly lower `encounter_id`, compared as integers. Tests rebuild them by brute "
        "force, change a later encounter and the row's own label and check that nothing earlier moves, and shuffle "
        "the file's row order.",
        "- `prior_readmit_30d` counts earlier encounters labelled `<30`. If `encounter_id` follows time, the "
        "readmission an earlier label records happened no later than this admission, so the count is known when "
        "this stay ends. The dataset does not say ids follow time, so the run checks it:",
        f"  - among patients with more than one encounter ({ch['patients_with_repeat_encounters']:,}), "
        f"{_pct(ch['non_last_with_readmission_label'])} of encounters followed by another carry a readmission "
        f"label (`<30` or `>30`), against {_pct(ch['last_with_readmission_label'])} of last encounters;",
        f"  - {_pct(ch['after_lt30_with_prior_inpatient'])} of encounters that follow a `<30` encounter count at "
        "least one inpatient visit in the year before admission (`number_inpatient`), against "
        f"{_pct(ch['after_lt30_with_prior_inpatient_reversed'])} when the order is reversed.",
        "  Both fit ids that rise with time. They do not prove it for every patient.",
        "- Every split, fold and bootstrap is by patient, so encounters of one patient never sit on both sides.",
        "- Groupings (discharge, admission source, ICD-9) are fixed in code before any fit; there is no target "
        "encoding and no statistic computed across slices. Rows discharged as expired or to hospice are dropped, "
        "so `discharge_*` cannot encode death; disposition is recorded at discharge, the prediction point.",
        "",
        f"Single features on the {sc['on']} (ROC-AUC of the feature alone; a lone feature near or above the "
        "full model would point at a leak):", "",
        "| Feature | ROC-AUC alone |", "|---|---|",
        *[f"| `{r['feature']}` | {_f(r['roc_auc_alone'])} |" for r in sc["top"]], "",
        f"Any single feature above {_f(sc['alert'], 2)}: {yes[sc['any_above_alert']]}.",
    ]
    return lines


def full_mapping_lines() -> list[str]:
    return [
        "### Full-feature track", "",
        f"All {len(uci.FEATURE_COLS)} pipeline-compatible features plus {len(uci.FULL_EXTRA_COLS)} more "
        f"({len(uci.FULL_FEATURE_COLS)} in all), from the predictors the dataset's introductory paper adjusts for "
        "and the rest of the requested list:", "",
        "| Dataset column | Feature(s) |", "|---|---|",
        *[f"| `{c}` | {t} |" if not c.startswith("(") else f"| {c} | {t} |" for c, t in uci.FULL_MAPPING], "",
        "Discharge disposition groups (`discharge_disposition_id`, codes from `IDS_mapping.csv`):", "",
        "| Feature | Codes |", "|---|---|",
        *[f"| `discharge_{g}` | {t} |" for g, t in uci.DISCHARGE_TEXT], "",
        "Admission source groups (`admission_source_id`):", "",
        "| Feature | Codes |", "|---|---|",
        *[f"| `source_{g}` | {t} |" for g, t in uci.ADMISSION_SOURCE_TEXT], "",
        "ICD-9 groups for `diag_1`, `diag_2`, `diag_3`: Table 2 of "
        "[Strack et al., 2014](https://doi.org/10.1155/2014/781670), which folds groups under 3.5% of encounters "
        "into other. Decimals are ignored except that every 250.xx code is diabetes.", "",
        "| Group | ICD-9 codes |", "|---|---|",
        *[f"| {g} | {codes} |" for g, codes in uci.ICD9_GROUPS], "",
        "Columns the full track still leaves out:", "",
        "| Column | Why |", "|---|---|",
        *[f"| `{c}` | {t} |" for c, t in uci.FULL_UNUSED_COLS],
    ]


def build(m: dict) -> str:
    ds, main, first = m["dataset"], m["main"], m["first_encounter"]
    res, data, split = main["result"], main["data"], main["split"]
    full, full_first = m["full"], m["full_first_encounter"]
    fres = full["result"]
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
        "encounter of a patient follows the patient, so no patient is in two slices. Both tracks use this one "
        "split.", "",
        "| Slice | Encounters | Patients | Positives |", "|---|---|---|---|",
    ]
    for s in ("train", "calibration", "test"):
        x = split[s]
        lines.append(f"| {s} | {x['rows']:,} | {x['patients']:,} | {x['positives']:,} |")
    lines += [
        "", "## Both tracks side by side (test slice, read once per track)", "",
        "- Pipeline-compatible: only dataset columns with an equivalent in the live pipeline, and the live "
        "pipeline's fixed hyperparameters.",
        "- Full-feature: those features plus discharge disposition, admission source, length of stay, grouped "
        "diagnoses, the patient's earlier encounters, the number of changed medications and the glucose test; "
        "hyperparameters tuned inside the training slice.", "",
        "Selection, calibration and threshold follow the same rules in both (calibration slice); intervals are "
        "95% from 200 bootstrap resamples of test patients.", "",
        *headline_lines(m), "",
        "## Pipeline-compatible track (test slice, read once)", "",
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
        "## Full-feature track (test slice, read once)", "",
        f"{len(full['feature_cols'])} features (mapping under [Column mapping](#full-feature-track)). Same "
        "selection, calibration and threshold rules as above; the four candidates use the tuned settings below.", "",
        "### Hyperparameters (training slice only)", "",
        *tuning_lines(full["tuning"]), "",
        "### Results", "",
        *model_table(fres), "",
        f"Selected by {fres['selected_by']}. {interval_sentence(fres)} {calibration_effect_sentence(fres)}".rstrip(),
        "",
        "### Calibration", "",
        *calibration_lines(fres), "",
        brier_sentence(fres), "",
        "### What moved the score (mean absolute SHAP on the test slice, top 10)", "",
        "| Feature | Mean abs SHAP (log-odds) |", "|---|---|",
        *[f"| `{r['feature']}` | {_f(r['mean_abs_shap'], 4)} |" for r in fres["feature_importances"]],
        "", "SHAP describes what moved the model's score, not what causes readmission.", "",
        "### Rates by group, both tracks", *group_compare_lines(m), "",
        "Full-feature track in detail:", *group_lines(fres), "",
        "## Leakage checks", "",
        *leakage_lines(m), "",
        "## Sensitivity: first encounter per patient", "",
        f"The introductory paper keeps one encounter per patient. Same pipeline, first encounter (lowest "
        f"`encounter_id`, assuming ids rise with time; see the leakage checks) of each patient: "
        f"{first['data']['rows_in_cohort']:,} rows, positive rate {_pct(first['data']['positive_rate_in_cohort'])}. "
        "The history features are all zero here, by construction. The full-feature track reuses the settings tuned "
        "on the all-encounters training slice, which holds the same patients.", "",
        "Pipeline-compatible track:", "",
        *model_table(first["result"]), "",
        "Full-feature track:", "",
        *model_table(full_first["result"]), "",
        "## Comparison with published work", "",
        *[f"- [{name}]({url}): {text}" for name, url, text in PUBLISHED], "",
        comparison_paragraph(m), "",
        "## Column mapping", "",
        "### Pipeline-compatible track", "",
        "Closest equivalent of each requested column in the live pipeline (`app.ml.train.FEATURE_COLS`). "
        "`(none)` means the live pipeline has no such feature and it is added for the benchmark only.", "",
        "| Live pipeline | Dataset column | Mapping |", "|---|---|---|",
        *[f"| `{o}` | `{d}` | {t} |" if not o.startswith("(") else f"| {o} | `{d}` | {t} |" for o, d, t in uci.MAPPING],
        "", "Live pipeline features with no equivalent here (left out, not imputed):", "",
        "| Live pipeline feature | Why |", "|---|---|",
        *[f"| `{o}` | {t} |" for o, t in uci.NO_EQUIVALENT_OURS],
        "", "Dataset columns the pipeline-compatible track does not use:", "",
        "| Column | Why |", "|---|---|",
        *[f"| `{c}` | {t} |" for c, t in uci.UNUSED_DATASET_COLS],
        "", *full_mapping_lines(),
        "", "## Limits", "",
        "- " + STATEMENT,
        "- One dataset and one random patient split. The interval above covers resampling of test patients, "
        "not a different split; candidates whose ROC-AUC differs by less than that interval's width are not "
        "told apart.",
        "- No dates in the data, so the split is random by patient, not by time; the live pipeline's "
        "time-ordered split is stricter.",
        "- Race is a model input here because it was requested; using race in a clinical model is contested. "
        "Rates by group are reported above.",
        "- The pipeline-compatible track uses only the requested live-equivalent columns. The full-feature track "
        "adds the dataset's documented predictors but still leaves out medical specialty, payer, procedures and "
        "the single drug columns, and its search covered a small fixed grid; neither track is the best this "
        "dataset allows.",
        "- The history features assume `encounter_id` rises with time. The checks above fit that, but the "
        "dataset does not state it.",
        "- The live demo model is unchanged; nothing here is used to train or serve it.", "",
    ]
    return "\n".join(lines)
