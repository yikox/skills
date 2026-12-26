---
name: goal-run
description: 启动或管理 `goal` 后台交付，包括运行目标、处理主干目标人工验收与反馈、以及了解叠栈子目标的合入行为。当用户要求启动 goal 执行、验收目标、提交反馈或管理后台目标时使用。
---

# 托管执行目标（goal-run）

本 skill 负责通过 CLI/TUI 启动或接续后台流水线；开发、独立审稿与合并由流水线处理。主干目标默认在审稿通过后进入 `awaiting_human`，保留 worktree、分支和 PR 等待用户体验；子目标审稿通过后自动合入其 `goal/<parent>` 基线并在父分支归档。

## 执行步骤

1. **确定用户要做的操作**：
   - 启动或继续执行：按下列规则确定 `<slug>` 并执行 `goal run <slug>`。
   - 确认主干目标：执行 `goal accept [slug]`；只有一个待验收目标时可省略 slug。若有未收口子目标，先报告被阻塞的子目标。
   - 提交一句话反馈：执行 `goal feedback [slug] "<反馈内容>"`，要求在原 worktree 与 PR 上继续修复和审稿。不得把空反馈当作指令。
   - 打开 TUI：提示可用 `[m]` 合并归档、`[f]` 提交反馈、`[b]` 在目标 worktree 现场对话；按键以当前界面提示为准。
2. **确定目标 `<slug>`**：
   - 若用户已指定 `<slug>`（或当前对话刚生成对应 `goal.md`），直接使用该 `<slug>`。
   - 若未指定，扫描当前仓库 `docs/goals/*/goal.md`（排除 `docs/goals/archive/`）：
     - 仅有一个活跃目标时，直接选用该目标（可直接运行 `goal run <slug>` 或 `goal run`）。
     - 存在多个活跃目标时，列出候选 `<slug>` 请用户确认后再执行。
     - 若无活跃目标，提示用户先通过 `goal-discuss` / `goal-spec` 生成 `docs/goals/<slug>/goal.md`。
3. **执行 `goal run <slug>`**：
   - 在目标仓库根目录执行 `goal run <slug>`。
   - 若提示找不到 `goal` 命令，引导用户运行本套件安装脚本（`./goal/install.sh`）或检查 `~/.local/bin/goal` 是否已在 `PATH` 中，不要绕过 CLI 自行手动实现。
4. **禁止在当前会话代劳实现**：
   - 不要在当前对话中直接修改业务代码、创建 worktree、提 PR 或手动执行审修与归档；全部开发、交付态验收、PR 审核修复与归档均由 `goal run <slug>` 启动的后台流水线负责。
5. **反馈启动状态**：
   - 向用户汇报命令输出（包括 `<slug>`、后台 `tmux` 会话名以及是否已在运行）。
   - 提示用户可运行 `goal` 打开 TUI 看板查看实时进度，或按 `Enter` 钻入 `tmux` 现场（`Ctrl-b d` 脱离回到看板）。

## 配置与状态说明

- `goal config set auto_merge true|false [--local]` 控制主干目标是否跳过人工验收；默认 `false`，设为 `true` 后审稿通过会自动合并归档。
- `awaiting_human` 仅适用于等待用户验收的主干目标。对其他状态执行 `accept` 或 `feedback` 时，说明当前状态并停止，不尝试重跑或改写目标。
- 子目标的 `base_branch` 应为 `goal/<parent>`；运行后从父分支最新提交开发，审稿通过自动合入父分支并归档到父分支的 `docs/goals/archive/`。
