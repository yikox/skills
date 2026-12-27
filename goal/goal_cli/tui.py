"""基于标准库 curses 的全屏任务看板 TUI（方案 A 左右分栏 Master-Detail）。"""

from __future__ import annotations

import curses
import os
import unicodedata
from pathlib import Path
from typing import Sequence

from goal_cli import config as cfg_mod
from goal_cli import pipeline, registry, runners, tmux_ops

STATUS_ICONS = {
    "idle": "⚪",
    "running": "🔵",
    "reviewing": "🟡",
    "fixing": "🟡",
    "supervising": "🟡",
    "paused": "🔴",
    "awaiting_human": "🟣",
    "archived": "🟢",
}


def char_width(ch: str) -> int:
    """计算单个字符终端显示宽度（兼容中文全角字符）。"""
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


def display_width(text: str) -> int:
    """计算字符串终端显示宽度。"""
    return sum(char_width(c) for c in text)


def truncate_text(text: str, max_w: int) -> str:
    """按显示宽度安全截断文本，不把宽字符截断到半个。"""
    if max_w <= 0:
        return ""
    if display_width(text) <= max_w:
        return text
    out: list[str] = []
    cur = 0
    limit = max(0, max_w - 1)
    for ch in text:
        w = char_width(ch)
        if cur + w > limit:
            break
        out.append(ch)
        cur += w
    return "".join(out) + ("…" if max_w >= 1 else "")


def wrap_text(text: str, max_w: int) -> list[str]:
    """按终端显示宽度把多行文本折行。"""
    if max_w <= 1:
        return [text]
    lines: list[str] = []
    for raw_line in text.splitlines() or [""]:
        if not raw_line:
            lines.append("")
            continue
        buf: list[str] = []
        cur = 0
        for ch in raw_line:
            w = char_width(ch)
            if cur + w > max_w and buf:
                lines.append("".join(buf))
                buf = [ch]
                cur = w
            else:
                buf.append(ch)
                cur += w
        if buf:
            lines.append("".join(buf))
    return lines or [""]


FOCUS_ORDER = ("list", "doc", "log")
VIEW_MODES = ("all", "active", "archived")
VIEW_LABELS = {"all": "全部视图", "active": "活跃视图", "archived": "归档视图"}


def next_focus(current: str) -> str:
    """在目标列表、goal.md 全文与阶段动态三个面板间循环切换焦点。"""
    if current not in FOCUS_ORDER:
        return FOCUS_ORDER[0]
    idx = FOCUS_ORDER.index(current)
    return FOCUS_ORDER[(idx + 1) % len(FOCUS_ORDER)]


def next_view_mode(current: str) -> str:
    """在全部、活跃、归档三种视图间循环切换。"""
    if current not in VIEW_MODES:
        return VIEW_MODES[0]
    idx = VIEW_MODES.index(current)
    return VIEW_MODES[(idx + 1) % len(VIEW_MODES)]


def compute_summary_counts(records: Sequence[registry.GoalRecord]) -> tuple[int, int]:
    """统计本机运行中与暂停待处理目标数。"""
    running = sum(1 for r in records if r.status in ("running", "reviewing", "fixing", "supervising"))
    paused = sum(1 for r in records if r.status == "paused")
    return running, paused


def order_goal_tree(records: Sequence[registry.GoalRecord]) -> list[registry.GoalRecord]:
    """按同仓库父目标将叠栈子目标紧随父目标排列。"""
    by_key = {(r.repo_root, r.slug): r for r in records}
    children: dict[tuple[Path, str], list[registry.GoalRecord]] = {}
    roots: list[registry.GoalRecord] = []
    for rec in records:
        parent_slug = rec.base_branch.removeprefix("goal/") if rec.base_branch.startswith("goal/") else ""
        parent_key = (rec.repo_root, parent_slug)
        if parent_slug and parent_slug != rec.slug and parent_key in by_key:
            children.setdefault(parent_key, []).append(rec)
        else:
            roots.append(rec)
    out: list[registry.GoalRecord] = []
    seen: set[tuple[Path, str]] = set()

    def append_tree(rec: registry.GoalRecord) -> None:
        key = (rec.repo_root, rec.slug)
        if key in seen:
            return
        seen.add(key)
        out.append(rec)
        for child in children.get(key, []):
            append_tree(child)

    for rec in roots:
        append_tree(rec)
    for rec in records:
        append_tree(rec)
    return out


def goal_tree_prefix(rec: registry.GoalRecord, records: Sequence[registry.GoalRecord]) -> str:
    """返回目标在列表中的树形缩进。"""
    by_key = {(r.repo_root, r.slug): r for r in records}
    depth = 0
    parent_slug = rec.base_branch.removeprefix("goal/") if rec.base_branch.startswith("goal/") else ""
    seen = {rec.slug}
    while parent_slug and parent_slug not in seen:
        parent = by_key.get((rec.repo_root, parent_slug))
        if parent is None:
            break
        depth += 1
        seen.add(parent_slug)
        parent_slug = parent.base_branch.removeprefix("goal/") if parent.base_branch.startswith("goal/") else ""
    return ("  " * max(0, depth - 1) + "└─ ") if depth else ""


def format_goal_list_lines(
    item: registry.GoalRecord,
    records: Sequence[registry.GoalRecord],
    is_sel: bool,
) -> tuple[str, str]:
    """构造左侧目标列表单个条目的两行显示文本（子目标两行整体缩进）。"""
    icon = STATUS_ICONS.get(item.status, "⚪")
    tree_prefix = goal_tree_prefix(item, records)
    sub_indent = " " * display_width(tree_prefix)
    line1 = f"{'▸' if is_sel else ' '} {tree_prefix}{icon} {item.repo_name}"
    line2 = f"    {sub_indent}{item.slug} · {item.status_label}"
    return (line1, line2)


def extract_archive_summary(goal_content: str) -> list[str]:
    """从已归档 goal.md 中提取“## 归档摘要”段落内容。"""
    lines: list[str] = []
    in_section = False
    for raw in goal_content.splitlines():
        stripped = raw.strip()
        if stripped == "## 归档摘要":
            in_section = True
            continue
        if in_section:
            if stripped.startswith("## "):
                break
            if stripped:
                lines.append(stripped)
    return lines


def build_bottom_lines(rec: registry.GoalRecord, width: int) -> list[tuple[str, str]]:
    """构造右侧下半区的折行内容（置顶展示暂停原因或归档交付成果摘要，以及倒序动态）。"""
    safe_w = max(12, width)
    lines: list[tuple[str, str]] = []
    if rec.status == "awaiting_human" and rec.human_checklist:
        for line in wrap_text("🟣 待人工签收清单（按 [m] 合并归档 / [f] 反馈打回）：", safe_w):
            lines.append((line, "awaiting_human"))
        for idx, item in enumerate(rec.human_checklist, 1):
            for line in wrap_text(f"  {idx}. {item}", safe_w):
                lines.append((line, "awaiting_human"))
    if rec.status == "paused" and rec.pause_reasons:
        for line in wrap_text("⚠ 暂停原因 / 管理员建议：", safe_w):
            lines.append((line, "paused"))
        for idx, reason in enumerate(rec.pause_reasons, 1):
            for line in wrap_text(f"  {idx}. {reason}", safe_w):
                lines.append((line, "paused"))
    if rec.is_archived:
        summary_lines = extract_archive_summary(rec.goal_content)
        if summary_lines:
            for line in wrap_text("✅ 交付成果摘要：", safe_w):
                lines.append((line, "archived"))
            for item in summary_lines:
                for line in wrap_text(f"  {item}", safe_w):
                    lines.append((line, "archived"))
    for ev in reversed(rec.events):
        ev_text = f"{ev.get('ts', '--:--')} [{ev.get('role', '-')}] {ev.get('message', '')}"
        for line in wrap_text(ev_text, safe_w):
            lines.append((line, ""))
    return lines


def _safe_addstr(win: curses.window, y: int, x: int, text: str, max_w: int, attr: int = 0) -> None:
    h, w = win.getmaxyx()
    if y < 0 or y >= h or x < 0 or x >= w:
        return
    avail = min(max_w, w - x - 1)
    if avail <= 0:
        return
    clipped = truncate_text(text, avail)
    try:
        win.addstr(y, x, clipped, attr)
    except curses.error:
        pass


def _init_colors() -> dict[str, int]:
    curses.start_color()
    try:
        curses.use_default_colors()
    except curses.error:
        pass
    pairs = {
        "header": (curses.COLOR_CYAN, -1),
        "selected": (curses.COLOR_BLACK, curses.COLOR_CYAN),
        "paused": (curses.COLOR_RED, -1),
        "running": (curses.COLOR_BLUE, -1),
        "reviewing": (curses.COLOR_YELLOW, -1),
        "archived": (curses.COLOR_GREEN, -1),
        "dim": (curses.COLOR_WHITE, -1),
    }
    attrs: dict[str, int] = {}
    for idx, (name, (fg, bg)) in enumerate(pairs.items(), 1):
        try:
            curses.init_pair(idx, fg, bg)
            attrs[name] = curses.color_pair(idx)
        except curses.error:
            attrs[name] = curses.A_NORMAL
    return attrs


def _dynamic_footer(rec: registry.GoalRecord | None) -> str:
    if rec is None:
        return "[Tab] 切焦点  [v] 全部/活跃/归档  [q] 退出"
    if rec.status == "idle":
        return "[r] 启动执行  [b] btw 进项目聊  [Tab] 切焦点  [v] 全部/活跃/归档  [q] 退出"
    if rec.status == "paused":
        return "[r] 继续执行  [Enter] 进 tmux 现场  [b] btw 进项目聊  [Tab] 切焦点  [v] 全部/活跃/归档  [q] 退出"
    if rec.status == "archived":
        return "[b] btw 进项目聊  [Tab] 切焦点  [v] 全部/活跃/归档  [q] 退出"
    if rec.status == "awaiting_human":
        return "[m] 合并归档  [f] 反馈打回  [b] 现场对话  [Tab] 切焦点  [v] 全部/活跃/归档  [q] 退出"
    return "[Enter] 进 tmux 现场  [b] btw 进项目聊  [Tab] 切焦点  [v] 全部/活跃/归档  [q] 退出"


def resolve_btw_workdir(rec: registry.GoalRecord) -> Path:
    """优先在目标隔离 worktree 中启动 btw；无可用目录时回退到仓库根目录。"""
    if rec.worktree_path:
        worktree_path = Path(rec.worktree_path)
        if worktree_path.is_dir():
            return worktree_path
    return rec.repo_root


def _run_blocked_message(rec: registry.GoalRecord) -> str:
    """解释为何当前状态不能通过 [r] 启动或继续执行。"""
    if rec.status == "awaiting_human":
        return f"{rec.slug} 等待人工处理，请按 [m] 合并归档或 [f] 反馈打回"
    if rec.status in ("running", "reviewing", "fixing", "supervising"):
        return f"{rec.slug} 当前正在运行中"
    return f"{rec.slug} 当前状态为「{rec.status_label}」，不可启动执行"


def _draw_screen(
    stdscr: curses.window,
    attrs: dict[str, int],
    records: list[registry.GoalRecord],
    selected_idx: int,
    doc_scroll: int,
    log_scroll: int | None,
    focus: str,
    view_mode: str,
    flash_msg: str,
) -> tuple[int, int, tuple[int, int, int, int, int]]:
    stdscr.erase()
    max_y, max_x = stdscr.getmaxyx()
    if max_y < 10 or max_x < 40:
        _safe_addstr(stdscr, 0, 1, "终端窗口过小，请放大后查看 goal 看板", max_x - 2)
        stdscr.refresh()
        return (0, 0, (0, 0, 0, 0, 0))

    all_goals = registry.discover_all_goals(include_archived=True)
    run_cnt, pause_cnt = compute_summary_counts(all_goals)
    arch_cnt = sum(1 for r in all_goals if r.is_archived)
    view_label = VIEW_LABELS.get(view_mode, "全部视图")

    # 顶栏
    header = f" goal ── 本机总览 ── 运行中: {run_cnt}  暂停: {pause_cnt}  已完成: {arch_cnt}  [{view_label}] "
    _safe_addstr(stdscr, 0, 0, header, max_x, attrs.get("header", 0) | curses.A_BOLD)
    stdscr.hline(1, 0, curses.ACS_HLINE, max_x)

    body_top = 2
    footer_y = max_y - 1
    body_h = footer_y - body_top - 1
    stdscr.hline(footer_y - 1, 0, curses.ACS_HLINE, max_x)

    rec = records[selected_idx] if records and 0 <= selected_idx < len(records) else None
    footer_text = flash_msg if flash_msg else _dynamic_footer(rec)
    _safe_addstr(stdscr, footer_y, 1, footer_text, max_x - 2, curses.A_BOLD)

    narrow = max_x < 96
    if narrow:
        list_h = max(4, body_h // 3)
        detail_top = body_top + list_h + 1
        list_w = max_x
        detail_x = 0
        detail_w = max_x
        detail_h = max(4, (footer_y - 1) - detail_top)
        stdscr.hline(body_top + list_h, 0, curses.ACS_HLINE, max_x)
    else:
        list_w = max(28, int(max_x * 0.35))
        list_h = body_h
        detail_x = list_w + 1
        detail_w = max_x - detail_x
        detail_top = body_top
        detail_h = body_h
        stdscr.vline(body_top, list_w, curses.ACS_VLINE, body_h)

    # 左侧：目标列表
    list_prefix = "▶ " if focus == "list" else ""
    _safe_addstr(stdscr, body_top, 1, f"{list_prefix}本机目标 ({len(records)})", list_w - 2, curses.A_BOLD)
    if not records:
        _safe_addstr(stdscr, body_top + 2, 2, "暂无匹配的目标文档", list_w - 3)
    else:
        visible_slots = max(1, (list_h - 1) // 2)
        start_idx = max(0, selected_idx - visible_slots + 1) if selected_idx >= visible_slots else 0
        row_y = body_top + 1
        for i in range(start_idx, min(len(records), start_idx + visible_slots)):
            item = records[i]
            is_sel = i == selected_idx
            line1, line2 = format_goal_list_lines(item, records, is_sel)
            row_attr = attrs.get("selected", curses.A_REVERSE) if is_sel else attrs.get(item.status, 0)
            _safe_addstr(stdscr, row_y, 1, line1, list_w - 2, row_attr | (curses.A_BOLD if is_sel else 0))
            _safe_addstr(stdscr, row_y + 1, 1, line2, list_w - 2, row_attr)
            row_y += 2

    # 右侧：上 goal.md 全文 + 下当前 Agent 与动态
    if rec is not None and detail_h >= 6:
        top_h = max(3, int(detail_h * 0.58))
        bot_top = detail_top + top_h + 1
        bot_h = max(2, (detail_top + detail_h) - bot_top)
        stdscr.hline(detail_top + top_h, detail_x, curses.ACS_HLINE, detail_w)

        wrapped = wrap_text(rec.goal_content, max(10, detail_w - 2))
        doc_view_h = max(1, top_h - 1)
        max_scroll = max(0, len(wrapped) - doc_view_h)
        clamped_scroll = max(0, min(doc_scroll, max_scroll))
        doc_prefix = "▶ " if focus == "doc" else ""
        doc_end = min(len(wrapped), clamped_scroll + doc_view_h)
        doc_pos = f"{clamped_scroll + 1}-{doc_end}/{len(wrapped)}" if wrapped else "0/0"
        _safe_addstr(
            stdscr,
            detail_top,
            detail_x + 1,
            f"{doc_prefix}goal.md 全文 ({rec.repo_name}/{rec.slug}) [{doc_pos}] [J/K]",
            detail_w - 2,
            curses.A_BOLD,
        )
        for offset in range(doc_view_h):
            line_idx = clamped_scroll + offset
            if line_idx >= len(wrapped):
                break
            _safe_addstr(stdscr, detail_top + 1 + offset, detail_x + 1, wrapped[line_idx], detail_w - 2)

        agent_desc = (
            f"{rec.current_role} ({rec.current_cli or '-'}"
            + (f" / {rec.current_model}" if rec.current_model else "")
            + ")"
            if rec.current_role
            else "尚未启动"
        )
        pr_desc = f" | PR: #{rec.pr_number}" if rec.pr_number else ""
        log_prefix = "▶ " if focus == "log" else ""
        _safe_addstr(
            stdscr,
            bot_top,
            detail_x + 1,
            f"{log_prefix}当前执行: {agent_desc} · {rec.status_label}{pr_desc}",
            detail_w - 2,
            attrs.get(rec.status, 0) | curses.A_BOLD,
        )

        bottom_lines = build_bottom_lines(rec, max(12, detail_w - 2))
        avail_ev = max(0, bot_h - 1)
        max_log_scroll = max(0, len(bottom_lines) - avail_ev)
        if log_scroll is None:
            cur_log_scroll = 0
        else:
            cur_log_scroll = max(0, min(log_scroll, max_log_scroll))

        for offset in range(avail_ev):
            line_idx = cur_log_scroll + offset
            if line_idx >= len(bottom_lines):
                break
            text_line, style_name = bottom_lines[line_idx]
            if style_name in ("paused", "archived"):
                line_attr = attrs.get(style_name, 0) | curses.A_BOLD
            else:
                line_attr = 0
            _safe_addstr(stdscr, bot_top + 1 + offset, detail_x + 1, text_line, detail_w - 2, line_attr)

        stdscr.refresh()
        return (clamped_scroll, cur_log_scroll, (list_w, detail_x, detail_top, top_h, bot_top))

    stdscr.refresh()
    return (0, 0, (list_w, detail_x, detail_top, detail_top, detail_top))


def _tui_loop(stdscr: curses.window, cwd: Path | None) -> int:
    curses.curs_set(0)
    stdscr.nodelay(False)
    stdscr.timeout(1000)
    try:
        curses.mousemask(curses.ALL_MOUSE_EVENTS | curses.REPORT_MOUSE_POSITION)
    except curses.error:
        pass
    attrs = _init_colors()

    selected_idx = 0
    doc_scroll = 0
    log_scroll: int | None = None
    focus = "list"
    view_mode = "all"
    flash_msg = ""

    while True:
        all_records = order_goal_tree(
            registry.discover_all_goals(cwd=cwd, include_archived=(view_mode != "active"))
        )
        if view_mode == "active":
            records = [r for r in all_records if not r.is_archived]
        elif view_mode == "archived":
            records = [r for r in all_records if r.is_archived]
        else:
            records = all_records
        if records:
            selected_idx = max(0, min(selected_idx, len(records) - 1))
        else:
            selected_idx = 0

        doc_scroll, cur_log_scroll, layout = _draw_screen(
            stdscr, attrs, records, selected_idx, doc_scroll, log_scroll, focus, view_mode, flash_msg
        )
        flash_msg = ""

        key = stdscr.getch()
        if key == -1:
            continue
        if key in (ord("q"), ord("Q")):
            return 0
        if key == 9:  # Tab 切换面板焦点
            focus = next_focus(focus)
            continue
        if key in (ord("v"), ord("V")):
            view_mode = next_view_mode(view_mode)
            selected_idx = 0
            doc_scroll = 0
            log_scroll = None
            continue
        if key == curses.KEY_MOUSE and records:
            try:
                _, mx, my, _, bstate = curses.getmouse()
            except curses.error:
                continue
            list_w, detail_x, detail_top, top_h, bot_top = layout
            wheel_up = bool(bstate & getattr(curses, "BUTTON4_PRESSED", 0))
            wheel_down = bool(bstate & getattr(curses, "BUTTON5_PRESSED", 0))
            if wheel_up or wheel_down:
                delta = -3 if wheel_up else 3
                if mx >= detail_x and my >= bot_top:
                    log_scroll = max(0, cur_log_scroll + delta)
                elif mx >= detail_x and my >= detail_top and my < detail_top + top_h:
                    doc_scroll = max(0, doc_scroll + delta)
                elif mx < list_w:
                    step = -1 if wheel_up else 1
                    new_idx = max(0, min(len(records) - 1, selected_idx + step))
                    if new_idx != selected_idx:
                        selected_idx = new_idx
                        doc_scroll = 0
                        log_scroll = None
            continue
        if key in (curses.KEY_UP, ord("k")) and records:
            if focus == "doc":
                doc_scroll = max(0, doc_scroll - 2)
            elif focus == "log":
                log_scroll = max(0, cur_log_scroll - 2)
            elif selected_idx > 0:
                selected_idx -= 1
                doc_scroll = 0
                log_scroll = None
            continue
        if key in (curses.KEY_DOWN, ord("j")) and records:
            if focus == "doc":
                doc_scroll += 2
            elif focus == "log":
                log_scroll = cur_log_scroll + 2
            elif selected_idx < len(records) - 1:
                selected_idx += 1
                doc_scroll = 0
                log_scroll = None
            continue
        if key in (ord("J"), curses.KEY_NPAGE):
            doc_scroll += 5
            continue
        if key in (ord("K"), curses.KEY_PPAGE):
            doc_scroll = max(0, doc_scroll - 5)
            continue
        if key in (ord("u"), ord("U")):
            log_scroll = max(0, cur_log_scroll - 3)
            continue
        if key in (ord("d"), ord("D")):
            log_scroll = cur_log_scroll + 3
            continue

        if not records:
            continue
        rec = records[selected_idx]

        if key in (ord("r"), ord("R")):
            if rec.status in ("idle", "paused"):
                try:
                    session_name = pipeline.launch_worker(rec)
                    flash_msg = f"已在后台启动 {rec.slug} ({session_name})"
                except Exception as exc:
                    flash_msg = f"启动失败: {exc}"
            else:
                flash_msg = _run_blocked_message(rec)
            continue

        if key in (10, 13, curses.KEY_ENTER):
            session_name = rec.tmux_session or tmux_ops.build_session_name(rec.slug)
            if not tmux_ops.has_session(session_name):
                flash_msg = f"后台会话 {session_name} 未在运行"
                continue
            curses.endwin()
            try:
                tmux_ops.attach_session(session_name)
            finally:
                stdscr = curses.initscr()
                curses.curs_set(0)
                stdscr.timeout(1000)
            continue

        if key in (ord("b"), ord("B")):
            cfg = cfg_mod.load_config(rec.repo_root)
            btw_cfg = cfg.get("roles", {}).get("btw", {})
            curses.endwin()
            try:
                workdir = resolve_btw_workdir(rec)
                runners.run_interactive_btw(workdir, rec.goal_path, btw_cfg, slug=rec.slug, status=rec.status)
            except Exception as exc:
                flash_msg = f"拉起 btw 失败: {exc}"
            finally:
                stdscr = curses.initscr()
                curses.curs_set(0)
                stdscr.timeout(1000)
            continue

        if key in (ord("m"), ord("M")):
            if rec.status != "awaiting_human":
                flash_msg = f"{rec.slug} 当前状态为「{rec.status_label}」，不可合并归档"
            else:
                _draw_screen(
                    stdscr,
                    attrs,
                    records,
                    selected_idx,
                    doc_scroll,
                    cur_log_scroll,
                    focus,
                    view_mode,
                    f"正在合并并归档 {rec.slug}，请稍候...",
                )
                try:
                    flash_msg = pipeline.human_action(rec.repo_root, rec.slug, feedback=None)
                except RuntimeError as exc:
                    flash_msg = str(exc)
                except Exception as exc:
                    flash_msg = f"合并归档失败：{exc}"
            continue

        if key in (ord("f"), ord("F")):
            if rec.status != "awaiting_human":
                flash_msg = f"{rec.slug} 当前状态为「{rec.status_label}」，不可反馈打回"
                continue
            feedback = _prompt_feedback(stdscr)
            if feedback is None or not feedback.strip():
                flash_msg = "已取消反馈"
                continue
            try:
                flash_msg = pipeline.human_action(rec.repo_root, rec.slug, feedback=feedback.strip())
            except RuntimeError as exc:
                flash_msg = str(exc)
            except Exception as exc:
                flash_msg = f"提交反馈失败：{exc}"
            continue


def _prompt_feedback(stdscr: curses.window) -> str | None:
    """在底栏读取一行反馈；Esc 取消，支持中文输入与退格。"""
    y, width = stdscr.getmaxyx()
    y -= 1
    chars: list[str] = []
    try:
        curses.curs_set(1)
    except curses.error:
        pass
    while True:
        prompt = "反馈（Enter 提交，Esc 取消）："
        _safe_addstr(stdscr, y, 0, " " * max(1, width - 1), width)
        _safe_addstr(stdscr, y, 1, prompt + "".join(chars), width - 2, curses.A_BOLD)
        cursor_x = min(width - 1, 1 + display_width(prompt + "".join(chars)))
        try:
            stdscr.move(y, cursor_x)
        except curses.error:
            pass
        stdscr.refresh()
        try:
            key = stdscr.get_wch()
        except curses.error:
            continue
        if key == "\x1b":
            result = None
            break
        if key in ("\n", "\r", curses.KEY_ENTER):
            result = "".join(chars)
            break
        if key in (curses.KEY_BACKSPACE, "\b", "\x7f"):
            if chars:
                chars.pop()
            continue
        if isinstance(key, str) and key.isprintable():
            chars.append(key)
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    return result


def run_tui(cwd: Path | None = None) -> int:
    """启动全屏 curses 任务看板。"""
    if not os.environ.get("TERM"):
        os.environ["TERM"] = "xterm-256color"
    return curses.wrapper(_tui_loop, cwd)
