"""系统通知封装（macOS 优先，失败静默不阻塞流水线）。"""

from __future__ import annotations

import os
import platform
import subprocess


def send_notification(title: str, message: str) -> bool:
    """发送系统桌面通知；禁用或非 macOS 环境静默跳过。"""
    if os.environ.get("GOAL_DISABLE_NOTIFY") == "1":
        return False
    if platform.system() != "Darwin":
        return False
    safe_title = title.replace("\\", "\\\\").replace('"', '\\"')
    safe_msg = message.replace("\\", "\\\\").replace('"', '\\"')
    script = f'display notification "{safe_msg}" with title "{safe_title}"'
    try:
        res = subprocess.run(
            ["osascript", "-e", script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
