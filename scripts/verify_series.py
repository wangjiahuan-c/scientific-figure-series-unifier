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
import io
import json
import re
import struct
import sys
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from svg_utils import (
    boxes_overlap,
    build_parent_map,
    canonical_stage_keys,
    classify_svg_elements,
    element_text,
    estimate_text_bbox,
    get_effective_prop,
    local_tag,
    norm_key,
    normalize_hex_color,
    parse_number,
    parse_viewbox,
    primary_stage_key,
    resolve_css_styles,
    world_box,
    world_matrix,
)
from unify_series import apply_terms_to_string, load_terms_rules, match_stage_mapping

PNG_SIG = b"\x89PNG\r\n\x1a\n"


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


def analyze_svg_for_qa(svg_path: Path) -> Dict[str, Any]:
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

    # Check placed assets: visibility, bounds, icon-icon overlaps, per-stage counts
    asset_counts: Dict[str, int] = {}
    asset_boxes: List[Tuple[str, Tuple[float, float, float, float]]] = []
    asset_issues: List[str] = []
    stage_visuals: Dict[str, Dict[str, Optional[str]]] = {}

    for el in work_root.iter():
        if local_tag(el.tag) == "g" and el.get("class") == "unified-asset-instance" and el.get("data-asset-id"):
            aid = el.get("data-asset-id", "")
            asset_counts[aid] = asset_counts.get(aid, 0) + 1
            st_key = primary_stage_key(el.get("data-stage") or "")
            if st_key:
                stage_visuals.setdefault(st_key, {})["asset_id"] = aid
            for ch in el:
                if local_tag(ch.tag) == "use":
                    href = (ch.get("href") or ch.get("{http://www.w3.org/1999/xlink}href") or "").lstrip("#")
                    sym = ids_map.get(href)
                    if sym is None:
                        asset_issues.append(f"broken asset reference #{href}")
                        continue
                    if not _is_visible(ch, parent_map) or not _is_visible(sym, parent_map):
                        asset_issues.append(f"invisible asset instance '{aid}'")
                    svb_raw = sym.get("data-viewbox")
                    if svb_raw:
                        nums = [float(x) for x in svb_raw.split()]
                        if len(nums) == 4:
                            ab = world_box(world_matrix(ch, parent_map), (nums[0], nums[1], nums[2], nums[3]))
                            if ab[0] < vx - 2 or ab[1] < vy - 2 or ab[0] + ab[2] > vx + vw + 2 or ab[1] + ab[3] > vy + vh + 2:
                                asset_issues.append(f"asset '{aid}' extends outside canvas viewBox")
                            for prev_aid, prev_b in asset_boxes:
                                if boxes_overlap(ab, prev_b, pad=-0.5):
                                    asset_issues.append(f"overlapping asset instances '{prev_aid}' and '{aid}'")
                            asset_boxes.append((aid, ab))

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

        sk = el.get("data-series-key") or primary_stage_key(stage_label)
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
                "fill": f,
                "stroke": s,
            }
        )

    for conn in classified["connectors"]:
        cs = normalize_hex_color(get_effective_prop(conn, "stroke"))
        cw = get_effective_prop(conn, "stroke-width")
        if cs:
            connector_strokes.add(cs)
        if cw:
            connector_widths.add(cw.strip())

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
        "connector_strokes": sorted(connector_strokes),
        "connector_widths": sorted(connector_widths),
        "duplicate_ids": duplicate_ids,
        "broken_uses": broken_refs,
        "asset_counts": asset_counts,
        "asset_issues": asset_issues,
        "icon_text_overlaps": icon_text_overlaps,
        "stage_visuals": stage_visuals,
        "node_records": node_records,
    }


def check_png(png_path: Path, expected_orientation: Optional[str] = None, viewbox: Optional[List[float]] = None) -> Dict[str, Any]:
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
        # Still check explicit local file paths referenced in result_data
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
    parser = argparse.ArgumentParser(description="Verify unified scientific figure series quality and output contract.")
    parser.add_argument("--input-svgs", nargs="*", default=[], help="Original input series SVGs")
    parser.add_argument("--output-svgs", nargs="+", required=True, help="Unified output series SVGs")
    parser.add_argument("--style-config", required=True, help="Exported reusable style_config.json")
    parser.add_argument("--asset-map", default=None, help="Exported reusable asset_map.json")
    parser.add_argument("--terms", default=None, help="Optional input terms.csv")
    parser.add_argument("--png-dir", default=None, help="Optional directory containing PNG previews")
    parser.add_argument("--png-files", nargs="*", default=[], help="Optional explicit list of PNG files matching --output-svgs")
    parser.add_argument("--require-png", action="store_true", help="Fail if PNG previews are missing or invalid")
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
    if args.asset_map and Path(args.asset_map).is_file():
        asset_map = json.loads(Path(args.asset_map).read_text(encoding="utf-8-sig"))

    terms_rules = load_terms_rules(Path(args.terms)) if args.terms else style_cfg.get("terms", load_terms_rules(None))

    input_by_stem: Dict[str, Dict[str, Any]] = {}
    for isp in [Path(p) for p in args.input_svgs]:
        if isp.is_file():
            input_by_stem[isp.stem] = analyze_svg_for_qa(isp)

    out_analyses: List[Dict[str, Any]] = []
    for osp in [Path(p) for p in args.output_svgs]:
        if not osp.is_file():
            errors.append(f"Output SVG missing: {osp}")
            continue
        try:
            qa = analyze_svg_for_qa(osp)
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
            if sv.get("asset_id"):
                cross_stage_assets.setdefault(sk, set()).add(sv["asset_id"])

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

        out_blob = "\n".join(qa["texts"])
        for src, dst in replacements:
            if src != dst and src not in dst:
                lwb = r"\b" if re.match(r"^[A-Za-z0-9]", src) else ""
                rwb = r"\b" if re.search(r"[A-Za-z0-9]$", src) else ""
                if re.search(f"{lwb}{re.escape(src)}{rwb}", out_blob):
                    warnings.append(f"{qa['file']}: source alias '{src}' still present (canonical: '{dst}')")

    # 3. Exact asset mapping & count verification (distinguishing per_node vs per_figure quotas)
    stage_mappings = asset_map.get("stage_mappings", [])
    if stage_mappings:
        total_placed = sum(sum(qa["asset_counts"].values()) for qa in out_analyses)
        if total_placed == 0:
            errors.append("asset_map.json defines stage_mappings, but zero asset instances were placed in output SVGs")

        for qa in out_analyses:
            expected_by_asset: Dict[str, int] = {}
            rule_hits: Dict[int, int] = {}
            for nr in qa["node_records"]:
                hit = match_stage_mapping(nr, stage_mappings, qa["file"])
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

            for aid, exp_c in expected_by_asset.items():
                act_c = qa["asset_counts"].get(aid, 0)
                if act_c != exp_c:
                    errors.append(f"{qa['file']}: asset '{aid}' placed {act_c} time(s), expected exactly {exp_c}")

            # Verify recorded figure_instances matches actual rendered SVG
            recorded = asset_map.get("figure_instances", {}).get(qa["file"])
            if isinstance(recorded, dict) and recorded != qa["asset_counts"]:
                errors.append(f"{qa['file']}: asset_map.figure_instances {recorded} != actual SVG counts {qa['asset_counts']}")

    # 4. PNG preview verification
    png_checks: Dict[str, Any] = {}
    if args.png_files or args.png_dir:
        for idx_f, qa in enumerate(out_analyses):
            if idx_f < len(args.png_files):
                png_path = Path(args.png_files[idx_f])
            else:
                png_path = Path(args.png_dir) / f"{Path(qa['file']).stem}.png"
            pchk = check_png(png_path, expected_orientation=qa["orientation"], viewbox=qa["viewBox"])
            png_checks[png_path.name] = pchk
            if args.require_png and not pchk["valid"]:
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

    # Strip internal node_records from compact summary figures output while keeping all standard fields
    clean_figures = [{k: v for k, v in qa.items() if k != "node_records"} for qa in out_analyses]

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
