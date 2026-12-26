"""测试 TUI 宽字符排版、折行与看板统计逻辑。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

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

    def test_order_goal_tree_places_children_after_parent(self) -> None:
        root = Path("/tmp/tree-repo")
        goal_path = root / "docs/goals/goal.md"
        child = registry.GoalRecord(
            root, "tree-repo", "child", "子目标", "goal/parent", "", goal_path, "", False
        )
        other = registry.GoalRecord(
            root, "tree-repo", "other", "其他", "main", "", goal_path, "", False
        )
        parent = registry.GoalRecord(
            root, "tree-repo", "parent", "父目标", "main", "", goal_path, "", False
        )
        grandchild = registry.GoalRecord(
            root, "tree-repo", "grandchild", "孙目标", "goal/child", "", goal_path, "", False
        )
        ordered = tui.order_goal_tree([child, other, grandchild, parent])
        self.assertEqual([rec.slug for rec in ordered], ["other", "parent", "child", "grandchild"])
        self.assertEqual(tui.goal_tree_prefix(parent, ordered), "")
        self.assertEqual(tui.goal_tree_prefix(child, ordered), "└─ ")
        self.assertEqual(tui.goal_tree_prefix(grandchild, ordered), "  └─ ")

        p_l1, p_l2 = tui.format_goal_list_lines(parent, ordered, is_sel=True)
        c_l1, c_l2 = tui.format_goal_list_lines(child, ordered, is_sel=False)
        g_l1, g_l2 = tui.format_goal_list_lines(grandchild, ordered, is_sel=False)
        self.assertTrue(p_l1.startswith("▸ "))
        self.assertNotIn("└─ ", p_l1)
        self.assertTrue(c_l1.startswith("  └─ "))
        self.assertTrue(c_l2.startswith("       child"))
        self.assertTrue(g_l1.startswith("    └─ "))
        self.assertTrue(g_l2.startswith("         grandchild"))

    def test_awaiting_human_status_and_footer(self) -> None:
        rec = registry.GoalRecord(
            Path("/tmp/a"), "a", "s1", "t1", "main", "", Path("/tmp/goal.md"), "", False,
            status="awaiting_human",
        )
        self.assertEqual(tui.STATUS_ICONS[rec.status], "🟣")
        footer = tui._dynamic_footer(rec)
        self.assertIn("[m]", footer)
        self.assertIn("[f]", footer)
        self.assertIn("[b]", footer)

    def test_run_blocked_message_matches_goal_state(self) -> None:
        rec = registry.GoalRecord(
            Path("/tmp/a"), "a", "s1", "s1", "main", "", Path("/tmp/goal.md"), "", False,
            status="awaiting_human",
        )
        message = tui._run_blocked_message(rec)
        self.assertIn("等待人工处理", message)
        self.assertIn("[m]", message)
        self.assertIn("[f]", message)

        rec.status = "archived"
        self.assertIn("已归档", tui._run_blocked_message(rec))

    def test_resolve_btw_workdir_prefers_existing_worktree_and_falls_back(self) -> None:
        repo_root = Path("/tmp/repo")
        with tempfile.TemporaryDirectory() as temp_dir:
            worktree = Path(temp_dir) / "worktree"
            worktree.mkdir()
            rec = registry.GoalRecord(
                repo_root, "repo", "s1", "s1", "main", "", Path("/tmp/goal.md"), "", False,
                worktree_path=str(worktree),
            )
            self.assertEqual(tui.resolve_btw_workdir(rec), worktree)

            rec.worktree_path = str(worktree / "missing")
            self.assertEqual(tui.resolve_btw_workdir(rec), repo_root)
            rec.worktree_path = ""
            self.assertEqual(tui.resolve_btw_workdir(rec), repo_root)

    def test_prompt_feedback_submit_empty_and_escape(self) -> None:
        screen = Mock()
        screen.getmaxyx.return_value = (24, 80)
        with patch.object(tui.curses, "curs_set"):
            for keys, expected in [("修复\n", "修复"), ("\n", ""), ("取消\x1b", None)]:
                with self.subTest(keys=keys):
                    screen.get_wch.side_effect = list(keys)
                    self.assertEqual(tui._prompt_feedback(screen), expected)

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

    def test_next_view_mode_and_archive_summary(self) -> None:
        self.assertEqual(tui.next_view_mode("all"), "active")
        self.assertEqual(tui.next_view_mode("active"), "archived")
        self.assertEqual(tui.next_view_mode("archived"), "all")

        content = (
            "# 标题\n\n## 目标概述\nxxx\n\n"
            "## 归档摘要\n- **最终状态**：已完成\n- **关联 PR**：#1\n"
        )
        rec = registry.GoalRecord(
            Path("/tmp/a"),
            "a",
            "s1",
            "t1",
            "main",
            "",
            Path("/tmp/goal.md"),
            content,
            True,
            status="archived",
            events=[{"ts": "00:14", "role": "archive", "message": "已归档"}],
        )
        lines = tui.build_bottom_lines(rec, 60)
        self.assertEqual(lines[0][1], "archived")
        self.assertIn("交付成果摘要", lines[0][0])
        self.assertIn("关联 PR", "\n".join(text for text, _ in lines))

    def test_build_bottom_lines_renders_human_checklist_for_awaiting_human(self) -> None:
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
            status="awaiting_human",
            human_checklist=["检查视觉排版", "完成 OAuth 登录"],
            events=[{"ts": "22:10", "role": "review", "message": "待签收"}],
        )
        lines = tui.build_bottom_lines(rec, 80)
        joined = "\n".join(text for text, _ in lines)
        self.assertEqual(lines[0][1], "awaiting_human")
        self.assertIn("[m]", lines[0][0])
        self.assertIn("[f]", lines[0][0])
        self.assertIn("检查视觉排版", joined)
        self.assertIn("完成 OAuth 登录", joined)


if __name__ == "__main__":
    unittest.main()
