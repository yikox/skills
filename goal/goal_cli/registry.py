"""本机跨仓库目标发现、状态持久化与事件时间线。"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from goal_cli import tmux_ops

STATUS_LABELS = {
    "idle": "待启动",
    "running": "开发中",
    "reviewing": "审稿中",
    "fixing": "修复中",
    "supervising": "管理员裁决",
    "awaiting_human": "待人工验收",
    "paused": "暂停待处理",
    "archived": "已归档",
}

ACTIVE_STATUSES = {"idle", "running", "reviewing", "fixing", "supervising", "paused", "awaiting_human"}


@dataclass
class GoalRecord:
    """单个 goal 的完整视图数据（用于 TUI 看板与 CLI 调度）。"""

    repo_root: Path
    repo_name: str
    slug: str
    title: str
    base_branch: str
    created: str
    goal_path: Path
    goal_content: str
    is_archived: bool
    status: str = "idle"
    current_role: str = ""
    current_cli: str = ""
    current_model: str = ""
    pr_url: str = ""
    pr_number: str = ""
    tmux_session: str = ""
    worktree_path: str = ""
    supervisor_count: int = 0
    pause_reasons: list[str] = field(default_factory=list)
    human_checklist: list[str] = field(default_factory=list)
    events: list[dict[str, str]] = field(default_factory=list)
    updated_at: str = ""

    @property
    def status_label(self) -> str:
        return STATUS_LABELS.get(self.status, self.status)


def get_state_root() -> Path:
    """返回状态存储根目录，支持 GOAL_STATE_DIR 覆盖。"""
    override = os.environ.get("GOAL_STATE_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".local" / "state" / "goal"


def _registry_path() -> Path:
    return get_state_root() / "registry.json"


def _run_dir(repo_root: Path, slug: str) -> Path:
    repo_hash = hashlib.sha1(str(repo_root.resolve()).encode("utf-8")).hexdigest()[:10]
    return get_state_root() / "runs" / f"{repo_hash}-{slug}"


def register_repo(repo_root: str | Path) -> None:
    """将 Git 仓库绝对路径登记到本机仓库注册表。"""
    resolved = str(Path(repo_root).resolve())
    reg_file = _registry_path()
    reg_file.parent.mkdir(parents=True, exist_ok=True)
    repos: list[str] = []
    if reg_file.is_file():
        try:
            data = json.loads(reg_file.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("repos"), list):
                repos = [str(r) for r in data["repos"] if Path(r).is_dir()]
        except (OSError, json.JSONDecodeError):
            repos = []
    if resolved not in repos:
        repos.append(resolved)
    reg_file.write_text(json.dumps({"repos": repos}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def list_registered_repos() -> list[Path]:
    """读取所有已登记且仍存在的仓库路径。"""
    reg_file = _registry_path()
    if not reg_file.is_file():
        return []
    try:
        data = json.loads(reg_file.read_text(encoding="utf-8"))
        raw = data.get("repos", []) if isinstance(data, dict) else []
    except (OSError, json.JSONDecodeError):
        return []
    result: list[Path] = []
    for item in raw:
        p = Path(item)
        if p.is_dir() and p not in result:
            result.append(p)
    return result


def parse_frontmatter(text: str) -> dict[str, str]:
    """解析 goal.md 顶部极简 YAML frontmatter。"""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    meta: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip().strip('"').strip("'")
    return meta


def load_run_state(repo_root: Path, slug: str) -> dict[str, Any]:
    """读取目标的运行态 state.json。"""
    state_file = _run_dir(repo_root, slug) / "state.json"
    if not state_file.is_file():
        return {}
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_run_state(repo_root: Path, slug: str, updates: dict[str, Any]) -> dict[str, Any]:
    """合并更新目标的运行态 state.json。"""
    rdir = _run_dir(repo_root, slug)
    rdir.mkdir(parents=True, exist_ok=True)
    current = load_run_state(repo_root, slug)
    current.update(updates)
    current["updated_at"] = datetime.now().isoformat(timespec="seconds")
    (rdir / "state.json").write_text(json.dumps(current, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return current


def append_event(
    repo_root: Path,
    slug: str,
    role: str,
    message: str,
    cli: str = "",
    model: str = "",
) -> None:
    """追加一条阶段动态到 events.jsonl。"""
    rdir = _run_dir(repo_root, slug)
    rdir.mkdir(parents=True, exist_ok=True)
    entry = {
        "ts": datetime.now().strftime("%H:%M"),
        "role": role,
        "cli": cli,
        "model": model,
        "message": message,
    }
    with (rdir / "events.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def load_events(repo_root: Path, slug: str, limit: int = 50) -> list[dict[str, str]]:
    """读取目标最近若干条阶段动态。"""
    ev_file = _run_dir(repo_root, slug) / "events.jsonl"
    if not ev_file.is_file():
        return []
    events: list[dict[str, str]] = []
    try:
        for line in ev_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            if isinstance(item, dict):
                events.append({k: str(v) for k, v in item.items()})
    except (OSError, json.JSONDecodeError):
        return []
    return events[-limit:]


def _build_record(repo_root: Path, goal_file: Path, is_archived: bool) -> GoalRecord:
    content = goal_file.read_text(encoding="utf-8")
    meta = parse_frontmatter(content)
    slug = meta.get("slug") or goal_file.parent.name
    title = meta.get("title") or slug
    base_branch = meta.get("base_branch") or "main"
    created = meta.get("created") or ""

    state = load_run_state(repo_root, slug)
    status = "archived" if is_archived else str(state.get("status") or "idle")
    session_name = str(state.get("tmux_session") or tmux_ops.build_session_name(slug))

    # 若状态标为运行中但 tmux 会话已意外退出，修正为 paused 提示人工排查
    if not is_archived and status in ("running", "reviewing", "fixing", "supervising"):
        if state.get("tmux_session") and not tmux_ops.has_session(session_name):
            if not os.environ.get("GOAL_SKIP_TMUX_SYNC"):
                status = "paused"

    return GoalRecord(
        repo_root=repo_root,
        repo_name=repo_root.name,
        slug=slug,
        title=title,
        base_branch=base_branch,
        created=created,
        goal_path=goal_file,
        goal_content=content,
        is_archived=is_archived,
        status=status,
        current_role=str(state.get("current_role") or ""),
        current_cli=str(state.get("current_cli") or ""),
        current_model=str(state.get("current_model") or ""),
        pr_url=str(state.get("pr_url") or ""),
        pr_number=str(state.get("pr_number") or ""),
        tmux_session=session_name,
        worktree_path=str(state.get("worktree_path") or ""),
        supervisor_count=int(state.get("supervisor_count") or 0),
        pause_reasons=[str(x) for x in state.get("pause_reasons", [])],
        human_checklist=[str(x) for x in state.get("human_checklist", [])],
        events=load_events(repo_root, slug),
        updated_at=str(state.get("updated_at") or ""),
    )


def discover_repo_goals(repo_root: Path, include_archived: bool = False) -> list[GoalRecord]:
    """扫描单个仓库内的活跃或归档 goal.md。"""
    records: list[GoalRecord] = []
    seen = set()
    # 父分支内起草的子目标与主工作区共用仓库身份，忽略从基线继承的文档副本。
    roots = [repo_root, *sorted((repo_root / ".git" / "goal-worktrees").glob("*"))]
    for root in roots:
        goals = root / "docs" / "goals"
        for gf in sorted(goals.glob("*/goal.md")):
            if gf.parent.name == "archive" or not gf.is_file():
                continue
            rec = _build_record(repo_root, gf, is_archived=False)
            if root != repo_root and rec.base_branch != f"goal/{root.name}":
                continue
            if rec.slug not in seen and rec.status != "archived":
                seen.add(rec.slug)
                records.append(rec)
    if include_archived:
        for root in roots:
            for gf in sorted((root / "docs/goals/archive").glob("*/goal.md"), reverse=True):
                rec = _build_record(repo_root, gf, is_archived=True)
                if root != repo_root and rec.base_branch != f"goal/{root.name}":
                    continue
                if rec.slug not in seen:
                    seen.add(rec.slug)
                    records.append(rec)
    return records


def discover_all_goals(cwd: Path | None = None, include_archived: bool = False) -> list[GoalRecord]:
    """扫描本机所有已登记仓库的 goal。"""
    repos = list_registered_repos()
    if cwd is not None:
        resolved_cwd = cwd.resolve()
        if resolved_cwd not in repos and (resolved_cwd / "docs" / "goals").is_dir():
            repos.insert(0, resolved_cwd)

    all_records: list[GoalRecord] = []
    for repo in repos:
        all_records.extend(discover_repo_goals(repo, include_archived=include_archived))

    priority = {"awaiting_human": 0, "paused": 0, "running": 1, "reviewing": 1, "fixing": 1, "supervising": 1, "idle": 2, "archived": 3}
    all_records.sort(key=lambda r: (priority.get(r.status, 9), r.repo_name, r.slug))
    return all_records
