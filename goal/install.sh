#!/usr/bin/env bash
# 安装 goal 命令到 ~/.local/bin/goal，并将 goal/skills/ 下的 3 个 skill 软链接到本机各 Agent skills 目录。
# 兼容 bash 3.2(macOS 自带)。
set -euo pipefail

goal_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
dry_run=0

usage() {
  cat <<'USAGE'
Usage:
  ./goal/install.sh [--dry-run] [target_dir ...]

安装 goal CLI/TUI 命令到 ~/.local/bin/goal，并将 goal/skills/ 下的 skill
软链接到目标 skills 目录（未传 target_dir 时安装到默认 5 个 Agent 目录）。
USAGE
}

targets=()
while (($#)); do
  case "$1" in
    -h|--help)
      usage
      exit 0
      ;;
    --dry-run)
      dry_run=1
      shift
      ;;
    *)
      targets+=("$1")
      shift
      ;;
  esac
done

bin_src="$goal_dir/bin/goal"
bin_dst="$HOME/.local/bin/goal"

if ((dry_run)); then
  echo "Dry run: would link $bin_dst -> $bin_src"
else
  mkdir -p "$HOME/.local/bin"
  rm -f "$bin_dst"
  ln -s "$bin_src" "$bin_dst"
  echo "Installed command: $bin_dst -> $bin_src"
fi

if ((${#targets[@]} == 0)); then
  targets=(
    "$HOME/.agents/skills"
    "$HOME/.codex/skills"
    "$HOME/.claude/skills"
    "$HOME/.cursor/skills"
    "$HOME/.workbuddy/skills"
  )
fi

skills=()
while IFS= read -r -d '' skill_file; do
  skills+=("$(dirname "$skill_file")")
done < <(find "$goal_dir/skills" -name SKILL.md -type f -print0)

removed_skills=(goal-review goal-fix goal-archive)

for target in "${targets[@]}"; do
  expanded="${target/#\~/$HOME}"
  if ((!dry_run)); then
    mkdir -p "$expanded"
  fi
  for old in "${removed_skills[@]}"; do
    old_dst="$expanded/$old"
    if [[ -L "$old_dst" || -e "$old_dst" ]]; then
      if ((dry_run)); then
        echo "Would remove obsolete $old_dst"
      else
        rm -rf "$old_dst"
        echo "Removed obsolete $old -> $old_dst"
      fi
    fi
  done
  for skill in "${skills[@]}"; do
    name="$(basename "$skill")"
    dst="$expanded/$name"
    if ((dry_run)); then
      echo "Would link $dst -> $skill"
    else
      rm -rf "$dst"
      ln -s "$skill" "$dst"
      echo "Linked $name -> $dst"
    fi
  done
done
