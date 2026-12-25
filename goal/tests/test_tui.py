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

    def test_build_bottom_lines_wraps_long_pause_reasons(self) -> None:
        dummy_path = Path("/tmp/goal.md")
        long_reason = "这是一个很长的暂停原因用于验证折行之后不会丢失末尾关键字：TAIL_OK"
        rec = registry.GoalRecord(
            Path("/tmp/a"),
            "a",
            "s1",
            "t1",
            "main",
            "",
            dummy_path,
            "",
            False,
            status="paused",
            pause_reasons=[long_reason],
            events=[{"ts": "21:30", "role": "supervisor", "message": "已暂停"}],
        )
        lines = tui.build_bottom_lines(rec, 30)
        joined = "\n".join(text for text, _ in lines)
        self.assertIn("TAIL_OK", joined)
        self.assertGreaterEqual(len(lines), 4)
        self.assertEqual(lines[0][1], "paused")

    def test_build_bottom_lines_orders_newest_event_first(self) -> None:
        rec = registry.GoalRecord(
            Path("/tmp/a"),
            "a",
            "s1",
            "t1",
            "main",
            "",
            Path("/tmp/goal.md"),
            "",
            False,
            status="running",
            events=[
                {"ts": "17:20", "role": "dev", "message": "旧动态"},
                {"ts": "21:50", "role": "review", "message": "最新动态"},
            ],
        )
        lines = tui.build_bottom_lines(rec, 60)
        self.assertIn("21:50 [review] 最新动态", lines[0][0])
        self.assertIn("17:20 [dev] 旧动态", lines[1][0])

    def test_next_focus_cycles_panels(self) -> None:
        self.assertEqual(tui.next_focus("list"), "doc")
        self.assertEqual(tui.next_focus("doc"), "log")
        self.assertEqual(tui.next_focus("log"), "list")


if __name__ == "__main__":
    unittest.main()
