---
round: 2
verdict: REQUEST_CHANGES
pr: "3"
commit: 9566e98
reviewed_at: 2026-12-26T22:13:32
---

## 第 2 轮审核（9566e98）

## 第 2 轮审核（`9566e98`）

### 裁决：`REQUEST_CHANGES`
- 统计：P0 0 条 / P1 1 条 / P2 0 条
- 第 1 轮问题复核：`R1-P1-1` 至 `R1-P1-4`、`R1-P2-1`、`R1-P2-2` 均已修复并有对应回归测试通过；但本轮新增的基线工作区脏检查引入了 1 处 `P1` 边界回归。

### 验收与交付态核对
- `AC-1`：部分通过（本地路径与 `auto_merge` 配置读写均通过；但在 GitHub 仓库中执行目标规定的 `goal config set auto_merge true --local` 且仓库未忽略 `.goal/` 时，会被 `merge_pr` 误判为基线脏工作区而阻断合并，见 `R2-P1-1`）
- `AC-2`：部分通过（本地路径与子目标阻塞保护已验证；GitHub PR 模式下若存在未跟踪的 `.goal/config.json` 同样触发 `R2-P1-1`）
- `AC-3`：通过（证据：[pipeline.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/pipeline.py#L190-L210)、[pipeline.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/pipeline.py#L334-L366)、[tui.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/tui.py#L588-L637)，`test_feedback_reuses_pr_and_worktree_then_rechecks_gate`、`test_prompt_feedback_submit_empty_and_escape` 通过）
- `AC-4`：通过（证据：[pipeline.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/pipeline.py#L195-L210)、[tui.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/tui.py#L281-L287)、[tui.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/tui.py#L576-L595)，`test_accept_and_feedback_reject_non_waiting_or_empty_input`、`test_run_blocked_message_matches_goal_state`、`test_missing_worktree_path_rejects_accept_and_feedback` 通过）
- `AC-5`：通过（证据：[tui.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/tui.py#L272-L278)、[tui.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/tui.py#L562-L574)，`test_resolve_btw_workdir_prefers_existing_worktree_and_falls_back` 通过）
- `AC-6`：通过（证据：[pipeline.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/pipeline.py#L140-L184)、[pipeline.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/pipeline.py#L505-L515)、[git_ops.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/git_ops.py#L329-L366)，`test_root_draft_uses_latest_local_parent_commit`、`test_stacked_child_is_archived_on_parent_branch_and_blocks_parent_until_done`、`test_auto_and_human_finish_hold_same_repo_lock` 通过）
- `AC-7`：通过（证据：[tui.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/tui.py#L107-L150)、[tui.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/tui.py#L267-L268)、[goal-discuss/SKILL.md](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/skills/goal-discuss/SKILL.md#L18)、[goal-spec/SKILL.md](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/skills/goal-spec/SKILL.md#L15)、[goal-run/SKILL.md](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/skills/goal-run/SKILL.md#L11-L36)，`test_order_goal_tree_places_children_after_parent`、`test_awaiting_human_status_and_footer` 通过）
- 交付态验收：38/38 单测、`py_compile`、`bash -n goal/install.sh`、`git diff --check` 与本机软链核验全部通过，需先修复 `R2-P1-1`。

### 问题清单

- **[R2-P1-1]** [git_ops.py:245-248](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/git_ops.py#L245-L248) — **GitHub PR 合并前的工作区检查误拦未跟踪的 `.goal/config.json`，导致 `--local` 配置与 GitHub 合并冲突**
  - **事实证据**：`merge_pr` 在 GitHub PR 路径中执行 `git status --porcelain --untracked-files=all`，并拒绝所有不匹配 `r"\?\? docs/goals/[^/]+/(goal|review)\.md"` 的输出行。而 [config.py:46-48](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/config.py#L46-L48) 将项目级配置（`goal config set auto_merge true|false --local` 等）写入 `<repo_root>/.goal/config.json`，且包括本仓库 [.gitignore](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/.gitignore) 在内的常规 Git 仓库默认未忽略 `.goal/`。
  - **触发场景**：用户在未忽略 `.goal/` 的 GitHub 仓库中执行 `goal config set auto_merge true --local`（或任意 `--local` 角色配置）。随后该仓库目标审稿 `APPROVE` 进入自动合并，或用户在 `awaiting_human` 下执行 `goal accept` / TUI `[m]` 时，`git status --porcelain --untracked-files=all` 返回 `?? .goal/config.json`，触发 `RuntimeError("基线工作区存在未提交改动，请先处理后重试")`，直接阻断合并。
  - **修复方向**：检查基线工作区时改用 `git status --porcelain --untracked-files=no` 仅阻断已跟踪/已暂存改动（`git checkout` 与 `git merge --ff-only` 本身会拒绝覆盖冲突的未跟踪文件，`archive_goal` 也已通过 `-- *paths` 限定只提交归档目录），或者至少在白名单中放行未跟踪的 `.goal/config.json`；并补充在基线仓库存在未跟踪 `.goal/config.json` 时的 GitHub `merge_pr` 回归测试。

  - **已修复（`30862b1`）**。GitHub PR 合并前改用 `git status --porcelain --untracked-files=no`。新增回归用例确认未跟踪的项目配置可保留且 PR 成功合并，新暂存文件在远端合并前被拦截。原有已跟踪改动拦截用例通过。
  - **AC-1、AC-2 复验通过**。临时 Git 仓库使用本地裸远端，模拟 Agent 和 GitHub 响应。通过 CLI 分别设置 `auto_merge true --local` 和 `false --local`，验证自动归档和人工验收。人工路径覆盖活跃子目标阻塞、子目标归档到父分支、反馈重审后再次等待验收、`goal accept` 合并归档及工作区清理。两条路径结束后仅剩未跟踪的 `.goal/config.json`，内容逐字节不变。
  - **交付检查**。40/40 项单测通过，Pyflakes、py_compile、`bash -n goal/install.sh` 和 `git diff --check` 通过。已重跑安装脚本，16 个软链接均指向当前 worktree。
  - **真实 tmux 抓屏通过**。隔离仓库中确认父目标 🟣、子目标树形缩进、底部 [m]/[f]/[b]、反馈输入及 Esc 取消后操作栏恢复。

### 实测记录
- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s goal/tests -v`：通过（Ran 38 tests in 8.663s, OK）
- `PYTHONDONTWRITEBYTECODE=1 python3 -m py_compile goal/goal_cli/*.py goal/tests/*.py`：通过（退出码 0）
- `bash -n goal/install.sh`：通过（退出码 0）
- `git diff --check main...HEAD`：通过（无空白/冲突标记错误）
- `git status --short`：通过（工作区干净）
- `ls -la ~/.local/bin/goal ~/.agents/skills/goal-*`：通过（4 个软链均有效指向当前 worktree）

VERDICT: REQUEST_CHANGES
