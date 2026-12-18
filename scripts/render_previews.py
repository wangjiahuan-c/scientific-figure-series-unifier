#!/usr/bin/env python3
"""Multi-backend SVG-to-PNG preview renderer with strict PNG integrity checks
and optional side-by-side series comparison sheet generation.

Rendering priority:
  1. cairosvg (Python)
  2. rsvg-convert (librsvg CLI)
  3. resvg (CLI)
  4. inkscape (CLI)
  5. ImageMagick (magick / convert CLI on POSIX)
  6. Pillow (PIL) structured SVG fallback renderer (148 CSS3 colors, 2D affine
     matrices, <style> cascade, closed/open <path>, multi-line <tspan>, CJK fonts)

Always validates generated PNG signature, IHDR width/height, CRC32, and zlib
payload, and reports the exact backend used.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import tempfile
import warnings
import json
import math
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from svg_utils import (
    Matrix,
    build_parent_map,
    inherited_prop,
    apply_matrix,
    arrow_marker_orients,
    marker_kind,
    compose_matrix,
    element_text,
    get_effective_prop,
    local_tag,
    parse_color_rgba,
    parse_inline_style,
    parse_number,
    parse_path_geometry,
    parse_transform_list,
    parse_viewbox,
    resolve_css_styles,
)

PNG_SIG = b"\x89PNG\r\n\x1a\n"


def inspect_png_header(png_path: Path) -> Dict[str, Any]:
    if not png_path.is_file():
        return {"valid": False, "error": "file not found"}
    data = png_path.read_bytes()
    if len(data) < 33 or data[:8] != PNG_SIG or data[12:16] != b"IHDR":
        return {"valid": False, "error": "invalid PNG signature/IHDR", "bytes": len(data)}
    w, h = struct.unpack(">II", data[16:24])
    pos = 8
    idat = bytearray()
    seen_iend = False
    while pos + 12 <= len(data):
        length = struct.unpack_from(">I", data, pos)[0]
        if pos + 12 + length > len(data):
            return {"valid": False, "error": "truncated PNG chunk", "bytes": len(data)}
        body = data[pos + 4 : pos + 8 + length]
        crc = struct.unpack_from(">I", data, pos + 8 + length)[0]
        if (zlib.crc32(body) & 0xFFFFFFFF) != crc:
            return {"valid": False, "error": "bad PNG chunk CRC", "bytes": len(data)}
        if body[:4] == b"IDAT":
            idat.extend(body[4:])
        elif body[:4] == b"IEND":
            seen_iend = True
            break
        pos += 12 + length
    if not seen_iend:
        return {"valid": False, "error": "missing IEND chunk", "bytes": len(data)}
    try:
        raw = zlib.decompress(bytes(idat))
        if not raw:
            return {"valid": False, "error": "empty PNG IDAT payload", "bytes": len(data)}
    except Exception as exc:
        return {"valid": False, "error": f"corrupt PNG zlib stream: {exc}", "bytes": len(data)}

    return {
        "valid": w > 0 and h > 0,
        "width": w,
        "height": h,
        "bytes": len(data),
    }


def render_with_cairosvg(svg_path: Path, png_path: Path, scale: float, bg: Optional[str]) -> bool:
    try:
        import cairosvg  # type: ignore
    except Exception:
        return False
    kwargs: Dict[str, Any] = {"url": str(svg_path), "write_to": str(png_path), "scale": scale}
    if bg:
        kwargs["background_color"] = bg
    cairosvg.svg2png(**kwargs)
    return png_path.is_file() and png_path.stat().st_size > 0


def render_with_cli(backend: str, svg_path: Path, png_path: Path, scale: float, bg: Optional[str]) -> bool:
    exe = shutil.which(backend)
    if not exe:
        return False
    cmd: List[str]
    if backend == "rsvg-convert":
        cmd = [exe, "--zoom", str(scale), "-o", str(png_path)]
        if bg:
            cmd.extend(["--background-color", bg])
        cmd.append(str(svg_path))
    elif backend == "resvg":
        cmd = [exe, "--zoom", str(scale), str(svg_path), str(png_path)]
    elif backend == "inkscape":
        dpi = int(round(96 * scale))
        cmd = [exe, str(svg_path), "--export-type=png", f"--export-dpi={dpi}", f"--export-filename={png_path}"]
        if bg:
            cmd.append(f"--export-background={bg}")
    elif backend in ("magick", "convert"):
        dpi = int(round(96 * scale))
        cmd = [exe, "-density", str(dpi)]
        if bg:
            cmd.extend(["-background", bg])
        cmd.extend([str(svg_path), str(png_path)])
    else:
        return False

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    return proc.returncode == 0 and png_path.is_file() and png_path.stat().st_size > 0


def _has_cjk(text: str) -> bool:
    return any(0x2E80 <= ord(c) <= 0x9FFF or 0xAC00 <= ord(c) <= 0xD7AF for c in text)


def _is_bold_weight(weight: Optional[str]) -> bool:
    w = str(weight or "").strip().lower()
    if w in ("bold", "bolder", "semibold", "demibold", "extrabold", "black"):
        return True
    try:
        return float(w) >= 600.0
    except Exception:
        return False


def _load_pil_font(size_px: int, need_cjk: bool = False, bold: bool = False):
    from PIL import ImageFont  # type: ignore

    cjk_bold = [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        "C:/Windows/Fonts/msyhbd.ttc",
    ]
    cjk_reg = [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "C:/Windows/Fonts/simsun.ttc",
        "/System/Library/Fonts/PingFang.ttc",
    ]
    latin_bold = [
        "DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
    ]
    latin_reg = [
        "DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
    ]
    cjk_cands = (cjk_bold + cjk_reg) if bold else cjk_reg
    latin_cands = (latin_bold + latin_reg) if bold else latin_reg
    candidates = (cjk_cands + latin_cands) if need_cjk else (latin_cands + cjk_cands)
    for cand in candidates:
        try:
            font = ImageFont.truetype(cand, max(8, size_px))
        except Exception:
            continue
        if need_cjk and cand not in cjk_cands:
            warnings.warn("No CJK font found; check preview glyphs manually.")
        return font
    warnings.warn("No suitable font found; check preview glyphs manually.")
    return ImageFont.load_default()


def render_with_pillow_fallback(svg_path: Path, png_path: Path, scale: float, bg: Optional[str]) -> bool:
    """Structured SVG rasterizer using Pillow with CSS3 colors, 2D affine matrices, and CJK fonts."""
    try:
        from PIL import Image, ImageDraw  # type: ignore
    except Exception:
        return False

    tree = ET.parse(svg_path)
    root = tree.getroot()
    resolve_css_styles(root)
    vx, vy, vw, vh = parse_viewbox(root)
    img_w = max(32, int(round(vw * scale)))
    img_h = max(32, int(round(vh * scale)))
    bg_rgba = parse_color_rgba(bg or parse_inline_style(root.get("style")).get("background-color") or "#FFFFFF") or (255, 255, 255, 255)
    img = Image.new("RGBA", (img_w, img_h), bg_rgba)

    parents = build_parent_map(root)
    defs_by_id: Dict[str, ET.Element] = {}
    for el in root.iter():
        eid = el.get("id")
        if eid:
            defs_by_id[eid] = el

    def xform(mat: Matrix, x: float, y: float) -> Tuple[float, float]:
        wx, wy = apply_matrix(mat, x, y)
        return ((wx - vx) * scale, (wy - vy) * scale)

    def mat_scale(mat: Matrix) -> float:
        sx = math.hypot(mat[0], mat[1])
        sy = math.hypot(mat[2], mat[3])
        return max(0.05, min(sx, sy))

    arrow_orients = arrow_marker_orients(root)
    arrows = set(arrow_orients)

    def draw_markers(el, pts, draw, stroke):
        if len(pts) < 2:
            return
        for key in ("marker-start", "marker-end"):
            kind = marker_kind(el, key, arrows, arrow_orients)
            if kind in ("", "none"):
                continue
            if kind not in ("arrow", "arrow-auto"):
                warnings.warn(f"Unsupported {key} {kind}; inspect the editable SVG.")
                continue
            if key == "marker-start":
                tip = pts[0]
                other = next((p for p in pts[1:] if p != tip), None)
                if other is None:
                    continue
                if kind == "arrow-auto":
                    angle = math.atan2(other[1] - tip[1], other[0] - tip[0])
                else:
                    angle = math.atan2(tip[1] - other[1], tip[0] - other[0])
            else:
                tip = pts[-1]
                other = next((p for p in reversed(pts[:-1]) if p != tip), None)
                if other is None:
                    continue
                angle = math.atan2(tip[1] - other[1], tip[0] - other[0])
            wings = [(tip[0] - 8 * scale * math.cos(a), tip[1] - 8 * scale * math.sin(a))
                     for a in (angle - 0.42, angle + 0.42)]
            draw.polygon([tip, *wings], fill=stroke)

    def draw_elem(el: ET.Element, parent_mat: Matrix, parent_opacity: float = 1.0) -> None:
        tag = local_tag(el.tag)
        if tag in ("defs", "marker", "clipPath", "mask", "style", "metadata", "title", "desc"):
            return
        if get_effective_prop(el, "display") == "none" or get_effective_prop(el, "visibility") in ("hidden", "collapse"):
            return

        el_op = parse_number(get_effective_prop(el, "opacity"))
        eff_op = parent_opacity * (1.0 if el_op is None else max(0.0, min(1.0, el_op)))
        if eff_op <= 0.0:
            return

        cur_mat = compose_matrix(parent_mat, parse_transform_list(el.get("transform")))

        if tag == "use":
            href = el.get("href") or el.get("{http://www.w3.org/1999/xlink}href") or ""
            target = defs_by_id.get(href.lstrip("#"))
            if target is not None:
                ux = parse_number(el.get("x")) or 0.0
                uy = parse_number(el.get("y")) or 0.0
                use_mat = compose_matrix(cur_mat, (1.0, 0.0, 0.0, 1.0, ux, uy))
                # A use instance inherits paint from its use element, not from defs.
                original_parent = parents.get(target)
                parents[target] = el
                draw_elem(target, use_mat, eff_op)
                parents[target] = original_parent
            return

        fill_op = parse_number(inherited_prop(el, parents, "fill-opacity"))
        stroke_op = parse_number(inherited_prop(el, parents, "stroke-opacity"))
        fill = parse_color_rgba(inherited_prop(el, parents, "fill"), eff_op * (1.0 if fill_op is None else fill_op))
        stroke = parse_color_rgba(inherited_prop(el, parents, "stroke"), eff_op * (1.0 if stroke_op is None else stroke_op))
        ms = mat_scale(cur_mat)
        width = parse_number(inherited_prop(el, parents, "stroke-width"))
        if width is not None and width <= 0:
            stroke = None
        sw = max(1, int(round((width or 1.5) * ms * scale)))

        # Use an alpha overlay when semi-transparent fill is requested
        need_overlay = (fill is not None and fill[3] < 250) or (stroke is not None and stroke[3] < 250)
        canvas = Image.new("RGBA", (img_w, img_h), (0, 0, 0, 0)) if need_overlay else img
        draw = ImageDraw.Draw(canvas)

        if tag == "rect":
            x = parse_number(el.get("x")) or 0.0
            y = parse_number(el.get("y")) or 0.0
            w = parse_number(el.get("width")) or 0.0
            h = parse_number(el.get("height")) or 0.0
            rx = (parse_number(el.get("rx")) or 0.0) * ms * scale
            p0 = xform(cur_mat, x, y)
            p1 = xform(cur_mat, x + w, y + h)
            x0, x1 = min(p0[0], p1[0]), max(p0[0], p1[0])
            y0, y1 = min(p0[1], p1[1]), max(p0[1], p1[1])
            if rx > 1:
                draw.rounded_rectangle([(x0, y0), (x1, y1)], radius=rx, fill=fill, outline=stroke, width=sw if stroke else 0)
            else:
                draw.rectangle([(x0, y0), (x1, y1)], fill=fill, outline=stroke, width=sw if stroke else 0)
        elif tag == "circle":
            cx = parse_number(el.get("cx")) or 0.0
            cy = parse_number(el.get("cy")) or 0.0
            r = parse_number(el.get("r")) or 0.0
            p0 = xform(cur_mat, cx - r, cy - r)
            p1 = xform(cur_mat, cx + r, cy + r)
            draw.ellipse([(min(p0[0], p1[0]), min(p0[1], p1[1])), (max(p0[0], p1[0]), max(p0[1], p1[1]))], fill=fill, outline=stroke, width=sw if stroke else 0)
        elif tag == "ellipse":
            cx = parse_number(el.get("cx")) or 0.0
            cy = parse_number(el.get("cy")) or 0.0
            rx = parse_number(el.get("rx")) or 0.0
            ry = parse_number(el.get("ry")) or 0.0
            p0 = xform(cur_mat, cx - rx, cy - ry)
            p1 = xform(cur_mat, cx + rx, cy + ry)
            draw.ellipse([(min(p0[0], p1[0]), min(p0[1], p1[1])), (max(p0[0], p1[0]), max(p0[1], p1[1]))], fill=fill, outline=stroke, width=sw if stroke else 0)
        elif tag == "line":
            x1 = parse_number(el.get("x1")) or 0.0
            y1 = parse_number(el.get("y1")) or 0.0
            x2 = parse_number(el.get("x2")) or 0.0
            y2 = parse_number(el.get("y2")) or 0.0
            p0 = xform(cur_mat, x1, y1)
            p1 = xform(cur_mat, x2, y2)
            if stroke:
                draw.line([p0, p1], fill=stroke, width=sw)
                draw_markers(el, [p0, p1], draw, stroke)
        elif tag in ("polyline", "polygon"):
            nums = [float(v) for v in (el.get("points") or "").replace(",", " ").split() if v]
            pts = [xform(cur_mat, nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)]
            if len(pts) >= 2:
                if tag == "polygon":
                    draw.polygon(pts, fill=fill, outline=stroke)
                    if stroke:
                        draw.line(pts + [pts[0]], fill=stroke, width=sw)
                elif stroke:
                    draw.line(pts, fill=stroke, width=sw)
                    draw_markers(el, pts, draw, stroke)
        elif tag == "path":
            geom = parse_path_geometry(el.get("d") or "")
            for raw_pts, closed in geom["subpaths"]:
                pts = [xform(cur_mat, px, py) for px, py in raw_pts]
                if len(pts) < 2:
                    continue
                if fill and (closed or not stroke):
                    draw.polygon(pts, fill=fill)
                if stroke:
                    draw.line(pts, fill=stroke, width=sw)
                    if closed:
                        draw.line([pts[-1], pts[0]], fill=stroke, width=sw)
                    else:
                        draw_markers(el, pts, draw, stroke)
        elif tag == "text":
            fs = (parse_number(get_effective_prop(el, "font-size")) or 12.0) * ms * scale
            anchor = (get_effective_prop(el, "text-anchor") or "start").lower()
            text_fill = fill or (31, 41, 55, 255)
            base_x = parse_number(el.get("x")) or 0.0
            base_y = parse_number(el.get("y")) or 0.0
            tspans = [c for c in el if local_tag(c.tag) == "tspan"]

            lines: List[Tuple[str, float, float]] = []
            if tspans:
                cur_line = el.text or ""
                cur_x, cur_y = base_x, base_y
                for ts in tspans:
                    dy = parse_number(ts.get("dy")) or 0.0
                    ty = parse_number(ts.get("y"))
                    tx = parse_number(ts.get("x"))
                    if (abs(dy) > 0.5 or ty is not None) and cur_line.strip():
                        lines.append((cur_line.strip(), cur_x, cur_y))
                        cur_line = ""
                        cur_y = ty if ty is not None else cur_y + dy
                        if tx is not None:
                            cur_x = tx
                    else:
                        if ty is not None:
                            cur_y = ty
                        elif abs(dy) > 0.5:
                            cur_y += dy
                        if tx is not None:
                            cur_x = tx
                    cur_line += "".join(ts.itertext()) + (ts.tail or "")
                if cur_line.strip():
                    lines.append((cur_line.strip(), cur_x, cur_y))
            else:
                txt = element_text(el)
                if txt:
                    lines.append((txt, base_x, base_y))

            is_bold = _is_bold_weight(get_effective_prop(el, "font-weight"))
            for txt, lx, ly in lines:
                font = _load_pil_font(int(round(fs)), need_cjk=_has_cjk(txt), bold=is_bold)
                px, py = xform(cur_mat, lx, ly)
                bbox = draw.textbbox((0, 0), txt, font=font)
                tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
                if anchor == "middle":
                    px -= tw / 2.0
                elif anchor == "end":
                    px -= tw
                py -= th * 0.85
                draw.text((px, py), txt, fill=text_fill, font=font)

        if need_overlay:
            img.alpha_composite(canvas)

        if tag not in ("text",):
            for ch in el:
                draw_elem(ch, cur_mat, eff_op)

    identity: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    for child in root:
        draw_elem(child, identity, 1.0)

    png_path.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(png_path, format="PNG")
    return png_path.is_file() and png_path.stat().st_size > 0


def build_contact_sheet(png_paths: List[Path], sheet_path: Path) -> Optional[Dict[str, Any]]:
    """Combine rendered series PNGs into a side-by-side comparison contact sheet."""
    valid_paths = [p for p in png_paths if p.is_file()]
    if not valid_paths:
        return None
    try:
        from PIL import Image, ImageDraw, ImageOps  # type: ignore
    except Exception:
        return None

    cols = min(2, len(valid_paths)) if len(valid_paths) <= 4 else 3
    rows = math.ceil(len(valid_paths) / cols)
    cell_w, cell_h = 640, 440
    header_h = 34
    pad = 16
    sheet_w = cols * cell_w + (cols + 1) * pad
    sheet_h = rows * (cell_h + header_h) + (rows + 1) * pad

    sheet = Image.new("RGB", (sheet_w, sheet_h), (241, 245, 249))
    draw = ImageDraw.Draw(sheet)
    font = _load_pil_font(16, need_cjk=any(_has_cjk(p.name) for p in valid_paths))

    for idx, p in enumerate(valid_paths):
        r, c = divmod(idx, cols)
        x0 = pad + c * (cell_w + pad)
        y0 = pad + r * (cell_h + header_h + pad)
        draw.rectangle([(x0, y0), (x0 + cell_w, y0 + header_h + cell_h)], fill=(255, 255, 255), outline=(203, 213, 225), width=2)
        draw.rectangle([(x0, y0), (x0 + cell_w, y0 + header_h)], fill=(226, 232, 240))
        with Image.open(p) as im:
            im.load()
            label = f"{p.name} ({im.width}x{im.height})"
            draw.text((x0 + 10, y0 + 7), label, fill=(15, 23, 42), font=font)
            thumb = ImageOps.contain(im.convert("RGB"), (cell_w - 16, cell_h - 16))
            px = x0 + (cell_w - thumb.width) // 2
            py = y0 + header_h + (cell_h - thumb.height) // 2
            sheet.paste(thumb, (px, py))

    sheet_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(sheet_path, format="PNG")
    return {"path": str(sheet_path), "figures": len(valid_paths), "png_check": inspect_png_header(sheet_path)}


def detect_backend(preferred: str = "auto") -> Optional[str]:
    order = ["cairosvg", "rsvg-convert", "resvg", "inkscape", "magick", "convert", "pillow-fallback"]
    if preferred != "auto":
        order = [preferred] + [b for b in order if b != preferred]
    for b in order:
        if b == "cairosvg":
            try:
                import cairosvg  # type: ignore  # noqa: F401
                return b
            except Exception:
                continue
        elif b == "pillow-fallback":
            try:
                import PIL  # type: ignore  # noqa: F401
                return b
            except Exception:
                continue
        elif b == "convert" and sys.platform == "win32":
            continue
        elif shutil.which(b):
            return b
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Render SVG files to PNG previews and verify PNG integrity.")
    parser.add_argument("--svgs", nargs="*", default=[], help="List of SVG files to render")
    parser.add_argument("--svg-dir", default=None, help="Directory of SVG files to render")
    parser.add_argument("--out-dir", required=True, help="Output directory for PNG previews")
    parser.add_argument("--scale", type=float, default=2.0, help="Rasterization zoom scale (default: 2.0)")
    parser.add_argument("--background", default=None, help="Background color hex or CSS3 name (e.g. #FFFFFF)")
    parser.add_argument("--style-config", default=None, help="Optional reusable style_config.json to read background color")
    parser.add_argument("--backend", default="auto", help="Preferred backend (auto|cairosvg|rsvg-convert|resvg|inkscape|magick|convert|pillow-fallback)")
    parser.add_argument("--contact-sheet", default=None, help="Optional output PNG path for side-by-side comparison sheet")
    parser.add_argument("--report-out", default=None, help="Optional JSON report path")
    args = parser.parse_args()

    svg_list: List[Path] = [Path(p) for p in args.svgs]
    if args.svg_dir:
        sdir = Path(args.svg_dir)
        if sdir.is_dir():
            svg_list.extend(sorted(sdir.glob("*.svg")))
    seen = set()
    unique_svgs: List[Path] = []
    for p in svg_list:
        rp = str(p.resolve())
        if rp not in seen and p.is_file():
            seen.add(rp)
            unique_svgs.append(p)

    bg = args.background
    if not bg and args.style_config and Path(args.style_config).is_file():
        try:
            scfg = json.loads(Path(args.style_config).read_text(encoding="utf-8-sig"))
            bg = scfg.get("palette", {}).get("background")
        except Exception:
            pass

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    backend = detect_backend(args.backend)
    results: List[Dict[str, Any]] = []
    ok_all = True

    if not backend:
        report = {
            "status": "no_renderer_available",
            "backend": None,
            "rendered": [],
            "error": "None of cairosvg, rsvg-convert, resvg, inkscape, magick/convert, or Pillow are available.",
        }
        if args.report_out:
            Path(args.report_out).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, indent=2))
        return 1

    rendered_pngs: List[Path] = []
    for svg_path in unique_svgs:
        png_path = out_dir / f"{svg_path.stem}.png"
        with tempfile.TemporaryDirectory(dir=out_dir) as scratch, warnings.catch_warnings(record=True) as notices:
            fresh = Path(scratch) / png_path.name
            used_backend = backend
            rendered = False
            err_msg = None
            try:
                if backend == "cairosvg":
                    rendered = render_with_cairosvg(svg_path, fresh, args.scale, bg)
                elif backend == "pillow-fallback":
                    rendered = render_with_pillow_fallback(svg_path, fresh, args.scale, bg)
                else:
                    rendered = render_with_cli(backend, svg_path, fresh, args.scale, bg)
            except Exception as exc:
                err_msg = str(exc)
                rendered = False

            if not rendered and backend != "pillow-fallback":
                try:
                    if render_with_pillow_fallback(svg_path, fresh, args.scale, bg):
                        rendered = True
                        used_backend = "pillow-fallback"
                except Exception as exc:
                    err_msg = f"{err_msg}; pillow-fallback: {exc}"

            check = inspect_png_header(fresh) if rendered else {"valid": False, "error": err_msg or "render failed"}
            if check.get("valid"):
                fresh.replace(png_path)
        if check.get("valid"):
            rendered_pngs.append(png_path)
        else:
            ok_all = False
        results.append(
            {
                "svg": str(svg_path),
                "png": str(png_path),
                "backend": used_backend,
                "warnings": [str(n.message) for n in notices],
                "svg_sha256": hashlib.sha256(svg_path.read_bytes()).hexdigest(),
                "png_sha256": hashlib.sha256(png_path.read_bytes()).hexdigest() if check.get("valid") else None,
                "png_check": check,
            }
        )

    sheet_info = None
    if args.contact_sheet:
        sheet_info = build_contact_sheet(rendered_pngs, Path(args.contact_sheet))
        if not sheet_info or not sheet_info["png_check"]["valid"]:
            sheet_info = {"error": "Requested contact sheet unavailable; check Pillow and rendered PNGs."}
            ok_all = False

    report = {
        "status": "completed" if ok_all else "partial_failure",
        "backend": ",".join(sorted({r["backend"] for r in results})) if results else backend,
        "rendered_count": sum(1 for r in results if r["png_check"].get("valid")),
        "total_svgs": len(unique_svgs),
        "rendered": results,
        "contact_sheet": sheet_info,
    }
    if args.report_out:
        rp = Path(args.report_out)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
