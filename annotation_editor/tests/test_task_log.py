"""
tests/test_task_log.py – Unit tests for task_log.py status computation.

These tests exercise compute_status() directly with synthetic LogInfo objects,
so no filesystem or Flask setup is needed.
"""

import pytest

# We import from the project root; pytest.ini adds the root to sys.path.
from task_log import LogInfo, compute_status

LAST_N = 20


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def make_info(num_frames: int, edited: list[int], opened: bool = True) -> LogInfo:
    info = LogInfo(num_frames=num_frames, opened=opened)
    info.edited_positions = set(edited)
    return info


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestNoLog:
    def test_none_info_is_not_touched(self):
        assert compute_status(None, LAST_N) == "Not touched"


class TestOnlyOpen:
    def test_opened_no_edits_is_incomplete(self):
        info = make_info(100, [])
        assert compute_status(info, LAST_N) == "Incomplete"

    def test_not_opened_is_not_touched(self):
        info = make_info(100, [50], opened=False)
        assert compute_status(info, LAST_N) == "Not touched"


class TestStatusBoundaries:
    """N = 100, last_n = 20  → window_start = 80"""

    N = 100

    def test_edits_only_before_window_is_incomplete(self):
        # Edits only at positions < 80
        info = make_info(self.N, [0, 10, 50, 79])
        assert compute_status(info, LAST_N) == "Incomplete"

    def test_edit_exactly_at_window_start_is_complete(self):
        # N-20 = 80 → Complete (boundary inclusive)
        info = make_info(self.N, [80])
        assert compute_status(info, LAST_N) == "Complete"

    def test_edit_one_before_window_is_incomplete(self):
        # N-21 = 79 → Incomplete
        info = make_info(self.N, [79])
        assert compute_status(info, LAST_N) == "Incomplete"

    def test_edit_at_last_frame_is_complete(self):
        # N-1 = 99 → Complete
        info = make_info(self.N, [99])
        assert compute_status(info, LAST_N) == "Complete"

    def test_edit_in_middle_of_window_is_complete(self):
        info = make_info(self.N, [90])
        assert compute_status(info, LAST_N) == "Complete"


class TestSmallVideo:
    """N = 12  (<  LAST_N=20)  → window_start = 0 → any edit → Complete"""

    N = 12

    def test_any_edit_is_complete(self):
        info = make_info(self.N, [0])
        assert compute_status(info, LAST_N) == "Complete"

    def test_edit_at_last_frame_is_complete(self):
        info = make_info(self.N, [self.N - 1])
        assert compute_status(info, LAST_N) == "Complete"

    def test_no_edits_is_incomplete(self):
        info = make_info(self.N, [])
        assert compute_status(info, LAST_N) == "Incomplete"


class TestGarbledLines:
    """
    Garbled lines should be silently ignored during parsing.
    We test this by constructing log files directly on disk.
    """

    def test_garbled_lines_ignored(self, tmp_path, monkeypatch):
        """Write a log with garbled lines; parsing must not crash."""
        import config, task_log

        monkeypatch.setattr(config, "ROOT_DIR", tmp_path)

        survey_no, vid = 99, "VID_GARBLE_TEST"
        log_p = config.log_path(survey_no, vid)
        log_p.parent.mkdir(parents=True, exist_ok=True)

        log_p.write_text(
            "[OPEN] ts=2026-01-01T00:00:00+00:00 num_frames=50\n"
            "THIS LINE IS COMPLETELY GARBLED !!!\n"
            "[EDIT] ts=2026-01-01T00:01:00+00:00 frame_position=NOT_AN_INT\n"
            "[EDIT] ts=2026-01-01T00:02:00+00:00 frame_position=45\n",
            encoding="utf-8",
        )

        # Invalidate cache so we read fresh
        task_log._invalidate_cache(log_p)

        info = task_log.read_log(survey_no, vid)
        assert info is not None
        assert info.opened
        assert info.num_frames == 50
        # garbled EDIT line ignored; valid EDIT at 45 kept
        assert 45 in info.edited_positions
        # window_start = 50-20=30 → 45 >= 30 → Complete
        assert compute_status(info, LAST_N) == "Complete"
