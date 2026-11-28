"""Rx split generation: deterministic by seed, every class in every split, no image in two splits."""
import json

import pytest

from app.ml.rx import dataset
from app.ml.rx.rules import CLASSES


def test_same_seed_gives_same_split_labels():
    a = dataset.build_split_labels(seed=5, total=300)
    b = dataset.build_split_labels(seed=5, total=300)
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    assert json.dumps(a, sort_keys=True) != json.dumps(dataset.build_split_labels(seed=6, total=300), sort_keys=True)


def test_default_split_sizes_classes_and_no_overlap():
    splits = dataset.build_split_labels()
    sizes = {s: len(labs) for s, labs in splits.items()}
    assert sizes == {"train": 2100, "val": 450, "test": 450}
    uids = [lab["uid"] for labs in splits.values() for lab in labs]
    assert len(uids) == len(set(uids)) == dataset.DEFAULT_TOTAL
    for split, labs in splits.items():
        assert {lab["class_label"] for lab in labs} == set(CLASSES), split
        assert {lab["split"] for lab in labs} == {split}
        chunks = {lab["chunk"] for lab in labs}
        assert all(lab["chunk"] not in chunks for s, other in splits.items() if s != split for lab in other)
    test = splits["test"]
    counts = {c: sum(lab["class_label"] == c for lab in test) for c in CLASSES}
    assert counts == {"valid": 240, "needs_clarification": 120, "unsafe_dose": 45, "expired": 45}
    # the render variations of the generator are all present in the test split
    assert {lab["render"]["style"] for lab in test} == {"printed", "handwritten"}
    for flag in ("rotation_deg", "blur_radius", "noise", "low_contrast", "stamp", "crossed_out"):
        assert any(lab["render"][flag] for lab in test) and not all(lab["render"][flag] for lab in test), flag


def test_write_split_renders_deterministic_images(tmp_path):
    pytest.importorskip("PIL", reason="Pillow is only needed to render images")
    written = dataset.write_split(tmp_path / "a", seed=3, total=90, splits=("test",), workers=2)["test"]
    assert len(written) == 30
    rows = dataset.read_manifest(tmp_path / "a", "test")
    assert [r["uid"] for r in rows] == [lab["uid"] for lab in written]
    assert all((tmp_path / "a" / lab["image"]).exists() for lab in written)
    first = written[0]
    dataset.write_split(tmp_path / "b", seed=3, total=90, splits=("test",), workers=1)
    assert (tmp_path / "a" / first["image"]).read_bytes() == (tmp_path / "b" / first["image"]).read_bytes()
