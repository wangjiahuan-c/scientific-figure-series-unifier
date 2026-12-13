#!/usr/bin/env python3
"""Automated QA and contract verifier for unified scientific figure series.

Checks all four evaluation dimensions:
  1. Specified objects, assets, and exact instance counts
  2. Cross-figure visual consistency (font family, palette, stroke, rx, stage styles)
  3. Scientific content preservation (orientation, node counts, text integrity, terms.csv)
  4. Deliverable completeness (valid SVG/PNG, reusable configs, output_contract in result.json)

Pure Python standard library implementation.
"""

from __future__ import annotations

import argparse
import json
import re
import struct
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from unify_series import (
    element_text,
    get_effective_prop,
    get_shape_bbox,
    is_background_rect,
    load_terms_rules,
    local_tag,
    norm_key,
    normalize_hex_color,
    parse_number,
    parse_viewbox,
    replace_term_in_text,
)

PNG_SIG = b"\x89PNG\r\n\x1a\n"


def svg_orientation(vw: float, vh: float) -> str:
    if abs(vw - vh) <= 0.05 * max(vw, vh, 1.0):
        return "square"
    return "landscape" if vw > vh else "portrait"


def analyze_svg_for_qa(svg_path: Path) -> Dict[str, Any]:
    tree = ET.parse(svg_path)
    root = tree.getroot()
    vx, vy, vw, vh = parse_viewbox(root)
    parent_map = {ch: p for p in root.iter() for ch in p}

    defs_ids: Set[str] = set()
    in_defs_set: Set[ET.Element] = set()

    def mark_defs(el: ET.Element, in_d: bool = False) -> None:
        tag = local_tag(el.tag)
        now_d = in_d or tag in ("defs", "marker", "clipPath", "mask", "pattern")
        if now_d:
            in_defs_set.add(el)
            if el.get("id"):
                defs_ids.add(el.get("id", ""))
        for ch in el:
            mark_defs(ch, now_d)

    mark_defs(root, False)

    def in_asset_layer(el: ET.Element) -> bool:
        cur: Optional[ET.Element] = el
        while cur is not None:
            cls_l = (cur.get("class") or "").lower()
            role_l = (cur.get("data-role") or "").lower()
            layer_l = (cur.get("data-layer") or "").lower()
            if "icon" in cls_l or "asset" in cls_l or role_l in ("icon", "asset") or layer_l == "unified-assets":
                return True
            cur = parent_map.get(cur)
        return False

    fonts: Set[str] = set()
    node_fills: Set[str] = set()
    node_strokes: Set[str] = set()
    node_stroke_widths: Set[str] = set()
    node_rx: Set[str] = set()
    connector_strokes: Set[str] = set()
    connector_widths: Set[str] = set()
    texts: List[str] = []
    node_count = 0
    broken_uses: List[str] = []
    asset_counts: Dict[str, int] = {}
    stage_visuals: Dict[str, Dict[str, Optional[str]]] = {}

    # Collect nodes & texts to map stage -> fill
    nodes_meta: List[Dict[str, Any]] = []
    text_elems: List[Tuple[ET.Element, str]] = []

    for el in root.iter():
        if el in in_defs_set or el is root:
            continue
        tag = local_tag(el.tag)
        if tag == "use":
            href = (el.get("href") or el.get("{http://www.w3.org/1999/xlink}href") or "").strip()
            if href.startswith("#") and href[1:] not in defs_ids:
                broken_uses.append(href)
        if el.get("class") == "unified-asset-instance" or el.get("data-asset-id"):
            if tag == "g" and el.get("data-asset-id") and not el.get("id", "").startswith("asset-"):
                aid = el.get("data-asset-id", "")
                asset_counts[aid] = asset_counts.get(aid, 0) + 1
                st = norm_key(el.get("data-stage") or "")
                if st:
                    stage_visuals.setdefault(st, {})["asset_id"] = aid

        if in_asset_layer(el):
            continue

        if tag == "rect" and is_background_rect(el, vw, vh):
            continue
        if tag in ("rect", "circle", "ellipse", "polygon"):
            bbox = get_shape_bbox(el)
            if bbox is None:
                continue
            cls_id = ((el.get("class") or "") + " " + (el.get("id") or "")).lower()
            if (tag == "polygon" and max(bbox[2], bbox[3]) <= 24.0) or any(
                tok in cls_id for tok in ("arrowhead", "arrow-head", "arrow_head", "marker-head")
            ):
                continue
            node_count += 1
            f = normalize_hex_color(get_effective_prop(el, "fill"))
            s = normalize_hex_color(get_effective_prop(el, "stroke"))
            sw = get_effective_prop(el, "stroke-width")
            if f:
                node_fills.add(f)
            if s:
                node_strokes.add(s)
            if sw:
                node_stroke_widths.add(sw.strip())
            if tag == "rect" and el.get("rx") is not None:
                node_rx.add(el.get("rx", "").strip())
            nodes_meta.append({"elem": el, "parent": parent_map.get(el), "bbox": bbox, "fill": f, "stroke": s})
        elif tag in ("line", "polyline", "path"):
            fill_v = (get_effective_prop(el, "fill") or "").lower()
            if tag in ("line", "polyline") or fill_v in ("", "none", "transparent") or el.get("marker-end"):
                cs = normalize_hex_color(get_effective_prop(el, "stroke"))
                cw = get_effective_prop(el, "stroke-width")
                if cs:
                    connector_strokes.add(cs)
                if cw:
                    connector_widths.add(cw.strip())
        elif tag == "text":
            txt = element_text(el)
            if txt:
                texts.append(txt)
                text_elems.append((el, txt))
            ff = get_effective_prop(el, "font-family")
            if ff:
                fonts.add(ff.strip())

    # Associate primary text label per node for cross-figure stage consistency check
    for nm in nodes_meta:
        bx, by, bw, bh = nm["bbox"]
        matched_lbl = None
        for tel, txt in text_elems:
            if nm["parent"] is not None and local_tag(nm["parent"].tag) == "g" and parent_map.get(tel) is nm["parent"]:
                matched_lbl = txt
                break
            tx = parse_number(tel.get("x")) or 0.0
            ty = parse_number(tel.get("y")) or 0.0
            if (bx - 6) <= tx <= (bx + bw + 6) and (by - 6) <= ty <= (by + bh + 12):
                matched_lbl = txt
                break
        if matched_lbl:
            sk = norm_key(matched_lbl)
            entry = stage_visuals.setdefault(sk, {})
            entry["fill"] = nm["fill"]
            entry["stroke"] = nm["stroke"]

    return {
        "file": svg_path.name,
        "viewBox": [vx, vy, vw, vh],
        "orientation": svg_orientation(vw, vh),
        "node_count": node_count,
        "text_count": len(texts),
        "texts": texts,
        "fonts": sorted(fonts),
        "node_fills": sorted(node_fills),
        "node_strokes": sorted(node_strokes),
        "node_stroke_widths": sorted(node_stroke_widths),
        "node_rx": sorted(node_rx),
        "connector_strokes": sorted(connector_strokes),
        "connector_widths": sorted(connector_widths),
        "broken_uses": broken_uses,
        "asset_counts": asset_counts,
        "stage_visuals": stage_visuals,
    }


def check_png(png_path: Path, expected_orientation: Optional[str] = None) -> Dict[str, Any]:
    if not png_path.is_file():
        return {"exists": False, "valid": False, "error": "PNG file missing"}
    data = png_path.read_bytes()
    if len(data) < 24 or data[:8] != PNG_SIG:
        return {"exists": True, "valid": False, "error": "Invalid PNG header"}
    w, h = struct.unpack(">II", data[16:24])
    orient = svg_orientation(float(w), float(h))
    orient_ok = True if not expected_orientation else (orient == expected_orientation)
    return {
        "exists": True,
        "valid": w > 0 and h > 0 and orient_ok,
        "width": w,
        "height": h,
        "bytes": len(data),
        "orientation": orient,
        "orientation_matches_svg": orient_ok,
    }


def validate_output_contract(result_data: Dict[str, Any], contract: Any, output_dir: Path) -> List[str]:
    errors: List[str] = []
    if not isinstance(result_data, dict):
        return ["result.json root must be a JSON object"]
    if not result_data.get("case_id"):
        errors.append("result.json is missing required field 'case_id'")

    if isinstance(contract, dict):
        req_fields = contract.get("required_fields") or contract.get("required") or []
        if isinstance(req_fields, list):
            for field in req_fields:
                if isinstance(field, str) and field not in result_data:
                    errors.append(f"result.json missing required output_contract field: '{field}'")
        req_files = contract.get("required_files") or contract.get("files") or []
        if isinstance(req_files, list):
            for rf in req_files:
                if isinstance(rf, str):
                    p = Path(rf) if Path(rf).is_absolute() else (output_dir / rf)
                    if not p.is_file():
                        errors.append(f"Required output file missing: {p}")
        props = contract.get("properties")
        if isinstance(props, dict) and not req_fields:
            for k in props:
                if k not in result_data:
                    errors.append(f"result.json missing contract property: '{k}'")

    # Verify any explicit local file paths inside result_data exist
    def check_paths(obj: Any, key_hint: str = "") -> None:
        if isinstance(obj, str):
            low = obj.lower()
            if any(low.endswith(ext) for ext in (".svg", ".png", ".json", ".yaml", ".yml", ".csv")) and (
                "/" in obj or "\\" in obj or key_hint in ("path", "file", "svg", "png", "style_config", "asset_mapping")
            ):
                p = Path(obj) if Path(obj).is_absolute() else (output_dir / obj)
                if not p.is_file():
                    errors.append(f"Referenced file in result.json does not exist: {obj}")
        elif isinstance(obj, list):
            for it in obj:
                check_paths(it, key_hint)
        elif isinstance(obj, dict):
            for k, v in obj.items():
                if k not in ("source_file", "source_path", "input", "source_input"):
                    check_paths(v, k)

    check_paths(result_data)
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify unified scientific figure series quality and output contract.")
    parser.add_argument("--input-svgs", nargs="*", default=[], help="Original input series SVGs")
    parser.add_argument("--output-svgs", nargs="+", required=True, help="Unified output series SVGs")
    parser.add_argument("--style-config", required=True, help="Exported reusable style_config.json")
    parser.add_argument("--asset-map", default=None, help="Exported reusable asset_map.json")
    parser.add_argument("--terms", default=None, help="Optional input terms.csv")
    parser.add_argument("--png-dir", default=None, help="Optional directory containing PNG previews")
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
        style_cfg = json.loads(style_path.read_text(encoding="utf-8"))

    asset_map: Dict[str, Any] = {}
    if args.asset_map and Path(args.asset_map).is_file():
        asset_map = json.loads(Path(args.asset_map).read_text(encoding="utf-8"))

    terms_rules = load_terms_rules(Path(args.terms) if args.terms else None)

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

    # 1. Cross-figure style unification checks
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

        if qa["broken_uses"]:
            errors.append(f"{qa['file']}: broken <use> references: {qa['broken_uses']}")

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
        # Match input by exact stem or longest prefix
        inp = input_by_stem.get(stem)
        if inp is None:
            for istem, iqa in input_by_stem.items():
                if stem.startswith(istem) or stem.endswith(istem):
                    inp = iqa
                    break
        if inp is not None:
            if qa["orientation"] != inp["orientation"]:
                errors.append(
                    f"{qa['file']}: layout orientation changed ({inp['orientation']} -> {qa['orientation']})"
                )
            if qa["node_count"] != inp["node_count"]:
                errors.append(
                    f"{qa['file']}: node count changed ({inp['node_count']} -> {qa['node_count']})"
                )
            if qa["text_count"] != inp["text_count"]:
                errors.append(
                    f"{qa['file']}: text label count changed ({inp['text_count']} -> {qa['text_count']})"
                )

            # Verify every text label change is authorized by terms.csv
            expected_texts = []
            for t in inp["texts"]:
                nt = t
                for src, dst in replacements:
                    nt = replace_term_in_text(nt, src, dst)
                expected_texts.append(nt)

            if sorted(qa["texts"]) != sorted(expected_texts):
                missing_t = [t for t in expected_texts if t not in qa["texts"]]
                extra_t = [t for t in qa["texts"] if t not in expected_texts]
                errors.append(
                    f"{qa['file']}: unauthorized scientific text drift (missing={missing_t}, unexpected={extra_t})"
                )

            # Verify protected terms present in input remain verbatim in output
            inp_blob = "\n".join(inp["texts"])
            out_blob = "\n".join(qa["texts"])
            for pterm in protected_terms:
                if pterm in inp_blob and pterm not in out_blob:
                    errors.append(f"{qa['file']}: protected term '{pterm}' lost during unification")

        # Verify no deprecated aliases remain if terms.csv specified replacements
        out_blob = "\n".join(qa["texts"])
        for src, dst in replacements:
            if src != dst and src not in dst:
                left_wb = r"\b" if re.match(r"^[A-Za-z0-9]", src) else ""
                right_wb = r"\b" if re.search(r"[A-Za-z0-9]$", src) else ""
                if re.search(f"{left_wb}{re.escape(src)}{right_wb}", out_blob):
                    warnings.append(f"{qa['file']}: source alias '{src}' still present (canonical: '{dst}')")

    # 3. Asset mapping & count verification
    stage_mappings = asset_map.get("stage_mappings", [])
    if stage_mappings:
        total_placed = sum(sum(qa["asset_counts"].values()) for qa in out_analyses)
        if total_placed == 0:
            errors.append("asset_map.json defines stage_mappings, but zero asset instances were placed in output SVGs")
        for m in stage_mappings:
            aid = m["asset_id"]
            expected_per_node = int(m.get("count", 1))
            figs = [f.lower() for f in m.get("figures", [])]
            for qa in out_analyses:
                if figs and qa["file"].lower() not in figs and Path(qa["file"]).stem.lower() not in figs:
                    continue
                # If this figure contains the stage label, verify asset count >= expected_per_node
                stage_keys = {norm_key(k) for k in m.get("match_keys", [m["stage"]])}
                matched_stages = [
                    sk for sk in qa["stage_visuals"]
                    if sk in stage_keys or any(len(k) >= 3 and (k in sk or sk in k) for k in stage_keys)
                ]
                if matched_stages:
                    actual_c = qa["asset_counts"].get(aid, 0)
                    min_expected = expected_per_node * len(matched_stages)
                    if actual_c < min_expected:
                        errors.append(
                            f"{qa['file']}: asset '{aid}' for stage '{m['stage']}' placed {actual_c} time(s), expected at least {min_expected}"
                        )

    # 4. PNG preview verification
    png_checks: Dict[str, Any] = {}
    if args.png_dir:
        pdir = Path(args.png_dir)
        for qa in out_analyses:
            png_path = pdir / f"{Path(qa['file']).stem}.png"
            pchk = check_png(png_path, expected_orientation=qa["orientation"])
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
                rdata = json.loads(rpath.read_text(encoding="utf-8"))
                contract = None
                if args.case_json and Path(args.case_json).is_file():
                    cdata = json.loads(Path(args.case_json).read_text(encoding="utf-8"))
                    contract = cdata.get("output_contract")
                contract_errors.extend(validate_output_contract(rdata, contract, Path(args.output_dir)))
            except Exception as exc:
                contract_errors.append(f"Invalid result.json: {exc}")
    errors.extend(contract_errors)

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
        "figures": out_analyses,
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
