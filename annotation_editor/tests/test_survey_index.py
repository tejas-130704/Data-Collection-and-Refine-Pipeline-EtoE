"""
tests/test_survey_index.py – Unit tests for survey_index.py.

Builds a fake ROOT tree, then calls discover() and checks ordering
and filtering behaviour.
"""

import json
from pathlib import Path
import pytest


def _make_vid(root: Path, survey_no: int, vid: str) -> Path:
    """Create processed/survey<n>/VID/VID.json and a frames/ dir."""
    vid_dir = root / "processed" / f"survey{survey_no}" / vid
    vid_dir.mkdir(parents=True, exist_ok=True)
    frames_dir = vid_dir / "frames"
    frames_dir.mkdir()
    # Minimal stub JSON – content doesn't matter for discovery
    (vid_dir / f"{vid}.json").write_text(json.dumps({"frames": []}), encoding="utf-8")
    return vid_dir


@pytest.fixture()
def fake_root(tmp_path, monkeypatch):
    """Set up a fake ROOT_DIR and monkeypatch config."""
    import config, survey_index, task_log

    monkeypatch.setattr(config, "ROOT_DIR", tmp_path)
    monkeypatch.setattr(config, "LAST_N_FRAMES", 20)
    # Force re-import of module-level references that use ROOT_DIR
    return tmp_path


class TestDiscover:
    def test_empty_processed_dir_returns_empty(self, fake_root):
        import survey_index
        (fake_root / "processed").mkdir()
        assert survey_index.discover() == []

    def test_basic_discovery(self, fake_root):
        import survey_index
        _make_vid(fake_root, 2, "VID_A")
        rows = survey_index.discover()
        assert len(rows) == 1
        assert rows[0]["survey_no"] == 2
        assert rows[0]["vid"] == "VID_A"
        assert rows[0]["status"] == "Not touched"

    def test_mismatched_stem_ignored(self, fake_root):
        """VID_A dir with VID_B.json should be ignored."""
        import survey_index
        vid_dir = fake_root / "processed" / "survey2" / "VID_A"
        vid_dir.mkdir(parents=True, exist_ok=True)
        (vid_dir / "VID_B.json").write_text("{}", encoding="utf-8")
        assert survey_index.discover() == []

    def test_sort_order_numeric(self, fake_root):
        """survey2 must come before survey10 (numeric, not lexicographic)."""
        import survey_index
        _make_vid(fake_root, 10, "VID_X")
        _make_vid(fake_root, 2, "VID_Y")
        rows = survey_index.discover()
        assert [r["survey_no"] for r in rows] == [2, 10]

    def test_multiple_vids_per_survey(self, fake_root):
        import survey_index
        _make_vid(fake_root, 1, "VID_A")
        _make_vid(fake_root, 1, "VID_B")
        rows = survey_index.discover()
        assert len(rows) == 2
        assert all(r["survey_no"] == 1 for r in rows)
        vids = [r["vid"] for r in rows]
        assert sorted(vids) == vids  # sorted

    def test_invalid_survey_folder_ignored(self, fake_root):
        """Folders that don't match survey<n> must be ignored."""
        import survey_index
        bad = fake_root / "processed" / "random_folder" / "VID_Z"
        bad.mkdir(parents=True, exist_ok=True)
        (bad / "VID_Z.json").write_text("{}", encoding="utf-8")
        assert survey_index.discover() == []

    def test_status_after_open(self, fake_root):
        import config, survey_index, task_log
        _make_vid(fake_root, 3, "VID_C")
        task_log.log_open(3, "VID_C", 100)
        rows = survey_index.discover()
        assert rows[0]["status"] == "Incomplete"

    def test_status_complete(self, fake_root):
        import config, survey_index, task_log
        _make_vid(fake_root, 4, "VID_D")
        task_log.log_open(4, "VID_D", 50)
        task_log.log_edit(4, "VID_D", 45)   # inside last 20 (50-20=30)
        rows = survey_index.discover()
        assert rows[0]["status"] == "Complete"
