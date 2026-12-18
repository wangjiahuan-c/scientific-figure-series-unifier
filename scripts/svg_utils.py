#!/usr/bin/env python3
"""Shared pure-stdlib SVG geometry, CSS3 color, CSS cascade, and stage utilities.

Used by inspect_case.py, unify_series.py, render_previews.py, verify_series.py,
and build_gen_spec.py so every stage shares identical color parsing, transform
math, closed-<path> geometry, container/decorative classification, and stage
key canonicalization.
"""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"

STYLE_PROP_RE = re.compile(r"([a-zA-Z-]+)\s*:\s*([^;]+)")
NUM_RE = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
HEX_RE = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
PATH_TOKEN_RE = re.compile(r"[MLHVCSQTAZmlhvcsqtaz]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")

# Complete W3C CSS3 / SVG 1.1 named color table (148 entries)
CSS3_NAMED_COLORS: Dict[str, str] = {
    "aliceblue": "#F0F8FF", "antiquewhite": "#FAEBD7", "aqua": "#00FFFF", "aquamarine": "#7FFFD4",
    "azure": "#F0FFFF", "beige": "#F5F5DC", "bisque": "#FFE4C4", "black": "#000000",
    "blanchedalmond": "#FFEBCD", "blue": "#0000FF", "blueviolet": "#8A2BE2", "brown": "#A52A2A",
    "burlywood": "#DEB887", "cadetblue": "#5F9EA0", "chartreuse": "#7FFF00", "chocolate": "#D2691E",
    "coral": "#FF7F50", "cornflowerblue": "#6495ED", "cornsilk": "#FFF8DC", "crimson": "#DC143C",
    "cyan": "#00FFFF", "darkblue": "#00008B", "darkcyan": "#008B8B", "darkgoldenrod": "#B8860B",
    "darkgray": "#A9A9A9", "darkgreen": "#006400", "darkgrey": "#A9A9A9", "darkkhaki": "#BDB76B",
    "darkmagenta": "#8B008B", "darkolivegreen": "#556B2F", "darkorange": "#FF8C00", "darkorchid": "#9932CC",
    "darkred": "#8B0000", "darksalmon": "#E9967A", "darkseagreen": "#8FBC8F", "darkslateblue": "#483D8B",
    "darkslategray": "#2F4F4F", "darkslategrey": "#2F4F4F", "darkturquoise": "#00CED1", "darkviolet": "#9400D3",
    "deeppink": "#FF1493", "deepskyblue": "#00BFFF", "dimgray": "#696969", "dimgrey": "#696969",
    "dodgerblue": "#1E90FF", "firebrick": "#B22222", "floralwhite": "#FFFAF0", "forestgreen": "#228B22",
    "fuchsia": "#FF00FF", "gainsboro": "#DCDCDC", "ghostwhite": "#F8F8FF", "gold": "#FFD700",
    "goldenrod": "#DAA520", "gray": "#808080", "green": "#008000", "greenyellow": "#ADFF2F",
    "grey": "#808080", "honeydew": "#F0FFF0", "hotpink": "#FF69B4", "indianred": "#CD5C5C",
    "indigo": "#4B0082", "ivory": "#FFFFF0", "khaki": "#F0E68C", "lavender": "#E6E6FA",
    "lavenderblush": "#FFF0F5", "lawngreen": "#7CFC00", "lemonchiffon": "#FFFACD", "lightblue": "#ADD8E6",
    "lightcoral": "#F08080", "lightcyan": "#E0FFFF", "lightgoldenrodyellow": "#FAFAD2", "lightgray": "#D3D3D3",
    "lightgreen": "#90EE90", "lightgrey": "#D3D3D3", "lightpink": "#FFB6C1", "lightsalmon": "#FFA07A",
    "lightseagreen": "#20B2AA", "lightskyblue": "#87CEFA", "lightslategray": "#778899", "lightslategrey": "#778899",
    "lightsteelblue": "#B0C4DE", "lightyellow": "#FFFFE0", "lime": "#00FF00", "limegreen": "#32CD32",
    "linen": "#FAF0E6", "magenta": "#FF00FF", "maroon": "#800000", "mediumaquamarine": "#66CDAA",
    "mediumblue": "#0000CD", "mediumorchid": "#BA55D3", "mediumpurple": "#9370DB", "mediumseagreen": "#3CB371",
    "mediumslateblue": "#7B68EE", "mediumspringgreen": "#00FA9A", "mediumturquoise": "#48D1CC",
    "mediumvioletred": "#C71585", "midnightblue": "#191970", "mintcream": "#F5FFFA", "mistyrose": "#FFE4E1",
    "moccasin": "#FFE4B5", "navajowhite": "#FFDEAD", "navy": "#000080", "oldlace": "#FDF5E6",
    "olive": "#808000", "olivedrab": "#6B8E23", "orange": "#FFA500", "orangered": "#FF4500",
    "orchid": "#DA70D6", "palegoldenrod": "#EEE8AA", "palegreen": "#98FB98", "paleturquoise": "#AFEEEE",
    "palevioletred": "#DB7093", "papayawhip": "#FFEFD5", "peachpuff": "#FFDAB9", "peru": "#CD853F",
    "pink": "#FFC0CB", "plum": "#DDA0DD", "powderblue": "#B0E0E6", "purple": "#800080",
    "rebeccapurple": "#663399", "red": "#FF0000", "rosybrown": "#BC8F8F", "royalblue": "#4169E1",
    "saddlebrown": "#8B4513", "salmon": "#FA8072", "sandybrown": "#F4A460", "seagreen": "#2E8B57",
    "seashell": "#FFF5EE", "sienna": "#A0522D", "silver": "#C0C0C0", "skyblue": "#87CEEB",
    "slateblue": "#6A5ACD", "slategray": "#708090", "slategrey": "#708090", "snow": "#FFFAFA",
    "springgreen": "#00FF7F", "steelblue": "#4682B4", "tan": "#D2B48C", "teal": "#008080",
    "thistle": "#D8BFD8", "tomato": "#FF6347", "turquoise": "#40E0D0", "violet": "#EE82EE",
    "wheat": "#F5DEB3", "white": "#FFFFFF", "whitesmoke": "#F5F5F5", "yellow": "#FFFF00",
    "yellowgreen": "#9ACD32",
}

CONTAINER_TOKENS = (
    "container", "swimlane", "lane", "group-frame", "group_frame", "group-box", "group_box",
    "zone", "section-frame", "section_frame", "panel-frame", "panel_frame", "phase-box",
    "phase_box", "cluster", "subdiagram", "backdrop-box", "wrapper-box", "frame",
)
DECOR_TOKENS = ("decor", "badge", "swatch", "legend-dot", "legend_dot", "bullet", "ornament", "accent-dot")
ARROWHEAD_TOKENS = ("arrowhead", "arrow-head", "arrow_head", "marker-head", "tip")
ICON_TOKENS = (
    "icon", "asset", "glyph", "symbol", "picto", "pictogram", "sketch", "badge-icon",
    "placeholder-icon", "placeholder_icon",
)
STAGE_PREFIX_RE = re.compile(
    r"^\s*(?:"
    r"(?:step|stage|phase|part|module|proc(?:ess)?)\s*(?:[0-9]+|[ivxlcdm]+|[a-z])\s*[:.\-–—、)）]\s*"
    r"|(?:步骤|阶段|流程|环节)\s*(?:[0-9]+|[一二三四五六七八九十]+)\s*[:：.\-–—、)）]?\s*"
    r"|(?:\(?[0-9]+[.)）]|[(（][a-zA-Z0-9][)）]|[a-zA-Z][.)）]|[①②③④⑤⑥⑦⑧⑨⑩])\s*"
    r")",
    re.IGNORECASE,
)


def qtag(name: str) -> str:
    return f"{{{SVG_NS}}}{name}"


def local_tag(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


def parse_number(value: Optional[str]) -> Optional[float]:
    if value is None:
        return None
    m = NUM_RE.search(str(value).strip())
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def fmt_num(val: float) -> str:
    if abs(val - round(val)) < 1e-6:
        return str(int(round(val)))
    return f"{val:.2f}".rstrip("0").rstrip(".")


def parse_inline_style(style_str: Optional[str]) -> Dict[str, str]:
    if not style_str:
        return {}
    out: Dict[str, str] = {}
    for k, v in STYLE_PROP_RE.findall(style_str):
        val = re.sub(r"\s*!important\s*$", "", v.strip(), flags=re.I)
        out[k.strip().lower()] = val
    return out


def serialize_inline_style(props: Dict[str, str]) -> str:
    return "; ".join(f"{k}: {v}" for k, v in props.items() if v is not None and str(v).strip() != "")


def get_effective_prop(elem: ET.Element, prop: str) -> Optional[str]:
    st = parse_inline_style(elem.get("style"))
    if prop in st:
        return st[prop]
    return elem.get(prop)


def set_visual_prop(elem: ET.Element, prop: str, value: str) -> None:
    """Update presentation attribute and keep inline style consistent."""
    elem.set(prop, value)
    if elem.get("style"):
        st = parse_inline_style(elem.get("style"))
        if prop in st:
            st[prop] = value
            serialized = serialize_inline_style(st)
            if serialized:
                elem.set("style", serialized)
            else:
                elem.attrib.pop("style", None)


def norm_key(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[_-]+", " ", text or "")).strip().lower()


def strip_stage_prefix(text: str) -> str:
    cur = (text or "").strip()
    for _ in range(3):
        nxt = STAGE_PREFIX_RE.sub("", cur).strip()
        if nxt == cur or not nxt:
            break
        cur = nxt
    return cur


def canonical_stage_keys(text: str) -> List[str]:
    """Generate ordered normalized stage-matching keys from a potentially numbered/bilingual label.

    Examples:
      'Step 1: 样本前处理' -> ['样本前处理', 'step 1: 样本前处理']
      '3. 酶标仪检测 (Plate Reader)' -> ['酶标仪检测', 'plate reader', '酶标仪检测 (plate reader)', ...]
      'Step 2: 恒温孵育 Incubation' -> ['恒温孵育', 'incubation', '恒温孵育 incubation', ...]
    """
    raw = re.sub(r"\s+", " ", (text or "").strip())
    if not raw:
        return []
    stripped = strip_stage_prefix(raw)
    cands: List[str] = []

    def add(s: str) -> None:
        k = norm_key(s)
        if k and k not in cands:
            cands.append(k)

    # Extract parenthetical bilingual segments: "A (B)" or "A（B）"
    m_par = re.match(r"^(.+?)\s*[（(]([^()（）]+)[)）]\s*$", stripped)
    if m_par:
        left, right = m_par.group(1).strip(), m_par.group(2).strip()
        add(left)
        add(right)

    # Extract slash / pipe separated bilingual segments: "A / B"
    if re.search(r"\s*[/|｜]\s*", stripped):
        for seg in re.split(r"\s*[/|｜]\s*", stripped):
            if seg.strip():
                add(seg.strip())

    # Extract CJK + Latin bilingual split (e.g. "恒温孵育 Incubation" or "Sample Prep 样本前处理")
    cjk_part = "".join(re.findall(r"[\u4e00-\u9fff]+", stripped)).strip()
    latin_part = re.sub(r"[\u4e00-\u9fff（）()]+", " ", stripped).strip()
    latin_part = re.sub(r"\s+", " ", latin_part).strip(" -–—:/|")
    if cjk_part and len(latin_part) >= 3 and re.search(r"[A-Za-z]{2,}", latin_part):
        add(cjk_part)
        add(latin_part)

    add(stripped)
    add(raw)
    return cands


def primary_stage_key(text: str) -> str:
    keys = canonical_stage_keys(text)
    return keys[0] if keys else ""


def slugify(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "_", (text or "").strip())
    s = re.sub(r"_+", "_", s).strip("_")
    return s or "item"


def _hsl_to_rgb(h: float, s: float, l: float) -> Tuple[int, int, int]:
    h = (h % 360.0) / 360.0
    s = max(0.0, min(1.0, s))
    l = max(0.0, min(1.0, l))
    if s == 0.0:
        v = int(round(l * 255))
        return (v, v, v)
    q = l * (1.0 + s) if l < 0.5 else l + s - l * s
    p = 2.0 * l - q

    def hue2rgb(t: float) -> float:
        t = t % 1.0
        if t < 1.0 / 6.0:
            return p + (q - p) * 6.0 * t
        if t < 0.5:
            return q
        if t < 2.0 / 3.0:
            return p + (q - p) * (2.0 / 3.0 - t) * 6.0
        return p

    return (
        int(round(hue2rgb(h + 1.0 / 3.0) * 255)),
        int(round(hue2rgb(h) * 255)),
        int(round(hue2rgb(h - 1.0 / 3.0) * 255)),
    )


def normalize_hex_color(color: Optional[str]) -> Optional[str]:
    if not isinstance(color, str) or not color.strip():
        return None
    c = color.strip()
    cl = c.lower()
    if cl in ("none", "transparent", "inherit", "currentcolor"):
        return cl
    if cl.startswith("url("):
        return c
    if cl in CSS3_NAMED_COLORS:
        return CSS3_NAMED_COLORS[cl]
    m = HEX_RE.match(c)
    if m:
        h = m.group(1)
        if len(h) in (3, 4):
            return "#" + "".join(ch * 2 for ch in h[:3]).upper()
        return "#" + h[:6].upper()
    rgb_m = re.match(
        r"rgba?\(\s*([-+]?[\d.]+%?)\s*[,\s]\s*([-+]?[\d.]+%?)\s*[,\s]\s*([-+]?[\d.]+%?)",
        c,
        re.I,
    )
    if rgb_m:
        vals = []
        for idx in (1, 2, 3):
            tok = rgb_m.group(idx)
            v = float(tok[:-1]) * 2.55 if tok.endswith("%") else float(tok)
            vals.append(min(255, max(0, int(round(v)))))
        return f"#{vals[0]:02X}{vals[1]:02X}{vals[2]:02X}"
    hsl_m = re.match(
        r"hsla?\(\s*([-+]?[\d.]+)(?:deg)?\s*[,\s]\s*([-+]?[\d.]+)%\s*[,\s]\s*([-+]?[\d.]+)%",
        c,
        re.I,
    )
    if hsl_m:
        r, g, b = _hsl_to_rgb(float(hsl_m.group(1)), float(hsl_m.group(2)) / 100.0, float(hsl_m.group(3)) / 100.0)
        return f"#{r:02X}{g:02X}{b:02X}"
    return c


def hex_to_rgb(hex_color: str) -> Optional[Tuple[int, int, int]]:
    norm = normalize_hex_color(hex_color)
    if not norm or not norm.startswith("#") or len(norm) != 7:
        return None
    try:
        return int(norm[1:3], 16), int(norm[3:5], 16), int(norm[5:7], 16)
    except ValueError:
        return None


def parse_color_rgba(val: Optional[str], opacity: float = 1.0) -> Optional[Tuple[int, int, int, int]]:
    if not val:
        return None
    v = val.strip().lower()
    if v in ("none", "transparent") or v.startswith("url("):
        return None
    alpha = max(0, min(255, int(round(255 * opacity))))
    if HEX_RE.fullmatch(v) and len(v) in (5, 9):
        channel = v[-1] * 2 if len(v) == 5 else v[-2:]
        alpha = round(alpha * int(channel, 16) / 255)
    rgba_m = re.match(
        r"rgba\(\s*([-+]?[\d.]+%?)\s*,\s*([-+]?[\d.]+%?)\s*,\s*([-+]?[\d.]+%?)\s*,\s*([-+]?[\d.]+)\s*\)",
        v,
    )
    if rgba_m:
        rgb = hex_to_rgb(v)
        if rgb:
            a = float(rgba_m.group(4))
            return (rgb[0], rgb[1], rgb[2], max(0, min(255, int(round(255 * a * opacity)))))
    rgb = hex_to_rgb(v)
    if rgb:
        return (rgb[0], rgb[1], rgb[2], alpha)
    return None


def relative_luminance(hex_color: str) -> Optional[float]:
    rgb = hex_to_rgb(hex_color)
    if rgb is None:
        return None

    def channel(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast_ratio(c1: str, c2: str) -> float:
    l1 = relative_luminance(c1)
    l2 = relative_luminance(c2)
    if l1 is None or l2 is None:
        return 7.0
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def choose_readable_text(bg_fill: str, preferred_text: str) -> str:
    if bg_fill in ("none", "transparent"):
        return preferred_text
    if contrast_ratio(bg_fill, preferred_text) >= 4.0:
        return preferred_text
    dark_cand = "#1F2937"
    light_cand = "#FFFFFF"
    return dark_cand if contrast_ratio(bg_fill, dark_cand) >= contrast_ratio(bg_fill, light_cand) else light_cand


def parse_viewbox(root: ET.Element) -> Tuple[float, float, float, float]:
    vb = root.get("viewBox") or root.get("viewbox")
    if vb:
        nums = [float(x) for x in NUM_RE.findall(vb)]
        if len(nums) == 4 and nums[2] > 0 and nums[3] > 0:
            return nums[0], nums[1], nums[2], nums[3]
    w = parse_number(root.get("width")) or 800.0
    h = parse_number(root.get("height")) or 400.0
    return 0.0, 0.0, w, h


def build_parent_map(root: ET.Element) -> Dict[ET.Element, ET.Element]:
    return {child: parent for parent in root.iter() for child in parent}


# --- 2D Affine Transform Stack ---

Matrix = Tuple[float, float, float, float, float, float]


def compose_matrix(a: Matrix, b: Matrix) -> Matrix:
    a0, a1, a2, a3, a4, a5 = a
    b0, b1, b2, b3, b4, b5 = b
    return (
        a0 * b0 + a2 * b1,
        a1 * b0 + a3 * b1,
        a0 * b2 + a2 * b3,
        a1 * b2 + a3 * b3,
        a0 * b4 + a2 * b5 + a4,
        a1 * b4 + a3 * b5 + a5,
    )


def parse_transform_list(tf: Optional[str]) -> Matrix:
    total: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    if not tf:
        return total
    for op, arg_str in re.findall(r"([A-Za-z]+)\s*\(([^)]*)\)", tf):
        vals = [float(x) for x in NUM_RE.findall(arg_str)]
        if not vals:
            continue
        opl = op.lower()
        if opl == "matrix" and len(vals) >= 6:
            m: Matrix = (vals[0], vals[1], vals[2], vals[3], vals[4], vals[5])
        elif opl == "translate":
            m = (1.0, 0.0, 0.0, 1.0, vals[0], vals[1] if len(vals) > 1 else 0.0)
        elif opl == "scale":
            sx = vals[0]
            sy = vals[1] if len(vals) > 1 else sx
            m = (sx, 0.0, 0.0, sy, 0.0, 0.0)
        elif opl == "rotate":
            ang = math.radians(vals[0])
            cx = vals[1] if len(vals) > 1 else 0.0
            cy = vals[2] if len(vals) > 2 else 0.0
            co, si = math.cos(ang), math.sin(ang)
            m = (co, si, -si, co, cx * (1.0 - co) + si * cy, cy * (1.0 - co) - si * cx)
        elif opl == "skewx":
            m = (1.0, 0.0, math.tan(math.radians(vals[0])), 1.0, 0.0, 0.0)
        elif opl == "skewy":
            m = (1.0, math.tan(math.radians(vals[0])), 0.0, 1.0, 0.0, 0.0)
        else:
            continue
        total = compose_matrix(total, m)
    return total


def world_matrix(elem: ET.Element, parent_map: Dict[ET.Element, ET.Element]) -> Matrix:
    chain: List[ET.Element] = []
    cur: Optional[ET.Element] = elem
    while cur is not None:
        chain.append(cur)
        cur = parent_map.get(cur)
    total: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    for node in reversed(chain):
        tf = node.get("transform")
        if tf:
            total = compose_matrix(total, parse_transform_list(tf))
    return total


def apply_matrix(m: Matrix, x: float, y: float) -> Tuple[float, float]:
    a, b, c, d, e, f = m
    return (a * x + c * y + e, b * x + d * y + f)


def world_box(m: Matrix, box: Tuple[float, float, float, float]) -> Tuple[float, float, float, float]:
    x, y, w, h = box
    corners = [apply_matrix(m, px, py) for px in (x, x + w) for py in (y, y + h)]
    xs = [p[0] for p in corners]
    ys = [p[1] for p in corners]
    return (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))


# --- SVG <path> Geometry & Bounding Box ---

def parse_path_geometry(d: str) -> Dict[str, Any]:
    """Parse SVG path 'd' attribute into sampled subpaths, closed flag, and bounding box."""
    tokens = PATH_TOKEN_RE.findall(d or "")
    subpaths: List[Tuple[List[Tuple[float, float]], bool]] = []
    cur_pts: List[Tuple[float, float]] = []
    cx, cy = 0.0, 0.0
    sx, sy = 0.0, 0.0
    last_ctrl_x, last_ctrl_y = 0.0, 0.0
    prev_cmd = ""
    cmd = ""
    i = 0

    def flush(closed: bool) -> None:
        nonlocal cur_pts
        if cur_pts:
            if not closed and len(cur_pts) >= 3:
                if math.hypot(cur_pts[0][0] - cur_pts[-1][0], cur_pts[0][1] - cur_pts[-1][1]) <= 1.5:
                    closed = True
            subpaths.append((cur_pts, closed))
        cur_pts = []

    while i < len(tokens):
        tok = tokens[i]
        if len(tok) == 1 and tok.isalpha():
            cmd = tok
            i += 1
            if cmd in ("Z", "z"):
                cx, cy = sx, sy
                flush(True)
                prev_cmd = cmd
            continue

        try:
            if cmd in ("M", "m") and i + 1 < len(tokens):
                flush(False)
                nx, ny = float(tokens[i]), float(tokens[i + 1])
                cx, cy = (nx, ny) if cmd == "M" else (cx + nx, cy + ny)
                sx, sy = cx, cy
                cur_pts.append((cx, cy))
                prev_cmd = cmd
                cmd = "L" if cmd == "M" else "l"
                i += 2
            elif cmd in ("L", "l") and i + 1 < len(tokens):
                nx, ny = float(tokens[i]), float(tokens[i + 1])
                cx, cy = (nx, ny) if cmd == "L" else (cx + nx, cy + ny)
                cur_pts.append((cx, cy))
                prev_cmd = cmd
                i += 2
            elif cmd in ("H", "h"):
                nx = float(tokens[i])
                cx = nx if cmd == "H" else cx + nx
                cur_pts.append((cx, cy))
                prev_cmd = cmd
                i += 1
            elif cmd in ("V", "v"):
                ny = float(tokens[i])
                cy = ny if cmd == "V" else cy + ny
                cur_pts.append((cx, cy))
                prev_cmd = cmd
                i += 1
            elif cmd in ("C", "c") and i + 5 < len(tokens):
                vals = [float(tokens[i + k]) for k in range(6)]
                x0, y0 = cx, cy
                if cmd == "c":
                    x1, y1, x2, y2, x3, y3 = x0 + vals[0], y0 + vals[1], x0 + vals[2], y0 + vals[3], x0 + vals[4], y0 + vals[5]
                else:
                    x1, y1, x2, y2, x3, y3 = vals
                for step in range(1, 9):
                    t = step / 8.0
                    mt = 1.0 - t
                    cur_pts.append((
                        mt**3 * x0 + 3 * mt**2 * t * x1 + 3 * mt * t**2 * x2 + t**3 * x3,
                        mt**3 * y0 + 3 * mt**2 * t * y1 + 3 * mt * t**2 * y2 + t**3 * y3,
                    ))
                last_ctrl_x, last_ctrl_y = x2, y2
                cx, cy = x3, y3
                prev_cmd = cmd
                i += 6
            elif cmd in ("S", "s") and i + 3 < len(tokens):
                vals = [float(tokens[i + k]) for k in range(4)]
                x0, y0 = cx, cy
                if prev_cmd in ("C", "c", "S", "s"):
                    x1, y1 = 2 * x0 - last_ctrl_x, 2 * y0 - last_ctrl_y
                else:
                    x1, y1 = x0, y0
                if cmd == "s":
                    x2, y2, x3, y3 = x0 + vals[0], y0 + vals[1], x0 + vals[2], y0 + vals[3]
                else:
                    x2, y2, x3, y3 = vals
                for step in range(1, 9):
                    t = step / 8.0
                    mt = 1.0 - t
                    cur_pts.append((
                        mt**3 * x0 + 3 * mt**2 * t * x1 + 3 * mt * t**2 * x2 + t**3 * x3,
                        mt**3 * y0 + 3 * mt**2 * t * y1 + 3 * mt * t**2 * y2 + t**3 * y3,
                    ))
                last_ctrl_x, last_ctrl_y = x2, y2
                cx, cy = x3, y3
                prev_cmd = cmd
                i += 4
            elif cmd in ("Q", "q") and i + 3 < len(tokens):
                vals = [float(tokens[i + k]) for k in range(4)]
                x0, y0 = cx, cy
                if cmd == "q":
                    x1, y1, x2, y2 = x0 + vals[0], y0 + vals[1], x0 + vals[2], y0 + vals[3]
                else:
                    x1, y1, x2, y2 = vals
                for step in range(1, 7):
                    t = step / 6.0
                    mt = 1.0 - t
                    cur_pts.append((
                        mt**2 * x0 + 2 * mt * t * x1 + t**2 * x2,
                        mt**2 * y0 + 2 * mt * t * y1 + t**2 * y2,
                    ))
                last_ctrl_x, last_ctrl_y = x1, y1
                cx, cy = x2, y2
                prev_cmd = cmd
                i += 4
            elif cmd in ("T", "t") and i + 1 < len(tokens):
                x0, y0 = cx, cy
                if prev_cmd in ("Q", "q", "T", "t"):
                    x1, y1 = 2 * x0 - last_ctrl_x, 2 * y0 - last_ctrl_y
                else:
                    x1, y1 = x0, y0
                nx, ny = float(tokens[i]), float(tokens[i + 1])
                x2, y2 = (nx, ny) if cmd == "T" else (x0 + nx, y0 + ny)
                for step in range(1, 7):
                    t = step / 6.0
                    mt = 1.0 - t
                    cur_pts.append((
                        mt**2 * x0 + 2 * mt * t * x1 + t**2 * x2,
                        mt**2 * y0 + 2 * mt * t * y1 + t**2 * y2,
                    ))
                last_ctrl_x, last_ctrl_y = x1, y1
                cx, cy = x2, y2
                prev_cmd = cmd
                i += 2
            elif cmd in ("A", "a") and i + 6 < len(tokens):
                rx_a = abs(float(tokens[i]))
                ry_a = abs(float(tokens[i + 1]))
                sweep = float(tokens[i + 4])
                ex = float(tokens[i + 5]) if cmd == "A" else cx + float(tokens[i + 5])
                ey = float(tokens[i + 6]) if cmd == "A" else cy + float(tokens[i + 6])
                mx, my = (cx + ex) / 2.0, (cy + ey) / 2.0
                dx, dy = ex - cx, ey - cy
                chord = math.hypot(dx, dy)
                if chord > 1e-4:
                    nx_v, ny_v = -dy / chord, dx / chord
                    bulge = min(max(rx_a, ry_a), chord * 0.65) * (-1.0 if sweep else 1.0)
                    cpx, cpy = mx + nx_v * bulge, my + ny_v * bulge
                    for step in range(1, 7):
                        t = step / 6.0
                        mt = 1.0 - t
                        cur_pts.append((
                            mt**2 * cx + 2 * mt * t * cpx + t**2 * ex,
                            mt**2 * cy + 2 * mt * t * cpy + t**2 * ey,
                        ))
                else:
                    cur_pts.append((ex, ey))
                cx, cy = ex, ey
                prev_cmd = cmd
                i += 7
            else:
                i += 1
        except (ValueError, IndexError):
            i += 1
    flush(False)

    all_pts = [pt for pts, _ in subpaths for pt in pts]
    if not all_pts:
        return {"subpaths": [], "bbox": None, "is_closed": False}
    xs = [p[0] for p in all_pts]
    ys = [p[1] for p in all_pts]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    is_closed = any(closed for _, closed in subpaths) and w > 1.0 and h > 1.0
    return {
        "subpaths": subpaths,
        "bbox": (min(xs), min(ys), w, h),
        "is_closed": is_closed,
    }


def get_shape_bbox(elem: ET.Element) -> Optional[Tuple[float, float, float, float]]:
    tag = local_tag(elem.tag)
    if tag == "rect":
        x = parse_number(elem.get("x")) or 0.0
        y = parse_number(elem.get("y")) or 0.0
        w = parse_number(elem.get("width")) or 0.0
        h = parse_number(elem.get("height")) or 0.0
        if w > 0 and h > 0:
            return (x, y, w, h)
    elif tag == "circle":
        cx = parse_number(elem.get("cx", "0"))
        cy = parse_number(elem.get("cy", "0"))
        r = parse_number(elem.get("r"))
        if cx is not None and cy is not None and r is not None and r > 0:
            return (cx - r, cy - r, 2 * r, 2 * r)
    elif tag == "ellipse":
        cx = parse_number(elem.get("cx", "0"))
        cy = parse_number(elem.get("cy", "0"))
        rx = parse_number(elem.get("rx"))
        ry = parse_number(elem.get("ry"))
        if None not in (cx, cy, rx, ry) and rx > 0 and ry > 0:
            return (cx - rx, cy - ry, 2 * rx, 2 * ry)
    elif tag == "polygon":
        pts = [float(v) for v in NUM_RE.findall(elem.get("points") or "")]
        if len(pts) >= 6:
            xs, ys = pts[0::2], pts[1::2]
            w, h = max(xs) - min(xs), max(ys) - min(ys)
            if w > 0 and h > 0:
                return (min(xs), min(ys), w, h)
    elif tag == "path":
        geom = parse_path_geometry(elem.get("d") or "")
        bbox = geom["bbox"]
        if bbox and bbox[2] > 0 and bbox[3] > 0:
            return bbox
    return None


def is_closed_filled_path(elem: ET.Element) -> bool:
    """Return True if <path> represents a closed filled node shape rather than an open connector."""
    if local_tag(elem.tag) != "path":
        return False
    if elem.get("marker-end") or elem.get("marker-start") or elem.get("marker-mid"):
        return False
    cls_low = ((elem.get("class") or "") + " " + (elem.get("id") or "")).lower()
    if any(k in cls_low for k in ("arrow", "edge", "connector", "link", "flow")):
        return False
    fill_val = (get_effective_prop(elem, "fill") or "").strip().lower()
    if fill_val in ("none", "transparent"):
        return False
    geom = parse_path_geometry(elem.get("d") or "")
    if not geom["is_closed"] or geom["bbox"] is None:
        return False
    _, _, w, h = geom["bbox"]
    return w >= 12.0 and h >= 12.0


def is_background_rect(elem: ET.Element, vb_w: float, vb_h: float) -> bool:
    if local_tag(elem.tag) != "rect":
        return False
    cls = (elem.get("class") or "").lower()
    eid = (elem.get("id") or "").lower()
    if any(tok in cls or tok in eid for tok in ("background", "canvas-bg", "bg-rect", "backdrop")):
        return True
    if elem.get("width", "").strip() == "100%" and elem.get("height", "").strip() == "100%":
        return True
    w = parse_number(elem.get("width"))
    h = parse_number(elem.get("height"))
    if w is not None and h is not None and vb_w > 0 and vb_h > 0:
        if w >= 0.85 * vb_w and h >= 0.85 * vb_h:
            return True
    return False


# --- CSS <style> Specificity-Ordered Inline Resolver ---

def _match_simple_selector(elem: ET.Element, simple: str) -> bool:
    s = simple.strip()
    if not s or s == "*":
        return True
    # Strip pseudo-classes like :hover
    s = re.sub(r":[a-zA-Z0-9_-]+(?:\([^)]*\))?", "", s)
    if not s:
        return False
    tag_m = re.match(r"^([a-zA-Z_][\w-]*)", s)
    if tag_m and tag_m.group(1).lower() != local_tag(elem.tag).lower():
        return False
    for id_name in re.findall(r"#([\w-]+)", s):
        if elem.get("id") != id_name:
            return False
    el_classes = set((elem.get("class") or "").split())
    for cls_name in re.findall(r"\.([\w-]+)", s):
        if cls_name not in el_classes:
            return False
    return True


def _selector_specificity(parts: List[str]) -> Tuple[int, int, int]:
    ids = sum(len(re.findall(r"#[\w-]+", p)) for p in parts)
    clss = sum(len(re.findall(r"\.[\w-]+", p)) for p in parts)
    tags = sum(1 for p in parts if re.match(r"^[a-zA-Z_][\w-]*", p))
    return (ids, clss, tags)


def _match_selector_chain(elem: ET.Element, parts: List[str], parent_map: Dict[ET.Element, ET.Element]) -> bool:
    if not parts or not _match_simple_selector(elem, parts[-1]):
        return False
    if len(parts) == 1:
        return True
    idx = len(parts) - 2
    cur = parent_map.get(elem)
    while cur is not None and idx >= 0:
        if _match_simple_selector(cur, parts[idx]):
            idx -= 1
        cur = parent_map.get(cur)
    return idx < 0


def resolve_css_styles(root: ET.Element) -> None:
    """Resolve embedded <style> CSS rules onto matched elements' inline style.

    Preserves exact CSS computed styles (including decorative shapes, containers,
    and icons) in specificity order without overwriting existing inline styles,
    so non-unified shapes never lose their fills and turn pure black.
    """
    parent_map = build_parent_map(root)
    parsed_rules: List[Tuple[Tuple[int, int, int, int], List[str], Dict[str, str]]] = []
    order = 0
    for el in root.iter():
        if local_tag(el.tag) != "style" or not el.text:
            continue
        css_clean = re.sub(r"/\*.*?\*/", "", el.text, flags=re.S)
        for sel_group, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css_clean):
            props = parse_inline_style(body)
            if not props:
                continue
            for sel in sel_group.split(","):
                sel_s = sel.strip()
                if not sel_s or sel_s.startswith("@"):
                    continue
                # Support descendant and child combinators
                parts = [p for p in re.split(r"[\s>]+", sel_s) if p]
                if not parts:
                    continue
                spec = _selector_specificity(parts)
                order += 1
                parsed_rules.append(((spec[0], spec[1], spec[2], order), parts, props))

    parsed_rules.sort(key=lambda r: r[0])

    for elem in root.iter():
        tag = local_tag(elem.tag)
        if tag in ("style", "defs", "metadata", "title", "desc"):
            continue
        computed: Dict[str, str] = {}
        for _, parts, props in parsed_rules:
            if _match_selector_chain(elem, parts, parent_map):
                computed.update(props)
        parent = parent_map.get(elem)
        if parent is not None:
            for key in ("marker-start", "marker-end"):
                if key not in computed and key not in elem.attrib:
                    inherited = get_effective_prop(parent, key)
                    if inherited:
                        computed[key] = inherited
        if computed:
            existing_inline = parse_inline_style(elem.get("style"))
            computed.update(existing_inline)
            elem.set("style", serialize_inline_style(computed))


def is_visible(el: ET.Element, parent_map: Dict[ET.Element, ET.Element]) -> bool:
    cur: Optional[ET.Element] = el
    while cur is not None:
        if get_effective_prop(cur, "display") == "none" or get_effective_prop(cur, "visibility") in ("hidden", "collapse"):
            return False
        op = parse_number(get_effective_prop(cur, "opacity"))
        if op is not None and op <= 0.0:
            return False
        cur = parent_map.get(cur)
    return True


NON_DRAW_TAGS = {"title", "desc", "metadata", "defs"}
NON_CONNECTOR_WORDS = {
    "scalebar", "axis", "axes", "xaxis", "yaxis", "tick", "ticks",
    "grid", "gridline", "gridlines", "divider", "separator", "underline",
    "crosshair", "whisker", "errorbar", "ruler",
}


def is_identity_transform(transform_str: Optional[str]) -> bool:
    if not transform_str or not transform_str.strip():
        return True
    mat = parse_transform_list(transform_str)
    return all(abs(a - b) <= 1e-6 for a, b in zip(mat, (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)))


def unwrap_marker_shape(marker: ET.Element, max_depth: int = 8) -> Optional[Tuple[ET.Element, List[ET.Element]]]:
    """Return the sole drawable child inside a <marker>, skipping metadata and identity <g> wrappers."""
    cur = marker
    ancestors: List[ET.Element] = [marker]
    for _ in range(max_depth):
        drawable = [ch for ch in cur if local_tag(ch.tag) not in NON_DRAW_TAGS]
        if len(drawable) != 1:
            return None
        ch = drawable[0]
        if not is_visible(ch, {ch: cur}) or not is_identity_transform(ch.get("transform")):
            return None
        if local_tag(ch.tag) == "g":
            ancestors.append(ch)
            cur = ch
            continue
        return ch, ancestors
    return None


def _effective_inherited_prop(elem: ET.Element, ancestors: Sequence[ET.Element], prop: str) -> Optional[str]:
    val = get_effective_prop(elem, prop)
    if val is not None and val.strip().lower() != "inherit":
        return val
    for anc in reversed(ancestors):
        val = get_effective_prop(anc, prop)
        if val is not None and val.strip().lower() != "inherit":
            return val
    return None


def arrow_marker_orients(root: ET.Element) -> Dict[str, str]:
    """Map simple forward-triangle marker IDs to their orient ('auto' or 'auto-start-reverse')."""
    orients: Dict[str, str] = {}
    for marker in root.iter():
        mid = marker.get("id")
        orient = (marker.get("orient") or "").strip()
        if local_tag(marker.tag) != "marker" or not mid or orient not in ("auto", "auto-start-reverse"):
            continue
        unwrapped = unwrap_marker_shape(marker)
        if unwrapped is None:
            continue
        shape, ancestors = unwrapped
        fill_val = (_effective_inherited_prop(shape, ancestors, "fill") or "").strip().lower()
        if fill_val in ("none", "transparent"):
            continue
        fill_op = parse_number(_effective_inherited_prop(shape, ancestors, "fill-opacity"))
        if fill_op is not None and fill_op <= 0.0:
            continue
        if local_tag(shape.tag) == "path":
            parts = parse_path_geometry(shape.get("d", ""))["subpaths"]
            if len(parts) != 1:
                continue
            points = parts[0][0]
        elif local_tag(shape.tag) == "polygon":
            nums = [float(x) for x in NUM_RE.findall(shape.get("points", ""))]
            points = list(zip(nums[::2], nums[1::2]))
        else:
            continue
        if len(points) >= 2 and abs(points[-1][0] - points[0][0]) <= 1e-6 and abs(points[-1][1] - points[0][1]) <= 1e-6:
            points = points[:-1]
        if len(points) == 3:
            a, b, tip = sorted(points)
            if abs(a[0] - b[0]) <= 1e-6 and a[0] < tip[0] and a[1] < tip[1] < b[1]:
                orients[mid] = orient
    return orients


def arrow_marker_ids(root: ET.Element) -> Set[str]:
    """Only normalize simple forward triangles. Preserve bars, dots and custom markers."""
    return set(arrow_marker_orients(root))


def marker_url_id(elem: ET.Element, key: str) -> Optional[str]:
    value = (get_effective_prop(elem, key) or "").strip()
    match = re.fullmatch(r"""url\(\s*['"]?#([^'")\s]+)['"]?\s*\)""", value, re.I)
    return match.group(1) if match else None


def marker_kind(
    elem: ET.Element,
    key: str,
    arrows: Set[str],
    orients: Optional[Dict[str, str]] = None,
) -> str:
    value = (get_effective_prop(elem, key) or "").strip()
    if value.lower() == "none":
        return "none"
    mid = marker_url_id(elem, key)
    if mid and mid in arrows:
        if key == "marker-start" and orients is not None and orients.get(mid) == "auto":
            return "arrow-auto"
        return "arrow"
    return value


def inherited_prop(el: ET.Element, parents: Dict[ET.Element, ET.Element], key: str) -> Optional[str]:
    while el is not None:
        val = get_effective_prop(el, key)
        if val and val.strip().lower() not in ("inherit", "unset"):
            return val.strip()
        el = parents.get(el)
    return None


def paint_visible(el, parents, key: str) -> bool:
    val = (inherited_prop(el, parents, key) or ("black" if key == "fill" else "none")).lower()
    opacity = parse_number(inherited_prop(el, parents, key + "-opacity"))
    if val in ("none", "transparent") or (opacity is not None and opacity <= 0):
        return False
    rgba = parse_color_rgba(val)
    return rgba is None or rgba[3] > 0


def is_stroke_visible(el: ET.Element, parent_map: Dict[ET.Element, ET.Element]) -> bool:
    width = parse_number(inherited_prop(el, parent_map, "stroke-width"))
    return (is_visible(el, parent_map) and (width is None or width > 0)
            and paint_visible(el, parent_map, "stroke"))


def _has_non_connector_tokens(el: ET.Element, allow_bare_scale_id: bool) -> bool:
    eid = (el.get("id") or "").strip().lower()
    raw = " ".join([el.get("class") or "", eid, el.get("data-role") or "", el.get("data-series-role") or ""]).lower()
    words = {w for w in re.split(r"[^a-z0-9]+", raw) if w}
    if words & NON_CONNECTOR_WORDS:
        return True
    if "scale" in words and ("bar" in words or "rule" in words or (allow_bare_scale_id and eid in ("scale", "scalebar", "scale-bar", "scale_bar"))):
        return True
    if "error" in words and "bar" in words:
        return True
    return False


def is_non_connector_line(el: ET.Element, parent_map: Dict[ET.Element, ET.Element]) -> bool:
    """Detect scale bars, axes, ticks, gridlines, and dividers that must never get arrows."""
    if _has_non_connector_tokens(el, allow_bare_scale_id=True):
        return True
    parent = parent_map.get(el)
    if parent is not None and local_tag(parent.tag) == "g" and _has_non_connector_tokens(parent, allow_bare_scale_id=False):
        return True
    return False


def connector_world_endpoints(el: ET.Element, parent_map: Dict[ET.Element, ET.Element]) -> List[Tuple[Tuple[float, float], Tuple[float, float]]]:
    tag = local_tag(el.tag)
    if tag == "path":
        paths = [pts for pts, _ in parse_path_geometry(el.get("d", ""))["subpaths"]]
    elif tag == "polyline":
        nums = [float(n) for n in NUM_RE.findall(el.get("points", ""))]
        paths = [list(zip(nums[::2], nums[1::2]))]
    else:
        paths = [[(parse_number(el.get("x" + i)) or 0.0, parse_number(el.get("y" + i)) or 0.0) for i in "12"]]
    mat = world_matrix(el, parent_map)
    return [(apply_matrix(mat, *pts[0]), apply_matrix(mat, *pts[-1])) for pts in paths if len(pts) >= 2]


def point_to_box_dist(px: float, py: float, box: Tuple[float, float, float, float]) -> float:
    bx, by, bw, bh = box
    dx = max(bx - px, 0.0, px - (bx + bw))
    dy = max(by - py, 0.0, py - (by + bh))
    return math.hypot(dx, dy)


def connector_connects_distinct_nodes(
    el: ET.Element,
    parent_map: Dict[ET.Element, ET.Element],
    node_boxes: Sequence[Tuple[float, float, float, float]],
    tol: float = 20.0,
) -> bool:
    if len(node_boxes) < 2:
        return False
    segs = connector_world_endpoints(el, parent_map)
    if len(segs) != 1:
        return False
    p0, p1 = segs[0]
    if math.dist(p0, p1) < 4.0:
        return False

    # Require two facing sides. A nearby axis parallel to a box edge is not a flow edge.
    def attachment(p, q):
        hits = []
        for i, (x, y, w, h) in enumerate(node_boxes):
            dx = (x + w - p[0]) if q[0] > p[0] else (p[0] - x)
            dy = (y + h - p[1]) if q[1] > p[1] else (p[1] - y)
            if ((q[0] != p[0] and -tol <= dx <= 2 and y < p[1] < y + h)
                    or (q[1] != p[1] and -tol <= dy <= 2 and x < p[0] < x + w)):
                hits.append(i)
        return hits[0] if len(hits) == 1 else None

    a, b = attachment(p0, p1), attachment(p1, p0)
    return a is not None and b is not None and a != b


def is_eligible_for_added_arrowhead(
    el: ET.Element,
    parent_map: Dict[ET.Element, ET.Element],
    node_boxes: Sequence[Tuple[float, float, float, float]],
    standalone_arrow_centers: Sequence[Tuple[float, float]] = (),
    tol: float = 20.0,
    texts: Sequence[Dict[str, Any]] = (),
) -> bool:
    """True only for explicitly unmarked, visible, node-to-node flowchart connectors (never guides)."""
    if is_non_connector_line(el, parent_map) or not is_stroke_visible(el, parent_map):
        return False
    if any((get_effective_prop(el, k) or "").strip() for k in ("marker-start", "marker-mid", "marker-end")):
        return False
    if not connector_connects_distinct_nodes(el, parent_map, node_boxes, tol=tol):
        return False
    segs = connector_world_endpoints(el, parent_map)
    p0, p1 = segs[0]
    if any(math.dist(pt, center) <= tol for pt in (p0, p1) for center in standalone_arrow_centers):
        return False
    # A floating segment needs positive flow semantics, even if both ends are near boxes.
    if not connector_connects_distinct_nodes(el, parent_map, node_boxes, tol=0.01):
        hints = " ".join(el.get(k, "") for k in ("id", "class", "role"))
        if not re.search(r"(?:^|[\s_-])(?:edge|flow|connector|link)(?:\d+|$|[\s_-])", hints, re.I):
            return False

    # Associate a measurement with its nearest parallel rail in drawing coordinates.
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    for label in texts:
        if not re.fullmatch(r"(?:[~≈<>≤≥]?\s*[\d.,]+\s*[^\d\s]+(?:\s+\S+)*|.+\s*[\[(][^()\[\]]+[\])])",
                            label["text"].strip()):
            continue
        x, y = label["abs_x"], label["abs_y"]
        # A parenthesized panel heading outside the node band is not an axis label.
        if label["text"].strip().endswith((")", "]")) and not any(
            (top <= y <= top+h if abs(dx) >= abs(dy) else left <= x <= left+w)
            for left, top, w, h in node_boxes
        ):
            continue

        def distance(a, b):
            ux, uy = b[0] - a[0], b[1] - a[1]
            length = math.hypot(ux, uy)
            if not length or not 0 <= (x-a[0])*ux + (y-a[1])*uy <= ux*ux + uy*uy:
                return math.inf
            return abs((x-a[0])*uy - (y-a[1])*ux) / length

        def _in_non_rendered_def(node: ET.Element) -> bool:
            cur = parent_map.get(node)
            while cur is not None:
                if local_tag(cur.tag) in ("defs", "marker", "clipPath", "mask", "symbol"):
                    return True
                cur = parent_map.get(cur)
            return False

        gap = distance(p0, p1)
        if math.isfinite(gap) and not any(
            distance(a, b) < gap for other in parent_map
            if other is not el and local_tag(other.tag) in ("line", "path", "polyline")
            and not _in_non_rendered_def(other)
            and is_stroke_visible(other, parent_map)
            for a, b in connector_world_endpoints(other, parent_map)
            if math.isclose(dx * (b[1]-a[1]), dy * (b[0]-a[0]), abs_tol=1e-6)
        ):
            return False
    return True


# --- Smart Text Extraction & CJK-Aware Text Width Estimation ---

def element_text(elem: ET.Element) -> str:
    """Extract readable text from <text>, joining multi-line <tspan> with space
    while keeping intra-word split <tspan> contiguous (e.g. 样品 + 预处理 -> 样品预处理)."""
    pieces: List[str] = []
    if elem.text:
        pieces.append(elem.text)
    for child in elem:
        ctag = local_tag(child.tag)
        sub = "".join(child.itertext())
        if ctag == "tspan":
            dy = parse_number(child.get("dy"))
            has_newline_shift = (dy is not None and abs(dy) > 0.5) or (child.get("y") is not None and pieces)
            if has_newline_shift and pieces and not pieces[-1].endswith((" ", "\n", "\t")) and not sub.startswith((" ", "\n", "\t")):
                pieces.append(" ")
            pieces.append(sub)
        else:
            pieces.append(sub)
        if child.tail:
            pieces.append(child.tail)
    return re.sub(r"\s+", " ", "".join(pieces)).strip()


def estimate_string_width(text: str, font_size: float) -> float:
    """Estimate rendered width in px with accurate CJK/fullwidth vs Latin character widths."""
    total = 0.0
    for ch in text:
        code = ord(ch)
        if (
            0x2E80 <= code <= 0x9FFF
            or 0xAC00 <= code <= 0xD7AF
            or 0xF900 <= code <= 0xFAFF
            or 0xFF00 <= code <= 0xFFEF
        ):
            total += font_size * 1.02
        elif ch.isspace():
            total += font_size * 0.30
        elif ch in "ilI1.,;:'|!()[]":
            total += font_size * 0.32
        elif ch in "MWmw@#%&":
            total += font_size * 0.82
        elif ch.isupper() or ch.isdigit():
            total += font_size * 0.64
        else:
            total += font_size * 0.54
    return max(8.0, total)


def estimate_text_bbox(
    elem: ET.Element,
    font_size: float,
    matrix: Matrix,
) -> Tuple[float, float, float, float]:
    """Estimate absolute (x, y, w, h) bounding box of a <text> element including multi-line tspans."""
    base_x = parse_number(elem.get("x")) or 0.0
    base_y = parse_number(elem.get("y")) or 0.0
    anchor = (get_effective_prop(elem, "text-anchor") or "start").lower()

    lines: List[Tuple[str, float, float]] = []
    tspans = [c for c in elem if local_tag(c.tag) == "tspan"]
    if tspans:
        cur_line = (elem.text or "")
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
        txt = element_text(elem)
        if txt:
            lines.append((txt, base_x, base_y))

    if not lines:
        px, py = apply_matrix(matrix, base_x, base_y)
        return (px, py - font_size, 0.0, font_size)

    scale_x = math.hypot(matrix[0], matrix[1]) or 1.0
    scale_y = math.hypot(matrix[2], matrix[3]) or 1.0
    min_x, min_y = 1e9, 1e9
    max_x, max_y = -1e9, -1e9
    for txt, lx, ly in lines:
        w_local = estimate_string_width(txt, font_size)
        if anchor == "middle":
            x0, x1 = lx - w_local / 2.0, lx + w_local / 2.0
        elif anchor == "end":
            x0, x1 = lx - w_local, lx
        else:
            x0, x1 = lx, lx + w_local
        y0, y1 = ly - font_size * 0.85, ly + font_size * 0.25
        bx, by, bw, bh = world_box(matrix, (x0, y0, x1 - x0, y1 - y0))
        min_x = min(min_x, bx)
        min_y = min(min_y, by)
        max_x = max(max_x, bx + bw)
        max_y = max(max_y, by + bh)
    return (min_x, min_y, max(1.0, max_x - min_x), max(font_size * scale_y * 0.8, max_y - min_y))


# --- Element Classification (Background / Container / Placeholder / Decorative / Node / Connector) ---

def box_contains(outer: Tuple[float, float, float, float], inner: Tuple[float, float, float, float], tol: float = 4.0) -> bool:
    ox, oy, ow, oh = outer
    ix, iy, iw, ih = inner
    if ow * oh <= iw * ih * 1.15:
        return False
    return (
        ix >= ox - tol
        and iy >= oy - tol
        and (ix + iw) <= (ox + ow + tol)
        and (iy + ih) <= (oy + oh + tol)
    )


def boxes_overlap(a: Tuple[float, float, float, float], b: Tuple[float, float, float, float], pad: float = 0.0) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return (
        min(ax + aw, bx + bw) - max(ax, bx) > -pad
        and min(ay + ah, by + bh) - max(ay, by) > -pad
    )


def _has_text_descendant(elem: ET.Element) -> bool:
    for ch in elem.iter():
        if local_tag(ch.tag) == "text" and element_text(ch):
            return True
    return False


def _subtree_world_bbox(elem: ET.Element, parent_map: Dict[ET.Element, ET.Element]) -> Optional[Tuple[float, float, float, float]]:
    min_x, min_y = 1e9, 1e9
    max_x, max_y = -1e9, -1e9
    found = False
    for ch in elem.iter():
        bb = get_shape_bbox(ch)
        if bb is None:
            continue
        wb = world_box(world_matrix(ch, parent_map), bb)
        min_x = min(min_x, wb[0])
        min_y = min(min_y, wb[1])
        max_x = max(max_x, wb[0] + wb[2])
        max_y = max(max_y, wb[1] + wb[3])
        found = True
    return (min_x, min_y, max_x - min_x, max_y - min_y) if found else None


def classify_svg_elements(
    root: ET.Element,
    vw: float,
    vh: float,
    parent_map: Optional[Dict[ET.Element, ET.Element]] = None,
) -> Dict[str, Any]:
    """Classify every visible element in an SVG into semantic roles.

    Returns dict with keys:
      defs_elements, bg_rects, containers, placeholder_groups, placeholder_elements,
      decoratives, arrow_heads, connectors, node_shapes, texts
    """
    if parent_map is None:
        parent_map = build_parent_map(root)

    defs_elements: Set[ET.Element] = set()

    def mark_defs(elem: ET.Element, in_d: bool = False) -> None:
        tag = local_tag(elem.tag)
        now_d = in_d or tag in ("defs", "marker", "clipPath", "mask", "pattern", "symbol")
        if now_d:
            defs_elements.add(elem)
        for ch in elem:
            mark_defs(ch, now_d)

    mark_defs(root, False)

    def is_inside_unified_or_explicit_icon(el: ET.Element) -> bool:
        cur = parent_map.get(el)
        while cur is not None and cur is not root:
            cls_l = (cur.get("class") or "").lower()
            id_l = (cur.get("id") or "").lower()
            role_l = (cur.get("data-role") or "").lower()
            layer_l = (cur.get("data-layer") or "").lower()
            if (
                layer_l == "unified-assets"
                or role_l in ("icon", "asset")
                or any(tok in cls_l for tok in ICON_TOKENS)
                or any(tok in id_l for tok in ("icon", "sketch", "glyph", "picto"))
            ):
                return True
            cur = parent_map.get(cur)
        return False

    bg_rects: List[ET.Element] = []
    raw_shape_cands: List[Dict[str, Any]] = []
    connectors: List[ET.Element] = []
    arrow_heads: List[ET.Element] = []
    decoratives: List[ET.Element] = []
    texts: List[Dict[str, Any]] = []
    placeholder_groups: Set[ET.Element] = set()
    placeholder_elements: Set[ET.Element] = set()

    # Pre-detect explicit placeholder icon groups (<g class="icon">, <g id="...sketch...">, etc.)
    for elem in root.iter():
        if elem in defs_elements or elem is root:
            continue
        if local_tag(elem.tag) == "g" and elem.get("data-layer") != "unified-assets":
            cls_l = (elem.get("class") or "").lower()
            id_l = (elem.get("id") or "").lower()
            role_l = (elem.get("data-role") or "").lower()
            if (
                role_l in ("icon", "asset")
                or any(tok in cls_l for tok in ICON_TOKENS)
                or any(tok in id_l for tok in ("icon", "sketch", "glyph", "picto"))
            ) and not _has_text_descendant(elem):
                placeholder_groups.add(elem)
                for ch in elem.iter():
                    placeholder_elements.add(ch)

    # First pass: gather shape candidates, connectors, arrows, texts
    for elem in root.iter():
        if elem in defs_elements or elem is root or elem in placeholder_elements or is_inside_unified_or_explicit_icon(elem):
            continue
        tag = local_tag(elem.tag)
        if tag == "rect" and is_background_rect(elem, vw, vh):
            bg_rects.append(elem)
            continue

        if tag in ("rect", "circle", "ellipse", "polygon") or (tag == "path" and is_closed_filled_path(elem)):
            bbox = get_shape_bbox(elem)
            if bbox is None:
                continue
            mat = world_matrix(elem, parent_map)
            abs_bbox = world_box(mat, bbox)
            cls_id = ((elem.get("class") or "") + " " + (elem.get("id") or "")).lower()

            # Arrowheads
            if (tag == "polygon" and max(abs_bbox[2], abs_bbox[3]) <= 24.0) or any(
                tok in cls_id for tok in ARROWHEAD_TOKENS
            ):
                arrow_heads.append(elem)
                continue

            # Explicit decorative elements
            if any(tok in cls_id for tok in DECOR_TOKENS):
                decoratives.append(elem)
                continue

            parent = parent_map.get(elem)
            parent_is_group = parent is not None and local_tag(parent.tag) == "g" and parent is not root
            raw_shape_cands.append(
                {
                    "elem": elem,
                    "tag": tag,
                    "parent": parent if parent_is_group else root,
                    "parent_is_group": parent_is_group,
                    "local_bbox": bbox,
                    "abs_bbox": abs_bbox,
                    "matrix": mat,
                    "element_id": elem.get("id") or "",
                    "group_id": (parent.get("id") or "") if parent_is_group else "",
                    "data_stage": elem.get("data-stage") or (parent.get("data-stage") if parent_is_group else "") or "",
                    "texts": [],
                }
            )
        elif tag in ("line", "polyline", "path"):
            fill_val = (get_effective_prop(elem, "fill") or "").strip().lower()
            cls_low = (elem.get("class") or "").lower()
            has_marker = bool(elem.get("marker-end") or elem.get("marker-start") or elem.get("marker-mid"))
            if (
                tag in ("line", "polyline")
                or fill_val in ("none", "", "transparent")
                or has_marker
                or any(k in cls_low for k in ("arrow", "edge", "connector", "link", "flow"))
            ):
                connectors.append(elem)
        elif tag == "text":
            mat = world_matrix(elem, parent_map)
            x, y = apply_matrix(mat, parse_number(elem.get("x")) or 0.0, parse_number(elem.get("y")) or 0.0)
            fs = parse_number(get_effective_prop(elem, "font-size")) or 12.0
            texts.append(
                {
                    "elem": elem,
                    "parent": parent_map.get(elem),
                    "matrix": mat,
                    "abs_x": x,
                    "abs_y": y,
                    "orig_font_size": fs,
                    "text": element_text(elem),
                    "assigned_node": None,
                }
            )

    # Detect unmarked hand-drawn placeholder icon sub-groups nested inside a node's <g>
    # e.g. <g id="step-1"><rect .../><g><rect .../><circle .../></g><text .../></g>
    node_cands_by_parent: Dict[ET.Element, List[Dict[str, Any]]] = {}
    for c in raw_shape_cands:
        node_cands_by_parent.setdefault(c["parent"], []).append(c)

    for c in raw_shape_cands:
        if not c["parent_is_group"]:
            continue
        p = c["parent"]
        grand = parent_map.get(p)
        if grand is None or grand is root or local_tag(grand.tag) != "g":
            continue
        if _has_text_descendant(p):
            continue
        # Check if grandparent has a much larger main node shape enclosing this sub-group
        grand_shapes = node_cands_by_parent.get(grand, [])
        p_box = _subtree_world_bbox(p, parent_map)
        if p_box is None:
            continue
        p_area = p_box[2] * p_box[3]
        for gs in grand_shapes:
            g_area = gs["abs_bbox"][2] * gs["abs_bbox"][3]
            if box_contains(gs["abs_bbox"], p_box, tol=6.0) and p_area <= 0.35 * g_area:
                placeholder_groups.add(p)
                for ch in p.iter():
                    placeholder_elements.add(ch)
                break

    if placeholder_elements:
        raw_shape_cands = [c for c in raw_shape_cands if c["elem"] not in placeholder_elements]

    # Separate containers (swimlanes / grouping frames) & tiny unlabelled decorative shapes from real stage nodes
    containers: List[Dict[str, Any]] = []
    node_shapes: List[Dict[str, Any]] = []
    canvas_area = max(1.0, vw * vh)

    # Identify substantial shapes (potential stage nodes) to test containment against
    substantial = [c for c in raw_shape_cands if max(c["abs_bbox"][2], c["abs_bbox"][3]) >= 30.0]

    for c in raw_shape_cands:
        el = c["elem"]
        bx, by, bw, bh = c["abs_bbox"]
        area = bw * bh
        cls_id = ((el.get("class") or "") + " " + (el.get("id") or "")).lower()
        fill_val = (get_effective_prop(el, "fill") or "").strip().lower()
        dasharray = (get_effective_prop(el, "stroke-dasharray") or "").strip().lower()
        has_dashed = bool(dasharray and dasharray != "none")

        enclosed_count = sum(
            1 for other in substantial
            if other is not c and box_contains(c["abs_bbox"], other["abs_bbox"], tol=6.0)
        )
        explicit_container = any(tok in cls_id for tok in CONTAINER_TOKENS)

        is_container = (
            enclosed_count >= 2
            or (enclosed_count >= 1 and (explicit_container or has_dashed or fill_val in ("none", "transparent")))
            or (explicit_container and area >= 0.20 * canvas_area)
        )
        if is_container:
            containers.append(c)
            continue

        # Tiny unlabelled decorative shape (e.g., legend dot/swatch) when larger stage nodes exist
        has_text_inside = any(
            (bx - 4) <= t["abs_x"] <= (bx + bw + 4) and (by - 4) <= t["abs_y"] <= (by + bh + 6)
            for t in texts
        )
        if substantial and max(bw, bh) <= 28.0 and not has_text_inside and not c["data_stage"]:
            decoratives.append(el)
            continue

        node_shapes.append(c)

    return {
        "defs_elements": defs_elements,
        "bg_rects": bg_rects,
        "containers": containers,
        "placeholder_groups": placeholder_groups,
        "placeholder_elements": placeholder_elements,
        "decoratives": decoratives,
        "arrow_heads": [e for e in arrow_heads if e not in placeholder_elements and is_visible(e, parent_map)],
        "connectors": [e for e in connectors if e not in placeholder_elements and is_visible(e, parent_map)],
        "node_shapes": node_shapes,
        "texts": texts,
    }
