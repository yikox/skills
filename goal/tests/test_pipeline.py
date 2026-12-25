"""端到端流水线测试：正常闭环、审修循环、管理员裁决与软安全阀。"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

GOAL_ROOT = Path(__file__).resolve().parent.parent
if str(GOAL_ROOT) not in sys.path:
    sys.path.insert(0, str(GOAL_ROOT))

from goal_cli import config, pipeline, registry  # noqa: E402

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

if scenario == "happy":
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

    def test_happy_path_review_fix_merge_archive(self) -> None:
        os.environ["GOAL_TEST_SCENARIO"] = "happy"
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


if __name__ == "__main__":
    unittest.main()
