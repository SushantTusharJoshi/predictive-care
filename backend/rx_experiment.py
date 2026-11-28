import json, os, sys, time
os.environ['OMP_THREAD_LIMIT'] = '1'
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import pytesseract
from app.ml.rx.dataset import build_split_labels, write_split
from app.ml.rx.extract import preprocess, parse_fields
from app.ml.rx.evaluate import SCORED_FIELDS, normalize
from app.ml.rx.rules import classify_rules

out = Path(sys.argv[1])
labs = write_split(out, total=3000, splits=("test",))["test"][:120]
S = Path("../data/prescriptions")
samples = [json.loads(x) for x in (S / "manifest.jsonl").read_text().splitlines()]
jobs = [(str(S / r["image"]), r) for r in samples] + [(str(out / l["image"]), l) for l in labs]

def run(args):
    path, cfg = args
    scale, median, psm = cfg
    return parse_fields(pytesseract.image_to_string(preprocess(path, scale, median), config=f"--psm {psm}"))

for cfg in [(1.0, True, 4), (1.0, False, 4), (1.5, True, 4), (1.0, True, 6), (1.5, False, 6)]:
    t = time.time()
    with ProcessPoolExecutor() as pool:
        preds = list(pool.map(run, [(p, cfg) for p, _ in jobs]))
    for name, rng in (("samples", range(15)), ("test120", range(15, len(jobs)))):
        rows = [(jobs[i][1], preds[i]) for i in rng]
        f = {k: sum(normalize(p[k]) == normalize(r["fields"][k]) for r, p in rows) for k in SCORED_FIELDS}
        hw = [(r, p) for r, p in rows if r["render"]["style"] == "handwritten"]
        acc = sum(classify_rules(p)[0] == r["class_label"] for r, p in rows)
        hacc = sum(classify_rules(p)[0] == r["class_label"] for r, p in hw)
        print(cfg, name, len(rows), "acc", acc, "hw acc", hacc, "/", len(hw), f, round(time.time() - t), flush=True)
