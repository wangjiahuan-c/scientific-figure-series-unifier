#!/usr/bin/env python3
"""Multi-backend SVG-to-PNG preview renderer with strict PNG integrity checks.

Rendering priority:
  1. cairosvg (Python)
  2. rsvg-convert (librsvg CLI)
  3. resvg (CLI)
  4. inkscape (CLI)
  5. ImageMagick (magick / convert CLI)
  6. Pillow (PIL) lightweight structured SVG fallback renderer

Always verifies the generated PNG header (IHDR width/height) and reports the
exact backend used so downstream result.json remains strictly truthful.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

NUM_RE = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
STYLE_PROP_RE = re.compile(r"([a-zA-Z-]+)\s*:\s*([^;]+)")
PNG_SIG = b"\x89PNG\r\n\x1a\n"


def local_tag(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


def parse_number(v: Optional[str]) -> Optional[float]:
    if v is None:
        return None
    m = NUM_RE.search(str(v).strip())
    return float(m.group(0)) if m else None


def parse_inline_style(s: Optional[str]) -> Dict[str, str]:
    if not s:
        return {}
    return {k.strip().lower(): v.strip() for k, v in STYLE_PROP_RE.findall(s)}


def get_prop(el: ET.Element, key: str, default: Optional[str] = None) -> Optional[str]:
    st = parse_inline_style(el.get("style"))
    if key in st:
        return st[key]
    return el.get(key, default)


def parse_viewbox(root: ET.Element) -> Tuple[float, float, float, float]:
    vb = root.get("viewBox") or root.get("viewbox")
    if vb:
        nums = [float(x) for x in NUM_RE.findall(vb)]
        if len(nums) == 4 and nums[2] > 0 and nums[3] > 0:
            return nums[0], nums[1], nums[2], nums[3]
    return 0.0, 0.0, parse_number(root.get("width")) or 800.0, parse_number(root.get("height")) or 400.0


def inspect_png_header(png_path: Path) -> Dict[str, Any]:
    if not png_path.is_file():
        return {"valid": False, "error": "file not found"}
    data = png_path.read_bytes()
    if len(data) < 24 or data[:8] != PNG_SIG:
        return {"valid": False, "error": "invalid PNG signature", "bytes": len(data)}
    w, h = struct.unpack(">II", data[16:24])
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


def _parse_color_rgba(val: Optional[str]) -> Optional[Tuple[int, int, int, int]]:
    if not val:
        return None
    v = val.strip().lower()
    if v in ("none", "transparent"):
        return None
    if v.startswith("#"):
        h = v[1:]
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        if len(h) >= 6:
            try:
                return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 255)
            except ValueError:
                return None
    named = {"white": (255, 255, 255, 255), "black": (0, 0, 0, 255), "gray": (107, 114, 128, 255)}
    return named.get(v)


def _parse_transform(tf: Optional[str]) -> Tuple[float, float, float, float]:
    """Return (tx, ty, sx, sy) for simple translate/scale transforms."""
    tx, ty, sx, sy = 0.0, 0.0, 1.0, 1.0
    if not tf:
        return tx, ty, sx, sy
    tm = re.search(r"translate\(\s*([-+]?[\d.]+)(?:[\s,]+([-+]?[\d.]+))?\s*\)", tf)
    if tm:
        tx = float(tm.group(1))
        ty = float(tm.group(2)) if tm.group(2) is not None else 0.0
    sm = re.search(r"scale\(\s*([-+]?[\d.]+)(?:[\s,]+([-+]?[\d.]+))?\s*\)", tf)
    if sm:
        sx = float(sm.group(1))
        sy = float(sm.group(2)) if sm.group(2) is not None else sx
    return tx, ty, sx, sy


def _load_pil_font(size_px: int):
    from PIL import ImageFont  # type: ignore

    for cand in (
        "DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
    ):
        try:
            return ImageFont.truetype(cand, max(8, size_px))
        except Exception:
            continue
    return ImageFont.load_default()


def render_with_pillow_fallback(svg_path: Path, png_path: Path, scale: float, bg: Optional[str]) -> bool:
    """Lightweight structured SVG rasterizer using Pillow when native SVG renderers are absent."""
    try:
        from PIL import Image, ImageDraw  # type: ignore
    except Exception:
        return False

    tree = ET.parse(svg_path)
    root = tree.getroot()
    vx, vy, vw, vh = parse_viewbox(root)
    img_w = max(32, int(round(vw * scale)))
    img_h = max(32, int(round(vh * scale)))
    bg_rgba = _parse_color_rgba(bg or parse_inline_style(root.get("style")).get("background-color") or "#FFFFFF") or (255, 255, 255, 255)
    img = Image.new("RGBA", (img_w, img_h), bg_rgba)
    draw = ImageDraw.Draw(img)

    defs_by_id: Dict[str, ET.Element] = {}
    for el in root.iter():
        eid = el.get("id")
        if eid:
            defs_by_id[eid] = el

    def xform(x: float, y: float, ox: float, oy: float, sx: float, sy: float) -> Tuple[float, float]:
        return ((ox + x * sx - vx) * scale, (oy + y * sy - vy) * scale)

    def draw_elem(el: ET.Element, ox: float, oy: float, sx: float, sy: float, in_defs: bool = False) -> None:
        tag = local_tag(el.tag)
        if tag in ("defs", "marker", "clipPath", "mask", "style", "metadata", "title", "desc"):
            return
        tx, ty, esx, esy = _parse_transform(el.get("transform"))
        nox = ox + tx * sx
        noy = oy + ty * sy
        nsx = sx * esx
        nsy = sy * esy

        if tag == "use":
            href = el.get("href") or el.get("{http://www.w3.org/1999/xlink}href") or ""
            target = defs_by_id.get(href.lstrip("#"))
            if target is not None:
                ux = parse_number(el.get("x")) or 0.0
                uy = parse_number(el.get("y")) or 0.0
                for ch in target:
                    draw_elem(ch, nox + ux * nsx, noy + uy * nsy, nsx, nsy, False)
            return

        fill = _parse_color_rgba(get_prop(el, "fill"))
        stroke = _parse_color_rgba(get_prop(el, "stroke"))
        sw = max(1, int(round((parse_number(get_prop(el, "stroke-width")) or 1.5) * min(nsx, nsy) * scale)))

        if tag == "rect":
            x = parse_number(el.get("x")) or 0.0
            y = parse_number(el.get("y")) or 0.0
            w = parse_number(el.get("width")) or 0.0
            h = parse_number(el.get("height")) or 0.0
            rx = (parse_number(el.get("rx")) or 0.0) * min(nsx, nsy) * scale
            p0 = xform(x, y, nox, noy, nsx, nsy)
            p1 = xform(x + w, y + h, nox, noy, nsx, nsy)
            if rx > 1:
                draw.rounded_rectangle([p0, p1], radius=rx, fill=fill, outline=stroke, width=sw if stroke else 0)
            else:
                draw.rectangle([p0, p1], fill=fill, outline=stroke, width=sw if stroke else 0)
        elif tag == "circle":
            cx = parse_number(el.get("cx")) or 0.0
            cy = parse_number(el.get("cy")) or 0.0
            r = parse_number(el.get("r")) or 0.0
            p0 = xform(cx - r, cy - r, nox, noy, nsx, nsy)
            p1 = xform(cx + r, cy + r, nox, noy, nsx, nsy)
            draw.ellipse([p0, p1], fill=fill, outline=stroke, width=sw if stroke else 0)
        elif tag == "ellipse":
            cx = parse_number(el.get("cx")) or 0.0
            cy = parse_number(el.get("cy")) or 0.0
            rx = parse_number(el.get("rx")) or 0.0
            ry = parse_number(el.get("ry")) or 0.0
            p0 = xform(cx - rx, cy - ry, nox, noy, nsx, nsy)
            p1 = xform(cx + rx, cy + ry, nox, noy, nsx, nsy)
            draw.ellipse([p0, p1], fill=fill, outline=stroke, width=sw if stroke else 0)
        elif tag == "line":
            x1 = parse_number(el.get("x1")) or 0.0
            y1 = parse_number(el.get("y1")) or 0.0
            x2 = parse_number(el.get("x2")) or 0.0
            y2 = parse_number(el.get("y2")) or 0.0
            p0 = xform(x1, y1, nox, noy, nsx, nsy)
            p1 = xform(x2, y2, nox, noy, nsx, nsy)
            if stroke:
                draw.line([p0, p1], fill=stroke, width=sw)
                if el.get("marker-end"):
                    ang = math.atan2(p1[1] - p0[1], p1[0] - p0[0])
                    alen = 8.0 * scale
                    a1 = (p1[0] - alen * math.cos(ang - 0.42), p1[1] - alen * math.sin(ang - 0.42))
                    a2 = (p1[0] - alen * math.cos(ang + 0.42), p1[1] - alen * math.sin(ang + 0.42))
                    draw.polygon([p1, a1, a2], fill=stroke)
        elif tag in ("polyline", "polygon"):
            nums = [float(v) for v in NUM_RE.findall(el.get("points") or "")]
            pts = [xform(nums[i], nums[i + 1], nox, noy, nsx, nsy) for i in range(0, len(nums) - 1, 2)]
            if len(pts) >= 2:
                if tag == "polygon":
                    draw.polygon(pts, fill=fill, outline=stroke)
                elif stroke:
                    draw.line(pts, fill=stroke, width=sw)
        elif tag == "path":
            d = el.get("d") or ""
            tokens = re.findall(r"[MLHVCSQTAZmlhvcsqtaz]|[-+]?(?:\d+\.?\d*|\.\d+)", d)
            subpaths: List[Tuple[List[Tuple[float, float]], bool]] = []
            cur_pts: List[Tuple[float, float]] = []
            cx_p, cy_p = 0.0, 0.0
            sx_p, sy_p = 0.0, 0.0
            cmd = ""
            i = 0

            def flush_subpath(is_closed: bool) -> None:
                nonlocal cur_pts
                if len(cur_pts) >= 2:
                    subpaths.append((cur_pts, is_closed))
                cur_pts = []

            while i < len(tokens):
                tok = tokens[i]
                if re.match(r"^[A-Za-z]$", tok):
                    cmd = tok
                    i += 1
                    if cmd in ("Z", "z"):
                        cx_p, cy_p = sx_p, sy_p
                        flush_subpath(True)
                    continue
                if cmd in ("M", "m") and i + 1 < len(tokens):
                    flush_subpath(False)
                    if cmd == "M":
                        cx_p, cy_p = float(tokens[i]), float(tokens[i + 1])
                    else:
                        cx_p += float(tokens[i])
                        cy_p += float(tokens[i + 1])
                    sx_p, sy_p = cx_p, cy_p
                    cur_pts.append(xform(cx_p, cy_p, nox, noy, nsx, nsy))
                    cmd = "L" if cmd == "M" else "l"
                    i += 2
                elif cmd in ("L", "l") and i + 1 < len(tokens):
                    if cmd == "L":
                        cx_p, cy_p = float(tokens[i]), float(tokens[i + 1])
                    else:
                        cx_p += float(tokens[i])
                        cy_p += float(tokens[i + 1])
                    cur_pts.append(xform(cx_p, cy_p, nox, noy, nsx, nsy))
                    i += 2
                elif cmd in ("H", "h"):
                    cx_p = float(tokens[i]) if cmd == "H" else cx_p + float(tokens[i])
                    cur_pts.append(xform(cx_p, cy_p, nox, noy, nsx, nsy))
                    i += 1
                elif cmd in ("V", "v"):
                    cy_p = float(tokens[i]) if cmd == "V" else cy_p + float(tokens[i])
                    cur_pts.append(xform(cx_p, cy_p, nox, noy, nsx, nsy))
                    i += 1
                elif cmd in ("C", "c") and i + 5 < len(tokens):
                    x0, y0 = cx_p, cy_p
                    vals = [float(tokens[i + k]) for k in range(6)]
                    if cmd == "c":
                        x1, y1, x2, y2, x3, y3 = x0 + vals[0], y0 + vals[1], x0 + vals[2], y0 + vals[3], x0 + vals[4], y0 + vals[5]
                    else:
                        x1, y1, x2, y2, x3, y3 = vals
                    for step in range(1, 9):
                        t = step / 8.0
                        mt = 1.0 - t
                        bx = mt**3 * x0 + 3 * mt**2 * t * x1 + 3 * mt * t**2 * x2 + t**3 * x3
                        by = mt**3 * y0 + 3 * mt**2 * t * y1 + 3 * mt * t**2 * y2 + t**3 * y3
                        cur_pts.append(xform(bx, by, nox, noy, nsx, nsy))
                    cx_p, cy_p = x3, y3
                    i += 6
                elif cmd in ("Q", "q") and i + 3 < len(tokens):
                    x0, y0 = cx_p, cy_p
                    vals = [float(tokens[i + k]) for k in range(4)]
                    if cmd == "q":
                        x1, y1, x2, y2 = x0 + vals[0], y0 + vals[1], x0 + vals[2], y0 + vals[3]
                    else:
                        x1, y1, x2, y2 = vals
                    for step in range(1, 7):
                        t = step / 6.0
                        mt = 1.0 - t
                        bx = mt**2 * x0 + 2 * mt * t * x1 + t**2 * x2
                        by = mt**2 * y0 + 2 * mt * t * y1 + t**2 * y2
                        cur_pts.append(xform(bx, by, nox, noy, nsx, nsy))
                    cx_p, cy_p = x2, y2
                    i += 4
                elif cmd in ("A", "a") and i + 6 < len(tokens):
                    rx_a = abs(float(tokens[i]))
                    ry_a = abs(float(tokens[i + 1]))
                    sweep = float(tokens[i + 4])
                    ex = float(tokens[i + 5]) if cmd == "A" else cx_p + float(tokens[i + 5])
                    ey = float(tokens[i + 6]) if cmd == "A" else cy_p + float(tokens[i + 6])
                    # Smooth semicircular/elliptical interpolation between (cx_p, cy_p) and (ex, ey)
                    mx, my = (cx_p + ex) / 2.0, (cy_p + ey) / 2.0
                    dx, dy = ex - cx_p, ey - cy_p
                    chord = math.hypot(dx, dy)
                    if chord > 1e-4:
                        nx_v, ny_v = -dy / chord, dx / chord
                        bulge = min(max(rx_a, ry_a), chord * 0.65) * (-1.0 if sweep else 1.0)
                        cpx, cpy = mx + nx_v * bulge, my + ny_v * bulge
                        for step in range(1, 7):
                            t = step / 6.0
                            mt = 1.0 - t
                            bx = mt**2 * cx_p + 2 * mt * t * cpx + t**2 * ex
                            by = mt**2 * cy_p + 2 * mt * t * cpy + t**2 * ey
                            cur_pts.append(xform(bx, by, nox, noy, nsx, nsy))
                    else:
                        cur_pts.append(xform(ex, ey, nox, noy, nsx, nsy))
                    cx_p, cy_p = ex, ey
                    i += 7
                else:
                    i += 1
            flush_subpath(False)

            for pts, closed in subpaths:
                if fill and (closed or not stroke):
                    draw.polygon(pts, fill=fill, outline=stroke if closed else None)
                if stroke:
                    draw.line(pts, fill=stroke, width=sw)
                    if closed:
                        draw.line([pts[-1], pts[0]], fill=stroke, width=sw)
        elif tag == "text":
            txt = "".join(el.itertext()).strip()
            if txt:
                x = parse_number(el.get("x")) or 0.0
                y = parse_number(el.get("y")) or 0.0
                fs = (parse_number(get_prop(el, "font-size")) or 12.0) * min(nsx, nsy) * scale
                font = _load_pil_font(int(round(fs)))
                px, py = xform(x, y, nox, noy, nsx, nsy)
                bbox = draw.textbbox((0, 0), txt, font=font)
                tw = bbox[2] - bbox[0]
                th = bbox[3] - bbox[1]
                anchor = (get_prop(el, "text-anchor") or "start").lower()
                if anchor == "middle":
                    px -= tw / 2.0
                elif anchor == "end":
                    px -= tw
                py -= th * 0.85
                draw.text((px, py), txt, fill=fill or (31, 41, 55, 255), font=font)

        for ch in el:
            draw_elem(ch, nox, noy, nsx, nsy, False)

    for child in root:
        draw_elem(child, 0.0, 0.0, 1.0, 1.0, False)

    png_path.parent.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").save(png_path, format="PNG")
    return png_path.is_file() and png_path.stat().st_size > 0


def detect_backend(preferred: str = "auto") -> Optional[str]:
    order = ["browser", "cairosvg", "rsvg-convert", "resvg", "inkscape", "magick", "convert", "pillow-fallback"]
    if preferred != "auto":
        order = [preferred] + [b for b in order if b != preferred]
    for b in order:
        if b == "browser":
            if shutil.which("node") and subprocess.run(["node","-e","require.resolve('playwright')"],capture_output=True).returncode==0:
                return b
        elif b == "cairosvg":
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
        elif b=="convert" and sys.platform=="win32":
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
    parser.add_argument("--background", default=None, help="Background color hex (e.g. #FFFFFF)")
    parser.add_argument("--style-config", default=None, help="Optional reusable style_config.json to read background color")
    parser.add_argument("--backend", default="auto", help="Preferred backend (auto|cairosvg|rsvg-convert|resvg|inkscape|magick|convert|pillow-fallback)")
    parser.add_argument("--report-out", default=None, help="Optional JSON report path")
    args = parser.parse_args()

    svg_list: List[Path] = [Path(p) for p in args.svgs]
    if args.svg_dir:
        sdir = Path(args.svg_dir)
        if sdir.is_dir():
            svg_list.extend(sorted(sdir.glob("*.svg")))
    # Deduplicate preserving order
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
            scfg = json.loads(Path(args.style_config).read_text(encoding="utf-8"))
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

    for svg_path in unique_svgs:
        issues = []
        png_path = out_dir / f"{svg_path.stem}.png"
        used_backend = backend
        rendered = False
        err_msg = None
        try:
            if backend == "browser":
                cmd = ["node",str(Path(__file__).with_name("browser_preview.js")),str(svg_path),str(png_path),str(args.scale),bg or "white"]
                proc = subprocess.run(cmd, capture_output=True,text=True,encoding="utf8",timeout=45)
                if proc.returncode:
                    raise RuntimeError(proc.stderr)
                issues = json.loads(proc.stdout)
                rendered = True
            elif backend == "cairosvg":
                rendered = render_with_cairosvg(svg_path, png_path, args.scale, bg)
            elif backend == "pillow-fallback":
                rendered = render_with_pillow_fallback(svg_path, png_path, args.scale, bg)
            else:
                rendered = render_with_cli(backend, svg_path, png_path, args.scale, bg)
        except Exception as exc:
            err_msg = str(exc)
            rendered = False

        if not rendered and backend == "browser":
            for alternative in ["cairosvg", "rsvg-convert", "resvg", "inkscape", "magick"]:
                try:
                    if alternative == "cairosvg":
                        rendered = render_with_cairosvg(svg_path, png_path, args.scale, bg)
                    elif shutil.which(alternative):
                        rendered = render_with_cli(alternative, svg_path, png_path, args.scale, bg)
                    if rendered:
                        used_backend = alternative
                        break
                except Exception as exc:
                    err_msg = str(exc)
        # Fallback to pillow if primary CLI failed unexpectedly
        if not rendered and backend != "pillow-fallback":
            try:
                if render_with_pillow_fallback(svg_path, png_path, args.scale, bg):
                    rendered = True
                    used_backend = "pillow-fallback"
            except Exception as exc:
                err_msg = f"{err_msg}; pillow-fallback: {exc}"

        check = inspect_png_header(png_path) if rendered else {"valid": False, "error": err_msg or "render failed"}
        if not check.get("valid"):
            ok_all = False
        results.append(
            {
                "svg": str(svg_path),
                "png": str(png_path),
                "backend": used_backend,
                "layout_issues": issues,
                "png_check": check,
            }
        )

    report = {
        "status": "completed" if ok_all else "partial_failure",
        "backend": ",".join(sorted({r["backend"] for r in results})),
        "rendered_count": sum(1 for r in results if r["png_check"].get("valid")),
        "total_svgs": len(unique_svgs),
        "rendered": results,
    }
    if args.report_out:
        rp = Path(args.report_out)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
