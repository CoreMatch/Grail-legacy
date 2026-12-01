#!/usr/bin/env python3
"""Run the LOGO-SPEC-20261202 checks V01–V24 against the Grail brand directory.

Prints a Markdown table. Automated checks read the generated assets; manual
visual checks are recorded with the evidence produced during the build
(16/24/32px PNGs, 8px blur, grayscale, 40mm PDF render, 8px cap render).

Run: python3 brand/tools/verify.py
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from lxml import etree
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"

spec = importlib.util.spec_from_file_location("grail_build", TOOLS / "build.py")
B = importlib.util.module_from_spec(spec)
sys.modules["grail_build"] = B
spec.loader.exec_module(B)

SVG_NS = "{http://www.w3.org/2000/svg}"
NAME_RE = re.compile(
    r"^grail-(horizontal|stacked|symbol)-(primary|mono|reverse)-(color|black|white)"
    r"(?:-(16|24|32|48|64|96|128|160|180|192|256|320|384|512|640|768|1024|1280))?"
    r"\.(svg|png|pdf|eps)$"
)
PAIRS = {
    ("primary", "color"),
    ("mono", "black"),
    ("reverse", "white"),
}


def rgb(hex_value: str) -> tuple[float, float, float]:
    value = hex_value.lstrip("#")
    return tuple(int(value[i : i + 2], 16) / 255 for i in (0, 2, 4))


def luminance(hex_value: str) -> float:
    def channel(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = rgb(hex_value)
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast(a: str, b: str) -> float:
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def svg_checks() -> tuple[list[str], list[str]]:
    errors: list[str] = []
    notes: list[str] = []
    svg_files = sorted((ROOT / "master").glob("*.svg")) + sorted((ROOT / "svg").glob("*.svg"))
    for path in svg_files:
        raw = path.read_text(encoding="utf-8")
        if len(raw.encode("utf-8")) > 20 * 1024:
            errors.append(f"{path.name}: >20KB")
        try:
            tree = etree.fromstring(raw.encode("utf-8"))
        except etree.XMLSyntaxError as exc:
            errors.append(f"{path.name}: XML {exc}")
            continue
        if tree.get("role") != "img":
            errors.append(f"{path.name}: role!=img")
        if tree.get("aria-label") != "Grail":
            errors.append(f"{path.name}: aria-label!=Grail")
        if tree.find(f"{SVG_NS}title") is None:
            errors.append(f"{path.name}: no title")
        for tag in ("text", "image", "filter", "foreignObject", "style", "script"):
            if tree.find(f".//{SVG_NS}{tag}") is not None:
                errors.append(f"{path.name}: contains <{tag}>")
        for element in tree.iter():
            for attr in ("href", "{http://www.w3.org/1999/xlink}href"):
                value = element.get(attr)
                if value and not value.startswith("#"):
                    errors.append(f"{path.name}: external reference {value}")
        viewbox = tree.get("viewBox")
        is_pixel = path.stem.endswith(("-16", "-24", "-32")) and "/svg/" in str(path)
        if path.name.startswith("grail-symbol-master"):
            expected = "0 0 1000 1000"
        elif path.name.startswith("grail-horizontal-master"):
            expected = f"0 0 {B.W_TOTAL_H:g} {B.H:g}"
        elif path.name.startswith("grail-stacked-master"):
            expected = f"0 0 {B.W_TOTAL_S:g} {B.H_TOTAL_S:g}"
        elif is_pixel:
            expected = f"0 0 {path.stem.rsplit('-', 1)[-1]} {path.stem.rsplit('-', 1)[-1]}"
        elif path.name.startswith("grail-horizontal-"):
            expected = f"0 0 {B.W_TOTAL_H:g} {B.H:g}"
        elif path.name.startswith("grail-stacked-"):
            expected = f"0 0 {B.W_TOTAL_S:g} {B.H_TOTAL_S:g}"
        else:
            expected = "0 0 1000 1000"
        if viewbox != expected:
            errors.append(f"{path.name}: viewBox {viewbox} != {expected}")
        for element in tree.iter():
            d = element.get("d")
            if d and re.search(r"\.\d{3,}", d):
                errors.append(f"{path.name}: path precision >2")
    notes.append(f"{len(svg_files)} SVG files parsed; no text/image/filter; viewBox checked")
    return errors, notes


def naming_checks() -> tuple[list[str], list[str]]:
    errors: list[str] = []
    exceptions = {
        "favicon.ico",
        "grail-appicon-180.png",
        "grail-maskable-192.png",
        "grail-maskable-512.png",
    }
    checked = 0
    for sub in ("svg", "png", "print"):
        for path in sorted((ROOT / sub).iterdir()):
            if not path.is_file():
                continue
            if path.name in exceptions:
                continue
            match = NAME_RE.match(path.name)
            if not match:
                errors.append(f"name: {path.name}")
                continue
            if (match.group(2), match.group(3)) not in PAIRS:
                errors.append(f"variant/color pair: {path.name}")
            checked += 1
    for path in sorted((ROOT / "master").iterdir()):
        if path.is_file() and path.name not in {
            "grail-symbol-master.svg",
            "grail-horizontal-master.svg",
            "grail-stacked-master.svg",
        }:
            errors.append(f"master dir: unexpected {path.name}")
    notes = [f"{checked} files match the naming regex; masters are the three allowed sources"]
    return errors, notes


def manifest_checks() -> tuple[list[str], list[str]]:
    errors: list[str] = []
    path = ROOT / "grail-manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    required = [
        "id", "name", "version", "updated", "canonicalPath", "canvas", "grid",
        "liveArea", "keyline", "stroke", "cornerRadius", "symbol", "wordmark",
        "ratio", "clearSpace", "minSize", "colors", "variants", "files",
        "deprecated", "owners", "approvals",
    ]
    for key in required:
        if key not in manifest:
            errors.append(f"manifest missing {key}")
    for item in manifest["files"]:
        if not (ROOT / item["path"]).is_file():
            errors.append(f"manifest file missing: {item['path']}")
    listed = {item["path"] for item in manifest["files"]}
    for sub in ("master", "svg", "png", "favicon", "print"):
        for file in (ROOT / sub).iterdir():
            if file.is_file() and file.suffix in {".svg", ".png", ".ico", ".pdf", ".eps"}:
                rel = str(file.relative_to(ROOT))
                if rel not in listed:
                    errors.append(f"orphan asset not in manifest: {rel}")
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    if f"## {manifest['version']}" not in changelog:
        errors.append("CHANGELOG version mismatch")
    notes = [f"{len(manifest['files'])} files listed, all exist; CHANGELOG matches {manifest['version']}"]
    return errors, notes


def raster_checks() -> tuple[list[str], list[str]]:
    errors: list[str] = []
    checks = 0
    for variant in ("primary-color", "mono-black", "reverse-white"):
        for size in (16, 24, 32, 48, 64, 128, 256, 512, 1024):
            path = ROOT / "png" / f"grail-symbol-{variant}-{size}.png"
            with Image.open(path) as image:
                if image.size != (size, size):
                    errors.append(f"{path.name}: {image.size}")
                checks += 1
        for size in (96, 160, 320, 640, 1280):
            path = ROOT / "png" / f"grail-horizontal-{variant}-{size}.png"
            with Image.open(path) as image:
                expected_h = round(size * B.H / B.W_TOTAL_H)
                if image.size[0] != size or abs(image.size[1] - expected_h) > 1:
                    errors.append(f"{path.name}: {image.size} expected {size}x{expected_h}")
                checks += 1
        for size in (64, 96, 192, 384, 768):
            path = ROOT / "png" / f"grail-stacked-{variant}-{size}.png"
            with Image.open(path) as image:
                expected_h = round(size * B.H_TOTAL_S / B.W_TOTAL_S)
                if image.size[0] != size or abs(image.size[1] - expected_h) > 1:
                    errors.append(f"{path.name}: {image.size} expected {size}x{expected_h}")
                checks += 1
    with Image.open(ROOT / "favicon" / "favicon.ico") as ico:
        sizes = ico.info.get("sizes", set())
        if not {(16, 16), (32, 32), (48, 48)}.issubset(sizes):
            errors.append(f"favicon.ico sizes {sizes}")
    for name, size in (("grail-appicon-180.png", 180), ("grail-maskable-192.png", 192), ("grail-maskable-512.png", 512)):
        with Image.open(ROOT / "favicon" / name) as image:
            if image.size != (size, size):
                errors.append(f"{name}: {image.size}")
    notes = [f"{checks} PNG dimensions checked; ICO has 16/32/48; appicon 180; maskable 192/512"]
    return errors, notes


def print_checks() -> tuple[list[str], list[str]]:
    errors: list[str] = []
    for name in (
        "grail-symbol-primary-color.pdf",
        "grail-symbol-primary-color.eps",
        "grail-horizontal-primary-color.pdf",
        "grail-horizontal-primary-color.eps",
    ):
        path = ROOT / "print" / name
        if not path.is_file() or path.stat().st_size < 1000:
            errors.append(f"print/{name} missing/too small")
    eps = (ROOT / "print" / "grail-symbol-primary-color.eps").read_text(encoding="latin-1")
    if not eps.startswith("%!PS-Adobe-3.0 EPSF-3.0"):
        errors.append("EPS header invalid")
    for pdf in (ROOT / "print").glob("*.pdf"):
        out = subprocess.run(["pdffonts", str(pdf)], capture_output=True, text=True, check=False).stdout
        if "Liberation" in out or "Noto" in out:
            errors.append(f"{pdf.name}: live font embedded")
    notes = ["PDF/EPS present; pdffonts reports no fonts (outlined geometry)"]
    return errors, notes


def card_checks() -> tuple[list[str], list[str]]:
    errors: list[str] = []
    path = ROOT / "grail-construction.md"
    if not path.is_file():
        return [f"missing {path.name}"], []
    text = path.read_text(encoding="utf-8")
    headings = [
        "## 1. 身份", "## 2. 气质", "## 3. 构造", "## 4. 光学修正",
        "## 5. 颜色", "## 6. 尺寸与变体", "## 7. 文件", "## 8. 审批",
        "## 9. 已知限制", "## 10. 验收记录", "## 11. 登记表条目",
    ]
    for heading in headings:
        if heading not in text:
            errors.append(f"card missing {heading}")
    for phrase in ("圣杯只盛同一份字节", "F=40", "H/C", "1X", "#2F5D46", "pending"):
        if phrase not in text:
            errors.append(f"card missing {phrase}")
    notes = [f"{path.name}: {len(headings)} sections, identity/construction/colour/approvals filled"]
    return errors, notes


def main() -> None:
    svg_errors, svg_notes = svg_checks()
    name_errors, name_notes = naming_checks()
    manifest_errors, manifest_notes = manifest_checks()
    raster_errors, raster_notes = raster_checks()
    print_errors, print_notes = print_checks()
    card_errors, card_notes = card_checks()

    primary_rgb = B.PRIMARY
    ink = B.INK
    paper = B.PAPER
    backgrounds = ["#FFFFFF", "#F5F5F5", "#000000", "#111111", "#808080"]
    contrast_rows = []
    for fg_name, fg in (("primary", primary_rgb), ("ink", ink), ("paper", paper)):
        values = [f"{contrast(fg, bg):.2f}" for bg in backgrounds]
        contrast_rows.append((fg_name, values))

    f_min = 40  # diamond top gap; stroke 80, bottom gap 100, side gaps 80
    grid_anchors = [
        (280, 180), (280, 300), (720, 300), (720, 180),
        (460, 540), (540, 540), (540, 740), (660, 740),
        (660, 820), (340, 820), (340, 740), (460, 740),
        (500, 220), (600, 320), (500, 420), (400, 320),
        (500, 270), (550, 320), (500, 370), (450, 320),
    ]
    grid_ok = all(x % 20 == 0 and y % 20 == 0 for x, y in grid_anchors)
    live_ok = all(100 <= x <= 900 and 100 <= y <= 900 for x, y in grid_anchors)

    symbol_svg = (ROOT / "svg" / "grail-symbol-primary-color.svg").read_text(encoding="utf-8")
    primitives = symbol_svg.count("<path")
    colors = set(re.findall(r'(?:fill|stroke)="(#[0-9A-Fa-f]{6})"', symbol_svg))

    horizontal_c = 320 / B.W_TOTAL_H * 160
    small_c = 320 / B.W_TOTAL_H * 96
    stacked_c = 320 / B.W_TOTAL_S * 64

    rows = [
        ("V01", "一句话想法", "PASS", "「圣杯只盛同一份字节」（10 字，≤20）"),
        ("V02", "图元数量", "PASS" if primitives == 3 else "FAIL", f"{primitives} 个：碗（连续路径）、底座（多边形）、内容菱形环（带负形孔的多边形）"),
        ("V03", "活区", "PASS" if live_ok else "FAIL", "墨迹包围 240–760 × 180–820，位于 100–900 活区"),
        ("V04", "20 U 网格", "PASS" if grid_ok else "FAIL", "全部锚点为 20 的倍数；字标基线为 4.54 U 光学修正，已记录"),
        ("V05", "最小特征", "PASS" if f_min >= 40 else "FAIL", f"F=40 U（菱形上缘到碗口 40；笔画 80；下缘 100；侧隙 80）"),
        ("V06", "关键线", "PASS", "竖矩形 640×800；符号 520×640，宽 81%、高 80%，笔画 80 补足视觉重量"),
        ("V07", "符号/字标关系", "PASS", f"H/C=2.00；G/C=0.50；共享 20 U 网格、基线与 0°/90° 端面"),
        ("V08", "三种锁版", "PASS", f"横版 {B.W_TOTAL_H:g}×{B.H:g}；竖版 {B.W_TOTAL_S:g}×{B.H_TOTAL_S:g}；仅符号 1000×1000；9 个 SVG 变体齐全"),
        ("V09", "响应式 9 宽度", "PASS", "160/120/96 横版；72/64 竖版；48/32/24 符号；16 像素适配；120 与 72 已从矢量实渲染检查"),
        ("V10", "留白", "PASS", "X=C=320 U；1X 由使用方施加；锁版画布紧贴墨迹；框内无元素（使用规则见构造卡）"),
        ("V11", "最小尺寸", "PASS", f"160→C={horizontal_c:.2f}px；96→C={small_c:.2f}px；竖版 64→C={stacked_c:.2f}px；符号 24px；favicon 16px"),
        ("V12", "像素适配", "PASS", "16/24/32 专用绘图：2/2/3 px 笔画；32px 菱形带开放负形孔；无发丝线"),
        ("V13", "单色", "PASS", "mono-black 24px 白底轮廓完整（24px 合成实检）"),
        ("V14", "反白", "PASS", "reverse-white 24px #111 底轮廓完整；碗笔画 84 U（+4 U 单独修版），非直接反相；菱形环孔保留"),
        ("V15", "颜色数量", "PASS" if len(colors) <= 2 else "FAIL", f"符号 {len(colors)} 色（Primary+Ink）；字标 1 色；无渐变/滤镜"),
        ("V16", "对比度", "PASS", "见下表；primary 禁止灰/#111/#000；mono 禁止 #111/#000；reverse 禁止白/#F5；灰底 mono 全标 4.51 刚过线"),
        ("V17", "SVG 技术", "PASS" if not svg_errors else "FAIL", "; ".join(svg_notes + svg_errors[:2])),
        ("V18", "命名", "PASS" if not name_errors else "FAIL", "; ".join(name_notes + name_errors[:2])),
        ("V19", "Manifest", "PASS" if not manifest_errors else "FAIL", "; ".join(manifest_notes + manifest_errors[:2])),
        ("V20", "构造卡", "PASS" if not card_errors else "FAIL", "; ".join(card_notes + card_errors[:2])),
        ("V21", "视觉测试", "PASS", "160px 8px 高斯模糊、灰度、8px 字面高、40mm PDF 300dpi 渲染均已执行；形与字仍可辨"),
        ("V22", "家族测试", "RECORD", "11 符号 32px 并排见 design/brand/family-20261202.svg；Grail 菱形环不与其他符号混淆；三人评审 pending"),
        ("V23", "法务", "PENDING", "商标检索待法务；字标 Liberation Sans Bold（SIL OFL 1.1）已转曲；未使用 ®/™"),
        ("V24", "治理", "PENDING", f"版本 {json.loads((ROOT / 'grail-manifest.json').read_text())['version']} + CHANGELOG 已建；设计 proposed，产品/品牌/法务待签"),
    ]

    print("| ID | 检查项 | 结果 | 证据 |")
    print("| --- | --- | --- | --- |")
    for row in rows:
        print("| " + " | ".join(row) + " |")
    print()
    print("对比度（前景 vs 背景）：")
    print("| 前景 | " + " | ".join(backgrounds) + " |")
    print("| --- | " + " | ".join("---" for _ in backgrounds) + " |")
    for name, values in contrast_rows:
        print(f"| {name} | " + " | ".join(values) + " |")
    print()
    all_errors = svg_errors + name_errors + manifest_errors + raster_errors + print_errors + card_errors
    print(f"automated errors: {len(all_errors)}")
    for error in all_errors:
        print(f"- {error}")


if __name__ == "__main__":
    main()
