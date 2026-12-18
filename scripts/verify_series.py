#!/usr/bin/env python3
"""Automated QA and contract verifier for unified scientific figure series.

Checks all four evaluation dimensions:
  1. Specified objects, assets, and exact instance counts (per_node & per_figure)
  2. Cross-figure visual consistency (font family, palette, stroke, rx, canonical stages)
  3. Scientific content preservation (orientation, real stage node counts incl. closed
     <path>, container & decorative protection, exact text & protected terms.csv)
  4. Deliverable completeness (duplicate/broken SVG IDs, PNG CRC/zlib/aspect,
     reusable configs, and output_contract in result.json)

Pure Python standard library implementation.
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
import xml.etree.ElementTree as ET
import zlib
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from svg_utils import (
    NUM_RE,
    apply_matrix,
    arrow_marker_orients,
    boxes_overlap,
    build_parent_map,
    canonical_stage_keys,
    classify_svg_elements,
    compose_matrix,
    element_text,
    estimate_text_bbox,
    get_effective_prop,
    get_shape_bbox,
    is_eligible_for_added_arrowhead,
    is_stroke_visible,
    is_visible,
    inherited_prop,
    paint_visible,
    point_to_box_dist,
    local_tag,
    marker_kind,
    marker_url_id,
    norm_key,
    normalize_hex_color,
    parse_color_rgba,
    parse_number,
    parse_path_geometry,
    parse_viewbox,
    primary_stage_key,
    resolve_css_styles,
    world_box,
    world_matrix,
)
from unify_series import apply_terms_to_string, load_terms_rules, match_stage_mapping, parse_assets_map

PNG_SIG = b"\x89PNG\r\n\x1a\n"


def svg_orientation(vw: float, vh: float) -> str:
    if abs(vw - vh) <= 0.05 * max(vw, vh, 1.0):
        return "square"
    return "landscape" if vw > vh else "portrait"


DRAWABLE_TAGS = {"path", "rect", "circle", "ellipse", "polygon", "polyline", "line", "image", "use"}


def connector_key(el, parents, arrows, orients, ids):
    """Compare oriented endpoints, marker types/orientations, and stroke visibility in canvas coordinates."""
    tag = local_tag(el.tag)
    if tag == "path":
        paths = [pts for pts, _ in parse_path_geometry(el.get("d", ""))["subpaths"]]
    elif tag == "polyline":
        nums = [float(n) for n in NUM_RE.findall(el.get("points", ""))]
        paths = [list(zip(nums[::2], nums[1::2]))]
    else:
        paths = [[(parse_number(el.get("x" + i)) or 0.0, parse_number(el.get("y" + i)) or 0.0) for i in "12"]]
    mat = world_matrix(el, parents)
    # Preserve bends, but allow a straight segment to be expressed as a subdivided path.
    routes = []
    for pts in paths:
        route = []
        for p in pts:
            x, y = (round(n, 4) for n in apply_matrix(mat, *p))
            if len(route) >= 2:
                (a, b), (c, d) = route[-2:]
                if abs((c-a)*(y-d) - (d-b)*(x-c)) < 1e-8 and (c-a)*(x-c) + (d-b)*(y-d) >= 0:
                    route.pop()
            route.append((x, y))
        routes.append(tuple(route))
    dash = inherited_prop(el, parents, "stroke-dasharray") or "none"
    ends = (tuple(routes), re.sub(r"[,\s]+", " ", dash.strip()))

    def marker(key):
        kind = marker_kind(el, key, arrows, orients)
        mid = marker_url_id(el, key)
        if mid in ids and mid not in arrows:
            kind += ":" + _svg_geom_sig(ids[mid], ids=ids)["sig_hash"]
        return kind
    return (
        el.get("id", ""),
        ends,
        marker("marker-start"),
        marker("marker-mid"),
        marker("marker-end"),
        is_stroke_visible(el, parents),
    )


def _is_arrowhead_visible(el: ET.Element, parents: Dict[ET.Element, ET.Element]) -> bool:
    if not is_visible(el, parents):
        return False
    return paint_visible(el, parents, "fill") or is_stroke_visible(el, parents)


def arrowhead_key(el: ET.Element, parents: Dict[ET.Element, ET.Element]) -> Tuple[Any, ...]:
    """Capture world vertices (detecting flips/rotations/shifts) and visibility of standalone arrowheads."""
    tag = local_tag(el.tag)
    if tag == "polygon":
        nums = [float(n) for n in NUM_RE.findall(el.get("points", ""))]
        raw_pts = list(zip(nums[::2], nums[1::2]))
    elif tag == "path":
        raw_pts = [p for pts, _ in parse_path_geometry(el.get("d", ""))["subpaths"] for p in pts]
    else:
        bb = get_shape_bbox(el) or (0.0, 0.0, 0.0, 0.0)
        raw_pts = [(bb[0], bb[1]), (bb[0] + bb[2], bb[1] + bb[3])]
    mat = world_matrix(el, parents)
    wpts = [tuple(round(v, 2) for v in apply_matrix(mat, p[0], p[1])) for p in raw_pts]
    if len(wpts) >= 2 and wpts[-1] == wpts[0]:
        wpts = wpts[:-1]
    return (tuple(sorted(wpts)), _is_arrowhead_visible(el, parents))


def _closed_contour(points):
    """Ignore start, direction and forward collinear subdivisions of a simple ring."""
    if points[-1] == points[0]:
        points = points[:-1]
    if len(set(points)) != len(points):
        return points
    corners = []
    for i, (x, y) in enumerate(points):
        a, b = points[i-1]
        c, d = points[(i+1) % len(points)]
        if abs((x-a)*(d-y) - (y-b)*(c-x)) > 1e-10 or (x-a)*(c-x) + (y-b)*(d-y) <= 0:
            corners.append((x, y))
    i = corners.index(min(corners))
    ring = corners[i:] + corners[:i]
    return min(ring, ring[:1] + ring[:0:-1])


def _svg_geom_sig(elem: ET.Element, frame=None, ids=None) -> Dict[str, Any]:
    """Color- and ID-invariant normalized geometric signature for an SVG asset subtree."""
    parents = build_parent_map(elem)
    fx, fy, fw, fh = frame or (0, 0, 1, 1)
    shapes = []
    if ids is None:
        ids = {n.get("id"): n for n in elem.iter() if n.get("id")}
    active = set()

    def walk(node):
        tag = local_tag(node.tag)
        if tag in ("metadata", "title", "desc", "style", "defs") or not is_visible(node, parents):
            return
        if tag == "use":
            href = node.get("href")
            xlink = node.get("{http://www.w3.org/1999/xlink}href")
            ref = href or xlink or ""
            target = ids.get(ref[1:]) if ref.startswith("#") else None
            if target is None or ref in active or (href and xlink and href != xlink):
                shapes.append(("invalid-use", False, [ref]))
                return
            active.add(ref)
            child = copy.deepcopy(target)
            x, y = (parse_number(node.get(k)) or 0 for k in ("x", "y"))
            child.set("transform", f"translate({x} {y}) " + child.get("transform", ""))
            parents[child] = node
            parents.update(build_parent_map(child))
            walk(child)
            active.remove(ref)
            return
        if tag in DRAWABLE_TAGS:
            mat = world_matrix(node, parents)

            def point(x, y):
                x, y = apply_matrix(mat, x, y)
                return round((x - fx) / max(fw, 1e-6), 5), round((y - fy) / max(fh, 1e-6), 5)

            if tag == "path":
                paths = parse_path_geometry(node.get("d", ""))["subpaths"]
            elif tag == "line":
                paths = [([(parse_number(node.get("x" + i)) or 0, parse_number(node.get("y" + i)) or 0)
                           for i in "12"], False)]
            elif tag in ("polygon", "polyline"):
                nums = list(map(float, NUM_RE.findall(node.get("points", ""))))
                paths = [(list(zip(nums[::2], nums[1::2])), tag == "polygon")]
            else:
                box = get_shape_bbox(node)
                if box is None:
                    return
                x, y, w, h = box
                paths = [([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], True)]
            for pts, closed in paths:
                vertices = [point(*p) for p in pts]
                if len(set(vertices)) < 2:
                    continue
                has_stroke = is_stroke_visible(node, parents)
                has_fill = len(set(vertices)) >= 3 and paint_visible(node, parents, "fill")
                if has_stroke or has_fill:
                    if closed and len(paths) == 1 and not any(
                        inherited_prop(node, parents, k) not in (None, "none")
                        for k in ("marker", "marker-start", "marker-mid", "marker-end", "stroke-dasharray")
                    ):
                        vertices = _closed_contour(vertices)
                    rule = inherited_prop(node, parents, "fill-rule") or "nonzero"
                    shapes.append((tag, closed, vertices, rule if len(paths) > 1 else "", has_fill, has_stroke))
        for child in node:
            walk(child)

    walk(elem)
    digest = hashlib.sha256(json.dumps(sorted(shapes), separators=(",", ":")).encode("utf-8")).hexdigest()[:16]
    return {"sig_hash": digest, "count": len(shapes),
            "invalid": any(row[0] == "invalid-use" for row in shapes)}


def _load_auth_asset_sigs(asset_map: Dict[str, Any], search_dirs: Sequence[Path]) -> Dict[str, Dict[str, Any]]:
    sigs: Dict[str, Dict[str, Any]] = {}
    for aid, info in (asset_map.get("assets") or {}).items():
        if not isinstance(info, dict):
            continue
        cands: List[Path] = []
        src_val = info.get("source_path")
        keys_to_try = ("source_path",) if (isinstance(src_val, str) and src_val.strip()) else ("filename",)
        for k in keys_to_try:
            v = info.get(k)
            if not isinstance(v, str) or not v.strip():
                continue
            p = Path(v)
            if p.is_absolute():
                cands.append(p)
            elif p.parent != Path("."):
                for sd in search_dirs:
                    cands.append(sd / p)
            else:
                for sd in search_dirs:
                    cands.append(sd / p.name)
        for cp in cands:
            if cp.is_file() and cp.suffix.lower() == ".svg":
                try:
                    raw = cp.read_bytes()
                    aroot = ET.fromstring(raw)
                    resolve_css_styles(aroot)
                    sig = _svg_geom_sig(aroot, parse_viewbox(aroot))
                    sig["sha256"] = hashlib.sha256(raw).hexdigest()
                    sig["file"] = str(cp)
                    sigs[aid] = sig
                    break
                except Exception:
                    continue
    return sigs


def _pair_input_outputs(
    input_by_stem: Dict[str, Dict[str, Any]],
    out_analyses: Sequence[Dict[str, Any]],
    unify_report_path: Optional[str] = None,
) -> Dict[str, Optional[str]]:
    """Pair each output filename to at most one input stem without substring collisions."""
    result: Dict[str, Optional[str]] = {qa["file"]: None for qa in out_analyses}
    if not input_by_stem or not out_analyses:
        return result
    used_in: Set[str] = set()

    # Pass 0: explicit pairing from unify_series.py --report-out
    if unify_report_path and Path(unify_report_path).is_file():
        try:
            urep = json.loads(Path(unify_report_path).read_text(encoding="utf-8-sig"))
            explicit: Dict[str, str] = {}
            for row in urep.get("figures", []):
                if isinstance(row, dict) and row.get("input") and row.get("output"):
                    explicit[Path(row["output"]).name] = Path(row["input"]).stem
            for qa in out_analyses:
                k = explicit.get(qa["file"])
                if k and k in input_by_stem and k not in used_in:
                    result[qa["file"]] = k
                    used_in.add(k)
        except Exception:
            pass

    rem_out = [qa for qa in out_analyses if result[qa["file"]] is None]
    rem_in = [k for k in input_by_stem if k not in used_in]

    # Pass 1: single uniform (prefix, suffix) mapping all remaining outputs 1-to-1 to remaining inputs
    if rem_out and rem_in:
        first_stem = Path(rem_out[0]["file"]).stem
        cand_maps: List[Tuple[Tuple[int, int, int], Dict[str, str]]] = []
        seen_affix: Set[Tuple[str, str]] = set()
        for k in rem_in:
            start = 0
            while True:
                pos = first_stem.find(k, start)
                if pos < 0:
                    break
                start = pos + 1
                pre, suf = first_stem[:pos], first_stem[pos + len(k):]
                if (pre, suf) in seen_affix:
                    continue
                seen_affix.add((pre, suf))
                mapping: Dict[str, str] = {}
                used: Set[str] = set()
                ok = True
                for qa in rem_out:
                    st = Path(qa["file"]).stem
                    if not st.startswith(pre) or not st.endswith(suf) or len(st) < len(pre) + len(suf):
                        ok = False
                        break
                    core = st[len(pre): len(st) - len(suf) if suf else len(st)]
                    if core not in input_by_stem or core in used_in or core in used:
                        ok = False
                        break
                    mapping[qa["file"]] = core
                    used.add(core)
                if ok:
                    boundary_pen = int(bool(pre) and pre[-1] not in "_-.") + int(bool(suf) and suf[0] not in "_-.")
                    cand_maps.append(((boundary_pen, len(pre) + len(suf), len(suf)), mapping))
        if cand_maps:
            cand_maps.sort(key=lambda item: item[0])
            best_score = cand_maps[0][0]
            tied = [m for sc, m in cand_maps if sc == best_score]
            if len(tied) == 1:
                for fname, k in tied[0].items():
                    result[fname] = k
                    used_in.add(k)

    # Pass 2: exact names for mixed renames
    for qa in rem_out:
        stem = Path(qa["file"]).stem
        if result[qa["file"]] is None and stem in input_by_stem and stem not in used_in:
            result[qa["file"]] = stem
            used_in.add(stem)

    # Pass 3: boundary-delimited unique stem match for mixed/partial renaming
    for qa in out_analyses:
        if result[qa["file"]] is not None:
            continue
        stem = Path(qa["file"]).stem
        avail = [k for k in input_by_stem if k not in used_in]
        hits = [
            k for k in avail
            if re.search(rf"(?:^|[_\-.]){re.escape(k)}(?:$|[_\-.])", stem)
        ]
        if hits:
            best = max(hits, key=len)
            if sum(len(k) == len(best) for k in hits) == 1:
                result[qa["file"]] = best
                used_in.add(best)

    return result


def _nodes_match_geometry_and_labels(
    exp_nodes: Sequence[Tuple[str, Tuple[float, ...], Tuple[str, ...]]],
    act_nodes: Sequence[Tuple[str, Tuple[float, ...], Tuple[str, ...]]],
) -> bool:
    """Match nodes by ID first, allowing fallback on unique geometry + normalized labels for renamed IDs."""
    if len(exp_nodes) != len(act_nodes):
        return False
    rem_exp = list(exp_nodes)
    rem_act = list(act_nodes)
    matched_e: Set[int] = set()
    matched_a: Set[int] = set()
    for ei, (eid, ebox, elab) in enumerate(rem_exp):
        if not eid:
            continue
        for ai, (aid, abox, alab) in enumerate(rem_act):
            if ai in matched_a:
                continue
            if aid == eid and abox == ebox and alab == elab:
                matched_e.add(ei)
                matched_a.add(ai)
                break
    left_e = [(ebox, elab) for ei, (_, ebox, elab) in enumerate(rem_exp) if ei not in matched_e]
    left_a = [(abox, alab) for ai, (_, abox, alab) in enumerate(rem_act) if ai not in matched_a]
    if sorted(left_e) != sorted(left_a):
        return False
    counts = Counter(left_e)
    return all(counts[(ebox, elab)] == 1 for ei, (eid, ebox, elab) in enumerate(rem_exp) if ei not in matched_e and eid)


def analyze_svg_for_qa(
    svg_path: Path,
    asset_map: Optional[Dict[str, Any]] = None,
    auth_sigs: Optional[Dict[str, Dict[str, Any]]] = None,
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

    stage_visuals: Dict[str, Dict[str, Any]] = {}
    fonts: Set[str] = set()
    node_fills: Set[str] = set()
    node_strokes: Set[str] = set()
    node_stroke_widths: Set[str] = set()
    node_rx: Set[str] = set()
    connector_strokes: Set[str] = set()
    connector_widths: Set[str] = set()
    texts: List[str] = []
    text_boxes: List[Tuple[str, Tuple[float, float, float, float]]] = []

    node_shapes = classified["node_shapes"]
    text_items = classified["texts"]

    # Associate texts to stage nodes for canonical stage color consistency checking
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

        options = []
        x, y = tinfo["abs_x"], tinfo["abs_y"]
        for ninfo in node_shapes:
            bx, by, bw, bh = ninfo["abs_bbox"]
            inside = (bx - 4) <= x <= (bx + bw + 4) and (by - 4) <= y <= (by + bh + 10)
            together = ninfo["parent_is_group"] and tinfo["parent"] is ninfo["parent"]
            if inside or together:
                options.append(((not inside, not together, bw * bh, abs(bx + bw / 2 - x)), ninfo))
        if options:
            min(options, key=lambda v: v[0])[1]["texts"].append(tinfo)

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

        sk = el.get("data-series-key") or primary_stage_key(stage_label)
        if sk:
            entry = stage_visuals.setdefault(sk, {})
            entry["fill"] = f
            entry["stroke"] = s

        node_records.append(
            {
                "stage_label": stage_label,
                "labels": [t["text"] for t in ninfo["texts"]],
                "box": tuple(round(n, 4) for n in ninfo["abs_bbox"]),
                "stage_key": sk,
                "data_stage": ninfo["data_stage"],
                "series_node": el.get("data-series-node") or "",
                "element_id": ninfo["element_id"],
                "group_id": ninfo["group_id"],
                "fill": f,
                "stroke": s,
            }
        )

    # Check placed assets against actual resolved <use href> targets, symbol content, and source signatures
    asset_counts: Dict[str, int] = {}
    asset_boxes: List[Tuple[str, Tuple[float, float, float, float]]] = []
    asset_issues: List[str] = []
    placed_assets: List[Dict[str, Any]] = []
    asset_def_hashes: Dict[str, str] = {}
    placements = (asset_map or {}).get("placements", {}).get(svg_path.name)
    reg_assets = (asset_map or {}).get("assets") or {}
    expected_sym_by_aid = {
        aid: info.get("figure_symbols", {}).get(svg_path.name, info.get("symbol_id", ""))
        for aid, info in reg_assets.items()
        if isinstance(info, dict) and info.get("symbol_id")
    }
    aid_by_sym = {sid: aid for aid, sid in expected_sym_by_aid.items()}
    node_by_series = {nr["series_node"]: nr for nr in node_records if nr["series_node"]}

    native_uses = []
    definitions = {n for group in work_root.iter() if local_tag(group.tag) in ("defs", "symbol", "marker") for n in group.iter()}
    for el in work_root.iter():
        if el in definitions:
            continue
        if local_tag(el.tag) == "use" and is_visible(el, parent_map):
            parent = parent_map.get(el)
            while parent is not None and parent.get("class") != "unified-asset-instance":
                parent = parent_map.get(parent)
            if parent is None:
                ref = el.get("href") or el.get("{http://www.w3.org/1999/xlink}href") or ""
                if ref.startswith("#") and ref[1:] in aid_by_sym:
                    asset_issues.append(f"unassigned asset reference {ref}")
                use_mat = compose_matrix(
                    world_matrix(el, parent_map),
                    (1.0, 0.0, 0.0, 1.0, parse_number(el.get("x")) or 0.0, parse_number(el.get("y")) or 0.0),
                )
                native_uses.append((el.get("id") or "use", use_mat, _svg_geom_sig(el, ids=ids_map)["sig_hash"]))
        if local_tag(el.tag) != "g" or el.get("class") != "unified-asset-instance":
            continue
        declared_aid = (el.get("data-asset-id") or "").strip()
        series_node = (el.get("data-series-node") or "").strip()
        inst_idx = (el.get("data-instance-index") or "").strip()
        nr_ref = node_by_series.get(series_node)
        node_label = (nr_ref["stage_label"] if nr_ref else "") or (el.get("data-stage") or "").strip() or (f"node#{series_node}" if series_node else "unknown")
        loc_desc = f"node '{node_label}'" + (f" (instance {inst_idx})" if inst_idx else "")
        if not is_visible(el, parent_map):
            asset_issues.append(f"invisible asset instance wrapper '{declared_aid or '?'}' at {loc_desc}")
            continue
        uses = [ch for ch in el.iter() if ch not in definitions and local_tag(ch.tag) == "use"]
        if not uses:
            asset_issues.append(f"empty asset instance wrapper '{declared_aid or '?'}' at {loc_desc}: missing <use>")
            continue
        for ch in uses:
            href_attr = (ch.get("href") or "").strip()
            xlink_attr = (ch.get("{http://www.w3.org/1999/xlink}href") or "").strip()
            if href_attr and xlink_attr and href_attr != xlink_attr:
                asset_issues.append(f"conflicting href/xlink:href at {loc_desc}: {href_attr!r} vs {xlink_attr!r}")
            ref_str = href_attr or xlink_attr
            if not ref_str.startswith("#") or len(ref_str) < 2:
                asset_issues.append(f"missing or non-local asset <use> href at {loc_desc}: {ref_str!r}")
                continue
            target_id = ref_str[1:]
            sym = ids_map.get(target_id)
            if sym is None:
                asset_issues.append(f"broken asset reference #{target_id} at {loc_desc}")
                continue
            if not is_visible(ch, parent_map) or not is_visible(sym, parent_map):
                asset_issues.append(f"invisible asset instance '{declared_aid or target_id}' at {loc_desc}")
                continue
            has_drawable = any(local_tag(d.tag) in DRAWABLE_TAGS for d in sym.iter() if d is not sym)
            if not has_drawable and local_tag(sym.tag) not in DRAWABLE_TAGS:
                asset_issues.append(f"empty asset symbol #{target_id} at {loc_desc}")
                continue
            sym_aid = (sym.get("data-asset-id") or "").strip()
            map_aid = aid_by_sym.get(target_id, "")
            if sym_aid and map_aid and sym_aid != map_aid:
                asset_issues.append(f"asset symbol #{target_id} data-asset-id='{sym_aid}' conflicts with asset_map '{map_aid}'")
            actual_aid = map_aid or sym_aid or (target_id[6:] if target_id.startswith("asset-") else target_id)
            expected_sym = expected_sym_by_aid.get(declared_aid, "")
            if declared_aid and (actual_aid != declared_aid or (expected_sym and target_id != expected_sym)):
                asset_issues.append(
                    f"wrong asset reference at {loc_desc}: data-asset-id='{declared_aid}' "
                    f"but <use> resolves to '{actual_aid}' (#{target_id})"
                )
            elif not declared_aid:
                asset_issues.append(f"asset instance wrapper missing data-asset-id at {loc_desc} (<use> #{target_id})")
            sym_sha = (sym.get("data-source-sha256") or "").strip()
            if sym_sha and actual_aid:
                prev_h = asset_def_hashes.get(actual_aid)
                if prev_h and prev_h != sym_sha:
                    asset_issues.append(f"conflicting data-source-sha256 for asset '{actual_aid}' within SVG")
                asset_def_hashes[actual_aid] = sym_sha
            svb_raw = sym.get("data-viewbox")
            svb_tuple: Optional[Tuple[float, float, float, float]] = None
            if svb_raw:
                nums = [float(x) for x in svb_raw.split()]
                if len(nums) == 4:
                    svb_tuple = (nums[0], nums[1], nums[2], nums[3])
            # Compare in asset coordinates, with paint inherited from the actual instance.
            instance = copy.deepcopy(sym)
            for prop in ("fill", "stroke", "stroke-width", "fill-opacity", "stroke-opacity"):
                val = inherited_prop(ch, parent_map, prop)
                if val and get_effective_prop(instance, prop) in (None, "inherit"):
                    instance.set(prop, val)
            got_sig = _svg_geom_sig(instance, svb_tuple)
            if got_sig["invalid"]:
                asset_issues.append(f"invalid nested reference in asset #{target_id} at {loc_desc}")
            if not got_sig["count"] and not any(local_tag(n.tag) == "image" for n in sym.iter()):
                asset_issues.append(f"no visible geometry in asset #{target_id} at {loc_desc}")
                continue
            if auth_sigs and actual_aid in auth_sigs:
                exp_sig = auth_sigs[actual_aid]
                if got_sig["sig_hash"] != exp_sig["sig_hash"]:
                    asset_issues.append(
                        f"asset symbol #{target_id} ('{actual_aid}') geometry differs from authorized source "
                        f"({got_sig['sig_hash']} != {exp_sig['sig_hash']})"
                    )
            asset_counts[actual_aid] = asset_counts.get(actual_aid, 0) + 1
            st_key = primary_stage_key(el.get("data-stage") or "")
            if st_key:
                sv_ent = stage_visuals.setdefault(st_key, {})
                sv_ent["asset_id"] = actual_aid
                used_set = sv_ent.setdefault("assets_used", [])
                if actual_aid not in used_set:
                    used_set.append(actual_aid)
            placed_assets.append(
                {
                    "declared_asset_id": declared_aid,
                    "actual_asset_id": actual_aid,
                    "href": ref_str,
                    "series_node": series_node,
                    "node_label": node_label,
                    "stage_key": st_key,
                    "instance_index": inst_idx,
                }
            )
            if nr_ref is None and node_by_series:
                asset_issues.append(f"unassigned asset #{target_id} at {loc_desc}")
            if svb_tuple is None and placements:
                asset_issues.append(f"missing asset frame for #{target_id} at {loc_desc}")
            if svb_tuple is not None:
                ux, uy = (parse_number(ch.get(k)) or 0 for k in ("x", "y"))
                mat = world_matrix(ch, parent_map)
                ab = world_box(mat, (svb_tuple[0] + ux, svb_tuple[1] + uy, *svb_tuple[2:]))
                cx, cy = ab[0] + ab[2] / 2, ab[1] + ab[3] / 2
                if placements is not None:
                    slot = next((p for p in placements if p["asset_id"] == actual_aid
                                 and abs(p["x"] - ab[0]) <= 1 and abs(p["y"] - ab[1]) <= 1
                                 and abs(p["size"] - max(ab[2:])) <= 1), None)
                    if (not slot or mat[0] <= 0 or abs(mat[0] - mat[3]) > 1e-6
                            or abs(mat[1]) + abs(mat[2]) > 1e-6):
                        asset_issues.append(f"asset #{target_id} placement differs from map at {loc_desc}")
                else:
                    slot = None
                if nr_ref and point_to_box_dist(cx, cy, nr_ref["box"]) > 1:
                    if not slot or slot.get("slot") != "above":
                        asset_issues.append(f"asset #{target_id} is outside its assigned {loc_desc}")
                if ab[0] < vx - 2 or ab[1] < vy - 2 or ab[0] + ab[2] > vx + vw + 2 or ab[1] + ab[3] > vy + vh + 2:
                    asset_issues.append(f"asset '{actual_aid}' extends outside canvas viewBox")
                for prev_aid, prev_b in asset_boxes:
                    if boxes_overlap(ab, prev_b, pad=-0.5):
                        asset_issues.append(f"overlapping asset instances '{prev_aid}' and '{actual_aid}'")
                asset_boxes.append((actual_aid, ab))

    arrow_orients = arrow_marker_orients(work_root)
    arrows = set(arrow_orients)
    node_boxes = [n["abs_bbox"] for n in node_shapes]
    ah_centers: List[Tuple[float, float]] = []
    for ah in classified["arrow_heads"]:
        ah_bb = get_shape_bbox(ah)
        if ah_bb is not None:
            wb = world_box(world_matrix(ah, parent_map), ah_bb)
            ah_centers.append((wb[0] + wb[2] / 2.0, wb[1] + wb[3] / 2.0))
    edge_items = []
    for conn in classified["connectors"]:
        ck = connector_key(conn, parent_map, arrows, arrow_orients, ids_map)
        elig = is_eligible_for_added_arrowhead(conn, parent_map, node_boxes, ah_centers, texts=text_items)
        edge_items.append((ck, elig))
        cs = normalize_hex_color(get_effective_prop(conn, "stroke"))
        cw = get_effective_prop(conn, "stroke-width")
        if cs:
            connector_strokes.add(cs)
        if cw:
            connector_widths.add(cw.strip())
    edge_items.sort(key=lambda item: item[0])
    edges = [ck for ck, _ in edge_items]
    arrow_head_keys = sorted(arrowhead_key(ah, parent_map) for ah in classified["arrow_heads"])

    # Check icon-text bounding-box overlap (advisory warning if any icon overlaps text)
    icon_text_overlaps: List[str] = []
    for aid, ab in asset_boxes:
        for txt, tb in text_boxes:
            if boxes_overlap(ab, tb, pad=-2.0):
                icon_text_overlaps.append(f"asset '{aid}' may overlap text '{txt}'")

    return {
        "file": svg_path.name,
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
        "edges": edges,
        "edge_items": edge_items,
        "arrow_heads": len(classified["arrow_heads"]),
        "arrow_head_keys": arrow_head_keys,
        "connector_strokes": sorted(connector_strokes),
        "connector_widths": sorted(connector_widths),
        "duplicate_ids": duplicate_ids,
        "broken_uses": broken_refs,
        "native_uses": sorted(native_uses),
        "asset_counts": asset_counts,
        "asset_issues": list(dict.fromkeys(asset_issues)),
        "placed_assets": placed_assets,
        "asset_def_hashes": asset_def_hashes,
        "icon_text_overlaps": icon_text_overlaps,
        "stage_visuals": stage_visuals,
        "node_records": node_records,
    }


def check_png(png_path: Path, expected_orientation: Optional[str] = None, viewbox: Optional[List[float]] = None, node_boxes=()) -> Dict[str, Any]:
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
            rgb = im.convert("RGB")
            if all(lo == hi for lo, hi in rgb.getextrema()):
                non_blank = False
            # Legacy previews without a render report: catch wholly empty labelled regions.
            if viewbox and len(viewbox) == 4 and min(viewbox[2:]) > 0 and node_boxes and aspect_ok:
                vx, vy, vw, vh = viewbox
                empty = 0
                for x, y, bw, bh in node_boxes:
                    box = (round((x-vx)*w/vw), round((y-vy)*h/vh),
                           round((x+bw-vx)*w/vw), round((y+bh-vy)*h/vh))
                    if 0 <= box[0] < box[2] <= w and 0 <= box[1] < box[3] <= h:
                        empty += int(all(lo == hi for lo, hi in rgb.crop(box).getextrema()))
                if non_blank and empty > len(node_boxes) / 2:
                    return {"exists": True, "valid": False, "error": "Empty labelled node regions in PNG"}
    except ImportError:
        pass
    except (OSError, ValueError) as exc:
        return {"exists": True, "valid": False, "error": f"PNG decode failed: {exc}"}

    return {
        "exists": True,
        "valid": w > 0 and h > 0 and orient_ok and aspect_ok and non_blank,
        "width": w,
        "height": h,
        "bytes": len(data),
        "orientation": orient,
        "orientation_matches_svg": orient_ok,
        "aspect_matches_svg": aspect_ok,
        "non_blank": non_blank,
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

    path_keys = {"path", "file", "svg", "png", "style_config", "asset_mapping",
                 "outputs", "svg_files", "png_files", "preview_images", "unified_figures"}
    if isinstance(contract, dict):
        req_files = contract.get("required_files") or contract.get("files") or []
        if isinstance(req_files, list):
            for rf in req_files:
                fstr = rf.get("path", rf.get("filename")) if isinstance(rf, dict) else rf
                if isinstance(fstr, str):
                    check_file(fstr)

        # File policy is independent of which schema alternatives match.
        pending = []
        def equal(a, b):
            if isinstance(a, dict) and isinstance(b, dict):
                return a.keys() == b.keys() and all(equal(a[k], b[k]) for k in a)
            if isinstance(a, list) and isinstance(b, list):
                return len(a) == len(b) and all(equal(x, y) for x, y in zip(a, b))
            return isinstance(a, bool) == isinstance(b, bool) and a == b

        def walk_schema(obj: Any, spec: Any, loc: str, required: bool = False, source: bool = False) -> None:
            if spec is False:
                errors.append(f"{loc}: disallowed by schema")
                return
            if not isinstance(spec, dict):
                spec = {}
            def matches_branch(branch, probe=False):
                start, offset = len(errors), len(pending)
                walk_schema(obj, branch, loc, source=source)
                valid = len(errors) == start
                del errors[start:]
                if probe or not valid:
                    del pending[offset:]
                return valid

            if "if" in spec:
                choice = "then" if matches_branch(spec["if"], True) else "else"
                if choice in spec:
                    walk_schema(obj, spec[choice], loc, source=source)
            if "not" in spec and matches_branch(spec["not"], True):
                errors.append(f"{loc}: matched forbidden schema")
            for keyword in ("anyOf", "oneOf", "allOf"):
                branches = spec.get(keyword)
                if not isinstance(branches, list):
                    continue
                matches = sum(matches_branch(branch) for branch in branches)
                if not {"anyOf": matches > 0, "oneOf": matches == 1, "allOf": matches == len(branches)}[keyword]:
                    errors.append(f"{loc}: {keyword} failed ({matches} matching branches)")
            type_map = {
                "string": str, "array": list, "object": dict,
                "integer": int, "number": (float, int), "boolean": bool, "null": type(None),
            }
            expected_t = spec.get("type")
            allowed_types: List[str] = (
                [expected_t] if isinstance(expected_t, str)
                else ([t for t in expected_t if isinstance(t, str)] if isinstance(expected_t, list) else [])
            )
            if allowed_types:
                type_ok = False
                for tname in allowed_types:
                    py_t = type_map.get(tname)
                    if py_t is None:
                        continue
                    if tname == "integer" and isinstance(obj, float) and obj.is_integer():
                        type_ok = True
                        break
                    if isinstance(obj, py_t) and not (tname in ("number", "integer") and isinstance(obj, bool)):
                        type_ok = True
                        break
                if not type_ok:
                    errors.append(f"{loc}: expected type {expected_t}, got {type(obj).__name__}")
            if "const" in spec and not equal(obj, spec["const"]):
                errors.append(f"{loc}: expected const {spec['const']!r}, got {obj!r}")
            if isinstance(spec.get("enum"), list) and not any(equal(obj, choice) for choice in spec["enum"]):
                errors.append(f"{loc}: value {obj!r} not in enum {spec['enum']!r}")
            if isinstance(obj, dict):
                req_fields = spec.get("required_fields") or spec.get("required") or []
                req_names: Set[str] = set()
                if isinstance(req_fields, list):
                    for f in req_fields:
                        k = f.get("name") if isinstance(f, dict) else f
                        if isinstance(k, str):
                            req_names.add(k)
                            if k not in obj:
                                errors.append(f"{loc}: missing required output_contract field '{k}'")
                props = spec.get("properties")
                for k, v in obj.items():
                    is_source = source or k in ("source_file", "source_path", "input", "source_input")
                    if isinstance(props, dict) and spec.get("additionalProperties") is False and k not in props:
                        errors.append(f"{loc}: unexpected property '{k}' (additionalProperties=false)")
                    child_spec = props.get(k, {}) if isinstance(props, dict) else {}
                    walk_schema(v, child_spec, f"{loc}.{k}", required=(k in req_names), source=is_source)
            elif isinstance(obj, list):
                min_items = spec.get("minItems", 0)
                if isinstance(min_items, int) and len(obj) < min_items:
                    errors.append(f"{loc}: expected at least {min_items} items, got {len(obj)}")
                max_items = spec.get("maxItems")
                if isinstance(max_items, int) and len(obj) > max_items:
                    errors.append(f"{loc}: expected at most {max_items} items, got {len(obj)}")
                for idx_i, item in enumerate(obj):
                    walk_schema(item, spec.get("items", {}), f"{loc}[{idx_i}]", required=required, source=source)
            elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
                min_v = spec.get("minimum")
                if isinstance(min_v, (int, float)) and obj < min_v:
                    errors.append(f"{loc}: value {obj} < minimum {min_v}")
                max_v = spec.get("maximum")
                if isinstance(max_v, (int, float)) and obj > max_v:
                    errors.append(f"{loc}: value {obj} > maximum {max_v}")
            elif isinstance(obj, str):
                key_name = loc.split(".")[-1].split("[")[0]
                if "pattern" in spec and not re.search(spec["pattern"], obj):
                    errors.append(f"{loc}: string does not match pattern {spec['pattern']!r}")
                min_len = spec.get("minLength")
                len_flagged = False
                if isinstance(min_len, int) and len(obj) < min_len:
                    errors.append(f"{loc}: string length {len(obj)} < minLength {min_len}")
                    len_flagged = True
                max_len = spec.get("maxLength")
                if isinstance(max_len, int) and len(obj) > max_len:
                    errors.append(f"{loc}: string length {len(obj)} > maxLength {max_len}")
                low = obj.lower()
                if not source and not obj.strip() and key_name in path_keys:
                    pending.append((loc, required and not len_flagged, min_len == 0, None))
                elif not source and low.endswith((".svg", ".png", ".json", ".yaml", ".yml", ".csv")) and (
                    "/" in obj or "\\" in obj or key_name in path_keys
                ):
                    pending.append((loc, False, False, obj))

        walk_schema(result_data, contract.get("result_schema", contract), "result")
        for name in sorted({path for _, _, _, path in pending if path}):
            check_file(name)
        empty = {loc for loc, required, _, _ in pending if required}
        for loc in sorted(empty - {loc for loc, _, allowed, _ in pending if allowed}):
            errors.append(f"{loc}: required path field must be non-empty")
    else:
        # Still check explicit local file paths referenced in result_data
        def scan_paths(obj: Any, key_hint: str = "") -> None:
            if isinstance(obj, str):
                low = obj.lower()
                if any(low.endswith(ext) for ext in (".svg", ".png", ".json", ".yaml", ".yml", ".csv")) and (
                    "/" in obj or "\\" in obj or key_hint in path_keys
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
    parser = argparse.ArgumentParser(description="Verify unified scientific figure series quality and output contract.")
    parser.add_argument("--input-svgs", nargs="*", default=[], help="Original input series SVGs")
    parser.add_argument("--output-svgs", nargs="+", required=True, help="Unified output series SVGs")
    parser.add_argument("--style-config", required=True, help="Exported reusable style_config.json")
    parser.add_argument("--asset-map", default=None, help="Exported reusable asset_map.json")
    parser.add_argument("--assets-dir", "--asset-dir", dest="assets_dir", nargs="*", default=[], help="Optional directory(ies) containing authorized source asset SVGs")
    parser.add_argument("--terms", default=None, help="Optional input terms.csv")
    parser.add_argument("--unify-report", default=None, help="Optional unify_series.py --report-out JSON for explicit input/output pairing")
    parser.add_argument("--render-report", help="Check SVG/PNG digests from render_previews.py")
    parser.add_argument("--png-dir", default=None, help="Optional directory containing PNG previews")
    parser.add_argument("--png-files", nargs="*", default=[], help="Optional explicit list of PNG files matching --output-svgs")
    parser.add_argument("--require-png", action="store_true", help="Fail if PNG previews are missing or invalid")
    parser.add_argument("--allow-added-arrowheads", action="store_true", help="Externally authorize newly added marker-end arrowheads on unmarked node-to-node connectors (never guides)")
    parser.add_argument("--arrow-figures", nargs="*", default=[], help="Optional filenames/stems restricting --allow-added-arrowheads")
    parser.add_argument("--allow-asset-drift", action="store_true", help="Acknowledge source asset SHA-256 change recorded in asset_map.json")
    parser.add_argument("--case-json", default=None, help="Optional /input/case.json containing output_contract")
    parser.add_argument("--result-json", default=None, help="Optional /app/output/result.json to validate")
    parser.add_argument("--output-dir", default="/app/output", help="Output directory root for resolving relative paths")
    parser.add_argument("--report-out", default=None, help="Optional path to write verification report JSON")
    args = parser.parse_args()

    errors: List[str] = []
    warnings: List[str] = []

    style_path = Path(args.style_config)
    if not style_path.is_file():
        errors.append(f"Reusable style config not found: {style_path}")
        style_cfg: Dict[str, Any] = {}
    else:
        style_cfg = json.loads(style_path.read_text(encoding="utf-8-sig"))

    asset_map: Dict[str, Any] = {}
    for path in (args.asset_map, args.terms, args.case_json, args.render_report, args.unify_report):
        if path and not Path(path).is_file():
            errors.append(f"Explicit input file missing: {path}")
    if args.asset_map and Path(args.asset_map).is_file():
        asset_map = json.loads(Path(args.asset_map).read_text(encoding="utf-8-sig"))

    asset_search_dirs: List[Path] = []
    for d in args.assets_dir:
        dp = Path(d)
        if dp not in asset_search_dirs:
            asset_search_dirs.append(dp)
    for src_p in ([args.asset_map] if args.asset_map else []) + list(args.input_svgs):
        par = Path(src_p).parent
        if par not in asset_search_dirs:
            asset_search_dirs.append(par)
    auth_sigs = _load_auth_asset_sigs(asset_map, asset_search_dirs) if asset_map else {}
    # Compare against the original input, not just the exported registry.
    removed_uses = {}
    if args.unify_report and Path(args.unify_report).is_file():
        report = json.loads(Path(args.unify_report).read_text(encoding="utf-8-sig"))
        removed_uses = {Path(row["output"]).name: Counter(row.get("removed_uses", []))
                        for row in report.get("figures", []) if row.get("output")}
        source_map = report.get("asset_map_input")
        if source_map and args.asset_map and Path(source_map).resolve() == Path(args.asset_map).resolve():
            source_map = None
        if source_map and Path(source_map).is_file():
            raw = json.loads(Path(source_map).read_text(encoding="utf-8-sig"))
            original = parse_assets_map(raw, [*map(Path, args.assets_dir), Path(source_map).parent], "")
            for rule in original["stage_mappings"]:
                aid = rule["asset_id"]
                expected = original["assets"][aid]
                actual = asset_map.get("assets", {}).get(aid, {})
                if (rule not in asset_map.get("stage_mappings", []) or expected.get("filename") != actual.get("filename")
                        or (expected.get("sha256") and expected["sha256"] != actual.get("sha256"))):
                    errors.append(f"Exported asset binding differs from input for stage '{rule['stage']}'")
        elif source_map:
            warnings.append("Original asset map unavailable; verify stage bindings manually")

    terms_rules = load_terms_rules(Path(args.terms)) if args.terms else style_cfg.get("terms", load_terms_rules(None))

    input_by_stem: Dict[str, Dict[str, Any]] = {}
    for isp in [Path(p) for p in args.input_svgs]:
        if not isp.is_file():
            errors.append(f"Input SVG missing: {isp}")
        elif isp.stem in input_by_stem:
            errors.append(f"Duplicate input SVG stem: {isp.stem}")
        else:
            input_by_stem[isp.stem] = analyze_svg_for_qa(isp)

    out_analyses: List[Dict[str, Any]] = []
    for osp in [Path(p) for p in args.output_svgs]:
        if not osp.is_file():
            errors.append(f"Output SVG missing: {osp}")
            continue
        try:
            qa = analyze_svg_for_qa(osp, asset_map=asset_map, auth_sigs=auth_sigs)
            qa["svg_path"] = str(osp)
            out_analyses.append(qa)
        except Exception as exc:
            errors.append(f"Output SVG invalid XML ({osp}): {exc}")

    # 1. Cross-figure style unification & SVG DOM integrity checks
    target_font = style_cfg.get("typography", {}).get("font_family")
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
        for ov in qa["icon_text_overlaps"]:
            warnings.append(f"{qa['file']}: {ov}")

        if target_font:
            bad_fonts = [f for f in qa["fonts"] if f != target_font]
            if bad_fonts:
                errors.append(f"{qa['file']}: non-unified font(s) {bad_fonts}, expected '{target_font}'")

        for sk, sv in qa["stage_visuals"].items():
            if sv.get("fill"):
                cross_stage_fills.setdefault(sk, set()).add(sv["fill"])
            for aid_u in sv.get("assets_used", []):
                cross_stage_assets.setdefault(sk, set()).add(aid_u)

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

    # 2. Content, orientation, node count, and terminology preservation checks
    replacements = terms_rules.get("replacements", [])
    pair_map = _pair_input_outputs(input_by_stem, out_analyses, args.unify_report)
    allow_arrow_set = {x.lower() for x in args.arrow_figures}
    paired = set()

    for qa in out_analyses:
        key = pair_map.get(qa["file"])
        if input_by_stem and (not key or key in paired):
            errors.append(f"{qa['file']}: no unique input SVG match")
        if key:
            paired.add(key)
            inp = input_by_stem[key]
            original = Counter((mat, sig) for _, mat, sig in inp["native_uses"])
            actual = Counter((mat, sig) for _, mat, sig in qa["native_uses"])
            missing = original - actual
            for uid, mat, sig in inp["native_uses"]:
                allowed = removed_uses.get(qa["file"], {})
                if missing[mat, sig] and allowed.get(uid, 0):
                    missing[mat, sig] -= 1
                    allowed[uid] -= 1
            if +missing or actual - original:
                errors.append(f"{qa['file']}: original SVG use instances changed")
            allow_arrows_here = bool(args.allow_added_arrowheads) and (
                not allow_arrow_set
                or key.lower() in allow_arrow_set
                or f"{key}.svg".lower() in allow_arrow_set
            )
            exp_counter = Counter(ck for ck, _ in inp["edge_items"])
            act_counter = Counter(qa["edges"])
            if act_counter != exp_counter:
                unresolved_exp = exp_counter - act_counter
                unresolved_act = act_counter - exp_counter
                # Only a bare input may acquire an authorized end marker. Never waive a lost marker.
                if allow_arrows_here:
                    for ck, eligible in inp["edge_items"]:
                        if eligible and unresolved_exp[ck]:
                            added = (*ck[:4], "arrow", ck[5])
                            if unresolved_act[added]:
                                unresolved_exp[ck] -= 1
                                unresolved_act[added] -= 1
                    unresolved_exp += Counter()
                    unresolved_act += Counter()
                if unresolved_exp or unresolved_act:
                    miss_desc = [f"id={c[0]!r} ends={c[1]} m=({c[2]},{c[3]},{c[4]}) vis={c[5]}" for c in sorted(unresolved_exp)][:4]
                    extra_desc = [f"id={c[0]!r} ends={c[1]} m=({c[2]},{c[3]},{c[4]}) vis={c[5]}" for c in sorted(unresolved_act)][:4]
                    vis_drop = any(c[5] for c in unresolved_exp) and any(not c[5] for c in unresolved_act)
                    reason = "connector became invisible (stroke-opacity/stroke)" if vis_drop else "connector route, dash, direction, markers, or visibility changed"
                    errors.append(f"{qa['file']}: {reason} (expected={miss_desc}, actual={extra_desc})")
            if qa["arrow_head_keys"] != inp["arrow_head_keys"]:
                errors.append(
                    f"{qa['file']}: standalone arrowhead count, position, orientation, or visibility changed "
                    f"(expected {len(inp['arrow_head_keys'])}, actual {len(qa['arrow_head_keys'])})"
                )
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

            # The same longest-match operation protects standalone terms, not substrings of aliases.
            expected_labels = [
                (n["element_id"], tuple(round(v, 2) for v in n["box"]), tuple(sorted(apply_terms_to_string(t, terms_rules) for t in n["labels"])))
                for n in inp["node_records"]
            ]
            actual_labels = [
                (n["element_id"], tuple(round(v, 2) for v in n["box"]), tuple(sorted(n["labels"])))
                for n in qa["node_records"]
            ]
            if not _nodes_match_geometry_and_labels(expected_labels, actual_labels):
                errors.append(f"{qa['file']}: node geometry or assigned labels changed")

        out_blob = "\n".join(qa["texts"])
        for src, dst in replacements:
            if src != dst and src not in dst:
                lwb = r"\b" if re.match(r"^[A-Za-z0-9]", src) else ""
                rwb = r"\b" if re.search(r"[A-Za-z0-9]$", src) else ""
                if re.search(f"{lwb}{re.escape(src)}{rwb}", out_blob):
                    warnings.append(f"{qa['file']}: source alias '{src}' still present (canonical: '{dst}')")

    for missing in sorted(set(input_by_stem) - paired):
        errors.append(f"Missing output SVG for input: {missing}")

    # 3. Exact asset mapping & count verification (distinguishing per_node vs per_figure quotas)
    stage_mappings = asset_map.get("stage_mappings", [])
    if stage_mappings:
        total_placed = sum(sum(qa["asset_counts"].values()) for qa in out_analyses)
        if total_placed == 0:
            errors.append("asset_map.json defines stage_mappings, but zero asset instances were placed in output SVGs")

        for qa in out_analyses:
            paired_input = input_by_stem.get(pair_map.get(qa["file"]), {})
            rule_file = paired_input.get("file", qa["file"])
            expected_by_asset: Dict[str, int] = {}
            rule_hits: Dict[int, int] = {}
            for nr in qa["node_records"]:
                hit = match_stage_mapping(nr, stage_mappings, rule_file)
                if hit is not None:
                    r_idx, _ = hit
                    rule_hits[r_idx] = rule_hits.get(r_idx, 0) + 1
            for r_idx, matched_n in rule_hits.items():
                rule = stage_mappings[r_idx]
                aid = rule["asset_id"]
                cnt = int(rule.get("count", 1))
                scope = rule.get("count_scope", "per_node")
                expected_add = cnt if scope == "per_figure" else (cnt * matched_n)
                expected_by_asset[aid] = expected_by_asset.get(aid, 0) + expected_add

            for aid in sorted(set(expected_by_asset) | set(qa["asset_counts"])):
                exp_c = expected_by_asset.get(aid, 0)
                act_c = qa["asset_counts"].get(aid, 0)
                if act_c != exp_c:
                    errors.append(f"{qa['file']}: asset '{aid}' actually rendered {act_c} time(s), expected exactly {exp_c}")

            # Verify per-node asset identity and count when data-series-node annotations are present
            placed_by_node: Dict[str, Counter] = {}
            for pa in qa.get("placed_assets", []):
                sn = pa.get("series_node")
                if sn:
                    placed_by_node.setdefault(sn, Counter())[pa["actual_asset_id"]] += 1
            if placed_by_node:
                for nr in qa["node_records"]:
                    sn = nr.get("series_node")
                    if not sn:
                        continue
                    hit = match_stage_mapping(nr, stage_mappings, rule_file)
                    if hit is None:
                        continue
                    _, rule = hit
                    if rule.get("count_scope", "per_node") == "per_node":
                        exp_aid = rule["asset_id"]
                        exp_n = int(rule.get("count", 1))
                        got_map = dict(placed_by_node.get(sn, {}))
                        if got_map != ({exp_aid: exp_n} if exp_n > 0 else {}):
                            errors.append(
                                f"{qa['file']}: node '{nr['stage_label']}' expects {{{exp_aid!r}: {exp_n}}}, "
                                f"actual rendered {got_map}"
                            )

            # Verify recorded figure_instances matches actual rendered SVG
            recorded = asset_map.get("figure_instances", {}).get(qa["file"])
            if isinstance(recorded, dict) and recorded != qa["asset_counts"]:
                errors.append(f"{qa['file']}: asset_map.figure_instances {recorded} != actual SVG counts {qa['asset_counts']}")

    # 3b. Cross-figure and asset_map source SHA-256 consistency (catch silent incremental asset drift)
    reg_assets = asset_map.get("assets") or {}
    if isinstance(reg_assets, dict) and not args.allow_asset_drift:
        for aid, ainfo in reg_assets.items():
            if isinstance(ainfo, dict) and ainfo.get("sha256_changed"):
                prev_s = str(ainfo.get("previous_sha256") or "")[:12]
                cur_s = str(ainfo.get("sha256") or "")[:12]
                errors.append(
                    f"asset '{aid}' source file SHA-256 drifted on reuse ({prev_s} -> {cur_s}); "
                    f"verify authorized asset or pass --allow-asset-drift after re-unifying series"
                )
    cross_asset_hashes: Dict[str, Dict[str, List[str]]] = {}
    for qa in out_analyses:
        for aid, sym_sha in qa.get("asset_def_hashes", {}).items():
            cross_asset_hashes.setdefault(aid, {}).setdefault(sym_sha, []).append(qa["file"])
            ainfo = reg_assets.get(aid) if isinstance(reg_assets, dict) else None
            map_sha = ainfo.get("sha256") if isinstance(ainfo, dict) else None
            if map_sha and sym_sha != map_sha:
                errors.append(
                    f"{qa['file']}: embedded asset '{aid}' data-source-sha256 ({sym_sha[:12]}) "
                    f"!= asset_map sha256 ({map_sha[:12]})"
                )
            if aid in auth_sigs and auth_sigs[aid].get("sha256") and sym_sha != auth_sigs[aid]["sha256"] and not args.allow_asset_drift:
                errors.append(
                    f"{qa['file']}: embedded asset '{aid}' data-source-sha256 ({sym_sha[:12]}) "
                    f"!= authorized source file ({auth_sigs[aid]['sha256'][:12]})"
                )
    for aid, by_hash in cross_asset_hashes.items():
        if len(by_hash) > 1:
            detail = {h[:12]: fs for h, fs in by_hash.items()}
            errors.append(f"asset '{aid}' has inconsistent data-source-sha256 across series figures: {detail}")

    # 4. PNG preview verification
    png_checks: Dict[str, Any] = {}
    render_pairs = set()
    if args.render_report and Path(args.render_report).is_file():
        try:
            report = json.loads(Path(args.render_report).read_text(encoding="utf-8-sig"))
        except ValueError as exc:
            errors.append(f"Invalid render report: {exc}")
            report = {}
        if not isinstance(report, dict) or report.get("status") != "completed":
            errors.append("Incomplete render report")
            report = {}
        for row in report.get("rendered", []):
            render_pairs.add((row.get("svg_sha256"), row.get("png_sha256")))
            warnings.extend(f"{row['svg']}: {w}" for w in row.get("warnings", []))
    if args.png_files or args.png_dir or args.require_png or args.render_report:
        for idx_f, qa in enumerate(out_analyses):
            if idx_f < len(args.png_files):
                png_path = Path(args.png_files[idx_f])
            elif args.png_dir:
                png_path = Path(args.png_dir) / f"{Path(qa['file']).stem}.png"
            else:
                errors.append(f"No PNG path for {qa['file']}")
                continue
            boxes = [n["box"] for n in qa["node_records"] if n["labels"]] if not args.render_report else []
            pchk = check_png(png_path, qa["orientation"], qa["viewBox"], boxes)
            if args.render_report and pchk["valid"]:
                pair = (hashlib.sha256(Path(qa["svg_path"]).read_bytes()).hexdigest(),
                        hashlib.sha256(png_path.read_bytes()).hexdigest())
                if pair not in render_pairs:
                    errors.append(f"{qa['file']}: SVG/PNG pair differs from render report")
            png_checks[png_path.name] = pchk
            if (args.require_png or args.render_report) and not pchk["valid"]:
                errors.append(f"PNG preview invalid or missing for {qa['file']}: {pchk}")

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

    # Strip internal records from compact summary figures output while keeping all standard fields
    clean_figures = [
        {k: v for k, v in qa.items() if k not in ("node_records", "edges", "edge_items", "arrow_head_keys", "svg_path", "asset_def_hashes")}
        for qa in out_analyses
    ]

    report = {
        "passed": len(errors) == 0,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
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
