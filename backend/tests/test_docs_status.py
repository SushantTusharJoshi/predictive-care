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
        line = next(line for line in text.splitlines() if "NFR-4.1.2" in line and "next-illness" in line)
        assert "not reachable on synthetic data" in line
        assert "generator plants no next-diagnosis pattern" in line
        assert f"ceiling {ceiling}" in line and target in line
        assert "judged on real data only" in line
