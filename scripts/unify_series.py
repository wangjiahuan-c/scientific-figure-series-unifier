#!/usr/bin/env python3
"""Deterministic SVG series style unification, asset reuse, and terminology engine.

Applies a unified visual specification (palette, typography, stroke widths,
corner radii, arrow markers) across a series of scientific SVG figures, embeds
reusable SVG icon assets from assets_map.json with exact required counts and
non-overlapping placement, normalizes/protects scientific terms from terms.csv,
and exports machine-readable reusable style and asset-mapping configurations
that can be re-applied identically to newly added or replaced figures.

Pure Python standard library implementation.
"""

from __future__ import annotations

import argparse
import copy
import csv
import json
import hashlib
from collections import Counter
import math
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)

STYLE_PROP_RE = re.compile(r"([a-zA-Z-]+)\s*:\s*([^;]+)")
NUM_RE = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
HEX_RE = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")

NAMED_COLORS = {
    "white": "#FFFFFF",
    "black": "#000000",
    "red": "#FF0000", "green": "#008000", "blue": "#0000FF",
    "gray": "#808080", "grey": "#808080", "navy": "#000080",
    "teal": "#008080", "orange": "#FFA500", "purple": "#800080", "yellow": "#FFFF00",
}

DEFAULT_SERIES_PALETTE = [
    "#E6F0F8",
    "#E8F4EE",
    "#FDF2E9",
    "#F3EDF8",
    "#EDF2F7",
    "#FCECEB",
]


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
        out[k.strip().lower()] = v.strip()
    return out


def serialize_inline_style(props: Dict[str, str]) -> str:
    return "; ".join(f"{k}: {v}" for k, v in props.items() if v is not None and str(v).strip() != "")


def get_effective_prop(elem: ET.Element, prop: str) -> Optional[str]:
    st = parse_inline_style(elem.get("style"))
    if prop in st:
        return st[prop]
    return elem.get(prop)


def set_visual_prop(elem: ET.Element, prop: str, value: str) -> None:
    """Keep presentation attributes and style declarations consistent."""
    elem.set(prop, value)
    st = parse_inline_style(elem.get("style"))
    st[prop] = value
    elem.set("style", serialize_inline_style(st))


def norm_key(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[_-]+", " ", text or "")).strip().lower()


def slugify(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "_", (text or "").strip())
    s = re.sub(r"_+", "_", s).strip("_")
    return s or "item"


def normalize_hex_color(color: Optional[str]) -> Optional[str]:
    if not isinstance(color, str) or not color:
        return None
    c = color.strip()
    if c.lower() in ("none", "transparent", "inherit", "currentcolor"):
        return c.lower()
    if c.lower() in NAMED_COLORS:
        return NAMED_COLORS[c.lower()]
    m = HEX_RE.match(c)
    if m:
        h = m.group(1)
        if len(h) == 3:
            return "#" + "".join(ch * 2 for ch in h).upper()
        return "#" + h[:6].upper()
    rgb_m = re.match(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", c, re.I)
    if rgb_m:
        r, g, b = (min(255, max(0, int(rgb_m.group(i)))) for i in (1, 2, 3))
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


def element_text(elem: ET.Element) -> str:
    return " ".join("".join(elem.itertext()).split())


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
        cx = parse_number(elem.get("cx"))
        cy = parse_number(elem.get("cy"))
        r = parse_number(elem.get("r"))
        if cx is not None and cy is not None and r is not None and r > 0:
            return (cx - r, cy - r, 2 * r, 2 * r)
    elif tag == "ellipse":
        cx = parse_number(elem.get("cx"))
        cy = parse_number(elem.get("cy"))
        rx = parse_number(elem.get("rx"))
        ry = parse_number(elem.get("ry"))
        if None not in (cx, cy, rx, ry) and rx > 0 and ry > 0:
            return (cx - rx, cy - ry, 2 * rx, 2 * ry)
    elif tag == "polygon":
        pts = [float(v) for v in NUM_RE.findall(elem.get("points") or "")]
        if len(pts) >= 6:
            xs = pts[0::2]
            ys = pts[1::2]
            return (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
    return None


def compose(a, b):
    x,y,z,w,u,v = a
    i,j,k,l,p,q = b
    return (x*i+z*j, y*i+w*j, x*k+z*l, y*k+w*l, x*p+z*q+u, y*p+w*q+v)


def world_matrix(elem, parents):
    total = (1,0,0,1,0,0)
    while elem is not None:
        for op, args in reversed(re.findall(r"([A-Za-z]+)\s*\((.*?)\)", elem.get("transform", ""))):
            vals = [float(x) for x in NUM_RE.findall(args)]
            a, *rest = vals
            if op == "matrix":
                m = vals
            elif op == "translate":
                m = (1,0,0,1,a,rest[0] if rest else 0)
            elif op == "scale":
                m = (a,0,0,rest[0] if rest else a,0,0)
            elif op == "rotate":
                cx, cy = rest or (0,0)
                co, si = math.cos(math.radians(a)), math.sin(math.radians(a))
                m = (co,si,-si,co,cx*(1-co)+si*cy,cy*(1-co)-si*cx)
            elif op in ("skewX","skewY"):
                k = math.tan(math.radians(a))
                m = (1,0,k,1,0,0) if op=="skewX" else (1,k,0,1,0,0)
            else:
                raise ValueError("Unsupported transform: " + op)
            total = compose(m, total)
        elem = parents.get(elem)
    return total


def point(m, x, y):
    a,b,c,d,e,f = m
    return a*x+c*y+e, b*x+d*y+f


def world_box(m, box):
    x,y,w,h = box
    xs,ys = zip(*(point(m,i,j) for i in (x,x+w) for j in (y,y+h)))
    return min(xs), min(ys), max(xs)-min(xs), max(ys)-min(ys)


def first_val(data: Dict[str, Any], paths: Sequence[str], default: Any = None) -> Any:
    for path in paths:
        cur: Any = data
        ok = True
        for seg in path.split("."):
            if isinstance(cur, dict) and seg in cur and cur[seg] is not None:
                cur = cur[seg]
            else:
                ok = False
                break
        if ok:
            return cur
    return default


def normalize_style_config(
    raw_style: Dict[str, Any],
    case_id: str,
    source_style_file: Optional[str] = None,
    reuse_config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Normalize arbitrary style.json schemas into reusable series-style-config/v1."""
    if reuse_config and reuse_config.get("schema_version") == "series-style-config/v1":
        cfg = copy.deepcopy(reuse_config)
        cfg["case_id"] = case_id
        if not raw_style:
            return cfg
    else:
        cfg = {}

    # Keep the original specification alongside the resolved role bindings.
    original = raw_style
    raw_style = dict(original)
    for section in ("style", "global", "defaults"):
        if isinstance(original.get(section), dict):
            raw_style = {**original[section], **raw_style}
    if isinstance(raw_style.get("palette"), list):
        raw_style["series_colors"] = raw_style["palette"]
    bg = normalize_hex_color(
        first_val(
            raw_style,
            ["palette.background", "colors.background", "background", "background_color", "bg", "canvas_bg", "canvas.background"],
            cfg.get("palette", {}).get("background", "#FFFFFF"),
        )
    ) or "#FFFFFF"

    primary = normalize_hex_color(
        first_val(
            raw_style,
            ["palette.primary", "colors.primary", "primary", "primary_color", "primary_fill", "node.fill", "nodes.fill", "node_fill", "box_fill", "fill", "main_color"],
            cfg.get("palette", {}).get("primary", "#E6F0F8"),
        )
    ) or "#E6F0F8"

    secondary = normalize_hex_color(
        first_val(
            raw_style,
            ["palette.secondary", "colors.secondary", "secondary", "secondary_color", "secondary_fill", "alt_fill"],
            cfg.get("palette", {}).get("secondary", "#E8F4EE"),
        )
    ) or "#E8F4EE"

    accent = normalize_hex_color(
        first_val(
            raw_style,
            ["palette.accent", "colors.accent", "accent", "accent_color", "highlight", "highlight_color"],
            cfg.get("palette", {}).get("accent", "#2B5B84"),
        )
    ) or "#2B5B84"

    neutral = normalize_hex_color(
        first_val(
            raw_style,
            ["palette.neutral", "colors.neutral", "neutral", "neutral_color", "muted_fill"],
            cfg.get("palette", {}).get("neutral", "#F3F4F6"),
        )
    ) or "#F3F4F6"

    text_color = normalize_hex_color(
        first_val(
            raw_style,
            ["text.color", "font.color", "font_color", "palette.text", "colors.text", "typography.color", "text", "text_color", "font_color", "label_color", "ink"],
            cfg.get("palette", {}).get("text", "#1F2937"),
        )
    ) or "#1F2937"

    muted_text = normalize_hex_color(
        first_val(
            raw_style,
            ["palette.muted_text", "colors.muted_text", "muted_text", "caption_color", "sublabel_color"],
            cfg.get("palette", {}).get("muted_text", "#4B5563"),
        )
    ) or "#4B5563"

    stroke = normalize_hex_color(
        first_val(
            raw_style,
            ["node.stroke", "nodes.stroke", "node_stroke", "palette.stroke", "colors.stroke", "geometry.stroke", "stroke", "stroke_color", "border", "border_color", "outline_color"],
            cfg.get("palette", {}).get("stroke", accent if accent != primary else "#2B5B84"),
        )
    ) or "#2B5B84"

    connector = normalize_hex_color(
        first_val(
            raw_style,
            ["arrow.stroke", "arrow.color", "edge.stroke", "arrows.stroke", "connector.stroke", "connectors.stroke", "connectors.color", "arrows.color", "palette.connector", "connector_color", "arrow_color", "edge_color", "line_color"],
            cfg.get("palette", {}).get("connector", stroke),
        )
    ) or stroke

    raw_series_colors = first_val(
        raw_style,
        ["palette.series_colors", "palette.node_fills", "series_colors", "node_colors", "node_palette", "fills", "colors"],
        None,
    )
    series_colors: List[str] = []
    if isinstance(raw_series_colors, list):
        for c in raw_series_colors:
            if isinstance(c, str):
                nc = normalize_hex_color(c)
                if nc and nc not in ("none", "transparent"):
                    series_colors.append(nc)
    elif isinstance(raw_series_colors, dict):
        for k, v in raw_series_colors.items():
            if isinstance(v, str) and k.lower() not in ("background", "bg", "text", "stroke", "connector", "arrow"):
                nc = normalize_hex_color(v)
                if nc and nc not in ("none", "transparent") and nc not in series_colors:
                    series_colors.append(nc)

    if not series_colors:
        series_colors = list(cfg.get("palette", {}).get("series_colors", []))
    if not series_colors:
        series_colors = [primary, secondary] + [c for c in DEFAULT_SERIES_PALETTE if c not in (primary, secondary)]
        solid = first_val(raw_style, ["node.fill", "nodes.fill", "node_fill", "box_fill", "fill"], None)
        if isinstance(solid, str):
            series_colors = [normalize_hex_color(solid)]
        elif any(k in raw_style for k in ("secondary_color", "secondary")):
            series_colors = [primary, secondary]
    if isinstance(raw_series_colors, list):
        primary = series_colors[0]
        secondary = series_colors[1 % len(series_colors)]

    role_colors: Dict[str, str] = dict(cfg.get("palette", {}).get("role_colors", {}))
    for role_dict_path in ("palette.role_colors", "palette.stage_colors", "stage_styles", "stage_fills", "node_colors", "role_colors", "stage_colors", "category_colors", "node_styles"):
        rd = first_val(raw_style, [role_dict_path], None)
        if isinstance(rd, dict):
            for rk, rv in rd.items():
                if isinstance(rv, str):
                    nc = normalize_hex_color(rv)
                    if nc:
                        role_colors[norm_key(rk)] = nc
                elif isinstance(rv, dict) and isinstance(rv.get("fill"), str):
                    nc = normalize_hex_color(rv["fill"])
                    if nc:
                        role_colors[norm_key(rk)] = nc

    font_family = str(
        first_val(
            raw_style,
            ["text.font_family", "font_name", "typography.font_family", "typography.family", "font.family", "font_family", "fontFamily", "font"],
            cfg.get("typography", {}).get("font_family", "DejaVu Sans"),
        )
    ).strip()

    title_size = float(
        parse_number(
            str(
                first_val(
                    raw_style,
                    ["typography.title_size", "typography.title_font_size", "title_size", "title_font_size", "h1_size"],
                    cfg.get("typography", {}).get("title_size", 18),
                )
            )
        )
        or 18.0
    )

    label_size = float(
        parse_number(
            str(
                first_val(
                    raw_style,
                    ["font.size", "text.font_size", "typography.label_size", "typography.font_size", "typography.body_size", "label_size", "font_size", "fontSize", "node_font_size", "body_size"],
                    cfg.get("typography", {}).get("label_size", 13),
                )
            )
        )
        or 13.0
    )

    caption_size = float(
        parse_number(
            str(
                first_val(
                    raw_style,
                    ["typography.caption_size", "typography.small_size", "caption_size", "small_size", "sublabel_size"],
                    cfg.get("typography", {}).get("caption_size", max(10.0, label_size - 2.0)),
                )
            )
        )
        or max(10.0, label_size - 2.0)
    )

    title_weight = str(
        first_val(
            raw_style,
            ["typography.title_weight", "title_weight", "title_font_weight"],
            cfg.get("typography", {}).get("title_weight", "700"),
        )
    )
    label_weight = str(
        first_val(
            raw_style,
            ["typography.label_weight", "typography.font_weight", "label_weight", "font_weight"],
            cfg.get("typography", {}).get("label_weight", "600"),
        )
    )

    stroke_width = float(
        parse_number(
            str(
                first_val(
                    raw_style,
                    ["node.stroke_width", "node_stroke_width", "nodes.stroke_width", "geometry.stroke_width", "stroke_width", "strokeWidth", "border_width", "line_width"],
                    cfg.get("geometry", {}).get("stroke_width", 1.8),
                )
            )
        )
        or 1.8
    )

    connector_width = float(
        parse_number(
            str(
                first_val(
                    raw_style,
                    ["arrow.stroke_width", "edge.stroke_width", "arrow_stroke_width", "connectors.stroke_width", "arrows.stroke_width", "connector_width", "arrow_width", "edge_width"],
                    cfg.get("connectors", {}).get("stroke_width", stroke_width),
                )
            )
        )
        or stroke_width
    )

    corner_radius = float(
        parse_number(
            str(
                first_val(
                    raw_style,
                    ["node.rx", "node.corner_radius", "node_radius", "geometry.corner_radius", "geometry.rx", "corner_radius", "border_radius", "rx", "radius"],
                    cfg.get("geometry", {}).get("corner_radius", 8),
                )
            )
        )
        or 0.0
    )

    icon_size = float(
        parse_number(
            str(
                first_val(
                    raw_style,
                    ["icons.size", "icon_size", "asset_size", "assets.size"],
                    cfg.get("icons", {}).get("size", 24),
                )
            )
        )
        or 24.0
    )

    icon_stroke_width = float(
        parse_number(
            str(
                first_val(
                    raw_style,
                    ["icons.stroke_width", "icon_stroke_width"],
                    cfg.get("icons", {}).get("stroke_width", 1.6),
                )
            )
        )
        or 1.6
    )

    icon_stroke = normalize_hex_color(
        first_val(
            raw_style,
            ["icons.stroke", "icons.color", "icon_color"],
            cfg.get("icons", {}).get("stroke", stroke),
        )
    ) or stroke

    icon_accent = normalize_hex_color(
        first_val(
            raw_style,
            ["icons.accent_fill", "icons.fill", "icon_fill"],
            cfg.get("icons", {}).get("accent_fill", accent),
        )
    ) or accent

    stage_styles = dict(cfg.get("stage_styles", {}))
    for rk, rc in role_colors.items():
        if rk not in stage_styles:
            stage_styles[rk] = {
                "fill": rc,
                "stroke": stroke,
                "text_color": choose_readable_text(rc, text_color),
                "asset_id": None,
            }

    return {
        "schema_version": "series-style-config/v1",
        "case_id": case_id,
        "source_style_file": Path(source_style_file).name if source_style_file else cfg.get("source_style_file"),
        "palette": {
            "background": bg,
            "primary": primary,
            "secondary": secondary,
            "accent": accent,
            "neutral": neutral,
            "text": text_color,
            "muted_text": muted_text,
            "stroke": stroke,
            "connector": connector,
            "series_colors": series_colors,
            "role_colors": role_colors,
        },
        "typography": {
            "font_family": font_family,
            "title_size": title_size,
            "label_size": label_size,
            "caption_size": caption_size,
            "title_weight": title_weight,
            "label_weight": label_weight,
        },
        "geometry": {
            "stroke_width": stroke_width,
            "corner_radius": corner_radius,
            "node_opacity": 1.0,
            "preserve_orientation": True,
            "preserve_node_count": True,
        },
        "connectors": {
            "stroke": connector,
            "stroke_width": connector_width,
            "marker_id": "unified-arrowhead",
            "arrow_fill": connector,
        },
        "icons": {
            "size": icon_size,
            "stroke_width": icon_stroke_width,
            "stroke": icon_stroke,
            "accent_fill": icon_accent,
            "placement": str(first_val(raw_style, ["icons.placement", "icon_placement"], "auto")),
        },
        "stage_styles": stage_styles,
        "raw_input_style": original if original else cfg.get("raw_input_style", {}),
    }


def load_terms_rules(path: Optional[Path]) -> Dict[str, Any]:
    rules: Dict[str, Any] = {
        "source_file": str(path) if path else None,
        "headers": [],
        "replacements": [],  # list of (source, target)
        "protected_terms": [],
        "term_categories": {},
        "term_colors": {},
        "term_assets": {},
    }
    if not path or not path.is_file():
        return rules

    with path.open("r", encoding="utf-8-sig", newline="") as f:
        dialect = "excel-tab" if "\t" in f.readline() else "excel"
        f.seek(0)
        reader = csv.DictReader(f, dialect=dialect)
        headers = [h.strip() for h in (reader.fieldnames or []) if h]
        rules["headers"] = headers
        h_lower = {h.lower(): h for h in headers}

        src_candidates = ("原词", "别名", "原术语", "source_term", "original_term", "old_term", "synonym", "raw", "variant", "alias", "aliases", "source", "original", "from", "old", "nonstandard", "non_standard", "input", "before", "deprecated", "abbr")
        dst_candidates = ("标准术语", "规范词", "标准词", "standard_term", "target_term", "new_term", "canonical", "canonical_term", "standard", "preferred", "preferred_term", "target", "to", "new", "after", "normalized", "official", "full", "term")

        src_col = next((h_lower[c] for c in src_candidates if c in h_lower), None)
        dst_col = next((h_lower[c] for c in dst_candidates if c in h_lower and h_lower[c] != src_col), None)
        preserve_col = next((h_lower[c] for c in ("preserve", "protected", "required", "keep", "lock") if c in h_lower), None)
        cat_col = next((h_lower[c] for c in ("category", "role", "stage", "group") if c in h_lower), None)
        color_col = next((h_lower[c] for c in ("color", "fill", "hex") if c in h_lower), None)
        asset_col = next((h_lower[c] for c in ("asset", "icon", "svg") if c in h_lower), None)

        seen_protected: Set[str] = set()
        repl_pairs: List[Tuple[str, str]] = []

        for row in reader:
            cleaned = {k.strip(): (v or "").strip() for k, v in row.items() if k}
            src_val = cleaned.get(src_col, "") if src_col else ""
            dst_val = cleaned.get(dst_col, "") if dst_col else ""

            if src_val and dst_val:
                # Support pipe or semicolon separated aliases
                aliases = [a.strip() for a in re.split(r"[|;]", src_val) if a.strip()]
                for a in aliases:
                    if a != dst_val:
                        repl_pairs.append((a, dst_val))
                if dst_val not in seen_protected:
                    rules["protected_terms"].append(dst_val)
                    seen_protected.add(dst_val)
            else:
                primary_term = dst_val or src_val or (cleaned.get(headers[0], "") if headers else "")
                if primary_term:
                    keep_flag = True
                    if preserve_col:
                        keep_flag = cleaned.get(preserve_col, "true").lower() not in ("0", "false", "no")
                    if keep_flag and primary_term not in seen_protected:
                        rules["protected_terms"].append(primary_term)
                        seen_protected.add(primary_term)

            canonical_key = norm_key(dst_val or src_val or (cleaned.get(headers[0], "") if headers else ""))
            if canonical_key:
                if cat_col and cleaned.get(cat_col):
                    rules["term_categories"][canonical_key] = cleaned[cat_col]
                if color_col and cleaned.get(color_col):
                    nc = normalize_hex_color(cleaned[color_col])
                    if nc:
                        rules["term_colors"][canonical_key] = nc
                if asset_col and cleaned.get(asset_col):
                    rules["term_assets"][canonical_key] = cleaned[asset_col]

        # Sort longest source first to avoid partial shadowing
        repl_pairs.sort(key=lambda p: len(p[0]), reverse=True)
        rules["replacements"] = repl_pairs
    return rules


def replace_term_in_text(text: str, source: str, target: str) -> str:
    if not text or not source or source == target:
        return text
    if text.strip() == source:
        return text.replace(source, target)
    # Use word boundaries when source begins/ends with ASCII alphanumeric characters
    left_wb = r"\b" if re.match(r"^[A-Za-z0-9]", source) else ""
    right_wb = r"\b" if re.search(r"[A-Za-z0-9]$", source) else ""
    pattern = re.compile(f"{left_wb}{re.escape(source)}{right_wb}")
    return pattern.sub(target, text)


def apply_terms_to_svg(root, figure_name, terms_rules):
    """Apply simultaneous literal substitutions, including across nested tspan boundaries."""
    pairs = dict(terms_rules.get("replacements", []))
    if not pairs:
        return []
    locked = set(terms_rules.get("protected_terms", [])) - pairs.keys()
    def pattern(term):
        return (r"\b" if re.match("[A-Za-z0-9]", term) else "") + re.escape(term) + (
            r"\b" if re.search("[A-Za-z0-9]$", term) else "")
    matcher = re.compile("|".join(pattern(t) for t in sorted(pairs.keys() | locked, key=len, reverse=True)))
    changes = []
    for elem in root.iter():
        if local_tag(elem.tag) != "text":
            continue
        slots = []
        def collect(e):
            if e.text:
                slots.append((e, "text", e.text))
            for ch in e:
                collect(ch)
                if ch.tail:
                    slots.append((ch, "tail", ch.tail))
        collect(elem)
        before = "".join(v for _, _, v in slots)
        after = matcher.sub(lambda m: pairs.get(m[0], m[0]), before)
        if before == after:
            continue
        offset = 0
        boundaries = []
        for obj, key, val in slots:
            boundaries.append((obj, key, offset, offset + len(val)))
            offset += len(val)
        for m in reversed(list(matcher.finditer(before))):
            if m[0] not in pairs:
                continue
            for obj, key, lo, hi in boundaries:
                if hi <= m.start() or lo >= m.end():
                    continue
                v = getattr(obj, key)
                setattr(obj, key, v[:max(0, m.start()-lo)] + (pairs[m[0]] if lo <= m.start() else "") + v[m.end()-lo:])
        changes.append({"figure": figure_name, "element_id": elem.get("id", ""), "before": before, "after": after})
    return changes


def resolve_asset_file(asset_ref: str, search_dirs: Sequence[Path]) -> Optional[Path]:
    ref_path = Path(asset_ref)
    for d in search_dirs:
        cand = d / asset_ref
        if cand.is_file():
            return cand
        cand2 = d / ref_path.name
        if cand2.is_file():
            return cand2
    if ref_path.is_file():
        return ref_path
    # Deep search by basename
    target_low = ref_path.name.lower()
    for d in search_dirs:
        if d.is_dir():
            for p in d.rglob("*.svg"):
                if p.name.lower() == target_low or p.stem.lower() == ref_path.stem.lower():
                    return p
    return None


def parse_assets_map(
    raw_map: Any,
    search_dirs: Sequence[Path],
    case_id: str,
) -> Dict[str, Any]:
    """Normalize arbitrary assets_map.json schemas into asset-stage-map/v1."""
    assets_registry: Dict[str, Dict[str, Any]] = {}
    stage_mappings: List[Dict[str, Any]] = []

    def register_asset(asset_ref: str, explicit_id: Optional[str] = None) -> str:
        resolved = resolve_asset_file(asset_ref, search_dirs)
        fname = resolved.name if resolved else Path(asset_ref).name
        aid = slugify(explicit_id or Path(fname).stem)
        if aid not in assets_registry:
            vb = None
            if resolved and resolved.is_file():
                try:
                    aroot = ET.parse(resolved).getroot()
                    vx, vy, vw, vh = parse_viewbox(aroot)
                    vb = f"{fmt_num(vx)} {fmt_num(vy)} {fmt_num(vw)} {fmt_num(vh)}"
                except Exception:
                    vb = "0 0 24 24"
            assets_registry[aid] = {
                "asset_id": aid,
                "source_path": str(resolved) if resolved else asset_ref,
                "filename": fname,
                "sha256": hashlib.sha256(resolved.read_bytes()).hexdigest() if resolved else None,
                "symbol_id": f"asset-{aid}",
                "viewBox": vb,
                "format": Path(fname).suffix.lstrip(".").lower() or "svg",
            }
        return aid

    def add_mapping(
        stage: str,
        asset_ref: str,
        count: int = 1,
        figures: Optional[List[str]] = None,
        match_keys: Optional[List[str]] = None,
        placement: str = "auto",
        explicit_asset_id: Optional[str] = None,
    ) -> None:
        aid = next((k for k,v in assets_registry.items() if v["filename"] == Path(asset_ref).name), None) or register_asset(asset_ref, explicit_asset_id)
        keys = [stage]
        if match_keys:
            keys.extend(match_keys)
        dedup_keys: List[str] = []
        seen: Set[str] = set()
        for k in keys:
            nk = norm_key(k)
            if nk and nk not in seen:
                dedup_keys.append(k)
                seen.add(nk)
        stage_mappings.append(
            {
                "stage": stage,
                "match_keys": dedup_keys,
                "asset_id": aid,
                "count": int(count),
                "figures": figures or [],
                "placement": placement or "auto",
            }
        )

    if not raw_map:
        return {
            "schema_version": "asset-stage-map/v1",
            "case_id": case_id,
            "assets": {},
            "stage_mappings": [],
            "figure_instances": {},
        }

    # Case 0: Already normalized asset-stage-map/v1
    if isinstance(raw_map, dict) and raw_map.get("schema_version") == "asset-stage-map/v1":
        out = copy.deepcopy(raw_map)
        out["case_id"] = case_id
        if not isinstance(out.get("figure_instances"), dict):
            out["figure_instances"] = {}
        # Re-resolve source paths if needed
        for aid, ainfo in out.get("assets", {}).items():
            resolved = resolve_asset_file(ainfo.get("source_path") or ainfo.get("filename") or f"{aid}.svg", search_dirs)
            if resolved:
                ainfo["source_path"] = str(resolved)
        return out

    # Helper to process list of mapping dicts
    def process_mapping_list(items: List[Any], asset_lookup: Dict[str, str]) -> None:
        for item in items:
            if not isinstance(item, dict):
                continue
            stage = (
                item.get("stage")
                or item.get("node")
                or item.get("target")
                or item.get("label")
                or item.get("object")
                or item.get("name")
                or item.get("node_id")
                or ""
            )
            asset_ref = (
                item.get("asset")
                or item.get("filename") or item.get("asset_file") or item.get("file")
                or item.get("svg")
                or item.get("icon")
                or item.get("path")
                or item.get("asset_id")
                or ""
            )
            if asset_ref in asset_lookup:
                asset_ref = asset_lookup[asset_ref]
            if not stage or not asset_ref:
                continue
            count = first_val(item, ["count", "quantity", "n", "required_count"], 1)
            figs = item.get("figures") or ([item["figure"]] if isinstance(item.get("figure"), str) else [])
            if figs == ["all"] or figs == ["*"]:
                figs = []
            extra_keys = []
            for ek in ("match_text", "match_keys", "aliases", "node_id", "id", "keywords"):
                ev = item.get(ek)
                if isinstance(ev, str):
                    extra_keys.append(ev)
                elif isinstance(ev, list):
                    extra_keys.extend(str(x) for x in ev)
            add_mapping(
                stage=str(stage),
                asset_ref=str(asset_ref),
                count=int(count),
                figures=[str(x) for x in figs],
                match_keys=extra_keys,
                placement=str(item.get("placement") or item.get("position") or "auto"),
            )

    if isinstance(raw_map, list):
        process_mapping_list(raw_map, {})
    elif isinstance(raw_map, dict):
        asset_lookup: Dict[str, str] = {}
        if isinstance(raw_map.get("assets"), dict):
            for ak, av in raw_map["assets"].items():
                if isinstance(av, str):
                    asset_lookup[ak] = av
                    register_asset(av, ak)
                elif isinstance(av, dict):
                    fref = av.get("file") or av.get("path") or av.get("svg") or f"{ak}.svg"
                    asset_lookup[ak] = str(fref)
                    register_asset(str(fref), ak)
                    if isinstance(av.get("stages"), list):
                        for st in av["stages"]:
                            add_mapping(str(st), str(fref), count=int(av.get("count", 1)), explicit_asset_id=ak)

        handled_structured = False
        for list_key in ("assets", "mapping", "mappings", "stage_mappings", "bindings", "placements", "rules", "items"):
            if isinstance(raw_map.get(list_key), list):
                process_mapping_list(raw_map[list_key], asset_lookup)
                handled_structured = True

        for dict_key in ("mappings", "mapping", "stage_mappings", "stage_to_icon", "stages", "stage_to_asset", "stage_assets", "nodes", "objects"):
            sub = raw_map.get(dict_key)
            if isinstance(sub, dict):
                handled_structured = True
                for st_name, val in sub.items():
                    if isinstance(val, str):
                        ref = asset_lookup.get(val, val)
                        add_mapping(st_name, ref)
                    elif isinstance(val, dict):
                        ref = val.get("asset") or val.get("file") or val.get("svg") or val.get("icon") or val.get("path") or val.get("asset_id") or val.get("filename") or ""
                        ref = asset_lookup.get(str(ref), str(ref))
                        if ref:
                            add_mapping(
                                st_name,
                                ref,
                                count=int(first_val(val, ["count", "quantity", "required_count"], 1)),
                                figures=val.get("figures") if isinstance(val.get("figures"), list) else [],
                                match_keys=val.get("aliases") if isinstance(val.get("aliases"), list) else [],
                                placement=str(val.get("placement") or "auto"),
                            )

        # Flat dict: {"Sample Prep": "sample_tube.svg", ...} or {"sample_tube.svg": ["Sample Prep"]}
        if not handled_structured and not stage_mappings:
            meta_keys = {"schema_version", "case_id", "version", "description", "notes", "assets"}
            for k, v in raw_map.items():
                if k in meta_keys:
                    continue
                if isinstance(v, str) and (v.lower().endswith(".svg") or v in asset_lookup):
                    add_mapping(k, asset_lookup.get(v, v))
                elif isinstance(v, dict):
                    ref = v.get("asset") or v.get("file") or v.get("svg") or v.get("icon") or v.get("path") or v.get("asset_id")
                    if ref:
                        add_mapping(
                            k,
                            asset_lookup.get(str(ref), str(ref)),
                            count=int(first_val(v, ["count", "quantity", "required_count"], 1)),
                            figures=v.get("figures") if isinstance(v.get("figures"), list) else [],
                            match_keys=v.get("aliases") if isinstance(v.get("aliases"), list) else [],
                            placement=str(v.get("placement") or "auto"),
                        )
                elif isinstance(v, list) and k.lower().endswith(".svg"):
                    for st in v:
                        add_mapping(str(st), k)

    return {
        "schema_version": "asset-stage-map/v1",
        "case_id": case_id,
        "assets": assets_registry,
        "stage_mappings": stage_mappings,
        "figure_instances": {},
    }


def ensure_defs(root: ET.Element) -> ET.Element:
    for child in root:
        if local_tag(child.tag) == "defs":
            return child
    defs = ET.Element(qtag("defs"))
    root.insert(0, defs)
    return defs


def upsert_unified_arrowhead(defs: ET.Element, style_cfg: Dict[str, Any]) -> str:
    marker_id = style_cfg["connectors"].get("marker_id", "unified-arrowhead")
    arrow_fill = style_cfg["connectors"].get("arrow_fill") or style_cfg["connectors"]["stroke"]

    # Update existing markers in <defs> so existing marker-end links also harmonize
    existing_ids: Set[str] = set()
    for elem in defs.iter():
        if local_tag(elem.tag) == "marker":
            mid = elem.get("id")
            if mid:
                existing_ids.add(mid)
            for child in elem.iter():
                ctag = local_tag(child.tag)
                if ctag in ("path", "polygon", "polyline", "circle"):
                    cur_fill = (get_effective_prop(child, "fill") or "").lower()
                    cur_stroke = (get_effective_prop(child, "stroke") or "").lower()
                    if cur_fill != "none":
                        set_visual_prop(child, "fill", arrow_fill)
                    if cur_stroke and cur_stroke != "none":
                        set_visual_prop(child, "stroke", arrow_fill)

    if marker_id not in existing_ids:
        marker = ET.SubElement(
            defs,
            qtag("marker"),
            {
                "id": marker_id,
                "viewBox": "0 0 10 10",
                "refX": "9",
                "refY": "5",
                "markerWidth": "7",
                "markerHeight": "7",
                "orient": "auto-start-reverse",
            },
        )
        ET.SubElement(marker, qtag("path"), {"d": "M 0 1.5 L 9 5 L 0 8.5 z", "fill": arrow_fill})
    return marker_id


def harmonize_asset_subtree(icon_root: ET.Element, style_cfg: Dict[str, Any]) -> Tuple[ET.Element, Tuple[float, float, float, float]]:
    vx, vy, vw, vh = parse_viewbox(icon_root)
    icon_stroke = style_cfg["icons"]["stroke"]
    icon_accent = style_cfg["icons"]["accent_fill"]
    icon_sw = fmt_num(style_cfg["icons"]["stroke_width"])
    palette_fills = style_cfg["palette"]["series_colors"]
    primary_tint = palette_fills[0] if palette_fills else style_cfg["palette"]["primary"]

    wrapper = ET.Element(qtag("g"))
    for child in icon_root:
        ctag = local_tag(child.tag)
        if ctag in ("metadata", "title", "desc"):
            continue
        cloned = copy.deepcopy(child)
        for el in cloned.iter():
            etag = local_tag(el.tag)
            if etag in ("path", "rect", "circle", "ellipse", "polygon", "polyline", "line"):
                cur_fill = normalize_hex_color(get_effective_prop(el, "fill"))
                cur_stroke = normalize_hex_color(get_effective_prop(el, "stroke"))
                if cur_stroke and cur_stroke not in ("none", "transparent"):
                    set_visual_prop(el, "stroke", icon_stroke)
                    set_visual_prop(el, "stroke-width", icon_sw)
                    set_visual_prop(el, "stroke-linecap", "round")
                    set_visual_prop(el, "stroke-linejoin", "round")
                if cur_fill and cur_fill not in ("none", "transparent", "#FFFFFF"):
                    # Keep light fills light and dark fills accented for crisp readability
                    lum = relative_luminance(cur_fill)
                    if lum is not None and lum > 0.72:
                        set_visual_prop(el, "fill", primary_tint)
                    else:
                        set_visual_prop(el, "fill", icon_accent)
                elif cur_fill is None and etag != "line":
                    if cur_stroke and cur_stroke not in ("none", "transparent"):
                        set_visual_prop(el, "fill", "none")
                    else:
                        set_visual_prop(el, "fill", icon_accent)
        wrapper.append(cloned)
    return wrapper, (vx, vy, vw, vh)


def build_parent_map(root: ET.Element) -> Dict[ET.Element, ET.Element]:
    return {child: parent for parent in root.iter() for child in parent}


def isolate_style(root):
    # Resolve simple embedded classes before changing the diagram. Keep geometry,
    # visibility, non-diagram fills and unrelated CSS intact.
    rules = []
    for css in root.iter(qtag("style")):
        for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css.text or ""):
            for sel in selector.split(","):
                m = re.fullmatch(r"(\w+)?([.#])?([\w-]+)?", sel.strip())
                if m and any(m.groups()):
                    rules.append((m.groups(),parse_inline_style(body)))
    for el in root.iter():
        style = {}
        for (tag, kind, name), props in rules:
            if tag and tag != local_tag(el.tag):
                continue
            if kind == "#" and name != el.get("id"):
                continue
            if kind == "." and name not in el.get("class","").split():
                continue
            style.update(props)
        if style:
            style.update(parse_inline_style(el.get("style")))
            el.set("style",serialize_inline_style(style))


def match_stage_mapping(
    node_info: Dict[str, Any],
    mappings: List[Dict[str, Any]],
    figure_name: str,
) -> Optional[Dict[str, Any]]:
    """Match a diagram node to an assets_map stage rule."""
    candidate_texts = [
        norm_key(node_info.get("stage_label") or ""),
        norm_key(node_info.get("raw_stage_label") or ""),
        norm_key(node_info.get("element_id") or ""),
        norm_key(node_info.get("group_id") or ""),
        norm_key(node_info.get("data_stage") or ""),
    ]
    candidate_texts = [c for c in candidate_texts if c]
    if not candidate_texts:
        return None

    fig_low = figure_name.lower()
    fig_stem = Path(figure_name).stem.lower()

    eligible = []
    for m in mappings:
        figs = [f.lower() for f in m.get("figures", [])]
        if figs and fig_low not in figs and fig_stem not in figs:
            continue
        eligible.append(m)

    # Figure-specific rules take precedence over the generic stage rule.
    for m in sorted(eligible, key=lambda x: not x.get("figures")):
        mkeys = [norm_key(k) for k in m.get("match_keys", [m["stage"]])]
        for ct in candidate_texts:
            if ct in mkeys:
                return m

    # Ambiguous substrings (e.g. Wash / Prewash) must never place an icon.
    return None


def unify_single_svg(
    svg_path: Path,
    out_path: Path,
    style_cfg: Dict[str, Any],
    asset_map: Dict[str, Any],
    terms_rules: Dict[str, Any],
    icon_placement_override: str = "auto",
    replace_existing_icons: bool = False,
) -> Dict[str, Any]:
    tree = ET.parse(svg_path)
    root = tree.getroot()
    vx, vy, vw, vh = parse_viewbox(root)
    if not root.get("viewBox"):
        root.set("viewBox", f"{fmt_num(vx)} {fmt_num(vy)} {fmt_num(vw)} {fmt_num(vh)}")

    # Capture original labels before term normalization for fallback stage matching
    orig_text_map: Dict[ET.Element, str] = {}
    for el in root.iter():
        if local_tag(el.tag) == "text":
            orig_text_map[el] = element_text(el)

    # Step 1: Terminology normalization
    term_changes = apply_terms_to_svg(root, svg_path.name, terms_rules)

    # Step 2: Clean embedded <style> blocks
    isolate_style(root)

    # Step 3: Build parent map & detect nodes, background rects, texts, connectors
    parent_map = build_parent_map(root)
    defs_elements: Set[ET.Element] = set()

    def mark_defs(elem: ET.Element, in_d: bool = False) -> None:
        tag = local_tag(elem.tag)
        now_d = in_d or tag in ("defs", "marker", "clipPath", "mask", "pattern")
        if now_d:
            defs_elements.add(elem)
        for ch in elem:
            mark_defs(ch, now_d)

    mark_defs(root, False)

    bg_rects: List[ET.Element] = []
    node_shapes: List[Dict[str, Any]] = []
    connectors: List[ET.Element] = []
    arrow_heads: List[ET.Element] = []
    texts: List[Dict[str, Any]] = []

    def is_inside_icon_group(el: ET.Element) -> bool:
        cur = parent_map.get(el)
        while cur is not None and cur is not root:
            cls_l = (cur.get("class") or "").lower()
            role_l = (cur.get("data-role") or "").lower()
            layer_l = (cur.get("data-layer") or "").lower()
            if "icon" in cls_l or "asset" in cls_l or role_l in ("icon", "asset") or layer_l == "unified-assets":
                return True
            cur = parent_map.get(cur)
        return False

    for elem in root.iter():
        if elem in defs_elements or elem is root or is_inside_icon_group(elem):
            continue
        tag = local_tag(elem.tag)
        if tag == "rect" and is_background_rect(elem, vw, vh):
            bg_rects.append(elem)
            continue
        if tag in ("rect", "circle", "ellipse", "polygon"):
            bbox = get_shape_bbox(elem)
            if bbox is None:
                continue
            cls_id = ((elem.get("class") or "") + " " + (elem.get("id") or "")).lower()
            # Tiny standalone polygons or explicit arrowheads belong to connectors, not diagram nodes
            if (tag == "polygon" and max(bbox[2], bbox[3]) <= 24.0) or any(
                tok in cls_id for tok in ("arrowhead", "arrow-head", "arrow_head", "marker-head")
            ):
                arrow_heads.append(elem)
                continue
            matrix = world_matrix(elem, parent_map)
            abs_bbox = world_box(matrix, bbox)
            parent = parent_map.get(elem)
            parent_is_group = parent is not None and local_tag(parent.tag) == "g" and parent is not root
            node_shapes.append(
                {
                    "elem": elem,
                    "parent": parent if parent_is_group else root,
                    "parent_is_group": parent_is_group,
                    "local_bbox": bbox,
                    "abs_bbox": abs_bbox,
                    "matrix": matrix,
                    "element_id": elem.get("id") or "",
                    "group_id": (parent.get("id") or "") if parent_is_group else "",
                    "data_stage": elem.get("data-stage") or (parent.get("data-stage") if parent_is_group else "") or "",
                    "texts": [],
                }
            )
        elif tag in ("line", "polyline", "path"):
            fill_val = (get_effective_prop(elem, "fill") or "").strip().lower()
            cls_low = (elem.get("class") or "").lower()
            has_marker = bool(elem.get("marker-end") or elem.get("marker-start"))
            if tag in ("line", "polyline") or fill_val in ("none", "", "transparent") or has_marker or any(
                k in cls_low for k in ("arrow", "edge", "connector", "link", "flow")
            ):
                connectors.append(elem)
        elif tag == "text":
            matrix = world_matrix(elem, parent_map)
            x,y = point(matrix, parse_number(elem.get("x")) or 0, parse_number(elem.get("y")) or 0)
            fs = parse_number(get_effective_prop(elem, "font-size")) or 12.0
            texts.append(
                {
                    "elem": elem,
                    "parent": parent_map.get(elem),
                    "matrix": matrix,
                    "abs_x": x,
                    "abs_y": y,
                    "orig_font_size": fs,
                    "text": element_text(elem),
                    "raw_text": orig_text_map.get(elem, element_text(elem)),
                    "assigned_node": None,
                }
            )

    sibling_count = Counter(n["parent"] for n in node_shapes)
    for tinfo in texts:
        x, y = tinfo["abs_x"], tinfo["abs_y"]
        options = []
        for node in node_shapes:
            bx, by, bw, bh = node["abs_bbox"]
            together = node["parent_is_group"] and tinfo["parent"] is node["parent"]
            inside = bx-2 <= x <= bx+bw+2 and by-2 <= y <= by+bh+2
            if inside or (together and sibling_count[node["parent"]] == 1):
                options.append(((not inside, not together, bw*bh, abs(bx+bw/2-x)), node))
        if options:
            best_node = min(options, key=lambda v:v[0])[1]
            tinfo["assigned_node"] = best_node
            best_node["texts"].append(tinfo)

    # Sort node_shapes in reading order (top-to-bottom, left-to-right) for deterministic palette assignment
    node_shapes.sort(key=lambda n: (round(n["abs_bbox"][1] / 25.0), n["abs_bbox"][0]))

    # Step 4: Style canvas background
    bg_color = style_cfg["palette"]["background"]
    if bg_rects:
        for bgr in bg_rects:
            set_visual_prop(bgr, "fill", bg_color)
            set_visual_prop(bgr, "stroke", "none")
    else:
        st = parse_inline_style(root.get("style"))
        st["background-color"] = bg_color
        root.set("style", serialize_inline_style(st))

    # Step 5: Ensure unified arrowhead markers in <defs>
    defs = ensure_defs(root)
    upsert_unified_arrowhead(defs, style_cfg)

    # Step 6: Assign & apply deterministic stage styles to every node
    palette_list = style_cfg["palette"]["series_colors"]
    stroke_color = style_cfg["palette"]["stroke"]
    stroke_w_str = fmt_num(style_cfg["geometry"]["stroke_width"])
    rx_str = fmt_num(style_cfg["geometry"]["corner_radius"])
    base_text_color = style_cfg["palette"]["text"]
    stage_styles = style_cfg["stage_styles"]

    used_count = len(stage_styles)
    for idx, ninfo in enumerate(node_shapes):
        # Primary label for stage key
        if ninfo["texts"]:
            ninfo["texts"].sort(key=lambda t: t["abs_y"])
            stage_label = ninfo["texts"][0]["text"]
            raw_stage_label = ninfo["texts"][0]["raw_text"]
        else:
            stage_label = ninfo["data_stage"] or ninfo["group_id"] or ninfo["element_id"] or f"node_{idx + 1}"
            raw_stage_label = stage_label

        ninfo["stage_label"] = stage_label
        ninfo["raw_stage_label"] = raw_stage_label
        keys = [norm_key(k) for k in (ninfo["data_stage"], stage_label, raw_stage_label, ninfo["element_id"], ninfo["group_id"]) if k]
        skey = next((k for k in keys if k in stage_styles), norm_key(stage_label) or f"node_{idx + 1}")
        ninfo["elem"].set("data-series-key", skey)
        ninfo["elem"].set("data-series-node", str(idx + 1))
        ninfo["stage_key"] = skey

        # Check terms.csv explicit color override
        term_color = terms_rules.get("term_colors", {}).get(skey)
        if skey not in stage_styles:
            if term_color:
                fill_color = term_color
            else:
                used_fills = Counter(st.get("fill") for st in stage_styles.values() if st.get("fill"))
                fill_color = min(palette_list, key=lambda c: used_fills[c])
            used_count += 1
            stage_styles[skey] = {
                "fill": fill_color,
                "stroke": stroke_color,
                "text_color": choose_readable_text(fill_color, base_text_color),
                "asset_id": None,
            }
        else:
            if term_color:
                stage_styles[skey]["fill"] = term_color
            stage_styles[skey]["stroke"] = stroke_color
            stage_styles[skey]["text_color"] = choose_readable_text(stage_styles[skey]["fill"], base_text_color)

        st_rule = stage_styles[skey]
        elem = ninfo["elem"]
        set_visual_prop(elem, "fill", st_rule["fill"])
        set_visual_prop(elem, "stroke", st_rule["stroke"])
        set_visual_prop(elem, "stroke-width", stroke_w_str)
        if local_tag(elem.tag) == "rect":
            set_visual_prop(elem,"rx",rx_str)
            set_visual_prop(elem,"ry",rx_str)

    # Step 7: Unify connectors & arrows (never fill open paths/lines)
    conn_stroke = style_cfg["connectors"]["stroke"]
    conn_w_str = fmt_num(style_cfg["connectors"]["stroke_width"])
    arrow_fill = style_cfg["connectors"].get("arrow_fill") or conn_stroke
    for conn in connectors:
        conn.set("data-series-role", "connector")
        set_visual_prop(conn, "stroke", conn_stroke)
        set_visual_prop(conn, "stroke-width", conn_w_str)
        set_visual_prop(conn, "stroke-linecap", "round")
        set_visual_prop(conn, "stroke-linejoin", "round")
        if local_tag(conn.tag) in ("line", "polyline", "path"):
            cur_fill = (get_effective_prop(conn, "fill") or "").strip().lower()
            if cur_fill in ("", "none", "transparent") or local_tag(conn.tag) in ("line", "polyline"):
                set_visual_prop(conn, "fill", "none")
    for ah in arrow_heads:
        set_visual_prop(ah, "fill", arrow_fill)
        set_visual_prop(ah, "stroke", "none")

    # Step 8: Unify typography across ALL text & tspan elements
    font_family = style_cfg["typography"]["font_family"]
    title_size = style_cfg["typography"]["title_size"]
    label_size = style_cfg["typography"]["label_size"]
    caption_size = style_cfg["typography"]["caption_size"]
    title_weight = style_cfg["typography"]["title_weight"]
    label_weight = style_cfg["typography"]["label_weight"]
    muted_text = style_cfg["palette"]["muted_text"]

    # Identify top-level title text(s) outside nodes
    standalone_texts = [t for t in texts if t["assigned_node"] is None]
    min_standalone_y = min((t["abs_y"] for t in standalone_texts), default=1e9)

    for tinfo in texts:
        telem = tinfo["elem"]
        cls_id = ((telem.get("class") or "") + " " + (telem.get("id") or "")).lower()
        if tinfo["assigned_node"] is not None:
            ninfo = tinfo["assigned_node"]
            st_rule = stage_styles[ninfo["stage_key"]]
            is_primary_line = (tinfo is ninfo["texts"][0])
            target_size = label_size if is_primary_line else caption_size
            target_weight = label_weight if is_primary_line else "400"
            target_fill = st_rule["text_color"]
        else:
            is_title = (
                "title" in cls_id
                or "heading" in cls_id
                or (tinfo["orig_font_size"] >= label_size + 2 and tinfo["abs_y"] <= min_standalone_y + 30)
                or (tinfo["abs_y"] <= vy + 0.18 * vh and tinfo["orig_font_size"] >= label_size)
            )
            if is_title:
                target_size = title_size
                target_weight = title_weight
                target_fill = choose_readable_text(bg_color, base_text_color)
            else:
                target_size = caption_size
                target_weight = "400"
                target_fill = choose_readable_text(bg_color, muted_text)

        role = ("label" if is_primary_line else "caption") if tinfo["assigned_node"] is not None else ("title" if is_title else "caption")
        telem.set("data-series-role", role)
        if tinfo["assigned_node"]:
            telem.set("data-series-node", tinfo["assigned_node"]["elem"].get("data-series-node"))
        set_visual_prop(telem, "font-family", font_family)
        set_visual_prop(telem, "font-size", fmt_num(target_size))
        set_visual_prop(telem, "font-weight", target_weight)
        set_visual_prop(telem, "fill", target_fill)
        for child in telem.iter():
            if local_tag(child.tag) == "tspan":
                set_visual_prop(child, "font-family", font_family)
                if not child.get("baseline-shift"):
                    set_visual_prop(child,"font-size",fmt_num(target_size))
                if child.get("fill") or "fill" in parse_inline_style(child.get("style")):
                    set_visual_prop(child, "fill", target_fill)

    # Step 9: Embed & place mapped SVG assets from assets_map.json
    embedded_defs: Dict[str, Tuple[float, float, float, float]] = {}
    placed_counts: Dict[str, int] = {}
    placements_log: List[Dict[str, Any]] = []
    warnings: List[str] = []

    mappings = asset_map.get("stage_mappings", [])
    assets_registry = asset_map.get("assets", {})

    def ensure_asset_in_defs(asset_id: str) -> Optional[Tuple[str, Tuple[float, float, float, float]]]:
        ainfo = assets_registry.get(asset_id)
        if not ainfo:
            return None
        sym_id = ainfo["symbol_id"]
        if asset_id in embedded_defs:
            return sym_id, embedded_defs[asset_id]
        src = Path(ainfo["source_path"])
        if not src.is_file():
            warnings.append(f"Asset file missing for {asset_id}: {src}")
            return None
        aroot = ET.parse(src).getroot()
        if ainfo.get("sha256") and hashlib.sha256(src.read_bytes()).hexdigest() != ainfo["sha256"]:
            raise ValueError(f"Changed asset source: {src.name}")
        isolate_style(aroot)
        wrapper, avb = harmonize_asset_subtree(aroot, style_cfg)
        ids = {e.get("id"): sym_id+"-"+e.get("id") for e in wrapper.iter() if e.get("id")}
        for el in wrapper.iter():
            for key, val in list(el.attrib.items()):
                if key == "id":
                    el.set(key,ids[val])
                else:
                    for k,v in ids.items():
                        val = val.replace(f"url(#{k})",f"url(#{v})")
                        if key.endswith("href") and val == "#"+k:
                            val = "#"+v
                    el.set(key,val)
        wrapper.set("id", sym_id)
        wrapper.set("data-asset-id", asset_id)
        wrapper.set("data-source-sha256", ainfo.get("sha256") or "")
        wrapper.set("data-asset-file", ainfo.get("filename", src.name))
        wrapper.set("data-viewbox", " ".join(fmt_num(v) for v in avb))
        # Remove previous definition with same id if re-running on an already unified SVG
        for existing in list(defs):
            if existing.get("id") == sym_id:
                defs.remove(existing)
        defs.append(wrapper)
        embedded_defs[asset_id] = avb
        return sym_id, avb

    # Remove previously injected unified-asset-layer if re-running
    for existing_layer in list(root):
        if existing_layer.get("data-layer") == "unified-assets":
            root.remove(existing_layer)

    asset_layer: Optional[ET.Element] = None
    matched_mapping_stages: Set[str] = set()

    if mappings:
        for ninfo in node_shapes:
            rule = match_stage_mapping(ninfo, mappings, svg_path.name)
            if not rule:
                continue
            asset_id = rule["asset_id"]
            count = int(rule.get("count", 1))
            matched_mapping_stages.add(rule["stage"])
            if count == 0:
                continue
            if count < 0:
                raise ValueError("Negative asset count")

            res = ensure_asset_in_defs(asset_id)
            if res is None:
                continue
            sym_id, (avx, avy, avw, avh) = res
            stage_styles[ninfo["stage_key"]]["asset_id"] = asset_id

            if replace_existing_icons and ninfo["parent_is_group"] and sibling_count[ninfo["parent"]] == 1:
                for ch in list(ninfo["parent"]):
                    cls_l = (ch.get("class") or "").lower()
                    role_l = (ch.get("data-role") or "").lower()
                    if local_tag(ch.tag) == "image" or "icon" in cls_l or role_l == "icon":
                        ninfo["parent"].remove(ch)

            bx, by, bw, bh = ninfo["abs_bbox"]
            target_icon_size = style_cfg["icons"]["size"]
            placement = icon_placement_override if icon_placement_override != "auto" else (rule.get("placement") or style_cfg["icons"].get("placement", "auto"))

            # Compute safe icon size so `count` icons fit cleanly
            gap = 4.0
            max_sz_by_h = max(14.0, bh * 0.50)
            max_sz_by_w = max(14.0, (bw * 0.34 - (count - 1) * gap) / max(1, count))
            sz = min(target_icon_size, max_sz_by_h)

            # Check vertical headroom above first text inside the node
            first_text_y = min((t["abs_y"] for t in ninfo["texts"]), default=by + bh * 0.65)
            first_text_size = ninfo["texts"][0]["orig_font_size"] if ninfo["texts"] else label_size
            approx_text_top = first_text_y - label_size * (abs(ninfo["matrix"][3]) or 1)
            headroom_top = approx_text_top - by

            if placement == "auto":
                if headroom_top >= min(sz, 22.0) + 6.0 and bw >= count * min(sz, 22.0) + (count - 1) * gap + 12.0:
                    chosen_slot = "top"
                    sz = min(sz, headroom_top - 6.0)
                elif bw >= 110.0 and bh >= 34.0:
                    chosen_slot = "left"
                    sz = min(sz, max_sz_by_w, bh - 12.0)
                else:
                    chosen_slot = "above"
                    sz = min(sz, 22.0)
            else:
                chosen_slot = placement
                if chosen_slot in ("left", "right"):
                    sz = min(sz, max_sz_by_w, max(14.0, bh - 10.0))

            sz = max(1.0, min(sz, (bw-10-gap*(count-1))/count))
            total_w = count * sz + (count - 1) * gap

            if chosen_slot == "top":
                start_x = bx + (bw - total_w) / 2.0
                start_y = by + max(3.0, (headroom_top - sz) / 2.0)
            elif chosen_slot == "right":
                start_x = bx + bw - total_w - 8.0
                start_y = by + (bh - sz) / 2.0
            elif chosen_slot == "top-left":
                start_x = bx + 8.0
                start_y = by + 6.0
            elif chosen_slot == "above":
                start_x = bx + (bw - total_w) / 2.0
                start_y = max(vy + 2.0, by - sz - 4.0)
            else:  # left
                start_x = bx + 8.0
                start_y = by + (bh - sz) / 2.0
                # Gently shift centered text slightly right only if it would collide with the left icon
                icon_right_edge = start_x + total_w + 6.0
                for tinfo in ninfo["texts"]:
                    telem = tinfo["elem"]
                    anchor = (get_effective_prop(telem, "text-anchor") or "start").lower()
                    approx_tw = max(10.0, len(tinfo["text"]) * label_size * 0.54)
                    if anchor == "middle":
                        text_left = tinfo["abs_x"] - approx_tw / 2.0
                        if text_left < icon_right_edge:
                            avail_center = icon_right_edge + (bx + bw - 6.0 - icon_right_edge) / 2.0
                            new_local_x = (avail_center - tinfo["matrix"][4]) / (tinfo["matrix"][0] or 1)
                            telem.set("x", fmt_num(new_local_x))
                            for ch in telem:
                                if local_tag(ch.tag) == "tspan" and ch.get("x") is not None:
                                    ch.set("x", fmt_num(new_local_x))
                    elif anchor == "start" and tinfo["abs_x"] < icon_right_edge:
                        new_local_x = (icon_right_edge - tinfo["matrix"][4]) / (tinfo["matrix"][0] or 1)
                        telem.set("x", fmt_num(new_local_x))

            if asset_layer is None:
                asset_layer = ET.SubElement(root, qtag("g"), {"id": "unified-assets-layer", "data-layer": "unified-assets"})

            scale = sz / max(avw, avh, 1.0)
            draw_w = avw * scale
            draw_h = avh * scale

            for c_idx in range(count):
                ix = start_x + c_idx * (sz + gap) + (sz - draw_w) / 2.0
                iy = start_y + (sz - draw_h) / 2.0
                tx_use = ix - avx * scale
                ty_use = iy - avy * scale
                inst_group = ET.SubElement(
                    asset_layer,
                    qtag("g"),
                    {
                        "class": "unified-asset-instance",
                        "data-asset-id": asset_id,
                        "data-asset-file": assets_registry[asset_id].get("filename", ""),
                        "data-stage": rule["stage"],
                        "data-instance-index": str(c_idx + 1),
                        "data-series-node": ninfo["elem"].get("data-series-node"),
                    },
                )
                ET.SubElement(
                    inst_group,
                    qtag("use"),
                    {
                        "href": f"#{sym_id}",
                        f"{{{XLINK_NS}}}href": f"#{sym_id}",
                        "transform": f"translate({fmt_num(tx_use)},{fmt_num(ty_use)}) scale({fmt_num(scale)})",
                    },
                )
                placed_counts[asset_id] = placed_counts.get(asset_id, 0) + 1
                placements_log.append(
                    {
                        "figure": svg_path.name,
                        "stage": rule["stage"],
                        "matched_node_label": ninfo["stage_label"],
                        "asset_id": asset_id,
                        "slot": chosen_slot,
                        "x": round(ix, 2),
                        "y": round(iy, 2),
                        "size": round(sz, 2),
                    }
                )

    # Check if any figure-scoped mapping had zero matched nodes
    for m in mappings:
        figs = [f.lower() for f in m.get("figures", [])]
        if figs and (svg_path.name.lower() in figs or svg_path.stem.lower() in figs):
            if m["stage"] not in matched_mapping_stages:
                warnings.append(
                    f"Figure {svg_path.name} explicitly requested asset '{m['asset_id']}' for stage '{m['stage']}', but no node matched automatically."
                )

    asset_map["figure_instances"][out_path.name] = placed_counts
    asset_map.setdefault("placements", {})[out_path.name] = placements_log

    # Write well-formed UTF-8 SVG
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tree.write(out_path, encoding="utf-8", xml_declaration=True)

    return {
        "input": str(svg_path),
        "output": str(out_path),
        "viewBox": [vx, vy, vw, vh],
        "node_count": len(node_shapes),
        "connector_count": len(connectors),
        "text_count": len(texts),
        "term_changes": term_changes,
        "placed_assets": placed_counts,
        "placements": placements_log,
        "warnings": warnings,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Unify visual style, assets, and terminology across a series of scientific SVG figures.")
    parser.add_argument("--series", nargs="+", required=True, help="Ordered list of input series SVG files")
    parser.add_argument("--style", default=None, help="Path to input style.json")
    parser.add_argument("--reuse-config", default=None, help="Path to previously confirmed reusable style_config.json")
    parser.add_argument("--assets-map", default=None, help="Path to input assets_map.json (or reusable asset_map.json)")
    parser.add_argument("--assets-dir", default=None, help="Directory containing reusable SVG asset files")
    parser.add_argument("--terms", default=None, help="Path to input terms.csv")
    parser.add_argument("--out-dir", required=True, help="Output directory for unified SVG files")
    parser.add_argument("--style-out", default=None, help="Output path for reusable style config JSON")
    parser.add_argument("--asset-map-out", default=None, help="Output path for reusable asset-to-stage map JSON")
    parser.add_argument("--report-out", default=None, help="Optional JSON report path")
    parser.add_argument("--case-id", default="unknown", help="Case ID to embed in exported configs")
    parser.add_argument("--icon-placement", default="auto", choices=["auto", "left", "top", "right", "top-left", "above"])
    parser.add_argument("--replace-existing-icons", action="store_true", help="Remove existing placeholder icons inside matched stage groups")
    parser.add_argument("--filename-prefix", default="", help="Optional prefix for output SVG filenames")
    parser.add_argument("--filename-suffix", default="", help="Optional suffix before .svg for output SVG filenames")
    args = parser.parse_args()

    series_paths = [Path(p) for p in args.series]
    for sp in series_paths:
        if not sp.is_file():
            print(f"ERROR: series SVG not found: {sp}", file=sys.stderr)
            return 2

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    raw_style: Dict[str, Any] = {}
    if args.style and Path(args.style).is_file():
        raw_style = json.loads(Path(args.style).read_text(encoding="utf-8"))

    reuse_cfg: Optional[Dict[str, Any]] = None
    if args.reuse_config and Path(args.reuse_config).is_file():
        reuse_cfg = json.loads(Path(args.reuse_config).read_text(encoding="utf-8"))

    style_cfg = normalize_style_config(
        raw_style=raw_style,
        case_id=args.case_id,
        source_style_file=args.style,
        reuse_config=reuse_cfg,
    )

    terms_rules = load_terms_rules(Path(args.terms)) if args.terms else style_cfg.get("terms", load_terms_rules(None))
    if args.terms:
        terms_rules["source_file"] = Path(args.terms).name
    style_cfg["terms"] = terms_rules

    search_dirs: List[Path] = []
    if args.assets_dir:
        search_dirs.append(Path(args.assets_dir))
    if args.assets_map:
        search_dirs.append(Path(args.assets_map).parent)
    for sp in series_paths:
        if sp.parent not in search_dirs:
            search_dirs.append(sp.parent)

    raw_assets_map: Any = None
    if args.assets_map and Path(args.assets_map).is_file():
        raw_assets_map = json.loads(Path(args.assets_map).read_text(encoding="utf-8"))

    asset_map = parse_assets_map(raw_assets_map, search_dirs, args.case_id)

    if raw_assets_map and not asset_map["stage_mappings"] and "stage_mappings" not in raw_assets_map:
        raise ValueError("No bindings parsed. Read assets_map and supply normalized stage_mappings.")
    # Also incorporate any term->asset bindings from terms.csv if not already mapped
    for t_key, a_ref in terms_rules.get("term_assets", {}).items():
        if not any(norm_key(m["stage"]) == t_key for m in asset_map["stage_mappings"]):
            extra = parse_assets_map({t_key: a_ref}, search_dirs, args.case_id)
            asset_map["assets"].update(extra["assets"])
            asset_map["stage_mappings"].extend(extra["stage_mappings"])

    figure_reports: List[Dict[str, Any]] = []
    all_warnings: List[str] = []
    total_term_changes = 0

    for sp in series_paths:
        out_name = f"{args.filename_prefix}{sp.stem}{args.filename_suffix}.svg"
        out_svg = out_dir / out_name
        frep = unify_single_svg(
            svg_path=sp,
            out_path=out_svg,
            style_cfg=style_cfg,
            asset_map=asset_map,
            terms_rules=terms_rules,
            icon_placement_override=args.icon_placement,
            replace_existing_icons=args.replace_existing_icons,
        )
        figure_reports.append(frep)
        all_warnings.extend(frep["warnings"])
        total_term_changes += len(frep["term_changes"])

    style_out_path = Path(args.style_out) if args.style_out else (out_dir / "style_config.json")
    style_out_path.parent.mkdir(parents=True, exist_ok=True)
    style_out_path.write_text(json.dumps(style_cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    for record in asset_map["assets"].values():
        record["source_path"] = record["filename"]
    asset_map_out_path = Path(args.asset_map_out) if args.asset_map_out else (out_dir / "asset_map.json")
    asset_map_out_path.parent.mkdir(parents=True, exist_ok=True)
    asset_map_out_path.write_text(json.dumps(asset_map, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    summary = {
        "case_id": args.case_id,
        "status": "completed",
        "figures_processed": len(figure_reports),
        "figures": figure_reports,
        "style_config_out": str(style_out_path),
        "asset_map_out": str(asset_map_out_path),
        "total_term_changes": total_term_changes,
        "warnings": all_warnings,
    }

    if args.report_out:
        rp = Path(args.report_out)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
