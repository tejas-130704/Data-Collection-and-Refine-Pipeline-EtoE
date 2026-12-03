"""
tests/test_config.py – Unit tests for config.py path helpers.

Uses monkeypatching so ROOT_DIR is a temp dir, not a real path.
"""

import pytest
from pathlib import Path


def test_parse_survey_no_valid(monkeypatch, tmp_path):
    import config
    monkeypatch.setattr(config, "ROOT_DIR", tmp_path)
    assert config.parse_survey_no("survey2") == 2
    assert config.parse_survey_no("survey10") == 10
    assert config.parse_survey_no("survey0") == 0


def test_parse_survey_no_invalid(monkeypatch, tmp_path):
    import config
    monkeypatch.setattr(config, "ROOT_DIR", tmp_path)
    assert config.parse_survey_no("surveyX") is None
    assert config.parse_survey_no("Survey2") is None
    assert config.parse_survey_no("survey") is None
    assert config.parse_survey_no("data2") is None
    assert config.parse_survey_no("") is None


def test_path_helpers(monkeypatch, tmp_path):
    import config
    monkeypatch.setattr(config, "ROOT_DIR", tmp_path)

    assert config.processed_dir() == tmp_path / "processed"
    assert config.surveyed_dir() == tmp_path / "surveyed"
    assert config.clean_dir() == tmp_path / "Clean_processed"

    # src_json
    assert config.src_json(2, "VID_A") == tmp_path / "processed" / "survey2" / "VID_A" / "VID_A.json"

    # raw_frames_dir defaults to surveyed/survey<n>/VID/<RAW_FRAMES_SUBDIR>
    monkeypatch.setattr(config, "RAW_FRAMES_SUBDIR", "frames")
    assert config.raw_frames_dir(2, "VID_A") == (
        tmp_path / "surveyed" / "survey2" / "VID_A" / "frames"
    )

    # raw_frames_dir when frames subdir exists inside surveyed/
    frames_dir = tmp_path / "surveyed" / "survey2" / "VID_A" / "frames"
    frames_dir.mkdir(parents=True)
    assert config.raw_frames_dir(2, "VID_A") == frames_dir

    # raw_frames_dir when frames are directly inside surveyed/survey<n>/VID_B (no frames subdir)
    vid_b_dir = tmp_path / "surveyed" / "survey2" / "VID_B"
    vid_b_dir.mkdir(parents=True)
    assert config.raw_frames_dir(2, "VID_B") == vid_b_dir

    # raw_frames_dir fallback to processed if only processed exists
    proc_frames = tmp_path / "processed" / "survey2" / "VID_C" / "frames"
    proc_frames.mkdir(parents=True)
    assert config.raw_frames_dir(2, "VID_C") == proc_frames

    # out paths
    assert config.out_vid_dir(2, "VID_A") == tmp_path / "Clean_processed" / "survey2" / "VID_A"
    assert config.out_frames_dir(2, "VID_A") == tmp_path / "Clean_processed" / "survey2" / "VID_A" / "frames"
    assert config.out_json(2, "VID_A") == tmp_path / "Clean_processed" / "survey2" / "VID_A" / "VID_A.json"

    # workspace / log
    assert config.workspace_base(2) == tmp_path / "Clean_processed" / ".workspace" / "survey2"
    assert config.log_path(2, "VID_A") == (
        tmp_path / "Clean_processed" / ".workspace" / "survey2" / "VID_A" / "task.log"
    )
