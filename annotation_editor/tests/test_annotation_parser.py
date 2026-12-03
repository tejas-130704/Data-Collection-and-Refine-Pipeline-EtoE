"""CRUD unit tests for AnnotationParser."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from parser.annotation_parser import AnnotationParser, resolve_label


def _make_struct2_frame(
    frame_name: str = "frame_000000.jpg",
    tree_count: int = 5,
) -> dict:
    instances = [
        {"id": i + 1, "score": 0.5 + i * 0.01, "box_xyxy": [i, i, i + 10, i + 10]}
        for i in range(tree_count)
    ]
    return {
        "frame": frame_name,
        "class_count": {"tree": tree_count},
        "detections": {
            "surrounding": [
                {"label": "tree", "count": tree_count, "instances": instances}
            ],
            "road": {
                "objects": [],
                "surface": [],
                "geometry": {
                    "line_xyxy": [0, 0, 100, 100],
                    "width_m": 4.0,
                    "encroachment": False,
                },
            },
        },
    }


def _write_minimal_json(path: Path, tree_count: int = 5) -> None:
    data = {
        "folder": "test",
        "num_frames": 1,
        "metadata": {"class_configuration": {"tree": 0.5, "building": 0.5}},
        "frames": [_make_struct2_frame(tree_count=tree_count)],
    }
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)


@pytest.fixture
def parser_with_data():
    with tempfile.TemporaryDirectory() as tmp:
        json_path = Path(tmp) / "test.json"
        _write_minimal_json(json_path)
        parser = AnnotationParser()
        parser.load(str(json_path), output_dir=tmp)
        yield parser, tmp


def _tree_group(frame_data: dict) -> dict:
    for group in frame_data["detections"]["surrounding"]:
        if group["label"] == "tree":
            return group
    raise AssertionError("tree group not found")


def test_delete_at_start(parser_with_data):
    parser, _ = parser_with_data
    frame = parser.get_frame_data(0)
    local_id = frame["render_items"][0]["_local_id"]
    assert parser.delete_detection(0, local_id)
    updated = parser.get_frame_data(0)
    group = _tree_group(updated)
    assert group["count"] == 4
    assert [i["id"] for i in group["instances"]] == [1, 2, 3, 4]


def test_delete_at_middle(parser_with_data):
    parser, _ = parser_with_data
    frame = parser.get_frame_data(0)
    local_id = frame["render_items"][2]["_local_id"]
    assert parser.delete_detection(0, local_id)
    group = _tree_group(parser.get_frame_data(0))
    assert group["count"] == 4
    assert [i["id"] for i in group["instances"]] == [1, 2, 3, 4]


def test_delete_at_end(parser_with_data):
    parser, _ = parser_with_data
    frame = parser.get_frame_data(0)
    local_id = frame["render_items"][-1]["_local_id"]
    assert parser.delete_detection(0, local_id)
    group = _tree_group(parser.get_frame_data(0))
    assert group["count"] == 4
    assert [i["id"] for i in group["instances"]] == [1, 2, 3, 4]


def test_add_detection(parser_with_data):
    parser, _ = parser_with_data
    local_id = parser.add_detection(0, "tree", [1, 2, 3, 4], score=0.99)
    assert local_id is not None
    group = _tree_group(parser.get_frame_data(0))
    assert group["count"] == 6
    assert group["instances"][-1]["id"] == 6
    assert group["instances"][-1]["score"] == pytest.approx(0.99)


def test_class_change_update(parser_with_data):
    parser, _ = parser_with_data
    frame = parser.get_frame_data(0)
    local_id = frame["render_items"][0]["_local_id"]
    assert parser.update_detection(0, local_id, {"label": "building"})

    updated = parser.get_frame_data(0)
    tree_group = next(
        (g for g in updated["detections"]["surrounding"] if g["label"] == "tree"),
        None,
    )
    building_group = next(
        (g for g in updated["detections"]["surrounding"] if g["label"] == "building"),
        None,
    )
    assert tree_group["count"] == 4
    assert [i["id"] for i in tree_group["instances"]] == [1, 2, 3, 4]
    assert building_group["count"] == 1
    assert building_group["instances"][0]["id"] == 1


def test_geometry_normal_defaults(parser_with_data):
    parser, _ = parser_with_data
    parser.draw_geometry_line(0, [10, 20, 30, 40], encroachment=False)
    geom = parser.get_geometry(0)
    assert geom["encroachment"] is False
    assert geom["width_m"] == pytest.approx(4.0)


def test_geometry_encroachment_defaults(parser_with_data):
    parser, _ = parser_with_data
    parser.draw_geometry_line(0, [10, 20, 30, 40], encroachment=True)
    geom = parser.get_geometry(0)
    assert geom["encroachment"] is True
    assert geom["width_m"] == pytest.approx(2.5)


def test_geometry_width_preserved_on_toggle(parser_with_data):
    parser, _ = parser_with_data
    parser.draw_geometry_line(0, [10, 20, 30, 40], encroachment=False)
    parser.update_geometry(0, {"width_m": 7.5})
    parser.update_geometry(0, {"encroachment": True})
    geom = parser.get_geometry(0)
    assert geom["width_m"] == pytest.approx(7.5)
    assert geom["encroachment"] is True


def test_geometry_line_move_preserves_width(parser_with_data):
    parser, _ = parser_with_data
    parser.update_geometry(0, {"width_m": 7.77})
    parser.update_geometry(
        0,
        {"line_xyxy": [20, 30, 40, 50], "encroachment": False},
    )
    geom = parser.get_geometry(0)
    assert geom["width_m"] == pytest.approx(7.77)


def test_bulk_delete_by_label(parser_with_data):
    parser, _ = parser_with_data
    frame = parser.get_frame_data(0)
    tree_count = sum(1 for item in frame["render_items"] if item["label"] == "tree")
    assert tree_count == 5

    result = parser.bulk_delete_by_label("tree", 0, 0)
    assert result["deleted_count"] == tree_count
    assert result["frames_affected"] == 1
    assert "0" in result["snapshots"]

    updated = parser.get_frame_data(0)
    assert all(item["label"] != "tree" for item in updated["render_items"])


def test_bulk_delete_by_label_empty_range(parser_with_data):
    parser, _ = parser_with_data
    result = parser.bulk_delete_by_label("tree", 5, 9)
    assert result["deleted_count"] == 0
    assert result["frames_affected"] == 0
    assert result["snapshots"] == {}


def test_resolve_label_alias():
    assert resolve_label("cement patch") == "cemented patch on road"
    assert resolve_label("tree") == "tree"


def test_normalize_encroachment_on_load(parser_with_data):
    parser, _ = parser_with_data
    parser.update_geometry(0, {"encroachment": True})
    assert parser.get_geometry(0)["encroachment"] is True
    parser._normalize_encroachment_on_load()
    assert parser.get_geometry(0)["encroachment"] is False
