"""Real-data benchmark on UCI dataset 296 (Diabetes 130-US Hospitals, 1999-2008, CC BY 4.0).

    python -I backend/scripts/uci_diabetes.py fetch --dest DATA_DIR
    python -I backend/scripts/uci_diabetes.py run --data DATA_DIR

fetch downloads the one archive, refuses it over 50 MB or when its sha256 differs from the
recorded one, and extracts the two CSV files. run trains on them and writes
docs/benchmark/uci-diabetes.md and docs/benchmark/uci-diabetes.json. Keep DATA_DIR outside the
repository; the data is never committed. Run with -I so neither the current directory nor
PYTHON* variables reach the import path; this file adds only its own backend/ directory.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
REPO = BACKEND.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.ml.benchmark import pipeline, report  # noqa: E402
from app.ml.benchmark import uci_diabetes as uci  # noqa: E402

logger = logging.getLogger("uci_diabetes")


def _inside_repo(p: Path) -> bool:
    return p.resolve().is_relative_to(REPO)


def cmd_fetch(args) -> dict:
    dest = Path(args.dest)
    if _inside_repo(dest):
        raise SystemExit("--dest must be outside the repository; the data is never committed")
    out = uci.fetch(dest)
    logger.info("archive %s: %d bytes, sha256 %s (%s)", out["archive"], out["bytes"], out["sha256"],
                "downloaded" if out["downloaded"] else "already present")
    return out


def cmd_run(args) -> dict:
    data = Path(args.data)
    archive = data / uci.ARCHIVE_NAME
    sha = uci.verify(archive)  # results are only written for the recorded archive
    df, info = uci.load(data)
    info = {**info, "archive_sha256": sha, "archive_bytes": archive.stat().st_size, "url": uci.URL}
    logger.info("rows %d, patients %d, positive rate %.4f", info["rows_used"], info["patients"], info["positive_rate"])
    main = pipeline.run(df, info, cohort="all encounters")
    logger.info("all encounters: %s", main["result"]["test"]["roc_auc"])
    first = pipeline.run(uci.first_encounters(df), info, cohort="first encounter per patient")
    logger.info("first encounters: %s", first["result"]["test"]["roc_auc"])
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    metrics = {"dataset": report.dataset_block(), "main": main, "first_encounter": first}
    (out_dir / "uci-diabetes.json").write_text(json.dumps(metrics, indent=2) + "\n")
    (out_dir / "uci-diabetes.md").write_text(report.build(metrics))
    logger.info("wrote %s", out_dir)
    return metrics


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="download, verify sha256, extract")
    f.add_argument("--dest", required=True, help="a directory outside the repository")
    r = sub.add_parser("run", help="train and write the report")
    r.add_argument("--data", required=True, help="the --dest used for fetch")
    r.add_argument("--out", default=str(REPO / "docs" / "benchmark"))
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    return cmd_fetch(args) if args.cmd == "fetch" else cmd_run(args)


if __name__ == "__main__":
    main()
