#!/usr/bin/env python3
"""Generate the Grail brand asset set from one geometric source.

Source of truth: the constants and geometry in this file. Every SVG/PNG/PDF/EPS
under brand/ is generated; do not hand-edit generated files.

Run: python3 brand/tools/build.py
Requires: ImageMagick (RSVG delegate), pycairo, fontTools, ps2pdf is not needed.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import subprocess
from pathlib import Path

import cairo
from fontTools.misc.transform import Transform
from fontTools.pens.boundsPen import BoundsPen
from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parents[1]

# ---------------------------------------------------------------------------
# Brand constants
# ---------------------------------------------------------------------------

PRIMARY = "#2F5D46"
INK = "#14181D"
PAPER = "#F4F6F5"

RGB = {
    PRIMARY: (0x2F / 255, 0x5D / 255, 0x46 / 255),
    INK: (0x14 / 255, 0x18 / 255, 0x1D / 255),
    PAPER: (0xF4 / 255, 0xF6 / 255, 0xF5 / 255),
}

CANVAS = 1000
GRID = 20
LIVE = 800
STROKE = 80
STROKE_REVERSE = 84          # reverse-white optical correction (+4 U)
CORNER = 0
H = 640                      # symbol visual height
W_SYM = 520                  # symbol visual width
C = 320                      # wordmark cap height
GAP = 160                    # G = 0.5C
GAP_STACKED = 128            # Gs = 0.4C
CLEAR = C                    # X = C

FONT_PATH = Path("/usr/share/fonts/liberation-sans-fonts/LiberationSans-Bold.ttf")
FONT_LICENSE = "SIL Open Font License 1.1"
TRACKING = 0.015             # +1.5% of em, within -1%..+3%

# Symbol geometry (U, 1000x1000 canvas, y down)
BOWL = "M280,180 L280,300 A220,220 0 0 0 720,300 L720,180"
PEDESTAL = (
    "M460,540 L540,540 L540,740 L660,740 L660,820 "
    "L340,820 L340,740 L460,740 Z"
)
# Hollow diamond: outer 200 U, inner counter 100 U. The counter stays open at
# 32 px so the mark still reads as "one object inside the cup".
DIAMOND = "M500,220 L600,320 L500,420 L400,320 Z M500,270 L550,320 L500,370 L450,320 Z"

# Pixel-fit variants (dedicated drawings, not scaled masters)
PIXELS = {
    16: {
        "bowl": "M3,2 L3,6 A5,5 0 0 0 13,6 L13,2",
        "stroke": 2,
        "pedestal": "M7,12 L9,12 L9,13 L12,13 L12,15 L4,15 L4,13 L7,13 Z",
        "content": "M7,5 L9,5 L9,7 L7,7 Z",
    },
    24: {
        "bowl": "M5,5 L5,10 A7,7 0 0 0 19,10 L19,5",
        "stroke": 2,
        "pedestal": (
            "M11,18 L13,18 L13,21 L18,21 L18,23 L6,23 L6,21 L11,21 Z"
        ),
        "content": "M12,7 L16,11 L12,15 L8,11 Z",
    },
    32: {
        "bowl": "M6.5,5 L6.5,11 A9.5,9.5 0 0 0 25.5,11 L25.5,5",
        "stroke": 3,
        "pedestal": (
            "M14,22 L17,22 L17,25 L23,25 L23,28 L9,28 L9,25 L14,25 Z"
        ),
        "content": "M16,7 L21,12 L16,17 L11,12 Z M16,10 L18,12 L16,14 L14,12 Z",
    },
}

VARIANTS = ("primary-color", "mono-black", "reverse-white")


def variant_colors(variant: str) -> tuple[str, str, str]:
    """Return (structure, content, wordmark) colors."""
    if variant == "primary-color":
        return PRIMARY, INK, INK
    if variant == "mono-black":
        return INK, INK, INK
    if variant == "reverse-white":
        return PAPER, PAPER, PAPER
    raise ValueError(variant)


# ---------------------------------------------------------------------------
# Wordmark from a licensed font, outlined
# ---------------------------------------------------------------------------

def round_numbers(d: str, nd: int = 2) -> str:
    return re.sub(r"-?\d+\.\d+", lambda m: f"{float(m.group(0)):.{nd}f}".rstrip("0").rstrip("."), d)


def load_wordmark() -> dict:
    font = TTFont(FONT_PATH)
    upm = font["head"].unitsPerEm
    cap = font["OS/2"].sCapHeight
    scale = C / cap
    tracking = upm * scale * TRACKING
    glyphs = font.getGlyphSet()
    cmap = font.getBestCmap()

    letters = []
    cursor = 0.0
    ymin_min = 0.0
    for ch in "GRAIL":
        name = cmap[ord(ch)]
        glyph = glyphs[name]
        bounds_pen = BoundsPen(glyphs)
        glyph.draw(bounds_pen)
        xmin, ymin, xmax, ymax = bounds_pen.bounds
        ymin_min = min(ymin_min, ymin)
        pen = SVGPathPen(glyphs)
        glyph.draw(TransformPen(pen, Transform(scale, 0, 0, -scale, 0, C)))
        letters.append(
            {
                "char": ch,
                "d": round_numbers(pen.getCommands()),
                "cursor": cursor,
                "x0": cursor + xmin * scale,
                "x1": cursor + xmax * scale,
            }
        )
        cursor += glyph.width * scale + tracking

    shift = -letters[0]["x0"]
    for item in letters:
        item["cursor"] += shift
    width = letters[-1]["x1"] + shift
    bottom_overshoot = max(0.0, -ymin_min * scale)
    return {
        "letters": letters,
        "width": width,
        "bottomOvershoot": bottom_overshoot,
        "font": FONT_PATH.name,
        "license": FONT_LICENSE,
        "tracking": TRACKING,
    }


WM = load_wordmark()
W_WORD = WM["width"]
W_TOTAL_H = math.ceil((W_SYM + GAP + W_WORD) / GRID) * GRID
MARGIN_H = (W_TOTAL_H - (W_SYM + GAP + W_WORD)) / 2
BASELINE_H = H - WM["bottomOvershoot"]
W_TOTAL_S = math.ceil(max(W_SYM, W_WORD) / GRID) * GRID
H_TOTAL_S = math.ceil((H + GAP_STACKED + C) / GRID) * GRID
MARGIN_S = (W_TOTAL_S - max(W_SYM, W_WORD)) / 2
MARGIN_SV = (H_TOTAL_S - (H + GAP_STACKED + C)) / 2


# ---------------------------------------------------------------------------
# SVG
# ---------------------------------------------------------------------------

def svg_doc(w: float, h: float, body: str, label: str) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:g} {h:g}" '
        f'role="img" aria-label="Grail"><title>Grail — {label}</title>{body}</svg>\n'
    )


def symbol_body(variant: str, scale: float = 1.0, tx: float = 0.0, ty: float = 0.0) -> str:
    structure, content, _ = variant_colors(variant)
    stroke = STROKE_REVERSE if variant == "reverse-white" else STROKE
    return (
        f'<g transform="translate({tx:g},{ty:g}) scale({scale:g})">'
        f'<path d="{BOWL}" fill="none" stroke="{structure}" stroke-width="{stroke}" '
        f'stroke-linecap="butt" stroke-linejoin="miter"/>'
        f'<path d="{PEDESTAL}" fill="{structure}"/>'
        f'<path d="{DIAMOND}" fill="{content}" fill-rule="evenodd"/>'
        f"</g>"
    )


def wordmark_body(variant: str, scale: float = 1.0, tx: float = 0.0, ty: float = 0.0) -> str:
    _, _, color = variant_colors(variant)
    parts = "".join(
        f'<g transform="translate({item["cursor"]:.2f},0)"><path d="{item["d"]}"/></g>'
        for item in WM["letters"]
    )
    return f'<g transform="translate({tx:g},{ty:g}) scale({scale:g})" fill="{color}">{parts}</g>'


def make_symbol_svg(variant: str, pixel: int | None = None) -> str:
    if pixel:
        geometry = PIXELS[pixel]
        structure, content, _ = variant_colors(variant)
        stroke = geometry["stroke"]
        body = (
            f'<path d="{geometry["bowl"]}" fill="none" stroke="{structure}" '
            f'stroke-width="{stroke}" stroke-linecap="butt" stroke-linejoin="miter"/>'
            f'<path d="{geometry["pedestal"]}" fill="{structure}"/>'
            f'<path d="{geometry["content"]}" fill="{content}" fill-rule="evenodd"/>'
        )
        return svg_doc(pixel, pixel, body, f"symbol {pixel}px")
    return svg_doc(CANVAS, CANVAS, symbol_body(variant), "symbol")


def make_horizontal_svg(variant: str) -> str:
    body = (
        symbol_body(variant, tx=MARGIN_H - 240, ty=-180)
        + wordmark_body(variant, tx=MARGIN_H + W_SYM + GAP, ty=BASELINE_H - C)
    )
    return svg_doc(W_TOTAL_H, H, body, "horizontal")


def make_stacked_svg(variant: str) -> str:
    sx = MARGIN_S + (max(W_SYM, W_WORD) - W_SYM) / 2
    body = (
        symbol_body(variant, tx=sx - 240, ty=MARGIN_SV - 180)
        + wordmark_body(variant, tx=MARGIN_S, ty=MARGIN_SV + H + GAP_STACKED)
    )
    return svg_doc(W_TOTAL_S, H_TOTAL_S, body, "stacked")


def make_tight_symbol_svg(variant: str) -> str:
    """Symbol without the 1000 canvas margin, for icon plates (4 U safety)."""
    return svg_doc(
        528,
        648,
        symbol_body(variant, tx=-236, ty=-176),
        "symbol tight",
    )


# ---------------------------------------------------------------------------
# Raster export
# ---------------------------------------------------------------------------

def magick(*args: str) -> None:
    subprocess.run(["magick", *args], check=True)


def render(svg_path: Path, out_path: Path, width: int, height: int | None = None) -> None:
    geometry = f"{width}x{height}" if height else f"{width}x"
    magick(
        "-background", "none",
        "-density", "384",
        str(svg_path),
        "-resize", geometry,
        "-strip",
        str(out_path),
    )


def build_svgs(tmp: Path) -> None:
    (ROOT / "master" / "grail-symbol-master.svg").write_text(
        make_symbol_svg("primary-color"), encoding="utf-8"
    )
    (ROOT / "master" / "grail-horizontal-master.svg").write_text(
        make_horizontal_svg("primary-color"), encoding="utf-8"
    )
    (ROOT / "master" / "grail-stacked-master.svg").write_text(
        make_stacked_svg("primary-color"), encoding="utf-8"
    )

    for variant in VARIANTS:
        (ROOT / "svg" / f"grail-symbol-{variant}.svg").write_text(
            make_symbol_svg(variant), encoding="utf-8"
        )
        (ROOT / "svg" / f"grail-horizontal-{variant}.svg").write_text(
            make_horizontal_svg(variant), encoding="utf-8"
        )
        (ROOT / "svg" / f"grail-stacked-{variant}.svg").write_text(
            make_stacked_svg(variant), encoding="utf-8"
        )

    for size in PIXELS:
        for variant in VARIANTS:
            (ROOT / "svg" / f"grail-symbol-{variant}-{size}.svg").write_text(
                make_symbol_svg(variant, pixel=size), encoding="utf-8"
            )

    for variant in VARIANTS:
        (tmp / f"grail-symbol-tight-{variant}.svg").write_text(
            make_tight_symbol_svg(variant), encoding="utf-8"
        )


def build_pngs() -> None:
    symbol_sizes = [16, 24, 32, 48, 64, 128, 256, 512, 1024]
    horizontal_sizes = [96, 160, 320, 640, 1280]
    stacked_sizes = [64, 96, 192, 384, 768]

    for variant in VARIANTS:
        for size in symbol_sizes:
            if size in PIXELS:
                src = ROOT / "svg" / f"grail-symbol-{variant}-{size}.svg"
            else:
                src = ROOT / "svg" / f"grail-symbol-{variant}.svg"
            render(src, ROOT / "png" / f"grail-symbol-{variant}-{size}.png", size, size)
        for size in horizontal_sizes:
            render(
                ROOT / "svg" / f"grail-horizontal-{variant}.svg",
                ROOT / "png" / f"grail-horizontal-{variant}-{size}.png",
                size,
            )
        for size in stacked_sizes:
            render(
                ROOT / "svg" / f"grail-stacked-{variant}.svg",
                ROOT / "png" / f"grail-stacked-{variant}-{size}.png",
                size,
            )


def build_favicons(tmp: Path) -> None:
    tmp.mkdir(parents=True, exist_ok=True)
    # ICO: Paper plate + primary symbol (2 symbol colours + approved plate).
    plates = []
    for size in (16, 32):
        src = ROOT / "svg" / f"grail-symbol-primary-color-{size}.svg"
        symbol = tmp / f"fav-{size}.png"
        render(src, symbol, size, size)
        plate = tmp / f"fav-{size}-plate.png"
        magick("-size", f"{size}x{size}", f"xc:{PAPER}", str(symbol), "-gravity", "center", "-composite", str(plate))
        plates.append(plate)
    tight = tmp / "grail-symbol-tight-primary-color.svg"
    symbol48 = tmp / "fav-48.png"
    render(tight, symbol48, 33)
    plate48 = tmp / "fav-48-plate.png"
    magick("-size", "48x48", f"xc:{PAPER}", str(symbol48), "-gravity", "center", "-composite", str(plate48))
    plates.append(plate48)
    magick(str(plates[0]), str(plates[1]), str(plates[2]), str(ROOT / "favicon" / "favicon.ico"))

    # apple-touch: opaque Paper, primary symbol at 72% height.
    app = tmp / "appicon-symbol.png"
    render(tight, app, 107)
    magick("-size", "180x180", f"xc:{PAPER}", str(app), "-gravity", "center", "-composite", str(ROOT / "favicon" / "grail-appicon-180.png"))

    # maskable: opaque Primary, reverse symbol inside the central 80% circle.
    for size in (192, 512):
        content = 0.8 * size / math.hypot(W_SYM, H)
        cw = round(528 * content)
        sym = tmp / f"mask-{size}-symbol.png"
        render(tmp / "grail-symbol-tight-reverse-white.svg", sym, cw)
        magick(
            "-size", f"{size}x{size}", f"xc:{PRIMARY}",
            str(sym), "-gravity", "center", "-composite",
            str(ROOT / "favicon" / f"grail-maskable-{size}.png"),
        )


# ---------------------------------------------------------------------------
# Vector print (PDF / EPS) via pycairo
# ---------------------------------------------------------------------------

def parse_path(d: str) -> list[tuple]:
    tokens = re.findall(r"[MmLlHhVvQqCcZz]|-?\d*\.?\d+(?:[eE][-+]?\d+)?", d)
    out: list[tuple] = []
    i = 0
    cur = (0.0, 0.0)
    start = (0.0, 0.0)
    cmd = None
    while i < len(tokens):
        token = tokens[i]
        if token.isalpha():
            cmd = token
            i += 1
            if cmd in "Zz":
                out.append(("Z",))
                cur = start
                continue
        if cmd is None:
            raise ValueError(d)

        def take() -> float:
            nonlocal i
            value = float(tokens[i])
            i += 1
            return value

        if cmd in "Mm":
            x, y = take(), take()
            if cmd == "m":
                x, y = x + cur[0], y + cur[1]
            cur, start = (x, y), (x, y)
            out.append(("M", x, y))
            cmd = "l" if cmd == "m" else "L"
        elif cmd in "Ll":
            x, y = take(), take()
            if cmd == "l":
                x, y = x + cur[0], y + cur[1]
            cur = (x, y)
            out.append(("L", x, y))
        elif cmd in "Hh":
            x = take()
            if cmd == "h":
                x += cur[0]
            cur = (x, cur[1])
            out.append(("L", x, cur[1]))
        elif cmd in "Vv":
            y = take()
            if cmd == "v":
                y += cur[1]
            cur = (cur[0], y)
            out.append(("L", cur[0], y))
        elif cmd in "Qq":
            qx, qy, x, y = take(), take(), take(), take()
            if cmd == "q":
                qx, qy = qx + cur[0], qy + cur[1]
                x, y = x + cur[0], y + cur[1]
            out.append(("Q", qx, qy, x, y))
            cur = (x, y)
        elif cmd in "Cc":
            x1, y1, x2, y2, x, y = take(), take(), take(), take(), take(), take()
            if cmd == "c":
                x1, y1 = x1 + cur[0], y1 + cur[1]
                x2, y2 = x2 + cur[0], y2 + cur[1]
                x, y = x + cur[0], y + cur[1]
            out.append(("C", x1, y1, x2, y2, x, y))
            cur = (x, y)
        else:
            raise ValueError(f"unsupported path command {cmd}")
    return out


def draw_parsed(ctx: cairo.Context, commands: list[tuple]) -> None:
    for cmd in commands:
        if cmd[0] == "M":
            ctx.move_to(cmd[1], cmd[2])
        elif cmd[0] == "L":
            ctx.line_to(cmd[1], cmd[2])
        elif cmd[0] == "Q":
            qx, qy, x, y = cmd[1:]
            x0, y0 = ctx.get_current_point()
            ctx.curve_to(
                x0 + 2 / 3 * (qx - x0), y0 + 2 / 3 * (qy - y0),
                x + 2 / 3 * (qx - x), y + 2 / 3 * (qy - y),
                x, y,
            )
        elif cmd[0] == "C":
            ctx.curve_to(*cmd[1:])
        elif cmd[0] == "Z":
            ctx.close_path()


def cairo_symbol(ctx: cairo.Context, variant: str, tx: float = 0.0, ty: float = 0.0) -> None:
    structure, content, _ = variant_colors(variant)
    stroke = STROKE_REVERSE if variant == "reverse-white" else STROKE
    ctx.save()
    ctx.translate(tx, ty)
    ctx.set_line_width(stroke)
    ctx.set_line_cap(cairo.LINE_CAP_BUTT)
    ctx.set_line_join(cairo.LINE_JOIN_MITER)
    ctx.set_source_rgb(*RGB[structure])
    ctx.move_to(280, 180)
    ctx.line_to(280, 300)
    ctx.arc_negative(500, 300, 220, math.pi, 0)
    ctx.line_to(720, 180)
    ctx.stroke()
    draw_parsed(ctx, parse_path(PEDESTAL))
    ctx.fill()
    ctx.set_source_rgb(*RGB[content])
    ctx.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
    draw_parsed(ctx, parse_path(DIAMOND))
    ctx.fill()
    ctx.restore()


def cairo_wordmark(ctx: cairo.Context, variant: str, tx: float = 0.0, ty: float = 0.0) -> None:
    _, _, color = variant_colors(variant)
    ctx.save()
    ctx.translate(tx, ty)
    ctx.set_source_rgb(*RGB[color])
    for item in WM["letters"]:
        ctx.save()
        ctx.translate(item["cursor"], 0)
        draw_parsed(ctx, parse_path(item["d"]))
        ctx.restore()
    ctx.fill()
    ctx.restore()


def write_vector(path: Path, width_pt: float, height_pt: float, draw, eps: bool = False) -> None:
    if eps:
        surface = cairo.PSSurface(str(path), width_pt, height_pt)
        surface.set_eps(True)
    else:
        surface = cairo.PDFSurface(str(path), width_pt, height_pt)
    ctx = cairo.Context(surface)
    draw(ctx)
    ctx.show_page()
    surface.finish()


def build_print() -> None:
    mm = 72 / 25.4

    def symbol_draw(ctx):
        ctx.set_matrix(cairo.Matrix(60 * mm / CANVAS, 0, 0, 60 * mm / CANVAS, 0, 0))
        cairo_symbol(ctx, "primary-color")

    write_vector(ROOT / "print" / "grail-symbol-primary-color.pdf", 60 * mm, 60 * mm, symbol_draw)
    write_vector(ROOT / "print" / "grail-symbol-primary-color.eps", 60 * mm, 60 * mm, symbol_draw, eps=True)

    width_pt = 160 * mm
    height_pt = width_pt * H / W_TOTAL_H

    def horizontal_draw(ctx):
        scale = width_pt / W_TOTAL_H
        ctx.set_matrix(cairo.Matrix(scale, 0, 0, scale, 0, 0))
        cairo_symbol(ctx, "primary-color", MARGIN_H - 240, -180)
        cairo_wordmark(ctx, "primary-color", MARGIN_H + W_SYM + GAP, BASELINE_H - C)

    write_vector(ROOT / "print" / "grail-horizontal-primary-color.pdf", width_pt, height_pt, horizontal_draw)
    write_vector(ROOT / "print" / "grail-horizontal-primary-color.eps", width_pt, height_pt, horizontal_draw, eps=True)


# ---------------------------------------------------------------------------
# Manifest
# ---------------------------------------------------------------------------

def describe(path: Path) -> dict:
    rel = path.relative_to(ROOT)
    name = path.stem
    entry = {
        "path": str(rel),
        "type": path.suffix.lstrip("."),
    }
    if path.name == "favicon.ico":
        entry.update({"lockup": "symbol", "variant": "primary-color", "sizes": [16, 32, 48], "role": "favicon"})
        return entry
    match = re.match(r"grail-(appicon|maskable)-(\d+)", name)
    if match:
        entry.update(
            {
                "lockup": "symbol",
                "variant": "primary-color" if match.group(1) == "appicon" else "reverse-white",
                "size": int(match.group(2)),
                "role": match.group(1),
            }
        )
        return entry
    match = re.match(r"grail-(symbol|horizontal|stacked)-master", name)
    if match:
        entry.update({"lockup": match.group(1), "variant": "primary-color", "role": "master"})
        return entry
    match = re.match(
        r"grail-(symbol|horizontal|stacked)-(primary-color|mono-black|reverse-white)(?:-(\d+))?$",
        name,
    )
    if match:
        entry.update({"lockup": match.group(1), "variant": match.group(2)})
        if match.group(3):
            entry["size"] = int(match.group(3))
        return entry
    raise ValueError(f"unrecognised asset name: {path}")


def build_manifest() -> None:
    files = []
    for sub in ("master", "svg", "png", "favicon", "print"):
        for path in sorted((ROOT / sub).iterdir()):
            if path.is_file() and path.suffix in {".svg", ".png", ".ico", ".pdf", ".eps"}:
                entry = describe(path)
                entry["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
                files.append(entry)

    manifest = {
        "id": "grail",
        "name": "Grail",
        "version": "1.0.1",
        "updated": "2026-12-02",
        "canonicalPath": "maintanance/Grail/brand",
        "canvas": CANVAS,
        "grid": GRID,
        "liveArea": LIVE,
        "keyline": "vertical-rect",
        "stroke": STROKE,
        "cornerRadius": CORNER,
        "symbol": {"height": H, "width": W_SYM},
        "wordmark": {
            "capHeight": C,
            "tracking": TRACKING * 100,
            "outlined": True,
            "font": WM["font"],
            "license": WM["license"],
        },
        "ratio": {"symbolToCap": round(H / C, 2), "gap": round(GAP / C, 2)},
        "clearSpace": {"unit": "capHeight", "value": 1.0, "minPx": 4},
        "minSize": {
            "horizontal": 160,
            "horizontalSmall": 96,
            "stacked": 64,
            "symbol": 24,
            "favicon": 16,
        },
        "colors": {
            "primary": PRIMARY,
            "ink": INK,
            "paper": PAPER,
            "accent": None,
        },
        "variants": list(VARIANTS),
        "files": files,
        "deprecated": False,
        "owners": {
            "product": "Armorial / Grail",
            "design": "Trae design session",
            "brand": "待品牌负责人",
            "legal": "待法务",
        },
        "approvals": [
            {"date": "2026-12-02", "role": "design", "result": "proposed"},
            {"date": None, "role": "product", "result": "pending"},
            {"date": None, "role": "brand", "result": "pending"},
            {"date": None, "role": "legal", "result": "pending"},
        ],
    }
    (ROOT / "grail-manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def main() -> None:
    tmp = Path("/tmp/grail-build")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    build_svgs(tmp)
    build_pngs()
    build_favicons(tmp)
    build_print()
    build_manifest()
    print(f"wordmark ink width: {W_WORD:.2f} U")
    print(f"horizontal canvas: {W_TOTAL_H:g} x {H:g}")
    print(f"stacked canvas: {W_TOTAL_S:g} x {H_TOTAL_S:g}")
    print(f"wordmark bottom overshoot: {WM['bottomOvershoot']:.2f} U")


if __name__ == "__main__":
    main()
