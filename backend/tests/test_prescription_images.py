"""Synthetic prescription images: deterministic labels, catalogue-backed values, and a label for every image."""
import json
import re
from datetime import date

import pytest

from app.data.prescriptions import generate, spec

COMMITTED = generate.DEFAULT_OUT


def test_same_seed_gives_same_label_json():
    first = [generate.label_json(lab) for lab in spec.build_labels(seed=7)]
    again = [generate.label_json(lab) for lab in spec.build_labels(seed=7)]
    assert first == again
    assert first != [generate.label_json(lab) for lab in spec.build_labels(seed=8)]


def test_generator_writes_identical_labels_and_manifest_twice(tmp_path):
    for run in ("a", "b"):
        generate.write_set(tmp_path / run, seed=11, labels_only=True)
    a, b = tmp_path / "a", tmp_path / "b"
    assert (a / "manifest.jsonl").read_bytes() == (b / "manifest.jsonl").read_bytes()
    names = sorted(p.name for p in (a / "labels").glob("*.json"))
    assert len(names) == spec.DEFAULT_COUNT
    assert all((a / "labels" / n).read_bytes() == (b / "labels" / n).read_bytes() for n in names)


def test_classes_and_problems_follow_the_rules():
    labels = spec.build_labels()
    problems = [lab for lab in labels if lab["problem"]]
    assert 10 <= len(problems) <= 15
    assert {lab["class_label"] for lab in labels} == set(spec.CLASSES)
    ref = spec.REFERENCE_DATE
    for lab in labels:
        assert lab["class_label"] == spec.PROBLEM_CLASS.get(lab["problem"], "valid")
        age = (ref - date.fromisoformat(lab["true_values"]["date"])).days
        assert (age > spec.VALID_FOR_DAYS) == (lab["problem"] == "expired_date")
        assert (lab["daily_total_mg"] > lab["max_daily_mg"]) == (lab["problem"] == "dose_above_max")
        assert (lab["allergies"] == spec.ALLERGY_CONFLICTS.get(lab["fields"]["drug_name"])) == \
            (lab["problem"] == "allergy_conflict")
        assert (lab["fields"]["dose"] is None) == (lab["problem"] == "illegible_dose")
        assert (lab["fields"]["strength"] is None) == (lab["problem"] == "missing_strength")
        assert set(lab["fields"]) == set(spec.LABEL_FIELDS)


def test_values_come_from_the_app_catalogue_and_stay_fictional():
    cat = spec.load_catalogue()
    names = set(cat["FIRST_M"] + cat["FIRST_F"])
    fictional = {p for p, _ in spec.PRESCRIBERS}
    for lab in spec.build_labels():
        t = lab["true_values"]
        assert t["drug_name"] in cat["MED_NAMES"]
        assert t["frequency"] in cat["frequencies"]
        assert t["route"] == cat["route"]
        first, last = lab["patient"].split(" ")
        assert first in names and last in cat["LAST"]
        assert t["prescriber"] in fictional
        text = json.dumps(lab)
        assert not re.search(r"\b\d{10}\b", text), "looks like an NPI"
        assert not re.search(r"\b[A-Z]{2}\d{7}\b", text), "looks like a DEA number"


def test_every_committed_image_has_a_label_and_manifest_row():
    images = sorted(p.stem for p in (COMMITTED / "images").glob("*.png"))
    rows = [json.loads(line) for line in (COMMITTED / "manifest.jsonl").read_text().splitlines()]
    assert images, "no committed images"
    assert sorted(r["id"] for r in rows) == images
    assert sorted(p.stem for p in (COMMITTED / "labels").glob("*.json")) == images
    # the committed labels are exactly what the generator produces with the default seed
    expected = {lab["id"]: lab for lab in spec.build_labels()}
    for r in rows:
        assert r == expected[r["id"]]
        assert json.loads((COMMITTED / "labels" / f"{r['id']}.json").read_text()) == r
    assert {r["class_label"] for r in rows} == set(spec.CLASSES)
    total = sum(p.stat().st_size for p in COMMITTED.rglob("*") if p.is_file())
    assert total < 25 * 1024 * 1024


def test_rendering_is_deterministic_and_labelled(tmp_path):
    pytest.importorskip("PIL", reason="Pillow is only needed to render images")
    from app.data.prescriptions.render import render

    labels = spec.build_labels()
    sample = generate.pick_samples(labels, 6)
    a = render(sample[0])
    assert a.size == (1200, 900)
    assert a.tobytes() == render(sample[0]).tobytes()

    written = generate.write_set(tmp_path, samples=6)
    pngs = sorted(p.stem for p in (tmp_path / "images").glob("*.png"))
    assert pngs == sorted(lab["id"] for lab in written)
    assert all((tmp_path / "labels" / f"{s}.json").exists() for s in pngs)
