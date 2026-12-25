"""测试 TUI 宽字符排版、折行与看板统计逻辑。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

GOAL_ROOT = Path(__file__).resolve().parent.parent
if str(GOAL_ROOT) not in sys.path:
    sys.path.insert(0, str(GOAL_ROOT))

from goal_cli import registry, tui  # noqa: E402


class TestTuiHelpers(unittest.TestCase):
    def test_cjk_display_width_and_truncate(self) -> None:
        self.assertEqual(tui.display_width("中文ab"), 6)
        clipped = tui.truncate_text("中文测试内容很长", 7)
        self.assertLessEqual(tui.display_width(clipped), 7)
        self.assertTrue(clipped.endswith("…"))

    def test_wrap_text_respects_width(self) -> None:
        lines = tui.wrap_text("一二三四五六七八", 6)
        self.assertGreaterEqual(len(lines), 3)
        for line in lines:
            self.assertLessEqual(tui.display_width(line), 6)

    def test_summary_counts(self) -> None:
        dummy_path = Path("/tmp/goal.md")
        records = [
            registry.GoalRecord(Path("/tmp/a"), "a", "s1", "t1", "main", "", dummy_path, "", False, status="running"),
            registry.GoalRecord(Path("/tmp/a"), "a", "s2", "t2", "main", "", dummy_path, "", False, status="reviewing"),
            registry.GoalRecord(Path("/tmp/b"), "b", "s3", "t3", "main", "", dummy_path, "", False, status="paused"),
            registry.GoalRecord(Path("/tmp/b"), "b", "s4", "t4", "main", "", dummy_path, "", False, status="idle"),
        ]
        self.assertEqual(tui.compute_summary_counts(records), (2, 1))


if __name__ == "__main__":
    unittest.main()
