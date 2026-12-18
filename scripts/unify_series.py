#!/usr/bin/env python3
"""Deterministic SVG series style unification, asset reuse, and terminology engine.

Applies a unified visual specification (palette, typography, stroke widths,
corner radii, arrow markers) across a series of scientific SVG figures, embeds
reusable SVG icon assets from assets_map.json with exact per-node or per-figure
counts and CJK-aware non-overlapping placement, normalizes/protects scientific
terms across <tspan> boundaries from terms.csv, preserves grouping containers
and decorative CSS elements, and exports machine-readable reusable configs.

Pure Python standard library implementation.
"""

from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from svg_utils import (
    CSS3_NAMED_COLORS,
    SVG_NS,
    XLINK_NS,
    apply_matrix,
    arrow_marker_ids,
    arrow_marker_orients,
    inherited_prop,
    is_eligible_for_added_arrowhead,
    is_non_connector_line,
    is_stroke_visible,
    marker_kind,
    unwrap_marker_shape,
    box_contains,
    boxes_overlap,
    build_parent_map,
    canonical_stage_keys,
    choose_readable_text,
    classify_svg_elements,
    compose_matrix,
    contrast_ratio,
    element_text,
    estimate_string_width,
    estimate_text_bbox,
    fmt_num,
    get_effective_prop,
    get_shape_bbox,
    hex_to_rgb,
    is_background_rect,
    local_tag,
    norm_key,
    normalize_hex_color,
    parse_inline_style,
    parse_number,
    parse_viewbox,
    primary_stage_key,
    qtag,
    relative_luminance,
    resolve_css_styles,
    serialize_inline_style,
    set_visual_prop,
    slugify,
    strip_stage_prefix,
    world_box,
    world_matrix,
)

ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)

NAMED_COLORS = CSS3_NAMED_COLORS
DEFAULT_SERIES_PALETTE = [
    "#E6F0F8",
    "#E8F4EE",
    "#FDF2E9",
    "#F3EDF8",
    "#EDF2F7",
    "#FCECEB",
]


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


SOLID_FILL_KEYS = ("node.fill", "nodes.fill", "node_fill", "box_fill", "fill")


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

    original = raw_style or {}
    merged_style = dict(original)
    for section in ("style", "global", "defaults"):
        if isinstance(original.get(section), dict):
            merged_style = {**original[section], **merged_style}
    if isinstance(merged_style.get("palette"), list):
        merged_style["series_colors"] = merged_style["palette"]

    bg = normalize_hex_color(
        first_val(
            merged_style,
            ["palette.background", "colors.background", "background", "background_color", "bg", "canvas_bg", "canvas.background"],
            cfg.get("palette", {}).get("background", "#FFFFFF"),
        )
    ) or "#FFFFFF"

    primary = normalize_hex_color(
        first_val(
            merged_style,
            ["palette.primary", "colors.primary", "primary", "primary_color", "primary_fill", "node.fill", "nodes.fill", "node_fill", "box_fill", "fill", "main_color"],
            cfg.get("palette", {}).get("primary", "#E6F0F8"),
        )
    ) or "#E6F0F8"

    secondary = normalize_hex_color(
        first_val(
            merged_style,
            ["palette.secondary", "colors.secondary", "secondary", "secondary_color", "secondary_fill", "alt_fill"],
            cfg.get("palette", {}).get("secondary", "#E8F4EE"),
        )
    ) or "#E8F4EE"

    accent = normalize_hex_color(
        first_val(
            merged_style,
            ["palette.accent", "colors.accent", "accent", "accent_color", "highlight", "highlight_color"],
            cfg.get("palette", {}).get("accent", "#2B5B84"),
        )
    ) or "#2B5B84"

    neutral = normalize_hex_color(
        first_val(
            merged_style,
            ["palette.neutral", "colors.neutral", "neutral", "neutral_color", "muted_fill"],
            cfg.get("palette", {}).get("neutral", "#F3F4F6"),
        )
    ) or "#F3F4F6"

    text_color = normalize_hex_color(
        first_val(
            merged_style,
            ["text.color", "font.color", "palette.text", "colors.text", "typography.color", "text", "text_color", "font_color", "label_color", "ink"],
            cfg.get("palette", {}).get("text", "#1F2937"),
        )
    ) or "#1F2937"

    muted_text = normalize_hex_color(
        first_val(
            merged_style,
            ["palette.muted_text", "colors.muted_text", "muted_text", "caption_color", "sublabel_color"],
            cfg.get("palette", {}).get("muted_text", "#4B5563"),
        )
    ) or "#4B5563"

    stroke = normalize_hex_color(
        first_val(
            merged_style,
            ["node.stroke", "nodes.stroke", "node_stroke", "palette.stroke", "colors.stroke", "geometry.stroke", "stroke", "stroke_color", "border", "border_color", "outline_color"],
            cfg.get("palette", {}).get("stroke", accent if accent != primary else "#2B5B84"),
        )
    ) or "#2B5B84"

    connector = normalize_hex_color(
        first_val(
            merged_style,
            ["arrow.stroke", "arrow.color", "edge.stroke", "arrows.stroke", "connector.stroke", "connectors.stroke", "connectors.color", "arrows.color", "palette.connector", "connector_color", "arrow_color", "edge_color", "line_color"],
            cfg.get("palette", {}).get("connector", stroke),
        )
    ) or stroke

    raw_series_colors = first_val(
        merged_style,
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
        solid = first_val(merged_style, SOLID_FILL_KEYS)
        if isinstance(solid, str) and not any(k in merged_style for k in ("secondary", "secondary_color", "secondary_fill")):
            ns = normalize_hex_color(solid)
            series_colors = [ns] if ns else [primary, secondary]
        else:
            series_colors = [primary, secondary] + [c for c in DEFAULT_SERIES_PALETTE if c not in (primary, secondary)]
    elif isinstance(raw_series_colors, list):
        primary = series_colors[0]
        if len(series_colors) > 1:
            secondary = series_colors[1]
    elif primary not in series_colors:
        series_colors.insert(0, primary)

    role_colors: Dict[str, str] = dict(cfg.get("palette", {}).get("role_colors", {}))
    for role_dict_path in (
        "palette.role_colors", "palette.stage_colors", "stage_styles", "stage_fills",
        "role_colors", "stage_colors", "category_colors", "node_styles",
    ):
        rd = first_val(merged_style, [role_dict_path], None)
        if isinstance(rd, dict):
            for rk, rv in rd.items():
                ck = primary_stage_key(rk) or norm_key(rk)
                if isinstance(rv, str):
                    nc = normalize_hex_color(rv)
                    if nc:
                        role_colors[ck] = nc
                elif isinstance(rv, dict) and isinstance(rv.get("fill"), str):
                    nc = normalize_hex_color(rv["fill"])
                    if nc:
                        role_colors[ck] = nc

    font_family = str(
        first_val(
            merged_style,
            ["text.font_family", "font_name", "typography.font_family", "typography.family", "font.family", "font_family", "fontFamily", "font"],
            cfg.get("typography", {}).get("font_family", "DejaVu Sans"),
        )
    ).strip()

    title_size = float(
        parse_number(
            str(
                first_val(
                    merged_style,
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
                    merged_style,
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
                    merged_style,
                    ["typography.caption_size", "typography.small_size", "caption_size", "small_size", "sublabel_size"],
                    cfg.get("typography", {}).get("caption_size", max(10.0, label_size - 2.0)),
                )
            )
        )
        or max(10.0, label_size - 2.0)
    )

    title_weight = str(
        first_val(
            merged_style,
            ["typography.title_weight", "title_weight", "title_font_weight"],
            cfg.get("typography", {}).get("title_weight", "700"),
        )
    )
    label_weight = str(
        first_val(
            merged_style,
            ["typography.label_weight", "typography.font_weight", "label_weight", "font_weight"],
            cfg.get("typography", {}).get("label_weight", "600"),
        )
    )

    stroke_width = float(
        parse_number(
            str(
                first_val(
                    merged_style,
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
                    merged_style,
                    ["arrow.stroke_width", "edge.stroke_width", "connectors.stroke_width", "arrows.stroke_width", "connector_width", "arrow_width", "edge_width"],
                    cfg.get("connectors", {}).get("stroke_width", stroke_width),
                )
            )
        )
        or stroke_width
    )

    raw_rx = first_val(
        merged_style,
        ["node.rx", "nodes.rx", "node.corner_radius", "geometry.corner_radius", "geometry.rx", "corner_radius", "border_radius", "rx", "radius"],
        cfg.get("geometry", {}).get("corner_radius", 8),
    )
    parsed_rx = parse_number(str(raw_rx))
    corner_radius = 8.0 if parsed_rx is None else float(parsed_rx)

    icon_size = float(
        parse_number(
            str(
                first_val(
                    merged_style,
                    ["icons.size", "icon_size", "asset_size", "assets.size"],
                    cfg.get("icons", {}).get("size", 28),
                )
            )
        )
        or 28.0
    )

    icon_stroke_width = float(
        parse_number(
            str(
                first_val(
                    merged_style,
                    ["icons.stroke_width", "icon_stroke_width"],
                    cfg.get("icons", {}).get("stroke_width", 1.6),
                )
            )
        )
        or 1.6
    )

    icon_stroke = normalize_hex_color(
        first_val(
            merged_style,
            ["icons.stroke", "icons.color", "icon_color"],
            cfg.get("icons", {}).get("stroke", stroke),
        )
    ) or stroke

    icon_accent = normalize_hex_color(
        first_val(
            merged_style,
            ["icons.accent_fill", "icons.fill", "icon_fill"],
            cfg.get("icons", {}).get("accent_fill", accent),
        )
    ) or accent

    stage_styles = copy.deepcopy(cfg.get("stage_styles", {}))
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
            "has_arrowheads": bool(cfg.get("connectors", {}).get("has_arrowheads", False)),
        },
        "icons": {
            "size": icon_size,
            "stroke_width": icon_stroke_width,
            "stroke": icon_stroke,
            "accent_fill": icon_accent,
            "placement": str(first_val(merged_style, ["icons.placement", "icon_placement"], "auto")),
        },
        "stage_styles": stage_styles,
        "raw_input_style": original if original else cfg.get("raw_input_style", {}),
    }


def load_terms_rules(path: Optional[Path]) -> Dict[str, Any]:
    rules: Dict[str, Any] = {
        "source_file": path.name if path else None,
        "headers": [],
        "replacements": [],
        "protected_terms": [],
        "term_categories": {},
        "term_colors": {},
        "term_assets": {},
    }
    if not path or not path.is_file():
        return rules

    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        headers = [h.strip() for h in (reader.fieldnames or []) if h]
        rules["headers"] = headers
        h_lower = {h.lower(): h for h in headers}

        src_candidates = ("raw", "variant", "alias", "aliases", "source", "original", "from", "old", "nonstandard", "non_standard", "input", "before", "deprecated", "abbr")
        dst_candidates = ("canonical", "canonical_term", "standard", "preferred", "preferred_term", "target", "to", "new", "after", "normalized", "official", "full", "term")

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

            canonical_key = primary_stage_key(dst_val or src_val or (cleaned.get(headers[0], "") if headers else ""))
            if canonical_key:
                if cat_col and cleaned.get(cat_col):
                    rules["term_categories"][canonical_key] = cleaned[cat_col]
                if color_col and cleaned.get(color_col):
                    nc = normalize_hex_color(cleaned[color_col])
                    if nc:
                        rules["term_colors"][canonical_key] = nc
                if asset_col and cleaned.get(asset_col):
                    rules["term_assets"][canonical_key] = cleaned[asset_col]

        repl_pairs.sort(key=lambda p: len(p[0]), reverse=True)
        rules["replacements"] = repl_pairs
    return rules


def build_terms_matcher(terms_rules: Dict[str, Any]) -> Tuple[Optional[re.Pattern], Dict[str, str]]:
    """Build single-pass longest-match regex protecting protected_terms from partial clobbering."""
    pairs = {src: dst for src, dst in terms_rules.get("replacements", []) if src and src != dst}
    protected = list(terms_rules.get("protected_terms", []))
    all_keys = sorted(set(pairs.keys()) | set(protected), key=len, reverse=True)
    if not pairs or not all_keys:
        return None, pairs
    parts = []
    for k in all_keys:
        lwb = r"\b" if re.match(r"^[A-Za-z0-9]", k) else ""
        rwb = r"\b" if re.search(r"[A-Za-z0-9]$", k) else ""
        parts.append(f"{lwb}{re.escape(k)}{rwb}")
    return re.compile("|".join(parts)), pairs


def apply_terms_to_string(text: str, terms_rules: Dict[str, Any]) -> str:
    matcher, pairs = build_terms_matcher(terms_rules)
    if matcher is None or not text:
        return text
    return matcher.sub(lambda m: pairs.get(m.group(0), m.group(0)), text)


def replace_term_in_text(text: str, source: str, target: str) -> str:
    if not text or not source or source == target:
        return text
    if text.strip() == source:
        return text.replace(source, target)
    left_wb = r"\b" if re.match(r"^[A-Za-z0-9]", source) else ""
    right_wb = r"\b" if re.search(r"[A-Za-z0-9]$", source) else ""
    pattern = re.compile(f"{left_wb}{re.escape(source)}{right_wb}")
    return pattern.sub(target, text)


def apply_terms_to_svg(root: ET.Element, figure_name: str, terms_rules: Dict[str, Any]) -> List[Dict[str, str]]:
    """Apply terms.csv across <text> and <tspan> boundaries while locking protected terms."""
    changes: List[Dict[str, str]] = []
    matcher, pairs = build_terms_matcher(terms_rules)
    if matcher is None:
        return changes

    for elem in root.iter():
        if local_tag(elem.tag) != "text":
            continue
        before_full = element_text(elem)
        if not before_full:
            continue

        # Collect mutable string slots in reading order, inserting virtual space for line-break tspans
        slots: List[Tuple[Optional[ET.Element], Optional[str], str]] = []
        if elem.text:
            slots.append((elem, "text", elem.text))
        for child in elem:
            ctag = local_tag(child.tag)
            if ctag == "tspan":
                dy = parse_number(child.get("dy"))
                has_break = (dy is not None and abs(dy) > 0.5) or (child.get("y") is not None and bool(slots))
                if has_break and slots and not slots[-1][2].endswith((" ", "\n", "\t")):
                    first_ch_txt = child.text or ""
                    if not first_ch_txt.startswith((" ", "\n", "\t")):
                        slots.append((None, None, " "))
            if child.text:
                slots.append((child, "text", child.text))
            for grand in child:
                if grand.text:
                    slots.append((grand, "text", grand.text))
                if grand.tail:
                    slots.append((grand, "tail", grand.tail))
            if child.tail:
                slots.append((child, "tail", child.tail))

        joined = "".join(val for _, _, val in slots)
        matches = [m for m in matcher.finditer(joined) if m.group(0) in pairs]
        if not matches:
            continue

        boundaries: List[Tuple[Optional[ET.Element], Optional[str], int, int]] = []
        offset = 0
        for obj, attr, val in slots:
            boundaries.append((obj, attr, offset, offset + len(val)))
            offset += len(val)

        # Apply replacements from right to left so indices stay valid across slots
        for m in reversed(matches):
            replacement = pairs[m.group(0)]
            ms, me = m.start(), m.end()
            placed = False
            for obj, attr, lo, hi in boundaries:
                if hi <= ms or lo >= me:
                    continue
                if obj is None or attr is None:
                    continue
                cur_val = getattr(obj, attr) or ""
                cut_lo = max(0, ms - lo)
                cut_hi = min(len(cur_val), me - lo)
                ins = replacement if not placed else ""
                placed = True
                setattr(obj, attr, cur_val[:cut_lo] + ins + cur_val[cut_hi:])

        after_full = element_text(elem)
        if after_full != before_full:
            changes.append(
                {
                    "figure": figure_name,
                    "element_id": elem.get("id") or "",
                    "before": before_full,
                    "after": after_full,
                }
            )
    return changes


def resolve_asset_file(asset_ref: str, search_dirs: Sequence[Path]) -> Optional[Path]:
    ref_path = Path(asset_ref)
    if ref_path.is_absolute():
        return ref_path if ref_path.is_file() else None
    if ref_path.parent != Path("."):
        return next((d / ref_path for d in search_dirs if (d / ref_path).is_file()), None)
    for d in search_dirs:
        cand2 = d / ref_path.name
        if cand2.is_file():
            return cand2
    if ref_path.is_file():
        return ref_path
    target_low = ref_path.name.lower()
    for d in search_dirs:
        if d.is_dir():
            for p in d.rglob("*.svg"):
                if p.name.lower() == target_low or p.stem.lower() == ref_path.stem.lower():
                    return p
    return None


def _detect_count_and_scope(item: Dict[str, Any]) -> Tuple[int, str]:
    raw_scope = str(item.get("count_scope") or item.get("scope") or "").strip().lower()
    if any(tok in raw_scope for tok in ("figure", "total", "diagram", "panel")):
        scope = "per_figure"
    elif any(tok in raw_scope for tok in ("node", "stage", "each")):
        scope = "per_node"
    elif any(k in item for k in ("total_count", "per_figure_count", "figure_count")) and "count" not in item and "per_node_count" not in item:
        scope = "per_figure"
    else:
        scope = "per_node"

    cnt_val = first_val(
        item,
        ["count", "per_node_count", "total_count", "per_figure_count", "figure_count", "quantity", "n", "required_count"],
        1,
    )
    return int(cnt_val), scope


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
        source = str(resolved) if resolved else asset_ref
        portable = Path(asset_ref).as_posix() if not Path(asset_ref).is_absolute() else fname
        if resolved:
            res_abs = resolved.resolve()
            if not any((d / portable).resolve() == res_abs for d in search_dirs):
                portable = next(
                    (res_abs.relative_to(d.resolve()).as_posix() for d in search_dirs if res_abs.is_relative_to(d.resolve())),
                    fname,
                )
        if not explicit_id:
            for key, entry in assets_registry.items():
                if Path(entry["source_path"]) == Path(source):
                    return key
        stem = explicit_id or str(Path(portable).with_suffix("").as_posix())
        aid = slugify(stem)
        if stem != aid or (not explicit_id and Path(portable).suffix != ".svg"):
            aid += "-" + hashlib.sha256((explicit_id or portable).encode()).hexdigest()[:12]
        if aid in assets_registry and Path(assets_registry[aid]["source_path"]) != Path(source):
            raise ValueError(f"Conflicting sources for asset ID '{aid}': {source}")
        if aid not in assets_registry:
            vb = None
            sha = None
            if resolved and resolved.is_file():
                sha = hashlib.sha256(resolved.read_bytes()).hexdigest()
                try:
                    aroot = ET.parse(resolved).getroot()
                    vx, vy, vw, vh = parse_viewbox(aroot)
                    vb = f"{fmt_num(vx)} {fmt_num(vy)} {fmt_num(vw)} {fmt_num(vh)}"
                except Exception:
                    vb = "0 0 24 24"
            assets_registry[aid] = {
                "asset_id": aid,
                "source_path": source,
                "_portable": portable,
                "filename": fname,
                "sha256": sha,
                "symbol_id": f"asset-{aid}",
                "viewBox": vb,
                "format": Path(fname).suffix.lstrip(".").lower() or "svg",
            }
        return aid

    def add_mapping(
        stage: str,
        asset_ref: str,
        count: int = 1,
        count_scope: str = "per_node",
        figures: Optional[List[str]] = None,
        match_keys: Optional[List[str]] = None,
        placement: str = "auto",
        explicit_asset_id: Optional[str] = None,
    ) -> None:
        aid = register_asset(asset_ref, explicit_asset_id)
        keys = [stage]
        if match_keys:
            keys.extend(match_keys)
        dedup_keys: List[str] = []
        seen: Set[str] = set()
        for k in keys:
            for ck in ([k] + canonical_stage_keys(k)):
                nk = norm_key(ck)
                if nk and nk not in seen:
                    dedup_keys.append(ck)
                    seen.add(nk)
        stage_mappings.append(
            {
                "stage": stage,
                "match_keys": dedup_keys,
                "asset_id": aid,
                "count": int(count),
                "count_scope": count_scope,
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

    if isinstance(raw_map, dict) and raw_map.get("schema_version") == "asset-stage-map/v1":
        out = copy.deepcopy(raw_map)
        out["case_id"] = case_id
        if not isinstance(out.get("figure_instances"), dict):
            out["figure_instances"] = {}
        for aid, ainfo in out.get("assets", {}).items():
            resolved = resolve_asset_file(ainfo.get("source_path") or ainfo.get("filename") or f"{aid}.svg", search_dirs)
            if resolved and resolved.is_file():
                actual_sha = hashlib.sha256(resolved.read_bytes()).hexdigest()
                prev_sha = ainfo.get("previous_sha256") or ainfo.get("sha256")
                source = Path(ainfo.get("source_path") or resolved.name)
                ainfo["_portable"] = resolved.name if source.is_absolute() else source.as_posix()
                ainfo["source_path"] = str(resolved)
                if prev_sha and prev_sha != actual_sha:
                    ainfo["previous_sha256"] = prev_sha
                    ainfo["sha256_changed"] = True
                    ainfo["sha256"] = actual_sha
                    out.setdefault("_drift_warnings", []).append(
                        f"Asset '{aid}' source file '{resolved.name}' changed SHA-256 on reuse: "
                        f"{prev_sha[:12]} -> {actual_sha[:12]} (using updated source digest; verify whole series)"
                    )
                else:
                    ainfo["sha256"] = actual_sha
                    ainfo.pop("previous_sha256", None)
                    ainfo.pop("sha256_changed", None)
        for m in out.get("stage_mappings", []):
            m.setdefault("count_scope", "per_node")
        return out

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
                or item.get("filename")
                or item.get("asset_file")
                or item.get("file")
                or item.get("svg")
                or item.get("icon")
                or item.get("path")
                or item.get("asset_id")
                or ""
            )
            explicit = item.get("asset_id") or (asset_ref if asset_ref in asset_lookup else None)
            if asset_ref in asset_lookup:
                asset_ref = asset_lookup[asset_ref]
            if not stage or not asset_ref:
                continue
            count, scope = _detect_count_and_scope(item)
            figs = item.get("figures") or ([item["figure"]] if isinstance(item.get("figure"), str) else [])
            if figs == ["all"] or figs == ["*"]:
                figs = []
            extra_keys: List[str] = []
            for ek in ("match_text", "match_keys", "aliases", "node_id", "id", "keywords"):
                ev = item.get(ek)
                if isinstance(ev, str):
                    extra_keys.append(ev)
                elif isinstance(ev, list):
                    extra_keys.extend(str(x) for x in ev)
            add_mapping(
                stage=str(stage),
                explicit_asset_id=explicit,
                asset_ref=str(asset_ref),
                count=count,
                count_scope=scope,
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
                    fref = av.get("file") or av.get("filename") or av.get("path") or av.get("svg") or f"{ak}.svg"
                    asset_lookup[ak] = str(fref)
                    register_asset(str(fref), ak)
                    if isinstance(av.get("stages"), list):
                        cnt, sc = _detect_count_and_scope(av)
                        for st in av["stages"]:
                            add_mapping(str(st), str(fref), count=cnt, count_scope=sc, explicit_asset_id=ak)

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
                        add_mapping(st_name, ref, explicit_asset_id=val if val in asset_lookup else None)
                    elif isinstance(val, dict):
                        ref = (
                            val.get("asset") or val.get("filename") or val.get("file")
                            or val.get("svg") or val.get("icon") or val.get("path") or val.get("asset_id") or ""
                        )
                        explicit = val.get("asset_id") or (ref if ref in asset_lookup else None)
                        ref = asset_lookup.get(str(ref), str(ref))
                        if ref:
                            cnt, sc = _detect_count_and_scope(val)
                            add_mapping(
                                st_name,
                                ref,
                                explicit_asset_id=explicit,
                                count=cnt,
                                count_scope=sc,
                                figures=val.get("figures") if isinstance(val.get("figures"), list) else [],
                                match_keys=val.get("aliases") if isinstance(val.get("aliases"), list) else [],
                                placement=str(val.get("placement") or "auto"),
                            )

        if not handled_structured and not stage_mappings:
            meta_keys = {"schema_version", "case_id", "version", "description", "notes", "assets"}
            for k, v in raw_map.items():
                if k in meta_keys:
                    continue
                if isinstance(v, str) and (v.lower().endswith(".svg") or v in asset_lookup):
                    add_mapping(k, asset_lookup.get(v, v))
                elif isinstance(v, dict):
                    ref = (
                        v.get("asset") or v.get("filename") or v.get("file")
                        or v.get("svg") or v.get("icon") or v.get("path") or v.get("asset_id")
                    )
                    if ref:
                        cnt, sc = _detect_count_and_scope(v)
                        add_mapping(
                            k,
                            asset_lookup.get(str(ref), str(ref)),
                            explicit_asset_id=v.get("asset_id") or (ref if ref in asset_lookup else None),
                            count=cnt,
                            count_scope=sc,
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


def upsert_unified_arrowhead(
    root: ET.Element,
    defs: ET.Element,
    style_cfg: Dict[str, Any],
    arrows: Set[str],
    orient: str = "auto-start-reverse",
    marker_id_override: Optional[str] = None,
    recolor_existing: bool = True,
) -> str:
    marker_id = marker_id_override or style_cfg["connectors"].get("marker_id", "unified-arrowhead")
    arrow_fill = style_cfg["connectors"].get("arrow_fill") or style_cfg["connectors"]["stroke"]

    by_id = {e.get("id"): e for e in root.iter() if e.get("id")}
    if recolor_existing:
        for mid in arrows:
            unwrapped = unwrap_marker_shape(by_id[mid])
            if unwrapped is not None:
                set_visual_prop(unwrapped[0], "fill", arrow_fill)
    while marker_id in by_id and (marker_id not in arrows or (by_id[marker_id].get("orient") or "") != orient):
        marker_id += "-arrow"
    if marker_id not in by_id:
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
                "orient": orient,
            },
        )
        ET.SubElement(marker, qtag("path"), {"d": "M 0 1.5 L 9 5 L 0 8.5 z", "fill": arrow_fill})
    return marker_id


def harmonize_asset_subtree(icon_root: ET.Element, style_cfg: Dict[str, Any], sym_id: str) -> Tuple[ET.Element, Tuple[float, float, float, float]]:
    """Harmonize an icon SVG to the series palette and prefix all internal IDs to prevent collisions."""
    resolve_css_styles(icon_root)
    vx, vy, vw, vh = parse_viewbox(icon_root)
    icon_stroke = style_cfg["icons"]["stroke"]
    icon_accent = style_cfg["icons"]["accent_fill"]
    icon_sw = fmt_num(style_cfg["icons"]["stroke_width"])
    palette_fills = style_cfg["palette"]["series_colors"]
    primary_tint = palette_fills[0] if palette_fills else style_cfg["palette"]["primary"]

    wrapper = ET.Element(qtag("g"))
    for prop in ("transform", "display", "visibility", "opacity", "fill-opacity", "stroke-opacity"):
        val = get_effective_prop(icon_root, prop)
        if val:
            wrapper.set(prop, val)
    for child in icon_root:
        ctag = local_tag(child.tag)
        if ctag in ("metadata", "title", "desc", "style"):
            continue
        cloned = copy.deepcopy(child)
        cloned_parents = build_parent_map(cloned)
        cloned_parents[cloned] = icon_root
        for el in cloned.iter():
            etag = local_tag(el.tag)
            if etag in ("path", "rect", "circle", "ellipse", "polygon", "polyline", "line"):
                raw_fill = inherited_prop(el, cloned_parents, "fill")
                raw_stroke = inherited_prop(el, cloned_parents, "stroke")
                fill_op = parse_number(inherited_prop(el, cloned_parents, "fill-opacity"))
                stroke_op = parse_number(inherited_prop(el, cloned_parents, "stroke-opacity"))
                cur_fill = normalize_hex_color(raw_fill)
                cur_stroke = normalize_hex_color(raw_stroke)
                if fill_op is not None and fill_op <= 0.0:
                    cur_fill = "none"
                if stroke_op is not None and stroke_op <= 0.0:
                    cur_stroke = "none"
                if cur_stroke and cur_stroke not in ("none", "transparent") and not str(cur_stroke).startswith("url("):
                    set_visual_prop(el, "stroke", icon_stroke)
                    set_visual_prop(el, "stroke-width", icon_sw)
                    set_visual_prop(el, "stroke-linecap", "round")
                    set_visual_prop(el, "stroke-linejoin", "round")
                elif cur_stroke in ("none", "transparent"):
                    set_visual_prop(el, "stroke", "none")
                if cur_fill and str(cur_fill).startswith("url("):
                    # Keep gradient/pattern reference (IDs will be prefixed below)
                    pass
                elif cur_fill in ("none", "transparent"):
                    set_visual_prop(el, "fill", "none")
                elif cur_fill and cur_fill != "#FFFFFF":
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

    # Prefix all internal IDs (e.g., linearGradient id="g1" -> "asset-sample_tube-g1")
    id_map = {el.get("id"): f"{sym_id}-{el.get('id')}" for el in wrapper.iter() if el.get("id")}
    if id_map:
        for el in wrapper.iter():
            for attr, val in list(el.attrib.items()):
                if attr == "id" and val in id_map:
                    el.set(attr, id_map[val])
                else:
                    new_val = val
                    for old_id, new_id in id_map.items():
                        new_val = new_val.replace(f"url(#{old_id})", f"url(#{new_id})")
                        if attr.endswith("href") and new_val == f"#{old_id}":
                            new_val = f"#{new_id}"
                    if new_val != val:
                        el.set(attr, new_val)

    return wrapper, (vx, vy, vw, vh)


def clean_overridden_style_blocks(root: ET.Element, style_cfg: Dict[str, Any]) -> None:
    """After resolve_css_styles() has inlined every element's computed style, strip
    conflicting visual rules from <style> so unified inline/attribute values win
    while untouched decorative elements retain their inlined CSS colors."""
    target_font = style_cfg["typography"]["font_family"]
    for elem in list(root.iter()):
        if local_tag(elem.tag) == "style" and elem.text:
            css = re.sub(r"/\*.*?\*/", "", elem.text, flags=re.S)
            css = re.sub(r"font-family\s*:[^;{}]+;?", f"font-family: {target_font};", css, flags=re.I)
            css = re.sub(r"(?<![a-zA-Z-])(fill|stroke|stroke-width|font-size|font-weight)\s*:[^;{}]+;?", "", css, flags=re.I)
            elem.text = css


def match_stage_mapping(
    node_info: Dict[str, Any],
    mappings: List[Dict[str, Any]],
    figure_name: str,
) -> Optional[Tuple[int, Dict[str, Any]]]:
    """Match a diagram node to an assets_map stage rule using canonical stage keys."""
    candidate_keys: List[str] = []
    for raw_src in (
        node_info.get("stage_label"),
        node_info.get("raw_stage_label"),
        node_info.get("stage_key"),
        node_info.get("data_stage"),
        node_info.get("element_id"),
        node_info.get("group_id"),
    ):
        for ck in canonical_stage_keys(raw_src or ""):
            if ck not in candidate_keys:
                candidate_keys.append(ck)

    if not candidate_keys:
        return None

    fig_low = figure_name.lower()
    fig_stem = Path(figure_name).stem.lower()

    eligible: List[Tuple[int, Dict[str, Any]]] = []
    for idx, m in enumerate(mappings):
        figs = [f.lower() for f in m.get("figures", [])]
        if figs and fig_low not in figs and fig_stem not in figs:
            continue
        eligible.append((idx, m))

    # Figure-specific rules take precedence over generic series rules
    eligible.sort(key=lambda pair: not bool(pair[1].get("figures")))

    # Pass 1: exact canonical key match
    for idx, m in eligible:
        mkeys: Set[str] = set()
        for k in m.get("match_keys", [m["stage"]]):
            mkeys.update(canonical_stage_keys(k))
            nk = norm_key(k)
            if nk:
                mkeys.add(nk)
        for ct in candidate_keys:
            if ct in mkeys:
                return (idx, m)

    # Pass 2: safe token/substring match (only when unambiguous and len >= 4)
    best: Optional[Tuple[int, int, Dict[str, Any]]] = None
    for idx, m in eligible:
        mkeys = [norm_key(k) for k in m.get("match_keys", [m["stage"]]) if len(norm_key(k)) >= 4]
        for mk in mkeys:
            for ct in candidate_keys:
                if len(ct) >= 4 and (mk in ct or ct in mk):
                    score = min(len(mk), len(ct))
                    if best is None or score > best[0]:
                        best = (score, idx, m)
    return (best[1], best[2]) if best else None


def resolve_stage_key(
    ninfo: Dict[str, Any],
    stage_styles: Dict[str, Dict[str, Any]],
    stage_aliases: Dict[str, List[str]],
    mappings: List[Dict[str, Any]],
    figure_name: str,
    idx: int,
) -> Tuple[str, List[str]]:
    """Resolve a deterministic cross-figure canonical stage key for a node."""
    label_keys: List[str] = []
    for raw_src in (ninfo.get("stage_label"), ninfo.get("raw_stage_label"), ninfo.get("data_stage")):
        for ck in canonical_stage_keys(raw_src or ""):
            if ck not in label_keys:
                label_keys.append(ck)

    cand_keys = list(label_keys)
    for raw_src in (ninfo.get("group_id"), ninfo.get("element_id")):
        for ck in canonical_stage_keys(raw_src or ""):
            if ck not in cand_keys:
                cand_keys.append(ck)

    # 1. Check direct or alias hit against already-registered stage_styles
    for ck in cand_keys:
        if ck in stage_styles:
            return ck, label_keys
    for existing_key in stage_styles:
        existing_aliases = set(canonical_stage_keys(existing_key))
        for a in stage_aliases.get(existing_key, []):
            existing_aliases.update(canonical_stage_keys(a))
        if existing_aliases.intersection(cand_keys):
            return existing_key, label_keys

    # 2. If an asset mapping rule matches this node, align its canonical stage name
    temp_info = {**ninfo, "stage_key": cand_keys[0] if cand_keys else ""}
    matched = match_stage_mapping(temp_info, mappings, figure_name)
    if matched is not None:
        rule_stage_key = primary_stage_key(matched[1]["stage"])
        if rule_stage_key:
            if rule_stage_key in stage_styles:
                return rule_stage_key, label_keys
            for existing_key in stage_styles:
                existing_aliases = set(canonical_stage_keys(existing_key))
                for a in stage_aliases.get(existing_key, []):
                    existing_aliases.update(canonical_stage_keys(a))
                if rule_stage_key in existing_aliases:
                    return existing_key, label_keys
            return rule_stage_key, label_keys

    return (cand_keys[0] if cand_keys else f"node_{idx + 1}"), label_keys


def _place_icons_for_node(
    ninfo: Dict[str, Any],
    count: int,
    style_cfg: Dict[str, Any],
    placement: str,
    vb: Tuple[float, float, float, float],
) -> Tuple[str, float, float, float]:
    """Choose a collision-free icon slot (chosen_slot, start_x, start_y, sz) for a node."""
    vx, vy, vw, vh = vb
    bx, by, bw, bh = ninfo["abs_bbox"]
    label_size = style_cfg["typography"]["label_size"]
    caption_size = style_cfg["typography"]["caption_size"]
    target_icon_size = style_cfg["icons"]["size"]
    gap = 4.0

    # Compute accurate CJK-aware text bounding boxes inside this node
    text_boxes: List[Tuple[float, float, float, float]] = []
    for t_i, tinfo in enumerate(ninfo["texts"]):
        t_fs = label_size if t_i == 0 else caption_size
        tb = estimate_text_bbox(tinfo["elem"], t_fs, tinfo["matrix"])
        tinfo["est_bbox"] = tb
        text_boxes.append(tb)

    min_text_top = min((tb[1] for tb in text_boxes), default=by + bh * 0.55)
    min_text_left = min((tb[0] for tb in text_boxes), default=bx + bw * 0.5)
    max_text_right = max((tb[0] + tb[2] for tb in text_boxes), default=bx + bw * 0.5)
    headroom_top = min_text_top - by
    max_sz_by_h = max(14.0, bh * 0.45)
    max_sz_by_w = max(12.0, (bw - 14.0 - (count - 1) * gap) / max(1, count))

    def try_slot(slot: str) -> Optional[Tuple[str, float, float, float, bool]]:
        if slot == "top":
            avail_h = headroom_top - 6.0
            if avail_h < 14.0:
                return None
            sz = min(target_icon_size, avail_h, max_sz_by_w)
            sz = max(12.0, sz)
            total_w = count * sz + (count - 1) * gap
            if total_w > bw - 10.0:
                return None
            sx = bx + (bw - total_w) / 2.0
            sy = by + max(3.0, (headroom_top - sz) / 2.0)
            ibox = (sx, sy, total_w, sz)
            if not any(boxes_overlap(ibox, tb, pad=2.0) for tb in text_boxes):
                return ("top", sx, sy, sz, False)
            return None

        if slot == "left":
            sz = min(target_icon_size, max_sz_by_h, max(12.0, (bw * 0.34 - (count - 1) * gap) / max(1, count)), max(12.0, bh - 12.0))
            sz = max(12.0, sz)
            total_w = count * sz + (count - 1) * gap
            sx = bx + 8.0
            sy = by + (bh - sz) / 2.0
            icon_right = sx + total_w + 6.0
            if icon_right <= min_text_left - 2.0:
                return ("left", sx, sy, sz, False)
            # Check if shifting texts slightly right still fits inside node box without clipping
            max_tw = max((tb[2] for tb in text_boxes), default=0.0)
            avail_text_w = (bx + bw - 8.0) - icon_right
            if avail_text_w >= max_tw + 2.0:
                return ("left", sx, sy, sz, True)
            return None

        if slot == "right":
            sz = min(target_icon_size, max_sz_by_h, max(12.0, (bw * 0.34 - (count - 1) * gap) / max(1, count)), max(12.0, bh - 12.0))
            sz = max(12.0, sz)
            total_w = count * sz + (count - 1) * gap
            sx = bx + bw - total_w - 8.0
            sy = by + (bh - sz) / 2.0
            if sx >= max_text_right + 4.0:
                return ("right", sx, sy, sz, False)
            return None

        if slot == "top-left":
            sz = min(target_icon_size, max(12.0, headroom_top - 4.0) if headroom_top >= 16.0 else 18.0, max_sz_by_w)
            sz = max(12.0, sz)
            total_w = count * sz + (count - 1) * gap
            sx = bx + 8.0
            sy = by + 5.0
            ibox = (sx, sy, total_w, sz)
            if not any(boxes_overlap(ibox, tb, pad=1.0) for tb in text_boxes):
                return ("top-left", sx, sy, sz, False)
            return None

        if slot == "above":
            sz = min(target_icon_size, 22.0, max_sz_by_w)
            sz = max(12.0, sz)
            total_w = count * sz + (count - 1) * gap
            sx = max(vx + 2.0, min(vx + vw - total_w - 2.0, bx + (bw - total_w) / 2.0))
            sy = max(vy + 2.0, by - sz - 4.0)
            return ("above", sx, sy, sz, False)

        return None

    order = ["top", "left", "right", "top-left", "above"] if placement == "auto" else [placement, "top", "left", "above"]
    chosen = None
    for cand_slot in order:
        res = try_slot(cand_slot)
        if res is not None:
            chosen = res
            break

    if chosen is None:
        # Final fallback: above node clamped inside canvas
        sz = max(12.0, min(target_icon_size, 20.0, max_sz_by_w))
        total_w = count * sz + (count - 1) * gap
        sx = max(vx + 2.0, min(vx + vw - total_w - 2.0, bx + (bw - total_w) / 2.0))
        sy = max(vy + 2.0, by - sz - 4.0)
        return ("above", sx, sy, sz)

    slot_name, sx, sy, sz, need_shift = chosen
    if slot_name == "left" and need_shift:
        total_w = count * sz + (count - 1) * gap
        icon_right_edge = sx + total_w + 6.0
        for tinfo in ninfo["texts"]:
            telem = tinfo["elem"]
            tb = tinfo.get("est_bbox")
            if not tb or tb[0] >= icon_right_edge:
                continue
            anchor = (get_effective_prop(telem, "text-anchor") or "start").lower()
            mat_a = tinfo["matrix"][0] or 1.0
            mat_e = tinfo["matrix"][4]
            if anchor == "middle":
                avail_center = icon_right_edge + (bx + bw - 8.0 - icon_right_edge) / 2.0
                new_local_x = (avail_center - mat_e) / mat_a
            else:
                new_local_x = (icon_right_edge - mat_e) / mat_a
            telem.set("x", fmt_num(new_local_x))
            for ch in telem:
                if local_tag(ch.tag) == "tspan" and ch.get("x") is not None:
                    ch.set("x", fmt_num(new_local_x))

    return (slot_name, sx, sy, sz)


def unify_single_svg(
    svg_path: Path,
    out_path: Path,
    style_cfg: Dict[str, Any],
    asset_map: Dict[str, Any],
    terms_rules: Dict[str, Any],
    icon_placement_override: str = "auto",
    replace_existing_icons: bool = False,
    add_missing_arrowheads: bool = False,
) -> Dict[str, Any]:
    tree = ET.parse(svg_path)
    root = tree.getroot()
    vx, vy, vw, vh = parse_viewbox(root)
    if not root.get("viewBox"):
        root.set("viewBox", f"{fmt_num(vx)} {fmt_num(vy)} {fmt_num(vw)} {fmt_num(vh)}")

    # Capture original text labels before term normalization for fallback matching
    orig_text_map: Dict[ET.Element, str] = {}
    for el in root.iter():
        if local_tag(el.tag) == "text":
            orig_text_map[el] = element_text(el)

    # Step 1: Terminology normalization (cross-<tspan>, protected-term safe)
    term_changes = apply_terms_to_svg(root, svg_path.name, terms_rules)

    # Step 2: Resolve CSS <style> rules onto matched elements BEFORE styling so decorative shapes never turn black
    resolve_css_styles(root)
    clean_overridden_style_blocks(root, style_cfg)

    # Step 3: Classify SVG elements (bg, containers, placeholders, decoratives, nodes, connectors, texts)
    parent_map = build_parent_map(root)
    classified = classify_svg_elements(root, vw, vh, parent_map)
    bg_rects: List[ET.Element] = classified["bg_rects"]
    containers: List[Dict[str, Any]] = classified["containers"]
    placeholder_groups: Set[ET.Element] = classified["placeholder_groups"]
    node_shapes: List[Dict[str, Any]] = classified["node_shapes"]
    connectors: List[ET.Element] = classified["connectors"]
    arrow_heads: List[ET.Element] = classified["arrow_heads"]
    texts: List[Dict[str, Any]] = classified["texts"]

    for tinfo in texts:
        tinfo["raw_text"] = orig_text_map.get(tinfo["elem"], tinfo["text"])

    # Associate texts with stage nodes ONLY (never let containers steal stage labels)
    sibling_count = Counter(n["parent"] for n in node_shapes)
    for tinfo in texts:
        x, y = tinfo["abs_x"], tinfo["abs_y"]
        options = []
        for ninfo in node_shapes:
            bx, by, bw, bh = ninfo["abs_bbox"]
            together = ninfo["parent_is_group"] and tinfo["parent"] is ninfo["parent"]
            inside = (bx - 4) <= x <= (bx + bw + 4) and (by - 4) <= y <= (by + bh + 10)
            if inside or (together and sibling_count[ninfo["parent"]] == 1):
                options.append(((not inside, not together, bw * bh, abs(bx + bw / 2.0 - x)), ninfo))
        if options:
            best_node = min(options, key=lambda v: v[0])[1]
            tinfo["assigned_node"] = best_node
            best_node["texts"].append(tinfo)

    # Sort node_shapes in reading order (top-to-bottom, left-to-right) for deterministic palette assignment
    node_shapes.sort(key=lambda n: (round(n["abs_bbox"][1] / 25.0), n["abs_bbox"][0]))

    # Step 4: Style canvas background & containers subtly (containers NEVER get opaque stage fills)
    bg_color = style_cfg["palette"]["background"]
    if bg_rects:
        for bgr in bg_rects:
            set_visual_prop(bgr, "fill", bg_color)
            set_visual_prop(bgr, "stroke", "none")
    else:
        st = parse_inline_style(root.get("style"))
        st["background-color"] = bg_color
        root.set("style", serialize_inline_style(st))

    neutral_fill = style_cfg["palette"]["neutral"]
    muted_stroke = style_cfg["palette"]["muted_text"]
    container_sw = fmt_num(max(1.0, style_cfg["geometry"]["stroke_width"] * 0.75))
    rx_str = fmt_num(style_cfg["geometry"]["corner_radius"])
    for cinfo in containers:
        cel = cinfo["elem"]
        cel.set("data-series-role", "container")
        cur_cfill = (get_effective_prop(cel, "fill") or "").strip().lower()
        if cur_cfill in ("none", "transparent"):
            set_visual_prop(cel, "fill", "none")
        else:
            set_visual_prop(cel, "fill", neutral_fill)
            set_visual_prop(cel, "fill-opacity", "0.45")
        set_visual_prop(cel, "stroke", muted_stroke)
        set_visual_prop(cel, "stroke-width", container_sw)
        if local_tag(cel.tag) == "rect":
            set_visual_prop(cel, "rx", rx_str)
            set_visual_prop(cel, "ry", rx_str)

    # Step 5: Ensure unified arrowhead markers in <defs> (preserving marker-start orient="auto")
    defs = ensure_defs(root)
    arrow_orients = arrow_marker_orients(root)
    arrows = set(arrow_orients)
    unified_marker_id = upsert_unified_arrowhead(root, defs, style_cfg, arrows)
    need_auto_start = any(
        not is_non_connector_line(c, parent_map)
        and marker_kind(c, "marker-start", arrows, arrow_orients) == "arrow-auto"
        for c in connectors
    )
    unified_marker_auto_id = (
        upsert_unified_arrowhead(
            root,
            defs,
            style_cfg,
            arrows,
            orient="auto",
            marker_id_override=f"{style_cfg['connectors'].get('marker_id', 'unified-arrowhead')}-auto",
            recolor_existing=False,
        )
        if need_auto_start
        else unified_marker_id
    )

    # Step 6: Assign & apply deterministic cross-figure stage styles to every stage node
    palette_list = style_cfg["palette"]["series_colors"]
    raw_style = style_cfg.get("raw_input_style", {})
    solid = len(palette_list) == 1 and any(
        first_val(section, SOLID_FILL_KEYS) is not None
        for section in (raw_style, *(raw_style.get(k, {}) for k in ("style", "global", "defaults")))
    )
    stroke_color = style_cfg["palette"]["stroke"]
    stroke_w_str = fmt_num(style_cfg["geometry"]["stroke_width"])
    base_text_color = style_cfg["palette"]["text"]
    stage_styles = style_cfg["stage_styles"]
    stage_aliases = style_cfg.setdefault("stage_aliases", {})
    mappings = asset_map.get("stage_mappings", [])

    for idx, ninfo in enumerate(node_shapes):
        if ninfo["texts"]:
            ninfo["texts"].sort(key=lambda t: t["abs_y"])
            stage_label = ninfo["texts"][0]["text"]
            raw_stage_label = ninfo["texts"][0]["raw_text"]
        else:
            stage_label = ninfo["data_stage"] or ninfo["group_id"] or ninfo["element_id"] or f"node_{idx + 1}"
            raw_stage_label = stage_label

        ninfo["stage_label"] = stage_label
        ninfo["raw_stage_label"] = raw_stage_label
        skey, label_aliases = resolve_stage_key(ninfo, stage_styles, stage_aliases, mappings, svg_path.name, idx)
        ninfo["stage_key"] = skey
        ninfo["elem"].set("data-series-key", skey)
        ninfo["elem"].set("data-series-node", str(idx + 1))

        term_color = next((terms_rules.get("term_colors", {}).get(k) for k in [skey] + label_aliases if k in terms_rules.get("term_colors", {})), None)
        if skey not in stage_styles:
            if term_color:
                fill_color = term_color
            elif solid:
                fill_color = palette_list[0]
            else:
                used_fills = Counter(str(st.get("fill") or "").upper() for st in stage_styles.values() if st.get("fill"))
                unused_palette = [c for c in palette_list if str(c).upper() not in used_fills]
                if unused_palette:
                    fill_color = unused_palette[0]
                else:
                    overflow_pool = [
                        style_cfg["palette"].get("neutral") or "#F3F4F6",
                        "#F3F4F6",
                        "#F3E8FF",
                        "#FCE7F3",
                        "#ECFEFF",
                        "#FEF9C3",
                        "#E0E7FF",
                    ]
                    unused_overflow = [c for c in overflow_pool if c and str(c).upper() not in used_fills]
                    fill_color = unused_overflow[0] if unused_overflow else min(palette_list, key=lambda c: used_fills[str(c).upper()])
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

        existing_a = set(stage_aliases.get(skey, []))
        existing_a.update(label_aliases)
        if existing_a:
            stage_aliases[skey] = sorted(existing_a)

        st_rule = stage_styles[skey]
        elem = ninfo["elem"]
        set_visual_prop(elem, "fill", st_rule["fill"])
        set_visual_prop(elem, "stroke", st_rule["stroke"])
        set_visual_prop(elem, "stroke-width", stroke_w_str)
        if local_tag(elem.tag) == "rect":
            set_visual_prop(elem, "rx", rx_str)
            set_visual_prop(elem, "ry", rx_str)

    warnings: List[str] = []
    # Step 7: Unify connectors & arrows (never invent arrows unless explicitly authorized)
    conn_stroke = style_cfg["connectors"]["stroke"]
    conn_w_str = fmt_num(style_cfg["connectors"]["stroke_width"])
    arrow_fill = style_cfg["connectors"].get("arrow_fill") or conn_stroke
    node_boxes = [n["abs_bbox"] for n in node_shapes]
    ah_centers: List[Tuple[float, float]] = []
    for ah in arrow_heads:
        ah_bb = get_shape_bbox(ah)
        if ah_bb is not None:
            wb = world_box(world_matrix(ah, parent_map), ah_bb)
            ah_centers.append((wb[0] + wb[2] / 2.0, wb[1] + wb[3] / 2.0))
    for conn in connectors:
        if is_non_connector_line(conn, parent_map) or not is_stroke_visible(conn, parent_map):
            conn.set("data-series-role", "guide")
            continue
        conn.set("data-series-role", "connector")
        set_visual_prop(conn, "stroke", conn_stroke)
        set_visual_prop(conn, "stroke-width", conn_w_str)
        set_visual_prop(conn, "stroke-linecap", "round")
        set_visual_prop(conn, "stroke-linejoin", "round")
        ctag = local_tag(conn.tag)
        if ctag in ("line", "polyline", "path"):
            cur_fill = (get_effective_prop(conn, "fill") or "").strip().lower()
            if cur_fill in ("", "none", "transparent") or ctag in ("line", "polyline"):
                set_visual_prop(conn, "fill", "none")
            for key in ("marker-start", "marker-end"):
                kind = marker_kind(conn, key, arrows, arrow_orients)
                if kind == "none" and conn.get(key):
                    set_visual_prop(conn, key, "none")
                elif kind == "arrow-auto":
                    set_visual_prop(conn, key, f"url(#{unified_marker_auto_id})")
                elif kind == "arrow":
                    set_visual_prop(conn, key, f"url(#{unified_marker_id})")
                elif add_missing_arrowheads and key == "marker-end" and not kind:
                    if is_eligible_for_added_arrowhead(conn, parent_map, node_boxes, ah_centers, texts=texts):
                        set_visual_prop(conn, key, f"url(#{unified_marker_id})")
                    elif not any(get_effective_prop(conn, prop) for prop in ("marker-start", "marker-mid")):
                        warnings.append(f"{svg_path.name}: skipped uncertain edge {conn.get('id') or 'without ID'}; inspect direction.")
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
            target_fill = st_rule["text_color"] if is_primary_line else choose_readable_text(st_rule["fill"], muted_text)
            role = "label" if is_primary_line else "caption"
            telem.set("data-series-node", ninfo["elem"].get("data-series-node") or "")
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
                role = "title"
            else:
                target_size = caption_size
                target_weight = "400"
                target_fill = choose_readable_text(bg_color, muted_text)
                role = "caption"

        telem.set("data-series-role", role)
        set_visual_prop(telem, "font-family", font_family)
        set_visual_prop(telem, "font-size", fmt_num(target_size))
        set_visual_prop(telem, "font-weight", target_weight)
        set_visual_prop(telem, "fill", target_fill)
        for child in telem.iter():
            if local_tag(child.tag) == "tspan":
                set_visual_prop(child, "font-family", font_family)
                if not child.get("baseline-shift"):
                    set_visual_prop(child, "font-size", fmt_num(target_size))
                if child.get("fill") or "fill" in parse_inline_style(child.get("style")):
                    set_visual_prop(child, "fill", target_fill)

    # Step 9: Embed & place mapped SVG assets (supporting both per_node and per_figure quotas)
    embedded_defs: Dict[str, Tuple[float, float, float, float]] = {}
    placed_counts: Dict[str, int] = {}
    placements_log: List[Dict[str, Any]] = []
    removed_placeholders: List[str] = []
    removed_uses: List[str] = []
    assets_registry = asset_map.get("assets", {})

    reserved = {el.get("id") for el in root.iter() if el.get("id")}
    for info in assets_registry.values():
        info.get("figure_symbols", {}).pop(out_path.name, None)

    def ensure_asset_in_defs(asset_id: str) -> Optional[Tuple[str, Tuple[float, float, float, float]]]:
        ainfo = assets_registry.get(asset_id)
        if not ainfo:
            return None
        sym_id = ainfo.get("figure_symbols", {}).get(out_path.name, ainfo["symbol_id"])
        if asset_id in embedded_defs:
            return sym_id, embedded_defs[asset_id]
        src = Path(ainfo["source_path"])
        if not src.is_file():
            warnings.append(f"Asset file missing for {asset_id}: {src}")
            return None
        raw_bytes = src.read_bytes()
        actual_sha = hashlib.sha256(raw_bytes).hexdigest()
        aroot = ET.fromstring(raw_bytes)
        suffixes = [""] + ["-" + n.get("id") for n in aroot.iter() if n.get("id")]
        while any(sym_id + suffix in reserved for suffix in suffixes):
            sym_id += "-icon"
        if sym_id != ainfo["symbol_id"]:
            ainfo.setdefault("figure_symbols", {})[out_path.name] = sym_id
        reserved.update(sym_id + suffix for suffix in suffixes)
        wrapper, avb = harmonize_asset_subtree(aroot, style_cfg, sym_id)
        wrapper.set("id", sym_id)
        wrapper.set("data-asset-id", asset_id)
        wrapper.set("data-source-sha256", actual_sha)
        wrapper.set("data-asset-file", ainfo.get("filename", src.name))
        wrapper.set("data-viewbox", " ".join(fmt_num(v) for v in avb))
        if ainfo.get("sha256") and ainfo["sha256"] != actual_sha:
            warnings.append(
                f"Asset '{asset_id}' source SHA-256 changed before embed: {ainfo['sha256'][:12]} -> {actual_sha[:12]}"
            )
            ainfo.setdefault("previous_sha256", ainfo["sha256"])
            ainfo["sha256_changed"] = True
        ainfo["sha256"] = actual_sha
        defs.append(wrapper)
        embedded_defs[asset_id] = avb
        return sym_id, avb

    for existing_layer in list(root):
        if (existing_layer.get("data-layer") == "unified-assets" and len(existing_layer)
                and all(ch.get("class") == "unified-asset-instance" for ch in existing_layer)):
            root.remove(existing_layer)

    asset_layer: Optional[ET.Element] = None
    matched_mapping_stages: Set[str] = set()

    if mappings:
        # First pass: match nodes to rules and compute exact per-node allocation (handling per_figure quotas)
        rule_to_nodes: Dict[int, List[Dict[str, Any]]] = {}
        node_to_rule: Dict[int, Tuple[int, Dict[str, Any]]] = {}
        for n_idx, ninfo in enumerate(node_shapes):
            hit = match_stage_mapping(ninfo, mappings, svg_path.name)
            if hit is not None:
                r_idx, rule = hit
                rule_to_nodes.setdefault(r_idx, []).append(ninfo)
                node_to_rule[n_idx] = (r_idx, rule)
                matched_mapping_stages.add(rule["stage"])

        # Determine exact icon count for each matched node
        node_allocations: Dict[int, int] = {}
        for r_idx, matched_nodes in rule_to_nodes.items():
            rule = mappings[r_idx]
            req_count = int(rule.get("count", 1))
            if req_count < 0:
                raise ValueError(f"Negative asset count for stage {rule['stage']}: {req_count}")
            scope = rule.get("count_scope", "per_node")
            if scope == "per_figure" and len(matched_nodes) > 0:
                base_q, rem_q = divmod(req_count, len(matched_nodes))
                for pos, mn in enumerate(matched_nodes):
                    n_i = node_shapes.index(mn)
                    node_allocations[n_i] = base_q + (1 if pos < rem_q else 0)
            else:
                for mn in matched_nodes:
                    n_i = node_shapes.index(mn)
                    node_allocations[n_i] = req_count

        # Second pass: place assets cleanly and optionally remove old placeholder icons
        for n_idx, ninfo in enumerate(node_shapes):
            if n_idx not in node_to_rule:
                continue
            _, rule = node_to_rule[n_idx]
            count = node_allocations.get(n_idx, 0)
            if count <= 0:
                continue
            asset_id = rule["asset_id"]
            res = ensure_asset_in_defs(asset_id)
            if res is None:
                continue
            sym_id, (avx, avy, avw, avh) = res
            stage_styles[ninfo["stage_key"]]["asset_id"] = asset_id

            if replace_existing_icons and ninfo["parent_is_group"] and sibling_count[ninfo["parent"]] == 1:
                for ch in list(ninfo["parent"]):
                    if ch is ninfo["elem"] or local_tag(ch.tag) == "text":
                        continue
                    cls_l = (ch.get("class") or "").lower()
                    role_l = (ch.get("data-role") or "").lower()
                    if (
                        ch in placeholder_groups
                        or local_tag(ch.tag) in ("image", "use")
                        or "icon" in cls_l
                        or role_l == "icon"
                    ):
                        removed_placeholders.append(ch.get("id") or local_tag(ch.tag))
                        removed_uses.extend(u.get("id") or "use" for u in ch.iter() if local_tag(u.tag) == "use")
                        ninfo["parent"].remove(ch)

            placement = (
                icon_placement_override
                if icon_placement_override != "auto"
                else (rule.get("placement") or style_cfg["icons"].get("placement", "auto"))
            )
            chosen_slot, start_x, start_y, sz = _place_icons_for_node(
                ninfo=ninfo,
                count=count,
                style_cfg=style_cfg,
                placement=placement,
                vb=(vx, vy, vw, vh),
            )
            gap = 4.0

            if asset_layer is None:
                layer_id = "unified-assets-layer"
                while layer_id in reserved:
                    layer_id += "-layer"
                asset_layer = ET.SubElement(root, qtag("g"), {"id": layer_id, "data-layer": "unified-assets"})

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
                        "data-series-node": ninfo["elem"].get("data-series-node") or "",
                        "data-instance-index": str(c_idx + 1),
                    },
                )
                ET.SubElement(
                    inst_group,
                    qtag("use"),
                    {
                        "href": f"#{sym_id}",
                        f"{{{XLINK_NS}}}href": f"#{sym_id}",
                        "transform": f"translate({fmt_num(tx_use)},{fmt_num(ty_use)}) scale({scale:.9g})",
                    },
                )
                placed_counts[asset_id] = placed_counts.get(asset_id, 0) + 1
                placements_log.append(
                    {
                        "figure": svg_path.name,
                        "stage": rule["stage"],
                        "matched_node_label": ninfo["stage_label"],
                        "asset_id": asset_id,
                        "count_scope": rule.get("count_scope", "per_node"),
                        "slot": chosen_slot,
                        "x": round(ix, 2),
                        "y": round(iy, 2),
                        "size": round(sz, 2),
                    }
                )

    for m in mappings:
        figs = [f.lower() for f in m.get("figures", [])]
        if figs and (svg_path.name.lower() in figs or svg_path.stem.lower() in figs):
            if m["stage"] not in matched_mapping_stages:
                warnings.append(
                    f"Figure {svg_path.name} explicitly requested asset '{m['asset_id']}' for stage '{m['stage']}', but no node matched automatically."
                )

    asset_map["figure_instances"][out_path.name] = placed_counts
    asset_map.setdefault("placements", {})[out_path.name] = placements_log

    # Write well-formed UTF-8 SVG WITHOUT mutating <text>/<tspan> whitespace!
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tree.write(out_path, encoding="utf-8", xml_declaration=True)

    return {
        "input": str(svg_path),
        "output": str(out_path),
        "viewBox": [vx, vy, vw, vh],
        "node_count": len(node_shapes),
        "container_count": len(containers),
        "decorative_count": len(classified["decoratives"]),
        "connector_count": len(connectors),
        "text_count": len(texts),
        "removed_placeholders": removed_placeholders,
        "removed_uses": removed_uses,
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
    parser.add_argument(
        "--add-missing-arrowheads",
        action="store_true",
        help="Explicitly authorize adding marker-end arrowheads to unmarked node-to-node flowchart connectors (excludes scale bars, axes, and ticks)",
    )
    parser.add_argument(
        "--arrow-figures",
        nargs="*",
        default=[],
        help="Optional filenames/stems restricting --add-missing-arrowheads to specific figures in --series",
    )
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
        raw_style = json.loads(Path(args.style).read_text(encoding="utf-8-sig"))

    reuse_cfg: Optional[Dict[str, Any]] = None
    if args.reuse_config and Path(args.reuse_config).is_file():
        reuse_cfg = json.loads(Path(args.reuse_config).read_text(encoding="utf-8-sig"))

    style_cfg = normalize_style_config(
        raw_style=raw_style,
        case_id=args.case_id,
        source_style_file=args.style,
        reuse_config=reuse_cfg,
    )

    if args.terms:
        terms_rules = load_terms_rules(Path(args.terms))
    elif reuse_cfg and isinstance(reuse_cfg.get("terms"), dict):
        terms_rules = reuse_cfg["terms"]
    else:
        terms_rules = load_terms_rules(None)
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
        raw_assets_map = json.loads(Path(args.assets_map).read_text(encoding="utf-8-sig"))

    try:
        asset_map = parse_assets_map(raw_assets_map, search_dirs, args.case_id)
    except ValueError as exc:
        parser.error(str(exc))

    for t_key, a_ref in terms_rules.get("term_assets", {}).items():
        if not any(primary_stage_key(m["stage"]) == t_key for m in asset_map["stage_mappings"]):
            extra = parse_assets_map({t_key: a_ref}, search_dirs, args.case_id)
            for aid, info in extra["assets"].items():
                if aid in asset_map["assets"] and info["source_path"] != asset_map["assets"][aid]["source_path"]:
                    raise ValueError(f"Conflicting term asset ID '{aid}'")
                asset_map["assets"].setdefault(aid, info)
            asset_map["stage_mappings"].extend(extra["stage_mappings"])

    figure_reports: List[Dict[str, Any]] = []
    all_warnings: List[str] = list(asset_map.pop("_drift_warnings", []))
    total_term_changes = 0

    # Descriptive metadata only: record whether any visible non-guide connector carries a forward arrowhead.
    # This flag NEVER automatically injects arrowheads into unmarked figures unless --add-missing-arrowheads is passed.
    if not style_cfg["connectors"].get("has_arrowheads"):
        for sp in series_paths:
            root = ET.parse(sp).getroot()
            resolve_css_styles(root)
            arrows = arrow_marker_ids(root)
            if not arrows:
                continue
            pm = build_parent_map(root)
            _, _, width, height = parse_viewbox(root)
            lines = classify_svg_elements(root, width, height, pm)["connectors"]
            if any(
                not is_non_connector_line(c, pm)
                and is_stroke_visible(c, pm)
                and marker_kind(c, "marker-end", arrows) == "arrow"
                for c in lines
            ):
                style_cfg["connectors"]["has_arrowheads"] = True
                break

    allow_arrow_set = {x.lower() for x in args.arrow_figures}
    for sp in series_paths:
        out_name = f"{args.filename_prefix}{sp.stem}{args.filename_suffix}.svg"
        out_svg = out_dir / out_name
        allow_arrows_here = bool(args.add_missing_arrowheads) and (
            not allow_arrow_set or sp.name.lower() in allow_arrow_set or sp.stem.lower() in allow_arrow_set
        )
        frep = unify_single_svg(
            svg_path=sp,
            out_path=out_svg,
            style_cfg=style_cfg,
            asset_map=asset_map,
            terms_rules=terms_rules,
            icon_placement_override=args.icon_placement,
            replace_existing_icons=args.replace_existing_icons,
            add_missing_arrowheads=allow_arrows_here,
        )
        figure_reports.append(frep)
        all_warnings.extend(frep["warnings"])
        total_term_changes += len(frep["term_changes"])

    # Keep portable relative filenames in exported asset_map.json
    export_asset_map = copy.deepcopy(asset_map)
    for ainfo in export_asset_map.get("assets", {}).values():
        if ainfo.get("filename"):
            ainfo["source_path"] = ainfo.pop("_portable", ainfo["filename"])

    style_out_path = Path(args.style_out) if args.style_out else (out_dir / "style_config.json")
    style_out_path.parent.mkdir(parents=True, exist_ok=True)
    style_out_path.write_text(json.dumps(style_cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    asset_map_out_path = Path(args.asset_map_out) if args.asset_map_out else (out_dir / "asset_map.json")
    asset_map_out_path.parent.mkdir(parents=True, exist_ok=True)
    asset_map_out_path.write_text(json.dumps(export_asset_map, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    summary = {
        "case_id": args.case_id,
        "status": "completed",
        "figures_processed": len(figure_reports),
        "figures": figure_reports,
        "style_config_out": str(style_out_path),
        "asset_map_out": str(asset_map_out_path),
        "asset_map_input": str(Path(args.assets_map).resolve()) if args.assets_map else None,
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
