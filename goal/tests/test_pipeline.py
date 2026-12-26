"""端到端流水线测试：正常闭环、审修循环、管理员裁决与软安全阀。"""

from __future__ import annotations

import fcntl
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

GOAL_ROOT = Path(__file__).resolve().parent.parent
if str(GOAL_ROOT) not in sys.path:
    sys.path.insert(0, str(GOAL_ROOT))

from goal_cli import config, main, pipeline, registry  # noqa: E402

MOCK_RUNNER_CODE = r"""
import os
from pathlib import Path

role = os.environ["GOAL_MOCK_ROLE"]
cwd = Path(os.environ["GOAL_MOCK_CWD"])
scenario = os.environ.get("GOAL_TEST_SCENARIO", "happy")
marker_dir = Path(os.environ["GOAL_TEST_MARKER_DIR"])

def hit(name: str) -> int:
    f = marker_dir / f"{name}.count"
    n = int(f.read_text()) + 1 if f.is_file() else 1
    f.write_text(str(n))
    return n

if scenario in ("happy", "stacked_child"):
    if role == "dev":
        (cwd / "app.txt").write_text("v1\n", encoding="utf-8")
        print("开发与交付态验收完成")
    elif role == "review":
        c = hit("review")
        if c == 1:
            print("发现边界问题\nVERDICT: REQUEST_CHANGES")
        else:
            print("全部核验通过\nVERDICT: APPROVE")
    elif role == "fix":
        (cwd / "app.txt").write_text("v2-fixed\n", encoding="utf-8")
        print("已修复审稿问题")

elif scenario == "supervisor_retry_then_pass":
    if role == "dev":
        c = hit("dev")
        if c == 1:
            print("首次构建失败")
            raise SystemExit(1)
        (cwd / "app.txt").write_text("v1-after-guidance\n", encoding="utf-8")
        print("按管理员纠偏完成")
    elif role == "supervisor":
        print("DECISION: RETRY_EXECUTION\nGUIDANCE: 请补充 app.txt 并重跑构建")
    elif role == "review":
        print("VERDICT: APPROVE")

elif scenario == "supervisor_pause_goal_update":
    if role == "dev":
        print("发现需求存在歧义")
        raise SystemExit(1)
    elif role == "supervisor":
        print("DECISION: PAUSE_FOR_GOAL_UPDATE\nREASON: goal.md 未明确错误态展示位置")

elif scenario == "soft_limit":
    if role == "dev":
        print("持续失败")
        raise SystemExit(1)
    elif role == "supervisor":
        hit("sup")
        print("DECISION: RETRY_EXECUTION\nGUIDANCE: 继续重试")

elif scenario == "resume_from_paused_with_pr":
    if role == "fix":
        (cwd / "app.txt").write_text("resumed-after-goal-update\n", encoding="utf-8")
        print("按更新后 goal.md 修复完成")
    elif role == "review":
        print("VERDICT: APPROVE")

elif scenario == "review_cli_error":
    if role == "dev":
        (cwd / "app.txt").write_text("v1\n", encoding="utf-8")
        print("dev ok")
    elif role == "review":
        print("Error: --print took \"--mode\" as its prompt")
        raise SystemExit(1)
    elif role == "fix":
        hit("fix")
        print("should not reach fix")
"""


class TestPipelineEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.old_env = os.environ.copy()
        os.environ["GOAL_CONFIG_DIR"] = str(self.root / "cfg")
        os.environ["GOAL_STATE_DIR"] = str(self.root / "state")
        os.environ["GOAL_DISABLE_NOTIFY"] = "1"
        os.environ["GOAL_LOCAL_GIT_ONLY"] = "1"
        os.environ["GOAL_SKIP_TMUX_SYNC"] = "1"

        self.marker_dir = self.root / "markers"
        self.marker_dir.mkdir()
        os.environ["GOAL_TEST_MARKER_DIR"] = str(self.marker_dir)

        self.mock_script = self.root / "mock_runner.py"
        self.mock_script.write_text(MOCK_RUNNER_CODE, encoding="utf-8")
        os.environ["GOAL_MOCK_SCRIPT"] = str(self.mock_script)

        for role in ("dev", "review", "fix", "supervisor", "btw"):
            config.set_config_value(f"roles.{role}.cli", "mock")

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self.old_env)
        self.tmp.cleanup()

    def _init_repo_with_goal(self, slug: str = "demo-goal") -> Path:
        bare = self.root / "origin.git"
        subprocess.run(["git", "init", "--bare", str(bare)], check=True, stdout=subprocess.DEVNULL)

        repo = self.root / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, stdout=subprocess.DEVNULL)
        subprocess.run(["git", "config", "user.name", "Tester"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.email", "tester@example.com"], cwd=repo, check=True)
        subprocess.run(["git", "remote", "add", "origin", str(bare)], cwd=repo, check=True)

        gf = repo / "docs" / "goals" / slug / "goal.md"
        gf.parent.mkdir(parents=True)
        gf.write_text(
            f"---\nslug: {slug}\ntitle: 示例目标\nbase_branch: main\ncreated: 2026-12-25\n---\n\n# 示例目标\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "add", "."], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-m", "[chore] init"], cwd=repo, check=True, stdout=subprocess.DEVNULL)
        subprocess.run(["git", "push", "-u", "origin", "main"], cwd=repo, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return repo

    def _enable_auto_merge(self) -> None:
        config.set_config_value("auto_merge", "true")

    def _cli_in_repo(self, repo: Path, args: list[str]) -> int:
        old_cwd = Path.cwd()
        try:
            os.chdir(repo)
            return main.main(args)
        finally:
            os.chdir(old_cwd)

    def test_auto_and_human_finish_hold_same_repo_lock(self) -> None:
        slug = "demo-lock"
        repo = self._init_repo_with_goal(slug)
        os.environ["GOAL_TEST_SCENARIO"] = "happy"
        self._enable_auto_merge()

        def check_lock(rec):
            self.assertEqual(rec.slug, slug)
            with (repo / ".git/goal-finish.lock").open("a") as probe:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return "已检查锁"

        with patch.object(pipeline, "_finish", side_effect=check_lock) as finish:
            self.assertEqual(pipeline.run_pipeline(repo, slug), 0)
            registry.save_run_state(repo, slug, {"status": "awaiting_human"})
            pipeline.human_action(repo, slug)
            self.assertEqual(finish.call_count, 2)

    def test_missing_worktree_path_rejects_accept_and_feedback(self) -> None:
        slug = "demo-no-path"
        repo = self._init_repo_with_goal(slug)
        registry.save_run_state(repo, slug, {"status": "awaiting_human", "pr_number": "LOCAL"})
        with patch.object(pipeline, "Path", side_effect=AssertionError("不应探测当前目录")):
            for feedback in (None, "调整"):
                with self.assertRaisesRegex(RuntimeError, "缺少.*工作区"):
                    pipeline.human_action(repo, slug, feedback)

    def test_happy_path_review_fix_merge_archive(self) -> None:
        os.environ["GOAL_TEST_SCENARIO"] = "happy"
        self._enable_auto_merge()
        repo = self._init_repo_with_goal("demo-happy")
        rc = pipeline.run_pipeline(repo, "demo-happy")
        self.assertEqual(rc, 0)

        self.assertFalse((repo / "docs" / "goals" / "demo-happy").exists())
        archived = list((repo / "docs" / "goals" / "archive").glob("*-demo-happy/goal.md"))
        self.assertEqual(len(archived), 1)
        self.assertIn("## 归档摘要", archived[0].read_text(encoding="utf-8"))
        self.assertEqual((repo / "app.txt").read_text(encoding="utf-8"), "v2-fixed\n")

        state = registry.load_run_state(repo, "demo-happy")
        self.assertEqual(state["status"], "archived")

    def test_supervisor_retry_then_pass(self) -> None:
        os.environ["GOAL_TEST_SCENARIO"] = "supervisor_retry_then_pass"
        self._enable_auto_merge()
        repo = self._init_repo_with_goal("demo-retry")
        rc = pipeline.run_pipeline(repo, "demo-retry")
        self.assertEqual(rc, 0)
        state = registry.load_run_state(repo, "demo-retry")
        self.assertEqual(state["status"], "archived")
        self.assertEqual(state["supervisor_count"], 1)

    def test_supervisor_pause_for_goal_update(self) -> None:
        os.environ["GOAL_TEST_SCENARIO"] = "supervisor_pause_goal_update"
        repo = self._init_repo_with_goal("demo-pause")
        rc = pipeline.run_pipeline(repo, "demo-pause")
        self.assertEqual(rc, 2)
        state = registry.load_run_state(repo, "demo-pause")
        self.assertEqual(state["status"], "paused")
        self.assertIn("goal.md 未明确错误态展示位置", state["pause_reasons"][0])
        self.assertTrue(Path(state["worktree_path"]).is_dir())

    def test_supervisor_soft_limit_triggers_pause(self) -> None:
        os.environ["GOAL_TEST_SCENARIO"] = "soft_limit"
        config.set_config_value("max_supervisor_interventions", "2")
        repo = self._init_repo_with_goal("demo-limit")
        rc = pipeline.run_pipeline(repo, "demo-limit")
        self.assertEqual(rc, 2)
        state = registry.load_run_state(repo, "demo-limit")
        self.assertEqual(state["status"], "paused")
        self.assertGreater(state["supervisor_count"], 2)

    def test_resume_from_paused_with_existing_pr_triggers_fix_first(self) -> None:
        os.environ["GOAL_TEST_SCENARIO"] = "resume_from_paused_with_pr"
        self._enable_auto_merge()
        repo = self._init_repo_with_goal("demo-resume")
        registry.save_run_state(
            repo,
            "demo-resume",
            {
                "status": "paused",
                "pr_number": "LOCAL",
                "pr_url": "local://goal/demo-resume",
                "review_round": 2,
                "fix_round": 1,
                "pause_reasons": ["请明确输出文件名"],
            },
        )
        rc = pipeline.run_pipeline(repo, "demo-resume")
        self.assertEqual(rc, 0)
        self.assertEqual((repo / "app.txt").read_text(encoding="utf-8"), "resumed-after-goal-update\n")
        state = registry.load_run_state(repo, "demo-resume")
        self.assertEqual(state["status"], "archived")
        self.assertEqual(state["review_round"], 3)
        self.assertEqual(state["fix_round"], 2)

    def test_review_cli_error_pauses_without_triggering_fix(self) -> None:
        os.environ["GOAL_TEST_SCENARIO"] = "review_cli_error"
        repo = self._init_repo_with_goal("demo-rev-err")
        rc = pipeline.run_pipeline(repo, "demo-rev-err")
        self.assertEqual(rc, 2)
        state = registry.load_run_state(repo, "demo-rev-err")
        self.assertEqual(state["status"], "paused")
        self.assertIn("审稿 CLI", state["pause_reasons"][0])
        self.assertIn("执行失败", state["pause_reasons"][0])
        self.assertFalse((self.marker_dir / "fix.count").exists())
        wt = Path(state["worktree_path"])
        self.assertFalse((wt / "docs" / "goals" / "demo-rev-err" / "review.md").exists())

    def test_default_approval_waits_for_human_and_cli_accept_archives(self) -> None:
        os.environ["GOAL_TEST_SCENARIO"] = "happy"
        repo = self._init_repo_with_goal("demo-human-gate")
        self.assertFalse(config.load_config(repo)["auto_merge"])

        self.assertEqual(pipeline.run_pipeline(repo, "demo-human-gate"), 0)
        state = registry.load_run_state(repo, "demo-human-gate")
        self.assertEqual(state["status"], "awaiting_human")
        self.assertEqual(state["pr_number"], "LOCAL")
        self.assertTrue(Path(state["worktree_path"]).is_dir())
        self.assertTrue((Path(state["worktree_path"]) / "docs/goals/demo-human-gate/review.md").is_file())
        self.assertTrue((repo / ".git/refs/heads/goal/demo-human-gate").exists() or subprocess.run(
            ["git", "show-ref", "--verify", "--quiet", "refs/heads/goal/demo-human-gate"], cwd=repo
        ).returncode == 0)

        self.assertEqual(self._cli_in_repo(repo, ["feedback", "demo-human-gate", ""]), 0)
        self.assertEqual(registry.load_run_state(repo, "demo-human-gate")["status"], "awaiting_human")
        self.assertEqual(self._cli_in_repo(repo, ["accept", "demo-human-gate"]), 0)
        self.assertEqual(registry.load_run_state(repo, "demo-human-gate")["status"], "archived")
        self.assertFalse(Path(state["worktree_path"]).exists())
        self.assertTrue(list((repo / "docs/goals/archive").glob("*-demo-human-gate/goal.md")))

    def test_accept_and_feedback_reject_non_waiting_or_empty_input(self) -> None:
        repo = self._init_repo_with_goal("demo-invalid-actions")
        old_cwd = Path.cwd()
        try:
            os.chdir(repo)
            self.assertNotEqual(main.main(["accept", "demo-invalid-actions"]), 0)
            self.assertNotEqual(main.main(["feedback", "demo-invalid-actions", ""]), 0)
        finally:
            os.chdir(old_cwd)
        self.assertEqual(registry.load_run_state(repo, "demo-invalid-actions"), {})

    def test_feedback_reuses_pr_and_worktree_then_rechecks_gate(self) -> None:
        slug = "demo-feedback"
        repo = self._init_repo_with_goal(slug)
        os.environ["GOAL_TEST_SCENARIO"] = "happy"
        self.assertEqual(pipeline.run_pipeline(repo, slug), 0)
        original = registry.load_run_state(repo, slug)
        worktree = Path(original["worktree_path"])
        for auto in (False, True):
            if auto:
                self._enable_auto_merge()
            with patch("goal_cli.tmux_ops.start_detached_session") as launch:
                self.assertEqual(self._cli_in_repo(repo, ["feedback", "补充验收说明"]), 0)
                launch.assert_called_once()
            with patch("goal_cli.runners.run_role", side_effect=[(0, "修复完成"), (0, "VERDICT: APPROVE")]) as run:
                self.assertEqual(pipeline.run_pipeline(repo, slug), 0)
                self.assertEqual([c.args[0] for c in run.call_args_list], ["fix", "review"])
                for call in run.call_args_list:
                    self.assertEqual(call.args[2], worktree)
                    self.assertIn("补充验收说明", call.args[3])
            state = registry.load_run_state(repo, slug)
            self.assertEqual(original["pr_url"], state["pr_url"])
            self.assertEqual(state["status"], "archived" if auto else "awaiting_human")
            self.assertEqual(worktree.exists(), not auto)
            self.assertTrue(any("补充验收说明" in e["message"] for e in registry.load_events(repo, slug)))

    def test_root_draft_uses_latest_local_parent_commit(self) -> None:
        repo = self._init_repo_with_goal("parent")
        os.environ["GOAL_TEST_SCENARIO"] = "happy"
        self.assertEqual(pipeline.run_pipeline(repo, "parent"), 0)
        wt = Path(registry.load_run_state(repo, "parent")["worktree_path"])
        (wt / "local.txt").write_text("本地最新提交")
        subprocess.run(["git", "add", "local.txt"], cwd=wt, check=True)
        subprocess.run(["git", "commit", "-m", "本地更新"], cwd=wt, check=True)
        draft = repo / "docs/goals/child/goal.md"
        draft.parent.mkdir()
        draft.write_text("---\nslug: child\nbase_branch: goal/parent\n---\n")
        def execute(role, cfg, cwd, prompt, readonly):
            self.assertTrue((cwd / "local.txt").exists())
            if role == "dev":
                (cwd / "child.txt").write_text("子目标")
            return 0, "VERDICT: APPROVE"
        with patch("goal_cli.runners.run_role", side_effect=execute):
            self.assertEqual(pipeline.run_pipeline(repo, "child"), 0)
        self.assertFalse(draft.exists())
        self.assertTrue(list(wt.glob("docs/goals/archive/*-child/goal.md")))
        self.assertEqual(subprocess.check_output(["git", "status", "--porcelain"], cwd=repo), b"")
        self.assertEqual(self._cli_in_repo(repo, ["accept"]), 0)
        self.assertTrue((repo / "child.txt").exists())

    def test_stacked_child_is_archived_on_parent_branch_and_blocks_parent_until_done(self) -> None:
        os.environ["GOAL_TEST_SCENARIO"] = "happy"
        repo = self._init_repo_with_goal("demo-stack-parent")
        self.assertEqual(pipeline.run_pipeline(repo, "demo-stack-parent"), 0)
        parent_state = registry.load_run_state(repo, "demo-stack-parent")
        parent_worktree = Path(parent_state["worktree_path"])

        child = parent_worktree / "docs/goals/demo-stack-child/goal.md"
        child.parent.mkdir(parents=True)
        child.write_text(
            "---\nslug: demo-stack-child\ntitle: 子目标\nbase_branch: goal/demo-stack-parent\ncreated: 2026-12-26\n---\n\n# 子目标\n",
            encoding="utf-8",
        )
        self.assertFalse(subprocess.run(
            ["git", "ls-files", "--error-unmatch", "docs/goals/demo-stack-child/goal.md"],
            cwd=parent_worktree, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        ).returncode == 0)

        blocked = self._cli_in_repo(repo, ["accept", "demo-stack-parent"])
        self.assertNotEqual(blocked, 0)
        self.assertEqual(registry.load_run_state(repo, "demo-stack-parent")["status"], "awaiting_human")

        os.environ["GOAL_TEST_SCENARIO"] = "stacked_child"
        (self.marker_dir / "review.count").unlink(missing_ok=True)
        self.assertEqual(pipeline.run_pipeline(repo, "demo-stack-child"), 0)
        child_state = registry.load_run_state(repo, "demo-stack-child")
        self.assertEqual(child_state["status"], "archived")
        child_archive = list((parent_worktree / "docs/goals/archive").glob("*-demo-stack-child"))
        self.assertEqual(len(child_archive), 1)
        latest_review = (child_archive[0] / "review.md").read_text(encoding="utf-8")
        self.assertIn("round: 2", latest_review)
        self.assertIn("verdict: APPROVE", latest_review)
        self.assertEqual(
            subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo, check=True,
                           capture_output=True, text=True).stdout.strip(),
            "main",
        )

        self.assertEqual(self._cli_in_repo(repo, ["accept", "demo-stack-parent"]), 0)
        self.assertEqual(registry.load_run_state(repo, "demo-stack-parent")["status"], "archived")

    def test_awaiting_human_verdict_pauses_even_with_auto_merge_and_accept_finishes(self) -> None:
        config.set_config_value("auto_merge", "true")
        repo = self._init_repo_with_goal("demo-human-verdict")

        def execute(role, cfg, cwd, prompt, readonly):
            if role == "dev":
                (cwd / "app.txt").write_text("v1\n", encoding="utf-8")
                return 0, "dev ok"
            if role == "review":
                return 0, (
                    "### 人工签收清单\n"
                    "- 检查中文 IME 候选窗位置\n"
                    "- 完成 GitHub OAuth 登录\n\n"
                    "VERDICT: AWAITING_HUMAN\n"
                )
            return 0, ""

        with patch("goal_cli.runners.run_role", side_effect=execute):
            self.assertEqual(pipeline.run_pipeline(repo, "demo-human-verdict"), 0)

        state = registry.load_run_state(repo, "demo-human-verdict")
        self.assertEqual(state["status"], "awaiting_human")
        self.assertEqual(
            state["human_checklist"],
            ["检查中文 IME 候选窗位置", "完成 GitHub OAuth 登录"],
        )
        self.assertEqual(self._cli_in_repo(repo, ["accept", "demo-human-verdict"]), 0)
        final_state = registry.load_run_state(repo, "demo-human-verdict")
        self.assertEqual(final_state["status"], "archived")
        self.assertEqual(final_state["human_checklist"], [])

    def test_parse_supervisor_decision_ignores_preamble_bullets_when_reason_present(self) -> None:
        sample = (
            "以下是排查情况：\n"
            "- 本地测试全部通过\n"
            "- 安装包已生成\n\n"
            "DECISION: PAUSE_FOR_HUMAN\n"
            "REASON: 请先关闭正在运行的 App 后再运行 `goal run`。\n"
        )
        decision, reasons = pipeline._parse_supervisor_decision(sample)
        self.assertEqual(decision, "PAUSE_FOR_HUMAN")
        self.assertEqual(reasons, ["请先关闭正在运行的 App 后再运行 `goal run`。"])

    def test_resume_syncs_updated_goal_md_to_worktree(self) -> None:
        repo = self._init_repo_with_goal("demo-sync-goal")
        os.environ["GOAL_TEST_SCENARIO"] = "supervisor_pause_goal_update"
        self.assertEqual(pipeline.run_pipeline(repo, "demo-sync-goal"), 2)

        gf = repo / "docs" / "goals" / "demo-sync-goal" / "goal.md"
        gf.write_text(gf.read_text(encoding="utf-8") + "\n补充说明：错误态显示在顶部\n", encoding="utf-8")
        wt = Path(registry.load_run_state(repo, "demo-sync-goal")["worktree_path"])

        def execute(role, cfg, cwd, prompt, readonly):
            if role == "review":
                return 0, "VERDICT: APPROVE"
            return 0, "ok"

        with patch("goal_cli.runners.run_role", side_effect=execute):
            self.assertEqual(pipeline.run_pipeline(repo, "demo-sync-goal"), 0)
        self.assertIn("补充说明：错误态显示在顶部", (wt / "docs" / "goals" / "demo-sync-goal" / "goal.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
