"""后台脱手流水线编排：dev → PR → review → fix ↔ supervisor → merge & archive。"""

from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from goal_cli import config as cfg_mod
from goal_cli import git_ops, notify, registry, runners, tmux_ops

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"

DEV_EXECUTION_RULES = """\
1. 校验目标文档：读取 goal.md，确认最终形态、AC-* 验收标准与交付态验收方式清晰无歧义；若存在核心缺失或歧义，立即非零退出并明确指出需要修改 goal.md 的具体点。
2. 最简可靠实现：严格对齐 goal.md 的“最终形态与体验”，优先复用仓库现有组件、样式体系与架构，保持改动简洁聚焦。
3. 自动化测试与交付态实测验收：为新增逻辑与关键边界编写或更新测试，跑通构建、lint 与测试套件；严格按 goal.md 中的交付态验收方式执行真实验证，逐条核对 AC-*。
4. 职责边界：只负责在当前 worktree 中完成代码实现、测试与交付态验收；不要自行执行 `goal run`、提交 PR 或归档，提交与后续审修、合并、归档由外层流水线自动接管。"""


def _load_prompt(name: str) -> str:
    prompt_file = PROMPTS_DIR / f"{name}.md"
    if prompt_file.is_file():
        return prompt_file.read_text(encoding="utf-8")
    return ""


def _parse_verdict(text: str) -> str:
    m = re.search(r"VERDICT:\s*(APPROVE|REQUEST_CHANGES|BLOCKED_HUMAN)", text)
    if m:
        return m.group(1)
    if "APPROVE" in text and "REQUEST_CHANGES" not in text:
        return "APPROVE"
    if "BLOCKED_HUMAN" in text:
        return "BLOCKED_HUMAN"
    return "REQUEST_CHANGES"


def _parse_supervisor_decision(text: str) -> tuple[str, list[str]]:
    decision = "PAUSE_FOR_GOAL_UPDATE"
    m = re.search(r"DECISION:\s*(RETRY_EXECUTION|PAUSE_FOR_GOAL_UPDATE)", text)
    if m:
        decision = m.group(1)

    reasons: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(("GUIDANCE:", "REASON:", "REASONS:", "- ")):
            cleaned = re.sub(r"^(GUIDANCE|REASON|REASONS):\s*", "", stripped).lstrip("- ").strip()
            if cleaned:
                reasons.append(cleaned)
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


def run_pipeline(repo_root: Path, slug: str) -> int:
    """执行单个 goal 的完整后台流水线。"""
    goal_file = repo_root / "docs" / "goals" / slug / "goal.md"
    if not goal_file.is_file():
        raise FileNotFoundError(f"未找到目标文档: {goal_file}")

    goal_text = goal_file.read_text(encoding="utf-8")
    meta = registry.parse_frontmatter(goal_text)
    base_branch = meta.get("base_branch") or "main"
    title = meta.get("title") or slug
    branch = f"goal/{slug}"

    cfg = cfg_mod.load_config(repo_root)
    roles = cfg.get("roles", {})
    max_sup = int(cfg.get("max_supervisor_interventions") or 5)
    session_name = tmux_ops.build_session_name(slug)

    prev_state = registry.load_run_state(repo_root, slug)
    was_paused = prev_state.get("status") == "paused"
    prev_pause_reasons = [str(x) for x in prev_state.get("pause_reasons", [])]
    supervisor_count = int(prev_state.get("supervisor_count") or 0)

    worktree = git_ops.ensure_worktree(repo_root, slug, base_branch)
    registry.save_run_state(
        repo_root,
        slug,
        {
            "tmux_session": session_name,
            "worktree_path": str(worktree),
            "pause_reasons": [],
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
                f"你是管理员(Supervisor)。开发阶段失败，请判断是执行侧问题还是 goal.md 本身问题。\n"
                f"必须在输出末尾给出 `DECISION: RETRY_EXECUTION` 或 `DECISION: PAUSE_FOR_GOAL_UPDATE`，"
                f"并附 `GUIDANCE:` 或 `REASON:`。\n\n目标文档：\n{goal_text}\n\n失败输出：\n{dev_out}"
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
            if decision == "PAUSE_FOR_GOAL_UPDATE":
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
    if not already_merged_sha and was_paused and pr_number and not is_cli_error_pause:
        fix_round += 1
        _set_stage(
            repo_root,
            slug,
            "fixing",
            "fix",
            fix_cfg,
            "根据更新后的 goal.md 执行恢复修复",
            extra_state={"review_round": review_round, "fix_round": fix_round},
        )
        resume_prompt = (
            f"你是修复执行者。此前任务因目标文档问题暂停，用户已更新 goal.md，请按最新目标补齐或调整实现并完成交付态验收：\n\n"
            f"最新目标文档：\n{goal_text}\n\n"
            f"此前暂停原因：\n" + "\n".join(prev_pause_reasons) + "\n\n"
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
        fix_sha = git_ops.commit_all(worktree, f"[bugfix] 按更新后的 goal.md 修复 {slug}")
        git_ops.push_branch(worktree, branch)
        git_ops.comment_pr(worktree, pr_number, f"已按更新后的 goal.md 完成恢复修复（{fix_sha or 'clean'}）。")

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
            f"并在输出末尾明确写出 `VERDICT: APPROVE`、`VERDICT: REQUEST_CHANGES` 或 `VERDICT: BLOCKED_HUMAN`。\n\n"
            f"规范：\n{_load_prompt('review')}\n\n"
            f"目标文档：\n{goal_text}\n\n"
            f"变更 Diff：\n{diff_text}"
        )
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

        if verdict == "BLOCKED_HUMAN" or consecutive_request_changes >= 1:
            _set_stage(repo_root, slug, "supervising", "supervisor", sup_cfg, "审稿出现阻塞或未收敛，管理员裁决中")
            sup_prompt = (
                f"你是管理员(Supervisor)。第 {review_round} 轮审稿裁决为 {verdict}。\n"
                f"请判定是执行侧未改到位（输出 `DECISION: RETRY_EXECUTION` + `GUIDANCE:`），"
                f"还是 goal.md 歧义/不可行（输出 `DECISION: PAUSE_FOR_GOAL_UPDATE` + `REASON:`）。\n\n"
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
            if decision == "PAUSE_FOR_GOAL_UPDATE":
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

    # 3. 自动合并 PR 与归档
    merged_sha = already_merged_sha or git_ops.merge_pr(worktree, repo_root, base_branch, branch, pr_number)
    arch_dir = git_ops.archive_goal(
        repo_root=repo_root,
        slug=slug,
        base_branch=base_branch,
        pr_ref=pr_url or pr_number,
        merged_commit=merged_sha,
        review_rounds=review_round,
        fix_rounds=fix_round,
        delivery_summary="交付态验收与独立审稿全部通过",
        worktree_path=worktree,
    )
    _set_stage(
        repo_root,
        slug,
        "archived",
        "archive",
        dev_cfg,
        f"PR 已合并 ({merged_sha}) 并归档至 {arch_dir.name}",
    )
    notify.send_notification(f"goal 已完成归档: {slug}", f"PR {pr_number} 已合并，归档于 {arch_dir.name}")
    print(f"\n[goal] 目标 {slug} 已完成交付并归档至: {arch_dir}")
    return 0
