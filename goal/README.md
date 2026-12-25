# goal 套件

集后台任务看板 TUI、`tmux` 会话托管、分角色 CLI/模型调度、管理员（Supervisor）裁决与配套 `goal-*` Skill 于一体的端到端交付套件。

## 安装

```sh
./goal/install.sh          # 安装 goal 命令到 ~/.local/bin/goal 并链接 6 个 skill
./goal/install.sh --dry-run
```

## 常用入口

- `goal`：打开全屏 TUI 后台任务看板（展示本机全部仓库的活跃/归档目标，`[r]` 启动/继续、`[Enter]` 钻入 `tmux` 实时会话、`[b]` btw 在目标项目目录拉起对话 Agent、`[v]` 切换活跃/归档、`[q]` 退出）。
- `goal run [slug]`：直接在当前仓库后台 `tmux` 会话启动指定目标（仅有一个活跃目标时可省略 `slug`）。
- `goal config show`：查看当前生效的分角色配置。
- `goal config set roles.review.cli claude [--local]`：配置 `dev` / `review` / `fix` / `supervisor` / `btw` 的 CLI、模型或 `max_supervisor_interventions`（默认 `5`）。

## 配置文件

- 全局配置：`~/.config/goal/config.json`
- 项目级覆盖：`<repo>/.goal/config.json`
