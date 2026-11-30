# Prescription image rules (stage B1)

Synthetic data only. The images, names, prescribers and IDs come from the generator in
`backend/app/data/prescriptions/` (see `data/prescriptions/README.md`); nothing here describes a real person.

## Pipeline

`backend/app/ml/rx/`:

| Module | What it does | Needs |
|---|---|---|
| `dataset.py` | Seeded train / val / test split (default 3000 images: 2100 / 450 / 450) in `$TMPDIR/predictive-care-rx`, never committed | Pillow, numpy |
| `extract.py` | Preprocess (red-channel grayscale, 3x3 median, deskew by projection profile, Otsu threshold), Tesseract (`--psm 4`), then `parse_fields` | Pillow, numpy, pytesseract, `tesseract` |
| `rules.py` | `classify_rules(fields) -> (label, reasons)` | nothing (pure Python) |
| `evaluate.py` | Per-field exact match, per-class precision / recall / F1, confusion matrix, robustness slices; markdown report | as `extract.py` for a full run |

The split is built from chunks of 30 labels, chunk `k` being `build_labels(seed + k, 30)` from the generator, so each
chunk keeps its 16 valid, 8 needs_clarification, 3 unsafe_dose and 3 expired images and every render variation. Whole
chunks go to one split, so no image is in two splits.

```bash
cd backend
pip install -r requirements.txt -r app/ml/rx/requirements.txt   # plus tesseract-ocr from the OS package manager
python -m app.ml.rx.dataset --splits test                       # render the 450 test images
python -m app.ml.rx.evaluate --report ../docs/rx/eval-rules-only.md
```

Tesseract is installed in `backend/Dockerfile` (apt `tesseract-ocr`) and in the `test-rx` CI job, which runs the rx
tests with `RX_REQUIRE_TESSERACT=1` (OCR tests fail instead of skipping) and then the eval, posting the report to the
job summary.

## Extracted fields

`extract_fields(image)` returns the label format of `data/prescriptions`: `drug_name` (catalogue name, fuzzy-matched
against `MED_NAMES` in `app/data/ingest_synthea.py` with difflib: cutoff 0.5 on the Rx line, 0.75 on any other line), `strength` (`"20 mg"`), `dose`
(`"2 tablets"`), `route` (`"oral"`), `frequency` (`once_daily` / `twice_daily`, from "once daily", "daily",
"once a day", "BID", "twice daily", "two times a day"), `quantity` (int, the last number on the Disp line, so a
crossed-out first attempt is skipped), `refills` (int), `prescriber`, `date` (ISO, from `MM/DD/YYYY`, `Mon DD, YYYY`
or `YYYY-MM-DD`) and `allergies` (raw text). A field that cannot be read is `None`.

## Rules

Each rule that fires adds a reason; the label is the highest-priority class among them.

| Priority | Class | Fires when |
|---|---|---|
| 1 | `expired` | the date is more than 365 days before the reference date (`2026-11-01`, fixed so results never depend on the day) |
| 2 | `unsafe_dose` | strength x tablets x times per day is above the drug's maximum daily dose in the table below |
| 3 | `needs_clarification` | strength missing; dose illegible or missing; drug not in the catalogue; date or frequency unreadable; the allergy note names the drug or its class; or the date is after the reference date (reason "dated in the future: written ..., after ..."; such a form is never `valid`, and the classifier always sends it to a pharmacist's review) |
| 4 | `valid` | nothing fired (reason: "all checks passed") |

With the true fields, the rules reproduce every ground-truth label (`test_rules_reproduce_every_label_from_true_fields`,
and `test_rules_reproduce_every_label_of_the_layouts_set_from_true_fields` for the other layouts, which include future
dates), so any gap in the eval is extraction error.

Recorded allergies: when a patient uploads a prescription (`POST /patients/me/prescriptions`), the allergies on
their record (`patient_allergies`, active entries) are checked against the drug read, with the same terms as the
allergy note (`with_recorded_allergies` in `app/ml/rx/rules.py`; `classify_rules` takes them as
`recorded_allergies`). A conflict adds the reason "recorded allergy '...' conflicts with ...", turns a `valid`
label into `needs_clarification` (a higher-priority label stays), and holds the upload for the pharmacist's review.
The eval above uses no recorded allergies, so its numbers do not change.

### Dose and allergy table

ILLUSTRATIVE, NOT CLINICAL. These numbers are the synthetic generator's plausibility table
(`PLAUSIBILITY` in `app/data/prescriptions/spec.py`, approximate adult labelling maxima used to label synthetic
images). They are not dosing guidance and must not be used to judge a real prescription.

| Drug | Tablet strengths (mg) | Max daily total (mg) | Allergy terms that conflict |
|---|---|---:|---|
| metformin | 500, 1000 | 2550 | metformin, biguanide |
| lisinopril | 5, 10, 20 | 80 | lisinopril, ace inhibitor, ace-inhibitor, acei |
| atorvastatin | 10, 20, 40 | 80 | atorvastatin, statin |
| amlodipine | 5, 10 | 10 | amlodipine, calcium channel blocker, dihydropyridine |
| omeprazole | 10, 20, 40 | 40 | omeprazole, proton pump inhibitor, ppi |
| albuterol | 2, 4 | 32 | albuterol, salbutamol, beta agonist |
| sertraline | 50, 100 | 200 | sertraline, ssri |
| losartan | 25, 50, 100 | 100 | losartan, arb, angiotensin receptor blocker |
| furosemide | 20, 40 | 600 | furosemide, loop diuretic, sulfonamide |
| gabapentin | 100, 300 | 3600 | gabapentin, gabapentinoid |

Allergy terms match whole words, case-insensitive, with an optional plural `s` ("ACE inhibitors", "statins").

## Interface for stage B2

```python
from app.ml.rx import extract_fields, parse_fields, classify_rules
from app.ml.rx.evaluate import evaluate, run_rules_eval
from app.ml.rx.dataset import build_split_labels, write_split

extract_fields(image: PIL.Image.Image | str | Path) -> dict          # fields above, None where unreadable
parse_fields(ocr_text: str) -> dict                                  # same, from cached OCR text
classify_rules(fields: dict, reference_date: date = date(2026, 11, 1)) -> tuple[str, list[str]]
evaluate(labels: list[dict], predicted_fields: dict[str, dict],      # keyed by label["uid"]
         classify=classify_rules, predictions: dict[str, tuple[str, list[str]]] | None = None) -> dict
run_rules_eval(out: Path, seed: int, total: int, split: str = "test", workers: int | None = None) -> dict
```

A trained classifier can pass `predictions` (uid to label and reasons) to `evaluate` and get the same per-class
metrics, confusion matrix and slices as the rules baseline in [eval-rules-only.md](eval-rules-only.md).
