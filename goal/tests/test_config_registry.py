"""测试配置管理与跨仓库目标发现。"""

from __future__ import annotations

import io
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

    def test_merge_pr_skips_delete_branch_and_handles_already_merged(self) -> None:
        repo = self.root / "repo"
        wt = self.root / "wt"
        repo.mkdir()
        wt.mkdir()
        with patch("goal_cli.git_ops.use_github_pr", return_value=True), patch(
            "goal_cli.git_ops.sync_base_branch"
        ), patch("goal_cli.git_ops.get_head_short_sha", return_value="abc1234"):
            # 1. 已合并场景应幂等直接返回 mergeCommit
            with patch(
                "subprocess.run",
                return_value=subprocess.CompletedProcess(
                    args=[], returncode=0, stdout='{"state":"MERGED","mergeCommit":{"oid":"deadbeef123"}}', stderr=""
                ),
            ) as mock_view:
                sha = git_ops.merge_pr(wt, repo, "main", "goal/demo", "1")
                self.assertEqual(sha, "deadbee")
                self.assertEqual(mock_view.call_count, 1)

            # 2. 未合并场景应从 repo_root 执行 gh pr merge --squash（不带 --delete-branch）
            with patch("goal_cli.git_ops.get_pr_merge_commit", return_value=None), patch(
                "subprocess.run", return_value=subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")
            ) as mock_merge:
                sha2 = git_ops.merge_pr(wt, repo, "main", "goal/demo", "1")
                self.assertEqual(sha2, "abc1234")
                self.assertEqual(mock_merge.call_args[0][0], ["gh", "pr", "merge", "1", "--squash"])
                self.assertEqual(mock_merge.call_args.kwargs["cwd"], str(repo))


if __name__ == "__main__":
    unittest.main()
