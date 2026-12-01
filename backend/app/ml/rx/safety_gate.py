"""CI gate: fail when a safety number of the committed readers rises on the generated test splits.

Reads the JSON reports of evaluate_layouts (layouts test split) and evaluate_trained (our own form's test split) and
exits non-zero, naming every breach, when:
    layouts test: a wrong answer not sent to review (above 0), an expired form answered `valid`, or
                  any flagged form answered `valid` (each above 0, the merged reader's counts);
    own form:     an expired form answered `valid`, or any flagged form answered `valid` (each above 0).
A limit only moves down: raising one needs a reviewed change to this file.

Usage (from backend/):
    python -m app.ml.rx.safety_gate --layouts /tmp/eval-layouts.json --own /tmp/eval-trained.json
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

LAYOUTS_MAX = {"confident_wrong": 0, "expired_valid": 0, "flagged_valid": 0}
OWN_MAX = {"expired_valid": 0, "flagged_valid": 0}


def breaches(layouts: dict | None, own: dict | None) -> list[str]:
    out = []
    if layouts is not None:
        got = {"confident_wrong": layouts["confident_wrong"], "flagged_valid": layouts["flagged_valid"],
               "expired_valid": layouts["confusion"]["expired"]["valid"]}
        out += [f"layouts test: {k} {got[k]} > {limit}" for k, limit in LAYOUTS_MAX.items() if got[k] > limit]
    if own is not None:
        conf = own["confusion"]
        got = {"expired_valid": conf["expired"]["valid"],
               "flagged_valid": sum(row.get("valid", 0) for label, row in conf.items() if label != "valid")}
        out += [f"own form test: {k} {got[k]} > {limit}" for k, limit in OWN_MAX.items() if got[k] > limit]
    return out


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--layouts", type=Path, default=None)
    parser.add_argument("--own", type=Path, default=None)
    args = parser.parse_args(argv)
    load = lambda p: json.loads(p.read_text()) if p else None  # noqa: E731
    found = breaches(load(args.layouts), load(args.own))
    for b in found:
        print(f"safety gate: {b}")
    if found:
        raise SystemExit(1)
    print("safety gate: passed")


if __name__ == "__main__":
    main()
