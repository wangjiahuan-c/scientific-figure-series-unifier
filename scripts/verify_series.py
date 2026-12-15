#!/usr/bin/env python3
"""Automated QA, geometry/href/connector verifier, and contract checker for unified scientific figure series.

Checks all four evaluation dimensions:
  1. Specified objects, actual <use> href & normalized asset geometry (ignoring authorized recoloring,
     never trusting data-asset-id alone), per-node placement, and exact instance counts
  2. Cross-figure visual consistency (font family, palette, stroke, rx, canonical stages)
  3. Scientific content & topology preservation (orientation, real stage node counts, directed
     connector start/end/direction graph with 0 false positives on equivalent paths/legal moves,
     container & decorative protection, exact text & protected terms.csv)
  4. Deliverable completeness & SVG-to-PNG preview consistency (duplicate/broken SVG IDs, PNG
     CRC/zlib/aspect/non-blank, embedded svg_sha256 & live pixel-diff stale-preview detection,
     structured repair_actions, reusable configs, and output_contract in result.json)
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import io
import json
import math
import re
import struct
import sys
import tempfile
import xml.etree.ElementTree as ET
import zlib
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from render_previews import read_png_text_chunks, render_with_pillow_fallback
from svg_utils import (
    NUM_RE,
    apply_matrix,
    boxes_overlap,
    build_parent_map,
    canonical_stage_keys,
    classify_svg_elements,
    element_text,
    estimate_text_bbox,
    get_effective_prop,
    get_shape_bbox,
    local_tag,
    norm_key,
    normalize_hex_color,
    parse_number,
    parse_path_geometry,
    parse_viewbox,
    primary_stage_key,
    resolve_css_styles,
    world_box,
    world_matrix,
)
from unify_series import apply_terms_to_string, load_terms_rules, match_stage_mapping

PNG_SIG = b"\x89PNG\r\n\x1a\n"
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"


def svg_orientation(vw: float, vh: float) -> str:
    if abs(vw - vh) <= 0.05 * max(vw, vh, 1.0):
        return "square"
    return "landscape" if vw > vh else "portrait"


def _is_visible(el: ET.Element, parent_map: Dict[ET.Element, ET.Element]) -> bool:
    cur: Optional[ET.Element] = el
    while cur is not None:
        if get_effective_prop(cur, "display") == "none" or get_effective_prop(cur, "visibility") in ("hidden", "collapse"):
            return False
        op = parse_number(get_effective_prop(cur, "opacity"))
        if op is not None and op <= 0.0:
            return False
        cur = parent_map.get(cur)
    return True


def _dist_pt_to_bbox(pt: Tuple[float, float], bbox: Tuple[float, float, float, float]) -> float:
    px, py = pt
    bx, by, bw, bh = bbox
    dx = max(bx - px, 0.0, px - (bx + bw))
    dy = max(by - py, 0.0, py - (by + bh))
    return math.hypot(dx, dy)


def _bbox_center(bbox: Tuple[float, float, float, float]) -> Tuple[float, float]:
    return (bbox[0] + bbox[2] * 0.5, bbox[1] + bbox[3] * 0.5)


def extract_geometry_signature(elem: ET.Element) -> Dict[str, Any]:
    """Compute a recolor-invariant normalized geometric fingerprint of an asset <g>/<symbol>/<svg>."""
    # Determine normalization frame from viewBox / data-viewbox or primitive bbox
    vb_str = elem.get("data-viewbox") or elem.get("viewBox")
    frame: Optional[Tuple[float, float, float, float]] = None
    if vb_str:
        nums = [float(x) for x in NUM_RE.findall(vb_str)]
        if len(nums) == 4 and nums[2] > 0 and nums[3] > 0:
            frame = (nums[0], nums[1], nums[2], nums[3])

    skip_tags = {"defs", "lineargradient", "radialgradient", "style", "title", "desc", "metadata", "marker", "clippath", "mask"}
    raw_prims: List[Tuple[str, Tuple[float, ...]]] = []
    parent_map = build_parent_map(elem)

    def walk(node: ET.Element) -> None:
        tag = local_tag(node.tag).lower()
        if node is not elem and tag in skip_tags:
            return
        if node is not elem and not _is_visible(node, parent_map):
            return
        if tag == "rect":
            x = parse_number(node.get("x")) or 0.0
            y = parse_number(node.get("y")) or 0.0
            w = parse_number(node.get("width")) or 0.0
            h = parse_number(node.get("height")) or 0.0
            if w > 0 and h > 0:
                raw_prims.append(("rect", (x, y, w, h)))
        elif tag == "circle":
            cx = parse_number(node.get("cx")) or 0.0
            cy = parse_number(node.get("cy")) or 0.0
            r = parse_number(node.get("r")) or 0.0
            if r > 0:
                raw_prims.append(("circle", (cx, cy, r)))
        elif tag == "ellipse":
            cx = parse_number(node.get("cx")) or 0.0
            cy = parse_number(node.get("cy")) or 0.0
            rx = parse_number(node.get("rx")) or 0.0
            ry = parse_number(node.get("ry")) or 0.0
            if rx > 0 and ry > 0:
                raw_prims.append(("ellipse", (cx, cy, rx, ry)))
        elif tag == "line":
            x1 = parse_number(node.get("x1")) or 0.0
            y1 = parse_number(node.get("y1")) or 0.0
            x2 = parse_number(node.get("x2")) or 0.0
            y2 = parse_number(node.get("y2")) or 0.0
            p_lo, p_hi = sorted([(x1, y1), (x2, y2)])
            raw_prims.append(("line", (p_lo[0], p_lo[1], p_hi[0], p_hi[1])))
        elif tag in ("polyline", "polygon"):
            nums = [float(v) for v in NUM_RE.findall(node.get("points") or "")]
            if len(nums) >= 4:
                xs, ys = nums[0::2], nums[1::2]
                raw_prims.append((tag, (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys), float(len(xs)))))
        elif tag == "path":
            geom = parse_path_geometry(node.get("d") or "")
            bb = geom.get("bbox")
            subs = geom.get("subpaths") or []
            if bb and subs:
                p0 = subs[0][0][0]
                p1 = subs[-1][0][-1]
                raw_prims.append((
                    "path",
                    (bb[0], bb[1], bb[2], bb[3], float(len(subs)), 1.0 if geom.get("is_closed") else 0.0, p0[0], p0[1], p1[0], p1[1]),
                ))
        for ch in node:
            walk(ch)

    walk(elem)

    if frame is None:
        xs_all: List[float] = []
        ys_all: List[float] = []
        for tag, vals in raw_prims:
            if tag in ("rect", "polyline", "polygon", "path"):
                xs_all.extend([vals[0], vals[0] + vals[2]])
                ys_all.extend([vals[1], vals[1] + vals[3]])
            elif tag == "circle":
                xs_all.extend([vals[0] - vals[2], vals[0] + vals[2]])
                ys_all.extend([vals[1] - vals[2], vals[1] + vals[2]])
            elif tag == "ellipse":
                xs_all.extend([vals[0] - vals[2], vals[0] + vals[2]])
                ys_all.extend([vals[1] - vals[3], vals[1] + vals[3]])
            elif tag == "line":
                xs_all.extend([vals[0], vals[2]])
                ys_all.extend([vals[1], vals[3]])
        if xs_all and ys_all:
            frame = (min(xs_all), min(ys_all), max(max(xs_all) - min(xs_all), 1e-6), max(max(ys_all) - min(ys_all), 1e-6))
        else:
            frame = (0.0, 0.0, 1.0, 1.0)

    fx, fy, fw, fh = frame
    norm_prims: List[Any] = []
    for tag, vals in raw_prims:
        if tag == "rect":
            norm_prims.append([tag, round((vals[0] - fx) / fw, 2), round((vals[1] - fy) / fh, 2), round(vals[2] / fw, 2), round(vals[3] / fh, 2)])
        elif tag == "circle":
            norm_prims.append([tag, round((vals[0] - fx) / fw, 2), round((vals[1] - fy) / fh, 2), round(vals[2] / max(fw, fh), 2)])
        elif tag == "ellipse":
            norm_prims.append([tag, round((vals[0] - fx) / fw, 2), round((vals[1] - fy) / fh, 2), round(vals[2] / fw, 2), round(vals[3] / fh, 2)])
        elif tag == "line":
            norm_prims.append([tag, round((vals[0] - fx) / fw, 2), round((vals[1] - fy) / fh, 2), round((vals[2] - fx) / fw, 2), round((vals[3] - fy) / fh, 2)])
        elif tag in ("polyline", "polygon"):
            norm_prims.append([tag, round((vals[0] - fx) / fw, 2), round((vals[1] - fy) / fh, 2), round(vals[2] / fw, 2), round(vals[3] / fh, 2), int(vals[4])])
        elif tag == "path":
            norm_prims.append([
                tag,
                round((vals[0] - fx) / fw, 2), round((vals[1] - fy) / fh, 2),
                round(vals[2] / fw, 2), round(vals[3] / fh, 2),
                int(vals[4]), int(vals[5]),
                round((vals[6] - fx) / fw, 2), round((vals[7] - fy) / fh, 2),
                round((vals[8] - fx) / fw, 2), round((vals[9] - fy) / fh, 2),
            ])
    norm_prims.sort()
    sig_hash = hashlib.sha256(json.dumps(norm_prims, separators=(",", ":")).encode("utf-8")).hexdigest()[:16]
    return {
        "sig_hash": sig_hash,
        "primitive_count": len(norm_prims),
        "tag_counts": dict(sorted(Counter(p[0] for p in norm_prims).items())),
        "primitives": norm_prims,
    }


def load_authorized_asset_signatures(
    asset_map: Dict[str, Any],
    search_dirs: List[Path],
) -> Dict[str, Dict[str, Any]]:
    """Load geometric signatures from authorized source asset SVG files when discoverable."""
    sigs: Dict[str, Dict[str, Any]] = {}
    assets = asset_map.get("assets") or {}
    for aid, info in assets.items():
        if not isinstance(info, dict):
            continue
        cands: List[Path] = []
        for k in ("source_path", "filename"):
            v = info.get(k)
            if isinstance(v, str) and v.strip():
                p = Path(v)
                if p.is_absolute():
                    cands.append(p)
                else:
                    for sd in search_dirs:
                        cands.append(sd / p)
                        cands.append(sd / p.name)
        for cp in cands:
            if cp.is_file() and cp.suffix.lower() == ".svg":
                try:
                    t = ET.parse(cp)
                    sigs[aid] = extract_geometry_signature(t.getroot())
                    sigs[aid]["source_file"] = str(cp)
                    break
                except Exception:
                    continue
    return sigs


def _extract_connector_world_endpoints(conn: ET.Element, parent_map: Dict[ET.Element, ET.Element]) -> Optional[Tuple[Tuple[float, float], Tuple[float, float], Tuple[float, float, float, float]]]:
    tag = local_tag(conn.tag).lower()
    mat = world_matrix(conn, parent_map)
    pts: List[Tuple[float, float]] = []
    if tag == "line":
        x1 = parse_number(conn.get("x1"))
        y1 = parse_number(conn.get("y1"))
        x2 = parse_number(conn.get("x2"))
        y2 = parse_number(conn.get("y2"))
        if None in (x1, y1, x2, y2):
            return None
        pts = [apply_matrix(mat, x1, y1), apply_matrix(mat, x2, y2)]
    elif tag == "polyline":
        nums = [float(v) for v in NUM_RE.findall(conn.get("points") or "")]
        if len(nums) < 4:
            return None
        pts = [apply_matrix(mat, nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)]
    elif tag == "path":
        geom = parse_path_geometry(conn.get("d") or "")
        subs = geom.get("subpaths") or []
        raw_pts = [pt for sp, _ in subs for pt in sp]
        if len(raw_pts) < 2:
            return None
        pts = [apply_matrix(mat, p[0], p[1]) for p in raw_pts]
    else:
        return None

    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    bbox = (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
    return pts[0], pts[-1], bbox


def _extract_connector_edges(
    connectors: List[ET.Element],
    node_records: List[Dict[str, Any]],
    parent_map: Dict[ET.Element, ET.Element],
    vw: float,
    vh: float,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Resolve visible connectors to canonical directed (from_stage -> to_stage) edges."""
    edges: List[Dict[str, Any]] = []
    ambiguous: List[Dict[str, Any]] = []
    max_snap = max(40.0, 0.12 * max(vw, vh, 1.0))

    def snap_node(pt: Tuple[float, float]) -> Tuple[Optional[Dict[str, Any]], float, bool]:
        if not node_records:
            return None, float("inf"), True
        scored = sorted(
            ((_dist_pt_to_bbox(pt, nr["abs_bbox"]), idx, nr) for idx, nr in enumerate(node_records)),
            key=lambda x: x[0],
        )
        best_d, _, best_nr = scored[0]
        if best_d > max_snap:
            return None, best_d, True
        is_ambig = False
        if len(scored) > 1 and best_d > 12.0 and (scored[1][0] - best_d) < 3.0:
            is_ambig = True
        return best_nr, best_d, is_ambig

    for idx_c, conn in enumerate(connectors):
        if not _is_visible(conn, parent_map):
            continue
        ep = _extract_connector_world_endpoints(conn, parent_map)
        if ep is None:
            continue
        p0, p1, cbbox = ep

        me = (get_effective_prop(conn, "marker-end") or "").strip().lower()
        ms = (get_effective_prop(conn, "marker-start") or "").strip().lower()
        has_end = bool(me and me != "none")
        has_start = bool(ms and ms != "none")

        if has_end and not has_start:
            dir_type = "directed"
            tail_pt, head_pt = p0, p1
        elif has_start and not has_end:
            dir_type = "directed"
            tail_pt, head_pt = p1, p0
        elif has_start and has_end:
            dir_type = "bidirectional"
            tail_pt, head_pt = p0, p1
        else:
            dir_type = "undirected"
            tail_pt, head_pt = p0, p1

        src_nr, d_src, amb_src = snap_node(tail_pt)
        dst_nr, d_dst, amb_dst = snap_node(head_pt)
        if src_nr is None or dst_nr is None or amb_src or amb_dst or src_nr is dst_nr:
            ambiguous.append({
                "connector_index": idx_c,
                "tag": local_tag(conn.tag),
                "id": conn.get("id"),
                "direction_type": dir_type,
                "bbox": [round(x, 2) for x in cbbox],
                "tail_pt": [round(tail_pt[0], 2), round(tail_pt[1], 2)],
                "head_pt": [round(head_pt[0], 2), round(head_pt[1], 2)],
                "reason": "could_not_reliably_attach_to_two_distinct_nodes_review_local_preview",
            })
            continue

        edges.append({
            "connector_index": idx_c,
            "tag": local_tag(conn.tag),
            "id": conn.get("id"),
            "from_stage_key": src_nr["stage_key"],
            "to_stage_key": dst_nr["stage_key"],
            "from_label": src_nr["stage_label"],
            "to_label": dst_nr["stage_label"],
            "direction_type": dir_type,
            "has_marker_start": has_start,
            "has_marker_end": has_end,
            "tail_pt": [round(tail_pt[0], 2), round(tail_pt[1], 2)],
            "head_pt": [round(head_pt[0], 2), round(head_pt[1], 2)],
            "snap_distances": [round(d_src, 2), round(d_dst, 2)],
            "bbox": [round(x, 2) for x in cbbox],
        })
    return edges, ambiguous


def analyze_svg_for_qa(
    svg_path: Path,
    authorized_sigs: Optional[Dict[str, Dict[str, Any]]] = None,
    asset_map: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    tree = ET.parse(svg_path)
    root = tree.getroot()
    work_root = copy.deepcopy(root)
    resolve_css_styles(work_root)
    vx, vy, vw, vh = parse_viewbox(work_root)
    parent_map = build_parent_map(work_root)
    classified = classify_svg_elements(work_root, vw, vh, parent_map)

    all_ids_list = [el.get("id") for el in work_root.iter() if el.get("id")]
    duplicate_ids = sorted({i for i in all_ids_list if all_ids_list.count(i) > 1})
    ids_map: Dict[str, ET.Element] = {el.get("id", ""): el for el in work_root.iter() if el.get("id")}

    broken_refs: List[str] = []
    for el in work_root.iter():
        for k, v in el.attrib.items():
            for ref in re.findall(r"url\(#([^)]*)\)", v):
                if ref not in ids_map:
                    broken_refs.append(f"url(#{ref})")
            if k.endswith("href") and v.startswith("#") and v[1:] not in ids_map:
                broken_refs.append(v)

    # First collect nodes & texts so placed assets and connectors can be mapped to actual stage nodes!
    fonts: Set[str] = set()
    node_fills: Set[str] = set()
    node_strokes: Set[str] = set()
    node_stroke_widths: Set[str] = set()
    node_rx: Set[str] = set()
    connector_strokes: Set[str] = set()
    connector_widths: Set[str] = set()
    texts: List[str] = []
    text_boxes: List[Tuple[str, Tuple[float, float, float, float]]] = []
    stage_visuals: Dict[str, Dict[str, Optional[str]]] = {}

    node_shapes = classified["node_shapes"]
    text_items = classified["texts"]

    for tinfo in text_items:
        txt = tinfo["text"]
        if txt:
            texts.append(txt)
        ff = get_effective_prop(tinfo["elem"], "font-family")
        if ff:
            fonts.add(ff.strip())
        fs = parse_number(get_effective_prop(tinfo["elem"], "font-size")) or 12.0
        tb = estimate_text_bbox(tinfo["elem"], fs, tinfo["matrix"])
        if txt:
            text_boxes.append((txt, tb))

        best_node = None
        x, y = tinfo["abs_x"], tinfo["abs_y"]
        for ninfo in node_shapes:
            bx, by, bw, bh = ninfo["abs_bbox"]
            if (bx - 4) <= x <= (bx + bw + 4) and (by - 4) <= y <= (by + bh + 10):
                best_node = ninfo
                break
            if ninfo["parent_is_group"] and tinfo["parent"] is ninfo["parent"]:
                best_node = ninfo
                break
        if best_node is not None:
            best_node["texts"].append(tinfo)

    node_records: List[Dict[str, Any]] = []
    for ninfo in node_shapes:
        el = ninfo["elem"]
        f = normalize_hex_color(get_effective_prop(el, "fill"))
        s = normalize_hex_color(get_effective_prop(el, "stroke"))
        sw = get_effective_prop(el, "stroke-width")
        if f:
            node_fills.add(f)
        if s:
            node_strokes.add(s)
        if sw:
            node_stroke_widths.add(sw.strip())
        if local_tag(el.tag) == "rect" and el.get("rx") is not None:
            node_rx.add(el.get("rx", "").strip())

        if ninfo["texts"]:
            ninfo["texts"].sort(key=lambda t: t["abs_y"])
            stage_label = ninfo["texts"][0]["text"]
        else:
            stage_label = ninfo["data_stage"] or ninfo["group_id"] or ninfo["element_id"] or ""

        sk = primary_stage_key(stage_label) or (el.get("data-series-key") or "")
        if sk:
            entry = stage_visuals.setdefault(sk, {})
            entry["fill"] = f
            entry["stroke"] = s

        node_records.append(
            {
                "stage_label": stage_label,
                "stage_key": sk,
                "data_stage": ninfo["data_stage"],
                "element_id": ninfo["element_id"],
                "group_id": ninfo["group_id"],
                "abs_bbox": ninfo["abs_bbox"],
                "fill": f,
                "stroke": s,
            }
        )

    # Build symbol geometry registry from authorized source files + <defs> definitions
    auth_sig_by_aid: Dict[str, str] = {}
    aid_by_sig: Dict[str, str] = {}
    defs_issues: List[str] = []

    if authorized_sigs:
        for aid, sinfo in authorized_sigs.items():
            auth_sig_by_aid[aid] = sinfo["sig_hash"]
            aid_by_sig[sinfo["sig_hash"]] = aid

    # Also inspect <defs> asset symbols inside this SVG
    defs_sym_sigs: Dict[str, Dict[str, Any]] = {}
    for sid, sym_el in ids_map.items():
        if sid.startswith("asset-") or sym_el.get("data-asset-id"):
            sig = extract_geometry_signature(sym_el)
            defs_sym_sigs[sid] = sig
            cand_aid = sym_el.get("data-asset-id") or sid[len("asset-"):]
            if cand_aid in auth_sig_by_aid:
                if sig["sig_hash"] != auth_sig_by_aid[cand_aid]:
                    defs_issues.append(
                        f"embedded symbol #{sid} geometry ({sig['tag_counts']}) does not match authorized source asset '{cand_aid}'"
                    )
            else:
                auth_sig_by_aid.setdefault(cand_aid, sig["sig_hash"])
                aid_by_sig.setdefault(sig["sig_hash"], cand_aid)

    # Audit EVERY placed asset instance by resolving real <use> href & symbol geometry (NEVER trusting data-asset-id!)
    asset_counts: Dict[str, int] = {}
    asset_boxes: List[Tuple[str, Tuple[float, float, float, float]]] = []
    asset_issues: List[str] = list(defs_issues)
    placed_asset_records: List[Dict[str, Any]] = []
    repair_hints: List[Dict[str, Any]] = []

    def _match_node_for_box(ab: Tuple[float, float, float, float]) -> Optional[Dict[str, Any]]:
        if not node_records:
            return None
        cx, cy = _bbox_center(ab)
        best = min(node_records, key=lambda nr: _dist_pt_to_bbox((cx, cy), nr["abs_bbox"]))
        if _dist_pt_to_bbox((cx, cy), best["abs_bbox"]) <= 45.0:
            return best
        return None

    for el in work_root.iter():
        if local_tag(el.tag) == "g" and el.get("class") == "unified-asset-instance":
            declared_aid = el.get("data-asset-id") or ""
            inst_idx = el.get("data-instance-index")
            declared_stage = el.get("data-stage") or ""
            use_children = [ch for ch in el if local_tag(ch.tag) == "use"]
            if not use_children:
                asset_issues.append(f"asset wrapper '{declared_aid}' contains no <use> element")
                continue

            for ch in use_children:
                href_raw = ch.get("href") or ""
                xlink_raw = ch.get(XLINK_HREF) or ""
                if href_raw and xlink_raw and href_raw != xlink_raw:
                    asset_issues.append(
                        f"mismatched href ({href_raw}) vs xlink:href ({xlink_raw}) on asset instance '{declared_aid}'"
                    )
                chosen_ref = href_raw or xlink_raw
                ref_id = chosen_ref.lstrip("#")
                sym = ids_map.get(ref_id)
                if sym is None:
                    asset_issues.append(f"broken asset reference #{ref_id}")
                    continue
                if not _is_visible(ch, parent_map) or not _is_visible(sym, parent_map):
                    asset_issues.append(f"invisible asset instance '{declared_aid}' (#{ref_id})")

                sym_sig = defs_sym_sigs.get(ref_id) or extract_geometry_signature(sym)
                actual_aid = aid_by_sig.get(sym_sig["sig_hash"]) or sym.get("data-asset-id") or (ref_id[len("asset-"):] if ref_id.startswith("asset-") else ref_id)

                ab: Optional[Tuple[float, float, float, float]] = None
                svb_raw = sym.get("data-viewbox") or sym.get("viewBox")
                if svb_raw:
                    nums = [float(x) for x in NUM_RE.findall(svb_raw)]
                    if len(nums) == 4:
                        ab = world_box(world_matrix(ch, parent_map), (nums[0], nums[1], nums[2], nums[3]))
                        if ab[0] < vx - 2 or ab[1] < vy - 2 or ab[0] + ab[2] > vx + vw + 2 or ab[1] + ab[3] > vy + vh + 2:
                            asset_issues.append(f"asset '{actual_aid}' extends outside canvas viewBox")
                        for prev_aid, prev_b in asset_boxes:
                            if boxes_overlap(ab, prev_b, pad=-0.5):
                                asset_issues.append(f"overlapping asset instances '{prev_aid}' and '{actual_aid}'")
                        asset_boxes.append((actual_aid, ab))

                matched_node = _match_node_for_box(ab) if ab else None
                node_label = matched_node["stage_label"] if matched_node else declared_stage
                node_stage_key = matched_node["stage_key"] if matched_node else primary_stage_key(declared_stage)
                node_id = matched_node["element_id"] if matched_node else None

                # Count using REAL resolved asset identity, NOT outer data-asset-id!
                asset_counts[actual_aid] = asset_counts.get(actual_aid, 0) + 1
                if node_stage_key:
                    stage_visuals.setdefault(node_stage_key, {}).setdefault("assets_used", set()).add(actual_aid)
                    stage_visuals[node_stage_key]["asset_id"] = actual_aid

                # Catch spoofed/mismatched reference even when outer data-asset-id stayed unchanged
                if declared_aid and actual_aid != declared_aid:
                    asset_issues.append(
                        f"wrong asset reference at node '{node_label}' (instance {inst_idx}): "
                        f"data-asset-id='{declared_aid}' but <use> resolves to '{actual_aid}' ({chosen_ref})"
                    )
                    repair_hints.append({
                        "action": "fix_asset_reference",
                        "figure": svg_path.name,
                        "node_label": node_label,
                        "node_id": node_id,
                        "stage_key": node_stage_key,
                        "instance_index": inst_idx,
                        "expected_asset_id": declared_aid,
                        "expected_href": f"#asset-{declared_aid}",
                        "actual_asset_id": actual_aid,
                        "actual_href": chosen_ref,
                    })
                elif declared_aid and ref_id != f"asset-{declared_aid}":
                    asset_issues.append(
                        f"asset href '#{ref_id}' does not match expected symbol '#asset-{declared_aid}' at node '{node_label}'"
                    )

                placed_asset_records.append({
                    "declared_asset_id": declared_aid,
                    "actual_asset_id": actual_aid,
                    "href": chosen_ref,
                    "xlink_href": xlink_raw,
                    "node_label": node_label,
                    "node_stage_key": node_stage_key,
                    "node_id": node_id,
                    "instance_index": inst_idx,
                    "sig_hash": sym_sig["sig_hash"],
                    "bbox": [round(x, 2) for x in ab] if ab else None,
                })

    for conn in classified["connectors"]:
        cs = normalize_hex_color(get_effective_prop(conn, "stroke"))
        cw = get_effective_prop(conn, "stroke-width")
        if cs:
            connector_strokes.add(cs)
        if cw:
            connector_widths.add(cw.strip())

    connector_edges, ambiguous_connectors = _extract_connector_edges(
        classified["connectors"], node_records, parent_map, vw, vh
    )

    icon_text_overlaps: List[str] = []
    for aid, ab in asset_boxes:
        for txt, tb in text_boxes:
            if boxes_overlap(ab, tb, pad=-2.0):
                icon_text_overlaps.append(f"asset '{aid}' may overlap text '{txt}'")

    # Convert sets inside stage_visuals to sorted lists for JSON serialization
    serializable_stage_visuals: Dict[str, Dict[str, Any]] = {}
    for sk, sv in stage_visuals.items():
        s_copy = dict(sv)
        if "assets_used" in s_copy and isinstance(s_copy["assets_used"], set):
            s_copy["assets_used"] = sorted(s_copy["assets_used"])
        serializable_stage_visuals[sk] = s_copy

    return {
        "file": svg_path.name,
        "svg_sha256": hashlib.sha256(svg_path.read_bytes()).hexdigest(),
        "viewBox": [vx, vy, vw, vh],
        "orientation": svg_orientation(vw, vh),
        "node_count": len(node_shapes),
        "container_count": len(classified["containers"]),
        "decorative_count": len(classified["decoratives"]),
        "text_count": len(texts),
        "texts": texts,
        "fonts": sorted(fonts),
        "node_fills": sorted(node_fills),
        "node_strokes": sorted(node_strokes),
        "node_stroke_widths": sorted(node_stroke_widths),
        "node_rx": sorted(node_rx),
        "connector_count": len(classified["connectors"]),
        "connector_strokes": sorted(connector_strokes),
        "connector_widths": sorted(connector_widths),
        "connector_edges": connector_edges,
        "ambiguous_connectors": ambiguous_connectors,
        "duplicate_ids": duplicate_ids,
        "broken_uses": broken_refs,
        "asset_counts": asset_counts,
        "asset_issues": asset_issues,
        "placed_assets": placed_asset_records,
        "repair_hints": repair_hints,
        "icon_text_overlaps": icon_text_overlaps,
        "stage_visuals": serializable_stage_visuals,
        "node_records": node_records,
    }


def _compare_png_visual_to_svg(png_path: Path, svg_path: Path, viewbox: List[float], w: int, h: int) -> Dict[str, Any]:
    """Re-render SVG at exact PNG dimensions and check localized 32x32 tile ink difference to catch stale previews."""
    try:
        import numpy as np  # type: ignore
        from PIL import Image  # type: ignore
    except ImportError:
        return {"checked": False, "reason": "numpy/PIL unavailable for live pixel diff"}

    vw = viewbox[2] if len(viewbox) == 4 and viewbox[2] > 0 else float(w)
    scale = float(w) / float(vw)
    with tempfile.TemporaryDirectory(prefix="c5_png_verify_") as td:
        fresh_png = Path(td) / "fresh.png"
        ok = render_with_pillow_fallback(svg_path, fresh_png, scale=scale, bg=None)
        if not ok or not fresh_png.is_file():
            return {"checked": False, "reason": "fresh fallback render failed"}
        with Image.open(png_path) as im_disk, Image.open(fresh_png) as im_fresh:
            a = np.asarray(im_disk.convert("RGB"), dtype=np.int16)
            b_im = im_fresh.convert("RGB")
            if b_im.size != im_disk.size:
                b_im = b_im.resize(im_disk.size, Image.Resampling.BILINEAR)
            b = np.asarray(b_im, dtype=np.int16)

    diff_mask = np.max(np.abs(a - b), axis=2) > 25
    changed_pixels = int(np.sum(diff_mask))
    total_pixels = int(diff_mask.size)

    tile = 32
    max_tile_diff = 0
    max_tile_box = None
    ih, iw = diff_mask.shape
    for y0 in range(0, ih, tile):
        for x0 in range(0, iw, tile):
            cnt = int(np.sum(diff_mask[y0 : min(y0 + tile, ih), x0 : min(x0 + tile, iw)]))
            if cnt > max_tile_diff:
                max_tile_diff = cnt
                max_tile_box = [x0, y0, min(x0 + tile, iw), min(y0 + tile, ih)]

    matches = max_tile_diff < 30
    return {
        "checked": True,
        "matches": matches,
        "changed_pixels": changed_pixels,
        "changed_ratio": round(changed_pixels / max(total_pixels, 1), 6),
        "max_32x32_tile_diff_pixels": max_tile_diff,
        "worst_tile_bbox_px": max_tile_box,
    }


def check_png(
    png_path: Path,
    expected_orientation: Optional[str] = None,
    viewbox: Optional[List[float]] = None,
    svg_path: Optional[Path] = None,
) -> Dict[str, Any]:
    if not png_path.is_file():
        return {"exists": False, "valid": False, "error": "PNG file missing"}
    data = png_path.read_bytes()
    if len(data) < 33 or data[:8] != PNG_SIG or data[12:16] != b"IHDR":
        return {"exists": True, "valid": False, "error": "Invalid PNG header"}
    w, h = struct.unpack(">II", data[16:24])
    pos = 8
    idat = bytearray()
    seen_iend = False
    while pos + 12 <= len(data):
        length = struct.unpack_from(">I", data, pos)[0]
        if pos + 12 + length > len(data):
            return {"exists": True, "valid": False, "error": "Truncated PNG"}
        body = data[pos + 4 : pos + 8 + length]
        crc = struct.unpack_from(">I", data, pos + 8 + length)[0]
        if (zlib.crc32(body) & 0xFFFFFFFF) != crc:
            return {"exists": True, "valid": False, "error": "Bad PNG CRC"}
        if body[:4] == b"IDAT":
            idat.extend(body[4:])
        elif body[:4] == b"IEND":
            seen_iend = True
            break
        pos += 12 + length
    if not seen_iend:
        return {"exists": True, "valid": False, "error": "Missing PNG IEND"}
    try:
        if not zlib.decompress(bytes(idat)):
            return {"exists": True, "valid": False, "error": "Empty PNG IDAT"}
    except Exception as exc:
        return {"exists": True, "valid": False, "error": f"Corrupt PNG data: {exc}"}

    orient = svg_orientation(float(w), float(h))
    orient_ok = True if not expected_orientation else (orient == expected_orientation)
    aspect_ok = True
    if viewbox and len(viewbox) == 4 and viewbox[2] > 0 and viewbox[3] > 0:
        if abs(w * viewbox[3] - h * viewbox[2]) > max(viewbox[2], viewbox[3]) * 2.5:
            aspect_ok = False

    non_blank = True
    try:
        from PIL import Image  # type: ignore

        with Image.open(io.BytesIO(data)) as im:
            im.load()
            if all(lo == hi for lo, hi in im.convert("RGB").getextrema()):
                non_blank = False
    except ImportError:
        pass

    preview_sync_ok = True
    preview_sync_detail: Dict[str, Any] = {"method": "not_checked"}
    if svg_path is not None and svg_path.is_file():
        actual_svg_sha = hashlib.sha256(svg_path.read_bytes()).hexdigest()
        png_meta = read_png_text_chunks(png_path)
        embedded_sha = png_meta.get("svg_sha256")
        if embedded_sha:
            preview_sync_ok = (embedded_sha == actual_svg_sha)
            preview_sync_detail = {
                "method": "png_text_svg_sha256",
                "embedded_svg_sha256": embedded_sha,
                "actual_svg_sha256": actual_svg_sha,
                "matches": preview_sync_ok,
            }
        elif viewbox:
            vis = _compare_png_visual_to_svg(png_path, svg_path, viewbox, w, h)
            preview_sync_detail = {"method": "live_rerender_tile_diff", **vis}
            if vis.get("checked") and not vis.get("matches"):
                preview_sync_ok = False

    return {
        "exists": True,
        "valid": w > 0 and h > 0 and orient_ok and aspect_ok and non_blank and preview_sync_ok,
        "width": w,
        "height": h,
        "bytes": len(data),
        "orientation": orient,
        "orientation_matches_svg": orient_ok,
        "aspect_matches_svg": aspect_ok,
        "non_blank": non_blank,
        "preview_matches_svg": preview_sync_ok,
        "preview_sync": preview_sync_detail,
    }


def validate_output_contract(result_data: Dict[str, Any], contract: Any, output_dir: Path, expected_case_id: Optional[str] = None) -> List[str]:
    errors: List[str] = []
    if not isinstance(result_data, dict):
        return ["result.json root must be a JSON object"]
    if not result_data.get("case_id"):
        errors.append("result.json is missing required field 'case_id'")
    elif expected_case_id and result_data.get("case_id") != expected_case_id:
        errors.append(f"result.json case_id mismatch: expected {expected_case_id!r}, got {result_data.get('case_id')!r}")

    def check_file(path_str: str) -> None:
        p = Path(path_str) if Path(path_str).is_absolute() else (output_dir / path_str)
        if not p.is_file() or p.stat().st_size == 0:
            errors.append(f"Required or referenced output file missing or empty: {path_str}")

    if isinstance(contract, dict):
        req_files = contract.get("required_files") or contract.get("files") or []
        if isinstance(req_files, list):
            for rf in req_files:
                fstr = rf.get("path", rf.get("filename")) if isinstance(rf, dict) else rf
                if isinstance(fstr, str):
                    check_file(fstr)

        def walk_schema(obj: Any, spec: Any, loc: str) -> None:
            if not isinstance(spec, dict):
                spec = {}
            type_map = {"string": str, "array": list, "object": dict, "integer": int, "number": (float, int), "boolean": bool}
            expected_t = spec.get("type")
            if isinstance(expected_t, str) and expected_t in type_map and not isinstance(obj, type_map[expected_t]):
                errors.append(f"{loc}: expected type {expected_t}, got {type(obj).__name__}")
            if isinstance(obj, dict):
                req_fields = spec.get("required_fields") or spec.get("required") or []
                if isinstance(req_fields, list):
                    for f in req_fields:
                        k = f.get("name") if isinstance(f, dict) else f
                        if isinstance(k, str) and (k not in obj or obj[k] is None or obj[k] == ""):
                            errors.append(f"{loc}: missing required output_contract field '{k}'")
                props = spec.get("properties")
                if isinstance(props, dict) and not req_fields:
                    for k in props:
                        if k not in obj:
                            errors.append(f"{loc}: missing contract property '{k}'")
                for k, v in obj.items():
                    if k in ("source_file", "source_path", "input", "source_input"):
                        continue
                    if isinstance(props, dict) and spec.get("additionalProperties") is False and k not in props:
                        errors.append(f"{loc}: unexpected property '{k}' (additionalProperties=false)")
                    child_spec = props.get(k, {}) if isinstance(props, dict) else {}
                    walk_schema(v, child_spec, f"{loc}.{k}")
            elif isinstance(obj, list):
                min_items = spec.get("minItems", 0)
                if isinstance(min_items, int) and len(obj) < min_items:
                    errors.append(f"{loc}: expected at least {min_items} items, got {len(obj)}")
                for idx_i, item in enumerate(obj):
                    walk_schema(item, spec.get("items", {}), f"{loc}[{idx_i}]")
            elif isinstance(obj, str):
                low = obj.lower()
                if any(low.endswith(ext) for ext in (".svg", ".png", ".json", ".yaml", ".yml", ".csv")) and (
                    "/" in obj or "\\" in obj or loc.split(".")[-1] in ("path", "file", "svg", "png", "style_config", "asset_mapping")
                ):
                    check_file(obj)

        walk_schema(result_data, contract.get("result_schema", contract), "result")
    else:
        def scan_paths(obj: Any, key_hint: str = "") -> None:
            if isinstance(obj, str):
                low = obj.lower()
                if any(low.endswith(ext) for ext in (".svg", ".png", ".json", ".yaml", ".yml", ".csv")) and (
                    "/" in obj or "\\" in obj or key_hint in ("path", "file", "svg", "png", "style_config", "asset_mapping")
                ):
                    check_file(obj)
            elif isinstance(obj, list):
                for it in obj:
                    scan_paths(it, key_hint)
            elif isinstance(obj, dict):
                for k, v in obj.items():
                    if k not in ("source_file", "source_path", "input", "source_input"):
                        scan_paths(v, k)

        scan_paths(result_data)

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify unified scientific figure series quality, geometry/href/connectors, preview freshness, and contract.")
    parser.add_argument("--input-svgs", nargs="*", default=[], help="Original input series SVGs")
    parser.add_argument("--output-svgs", nargs="+", required=True, help="Unified output series SVGs")
    parser.add_argument("--style-config", required=True, help="Exported reusable style_config.json")
    parser.add_argument("--asset-map", default=None, help="Exported reusable asset_map.json")
    parser.add_argument("--asset-dir", default=None, help="Optional directory containing original authorized asset SVGs")
    parser.add_argument("--terms", default=None, help="Optional input terms.csv")
    parser.add_argument("--png-dir", default=None, help="Optional directory containing PNG previews")
    parser.add_argument("--png-files", nargs="*", default=[], help="Optional explicit list of PNG files matching --output-svgs")
    parser.add_argument("--require-png", action="store_true", help="Fail if PNG previews are missing, invalid, or stale")
    parser.add_argument("--case-json", default=None, help="Optional /input/case.json containing output_contract")
    parser.add_argument("--result-json", default=None, help="Optional /app/output/result.json to validate")
    parser.add_argument("--output-dir", default="/app/output", help="Output directory root for resolving relative paths")
    parser.add_argument("--report-out", default=None, help="Optional path to write verification report JSON")
    args = parser.parse_args()

    errors: List[str] = []
    warnings: List[str] = []
    repair_actions: List[Dict[str, Any]] = []
    ambiguous_connector_reviews: List[Dict[str, Any]] = []

    style_path = Path(args.style_config)
    if not style_path.is_file():
        errors.append(f"Reusable style config not found: {style_path}")
        style_cfg: Dict[str, Any] = {}
    else:
        style_cfg = json.loads(style_path.read_text(encoding="utf-8-sig"))

    asset_map: Dict[str, Any] = {}
    if args.asset_map and Path(args.asset_map).is_file():
        asset_map = json.loads(Path(args.asset_map).read_text(encoding="utf-8-sig"))

    search_dirs: List[Path] = []
    if args.asset_dir:
        search_dirs.append(Path(args.asset_dir))
    for isp in args.input_svgs:
        p = Path(isp).parent
        if p not in search_dirs:
            search_dirs.append(p)
    if args.asset_map:
        p = Path(args.asset_map).parent
        if p not in search_dirs:
            search_dirs.append(p)
    authorized_sigs = load_authorized_asset_signatures(asset_map, search_dirs)

    terms_rules = load_terms_rules(Path(args.terms)) if args.terms else style_cfg.get("terms", load_terms_rules(None))

    input_by_stem: Dict[str, Dict[str, Any]] = {}
    for isp in [Path(p) for p in args.input_svgs]:
        if isp.is_file():
            input_by_stem[isp.stem] = analyze_svg_for_qa(isp, authorized_sigs=authorized_sigs, asset_map=asset_map)

    out_analyses: List[Dict[str, Any]] = []
    out_paths: List[Path] = []
    for osp in [Path(p) for p in args.output_svgs]:
        if not osp.is_file():
            errors.append(f"Output SVG missing: {osp}")
            continue
        try:
            qa = analyze_svg_for_qa(osp, authorized_sigs=authorized_sigs, asset_map=asset_map)
            out_analyses.append(qa)
            out_paths.append(osp)
        except Exception as exc:
            errors.append(f"Output SVG invalid XML ({osp}): {exc}")

    # 1. Cross-figure style unification & SVG DOM/geometry integrity checks
    target_font = style_cfg.get("typography", {}).get("font_family")
    frozen_stage_styles = style_cfg.get("stage_styles") or {}
    frozen_stage_colors = style_cfg.get("stage_colors") or {}
    all_fonts: Set[str] = set()
    all_node_strokes: Set[str] = set()
    all_node_widths: Set[str] = set()
    all_rx: Set[str] = set()
    cross_stage_fills: Dict[str, Set[str]] = {}
    cross_stage_assets: Dict[str, Set[str]] = {}

    for qa in out_analyses:
        all_fonts.update(qa["fonts"])
        all_node_strokes.update(qa["node_strokes"])
        all_node_widths.update(qa["node_stroke_widths"])
        all_rx.update(qa["node_rx"])

        if qa["duplicate_ids"]:
            errors.append(f"{qa['file']}: duplicate SVG IDs found: {qa['duplicate_ids']}")
        if qa["broken_uses"]:
            errors.append(f"{qa['file']}: broken SVG references: {qa['broken_uses']}")
        for issue in qa["asset_issues"]:
            errors.append(f"{qa['file']}: {issue}")
        repair_actions.extend(qa["repair_hints"])
        for ov in qa["icon_text_overlaps"]:
            warnings.append(f"{qa['file']}: {ov}")
        for amb in qa["ambiguous_connectors"]:
            ambiguous_connector_reviews.append({"figure": qa["file"], **amb})
            warnings.append(f"{qa['file']}: ambiguous connector #{amb['connector_index']} at bbox={amb['bbox']} requires local preview review")

        if target_font:
            bad_fonts = [f for f in qa["fonts"] if f != target_font]
            if bad_fonts:
                errors.append(f"{qa['file']}: non-unified font(s) {bad_fonts}, expected '{target_font}'")

        for sk, sv in qa["stage_visuals"].items():
            if sv.get("fill"):
                cross_stage_fills.setdefault(sk, set()).add(sv["fill"])
                # Verify against frozen stage_styles / stage_colors in style_config.json (catches color drift on newly added figure!)
                st_entry = frozen_stage_styles.get(sk) if isinstance(frozen_stage_styles.get(sk), dict) else {}
                exp_fill = normalize_hex_color(st_entry.get("fill") or frozen_stage_colors.get(sk))
                if exp_fill and sv["fill"] != exp_fill:
                    errors.append(
                        f"{qa['file']}: stage '{sk}' fill color {sv['fill']} drifted from frozen style_config color {exp_fill}"
                    )
            for aid in sv.get("assets_used", []):
                cross_stage_assets.setdefault(sk, set()).add(aid)

    if len(all_fonts) > 1:
        errors.append(f"Inconsistent fonts across series figures: {sorted(all_fonts)}")
    if len(all_node_strokes) > 1:
        errors.append(f"Inconsistent node strokes across series figures: {sorted(all_node_strokes)}")
    if len(all_node_widths) > 1:
        errors.append(f"Inconsistent node stroke widths across series figures: {sorted(all_node_widths)}")
    if len(all_rx) > 1:
        warnings.append(f"Multiple rect corner radii across series: {sorted(all_rx)}")

    for sk, fills in cross_stage_fills.items():
        if len(fills) > 1:
            errors.append(f"Stage '{sk}' has inconsistent fill colors across series figures: {sorted(fills)}")
    for sk, aids in cross_stage_assets.items():
        if len(aids) > 1:
            errors.append(f"Stage '{sk}' mapped to conflicting assets across series figures: {sorted(aids)}")

    # 2. Content, orientation, node count, directed connector graph, and terminology preservation
    replacements = terms_rules.get("replacements", [])
    protected_terms = terms_rules.get("protected_terms", [])

    for qa in out_analyses:
        stem = Path(qa["file"]).stem
        inp = input_by_stem.get(stem)
        if inp is None:
            for istem, iqa in input_by_stem.items():
                if stem.startswith(istem) or stem.endswith(istem):
                    inp = iqa
                    break
        if inp is not None:
            if qa["orientation"] != inp["orientation"]:
                errors.append(f"{qa['file']}: layout orientation changed ({inp['orientation']} -> {qa['orientation']})")
            if qa["node_count"] != inp["node_count"]:
                errors.append(f"{qa['file']}: node count changed ({inp['node_count']} -> {qa['node_count']})")
            if qa["text_count"] != inp["text_count"]:
                errors.append(f"{qa['file']}: text label count changed ({inp['text_count']} -> {qa['text_count']})")

            expected_texts = [apply_terms_to_string(t, terms_rules) for t in inp["texts"]]
            if sorted(qa["texts"]) != sorted(expected_texts):
                missing_t = [t for t in expected_texts if t not in qa["texts"]]
                extra_t = [t for t in qa["texts"] if t not in expected_texts]
                errors.append(f"{qa['file']}: unauthorized scientific text drift (missing={missing_t}, unexpected={extra_t})")

            inp_blob = "\n".join(inp["texts"])
            out_blob = "\n".join(qa["texts"])
            for pterm in protected_terms:
                if pterm in inp_blob and pterm not in out_blob:
                    errors.append(f"{qa['file']}: protected term '{pterm}' lost during unification")

            # Directed connector relation preservation check!
            def _edge_key(e: Dict[str, Any]) -> Tuple[str, str, str]:
                if e["direction_type"] == "directed":
                    return (e["from_stage_key"], e["to_stage_key"], "directed")
                a_k, b_k = sorted([e["from_stage_key"], e["to_stage_key"]])
                return (a_k, b_k, e["direction_type"])

            in_counter = Counter(_edge_key(e) for e in inp["connector_edges"])
            out_counter = Counter(_edge_key(e) for e in qa["connector_edges"])
            in_edge_lookup = {_edge_key(e): e for e in inp["connector_edges"]}
            out_edge_lookup = {_edge_key(e): e for e in qa["connector_edges"]}

            missing_edges = in_counter - out_counter
            extra_edges = out_counter - in_counter

            for ekey, cnt_miss in missing_edges.items():
                u, v, dtype = ekey
                rev_key = (v, u, "directed")
                if dtype == "directed" and extra_edges.get(rev_key, 0) > 0:
                    rev_cnt = min(cnt_miss, extra_edges[rev_key])
                    extra_edges[rev_key] -= rev_cnt
                    cnt_miss -= rev_cnt
                    in_e = in_edge_lookup[ekey]
                    out_e = out_edge_lookup[rev_key]
                    errors.append(
                        f"{qa['file']}: reversed connector direction: expected '{in_e['from_label']}' -> '{in_e['to_label']}', "
                        f"got '{out_e['from_label']}' -> '{out_e['to_label']}'"
                    )
                    repair_actions.append({
                        "action": "reverse_connector_direction",
                        "figure": qa["file"],
                        "expected_from": in_e["from_label"],
                        "expected_to": in_e["to_label"],
                        "from_stage_key": u,
                        "to_stage_key": v,
                        "actual_from": out_e["from_label"],
                        "actual_to": out_e["to_label"],
                        "connector_index": out_e["connector_index"],
                    })
                if cnt_miss > 0:
                    in_e = in_edge_lookup[ekey]
                    errors.append(
                        f"{qa['file']}: missing connector from '{in_e['from_label']}' to '{in_e['to_label']}' ({dtype}, missing={cnt_miss})"
                    )
                    repair_actions.append({
                        "action": "restore_missing_connector",
                        "figure": qa["file"],
                        "expected_from": in_e["from_label"],
                        "expected_to": in_e["to_label"],
                        "from_stage_key": u,
                        "to_stage_key": v,
                        "direction_type": dtype,
                        "input_connector_index": in_e["connector_index"],
                    })

            for ekey, cnt_extra in extra_edges.items():
                if cnt_extra > 0:
                    u, v, dtype = ekey
                    errors.append(
                        f"{qa['file']}: unexpected extra connector '{u}' -> '{v}' ({dtype}, count={cnt_extra})"
                    )

        out_blob = "\n".join(qa["texts"])
        for src, dst in replacements:
            if src != dst and src not in dst:
                lwb = r"\b" if re.match(r"^[A-Za-z0-9]", src) else ""
                rwb = r"\b" if re.search(r"[A-Za-z0-9]$", src) else ""
                if re.search(f"{lwb}{re.escape(src)}{rwb}", out_blob):
                    warnings.append(f"{qa['file']}: source alias '{src}' still present (canonical: '{dst}')")

    # 3. Per-node actual placed asset & count verification (using real geometry-resolved asset IDs!)
    stage_mappings = asset_map.get("stage_mappings", [])
    if stage_mappings:
        total_placed = sum(sum(qa["asset_counts"].values()) for qa in out_analyses)
        if total_placed == 0:
            errors.append("asset_map.json defines stage_mappings, but zero asset instances were placed in output SVGs")

        for qa in out_analyses:
            expected_by_asset: Dict[str, int] = {}
            expected_by_stage: Dict[str, Tuple[str, int]] = {}
            rule_hits: Dict[int, int] = {}
            for nr in qa["node_records"]:
                hit = match_stage_mapping(nr, stage_mappings, qa["file"])
                if hit is not None:
                    r_idx, _ = hit
                    rule_hits[r_idx] = rule_hits.get(r_idx, 0) + 1
                    rule = stage_mappings[r_idx]
                    expected_by_stage[nr["stage_key"]] = (rule["asset_id"], int(rule.get("count", 1)))
            for r_idx, matched_n in rule_hits.items():
                rule = stage_mappings[r_idx]
                aid = rule["asset_id"]
                cnt = int(rule.get("count", 1))
                scope = rule.get("count_scope", "per_node")
                expected_add = cnt if scope == "per_figure" else (cnt * matched_n)
                expected_by_asset[aid] = expected_by_asset.get(aid, 0) + expected_add

            for aid, exp_c in expected_by_asset.items():
                act_c = qa["asset_counts"].get(aid, 0)
                if act_c != exp_c:
                    errors.append(f"{qa['file']}: asset '{aid}' actually rendered {act_c} time(s), expected exactly {exp_c}")

            # Verify each placed asset actually sits on a node whose stage mapping expects THAT asset
            for pa in qa["placed_assets"]:
                sk = pa["node_stage_key"]
                if sk in expected_by_stage:
                    exp_aid, _ = expected_by_stage[sk]
                    if pa["actual_asset_id"] != exp_aid:
                        msg = (
                            f"{qa['file']}: node '{pa['node_label']}' expects asset '{exp_aid}', "
                            f"but actual rendered geometry/href is '{pa['actual_asset_id']}' ({pa['href']})"
                        )
                        if msg not in errors:
                            errors.append(msg)
                        if not any(
                            r.get("action") == "fix_asset_reference"
                            and r.get("figure") == qa["file"]
                            and r.get("stage_key") == sk
                            and r.get("instance_index") == pa["instance_index"]
                            for r in repair_actions
                        ):
                            repair_actions.append({
                                "action": "fix_asset_reference",
                                "figure": qa["file"],
                                "node_label": pa["node_label"],
                                "node_id": pa["node_id"],
                                "stage_key": sk,
                                "instance_index": pa["instance_index"],
                                "expected_asset_id": exp_aid,
                                "expected_href": f"#asset-{exp_aid}",
                                "actual_asset_id": pa["actual_asset_id"],
                                "actual_href": pa["href"],
                            })

            recorded = asset_map.get("figure_instances", {}).get(qa["file"])
            if isinstance(recorded, dict) and recorded != qa["asset_counts"]:
                errors.append(f"{qa['file']}: asset_map.figure_instances {recorded} != actual SVG asset counts {qa['asset_counts']}")

    # 4. PNG preview verification (including stale-preview / SVG-mismatch check!)
    png_checks: Dict[str, Any] = {}
    if args.png_files or args.png_dir:
        for idx_f, (qa, osp) in enumerate(zip(out_analyses, out_paths)):
            if idx_f < len(args.png_files):
                png_path = Path(args.png_files[idx_f])
            else:
                png_path = Path(args.png_dir) / f"{Path(qa['file']).stem}.png"
            pchk = check_png(png_path, expected_orientation=qa["orientation"], viewbox=qa["viewBox"], svg_path=osp)
            png_checks[png_path.name] = pchk
            if args.require_png and not pchk["valid"]:
                errors.append(f"PNG preview invalid, missing, or stale for {qa['file']}: {pchk}")
                if pchk.get("exists") and not pchk.get("preview_matches_svg", True):
                    repair_actions.append({
                        "action": "rerender_png_preview",
                        "figure": qa["file"],
                        "png_path": str(png_path),
                        "reason": "stale_png_preview_does_not_match_final_svg",
                    })

    # 5. output_contract & result.json verification
    contract_errors: List[str] = []
    if args.result_json:
        rpath = Path(args.result_json)
        if not rpath.is_file():
            contract_errors.append(f"result.json missing: {rpath}")
        else:
            try:
                rdata = json.loads(rpath.read_text(encoding="utf-8-sig"))
                contract = None
                expected_cid = None
                if args.case_json and Path(args.case_json).is_file():
                    cdata = json.loads(Path(args.case_json).read_text(encoding="utf-8-sig"))
                    contract = cdata.get("output_contract")
                    expected_cid = cdata.get("case_id")
                contract_errors.extend(validate_output_contract(rdata, contract, Path(args.output_dir), expected_cid))
            except Exception as exc:
                contract_errors.append(f"Invalid result.json: {exc}")
    errors.extend(contract_errors)

    clean_figures = [{k: v for k, v in qa.items() if k not in ("node_records", "repair_hints")} for qa in out_analyses]

    report = {
        "passed": len(errors) == 0,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
        "repair_actions": repair_actions,
        "ambiguous_connector_reviews": ambiguous_connector_reviews,
        "series_summary": {
            "figures_checked": len(out_analyses),
            "fonts_found": sorted(all_fonts),
            "node_strokes_found": sorted(all_node_strokes),
            "node_stroke_widths_found": sorted(all_node_widths),
            "stage_fills": {k: sorted(v) for k, v in cross_stage_fills.items()},
            "stage_assets": {k: sorted(v) for k, v in cross_stage_assets.items()},
        },
        "figures": clean_figures,
        "png_checks": png_checks,
    }

    if args.report_out:
        rp = Path(args.report_out)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
