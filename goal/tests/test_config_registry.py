"""测试配置管理与跨仓库目标发现。"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

GOAL_ROOT = Path(__file__).resolve().parent.parent
if str(GOAL_ROOT) not in sys.path:
    sys.path.insert(0, str(GOAL_ROOT))

from goal_cli import config, main, registry  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
