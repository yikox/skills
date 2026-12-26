---
round: 1
verdict: REQUEST_CHANGES
pr: "3"
commit: 74d7186
reviewed_at: 2026-12-26T22:01:16
---

## 第 1 轮审核（74d7186）

## 第 1 轮审核（`74d7186`）

### 裁决：`REQUEST_CHANGES`
- 统计：P0 0 条 / P1 4 条 / P2 2 条

### 验收与交付态核对
- `AC-1`：通过（证据：[config.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/config.py#L28)、[config.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/config.py#L121-L124)、[pipeline.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/pipeline.py#L496-L505)、[tui.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/tui.py#L21)，以及 `test_auto_merge_defaults_to_false_and_can_be_set_by_cli`、`test_default_approval_waits_for_human_and_cli_accept_archives` 实测通过）
- `AC-2`：部分通过，GitHub PR 路径存在缺陷（本地路径已由 `test_default_approval_waits_for_human_and_cli_accept_archives` 与 `test_stacked_child_is_archived_on_parent_branch_and_blocks_parent_until_done` 验证通过；GitHub PR 合并路径存在 `R1-P1-1`、`R1-P1-2`）
- `AC-3`：通过（证据：[pipeline.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/pipeline.py#L180-L203)、[pipeline.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/pipeline.py#L332-L391)、[tui.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/tui.py#L584-L624)，`test_feedback_reuses_pr_and_worktree_then_rechecks_gate` 通过）
- `AC-4`：通过（证据：[pipeline.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/pipeline.py#L190-L194)、[tui.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/tui.py#L574-L587)，`test_accept_and_feedback_reject_non_waiting_or_empty_input` 通过）
- `AC-5`：代码已实现但缺自动化测试（证据：[tui.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/tui.py#L559-L572) 优先将 `rec.worktree_path` 传入 `runners.run_interactive_btw`，详见 `R1-P1-4`）
- `AC-6`：部分通过，存在并发写锁遗漏（本地单子目标已由 `test_root_draft_uses_latest_local_parent_commit` 与 `test_stacked_child_is_archived_on_parent_branch_and_blocks_parent_until_done` 验证通过；并发归档锁缺失见 `R1-P1-3`）
- `AC-7`：通过（证据：[tui.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/tui.py#L107-L150)、[tui.py](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/tui.py#L276-L277)、[goal-discuss/SKILL.md](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/skills/goal-discuss/SKILL.md#L18)、[goal-spec/SKILL.md](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/skills/goal-spec/SKILL.md#L15)、[goal-run/SKILL.md](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/skills/goal-run/SKILL.md#L11-L18)，`test_order_goal_tree_places_children_after_parent`、`test_awaiting_human_status_and_footer` 通过）
- 交付态验收：本地单测 28/28 全绿、语法检查通过、本机 `~/.local/bin/goal` 与 `~/.agents/skills/goal-*` 链接已同步；但 GitHub PR 路径缺陷与关键单测缺口需先修复。

### 问题清单

- **[R1-P1-1]** [git_ops.py:212-229](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/git_ops.py#L212-L229) & [git_ops.py:268](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/git_ops.py#L268) — **GitHub PR 模式下，主仓库当前不在 `base_branch` 时合并必败且重试死循环**
  - **事实证据**：`merge_pr` 在 GitHub 分支路径中执行 `gh pr merge --squash` 后仅调用 `sync_base_branch(repo_root, base_branch)`，并未像本地路径（`L232-L234`）和 `archive_goal`（`L285-L287`）那样先切到 `base_branch`。而 `sync_base_branch`（`L66-L68`）仅在 `cur == base_branch` 时才执行 `git merge --ff-only origin/{base_branch}`。
  - **触发场景**：GitHub 仓库中主工作区当前停留在任意非 `main` 分支，执行 `goal accept` 或 `auto_merge` 自动收尾。`gh pr merge` 会先在远端合入 `origin/main`，随后 `sync_base_branch` 跳过本地 `main` 快进，`merge_pr` 返回错误分支的 `HEAD` SHA，紧接着 `verify_merge` 在 `L268` 执行 `git merge-base --is-ancestor <merged> main` 直接抛异常。此后即使重试 `goal accept`，`already_merged` 分支（`L215-L218`）仍不切换分支，导致反复失败且无法归档/清理。
  - **修复方向**：在 `merge_pr`（GitHub 路径调用 `gh pr merge` 之前，或切出基线并同步时）确保 `repo_root` 处于干净的 `base_branch` 并将其快进同步到 `origin/{base_branch}`（或在 `sync_base_branch` 失败/分支未更新时明确报错，最好在 `gh pr merge` 前完成分支切换校验，避免远端已合并后本地切分支失败）。
  - **处理回执** 已修复（`6249549`）。合并前切换并严格快进基线。非基线起步、已合并重试和脏基线拦截均通过。

- **[R1-P1-2]** [pipeline.py:162-164](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/pipeline.py#L162-L164) & [git_ops.py:254-268](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/git_ops.py#L254-L268) — **未推送的本地提交在 `gh pr merge` 之后才被检测到，导致远端合入旧代码**
  - **事实证据**：`_finish` 先调 `check_goal_worktree`（只检查工作区未提交文件 `git status --porcelain`），再调 `merge_pr` 执行 `gh pr merge <pr> --squash`，最后才在 `verify_merge` 中校验 `data.get("headRefOid") == worktree HEAD`。
  - **触发场景**：用户在 `awaiting_human` 状态下通过 TUI `[b]` 进入 worktree 面对面微调并在本地 commit，但未手动 `git push`，随后执行 `goal accept` 或 TUI `[m]`。`merge_pr` 会先将远端尚未包含新提交的旧 PR 不可逆地 squash 合并到 `main`，之后 `verify_merge` 才报错中断，导致主干合入不完整代码且目标卡死在 `awaiting_human`。
  - **修复方向**：在调用 `gh pr merge` **之前**（例如在 `merge_pr` 或前置校验函数中），对非 `LOCAL` PR 预先查询 `gh pr view --json state,headRefOid,baseRefName`，确认 `baseRefName == base_branch` 且 `headRefOid == worktree HEAD` 后再发起远端合并；合并后再用 `verify_merge` 做后置确认。
  - **处理回执** 已修复（`6249549`）。合并前核对基线和完整 HEAD，使用 `--match-head-commit`，合并后核验祖先关系。未推送提交和错误基线均未触发合并。

- **[R1-P1-3]** [pipeline.py:495-501](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/pipeline.py#L495-L501) — **`run_pipeline` 自动合并归档路径未加同一仓库文件锁，存在并发竞态**
  - **事实证据**：`human_action`（`L181-L182`）使用 `fcntl.flock` 锁定 `repo_root / ".git" / "HEAD"` 来串行化状态复核与 `_finish` 合并归档，但 `run_pipeline` 在 `L496-L501`（叠栈子目标自动合入父分支、`auto_merge: true`、或 `already_merged_sha`）直接调用 `_finish(current)`，未获取同一把锁。
  - **触发场景**：同一父目标下两个叠栈子目标并发完成审稿进入 `_finish`，或子目标自动归档与用户 `goal accept` 同时执行，并发操作同一个父 worktree / 主仓库执行 `git merge`、`git add`、`git commit`，会触发 `.git/index.lock` 冲突或状态竞态。
  - **修复方向**：抽一个公共上下文管理器对 `repo_root / ".git" / "HEAD"` 加 `fcntl.flock(LOCK_EX)`，在 `run_pipeline` 的自动 `_finish` 分支中同样持锁（并在锁内重新读取 `current` 记录）再调用 `_finish`。
  - **处理回执** 已修复（`6249549`）。人工和自动收尾共用 `.git/goal-finish.lock`，锁内重读目标。两条路径均通过非阻塞抢锁测试。

- **[R1-P1-4]** [test_tui.py:39-69](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/tests/test_tui.py#L39-L69) & [test_config_registry.py:165-192](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/tests/test_config_registry.py#L165-L192) — **缺少 `AC-5` 与新增 GitHub 合并校验逻辑的自动化测试**
  - **事实证据**：`test_tui.py` 未测试 `[b]` 优先使用隔离 worktree 目录、缺失时退回 `repo_root`（`AC-5`），也未测试 `_prompt_feedback` 的提交/空串/Esc 取消逻辑；`test_config_registry.py` / `test_pipeline.py` 未覆盖 `check_goal_worktree`（未提交改动拦截）以及 `verify_merge` 与 GitHub PR 路径（包括 `headRefOid` 不一致与主仓库非 `base_branch` 场景），直接导致 `R1-P1-1` 和 `R1-P1-2` 漏测。
  - **修复方向**：补充 `AC-5` 的 workdir 解析单测（可抽出轻量 helper 如 `resolve_btw_workdir(rec)`）、`_prompt_feedback` 单测，以及 `check_goal_worktree` / `merge_pr` / `verify_merge` 在 GitHub PR 模式下的边界单测。
  - **处理回执** 已修复（`6249549`）。补齐 GitHub 路径、工作区脏改动、`[b]` 目录选择及反馈提交、空输入和 Esc 回归测试，均通过。

- **[R1-P2-1]** [tui.py:536-545](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/tui.py#L536-L545) — **在 `awaiting_human` 或 `archived` 目标上按 `[r]` 时提示不准确**
  - **事实证据**：`L544` 对所有非 `("idle", "paused")` 状态统一提示 `f"{rec.slug} 当前正在运行中"`，在 `awaiting_human` 目标上容易误导用户。
  - **修复方向**：按状态区分提示（如 `awaiting_human` 提示使用 `[m]` 合并或 `[f]` 反馈，其他非运行状态显示 `rec.status_label`）。
  - **处理回执** 已修复（`6249549`）。`[r]` 在待验收时提示 `[m]` 和 `[f]`，归档时显示实际状态，提示测试通过。

- **[R1-P2-2]** [pipeline.py:161](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/pipeline.py#L161) & [pipeline.py:198](file:///Users/zyc/work/skills/.git/goal-worktrees/human-gate-and-stacked-goals/goal/goal_cli/pipeline.py#L198) — **`worktree_path` 为空串时 `Path("")` 会落到当前工作目录 `.`**
  - **事实证据**：当状态文件中缺失 `worktree_path`（为空串）时，`Path(rec.worktree_path)` 等价于 `Path(".")`，会意外探测当前进程 `cwd`。
  - **修复方向**：先判断 `if not rec.worktree_path:` 再构造 `Path(rec.worktree_path)`。
  - **处理回执** 已修复（`6249549`）。合并和反馈均在构造路径前拒绝空值，测试确认没有探测当前目录。

### 实测记录
- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s goal/tests -v`：通过（Ran 28 tests in 6.523s, OK）
- `PYTHONDONTWRITEBYTECODE=1 python3 -m py_compile goal/goal_cli/*.py goal/tests/*.py`：通过（退出码 0）
- `git status --short`：通过（工作区干净）
- `ls -la ~/.local/bin/goal ~/.agents/skills/goal-*`：4 个软链接均有效指向当前 worktree（注：后续合并清理 worktree 后需从主仓库重跑 `./goal/install.sh`，PR 说明中已提示）

### 第 1 轮修复复验（`6249549`）

38/38 项单测通过，Pyflakes、py_compile、bash -n 和 git diff --check 通过。临时 Git 仓库使用模拟 Agent，验证了人工闸门、活跃子目标阻塞、子目标独有文件先合入父分支、反馈重审、最终合入主干及清理。真实 tmux 抓屏确认树形缩进、🟣、[m]/[f]/[b]、反馈输入和 Esc 取消。安装脚本已重跑，16 个链接均已核验。GitHub 合并测试使用真实 Git 和本地裸仓库，模拟 gh 响应，未合并本 PR。

VERDICT: REQUEST_CHANGES
