"""分角色 CLI 执行器与交互式 btw 对话启动器。"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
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
            "text",
        ]
        if model:
            cmd.extend(["--model", model])
        cmd.extend(extra_args)
        return _run_streaming(cmd, cwd)

    raise ValueError(f"不支持的 CLI 类型: {cli}")


def run_interactive_btw(repo_path: Path, goal_path: Path, role_cfg: dict[str, Any]) -> int:
    """在目标项目目录拉起交互式对话 Agent（btw），带上当前 goal 上下文。"""
    cli = str(role_cfg.get("cli") or "codex").strip()
    model = str(role_cfg.get("model") or "").strip()
    extra_args = [str(a) for a in role_cfg.get("args", [])]
    context_prompt = f"我们正在讨论当前项目的目标文档：{goal_path}。请先读取它，随时配合我探讨或处理相关问题。"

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
