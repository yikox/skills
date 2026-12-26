"""goal CLI 主入口：TUI 看板、goal run <slug> 与 goal config。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from goal_cli import config as cfg_mod
from goal_cli import git_ops, pipeline, registry, tui


def _cmd_run(slug_arg: str | None) -> int:
    cwd = Path.cwd().resolve()
    repo_root = git_ops.get_repo_root(cwd)
    if repo_root is None:
        print("错误：请在 Git 仓库目录内执行 goal run", file=sys.stderr)
        return 1

    registry.register_repo(repo_root)
    active_goals = registry.discover_repo_goals(repo_root, include_archived=False)
    if not active_goals:
        print("错误：当前仓库下未找到活跃的 docs/goals/<slug>/goal.md", file=sys.stderr)
        return 1

    target_slug = slug_arg
    if not target_slug:
        if len(active_goals) == 1:
            target_slug = active_goals[0].slug
        else:
            slugs = ", ".join(g.slug for g in active_goals)
            print(f"错误：存在多个活跃目标，请指定 slug（可选: {slugs}）", file=sys.stderr)
            return 1

    matched = [g for g in active_goals if g.slug == target_slug]
    if not matched:
        print(f"错误：未找到目标 docs/goals/{target_slug}/goal.md", file=sys.stderr)
        return 1

    if matched[0].status == "awaiting_human":
        raise RuntimeError("目标待人工验收，请使用 goal accept 或 goal feedback")
    session_name = pipeline.launch_worker(matched[0])
    print(f"已启动后台脱手执行：{target_slug}")
    print(f"tmux 会话：{session_name}（运行 `goal` 打开看板查看进度或按 Enter 钻入实时现场）")
    return 0


def _cmd_config(args: argparse.Namespace) -> int:
    repo_root = git_ops.get_repo_root(Path.cwd())
    action = args.config_action or "show"
    if action == "path":
        print(f"全局配置: {cfg_mod.get_global_config_path()}")
        if repo_root is not None:
            print(f"项目覆盖: {cfg_mod.get_local_config_path(repo_root)}")
        return 0
    if action == "show":
        effective = cfg_mod.load_config(repo_root)
        print(json.dumps(effective, ensure_ascii=False, indent=2))
        return 0
    if action == "set":
        if not args.key or args.value is None:
            print("用法: goal config set <key> <value> [--local]", file=sys.stderr)
            return 2
        saved = cfg_mod.set_config_value(args.key, args.value, repo_path=repo_root, local=args.local)
        print(f"已更新配置: {saved}")
        return 0
    return 2


def main(argv: list[str] | None = None) -> int:
    """CLI 主分发函数。"""
    parser = argparse.ArgumentParser(prog="goal", description="goal 套件：TUI 后台任务看板与脱手流水线")
    sub = parser.add_subparsers(dest="command")

    p_run = sub.add_parser("run", help="在后台 tmux 会话中启动或继续执行指定 goal")
    p_run.add_argument("slug", nargs="?", help="目标 slug；当前仓库仅有一个活跃目标时可省略")

    accept = sub.add_parser("accept", help="验收通过，合并并归档")
    accept.add_argument("slug", nargs="?")
    feedback = sub.add_parser("feedback", help="原地打回修复并重审")
    feedback.add_argument("slug", nargs="?")
    feedback.add_argument("message")

    p_cfg = sub.add_parser("config", help="查看或修改分角色 CLI 与模型配置")
    p_cfg_sub = p_cfg.add_subparsers(dest="config_action")
    p_cfg_sub.add_parser("show", help="显示当前生效配置")
    p_cfg_sub.add_parser("path", help="显示配置文件路径")
    p_cfg_set = p_cfg_sub.add_parser("set", help="设置配置项（如 roles.review.cli claude）")
    p_cfg_set.add_argument("key", help="配置键路径")
    p_cfg_set.add_argument("value", help="配置值")
    p_cfg_set.add_argument("--local", action="store_true", help="写入当前项目 .goal/config.json")

    p_worker = sub.add_parser("_worker", help=argparse.SUPPRESS)
    p_worker.add_argument("repo_root")
    p_worker.add_argument("slug")

    args = parser.parse_args(argv)

    if args.command is None:
        cwd = Path.cwd().resolve()
        repo_root = git_ops.get_repo_root(cwd)
        if repo_root is not None:
            registry.register_repo(repo_root)
        return tui.run_tui(cwd=repo_root or cwd)

    try:
        if args.command in ("accept", "feedback"):
            root = git_ops.get_repo_root()
            if not root:
                raise RuntimeError("请在 Git 仓库内执行验收操作")
            print(pipeline.human_action(root, args.slug, getattr(args, "message", None)))
            return 0
        if args.command == "run":
            return _cmd_run(args.slug)
        if args.command == "config":
            return _cmd_config(args)
        if args.command == "_worker":
            return pipeline.run_pipeline(Path(args.repo_root).resolve(), args.slug)
        return 2
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
