"""后台脱手流水线编排：dev → PR → review → fix ↔ supervisor → merge & archive。"""

from __future__ import annotations

import fcntl
import os
import re
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from goal_cli import config as cfg_mod
from goal_cli import git_ops, notify, registry, runners, tmux_ops

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"

DEV_EXECUTION_RULES = """\
1. 校验目标文档：读取 goal.md，确认最终形态、AC-* 验收标准与交付态验收方式清晰无歧义；若存在核心缺失或歧义，立即非零退出并明确指出需要修改 goal.md 的具体点。
2. 最简可靠实现：严格对齐 goal.md 的“最终形态与体验”，优先复用仓库现有组件、样式体系与架构，保持改动简洁聚焦。
3. 自动化测试与交付态实测验收：为新增逻辑与关键边界编写或更新测试，跑通构建、lint 与测试套件；严格按 goal.md 中的交付态验收方式执行真实验证，逐条核对 AC-*。若 goal.md 包含“人工签收项”，需确保对应功能实现、单元/集成测试与可交付产物就绪，无需尝试突破无头环境权限限制。
4. 职责边界：只负责在当前 worktree 中完成代码实现、测试与交付态验收；不要自行执行 `goal run`、提交 PR 或归档，提交与后续审修、合并、归档由外层流水线自动接管。"""

SUPERVISOR_OUTPUT_RULES = """\
输出规范：
- 末尾必须明确给出 `DECISION: RETRY_EXECUTION`（附 `GUIDANCE:`）或 `DECISION: PAUSE_FOR_HUMAN`（附 `REASON:`）。
- 当需要暂停等人工介入时，`REASON:` 只写 1–2 句直接可执行的话：写清需要用户手动做什么（如关闭某个正在运行的应用、完成授权或修改 goal.md 哪一点），以及完成后继续运行 `goal run` 会接着做什么；严禁写“本轮并非执行侧未改到位”“自动化流水线客观不可继续”这类定性解释或背景废话。"""


def _load_prompt(name: str) -> str:
    prompt_file = PROMPTS_DIR / f"{name}.md"
    if prompt_file.is_file():
        return prompt_file.read_text(encoding="utf-8")
    return ""


def _parse_verdict(text: str) -> str:
    m = re.search(r"VERDICT:\s*(APPROVE|AWAITING_HUMAN|REQUEST_CHANGES|BLOCKED_HUMAN)", text)
    if m:
        return m.group(1)
    if "AWAITING_HUMAN" in text:
        return "AWAITING_HUMAN"
    if "APPROVE" in text and "REQUEST_CHANGES" not in text:
        return "APPROVE"
    if "BLOCKED_HUMAN" in text:
        return "BLOCKED_HUMAN"
    return "REQUEST_CHANGES"


def _extract_human_checklist(text: str) -> list[str]:
    """从审稿输出中提取人工签收清单（HUMAN_CHECKLIST 或对应小节列表项）。"""
    items: list[str] = []
    in_section = False
    for raw in text.splitlines():
        stripped = raw.strip()
        if stripped.startswith("HUMAN_CHECKLIST:") or re.match(
            r"^#{2,3}\s*(人工签收清单|待人工核验|待人工签收)", stripped
        ):
            in_section = True
            after = stripped.split(":", 1)[1].strip() if stripped.startswith("HUMAN_CHECKLIST:") else ""
            if after:
                items.append(after)
            continue
        if in_section:
            if stripped.startswith(("## ", "### ", "VERDICT:")):
                break
            m = re.match(r"^(?:[-*]|\d+\.)\s+(.+)$", stripped)
            if m:
                items.append(m.group(1).strip())
    return items or ["自动验收与审稿已通过，请按 goal.md 核验人工签收项后执行 goal accept 放行合并"]


def _parse_supervisor_decision(text: str) -> tuple[str, list[str]]:
    decision = "PAUSE_FOR_HUMAN"
    m = re.search(r"DECISION:\s*(RETRY_EXECUTION|PAUSE_FOR_HUMAN|PAUSE_FOR_GOAL_UPDATE)", text)
    if m:
        decision = "RETRY_EXECUTION" if m.group(1) == "RETRY_EXECUTION" else "PAUSE_FOR_HUMAN"

    reasons: list[str] = []
    in_tag = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(("GUIDANCE:", "REASON:", "REASONS:")):
            in_tag = True
            cleaned = re.sub(r"^(GUIDANCE|REASON|REASONS):\s*", "", stripped).strip()
            if cleaned:
                reasons.append(cleaned)
            continue
        if in_tag and stripped.startswith(("- ", "* ")):
            cleaned = stripped[2:].strip()
            if cleaned:
                reasons.append(cleaned)
        elif in_tag and stripped and not stripped.startswith("DECISION:"):
            reasons.append(stripped)
        elif in_tag and not stripped:
            in_tag = False
    if not reasons and text.strip():
        reasons.append(text.strip().splitlines()[-1][:200])
    return decision, reasons


def _set_stage(
    repo_root: Path,
    slug: str,
    status: str,
    role: str,
    role_cfg: dict[str, Any],
    message: str,
    extra_state: dict[str, Any] | None = None,
) -> None:
    cli = str(role_cfg.get("cli") or "")
    model = str(role_cfg.get("model") or "")
    updates: dict[str, Any] = {
        "status": status,
        "current_role": role,
        "current_cli": cli,
        "current_model": model,
    }
    if extra_state:
        updates.update(extra_state)
    registry.save_run_state(repo_root, slug, updates)
    registry.append_event(repo_root, slug, role, message, cli=cli, model=model)
    if os.environ.get("GOAL_QUIET_STREAM") != "1":
        now = datetime.now().strftime("%H:%M")
        model_part = f"/{model}" if model else ""
        cli_part = f"{cli}{model_part}" if cli else "-"
        print(f"\n=== [{now}] [{role} · {cli_part}] {message} ===", flush=True)


def _pause_with_reasons(
    repo_root: Path,
    slug: str,
    role_cfg: dict[str, Any],
    reasons: list[str],
    supervisor_count: int,
) -> int:
    _set_stage(
        repo_root,
        slug,
        status="paused",
        role="supervisor",
        role_cfg=role_cfg,
        message=f"已暂停待处理：{reasons[0] if reasons else '需要修改 goal.md'}",
        extra_state={"pause_reasons": reasons, "supervisor_count": supervisor_count},
    )
    notify.send_notification(f"goal 暂停待处理: {slug}", reasons[0] if reasons else "请查看 TUI 中的修改建议")
    print(f"\n[goal] 任务 {slug} 已暂停，请检查并更新 goal.md 后继续：")
    for idx, item in enumerate(reasons, 1):
        print(f"  {idx}. {item}")
    return 2


def launch_worker(rec: registry.GoalRecord, feedback: str = "") -> str:
    """先登记状态再启动，避免快速结束的 worker 被覆盖。"""
    root, slug = rec.repo_root, rec.slug
    previous = registry.load_run_state(root, slug)
    if rec.status not in ("idle", "paused") and not feedback:
        return rec.tmux_session
    _base_root(rec)
    session = tmux_ops.build_session_name(slug)
    if tmux_ops.has_session(session):
        # 老会话可能留在交互 shell，不能杀掉用户的现场。
        session += datetime.now().strftime("-%H%M%S%f")
    updates = {
        "tmux_session": session,
        "status": "fixing" if feedback else "running",
        "pending_feedback": feedback,
        "resume_paused": rec.status == "paused",
    }
    registry.save_run_state(root, slug, updates)
    try:
        script = Path(__file__).resolve().parent.parent / "bin/goal"
        tmux_ops.start_detached_session(session, root, ["python3", str(script), "_worker", str(root), slug])
    except Exception:
        registry.save_run_state(root, slug, {key: previous.get(key) for key in updates})
        raise
    return session


def _base_root(rec: registry.GoalRecord) -> Path:
    if not rec.base_branch.startswith("goal/"):
        return rec.repo_root
    parent = rec.base_branch.split("/", 1)[1]
    active = registry.discover_repo_goals(rec.repo_root)
    if parent == rec.slug or not any(g.slug == parent for g in active):
        raise RuntimeError(f"未找到活跃父目标 {parent}")
    path = rec.repo_root / ".git/goal-worktrees" / parent
    if not (path / ".git").is_file() or git_ops.current_branch(path) != rec.base_branch:
        raise RuntimeError(f"父目标 {parent} 的工作区缺失或分支不匹配")
    return path


def _finish(rec: registry.GoalRecord) -> str:
    root, slug = rec.repo_root, rec.slug
    branch = f"goal/{slug}"
    children = [g.slug for g in registry.discover_repo_goals(root) if g.base_branch == branch]
    if children:
        raise RuntimeError("请先完成或清理未归档的子目标：" + "、".join(children))
    base = _base_root(rec)
    state = registry.load_run_state(root, slug)
    if not rec.pr_number or state.get("base_branch", rec.base_branch) != rec.base_branch:
        raise RuntimeError(f"{slug} 缺少 PR 或目标基线已变化，请核对后重试")
    if not rec.worktree_path:
        raise RuntimeError(f"{slug} 缺少隔离工作区路径")
    worktree = Path(rec.worktree_path)
    git_ops.check_goal_worktree(worktree, slug)
    merged = git_ops.merge_pr(worktree, base, rec.base_branch, branch, rec.pr_number)
    git_ops.verify_merge(worktree, base, rec.pr_number, rec.base_branch)
    archive = git_ops.archive_goal(
        repo_root=base, slug=slug, base_branch=rec.base_branch,
        pr_ref=rec.pr_url or rec.pr_number, merged_commit=merged,
        review_rounds=state.get("review_round", 0), fix_rounds=state.get("fix_round", 0),
        delivery_summary="交付态验收与独立审稿全部通过",
        worktree_path=worktree, goal_path=rec.goal_path,
    )
    message = f"{slug} 已合并 ({merged}) 并归档至 {archive.name}"
    registry.save_run_state(
        root,
        slug,
        {"status": "archived", "current_role": "archive", "current_cli": "", "current_model": "", "human_checklist": []},
    )
    registry.append_event(root, slug, "archive", message)
    notify.send_notification(f"goal 已完成归档: {slug}", message)
    return message


@contextmanager
def _repo_lock(repo_root: Path):
    # checkout 会替换 HEAD 文件，使用独立文件保证等待者始终锁定同一 inode。
    with (repo_root / ".git" / "goal-finish.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def human_action(repo_root: Path, slug: str | None, feedback: str | None = None) -> str:
    """CLI 与看板共用验收入口，串行复核状态和执行动作。"""
    with _repo_lock(repo_root):
        goals = registry.discover_repo_goals(repo_root, include_archived=True)
        if not slug:
            waiting = [g for g in goals if g.status == "awaiting_human"]
            if len(waiting) != 1:
                names = "、".join(g.slug for g in waiting)
                raise RuntimeError(f"多个待人工验收目标，请指定 slug：{names}" if names else "当前仓库没有待人工验收目标")
            slug = waiting[0].slug
        rec = next((g for g in goals if g.slug == slug), None)
        if not rec or rec.status != "awaiting_human":
            label = rec.status_label if rec else "未找到目标"
            raise RuntimeError(f"{slug} 当前状态为{label}，仅待人工验收的目标可合并或反馈")
        if feedback is None:
            return _finish(rec)
        if not feedback.strip():
            return "反馈为空，已取消"
        if (not rec.pr_number or not rec.worktree_path or not (Path(rec.worktree_path) / ".git").is_file()
                or git_ops.current_branch(Path(rec.worktree_path)) != f"goal/{slug}"):
            raise RuntimeError(f"{slug} 缺少原工作区或 PR，无法打回")
        launch_worker(rec, feedback.strip())
        return f"{slug} 已提交反馈，后台修复与重审已启动"


def run_pipeline(repo_root: Path, slug: str) -> int:
    """执行单个 goal 的完整后台流水线。"""
    rec = next((g for g in registry.discover_repo_goals(repo_root) if g.slug == slug), None)
    if not rec:
        raise FileNotFoundError(f"未找到目标文档: {slug}")
    if rec.status == "awaiting_human":
        raise RuntimeError("目标待人工验收，请使用 accept 或 feedback")
    _base_root(rec)
    goal_text = rec.goal_content
    base_branch = rec.base_branch
    title = rec.title
    branch = f"goal/{slug}"

    cfg = cfg_mod.load_config(repo_root)
    roles = cfg.get("roles", {})
    max_sup = int(cfg.get("max_supervisor_interventions") or 5)
    session_name = rec.tmux_session

    prev_state = registry.load_run_state(repo_root, slug)
    was_paused = prev_state.get("status") == "paused" or prev_state.get("resume_paused")
    feedback = prev_state.get("pending_feedback") or ""
    prev_pause_reasons = [str(x) for x in prev_state.get("pause_reasons", [])]
    supervisor_count = int(prev_state.get("supervisor_count") or 0)

    worktree = git_ops.ensure_worktree(repo_root, slug, base_branch)
    wt_goal_file = worktree / "docs" / "goals" / slug / "goal.md"
    if wt_goal_file.is_file() and wt_goal_file.read_text(encoding="utf-8") != goal_text:
        wt_goal_file.write_text(goal_text, encoding="utf-8")
    registry.save_run_state(
        repo_root,
        slug,
        {
            "tmux_session": session_name,
            "worktree_path": str(worktree),
            "base_branch": base_branch,
            "pause_reasons": [],
            "human_checklist": [],
            "resume_paused": False,
            "started_at": prev_state.get("started_at") or datetime.now().isoformat(timespec="seconds"),
        },
    )

    guidance = ""
    pr_number = str(prev_state.get("pr_number") or "")
    pr_url = str(prev_state.get("pr_url") or "")

    # 1. 开发阶段（若尚未提交任何差异或上次卡在 dev 阶段）
    dev_cfg = roles.get("dev", {})
    if not pr_number:
        while True:
            _set_stage(repo_root, slug, "running", "dev", dev_cfg, "开始开发并准备交付态验收")
            dev_prompt = (
                f"你是开发执行者。请严格按以下目标文档实现全部功能并完成交付态验收：\n\n{goal_text}\n\n"
                f"执行约束：\n{DEV_EXECUTION_RULES}\n"
            )
            if guidance:
                dev_prompt += f"\n管理员纠偏指令：\n{guidance}\n"

            rc, dev_out = runners.run_role("dev", dev_cfg, worktree, dev_prompt, readonly=False)
            if rc == 0:
                commit_sha = git_ops.commit_all(worktree, f"[feature] 实现 {title}")
                git_ops.push_branch(worktree, branch)
                pr_body = f"Goal: `docs/goals/{slug}/goal.md`\n\n开发与交付态验收摘要：\n{dev_out[:1500]}"
                pr_number, pr_url = git_ops.create_or_get_pr(
                    worktree, base_branch, branch, f"[goal] {title}", pr_body
                )
                _set_stage(
                    repo_root,
                    slug,
                    "reviewing",
                    "dev",
                    dev_cfg,
                    f"开发与交付态验收完成，PR {pr_number} ({commit_sha or 'clean'})",
                    extra_state={"pr_number": pr_number, "pr_url": pr_url},
                )
                guidance = ""
                break

            # 开发失败：交给管理员裁决
            sup_cfg = roles.get("supervisor", {})
            _set_stage(repo_root, slug, "supervising", "supervisor", sup_cfg, "开发/验收受阻，管理员介入诊断")
            sup_prompt = (
                f"你是管理员(Supervisor)。开发阶段失败，请判断是执行侧问题还是需人工介入（环境依赖、工具授权或 goal.md 本身问题）。\n"
                f"{SUPERVISOR_OUTPUT_RULES}\n\n目标文档：\n{goal_text}\n\n失败输出：\n{dev_out}"
            )
            rc_sup, sup_out = runners.run_role("supervisor", sup_cfg, worktree, sup_prompt, readonly=True)
            if rc_sup != 0 or sup_out.lstrip().startswith("jetski: no output produced"):
                return _pause_with_reasons(
                    repo_root,
                    slug,
                    sup_cfg,
                    [f"管理员 CLI ({sup_cfg.get('cli')}) 执行失败 (exit={rc_sup}): {sup_out[:300]}"],
                    supervisor_count,
                )
            decision, reasons = _parse_supervisor_decision(sup_out)
            if decision != "RETRY_EXECUTION":
                return _pause_with_reasons(repo_root, slug, sup_cfg, reasons, supervisor_count)

            supervisor_count += 1
            if supervisor_count > max_sup:
                return _pause_with_reasons(
                    repo_root,
                    slug,
                    sup_cfg,
                    [f"管理员连续纠偏已达上限（{max_sup} 次），请人工介入检查"],
                    supervisor_count,
                )
            guidance = "\n".join(reasons)
            _set_stage(
                repo_root,
                slug,
                "running",
                "supervisor",
                sup_cfg,
                f"管理员第 {supervisor_count} 次纠偏打回开发：{guidance[:80]}",
                extra_state={"supervisor_count": supervisor_count},
            )

    # 2. 独立审稿 → 修复 ↔ 管理员循环
    review_cfg = roles.get("review", {})
    fix_cfg = roles.get("fix", {})
    sup_cfg = roles.get("supervisor", {})
    review_round = int(prev_state.get("review_round") or 0)
    fix_round = int(prev_state.get("fix_round") or 0)
    consecutive_request_changes = 0
    already_merged_sha = git_ops.get_pr_merge_commit(repo_root, pr_number) if pr_number else None

    # 若从已创建 PR 的 paused 状态恢复（用户已调整 goal.md），先按最新目标文档执行一次修复再重审；
    # 若上次是因为审稿/管理员 CLI 工具故障暂停，则跳过修复直接重审
    is_cli_error_pause = any("CLI (" in r and "执行失败" in r for r in prev_pause_reasons)
    if not already_merged_sha and pr_number and (feedback or (was_paused and not is_cli_error_pause)):
        fix_round += 1
        _set_stage(
            repo_root,
            slug,
            "fixing",
            "fix",
            fix_cfg,
            f"人工反馈：{feedback}" if feedback else "根据更新后的 goal.md 执行恢复修复",
            extra_state={"review_round": review_round, "fix_round": fix_round},
        )
        resume_prompt = (
            f"你是修复执行者。此前任务因目标文档问题暂停，用户已更新 goal.md，请按最新目标补齐或调整实现并完成交付态验收：\n\n"
            f"最新目标文档：\n{goal_text}\n\n"
            f"此前暂停原因：\n" + "\n".join(prev_pause_reasons) + "\n\n"
            f"规范：\n{_load_prompt('fix')}\n"
        )
        if feedback:
            resume_prompt = (
                f"请按本轮人工反馈修复并复验：{feedback}\n\n目标文档：\n{goal_text}\n"
                f"规范：\n{_load_prompt('fix')}\n"
            )
        rc_resume, resume_out = runners.run_role("fix", fix_cfg, worktree, resume_prompt, readonly=False)
        if rc_resume != 0:
            return _pause_with_reasons(
                repo_root,
                slug,
                sup_cfg,
                [f"恢复修复失败：{resume_out[:120]}"],
                supervisor_count,
            )
        reason = "人工反馈" if feedback else "更新后的 goal.md"
        fix_sha = git_ops.commit_all(worktree, f"[bugfix] 按{reason}修复 {slug}")
        git_ops.push_branch(worktree, branch)
        git_ops.comment_pr(worktree, pr_number, f"已按{reason}完成恢复修复（{fix_sha or 'clean'}）。")
        registry.save_run_state(repo_root, slug, {"pending_feedback": ""})

    while not already_merged_sha:
        review_round += 1
        _set_stage(
            repo_root,
            slug,
            "reviewing",
            "review",
            review_cfg,
            f"开始第 {review_round} 轮独立只读审稿",
            extra_state={"review_round": review_round, "fix_round": fix_round},
        )
        diff_text = git_ops.get_diff_text(worktree, base_branch)
        head_sha = git_ops.get_head_short_sha(worktree)
        review_prompt = (
            f"你是独立只读审稿人（第 {review_round} 轮，commit {head_sha}）。\n"
            f"请严格按以下规范审查目标达成度、风险、代码整洁度与交付态验收证据，"
            f"并在输出末尾明确写出 `VERDICT: APPROVE`、`VERDICT: AWAITING_HUMAN`、`VERDICT: REQUEST_CHANGES` 或 `VERDICT: BLOCKED_HUMAN`。\n\n"
            f"规范：\n{_load_prompt('review')}\n\n"
            f"目标文档：\n{goal_text}\n\n"
            f"变更 Diff：\n{diff_text}"
        )
        if feedback:
            review_prompt += f"\n请同时核验本轮人工反馈：{feedback}"
        rc_rev, rev_out = runners.run_role("review", review_cfg, worktree, review_prompt, readonly=True)
        if rc_rev != 0 or rev_out.lstrip().startswith("jetski: no output produced"):
            return _pause_with_reasons(
                repo_root,
                slug,
                review_cfg,
                [f"审稿 CLI ({review_cfg.get('cli')}) 执行失败 (exit={rc_rev}): {rev_out[:300]}"],
                supervisor_count,
            )
        verdict = _parse_verdict(rev_out)

        review_file = worktree / "docs" / "goals" / slug / "review.md"
        review_file.parent.mkdir(parents=True, exist_ok=True)
        review_doc = (
            f"---\nround: {review_round}\nverdict: {verdict}\npr: \"{pr_number}\"\n"
            f"commit: {head_sha}\nreviewed_at: {datetime.now().isoformat(timespec='seconds')}\n---\n\n"
            f"## 第 {review_round} 轮审核（{head_sha}）\n\n{rev_out}\n"
        )
        review_file.write_text(review_doc, encoding="utf-8")
        git_ops.comment_pr(worktree, pr_number, f"### 第 {review_round} 轮审核：`{verdict}`\n\n{rev_out[:2000]}")

        if verdict == "APPROVE":
            _set_stage(repo_root, slug, "reviewing", "review", review_cfg, f"第 {review_round} 轮审核通过 (APPROVE)")
            break

        if verdict == "AWAITING_HUMAN":
            checklist = _extract_human_checklist(rev_out)
            message = f"自动审稿通过，待人工签收（{len(checklist)} 项）；请核验后使用 goal accept 合并或 goal feedback 打回"
            _set_stage(
                repo_root,
                slug,
                "awaiting_human",
                "review",
                review_cfg,
                message,
                extra_state={"human_checklist": checklist, "pause_reasons": []},
            )
            notify.send_notification(f"goal 待人工签收: {slug}", checklist[0])
            return 0

        if verdict == "BLOCKED_HUMAN" or consecutive_request_changes >= 1:
            _set_stage(repo_root, slug, "supervising", "supervisor", sup_cfg, "审稿出现阻塞或未收敛，管理员裁决中")
            sup_prompt = (
                f"你是管理员(Supervisor)。第 {review_round} 轮审稿裁决为 {verdict}。\n"
                f"请判定是执行侧未改到位，还是需要人工介入（环境/权限硬阻塞或 goal.md 歧义）。\n"
                f"{SUPERVISOR_OUTPUT_RULES}\n\n"
                f"目标文档：\n{goal_text}\n\n审稿意见：\n{rev_out}"
            )
            rc_sup, sup_out = runners.run_role("supervisor", sup_cfg, worktree, sup_prompt, readonly=True)
            if rc_sup != 0 or sup_out.lstrip().startswith("jetski: no output produced"):
                return _pause_with_reasons(
                    repo_root,
                    slug,
                    sup_cfg,
                    [f"管理员 CLI ({sup_cfg.get('cli')}) 执行失败 (exit={rc_sup}): {sup_out[:300]}"],
                    supervisor_count,
                )
            decision, reasons = _parse_supervisor_decision(sup_out)
            if decision != "RETRY_EXECUTION":
                return _pause_with_reasons(repo_root, slug, sup_cfg, reasons, supervisor_count)

            supervisor_count += 1
            if supervisor_count > max_sup:
                return _pause_with_reasons(
                    repo_root,
                    slug,
                    sup_cfg,
                    [f"管理员连续纠偏已达上限（{max_sup} 次），请人工介入检查"],
                    supervisor_count,
                )
            guidance = "\n".join(reasons)
            _set_stage(
                repo_root,
                slug,
                "fixing",
                "supervisor",
                sup_cfg,
                f"管理员第 {supervisor_count} 次纠偏打回修复：{guidance[:80]}",
                extra_state={"supervisor_count": supervisor_count},
            )
        else:
            consecutive_request_changes += 1
            guidance = ""

        # 进入修复阶段
        fix_round += 1
        _set_stage(
            repo_root,
            slug,
            "fixing",
            "fix",
            fix_cfg,
            f"开始第 {fix_round} 轮修复",
            extra_state={"review_round": review_round, "fix_round": fix_round},
        )
        fix_prompt = (
            f"你是修复执行者。请按审稿意见修复问题并补齐测试与交付态复验：\n\n"
            f"规范：\n{_load_prompt('fix')}\n\n"
            f"最新审稿结果：\n{rev_out}\n"
        )
        if guidance:
            fix_prompt += f"\n管理员纠偏指令：\n{guidance}\n"

        rc_fix, fix_out = runners.run_role("fix", fix_cfg, worktree, fix_prompt, readonly=False)
        if rc_fix != 0:
            supervisor_count += 1
            if supervisor_count > max_sup:
                return _pause_with_reasons(
                    repo_root,
                    slug,
                    sup_cfg,
                    [f"修复执行失败且连续纠偏已达上限（{max_sup} 次）"],
                    supervisor_count,
                )
        fix_sha = git_ops.commit_all(worktree, f"[bugfix] 修复第 {review_round} 轮审稿意见")
        git_ops.push_branch(worktree, branch)
        git_ops.comment_pr(worktree, pr_number, f"第 {fix_round} 轮修复已推送（{fix_sha or 'clean'}）：\n\n{fix_out[:1500]}")

    # 只有叠栈目标或显式启用自动合并时才跳过人工验收。
    if already_merged_sha or base_branch.startswith("goal/") or cfg.get("auto_merge") is True:
        try:
            with _repo_lock(repo_root):
                current = next((g for g in registry.discover_repo_goals(repo_root) if g.slug == slug), None)
                if current is None:
                    if registry.load_run_state(repo_root, slug).get("status") == "archived":
                        return 0
                    raise RuntimeError(f"未找到活跃目标 {slug}")
                print(_finish(current))
        except RuntimeError as exc:
            return _pause_with_reasons(repo_root, slug, {}, [str(exc)], supervisor_count)
    else:
        message = "审稿通过，请体验后使用 goal accept 合并或 goal feedback 打回"
        _set_stage(repo_root, slug, "awaiting_human", "human", {}, message)
        notify.send_notification(f"goal 待人工验收: {slug}", message)
    return 0
