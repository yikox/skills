"""用于绘制简洁技术示意图的 SVG helper。"""
from html import escape
from math import isfinite
from pathlib import Path

PALETTE = {
    "input": "#bfe7d0",
    "compute": "#ffd39a",
    "state": "#e8f2fb",
    "gate": "#eadff5",
}
INK = "#263746"
ARROW_COLORS = {"flow": "#c94b48", "state": "#3478b8", "gate": "#7856a6"}


def _number(value, name, minimum=None):
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not isfinite(value):
        raise ValueError(f"{name} 必须是有限数字")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} 不能小于 {minimum}")
    return value


class Diagram:
    def __init__(self, height, title, width=720):
        self.width = _number(width, "width", 1)
        self.height = _number(height, "height", 1)
        self.title = str(title)
        self.elements = []

    def text(self, x, y, text, size=22, anchor="middle", bold=False):
        x = _number(x, "x")
        y = _number(y, "y")
        size = _number(size, "size", 1)
        if anchor not in ("start", "middle", "end"):
            raise ValueError("anchor 仅支持 start、middle、end")
        weight = 700 if bold else 400
        self.elements.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" '
            f'font-weight="{weight}" class="body">{escape(str(text))}</text>'
        )

    def box(self, x, y, w, h, lines, kind="compute"):
        x = _number(x, "x")
        y = _number(y, "y")
        w = _number(w, "w", 0)
        h = _number(h, "h", 0)
        if w <= 0 or h <= 0:
            raise ValueError("w 和 h 必须大于 0")
        if kind not in PALETTE:
            raise ValueError(f"不支持的 box kind: {kind}")
        rows = [str(lines)] if isinstance(lines, str) else [str(line) for line in lines]
        top = y + (h - len(rows) * 30) / 2 + 22
        if rows and (top - 22 < y or top + (len(rows) - 1) * 30 > y + h):
            raise ValueError("文本行数超出框高，请增大框高")
        self.elements.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" '
            f'fill="{PALETTE[kind]}" stroke="{INK}" stroke-width="2"/>'
        )
        for index, row in enumerate(rows):
            self.text(x + w / 2, top + index * 30, row)

    def arrow(self, path, kind="flow"):
        if kind not in ARROW_COLORS:
            raise ValueError(f"不支持的 arrow kind: {kind}")
        self.elements.append(
            f'<path d="{escape(str(path), quote=True)}" fill="none" '
            f'stroke="{ARROW_COLORS[kind]}" stroke-width="2" marker-end="url(#arrow-{kind})"/>'
        )

    def add(self, x, y):
        x = _number(x, "x")
        y = _number(y, "y")
        self.elements.append(
            f'<circle cx="{x}" cy="{y}" r="15" fill="white" '
            f'stroke="{INK}" stroke-width="2"/><text x="{x}" y="{y + 8}" '
            f'text-anchor="middle" font-size="24" font-weight="700" class="body">+</text>'
        )

    def save(self, path):
        markers = "".join(
            f'<marker id="arrow-{kind}" markerWidth="8" markerHeight="8" '
            f'refX="7" refY="4" orient="auto" markerUnits="userSpaceOnUse">'
            f'<path d="M0,0 L8,4 L0,8 z" fill="{color}"/></marker>'
            for kind, color in ARROW_COLORS.items()
        )
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.width}" height="{self.height}" '
            f'viewBox="0 0 {self.width} {self.height}"><defs><style>.body{{font-family:'
            f'"PingFang SC","Noto Sans CJK SC",system-ui,sans-serif;fill:{INK}}}</style>{markers}'
            f'</defs><rect width="100%" height="100%" fill="white"/>'
            f'<text x="{self.width / 2}" y="42" text-anchor="middle" font-size="26" '
            f'font-weight="700" class="body">{escape(self.title)}</text>'
            f'{"".join(self.elements)}</svg>'
        )
        Path(path).write_text(svg, encoding="utf-8")
