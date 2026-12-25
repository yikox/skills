# skills

个人 agent skills 的源仓库。`install.sh` 把 `zh/` 下的 skill 以软链接平铺安装到各 agent 的 skills 目录。

## 安装

```sh
./install.sh zh                      # 软链接装到 ~/.agents、~/.codex、~/.claude、~/.cursor、~/.workbuddy 的 skills 目录
./install.sh zh --dry-run            # 预演,不落盘
./install.sh zh ~/my-agent/skills    # 指定目标目录
```

按目录名建立指向本仓库源码的软链接（若目标已有同名物理目录则先替换为软链接）;更名或移除的 skill 由脚本内的清理列表删除。

## Skills

| Skill | 什么时候用 |
| --- | --- |
| `me` | 所有开发请求必定加载；含通用开发规则与自动沉淀的定制化规则，按任务情境读取 |
| `git-commit` | 生成、规范化或检查 Git 提交信息;用户明确要求时执行提交或推送 |
| [`git-diff-report`](<zh/git-diff-report/SKILL.md>) | 比较两个 Git 节点或本地与指定提交，生成含目录树、左右差异和中文备注的离线 HTML |
| `code-review` | 开发完成后手动触发，直接规整本轮代码并修复明确的逻辑缺漏 |
| `writing-good-docs` | 写或重写一份成形文档时,先判断体裁再按该体裁的写作逻辑组织 |
| `writing-plexus-notes` | 把笔记安全写入本机 Plexus Markdown 工作区 |
| `svg-technical-diagrams` | 绘制技术笔记的可编辑 SVG 示意图，导出 PNG 并验收正文可读性 |
| `with-doc` | 为单次任务维护一份人读的工作记录 |
| `show-me` | 按真实执行顺序讲解仓库中的一个逻辑实现 |
| `learn-harness` | 把难知识真正讲懂（探测→规划→一步一检），或按同一套理论组织技术文档、分享与 onboarding |
| `using-cursor-cli` | 低带宽调度本地 Cursor Agent CLI 做分析、规划、结构化自动化或隔离代码修改 |
| `using-claude-cli` | 低带宽调度本地 Claude Code CLI 做分析、规划、结构化自动化或隔离代码修改 |
| `using-codex-cli` | 低带宽调度本地 Codex CLI 做分析、规划、结构化自动化或隔离代码修改 |
| `goal-discuss` | 以领域专业从业者视角辅助讨论需求，对齐产品最终形态与交付验收方式 |
| `goal-spec` | 将讨论定稿落盘为 `docs/goals/<slug>/goal.md`，只描述最终形态与交付验收标准 |
| `goal-run` | 通过 `goal run <slug>` 或 `goal` TUI 看板在后台 `tmux` 启动全自动脱手交付 |
| `goal-review` | 对 goal 分支或 PR 进行六维度规范审核，输出 `review.md` 与 PR 评论 |
| `goal-fix` | 自动消化审核意见，分诊修复问题、补齐测试并复跑交付态验收 |
| `goal-archive` | 在 PR 合并或中止后归档文档、回写摘要并清理分支与 worktree |

大多数 skill 由 agent 按 `description` 自行判断是否加载;`code-review` 仅在显式调用时加载；三个 CLI 调度 skill 也只在显式调用 `$using-*-cli` 或明确点名对应 CLI 时加载。`goal-*` 是一套配套的需求到归档脱手流水线（`goal-discuss` → `goal-spec` → `goal-run` 串联 `goal-review` / `goal-fix` / `goal-archive`）。

## 仓库结构

```text
AGENTS.md   # 本仓库约定(AI 协作规则唯一事实源)
CLAUDE.md   # @AGENTS.md 引入
zh/         # 独立 skill 源码,每个 skill 子目录含 SKILL.md,可带按需读取的专题文档
goal/       # goal 套件:TUI 后台任务看板、tmux 托管编排 CLI 与配套 6 个 goal-* skill
install.sh  # 安装脚本
skill-hub/  # 本机 Skill 全盘扫描、软链去重与 AI 工具快捷启动台 (含 Skill Hub.app)
```

改动前先读 `AGENTS.md`。中文单源,不维护英文镜像。

## Skill Hub (本机管理与快捷启动台)

`skill-hub/` 提供零第三方依赖的本机 `SKILL.md` 全盘扫描、版本分叉对比、一键软链去重及 AI 工具快捷启动面板:

```sh
# 方式 1: 直接双击打开原生桌面窗口应用（含 Dock 图标与右上角状态栏 ⚡ Skill Hub 指示，关闭窗口即自动停止后台服务）
open "skill-hub/Skill Hub.app"

# 方式 2: 命令行启停服务 (默认 http://127.0.0.1:8788，端口冲突自动顺延)
./skill-hub/ctl.sh start
./skill-hub/ctl.sh stop
./skill-hub/ctl.sh status

# 方式 3: 独立执行全盘扫描或软链对齐脚本
python3 skill-hub/scan_skills.py
python3 skill-hub/sync_skills.py
```

## 这里不放治理流程

试过两次都删了(v1 `modular-programming`、v2 `living-docs`),同一个理由:机制体量超过实际收益。理由和内容都在 git 历史里,tag `modular-v1-frozen` 指向 v1 冻结点。
