"""配置管理：支持全局默认配置、项目级覆盖与轻量 CLI 修改。"""

from __future__ import annotations

import copy
import json
import os
import shutil
from pathlib import Path
from typing import Any

ROLES = ("dev", "review", "fix", "supervisor", "btw")


def detect_default_cli() -> str:
    """按本机可用性探测默认 CLI，优先 codex，其次 claude。"""
    for candidate in ("codex", "claude", "cursor"):
        if shutil.which(candidate):
            return candidate
    return "codex"


def build_default_config() -> dict[str, Any]:
    """生成开箱可用的默认配置。"""
    default_cli = detect_default_cli()
    review_cli = "claude" if shutil.which("claude") else default_cli
    return {
        "auto_merge": False,
        "max_supervisor_interventions": 5,
        "roles": {
            "dev": {"cli": default_cli, "model": "", "args": []},
            "review": {"cli": review_cli, "model": "", "args": []},
            "fix": {"cli": default_cli, "model": "", "args": []},
            "supervisor": {"cli": review_cli, "model": "", "args": []},
            "btw": {"cli": default_cli, "model": "", "args": []},
        },
    }


def get_global_config_path() -> Path:
    """返回全局配置文件路径，支持 GOAL_CONFIG_DIR 覆盖。"""
    base = os.environ.get("GOAL_CONFIG_DIR")
    if base:
        return Path(base).expanduser() / "config.json"
    return Path.home() / ".config" / "goal" / "config.json"


def get_local_config_path(repo_path: str | Path) -> Path:
    """返回项目级覆盖配置文件路径。"""
    return Path(repo_path) / ".goal" / "config.json"


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], val)
        else:
            result[key] = copy.deepcopy(val)
    return result


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def load_config(repo_path: str | Path | None = None) -> dict[str, Any]:
    """加载合并后的生效配置：默认值 <- 全局配置 <- 项目级配置。"""
    cfg = build_default_config()
    global_data = _read_json(get_global_config_path())
    if global_data:
        cfg = _deep_merge(cfg, global_data)
    if repo_path is not None:
        local_data = _read_json(get_local_config_path(repo_path))
        if local_data:
            cfg = _deep_merge(cfg, local_data)
    return cfg


def save_config(data: dict[str, Any], repo_path: str | Path | None = None, local: bool = False) -> Path:
    """写入全局或项目级配置文件。"""
    if local:
        if repo_path is None:
            raise ValueError("写入项目级配置需要提供 repo_path")
        target = get_local_config_path(repo_path)
    else:
        target = get_global_config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def set_config_value(
    key: str,
    value: str,
    repo_path: str | Path | None = None,
    local: bool = False,
) -> Path:
    """按点号路径设置配置项，如 roles.review.cli 或 max_supervisor_interventions。"""
    if local and repo_path is None:
        raise ValueError("当前不在 Git 仓库中，无法写入项目级配置")
    target = get_local_config_path(repo_path) if local else get_global_config_path()
    current = _read_json(target)
    parts = [p for p in key.split(".") if p]
    if not parts:
        raise ValueError("配置键不能为空")

    if parts[0] == "roles":
        if len(parts) != 3 or parts[1] not in ROLES or parts[2] not in ("cli", "model", "args"):
            raise ValueError(f"不支持的角色配置键: {key}")
        parsed_val: Any = value
        if parts[2] == "args":
            parsed_val = json.loads(value) if value.strip().startswith("[") else value.split()
        current.setdefault("roles", {}).setdefault(parts[1], {})[parts[2]] = parsed_val
    elif key == "auto_merge":
        if value not in ("true", "false"):
            raise ValueError("auto_merge 仅支持 true 或 false")
        current[key] = value == "true"
    elif key == "max_supervisor_interventions":
        num = int(value)
        if num < 1:
            raise ValueError("max_supervisor_interventions 必须 >= 1")
        current[key] = num
    else:
        raise ValueError(f"不支持的配置键: {key}")

    return save_config(current, repo_path=repo_path, local=local)
