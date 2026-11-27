#!/usr/bin/env python3
"""SVG 导出与正文尺寸可读性检查。"""
import argparse
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

SVG_NS = "{http://www.w3.org/2000/svg}"
NUMBER = re.compile(r"\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))(?:px)?\s*")


def length(value):
    match = NUMBER.fullmatch(value or "")
    return float(match.group(1)) if match else None


def style_properties(element):
    props = {}
    for part in element.get("style", "").split(";"):
        if ":" in part:
            key, value = part.split(":", 1)
            props[key.strip()] = value.strip()
    return props


def inspect(path):
    root = ET.parse(path).getroot()
    if root.tag != SVG_NS + "svg":
        raise ValueError("根元素不是 SVG")
    viewbox = root.get("viewBox")
    if viewbox:
        vb = [float(value) for value in re.split(r"[ ,]+", viewbox.strip())]
        if len(vb) != 4 or not all(math.isfinite(v) for v in vb) or vb[2] <= 0 or vb[3] <= 0:
            raise ValueError("viewBox 无效")
        min_x, min_y, width, height = vb
    else:
        width = length(root.get("width"))
        height = length(root.get("height"))
        min_x = min_y = 0
        if not width or not height:
            raise ValueError("无法确定 SVG 宽高或 viewBox")
    physical_width = length(root.get("width")) or width
    physical_height = length(root.get("height")) or height
    if not all(math.isfinite(v) and v > 0 for v in (physical_width, physical_height, width, height)):
        raise ValueError("SVG 宽高必须是有限正数")
    sizes = []
    uncertain = any(
        element.tag == SVG_NS + "style"
        and re.search(r"(?:font-size|font\s*:|transform)", element.text or "", re.I)
        for element in root.iter()
    )
    issues = []

    def visit(element, inherited_size=None, inherited_unknown=False):
        nonlocal uncertain
        props = style_properties(element)
        if "transform" in props or element.get("transform"):
            uncertain = True
        unknown_style = any(key in props for key in ("font-size", "font", "transform"))
        unknown_style = unknown_style and not props.get("font-size")
        # SVG presentation attribute is overridden by inline style.
        font_size = props.get("font-size") or element.get("font-size") or inherited_size
        current_unknown = inherited_unknown or unknown_style
        if current_unknown:
            uncertain = True
        if element.tag in (SVG_NS + "text", SVG_NS + "tspan"):
            size = length(font_size)
            if size is not None and size > 0:
                sizes.append(size)
            else:
                uncertain = True
            x, y = length(element.get("x")), length(element.get("y"))
            if x is not None and y is not None and not (min_x <= x <= min_x + width and min_y <= y <= min_y + height):
                issues.append("text 锚点越出 viewBox；需人工检查字形边界")
        if element.tag == SVG_NS + "rect":
            x, y = length(element.get("x", "0")), length(element.get("y", "0"))
            w, h = length(element.get("width")), length(element.get("height"))
            if None not in (x, y, w, h) and (
                x < min_x or y < min_y or x + w > min_x + width or y + h > min_y + height
            ):
                issues.append("rect 几何范围越出 viewBox")
        for child in element:
            visit(child, font_size, current_unknown)

    visit(root)
    return physical_width, physical_height, width, min(sizes) if sizes else None, uncertain, issues


def render(converter, source, output, output_width):
    if output.resolve() == source.resolve():
        raise ValueError("输出文件不能与输入相同")
    fd, temporary = tempfile.mkstemp(prefix=output.stem + ".", suffix=".png", dir=output.parent)
    os.close(fd)
    try:
        subprocess.run(
            [converter, "-o", temporary, "-w", str(round(output_width)), str(source)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        os.replace(temporary, output)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("inputs", nargs="+")
    parser.add_argument("--body-width", type=float, default=480)
    parser.add_argument("--preview-body", action="store_true")
    args = parser.parse_args()
    if not math.isfinite(args.body_width) or args.body_width <= 0:
        parser.error("--body-width 必须大于 0")
    converter = shutil.which("rsvg-convert")
    if not converter:
        print("错误：找不到 rsvg-convert；已保留 SVG。", file=sys.stderr)
        return 2
    failed = False
    for name in args.inputs:
        source = Path(name)
        try:
            px_width, px_height, user_width, min_size, uncertain, issues = inspect(source)
            print(f"{source}: SVG {px_width:g}×{px_height:g}px；viewBox 宽度 {user_width:g} 用户单位")
            if min_size is None:
                print("  最小正文字号：无法确定；样式信息不足")
            else:
                estimate = min_size * args.body_width / user_width
                print(f"  最小正文字号：{min_size:g} 用户单位；正文宽 {args.body_width:g}px 时约 {estimate:.1f}px")
                if estimate < 14:
                    failed = True
                    print("  错误：字号低于14px，请拆分示意图或增加正文显示宽度")
            if uncertain:
                print("  样式可读性：CSS/transform 有无法准确解析的部分，请人工检查")
            for issue in issues:
                print(f"  错误：{issue}")
                failed = True
            print("  几何检查不覆盖所有字形与 path；请人工检查整体布局")
            outputs = [(source.with_suffix(".png"), px_width * 2)]
            if args.preview_body:
                outputs.append((source.with_name(source.stem + ".body.png"), args.body_width))
            for output, output_width in outputs:
                render(converter, source, output, output_width)
                note = "（正文宽预览，不等于实际笔记渲染）" if output.name.endswith(".body.png") else ""
                print(f"  PNG：{output}{note}")
        except Exception as error:
            failed = True
            print(f"{source}: 错误：{error}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
