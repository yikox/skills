"""Git、Worktree、GitHub PR 与归档操作封装。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path


def _run_git(cwd: Path, args: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if check and res.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 失败: {res.stderr.strip() or res.stdout.strip()}")
    return res


def get_repo_root(path: str | Path | None = None) -> Path | None:
    """探测给定路径所在的 Git 仓库根目录。"""
    target = Path(path or Path.cwd()).resolve()
    res = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=str(target),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return None
    return Path(res.stdout.strip()).resolve()


def _has_origin(repo_root: Path) -> bool:
    res = _run_git(repo_root, ["remote", "get-url", "origin"], check=False)
    return res.returncode == 0 and bool(res.stdout.strip())


def use_github_pr(repo_root: Path) -> bool:
    """判断是否应走 GitHub gh CLI 创建和合并 PR。"""
    if os.environ.get("GOAL_LOCAL_GIT_ONLY") == "1":
        return False
    if not shutil.which("gh"):
        return False
    res = _run_git(repo_root, ["remote", "get-url", "origin"], check=False)
    if res.returncode != 0:
        return False
    url = res.stdout.strip()
    return "github.com" in url


def sync_base_branch(repo_root: Path, base_branch: str) -> None:
    """尽量同步基线分支（有 origin 且存在对应远端分支时）。"""
    if _has_origin(repo_root):
        _run_git(repo_root, ["fetch", "origin", base_branch], check=False)
        cur = _run_git(repo_root, ["rev-parse", "--abbrev-ref", "HEAD"], check=False).stdout.strip()
        if cur == base_branch:
            _run_git(repo_root, ["merge", "--ff-only", f"origin/{base_branch}"], check=False)


def ensure_worktree(repo_root: Path, slug: str, base_branch: str) -> Path:
    """为 goal/<slug> 创建或复用独立 git worktree。"""
    branch = f"goal/{slug}"
    wt_dir = repo_root / ".git" / "goal-worktrees" / slug
    if wt_dir.is_dir() and (wt_dir / ".git").exists():
        return wt_dir

    wt_dir.parent.mkdir(parents=True, exist_ok=True)
    sync_base_branch(repo_root, base_branch)

    branch_exists = _run_git(repo_root, ["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"], check=False).returncode == 0
    if branch_exists:
        _run_git(repo_root, ["worktree", "add", str(wt_dir), branch])
    else:
        start_ref = f"origin/{base_branch}"
        has_origin_ref = _run_git(repo_root, ["show-ref", "--verify", "--quiet", f"refs/remotes/{start_ref}"], check=False).returncode == 0
        ref = start_ref if has_origin_ref else base_branch
        _run_git(repo_root, ["worktree", "add", "-b", branch, str(wt_dir), ref])
    return wt_dir


def get_head_short_sha(cwd: Path) -> str:
    """获取当前 HEAD 短 SHA。"""
    res = _run_git(cwd, ["rev-parse", "--short", "HEAD"], check=False)
    return res.stdout.strip() if res.returncode == 0 else ""


def get_diff_text(cwd: Path, base_branch: str, max_chars: int = 24000) -> str:
    """获取相对基线分支的 diff，用于审稿上下文。"""
    res = _run_git(cwd, ["diff", f"{base_branch}...HEAD"], check=False)
    text = res.stdout if res.returncode == 0 else ""
    if len(text) > max_chars:
        return text[:max_chars] + "\n\n[diff 已截断]"
    return text


def has_uncommitted_changes(cwd: Path) -> bool:
    """检查工作区是否存在未提交改动。"""
    res = _run_git(cwd, ["status", "--porcelain"], check=False)
    return bool(res.stdout.strip())


def commit_all(cwd: Path, message: str) -> str:
    """暂存并提交当前 worktree 的全部改动，返回短 SHA；无改动返回空串。"""
    if not has_uncommitted_changes(cwd):
        return ""
    _run_git(cwd, ["add", "-A"])
    _run_git(cwd, ["commit", "-m", message])
    return get_head_short_sha(cwd)


def push_branch(cwd: Path, branch: str) -> None:
    """推送分支到 origin（无 origin 时跳过）。"""
    if not _has_origin(cwd):
        return
    _run_git(cwd, ["push", "-u", "origin", branch])


def create_or_get_pr(cwd: Path, base_branch: str, branch: str, title: str, body: str) -> tuple[str, str]:
    """创建或复用 PR，返回 (pr_number, pr_url)。非 GitHub 环境返回本地占位标识。"""
    if not use_github_pr(cwd):
        return ("LOCAL", f"local://{branch}")

    view = subprocess.run(
        ["gh", "pr", "view", branch, "--json", "number,url,state"],
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if view.returncode == 0 and view.stdout.strip():
        data = json.loads(view.stdout)
        if data.get("state") == "OPEN":
            return (str(data["number"]), str(data["url"]))

    create = subprocess.run(
        ["gh", "pr", "create", "--base", base_branch, "--head", branch, "--title", title, "--body", body],
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if create.returncode != 0:
        raise RuntimeError(f"创建 PR 失败: {create.stderr.strip()}")
    url = create.stdout.strip().splitlines()[-1]
    num = url.rstrip("/").split("/")[-1]
    return (num, url)


def comment_pr(cwd: Path, pr_ref: str, body: str) -> None:
    """向 PR 发表评审或修复评论（非 GitHub 环境跳过）。"""
    if not pr_ref or pr_ref == "LOCAL" or not use_github_pr(cwd):
        return
    subprocess.run(
        ["gh", "pr", "comment", pr_ref, "--body", body],
        cwd=str(cwd),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )


def get_pr_merge_commit(cwd: Path, pr_ref: str) -> str | None:
    """若 PR 在远端已合并，返回其合并 commit 短 SHA，否则返回 None。"""
    if not use_github_pr(cwd) or not pr_ref or pr_ref == "LOCAL":
        return None
    res = subprocess.run(
        ["gh", "pr", "view", pr_ref, "--json", "state,mergeCommit"],
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        check=False,
    )
    if res.returncode != 0 or not res.stdout.strip():
        return None
    try:
        data = json.loads(res.stdout)
    except json.JSONDecodeError:
        return None
    if data.get("state") != "MERGED":
        return None
    oid = (data.get("mergeCommit") or {}).get("oid") or ""
    return str(oid)[:7] or "merged"


def merge_pr(
    worktree: Path,
    repo_root: Path,
    base_branch: str,
    branch: str,
    pr_ref: str,
) -> str:
    """合并 PR（GitHub 走 gh pr merge --squash；本地环境直接快进/压缩合并到 base_branch），返回合并 commit SHA。"""
    if use_github_pr(repo_root) and pr_ref and pr_ref != "LOCAL":
        already_merged = get_pr_merge_commit(repo_root, pr_ref)
        if already_merged:
            sync_base_branch(repo_root, base_branch)
            return already_merged
        res = subprocess.run(
            ["gh", "pr", "merge", pr_ref, "--squash"],
            cwd=str(repo_root),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            raise RuntimeError(f"合并 PR 失败: {res.stderr.strip()}")
        sync_base_branch(repo_root, base_branch)
        return get_head_short_sha(repo_root)

    # 本地/测试 Git 仓库合并路径
    cur_branch = _run_git(repo_root, ["rev-parse", "--abbrev-ref", "HEAD"], check=False).stdout.strip()
    if cur_branch != base_branch:
        _run_git(repo_root, ["checkout", base_branch])
    _run_git(repo_root, ["merge", "--no-ff", branch, "-m", f"[goal] 合并 {branch}"])
    if _has_origin(repo_root):
        _run_git(repo_root, ["push", "origin", base_branch], check=False)
    return get_head_short_sha(repo_root)


def archive_goal(
    repo_root: Path,
    slug: str,
    base_branch: str,
    pr_ref: str,
    merged_commit: str,
    review_rounds: int,
    fix_rounds: int,
    delivery_summary: str,
    worktree_path: Path | None = None,
) -> Path:
    """归档 docs/goals/<slug>/ 到 archive/<YYYY-MM-DD>-<slug>/，提交并安全清理 worktree/分支。"""
    cur_branch = _run_git(repo_root, ["rev-parse", "--abbrev-ref", "HEAD"], check=False).stdout.strip()
    if cur_branch != base_branch:
        _run_git(repo_root, ["checkout", base_branch])
    sync_base_branch(repo_root, base_branch)

    src_dir = repo_root / "docs" / "goals" / slug
    today = datetime.now().strftime("%Y-%m-%d")
    arch_base = repo_root / "docs" / "goals" / "archive"
    arch_base.mkdir(parents=True, exist_ok=True)

    dest_dir = arch_base / f"{today}-{slug}"
    suffix = 2
    while dest_dir.exists():
        dest_dir = arch_base / f"{today}-{slug}-{suffix}"
        suffix += 1

    if src_dir.is_dir():
        shutil.move(str(src_dir), str(dest_dir))
    else:
        dest_dir.mkdir(parents=True, exist_ok=True)

    goal_file = dest_dir / "goal.md"
    if goal_file.is_file():
        summary_block = (
            "\n\n## 归档摘要\n"
            f"- **最终状态**：已完成\n"
            f"- **归档日期**：{today}\n"
            f"- **关联 PR**：{pr_ref or '无'}\n"
            f"- **合并 Commit**：{merged_commit or '未知'}\n"
            f"- **审核与修复**：共审核 {review_rounds} 轮、修复 {fix_rounds} 轮\n"
            f"- **交付态验收结果**：{delivery_summary or '全部验收项通过'}\n"
        )
        text = goal_file.read_text(encoding="utf-8").rstrip()
        goal_file.write_text(text + summary_block, encoding="utf-8")

    if has_uncommitted_changes(repo_root):
        _run_git(repo_root, ["add", "docs/goals"])
        _run_git(repo_root, ["commit", "-m", f"[docs] 归档目标 {slug}"])
        if _has_origin(repo_root):
            _run_git(repo_root, ["push", "origin", base_branch], check=False)

    # 清理 worktree 与过程分支
    if worktree_path and worktree_path.is_dir():
        wt_head = get_head_short_sha(worktree_path)
        if wt_head:
            is_anc = _run_git(repo_root, ["merge-base", "--is-ancestor", wt_head, base_branch], check=False)
            if is_anc.returncode == 0:
                _run_git(repo_root, ["worktree", "remove", "--force", str(worktree_path)], check=False)
        else:
            _run_git(repo_root, ["worktree", "remove", "--force", str(worktree_path)], check=False)

    branch = f"goal/{slug}"
    if _run_git(repo_root, ["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"], check=False).returncode == 0:
        _run_git(repo_root, ["branch", "-D", branch], check=False)
    if _has_origin(repo_root):
        _run_git(repo_root, ["push", "origin", "--delete", branch], check=False)

    return dest_dir
