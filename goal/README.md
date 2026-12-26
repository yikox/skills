# goal 套件

集后台任务看板 TUI、`tmux` 会话托管、分角色 CLI/模型调度、管理员（Supervisor）裁决与配套 `goal-*` Skill 于一体的端到端交付套件。

## 安装

```sh
./goal/install.sh          # 安装 goal 命令到 ~/.local/bin/goal 并链接 3 个 skill
./goal/install.sh --dry-run
```

## 常用入口

- `goal`：打开全屏 TUI 后台任务看板（展示本机全部仓库的活跃/归档目标；`[r]` 启动/继续、`[Enter]` 钻入 `tmux`、`[b]` 在目标 worktree 现场对话、`[v]` 切换活跃/归档；待人工验收目标提供 `[m]` 合并归档和 `[f]` 反馈打回）。
- `goal run [slug]`：直接在当前仓库后台 `tmux` 会话启动指定目标（仅有一个活跃目标时可省略 `slug`）。
- `goal accept [slug]`：确认待人工验收的主干目标并合并归档；存在未收口子目标时会阻止合并。
- `goal feedback [slug] "反馈内容"`：在原 worktree 与 PR 上启动新一轮修复和独立审稿。
- `goal config show`：查看当前生效的分角色配置。
- `goal config set roles.review.cli claude [--local]`：配置 `dev` / `review` / `fix` / `supervisor` / `btw` 的 CLI、模型或 `max_supervisor_interventions`（默认 `5`）。
- `goal config set auto_merge true|false [--local]`：设置主干目标审稿通过后是否自动合并归档；默认 `false`，关闭时进入 `awaiting_human` 等待人工验收。

## 主干验收与叠栈子目标

主干目标独立审稿通过后默认保留 worktree、分支和 PR，进入 `awaiting_human` 等待体验。确认满意后运行 `goal accept [slug]` 或在 TUI 按 `[m]`；需要调整时运行 `goal feedback [slug] "反馈内容"` 或按 `[f]` 提交反馈，系统会在原环境重新修复与审稿。若仍有活跃子目标，父目标暂不能合并。

子目标的 `goal.md` 将 `base_branch` 设为 `goal/<parent>`。运行时从父分支最新提交开发，审稿通过后自动合入父分支，子目标文档归档在该分支的 `docs/goals/archive/`；最后由父目标统一进入主干。可用 `goal config set auto_merge true` 恢复主干目标审稿通过即自动合并归档的行为。

## 配置文件

- 全局配置：`~/.config/goal/config.json`
- 项目级覆盖：`<repo>/.goal/config.json`
