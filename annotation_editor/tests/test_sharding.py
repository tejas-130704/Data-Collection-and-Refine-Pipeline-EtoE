"""Round-trip tests for parser/sharding.py."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from parser.sharding import assemble, regroup_annotations, shard, with_ids


SAMPLE_JSON = Path(__file__).resolve().parent / "fixtures" / "sample_struct2.json"


def _strip_derived_fields(frame: dict) -> dict:
    """Remove id/count/class_count for structural comparison of instance data."""
    out = {"frame": frame["frame"], "detections": {}}
    dets = frame.get("detections") or {}

    surrounding = []
    for group in dets.get("surrounding") or []:
        insts = [
            {"score": i["score"], "box_xyxy": i["box_xyxy"]}
            for i in group.get("instances") or []
        ]
        surrounding.append({"label": group["label"], "instances": insts})
    out["detections"]["surrounding"] = surrounding

    road = dets.get("road") or {}
    objects = []
    for group in road.get("objects") or []:
        insts = [
            {"score": i["score"], "box_xyxy": i["box_xyxy"]}
            for i in group.get("instances") or []
        ]
        objects.append({"label": group["label"], "instances": insts})
    surface = [
        {"label": s["label"], "score": s["score"], "box_xyxy": s["box_xyxy"]}
        for s in road.get("surface") or []
    ]
    geom = road.get("geometry")
    out["detections"]["road"] = {"objects": objects, "surface": surface}
    if geom is not None:
        out["detections"]["road"]["geometry"] = geom
    return out


def _assert_derived_ids_consistent(frame: dict) -> None:
    dets = frame.get("detections") or {}
    for group in dets.get("surrounding") or []:
        insts = group.get("instances") or []
        assert group["count"] == len(insts)
        assert [i["id"] for i in insts] == list(range(1, len(insts) + 1))

    road = dets.get("road") or {}
    for group in road.get("objects") or []:
        insts = group.get("instances") or []
        assert group["count"] == len(insts)
        assert [i["id"] for i in insts] == list(range(1, len(insts) + 1))

    class_count = frame.get("class_count") or {}
    total = 0
    for group in dets.get("surrounding") or []:
        total += group["count"]
        assert class_count.get(group["label"]) == group["count"]
    for group in road.get("objects") or []:
        total += group["count"]
        assert class_count.get(group["label"]) == group["count"]
    for surf in road.get("surface") or []:
        total += 1
        assert class_count.get(surf["label"], 0) >= 1


def test_with_ids_contiguous():
    instances = [
        {"score": 0.9, "box_xyxy": [1, 2, 3, 4]},
        {"score": 0.8, "box_xyxy": [5, 6, 7, 8]},
    ]
    result = with_ids(instances)
    assert [r["id"] for r in result] == [1, 2]


def test_regroup_count_matches_instances():
    annotations = [
        {"category": "surrounding", "label": "tree", "score": 0.5, "box_xyxy": [0, 0, 1, 1]},
        {"category": "surrounding", "label": "tree", "score": 0.6, "box_xyxy": [1, 1, 2, 2]},
    ]
    surrounding, _, _, class_count = regroup_annotations(annotations)
    assert len(surrounding) == 1
    assert surrounding[0]["count"] == 2
    assert class_count["tree"] == 2
    assert [i["id"] for i in surrounding[0]["instances"]] == [1, 2]


@pytest.fixture
def temp_cache():
    with tempfile.TemporaryDirectory() as tmp:
        yield tmp


def test_shard_assemble_roundtrip_sample(temp_cache):
    with open(SAMPLE_JSON, "r", encoding="utf-8") as fh:
        original = json.load(fh)

    cache_dir = str(Path(temp_cache) / "cache")
    shard(str(SAMPLE_JSON), cache_dir)
    reassembled = assemble(cache_dir)

    assert reassembled["folder"] == original["folder"]
    assert reassembled["num_frames"] == original["num_frames"]
    assert reassembled["metadata"] == original["metadata"]
    assert len(reassembled["frames"]) == len(original["frames"])

    for orig_frame, new_frame in zip(original["frames"], reassembled["frames"]):
        _assert_derived_ids_consistent(new_frame)
        assert _strip_derived_fields(orig_frame) == _strip_derived_fields(new_frame)
