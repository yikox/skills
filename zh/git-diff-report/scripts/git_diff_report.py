#!/usr/bin/env python3
"""采集只读 Git 差异，和中文备注合成离线 HTML。"""

import argparse
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys


TEMPLATE = Path(__file__).resolve().parents[1] / "assets" / "report.html"
PLACEHOLDER = "__GIT_DIFF_REPORT_DATA__"
DIFF_OPTIONS = (
    "--raw", "-z", "--patch", "--unified=3", "--find-renames",
    "--no-ext-diff", "--no-textconv", "--no-color", "--no-relative",
    "--submodule=short", "--ignore-submodules=dirty",
)


def git(repo, *args, diff_no_index=False):
    """禁止可选的索引写入、文件监控钩子及缺失对象的自动拉取。"""
    env = dict(os.environ, LC_ALL="C", GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1")
    result = subprocess.run(
        ["git", "--no-pager", "-c", "core.fsmonitor=false", "-c",
         "diff.suppressBlankEmpty=false", "-C", str(repo), *args],
        env=env, stdin=subprocess.DEVNULL, capture_output=True,
    )
    if result.returncode != 0 and not (diff_no_index and result.returncode == 1):
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(detail or f"Git 命令失败：{args[0]}（退出码 {result.returncode}）")
    return result.stdout


def resolve_commit(repo, ref):
    """固定引用指向的提交，防止比较与页面标签取到不同节点。"""
    try:
        oid = git(repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
    except ValueError as error:
        raise ValueError(f"无法解析提交 {ref!r}：{error}") from error
    oid = oid.decode("ascii").strip()
    label = ref if oid.startswith(ref) else f"{ref} · {oid[:8]}"
    return oid, label


def parse_diff(data):
    """用 NUL 分隔的元数据读路径，用后续补丁读 hunk；不解析补丁里的路径引号。"""
    if not data:
        return []
    raw, separator, patch = data.partition(b"\0\0")
    blocks = re.split(rb"^diff --git ", patch, flags=re.MULTILINE)
    if not separator or blocks[0]:
        raise ValueError("无法识别 Git 的差异输出格式")
    patches = iter(blocks[1:])
    records = iter(raw.split(b"\0"))
    files = []
    try:
        for record in records:
            old_mode, new_mode, _, _, code = record[1:].decode("ascii").split()
            status = code[0]
            source = os.fsdecode(next(records))
            file = {"path": source, "status": status, "hunks": []}
            if status in ("R", "C"):
                file["oldPath"] = source
                file["path"] = os.fsdecode(next(records))

            notices = []
            if old_mode != new_mode and "000000" not in (old_mode, new_mode):
                notices.append(f"文件模式：{old_mode} → {new_mode}。")
            # 类型变更的一个 raw 记录对应删除与新增两段补丁。
            for _ in range(2 if status == "T" else 1):
                text = next(patches).removesuffix(b"\n").decode("utf-8", errors="replace")
                hunk = None
                for line in text.split("\n"):
                    if line.startswith("@@ "):
                        hunk = {"header": line, "lines": []}
                        file["hunks"].append(hunk)
                    elif hunk is not None:
                        hunk["lines"].append(line)
                    elif line.startswith("Binary files ") and "二进制文件，不展示内容差异。" not in notices:
                        notices.append("二进制文件，不展示内容差异。")
            if notices:
                file["notice"] = " ".join(notices)
            files.append(file)
    except StopIteration as error:
        raise ValueError("Git 差异输出不完整，无法匹配路径与补丁") from error
    if next(patches, None) is not None:
        raise ValueError("Git 差异输出中有无法匹配路径的补丁")
    return files


def collect(repo, base, target):
    """在仓库根目录比较提交，或合并本地 tracked 与非忽略的 untracked 差异。"""
    root = Path(os.fsdecode(git(repo, "rev-parse", "--show-toplevel").removesuffix(b"\n")))
    lhs, left = resolve_commit(root, base)
    refs = [lhs]
    right = "本地工作区"
    if target is not None:
        rhs, right = resolve_commit(root, target)
        refs.append(rhs)
    files = {f["path"]: f for f in parse_diff(git(root, "diff", *DIFF_OPTIONS, *refs, "--"))}
    if target is None:
        others = git(root, "ls-files", "--others", "--exclude-standard", "-z")
        for raw_path in filter(None, others.split(b"\0")):
            path = os.fsdecode(raw_path)
            mode = (root / path).lstat().st_mode
            if not (stat.S_ISREG(mode) or stat.S_ISLNK(mode)):
                continue
            patch = git(root, "diff", "--no-index", *DIFF_OPTIONS, "--", os.devnull, f"./{path}",
                        diff_no_index=True)
            for item in parse_diff(patch):
                item["path"] = path
                if path not in files:
                    files[path] = item
                    continue
                # 暂存区删除、工作区重建同路径时保留两段差异，但树中只列一次。
                current = files[path]
                current["status"] = "M"
                current["hunks"].extend(item["hunks"])
                current["notice"] = " ".join(filter(None, (
                    "暂存区删除了该路径，工作区存在同名未跟踪文件；分别展示删除与新增。",
                    current.get("notice"), item.get("notice"),
                )))
    return {"left": left, "right": right, "files": [files[path] for path in sorted(files)]}


def apply_notes(report, notes):
    """按仓库相对路径、从 1 起算的 hunk 序号匹配人工或 agent 备注。"""
    if not isinstance(notes, dict):
        raise ValueError("备注必须是以文件路径为键的 JSON 对象")
    by_path = {file["path"]: file for file in report["files"]}
    for path, entry in notes.items():
        if path not in by_path:
            raise ValueError(f"备注路径不在差异中：{path!r}")
        if not isinstance(entry, dict) or entry.keys() - {"summary", "hunks"}:
            raise ValueError(f"{path!r} 的备注只接受 summary 和 hunks 字段")
        file = by_path[path]
        if "summary" in entry:
            summary = entry["summary"]
            if not isinstance(summary, str) or not summary.strip():
                raise ValueError(f"{path!r} 的 summary 必须是非空文本")
            file["note"] = summary
        hunks = entry.get("hunks", {})
        if not isinstance(hunks, dict):
            raise ValueError(f"{path!r} 的 hunks 必须是以差异块序号为键的 JSON 对象")
        valid = {str(index): hunk for index, hunk in enumerate(file["hunks"], 1)}
        for number, note in hunks.items():
            if number not in valid or not isinstance(note, str) or not note.strip():
                raise ValueError(f"{path!r} 第 {number} 块不存在或备注不是非空文本")
            valid[number]["note"] = note


def write_new(path, text):
    """只新建输出，不覆盖仓库文件或前一次报告。"""
    try:
        with path.open("x", encoding="utf-8", errors="backslashreplace", newline="\n") as dest:
            dest.write(text)
    except FileExistsError as error:
        raise ValueError(f"输出已存在，请换一个路径：{path}") from error


def main():
    parser = argparse.ArgumentParser(description="生成带中文备注的四列 Git 差异报告")
    commands = parser.add_subparsers(dest="command", required=True)
    read_git = commands.add_parser("collect", help="采集差异到 JSON")
    read_git.add_argument("base", nargs="?", default="HEAD", help="左侧提交，默认 HEAD")
    read_git.add_argument("target", nargs="?", help="右侧提交，省略时比较本地工作区")
    read_git.add_argument("-C", dest="repo", type=Path, default=Path.cwd(), help="目标仓库目录")
    read_git.add_argument("-o", "--output", type=Path, required=True, help="输出 JSON 路径")
    render = commands.add_parser("render", help="用差异 JSON 和备注生成离线 HTML")
    render.add_argument("data", type=Path, help="collect 输出的 JSON 路径")
    render.add_argument("--notes", type=Path, help="中文备注的 JSON 路径")
    render.add_argument("-o", "--output", type=Path, required=True, help="输出 HTML 路径")
    args = parser.parse_args()

    try:
        if args.command == "collect":
            report = collect(args.repo, args.base, args.target)
            text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        else:
            report = json.loads(args.data.read_text(encoding="utf-8"))
            if not isinstance(report, dict) or not isinstance(report.get("files"), list):
                raise ValueError("请提供由 collect 生成的差异 JSON")
            if args.notes:
                apply_notes(report, json.loads(args.notes.read_text(encoding="utf-8")))
            template = TEMPLATE.read_text(encoding="utf-8")
            if template.count(PLACEHOLDER) != 1:
                raise ValueError("HTML 模板缺少唯一的数据占位符")
            # 阻止代码或备注中的 </script> 提前闭合 JSON 数据标签。
            payload = json.dumps(report, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
            text = template.replace(PLACEHOLDER, payload, 1)
        write_new(args.output, text)
    except (OSError, ValueError) as error:
        parser.exit(1, f"错误：{error}\n")
    print(f"已生成 {args.output.resolve()}（{len(report['files'])} 个变更文件）")


if __name__ == "__main__":
    main()
