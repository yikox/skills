"""tmux 会话托管封装：后台启动、存活检查、实时接入与抓屏。"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path


def build_session_name(slug: str) -> str:
    """构造合法的 tmux 会话名。"""
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", slug).strip("-")
    return f"goal-{cleaned or 'task'}"


def ensure_tmux_available() -> None:
    """确认本机已安装 tmux。"""
    if not shutil.which("tmux"):
        raise RuntimeError("未检测到 tmux，请先安装（如 brew install tmux）")


def has_session(session_name: str) -> bool:
    """检查指定 tmux 会话是否存活。"""
    if not shutil.which("tmux"):
        return False
    res = subprocess.run(
        ["tmux", "has-session", "-t", session_name],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return res.returncode == 0


def start_detached_session(
    session_name: str,
    cwd: str | Path,
    command: list[str],
    env_overrides: dict[str, str] | None = None,
) -> None:
    """在后台创建独立 tmux 会话执行命令；退出后保持窗口可见便于排障。"""
    ensure_tmux_available()
    merged_env = {k: v for k, v in os.environ.items() if k.startswith("GOAL_")}
    if env_overrides:
        merged_env.update(env_overrides)
    cmd_str = " ".join(shlex.quote(part) for part in command)
    if merged_env:
        exports = " ".join(f"{k}={shlex.quote(v)}" for k, v in merged_env.items())
        cmd_str = f"env {exports} {cmd_str}"
    shell_cmd = f"{cmd_str}; echo ''; echo '[goal] 会话已结束，按 Ctrl-b d 脱离或输入 exit 关闭'; exec ${{SHELL:-/bin/zsh}}"
    res = subprocess.run(
        ["tmux", "new-session", "-d", "-s", session_name, "-c", str(cwd), shell_cmd],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        raise RuntimeError(f"创建 tmux 会话失败 ({session_name}): {res.stderr.strip()}")


def attach_session(session_name: str) -> int:
    """交互式接入 tmux 会话，detach 后返回调用方。"""
    ensure_tmux_available()
    if not has_session(session_name):
        raise RuntimeError(f"tmux 会话不存在: {session_name}")
    res = subprocess.run(["tmux", "attach-session", "-t", session_name], check=False)
    return res.returncode


def kill_session(session_name: str) -> None:
    """结束指定 tmux 会话（不存在时静默忽略）。"""
    if not has_session(session_name):
        return
    subprocess.run(
        ["tmux", "kill-session", "-t", session_name],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )


def capture_pane(session_name: str, lines: int = 40) -> str:
    """抓取 tmux 会话最近若干行输出。"""
    if not has_session(session_name):
        return ""
    res = subprocess.run(
        ["tmux", "capture-pane", "-p", "-t", session_name, "-S", f"-{lines}"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        check=False,
    )
    return res.stdout if res.returncode == 0 else ""
