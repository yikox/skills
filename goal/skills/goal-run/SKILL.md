---
name: goal-run
description: 通过执行 `goal run <slug>` 在后台 tmux 会话中启动或继续目标文档的全自动脱手交付流水线。当用户要求启动 goal 执行、运行 goal-run 或把已落盘的 goal.md 交给后台流水线托管时使用。
---

# 托管执行目标（goal-run）

本 skill 的职责是**触发 `goal run <slug>` CLI**，将 `docs/goals/<slug>/goal.md` 交给后台独立 `tmux` 会话与独立 worktree 中的全自动流水线托管执行，而不是在当前对话里直接代劳实现。

## 执行步骤

1. **确定目标 `<slug>`**：
   - 若用户已指定 `<slug>`（或当前对话刚生成对应 `goal.md`），直接使用该 `<slug>`。
   - 若未指定，扫描当前仓库 `docs/goals/*/goal.md`（排除 `docs/goals/archive/`）：
     - 仅有一个活跃目标时，直接选用该目标（可直接运行 `goal run <slug>` 或 `goal run`）。
     - 存在多个活跃目标时，列出候选 `<slug>` 请用户确认后再执行。
     - 若无活跃目标，提示用户先通过 `goal-discuss` / `goal-spec` 生成 `docs/goals/<slug>/goal.md`。
2. **执行 `goal run <slug>`**：
   - 在目标仓库根目录执行 `goal run <slug>`。
   - 若提示找不到 `goal` 命令，引导用户运行本套件安装脚本（`./goal/install.sh`）或检查 `~/.local/bin/goal` 是否已在 `PATH` 中，不要绕过 CLI 自行手动实现。
3. **禁止在当前会话代劳实现**：
   - 不要在当前对话中直接修改业务代码、创建 worktree、提 PR 或手动执行审修与归档；全部开发、交付态验收、PR 审核修复与归档均由 `goal run <slug>` 启动的后台流水线负责。
4. **反馈启动状态**：
   - 向用户汇报命令输出（包括 `<slug>`、后台 `tmux` 会话名以及是否已在运行）。
   - 提示用户可运行 `goal` 打开 TUI 看板查看实时进度，或按 `Enter` 钻入 `tmux` 现场（`Ctrl-b d` 脱离回到看板）。
