"""The README requirements-status table and the model card status say what the recorded numbers say (house rule:
docs match the code). NFR-4.1.2's next-illness part (owner, 2026-12-04): not reachable on synthetic data, judged on
real data only; the numbers come from docs/metrics/next-illness-2026-12-04.json."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
README = (ROOT / "README.md").read_text()
CARD = (ROOT / "docs" / "model-card.md").read_text()
NEXT = json.loads((ROOT / "docs" / "metrics" / "next-illness-2026-12-04.json").read_text())


def _section(text: str, heading: str) -> str:
    start = text.index(heading)
    end = text.find("\n## ", start + len(heading))
    return text[start:end if end != -1 else None]


def _status_table() -> str:
    return _section(README, "## Requirements status")


def _card_status() -> str:
    return _section(CARD, "## Status")


def test_next_illness_part_of_nfr_412_is_marked_not_reachable_on_synthetic_data():
    ceiling = f"{NEXT['ceiling']['top3_hit_rate']['value']:.3f}"        # 0.667
    target = f"{NEXT['target']['top3_hit_rate']:.2f}"                    # 0.70
    assert NEXT["target"]["requirement"] == "NFR-4.1.2"
    for text in (_status_table(), _card_status()):
        # a table row, or a markdown bullet with its wrapped continuation lines joined
        line = next(line for line in text.replace("\n  ", " ").splitlines()
                    if "NFR-4.1.2" in line and "next-illness" in line)
        assert "not reachable on synthetic data" in line
        assert "generator plants no next-diagnosis pattern" in line
        assert f"ceiling {ceiling}" in line and target in line
        assert "judged on real data only" in line


ROW = r"\b(N?FR-\d\.\d\.\d)\b"
ALL_ROWS = ([f"FR-3.1.{i}" for i in range(1, 6)] + [f"FR-3.2.{i}" for i in range(1, 6)]
            + [f"FR-3.3.{i}" for i in range(1, 6)] + [f"FR-3.4.{i}" for i in range(1, 5)]
            + [f"NFR-4.1.{i}" for i in range(1, 6)] + [f"NFR-4.2.{i}" for i in range(1, 4)]
            + [f"NFR-4.3.{i}" for i in range(1, 4)] + [f"NFR-4.4.{i}" for i in range(1, 5)]
            + [f"NFR-4.5.{i}" for i in range(1, 4)])
# the 2026-12-04 staging re-run (acceptance sweep), FR and NFR rows
SWEEP_2026_12_04 = {"PASS": 9, "PASS (tests only)": 4, "PARTIAL": 19, "FAIL": 1, "NOT BUILT": 3, "not checked": 1}


def _classes() -> dict[str, list[str]]:
    import re

    out = {}
    for line in _status_table().splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) == 2 and cells[0] in SWEEP_2026_12_04:
            out[cells[0]] = sorted(set(re.findall(ROW, cells[1])))
    return out


def test_the_status_table_follows_the_2026_12_04_re_run_and_places_every_row_once():
    classes = _classes()
    assert {k: len(v) for k, v in classes.items()} == SWEEP_2026_12_04
    placed = [r for rows in classes.values() for r in rows]
    assert sorted(placed) == sorted(ALL_ROWS) and len(ALL_ROWS) == 37
    counts = "9 PASS, 4 PASS (tests only), 19 PARTIAL, 1 FAIL, 3 NOT BUILT, 1 not checked"
    assert "## Requirements status (acceptance re-run of 2026-12-04)" in README and counts in " ".join(
        _status_table().split())


def test_built_features_are_not_called_not_built():
    """FHIR, HL7, CDS Hooks and batch scoring are in code (PASS or tests only); next illness is a candidate."""
    classes = _classes()
    for row in ("NFR-4.5.1", "NFR-4.5.3"):
        assert row in classes["PASS"]
    for row in ("NFR-4.5.2", "NFR-4.4.2"):
        assert row in classes["PASS (tests only)"]
    assert "FR-3.1.5" in classes["PARTIAL"]
    card = _card_status()
    assert "acceptance re-run of 2026-12-04" in card and "not yet deployed" not in card
    for built in ("nightly batch scoring (NFR-4.4.2)", "the next-illness top 3 model (FR-3.1.5)"):
        not_built = next(line for line in card.split("\n- ") if line.startswith("Not built"))
        assert built not in not_built


def test_the_text_under_the_table_agrees_with_it():
    text = " ".join(_status_table().split())
    assert "the three NOT BUILT rows above" in text and "eight NOT BUILT" not in text
    assert "not on staging until it is merged and deployed" not in text
    for pr in ("#125", "#133", "#136"):
        assert f"Changed in PR {pr} (on staging" in text and "the 2026-12-04 re-run checked it there" in text
