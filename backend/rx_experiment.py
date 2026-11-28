import json, os, sys
os.environ['OMP_THREAD_LIMIT'] = '1'
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import pytesseract
from PIL import Image
from app.ml.rx.dataset import write_split
from app.ml.rx.extract import preprocess, parse_fields, parse_date, TESSERACT_CONFIG

out = Path(sys.argv[1])
labs = write_split(out, total=3000, splits=("test",))["test"][:150]
S = Path("../data/prescriptions")
samples = [json.loads(x) for x in (S / "manifest.jsonl").read_text().splitlines()]
jobs = [(str(S / r["image"]), r) for r in samples] + [(str(out / l["image"]), l) for l in labs]
WL = "-c tessedit_char_whitelist=0123456789/-,.ADFJMNOSabceglnoprtuvy"
ZONES = {"z7wl": (1, f"--psm 7 {WL}"), "z7": (1, "--psm 7"), "z7wl2x": (2, f"--psm 7 {WL}"), "z13wl": (1, f"--psm 13 {WL}")}

def run(path):
    pre = preprocess(path)
    full = parse_fields(pytesseract.image_to_string(pre, config=TESSERACT_CONFIG))["date"]
    res = {"full": full}
    crop = pre.crop((195, 324, 820, 382))
    for name, (scale, cfg) in ZONES.items():
        c = crop.resize((crop.width * scale, crop.height * scale), Image.LANCZOS) if scale > 1 else crop
        res[name] = parse_date(pytesseract.image_to_string(c, config=cfg))
    return res

with ProcessPoolExecutor() as pool:
    preds = list(pool.map(run, [p for p, _ in jobs]))
for name, rng in (("samples", range(15)), ("test150", range(15, len(jobs)))):
    for style in ("printed", "handwritten"):
        rows = [(jobs[i][1], preds[i]) for i in rng if jobs[i][1]["render"]["style"] == style]
        want = [r["fields"]["date"] for r, _ in rows]
        line = {k: sum(p[k] == w for (_, p), w in zip(rows, want)) for k in ["full", *ZONES]}
        for z in ZONES:
            line[f"{z}>full"] = sum((p[z] or p["full"]) == w for (_, p), w in zip(rows, want))
            line[f"full>{z}"] = sum((p["full"] or p[z]) == w for (_, p), w in zip(rows, want))
        print("RESULT", name, style, len(rows), line, flush=True)
