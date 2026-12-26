"""分角色 CLI 执行器与交互式 btw 对话启动器。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any


def _run_streaming(
    cmd: list[str],
    cwd: Path,
    env: dict[str, str] | None = None,
) -> tuple[int, str]:
    """流式执行子进程：隔离 stdin 并实时将 stdout/stderr 转发到当前终端。"""
    quiet = os.environ.get("GOAL_QUIET_STREAM") == "1"
    chunks: list[str] = []
    with subprocess.Popen(
        cmd,
        cwd=str(cwd),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    ) as proc:
        if proc.stdout is not None:
            for line in proc.stdout:
                chunks.append(line)
                if not quiet:
                    sys.stdout.write(line)
                    sys.stdout.flush()
        rc = proc.wait()
    return (rc, "".join(chunks).strip())


def _format_tool_summary(params: dict[str, Any]) -> str:
    """提取工具参数中的关键可读信息。"""
    for key in ("toolSummary", "CommandLine", "Path", "Query", "Pattern"):
        val = params.get(key)
        if isinstance(val, str) and val.strip():
            text = val.strip().replace("\n", " ")
            return text[:97] + "..." if len(text) > 100 else text
    return ""


def _emit_stream_text(text: str, quiet: bool) -> None:
    if not quiet:
        sys.stdout.write(text)
        sys.stdout.flush()


def _run_streaming_agy(cmd: list[str], cwd: Path) -> tuple[int, str]:
    """解析 agy stream-json NDJSON 事件流，实时打印工具调用与增量回复。"""
    quiet = os.environ.get("GOAL_QUIET_STREAM") == "1"
    final_response = ""
    delta_chunks: list[str] = []
    raw_lines: list[str] = []
    in_delta = False

    with subprocess.Popen(
        cmd,
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    ) as proc:
        if proc.stdout is not None:
            for raw_line in proc.stdout:
                stripped = raw_line.strip()
                if not stripped:
                    continue
                try:
                    evt = json.loads(stripped)
                except json.JSONDecodeError:
                    raw_lines.append(stripped)
                    if in_delta:
                        _emit_stream_text("\n", quiet)
                        in_delta = False
                    _emit_stream_text(raw_line, quiet)
                    continue

                if not isinstance(evt, dict):
                    continue
                now = datetime.now().strftime("%H:%M:%S")
                etype = evt.get("event")

                if etype == "init":
                    model = evt.get("init", {}).get("model", "")
                    _emit_stream_text(f"[{now}] [agy] 会话已启动 (model={model})\n", quiet)
                elif etype == "step_update":
                    su = evt.get("step_update", {})
                    stype = su.get("step_type")
                    state = su.get("state")
                    if stype == "tool":
                        tname = su.get("tool_name") or su.get("tool_info", {}).get("name", "tool")
                        if state == "ACTIVE":
                            if in_delta:
                                _emit_stream_text("\n", quiet)
                                in_delta = False
                            params = su.get("tool_info", {}).get("parameters", {})
                            summary = _format_tool_summary(params) if isinstance(params, dict) else ""
                            detail = f" ({summary})" if summary else ""
                            _emit_stream_text(f"[{now}] ▶ 工具: {tname}{detail}\n", quiet)
                        elif state == "DONE":
                            dur = su.get("duration_seconds")
                            dur_str = f" ({dur:.1f}s)" if isinstance(dur, (int, float)) else ""
                            _emit_stream_text(f"[{now}] ✓ 完成: {tname}{dur_str}\n", quiet)
                    elif stype == "agent_response":
                        delta = su.get("text_delta")
                        if isinstance(delta, str) and delta:
                            delta_chunks.append(delta)
                            _emit_stream_text(delta, quiet)
                            in_delta = not delta.endswith("\n")
                elif etype == "result":
                    res_obj = evt.get("result", {})
                    if isinstance(res_obj.get("response"), str):
                        final_response = res_obj["response"].strip()
                    if in_delta:
                        _emit_stream_text("\n", quiet)
                        in_delta = False
                    status = res_obj.get("status", "")
                    dur = res_obj.get("duration_seconds")
                    dur_str = f", 耗时 {dur:.1f}s" if isinstance(dur, (int, float)) else ""
                    _emit_stream_text(f"[{now}] [agy] 本轮结束 (status={status}{dur_str})\n", quiet)

        rc = proc.wait()

    output = final_response or "".join(delta_chunks).strip() or "\n".join(raw_lines).strip()
    return (rc, output)


def _run_mock(role: str, cwd: Path, prompt: str, readonly: bool) -> tuple[int, str]:
    """执行测试用 mock runner（通过 GOAL_MOCK_SCRIPT 注入场景脚本）。"""
    script = os.environ.get("GOAL_MOCK_SCRIPT")
    if not script:
        return (0, f"[mock:{role}] 已模拟执行。")

    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt", delete=False) as tf:
        tf.write(prompt)
        prompt_path = tf.name

    try:
        env = os.environ.copy()
        env["GOAL_MOCK_ROLE"] = role
        env["GOAL_MOCK_CWD"] = str(cwd)
        env["GOAL_MOCK_PROMPT_FILE"] = prompt_path
        env["GOAL_MOCK_READONLY"] = "1" if readonly else "0"
        return _run_streaming(["python3", script], cwd, env=env)
    finally:
        Path(prompt_path).unlink(missing_ok=True)


def run_role(
    role: str,
    role_cfg: dict[str, Any],
    cwd: Path,
    prompt: str,
    readonly: bool = False,
) -> tuple[int, str]:
    """按配置调用对应 CLI（codex / claude / cursor / mock）执行单次无交互任务。"""
    cli = str(role_cfg.get("cli") or "codex").strip()
    model = str(role_cfg.get("model") or "").strip()
    extra_args = [str(a) for a in role_cfg.get("args", [])]

    if cli == "mock":
        return _run_mock(role, cwd, prompt, readonly)

    if cli == "codex":
        sandbox = "read-only" if readonly else "workspace-write"
        with tempfile.NamedTemporaryFile("w+", encoding="utf-8", suffix=".txt", delete=False) as out_f:
            out_path = Path(out_f.name)
        try:
            cmd = ["codex", "-a", "never", "exec", "-C", str(cwd), "-s", sandbox, "--output-last-message", str(out_path)]
            if model:
                cmd.extend(["-m", model])
            cmd.extend(extra_args)
            cmd.append(prompt)
            rc, streamed = _run_streaming(cmd, cwd)
            last_msg = out_path.read_text(encoding="utf-8").strip() if out_path.is_file() else ""
            output = last_msg or streamed
            return (rc, output)
        finally:
            out_path.unlink(missing_ok=True)

    if cli == "claude":
        perm_mode = "plan" if readonly else "acceptEdits"
        tools = "Read,Grep,Glob,Bash" if readonly else "Read,Grep,Glob,Edit,Write,Bash"
        cmd = [
            "claude",
            "--print",
            "--permission-mode",
            perm_mode,
            "--tools",
            tools,
            "--no-session-persistence",
        ]
        if model:
            cmd.extend(["--model", model])
        cmd.extend(extra_args)
        cmd.append(prompt)
        return _run_streaming(cmd, cwd)

    if cli == "cursor":
        cmd = ["cursor", "agent", "--print"]
        if model:
            cmd.extend(["--model", model])
        cmd.extend(extra_args)
        cmd.append(prompt)
        return _run_streaming(cmd, cwd)

    if cli in ("agy", "antigravity"):
        effective_prompt = (
            f"【严格只读模式：禁止修改、新建或删除任何文件】\n{prompt}" if readonly else prompt
        )
        cmd = [
            "agy",
            f"--print={effective_prompt}",
            "--mode",
            "auto",
            "--dangerously-skip-permissions",
            "--output-format",
            "stream-json",
        ]
        if model:
            cmd.extend(["--model", model])
        cmd.extend(extra_args)
        return _run_streaming_agy(cmd, cwd)

    raise ValueError(f"不支持的 CLI 类型: {cli}")


def build_btw_prompt(goal_path: Path, slug: str = "", status: str = "") -> str:
    """构造交互式 btw 会话的初始上下文提示。"""
    if status == "awaiting_human" and slug:
        return (
            f"我们当前处于父目标 `{slug}`（分支 `goal/{slug}`，待人工验收）的 worktree 现场，目标文档为：{goal_path}。"
            "请先读取它，配合我体验、微调代码或讨论后续需求。"
            f"如果我要在此基础上做后续补齐/二期开发，请引导我基于 `goal/{slug}` 起草**独立的叠栈子目标**"
            f"（新建独立 `<child>` slug、写入 `docs/goals/<child>/goal.md` 且 `base_branch: goal/{slug}`），"
            f"**不要重写父目标的 `docs/goals/{slug}/goal.md`**。"
        )
    return f"我们正在讨论当前项目的目标文档：{goal_path}。请先读取它，随时配合我探讨或处理相关问题。"


def run_interactive_btw(
    repo_path: Path,
    goal_path: Path,
    role_cfg: dict[str, Any],
    slug: str = "",
    status: str = "",
) -> int:
    """在目标项目目录拉起交互式对话 Agent（btw），带上当前 goal 上下文。"""
    cli = str(role_cfg.get("cli") or "codex").strip()
    model = str(role_cfg.get("model") or "").strip()
    extra_args = [str(a) for a in role_cfg.get("args", [])]
    context_prompt = build_btw_prompt(goal_path, slug=slug, status=status)

    if cli == "mock":
        return 0
    if cli == "claude":
        cmd = ["claude"]
        if model:
            cmd.extend(["--model", model])
        cmd.extend(extra_args)
        cmd.append(context_prompt)
        return subprocess.run(cmd, cwd=str(repo_path), check=False).returncode
    if cli == "codex":
        cmd = ["codex", "-C", str(repo_path)]
        if model:
            cmd.extend(["-m", model])
        cmd.extend(extra_args)
        cmd.append(context_prompt)
        return subprocess.run(cmd, cwd=str(repo_path), check=False).returncode
    if cli == "cursor":
        cmd = ["cursor", "agent"]
        if model:
            cmd.extend(["--model", model])
        cmd.extend(extra_args)
        cmd.append(context_prompt)
        return subprocess.run(cmd, cwd=str(repo_path), check=False).returncode

    if cli in ("agy", "antigravity"):
        cmd = ["agy", f"--prompt-interactive={context_prompt}"]
        if model:
            cmd.extend(["--model", model])
        cmd.extend(extra_args)
        return subprocess.run(cmd, cwd=str(repo_path), check=False).returncode

    raise ValueError(f"不支持的交互式 CLI 类型: {cli}")
