---
name: goal-archive
description: 在 goal PR 合并或任务显式中止后完成归档。将 docs/goals/<slug>/ 迁移至 docs/goals/archive/<YYYY-MM-DD>-<slug>/，在 goal.md 末尾追加归档摘要，提交归档变更并清理已合并的分支与 worktree。
---

# 归档目标（goal-archive）

在 PR 合并完成（或用户显式要求取消该目标）后，沉淀最终归档记录并清理过程分支与隔离工作区，保持目标仓库整洁。

## 前置核验

1. **确认终态**：
   - 正常归档：核验 `goal/<slug>` 关联的 PR 在远端已处于 `MERGED` 状态（如通过 `gh pr view`），并获取 `merged_commit` SHA。
   - 显式取消：用户明确要求中止/取消该 goal。
   - 若 PR 尚未合并且用户未要求取消，**拒绝归档**并报告当前状态。
2. **同步基线分支**：切回 `base_branch` 并拉取最新远端提交（`git pull --ff-only`）。

## 归档动作

1. **迁移目录**：
   - 目标路径为 `docs/goals/archive/<YYYY-MM-DD>-<slug>/`（同日重名时追加 `-2`、`-3`）。
   - 将原 `docs/goals/<slug>/` 下的 `goal.md` 与 `review.md`（如有）整体移入归档目录，删除空的源目录。
2. **追加归档摘要**：在归档后的 `goal.md` 末尾追加简洁的 `## 归档摘要`：
   - **最终状态**：已完成 / 已中止
   - **归档日期**：`YYYY-MM-DD`
   - **关联 PR 与合并 Commit**：PR 编号/链接 + `<sha>`
   - **审核与修复**：共审核 N 轮、修复 M 轮
   - **交付态验收结果**：最终验收结论与可直接使用方式摘要
   - **遗留建议**：未修改的 `P2` 建议或后续跟进项（无则写“无”）
3. **提交归档变更**：
   - 提交 `docs/goals/` 下的迁移与更新（提交标签建议 `[docs]`）。
   - 若 `base_branch` 允许直接推送，直接推送；若主分支受保护无法直推，创建分支 `chore/archive-<slug>` 提一个轻量归档 PR，按仓库权限自动合并或提示人工合并。

## 清理过程环境

1. **清理分支**：确认 `goal/<slug>` 已合并（或确认取消可丢弃）后，删除本地与远端 `goal/<slug>` 分支。
2. **清理 worktree**：若开发阶段曾为该 goal 创建独立 worktree，先用 `git merge-base --is-ancestor <worktree-head> <base_branch>` 确认全部改动已合入主干，再安全移除该 worktree。
