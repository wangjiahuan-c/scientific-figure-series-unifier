#!/usr/bin/env python3
"""Targeted SVG repair utility for C5 unified scientific figure series.

Consumes `repair_actions` produced by `verify_series.py` and applies ONLY narrow,
authorized surgical fixes:
  - `fix_asset_reference`: restores wrong `<use href / xlink:href>` to `#asset-<expected_asset_id>`
  - `restore_missing_connector`: copies the missing connector element from the original input SVG
    with unified stroke/width styling (never invents lines for ambiguous connectors)
  - `reverse_connector_direction`: flips a reversed connector's direction back to the input orientation

Strictly enforces a zero-content-drift guard: aborts (refuses to overwrite) if node count,
orientation, or scientific text labels change. Re-renders final PNG previews afterward.
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional

from svg_utils import (
    SVG_NS,
    XLINK_NS,
    build_parent_map,
    classify_svg_elements,
    get_effective_prop,
    local_tag,
    parse_path_geometry,
    parse_viewbox,
    primary_stage_key,
    resolve_css_styles,
    set_visual_prop,
)
from verify_series import analyze_svg_for_qa

ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)
XLINK_HREF = f"{{{XLINK_NS}}}href"


def _reverse_connector_element(conn: ET.Element) -> bool:
    """Reverse connector direction via marker swap or endpoint reversal."""
    tag = local_tag(conn.tag).lower()
    me = get_effective_prop(conn, "marker-end")
    ms = get_effective_prop(conn, "marker-start")
    if tag == "line":
        x1, y1, x2, y2 = conn.get("x1"), conn.get("y1"), conn.get("x2"), conn.get("y2")
        if None not in (x1, y1, x2, y2):
            conn.set("x1", str(x2))
            conn.set("y1", str(y2))
            conn.set("x2", str(x1))
            conn.set("y2", str(y1))
            return True
    elif tag == "path":
        d = conn.get("d") or ""
        geom = parse_path_geometry(d)
        subs = geom.get("subpaths") or []
        if len(subs) == 1 and len(subs[0][0]) >= 2:
            pts = list(reversed(subs[0][0]))
            cmds = [f"M {pts[0][0]:g} {pts[0][1]:g}"] + [f"L {p[0]:g} {p[1]:g}" for p in pts[1:]]
            conn.set("d", " ".join(cmds))
            return True
    # Fallback: swap marker-start <-> marker-end
    if me and not ms:
        conn.attrib.pop("marker-end", None)
        conn.set("marker-start", me)
        return True
    if ms and not me:
        conn.attrib.pop("marker-start", None)
        conn.set("marker-end", ms)
        return True
    return False


def apply_targeted_repairs(
    report: Dict[str, Any],
    input_svgs: Dict[str, Path],
    output_svgs: Dict[str, Path],
    style_cfg: Dict[str, Any],
) -> Dict[str, Any]:
    actions = report.get("repair_actions") or []
    by_fig: Dict[str, List[Dict[str, Any]]] = {}
    for act in actions:
        fig = act.get("figure")
        if fig:
            by_fig.setdefault(fig, []).append(act)

    applied: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []

    conn_stroke = style_cfg.get("connectors", {}).get("stroke") or style_cfg.get("palette", {}).get("connector") or style_cfg.get("palette", {}).get("stroke") or "#2F4F4F"
    conn_width = str(style_cfg.get("connectors", {}).get("stroke_width") or style_cfg.get("geometry", {}).get("stroke_width") or "1.8")

    for fig_name, fig_actions in by_fig.items():
        out_path = output_svgs.get(fig_name)
        if out_path is None or not out_path.is_file():
            skipped.append({"figure": fig_name, "reason": "output_svg_not_found"})
            continue

        before_qa = analyze_svg_for_qa(out_path)
        tree = ET.parse(out_path)
        root = tree.getroot()
        ids_map = {el.get("id", ""): el for el in root.iter() if el.get("id")}

        changed = False
        for act in fig_actions:
            atype = act.get("action")
            if atype == "fix_asset_reference":
                exp_aid = act.get("expected_asset_id")
                exp_href = act.get("expected_href") or f"#asset-{exp_aid}"
                inst_idx = act.get("instance_index")
                target_sk = act.get("stage_key")
                if exp_href.lstrip("#") not in ids_map:
                    skipped.append({**act, "reason": f"expected symbol {exp_href} not found in <defs>"})
                    continue
                fixed_one = False
                for g in root.iter():
                    if local_tag(g.tag) == "g" and g.get("class") == "unified-asset-instance":
                        g_sk = primary_stage_key(g.get("data-stage") or "")
                        if target_sk and g_sk and g_sk != target_sk:
                            continue
                        if inst_idx is not None and g.get("data-instance-index") != str(inst_idx):
                            continue
                        for ch in g:
                            if local_tag(ch.tag) == "use":
                                ch.set("href", exp_href)
                                ch.set(XLINK_HREF, exp_href)
                                g.set("data-asset-id", str(exp_aid))
                                fixed_one = True
                                changed = True
                        if fixed_one:
                            break
                if fixed_one:
                    applied.append(act)
                else:
                    skipped.append({**act, "reason": "matching_<use>_instance_not_located"})

            elif atype == "restore_missing_connector":
                inp_path = input_svgs.get(fig_name) or input_svgs.get(Path(fig_name).stem)
                if inp_path is None or not inp_path.is_file():
                    skipped.append({**act, "reason": "input_svg_unavailable_for_connector_restore"})
                    continue
                in_tree = ET.parse(inp_path)
                in_root = in_tree.getroot()
                in_work = copy.deepcopy(in_root)
                resolve_css_styles(in_work)
                _, _, ivw, ivh = parse_viewbox(in_work)
                in_classified = classify_svg_elements(in_work, ivw, ivh, build_parent_map(in_work))
                c_idx = act.get("input_connector_index")
                if c_idx is None or not (0 <= int(c_idx) < len(in_classified["connectors"])):
                    skipped.append({**act, "reason": "invalid_input_connector_index"})
                    continue
                restored = copy.deepcopy(in_classified["connectors"][int(c_idx)])
                set_visual_prop(restored, "stroke", conn_stroke)
                set_visual_prop(restored, "stroke-width", conn_width)
                restored.set("data-series-role", "connector")
                # Insert right before unified-assets-layer if present so connectors stay beneath icons
                insert_pos = len(list(root))
                for idx_ch, ch in enumerate(list(root)):
                    if ch.get("id") == "unified-assets-layer":
                        insert_pos = idx_ch
                        break
                root.insert(insert_pos, restored)
                changed = True
                applied.append(act)

            elif atype == "reverse_connector_direction":
                work_check = copy.deepcopy(root)
                resolve_css_styles(work_check)
                _, _, vw, vh = parse_viewbox(work_check)
                # Locate the live connector element at connector_index in root
                live_classified = classify_svg_elements(root, vw, vh, build_parent_map(root))
                c_idx = act.get("connector_index")
                if c_idx is not None and 0 <= int(c_idx) < len(live_classified["connectors"]):
                    if _reverse_connector_element(live_classified["connectors"][int(c_idx)]):
                        changed = True
                        applied.append(act)
                    else:
                        skipped.append({**act, "reason": "could_not_reverse_connector_geometry"})
                else:
                    skipped.append({**act, "reason": "connector_index_out_of_range"})

        if changed:
            tmp_out = out_path.with_suffix(".repaired.tmp.svg")
            tree.write(tmp_out, encoding="utf-8", xml_declaration=True)
            after_qa = analyze_svg_for_qa(tmp_out)
            # Hard veto: repair MUST NOT alter node_count, orientation, or scientific texts!
            if (
                after_qa["node_count"] != before_qa["node_count"]
                or after_qa["orientation"] != before_qa["orientation"]
                or sorted(after_qa["texts"]) != sorted(before_qa["texts"])
            ):
                tmp_out.unlink(missing_ok=True)
                raise RuntimeError(
                    f"Repair aborted for {fig_name}: unauthorized change in node_count/orientation/texts!"
                )
            tmp_out.replace(out_path)

    return {"applied_count": len(applied), "skipped_count": len(skipped), "applied": applied, "skipped": skipped}


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply targeted SVG repairs from verify_series.py report and re-render previews.")
    parser.add_argument("--verify-report", type=Path, required=True, help="JSON report produced by verify_series.py")
    parser.add_argument("--input-svgs", nargs="*", default=[], help="Original input series SVGs")
    parser.add_argument("--output-svgs", nargs="+", required=True, help="Output series SVGs to repair in place")
    parser.add_argument("--style-config", type=Path, required=True, help="Reusable style_config.json")
    parser.add_argument("--png-dir", type=Path, default=None, help="Directory to re-render fresh PNG previews from repaired SVGs")
    parser.add_argument("--contact-sheet", type=Path, default=None, help="Optional contact sheet PNG path to refresh")
    args = parser.parse_args()

    report = json.loads(args.verify_report.read_text(encoding="utf-8-sig"))
    style_cfg = json.loads(args.style_config.read_text(encoding="utf-8-sig"))
    in_map = {}
    for p_str in args.input_svgs:
        p = Path(p_str)
        in_map[p.name] = p
        in_map[p.stem] = p
    out_map = {Path(p_str).name: Path(p_str) for p_str in args.output_svgs}

    res = apply_targeted_repairs(report, in_map, out_map, style_cfg)

    # Re-render PNGs from final repaired SVGs
    if args.png_dir:
        render_script = Path(__file__).resolve().parent / "render_previews.py"
        cmd = [
            sys.executable, str(render_script),
            "--svgs", *[str(p) for p in out_map.values()],
            "--out-dir", str(args.png_dir),
            "--style-config", str(args.style_config),
        ]
        if args.contact_sheet:
            cmd.extend(["--contact-sheet", str(args.contact_sheet)])
        proc = subprocess.run(cmd, capture_output=True, text=True)
        res["rerender_rc"] = proc.returncode

    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
