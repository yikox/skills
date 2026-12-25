---
round: 1
verdict: REQUEST_CHANGES
pr: "#2"
commit: fa18f03
reviewed_at: 2026-12-25T14:25:00+08:00
---

## 第 1 轮审核（fa18f03）

### 裁决：`REQUEST_CHANGES`
- 统计：P0 0 条 / P1 1 条 / P2 1 条

### 验收与交付态核对
- `AC-1`..`AC-5`：通过（`python3 -m unittest discover -s goal/tests -v` 10 项通过；`./install.sh zh` 与真实 `tmux` TUI/流水线实测通过）。
- `AC-6`：部分通过（暂停与软上限路径已测，但从 `paused` 恢复时的有 PR 续跑路径存在逻辑缺口）。

### 问题清单
- **[R1-P1-1]** `goal/goal_cli/pipeline.py:137-180` — 当任务在已有 PR（`pr_number` 非空）时因 `goal.md` 歧义进入 `paused`，人工更新 `goal.md` 后按 `[r]` 恢复执行，当前逻辑直接进入 `review` 而不先依据更新后的 `goal.md` 触发 `fix` 修改代码，导致旧代码再次被审稿打回。建议：若恢复前 `prev_state.get("status") == "paused"` 且 `pr_number` 已存在，先携带最新 `goal.md` 与 `pause_reasons` 执行一次 `fix` 并推送，再进入 `review`。
- **[R1-P2-1]** `goal/goal_cli/tui.py:120-128` — `_launch_selected` 拉起后台 `tmux` 会话后未立即将 `status: "running"` 写入 `state.json`，在 worker 进程初始化前看板状态会短暂滞后。

### 实测记录
- `python3 -m unittest discover -s goal/tests -v`：10/10 通过。
- `./install.sh zh` 与真实 `tmux` TUI 抓屏验收：通过。
