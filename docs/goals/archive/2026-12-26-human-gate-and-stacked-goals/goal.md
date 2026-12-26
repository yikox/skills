---
slug: human-gate-and-stacked-goals
title: 主干人工验收闸门与叠栈子目标开发
base_branch: main
created: 2026-12-26
---

# 主干人工验收闸门与叠栈子目标开发

## 目标概述
在 `goal` 流水线中为合向主干的目标增加“待人工验收”闸门，让用户能在合并主分支前亲自体验、原地打回微调或进入现场对话；同时支持无需事前规划的叠栈子目标开发，让大版本或二期功能先合入父目标分支，待整体满意后再一次性合并归档到主干。

## 最终形态与体验

### 1. 主干人工验收闸门与配置开关
- **合向主干的目标**（`base_branch` 为 `main` 或 `master` 等主干分支）：当独立审稿裁决为 `APPROVE` 后，默认不自动合并 PR 与归档，而是保留隔离 worktree、分支与 PR，将状态置为 `awaiting_human`（TUI 图标 `🟣`），并发送系统通知提示用户前来验收体验。
- **全自动兼容开关**：支持通过 `goal config set auto_merge true|false [--local]` 配置是否跳过人工验收闸门，默认值为 `false`；设为 `true` 时维持审稿通过即自动合并归档的行为。

### 2. `awaiting_human` 状态下的三种接续入口
当目标处于 `awaiting_human` 时，用户可通过 CLI 或 `goal` TUI 看板选择以下任意动作：
- **确认合并并归档**：
  - CLI 执行 `goal accept [slug]`（当前仓库仅有一个待验收目标时可省略 `slug`），或在 TUI 中选中该目标按 `[m]`。
  - 执行合并 PR、归档 `docs/goals/<slug>/`、清理对应 worktree 与过程分支，并将状态流转至 `archived`。
  - **防误合并保护**：若该目标下仍存在尚未归档收口的活跃子目标，阻止合并并给出明确中文提示，要求先完成或清理子目标。
- **一句话反馈原地打回**：
  - CLI 执行 `goal feedback [slug] "<反馈内容>"`，或在 TUI 中选中该目标按 `[f]` 打开底部内联单行输入框输入反馈后回车提交（按 `Esc` 或提交空内容则取消操作，不改变当前状态）。
  - 系统将用户反馈作为新一轮修复指令记录到任务动态中，在**同一个 worktree、分支与 PR** 上重新在后台启动修复与独立审稿循环；审稿再次 `APPROVE` 后回到 `awaiting_human`（若 `auto_merge` 为 `true` 则直接合并归档）。
- **现场对话（btw）**：
  - 在 TUI 中选中存在隔离 worktree 的目标并按 `[b]` 时，优先在该目标的 worktree 目录启动交互式对话 Agent，方便用户面对面微调代码或现场验证（无隔离 worktree 时退回仓库根目录）。

### 3. 叠栈子目标开发（无需事前建集成分支）
- **起草与指定父目标**：`goal-discuss` 与 `goal-spec` 支持在已有未归档父目标（其分支为 `goal/<parent>`）的基础上起草子目标；生成子目标的 `goal.md` 时，`base_branch` 填入 `goal/<parent>`（若当前对话位于该父目标的 worktree 或其分支下，默认沿用该分支而非主干）。
- **子目标自动合入父分支**：`base_branch` 指向 `goal/<parent>` 的子目标，在执行 `goal run <child>` 时从父目标当前最新提交切出独立子 worktree；独立审稿 `APPROVE` 后**默认直接合入 `goal/<parent>`**，并将子目标的 `goal.md` 与 `review.md` 归档到 `goal/<parent>` 分支下的 `docs/goals/archive/<YYYY-MM-DD>-<child>/` 目录，随后清理子 worktree 与子分支，不影响主分支工作区与主干状态。
- **TUI 树形展示与动态快捷键提示**：
  - TUI 左侧目标列表中，将 `base_branch` 指向某父目标（`goal/<parent>`）的子目标以树形缩进形式（如 `└─ <child>`）紧随其父目标下方展示，直观呈现叠栈层级。
  - 选中处于 `awaiting_human` 的目标时，TUI 底部操作栏动态提示 `[m]合并归档`、`[f]反馈打回`、`[b]现场对话` 等当前可用操作。

### 4. 异常与边界处理
- 对非 `awaiting_human` 状态的目标执行 `goal accept` 或 `goal feedback` 时，命令与 TUI 均给出清晰的中文状态提示并拒绝执行，不破坏现有运行中或已归档任务。
- 反馈输入为空或取消时安全返回看板，不触发后台任务。
- 父目标存在未收口子目标时，无论是 CLI `goal accept` 还是 TUI `[m]` 均明确列出阻塞的子目标 `slug`。

## 交付与验收标准
- [ ] `AC-1`：默认配置下（`auto_merge: false`），主干目标审稿 `APPROVE` 后状态停留在 `awaiting_human`（`🟣`），worktree、分支与 PR 均保留；配置 `auto_merge: true` 时审稿通过后直接自动合并归档。
- [ ] `AC-2`：处于 `awaiting_human` 的目标可通过 `goal accept [slug]` 或 TUI `[m]` 完成合并、归档及 worktree/分支清理；当存在活跃子目标时阻止合并并提示阻塞子目标名称。
- [ ] `AC-3`：处于 `awaiting_human` 的目标可通过 `goal feedback [slug] "<反馈>"` 或 TUI `[f]` 录入反馈，在原 worktree 与 PR 上重新执行修复与审稿闭环，再次 `APPROVE` 后回到 `awaiting_human`；按 `Esc` 或空反馈安全取消。
- [ ] `AC-4`：对非 `awaiting_human` 目标执行 `accept` 或 `feedback` 时返回明确中文错误提示且不产生副作用。
- [ ] `AC-5`：在存在隔离 worktree 的目标上按 TUI `[b]` 时，交互式对话 Agent 的工作目录为该目标的 worktree 路径。
- [ ] `AC-6`：`base_branch` 为 `goal/<parent>` 的子目标审稿 `APPROVE` 后自动合入 `goal/<parent>` 并在该分支完成归档与子环境清理，主分支工作区保持干净；后续合并父目标时一并合入主干。
- [ ] `AC-7`：TUI 列表正确将子目标树形缩进挂载在父目标下方，并在选中 `awaiting_human` 目标时底部栏动态展示 `[m]`、`[f]`、`[b]` 操作提示；`goal-discuss` 与 `goal-spec` 同步支持沿用非主干基线分支与叠栈子目标起草。

**交付态验收方式**：全部新增与现有单元测试在本地完整跑通（全绿）；在临时 Git 仓库中端到端实测“主干目标停在 `awaiting_human` → 叠栈子目标合入 `goal/<parent>` → 父目标 `feedback` 打回重审 → 活跃子目标阻塞合并保护 → `goal accept` 最终合并归档”完整闭环，并在真实 `tmux` 会话中启动 `goal` TUI 抓屏确认树形缩进、🟣 状态图标、底部 `[m]`/`[f]`/`[b]` 提示与 `[f]` 反馈输入交互正常可用；最后执行 `./goal/install.sh` 同步更新本机 CLI 与 Skill 链接。

## 归档摘要
- **最终状态**：已完成
- **归档日期**：2026-12-26
- **关联 PR**：https://github.com/yikox/skills/pull/3
- **合并 Commit**：d8ec156
- **审核与修复**：共审核 3 轮、修复 2 轮
- **交付态验收结果**：交付态验收与独立审稿全部通过
