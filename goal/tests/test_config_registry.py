"""测试配置管理与跨仓库目标发现。"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

GOAL_ROOT = Path(__file__).resolve().parent.parent
if str(GOAL_ROOT) not in sys.path:
    sys.path.insert(0, str(GOAL_ROOT))

from goal_cli import config, git_ops, main, registry, runners  # noqa: E402


class TestConfigAndRegistry(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.old_env = os.environ.copy()
        os.environ["GOAL_CONFIG_DIR"] = str(self.root / "cfg")
        os.environ["GOAL_STATE_DIR"] = str(self.root / "state")
        os.environ["GOAL_SKIP_TMUX_SYNC"] = "1"

    def tearDown(self) -> None:
        os.environ.clear()
        os.environ.update(self.old_env)
        self.tmp.cleanup()

    def test_global_and_local_config_override(self) -> None:
        repo = self.root / "repo-a"
        repo.mkdir()
        config.set_config_value("roles.review.cli", "claude")
        config.set_config_value("roles.review.model", "opus")
        config.set_config_value("roles.dev.cli", "codex", repo_path=repo, local=True)
        config.set_config_value("max_supervisor_interventions", "7")

        loaded = config.load_config(repo)
        self.assertEqual(loaded["roles"]["review"]["cli"], "claude")
        self.assertEqual(loaded["roles"]["review"]["model"], "opus")
        self.assertEqual(loaded["roles"]["dev"]["cli"], "codex")
        self.assertEqual(loaded["max_supervisor_interventions"], 7)

    def test_auto_merge_defaults_to_false_and_can_be_set_by_cli(self) -> None:
        repo = self.root / "repo-auto-merge"
        repo.mkdir()
        subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, stdout=subprocess.DEVNULL)
        self.assertFalse(config.load_config(repo)["auto_merge"])

        old_cwd = Path.cwd()
        try:
            os.chdir(repo)
            self.assertEqual(main.main(["config", "set", "auto_merge", "true", "--local"]), 0)
            self.assertTrue(config.load_config(repo)["auto_merge"])
            self.assertEqual(main.main(["config", "set", "auto_merge", "false", "--local"]), 0)
            self.assertFalse(config.load_config(repo)["auto_merge"])
        finally:
            os.chdir(old_cwd)

    def test_auto_merge_rejects_non_boolean_values(self) -> None:
        with self.assertRaisesRegex(ValueError, "仅支持 true 或 false"):
            config.set_config_value("auto_merge", "yes")

    def test_cross_repo_discovery_and_events(self) -> None:
        repo_a = self.root / "repo-a"
        repo_b = self.root / "repo-b"
        for repo, slug, title in ((repo_a, "ui-fix", "界面修复"), (repo_b, "api-fast", "接口加速")):
            gf = repo / "docs" / "goals" / slug / "goal.md"
            gf.parent.mkdir(parents=True)
            gf.write_text(
                f"---\nslug: {slug}\ntitle: {title}\nbase_branch: main\ncreated: 2026-12-25\n---\n\n# {title}\n",
                encoding="utf-8",
            )
            registry.register_repo(repo)

        registry.save_run_state(repo_a, "ui-fix", {"status": "paused", "pause_reasons": ["请明确窄屏折行"]})
        registry.append_event(repo_a, "ui-fix", "supervisor", "判定 goal.md 存在歧义", cli="claude", model="opus")

        all_goals = registry.discover_all_goals(include_archived=False)
        self.assertEqual(len(all_goals), 2)
        self.assertEqual(all_goals[0].slug, "ui-fix")
        self.assertEqual(all_goals[0].status, "paused")
        self.assertEqual(all_goals[0].pause_reasons, ["请明确窄屏折行"])
        self.assertEqual(len(all_goals[0].events), 1)

    def test_cli_config_commands(self) -> None:
        rc = main.main(["config", "set", "roles.fix.cli", "codex"])
        self.assertEqual(rc, 0)
        rc_show = main.main(["config", "show"])
        self.assertEqual(rc_show, 0)

    def test_agy_runner_command_assembly(self) -> None:
        ndjson = "\n".join([
            '{"event":"init","init":{"model":"gemini-4-neon-high"}}',
            '{"event":"step_update","step_update":{"step_type":"tool","state":"ACTIVE","tool_name":"read_file","tool_info":{"parameters":{"Path":"/tmp/a.py"}}}}',
            '{"event":"step_update","step_update":{"step_type":"tool","state":"DONE","tool_name":"read_file","duration_seconds":0.5}}',
            '{"event":"step_update","step_update":{"step_type":"agent_response","state":"ACTIVE","text_delta":"VERDICT: APPROVE\\n"}}',
            '{"event":"result","result":{"status":"SUCCESS","response":"VERDICT: APPROVE\\n","duration_seconds":1.2}}',
        ]) + "\n"
        fake_proc = MagicMock()
        fake_proc.__enter__.return_value = fake_proc
        fake_proc.stdout = io.StringIO(ndjson)
        fake_proc.wait.return_value = 0
        buf = io.StringIO()
        with patch.dict(os.environ, {"GOAL_QUIET_STREAM": "0"}), patch.object(sys, "stdout", buf), patch("subprocess.Popen", return_value=fake_proc) as mock_popen:
            rc, out = runners.run_role(
                "review",
                {"cli": "agy", "model": "gemini-4-neon-high", "args": []},
                self.root,
                "review prompt",
                readonly=True,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(out, "VERDICT: APPROVE")
            cmd = mock_popen.call_args[0][0]
            self.assertEqual(
                cmd,
                [
                    "agy",
                    "--print=【严格只读模式：禁止修改、新建或删除任何文件】\nreview prompt",
                    "--mode",
                    "auto",
                    "--dangerously-skip-permissions",
                    "--output-format",
                    "stream-json",
                    "--model",
                    "gemini-4-neon-high",
                ],
            )
            self.assertEqual(mock_popen.call_args.kwargs["stdin"], subprocess.DEVNULL)
            self.assertEqual(mock_popen.call_args.kwargs["stderr"], subprocess.STDOUT)
            streamed_text = buf.getvalue()
            self.assertIn("▶ 工具: read_file (/tmp/a.py)", streamed_text)
            self.assertIn("VERDICT: APPROVE", streamed_text)

        with patch("subprocess.run", return_value=subprocess.CompletedProcess(args=[], returncode=0)) as mock_btw:
            rc_btw = runners.run_interactive_btw(
                self.root,
                self.root / "goal.md",
                {"cli": "antigravity", "model": "gemini-4-neon-high", "args": []},
            )
            self.assertEqual(rc_btw, 0)
            btw_cmd = mock_btw.call_args[0][0]
            self.assertTrue(btw_cmd[0] == "agy")
            self.assertTrue(btw_cmd[1].startswith("--prompt-interactive="))
            self.assertEqual(btw_cmd[2:], ["--model", "gemini-4-neon-high"])

    def test_build_btw_prompt_guides_stacked_child_for_awaiting_human(self) -> None:
        goal_path = self.root / "docs" / "goals" / "macos-native-app" / "goal.md"
        stacked_prompt = runners.build_btw_prompt(goal_path, slug="macos-native-app", status="awaiting_human")
        self.assertIn("base_branch: goal/macos-native-app", stacked_prompt)
        self.assertIn("不要重写父目标的 `docs/goals/macos-native-app/goal.md`", stacked_prompt)

        default_prompt = runners.build_btw_prompt(goal_path, slug="macos-native-app", status="idle")
        self.assertNotIn("不要重写父目标", default_prompt)
        self.assertIn(str(goal_path), default_prompt)

    def test_streaming_forwards_output_and_isolates_stdin(self) -> None:
        buf = io.StringIO()
        with patch.dict(os.environ, {"GOAL_QUIET_STREAM": "0"}), patch.object(sys, "stdout", buf):
            rc, out = runners._run_streaming(
                ["python3", "-c", "import sys; print('line-1', flush=True); print('line-2', file=sys.stderr, flush=True)"],
                self.root,
            )
        self.assertEqual(rc, 0)
        self.assertIn("line-1", out)
        self.assertIn("line-2", out)
        self.assertIn("line-1", buf.getvalue())
        self.assertIn("line-2", buf.getvalue())

    def _git(self, cwd: Path, *args: str) -> str:
        result = subprocess.run(
            ["git", *args], cwd=cwd, check=True, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        return result.stdout.strip()

    def _github_repo(self, name: str = "repo") -> tuple[Path, Path, Path]:
        """建立真实本地仓库、bare origin 和 goal worktree。"""
        origin = self.root / f"{name}-origin.git"
        repo = self.root / name
        self._git(self.root, "init", "--bare", "-b", "main", str(origin))
        self._git(self.root, "clone", str(origin), str(repo))
        self._git(repo, "config", "user.name", "Goal Test")
        self._git(repo, "config", "user.email", "goal-test@example.invalid")
        (repo / "tracked.txt").write_text("base\n", encoding="utf-8")
        self._git(repo, "add", "tracked.txt")
        self._git(repo, "commit", "-m", "base")
        self._git(repo, "push", "-u", "origin", "main")
        wt = repo / ".git" / "goal-worktrees" / "demo"
        self._git(repo, "worktree", "add", "-b", "goal/demo", str(wt), "main")
        (wt / "goal.txt").write_text("goal change\n", encoding="utf-8")
        self._git(wt, "add", "goal.txt")
        self._git(wt, "commit", "-m", "goal change")
        self._git(wt, "push", "-u", "origin", "goal/demo")
        return repo, wt, origin

    def _gh_mock(
        self, repo: Path, wt: Path, origin: Path, *, merged: bool = False,
    ):
        """只 mock gh；git subprocess 仍然真实执行，merge 时更新 bare origin。"""
        real_run = subprocess.run
        head = self._git(wt, "rev-parse", "HEAD")
        data = {"state": "OPEN", "headRefOid": head, "baseRefName": "main"}

        def squash():
            base = self._git(origin, "rev-parse", "main")
            tree = self._git(wt, "rev-parse", "HEAD^{tree}")
            oid = self._git(wt, "commit-tree", tree, "-p", base, "-m", "mock squash merge")
            self._git(wt, "push", "origin", f"{oid}:refs/heads/main")
            data.update(state="MERGED", mergeCommit={"oid": oid})

        if merged:
            squash()

        def mock_run(cmd, *args, **kwargs):
            if not cmd or cmd[0] != "gh":
                return real_run(cmd, *args, **kwargs)
            if cmd[:3] == ["gh", "pr", "view"]:
                return subprocess.CompletedProcess(cmd, 0, json.dumps(data), "")
            if cmd[:3] == ["gh", "pr", "merge"]:
                self.assertEqual(git_ops.current_branch(repo), "main")
                squash()
                return subprocess.CompletedProcess(cmd, 0, "", "")
            raise AssertionError(f"unexpected gh command: {cmd}")

        return patch("subprocess.run", side_effect=mock_run), data

    def test_merge_pr_switches_to_base_and_fast_forwards_after_github_merge(self) -> None:
        repo, wt, origin = self._github_repo()
        self._git(repo, "checkout", "-b", "elsewhere")
        draft = repo / "docs/goals/demo/goal.md"
        draft.parent.mkdir(parents=True)
        draft.write_text("待归档草稿")
        gh_patch, data = self._gh_mock(repo, wt, origin)
        with patch("goal_cli.git_ops.use_github_pr", return_value=True), gh_patch as mock_run:
            sha = git_ops.merge_pr(wt, repo, "main", "goal/demo", "17")
        self.assertEqual(git_ops.current_branch(repo), "main")
        self.assertEqual(self._git(repo, "rev-parse", "HEAD"), data["mergeCommit"]["oid"])
        self.assertEqual(sha, str(data["mergeCommit"]["oid"])[:7])
        merge_cmd = next(c.args[0] for c in mock_run.call_args_list if c.args[0][:3] == ["gh", "pr", "merge"])
        self.assertEqual(merge_cmd, ["gh", "pr", "merge", "17", "--squash", "--match-head-commit", data["headRefOid"]])

    def test_merge_pr_retry_on_already_merged_pr_syncs_base(self) -> None:
        repo, wt, origin = self._github_repo("retry")
        self._git(repo, "checkout", "-b", "elsewhere")
        gh_patch, data = self._gh_mock(repo, wt, origin, merged=True)
        with patch("goal_cli.git_ops.use_github_pr", return_value=True), gh_patch as mock_run:
            sha = git_ops.merge_pr(wt, repo, "main", "goal/demo", "17")
        self.assertEqual(sha, str(data["mergeCommit"]["oid"])[:7])
        self.assertEqual(self._git(repo, "rev-parse", "HEAD"), data["mergeCommit"]["oid"])
        self.assertFalse(any(c.args[0][:3] == ["gh", "pr", "merge"] for c in mock_run.call_args_list))

    def test_merge_pr_rejects_dirty_tracked_base_before_remote_merge(self) -> None:
        repo, wt, origin = self._github_repo("dirty-base")
        (repo / "tracked.txt").write_text("local uncommitted change\n", encoding="utf-8")
        gh_patch, _ = self._gh_mock(repo, wt, origin)
        with patch("goal_cli.git_ops.use_github_pr", return_value=True), gh_patch as mock_run:
            with self.assertRaisesRegex(RuntimeError, "基线工作区存在未提交改动"):
                git_ops.merge_pr(wt, repo, "main", "goal/demo", "17")
        self.assertFalse(any(c.args[0][:3] == ["gh", "pr", "merge"] for c in mock_run.call_args_list))
        self.assertEqual(self._git(repo, "status", "--porcelain"), "M tracked.txt")

    def test_merge_pr_allows_untracked_local_config_and_preserves_it(self) -> None:
        repo, wt, origin = self._github_repo("local-config")
        config.set_config_value("auto_merge", "true", repo_path=repo, local=True)
        local_config = repo / ".goal" / "config.json"
        self.assertTrue(local_config.is_file())
        self.assertEqual(
            self._git(repo, "status", "--porcelain", "--untracked-files=all"),
            "?? .goal/config.json",
        )
        gh_patch, data = self._gh_mock(repo, wt, origin)
        with patch("goal_cli.git_ops.use_github_pr", return_value=True), gh_patch:
            git_ops.merge_pr(wt, repo, "main", "goal/demo", "17")
        self.assertEqual(data["state"], "MERGED")
        self.assertTrue(local_config.is_file())
        self.assertTrue(json.loads(local_config.read_text(encoding="utf-8"))["auto_merge"])

    def test_unexpected_baseline_changes_ignores_parent_review_md(self) -> None:
        repo, _, _ = self._github_repo("parent-review")
        review_file = repo / "docs" / "goals" / "parent" / "review.md"
        review_file.parent.mkdir(parents=True)
        review_file.write_text("round 1\n", encoding="utf-8")
        self._git(repo, "add", str(review_file))
        self._git(repo, "commit", "-m", "add parent review")
        review_file.write_text("round 2\n", encoding="utf-8")

        self.assertEqual(git_ops._unexpected_baseline_changes(repo, "goal/parent"), [])
        self.assertEqual(
            git_ops._unexpected_baseline_changes(repo, "main"),
            ["docs/goals/parent/review.md"],
        )

        (repo / "tracked.txt").write_text("dirty\n", encoding="utf-8")
        self.assertEqual(git_ops._unexpected_baseline_changes(repo, "goal/parent"), ["tracked.txt"])

    def test_sync_pr_base_pushes_ahead_goal_branch_but_rejects_ahead_main(self) -> None:
        repo, _, origin = self._github_repo("sync-ahead")
        self._git(repo, "checkout", "-b", "goal/parent")
        self._git(repo, "push", "-u", "origin", "goal/parent")
        (repo / "parent.txt").write_text("ahead\n", encoding="utf-8")
        self._git(repo, "add", "parent.txt")
        self._git(repo, "commit", "-m", "ahead on parent")

        git_ops._sync_pr_base(repo, "goal/parent")
        self.assertEqual(
            self._git(repo, "rev-parse", "HEAD"),
            self._git(repo, "rev-parse", "origin/goal/parent"),
        )

        self._git(repo, "checkout", "main")
        (repo / "main.txt").write_text("ahead main\n", encoding="utf-8")
        self._git(repo, "add", "main.txt")
        self._git(repo, "commit", "-m", "ahead on main")
        with self.assertRaisesRegex(RuntimeError, "本地 main 有未推送提交"):
            git_ops._sync_pr_base(repo, "main")

    def test_merge_pr_rejects_staged_file_before_remote_merge(self) -> None:
        repo, wt, origin = self._github_repo("staged-base")
        staged = repo / "staged.txt"
        staged.write_text("staged change\n", encoding="utf-8")
        self._git(repo, "add", "staged.txt")
        gh_patch, _ = self._gh_mock(repo, wt, origin)
        with patch("goal_cli.git_ops.use_github_pr", return_value=True), gh_patch as mock_run:
            with self.assertRaisesRegex(RuntimeError, "基线工作区存在未提交改动"):
                git_ops.merge_pr(wt, repo, "main", "goal/demo", "17")
        self.assertFalse(any(c.args[0][:3] == ["gh", "pr", "merge"] for c in mock_run.call_args_list))
        self.assertEqual(self._git(repo, "status", "--porcelain", "--untracked-files=no"), "A  staged.txt")

    def test_merge_pr_rejects_head_or_base_mismatch_before_remote_merge(self) -> None:
        for mismatch in ("head", "base"):
            with self.subTest(mismatch=mismatch):
                repo, wt, origin = self._github_repo(f"mismatch-{mismatch}")
                gh_patch, data = self._gh_mock(repo, wt, origin)
                if mismatch == "head":
                    (wt / "goal.txt").write_text("现场修改")
                    self._git(wt, "commit", "-am", "未推送的现场提交")
                else:
                    data["baseRefName"] = "other"
                with patch("goal_cli.git_ops.use_github_pr", return_value=True), gh_patch as mocked:
                    with self.assertRaises(RuntimeError):
                        git_ops.merge_pr(wt, repo, "main", "goal/demo", "17")
                self.assertFalse(any(c.args[0][:3] == ["gh", "pr", "merge"] for c in mocked.call_args_list))

    def test_verify_merge_requires_confirmed_pr_and_base_ancestry(self) -> None:
        repo, wt, origin = self._github_repo("verify")
        gh_patch, data = self._gh_mock(repo, wt, origin, merged=True)
        with gh_patch:
            with self.assertRaisesRegex(RuntimeError, "merge-base"):
                git_ops.verify_merge(wt, repo, "17", "main")
            self._git(repo, "fetch", "origin", "main")
            self._git(repo, "merge", "--ff-only", "FETCH_HEAD")
            git_ops.verify_merge(wt, repo, "17", "main")
            data["headRefOid"] = "wrong"
            with self.assertRaisesRegex(RuntimeError, "提交不一致"):
                git_ops.verify_merge(wt, repo, "17", "main")

    def test_check_goal_worktree_rejects_tracked_changes(self) -> None:
        _, wt, _ = self._github_repo("dirty-wt")
        (wt / "tracked.txt").write_text("changed\n", encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "存在未提交改动"):
            git_ops.check_goal_worktree(wt, "demo")


if __name__ == "__main__":
    unittest.main()
