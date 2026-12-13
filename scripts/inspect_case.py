#!/usr/bin/env python3
"""Phase 1 inspection tool for scientific figure series unification tasks.

Inspects /input/case.json, task.md, environment/resources.yaml, SVG series
figures, reusable SVG/raster assets, style.json, assets_map.json, terms.csv,
prior reusable configs (for multi-turn or incremental runs), and available
rendering/image-generation backends.

Uses only the Python standard library so it works reliably in minimal containers.
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import os
import re
import shutil
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

SVG_NS = "http://www.w3.org/2000/svg"
STYLE_PROP_RE = re.compile(r"([a-zA-Z-]+)\s*:\s*([^;]+)")
NUM_RE = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
HEX_OR_COLOR_RE = re.compile(r"^(#[0-9a-fA-F]{3,8}|rgb\([^)]+\)|rgba\([^)]+\)|hsl\([^)]+\)|[a-zA-Z]+)$")
SVG_EXTS = {".svg"}
RASTER_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}


def local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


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


def parse_inline_style(style_str: Optional[str]) -> Dict[str, str]:
    if not style_str:
        return {}
    out: Dict[str, str] = {}
    for k, v in STYLE_PROP_RE.findall(style_str):
        out[k.strip().lower()] = v.strip()
    return out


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
    parts = [t.strip() for t in elem.itertext() if t and t.strip()]
    return " ".join(parts)


def is_background_rect(elem: ET.Element, vb_w: float, vb_h: float) -> bool:
    if local_tag(elem.tag) != "rect":
        return False
    cls = (elem.get("class") or "").lower()
    eid = (elem.get("id") or "").lower()
    if any(tok in cls or tok in eid for tok in ("background", "canvas-bg", "bg-rect", "backdrop")):
        return True
    w = parse_number(elem.get("width"))
    h = parse_number(elem.get("height"))
    if elem.get("width", "").strip() == "100%" and elem.get("height", "").strip() == "100%":
        return True
    if w is not None and h is not None and vb_w > 0 and vb_h > 0:
        if w >= 0.85 * vb_w and h >= 0.85 * vb_h:
            return True
    return False


def estimate_elem_center(elem: ET.Element) -> Optional[Tuple[float, float]]:
    tag = local_tag(elem.tag)
    if tag == "rect":
        x = parse_number(elem.get("x")) or 0.0
        y = parse_number(elem.get("y")) or 0.0
        w = parse_number(elem.get("width")) or 0.0
        h = parse_number(elem.get("height")) or 0.0
        return (x + w / 2.0, y + h / 2.0)
    if tag in ("circle", "ellipse"):
        cx = parse_number(elem.get("cx"))
        cy = parse_number(elem.get("cy"))
        if cx is not None and cy is not None:
            return (cx, cy)
    if tag == "polygon":
        pts = [float(v) for v in NUM_RE.findall(elem.get("points") or "")]
        if len(pts) >= 4:
            xs = pts[0::2]
            ys = pts[1::2]
            return (sum(xs) / len(xs), sum(ys) / len(ys))
    return None


def inspect_svg(path: Path) -> Dict[str, Any]:
    info: Dict[str, Any] = {
        "path": str(path),
        "name": path.name,
        "valid_xml": False,
    }
    try:
        tree = ET.parse(path)
        root = tree.getroot()
    except Exception as exc:
        info["error"] = str(exc)
        return info

    vx, vy, vw, vh = parse_viewbox(root)
    if abs(vw - vh) <= 0.05 * max(vw, vh, 1.0):
        orientation = "square"
    elif vw > vh:
        orientation = "landscape"
    else:
        orientation = "portrait"

    tag_counts: Dict[str, int] = {}
    fills: Set[str] = set()
    strokes: Set[str] = set()
    fonts: Set[str] = set()
    font_sizes: Set[str] = set()
    stroke_widths: Set[str] = set()
    text_labels: List[Dict[str, Any]] = []
    defs_ids: List[str] = []
    use_hrefs: List[str] = []
    node_centers: List[Tuple[float, float]] = []
    non_bg_shapes = 0
    bg_rects = 0

    def walk(elem: ET.Element, in_defs: bool = False) -> None:
        nonlocal non_bg_shapes, bg_rects
        tag = local_tag(elem.tag)
        tag_counts[tag] = tag_counts.get(tag, 0) + 1
        now_defs = in_defs or tag in ("defs", "marker", "clipPath", "mask", "pattern")
        if now_defs and elem.get("id"):
            defs_ids.append(elem.get("id", ""))

        st = parse_inline_style(elem.get("style"))
        for attr_name, target_set in (
            ("fill", fills),
            ("stroke", strokes),
            ("font-family", fonts),
            ("font-size", font_sizes),
            ("stroke-width", stroke_widths),
        ):
            val = st.get(attr_name) or elem.get(attr_name)
            if val is not None and val.strip():
                target_set.add(val.strip())

        if tag == "use":
            href = elem.get("href") or elem.get("{http://www.w3.org/1999/xlink}href")
            if href:
                use_hrefs.append(href)

        if not now_defs:
            if tag == "rect" and is_background_rect(elem, vw, vh):
                bg_rects += 1
            elif tag in ("rect", "circle", "ellipse", "polygon"):
                non_bg_shapes += 1
                c = estimate_elem_center(elem)
                if c:
                    node_centers.append(c)
            elif tag == "text":
                txt = element_text(elem)
                if txt:
                    text_labels.append(
                        {
                            "text": txt,
                            "id": elem.get("id"),
                            "x": parse_number(elem.get("x")),
                            "y": parse_number(elem.get("y")),
                            "font_family": st.get("font-family") or elem.get("font-family"),
                            "font_size": st.get("font-size") or elem.get("font-size"),
                        }
                    )

        for child in elem:
            walk(child, now_defs)

    walk(root, False)

    flow_direction = orientation
    if len(node_centers) >= 2:
        xs = [c[0] for c in node_centers]
        ys = [c[1] for c in node_centers]
        x_span = max(xs) - min(xs)
        y_span = max(ys) - min(ys)
        if x_span > y_span * 1.15:
            flow_direction = "horizontal"
        elif y_span > x_span * 1.15:
            flow_direction = "vertical"
        else:
            flow_direction = "grid_or_balanced"

    info.update(
        {
            "valid_xml": True,
            "viewBox": [vx, vy, vw, vh],
            "width": root.get("width"),
            "height": root.get("height"),
            "orientation": orientation,
            "flow_direction": flow_direction,
            "background_rects": bg_rects,
            "non_background_shape_nodes": non_bg_shapes,
            "tag_counts": tag_counts,
            "text_count": len(text_labels),
            "text_labels": text_labels,
            "fills": sorted(fills),
            "strokes": sorted(strokes),
            "fonts": sorted(fonts),
            "font_sizes": sorted(font_sizes),
            "stroke_widths": sorted(stroke_widths),
            "defs_ids": defs_ids,
            "use_hrefs": use_hrefs,
        }
    )
    return info


def extract_asset_filenames_from_map(data: Any) -> Set[str]:
    names: Set[str] = set()

    def scan(obj: Any) -> None:
        if isinstance(obj, str):
            low = obj.lower().strip()
            if any(low.endswith(ext) for ext in SVG_EXTS | RASTER_EXTS):
                names.add(Path(obj).name.lower())
        elif isinstance(obj, dict):
            for k, v in obj.items():
                if isinstance(k, str) and any(k.lower().endswith(ext) for ext in SVG_EXTS | RASTER_EXTS):
                    names.add(Path(k).name.lower())
                if k not in ("figure","figures","series","applies_to"):
                    scan(v)
        elif isinstance(obj, list):
            for item in obj:
                scan(item)

    scan(data)
    return names


def classify_svgs(
    svg_infos: List[Dict[str, Any]],
    asset_filenames: Set[str],
    case_data: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    explicit_series: Set[str] = set()
    explicit_assets: Set[str] = set(asset_filenames)

    for key in ("figures", "series", "series_figures", "input_figures", "diagrams", "panels"):
        val = case_data.get(key)
        if isinstance(val, list):
            for item in val:
                if isinstance(item, str) and item.lower().endswith(".svg"):
                    explicit_series.add(Path(item).name.lower())
                elif isinstance(item, dict):
                    for fkey in ("file", "path", "svg", "input", "source"):
                        fv = item.get(fkey)
                        if isinstance(fv, str) and fv.lower().endswith(".svg"):
                            explicit_series.add(Path(fv).name.lower())

    for key in ("assets", "icons", "reusable_assets", "asset_files"):
        val = case_data.get(key)
        if isinstance(val, (list, dict)):
            explicit_assets |= extract_asset_filenames_from_map(val)

    series_svgs: List[Dict[str, Any]] = []
    asset_svgs: List[Dict[str, Any]] = []

    for info in svg_infos:
        fname = info["name"].lower()
        rel_low = info["path"].replace("\\", "/").lower()
        if fname in explicit_assets:
            asset_svgs.append(info)
            continue
        if fname in explicit_series:
            series_svgs.append(info)
            continue

        vb = info.get("viewBox", [0, 0, 800, 400])
        max_dim = max(vb[2], vb[3]) if len(vb) == 4 else 800
        text_count = info.get("text_count", 0)
        looks_like_asset_path = any(seg in rel_low for seg in ("/assets/", "/icons/", "/symbols/"))
        looks_like_series_name = bool(re.match(r"^(series|fig|figure|panel|chart|diagram|flow|workflow|pipeline)", fname))

        if looks_like_asset_path:
            asset_svgs.append(info)
        elif looks_like_series_name:
            series_svgs.append(info)
        elif max_dim <= 160 and text_count == 0:
            asset_svgs.append(info)
        else:
            series_svgs.append(info)

    return series_svgs, asset_svgs


def load_json_safe(path: Path) -> Tuple[Optional[Any], Optional[str]]:
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except Exception as exc:
        return None, str(exc)


def inspect_terms_csv(path: Path) -> Dict[str, Any]:
    rows: List[Dict[str, str]] = []
    headers: List[str] = []
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            headers = list(reader.fieldnames or [])
            for row in reader:
                rows.append({(k or "").strip(): (v or "").strip() for k, v in row.items()})
    except Exception as exc:
        return {"path": str(path), "error": str(exc)}
    return {
        "path": str(path),
        "headers": headers,
        "row_count": len(rows),
        "sample_rows": rows[:10],
    }


def probe_tools() -> Dict[str, Any]:
    py_mods = {}
    for mod in ("cairosvg", "PIL", "lxml", "matplotlib", "playwright", "yaml", "numpy"):
        py_mods[mod] = importlib.util.find_spec(mod) is not None

    cli_bins = {}
    for cmd in ("rsvg-convert", "resvg", "inkscape", "chromium", "google-chrome", "magick", "convert", "gs"):
        cli_bins[cmd] = shutil.which(cmd)

    return {
        "python_version": sys.version.split()[0],
        "python_modules": py_mods,
        "cli_binaries": cli_bins,
    }


def find_resources_yaml(explicit: Optional[str]) -> Optional[Path]:
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    candidates.extend(
        [
            Path("environment/resources.yaml"),
            Path("/environment/resources.yaml"),
            Path("/app/environment/resources.yaml"),
            Path("/input/environment/resources.yaml"),
        ]
    )
    for c in candidates:
        if c.is_file():
            return c
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect a figure series unification case directory.")
    parser.add_argument("--input-dir", default="/input", help="Case input directory (default: /input)")
    parser.add_argument("--output-dir", default="/app/output", help="Case output directory (default: /app/output)")
    parser.add_argument("--work-dir", default="/app/work", help="Working directory (default: /app/work)")
    parser.add_argument("--resources", default=None, help="Path to environment/resources.yaml")
    parser.add_argument("--out", default=None, help="Optional JSON path to write full inspection report")
    args = parser.parse_args()

    input_dir = Path(args.input_dir)
    output_dir = Path(args.output_dir)
    work_dir = Path(args.work_dir)

    case_json_path = input_dir / "case.json"
    case_data: Dict[str, Any] = {}
    case_error: Optional[str] = None
    if case_json_path.is_file():
        loaded, case_error = load_json_safe(case_json_path)
        if isinstance(loaded, dict):
            case_data = loaded

    task_md_path: Optional[Path] = None
    for cand in (input_dir / "task.md", Path("/app/task.md"), Path("task.md")):
        if cand.is_file():
            task_md_path = cand
            break

    all_files: List[Path] = []
    if input_dir.is_dir():
        all_files = sorted(p for p in input_dir.rglob("*") if p.is_file())

    svg_files = [p for p in all_files if p.suffix.lower() in SVG_EXTS]
    raster_files = [p for p in all_files if p.suffix.lower() in RASTER_EXTS]
    style_files = [p for p in all_files if "style" in p.name.lower() and p.suffix.lower() in (".json", ".yaml", ".yml")]
    asset_map_files = [p for p in all_files if "asset" in p.name.lower() and p.suffix.lower() == ".json"]
    terms_files = [p for p in all_files if ("term" in p.name.lower() or "glossar" in p.name.lower()) and p.suffix.lower() in (".csv", ".tsv", ".json")]

    asset_map_data: Dict[str, Any] = {}
    asset_filenames: Set[str] = set()
    for amf in asset_map_files:
        loaded, err = load_json_safe(amf)
        if loaded is not None:
            asset_map_data[str(amf)] = loaded
            asset_filenames |= extract_asset_filenames_from_map(loaded)
        elif err:
            asset_map_data[str(amf)] = {"error": err}

    style_data: Dict[str, Any] = {}
    for sf in style_files:
        if sf.suffix.lower() == ".json":
            loaded, err = load_json_safe(sf)
            style_data[str(sf)] = loaded if err is None else {"error": err}
        else:
            style_data[str(sf)] = sf.read_text(encoding="utf-8", errors="replace")[:4000]

    terms_info = [inspect_terms_csv(tf) for tf in terms_files if tf.suffix.lower() == ".csv"]

    svg_infos = [inspect_svg(p) for p in svg_files]
    series_svgs, asset_svgs = classify_svgs(svg_infos, asset_filenames, case_data)

    resources_path = find_resources_yaml(args.resources)
    resources_text = resources_path.read_text(encoding="utf-8", errors="replace")[:8000] if resources_path else None
    has_image_gen_hint = bool(
        resources_text
        and re.search(r"(image|imagen|dall|flux|sdxl|diffusion|draw|paint|nano.?banana|wanx|seedream|jimeng)", resources_text, re.I)
    )

    prior_configs: List[str] = []
    for search_dir in (output_dir, work_dir):
        if search_dir.is_dir():
            for p in sorted(search_dir.rglob("*.json")):
                if any(k in p.name.lower() for k in ("style", "asset", "map", "config")):
                    prior_configs.append(str(p))

    if series_svgs and not raster_files:
        recommended_track = "svg-unification"
    elif raster_files and not series_svgs:
        recommended_track = "raster-image-gen"
    elif series_svgs and raster_files:
        recommended_track = "hybrid"
    elif has_image_gen_hint:
        recommended_track = "raster-image-gen"
    else:
        recommended_track = "svg-unification"

    report = {
        "case_id": case_data.get("case_id") or case_data.get("id") or input_dir.name,
        "input_dir": str(input_dir),
        "case_json_present": case_json_path.is_file(),
        "case_json_error": case_error,
        "case_json_keys": sorted(case_data.keys()),
        "output_contract": case_data.get("output_contract"),
        "task_md_path": str(task_md_path) if task_md_path else None,
        "resources_yaml_path": str(resources_path) if resources_path else None,
        "resources_yaml_excerpt": resources_text,
        "has_image_gen_hint": has_image_gen_hint,
        "recommended_track": recommended_track,
        "series_svgs": series_svgs,
        "asset_svgs": asset_svgs,
        "raster_files": [str(p) for p in raster_files],
        "style_files": [str(p) for p in style_files],
        "style_data": style_data,
        "asset_map_files": [str(p) for p in asset_map_files],
        "asset_map_data": asset_map_data,
        "terms_files": terms_info,
        "prior_reusable_configs": prior_configs,
        "runtime_tools": probe_tools(),
        "all_input_files": [str(p.relative_to(input_dir)).replace("\\", "/") for p in all_files] if input_dir.is_dir() else [],
    }

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Print concise high-signal summary to stdout
    summary = {
        "case_id": report["case_id"],
        "recommended_track": report["recommended_track"],
        "series_svg_count": len(series_svgs),
        "series_svgs": [
            {
                "name": s["name"],
                "viewBox": s.get("viewBox"),
                "orientation": s.get("orientation"),
                "flow_direction": s.get("flow_direction"),
                "non_background_shape_nodes": s.get("non_background_shape_nodes"),
                "text_count": s.get("text_count"),
                "fonts": s.get("fonts"),
                "fills": s.get("fills"),
            }
            for s in series_svgs
        ],
        "asset_svgs": [{"name": a["name"], "viewBox": a.get("viewBox")} for a in asset_svgs],
        "raster_files": report["raster_files"],
        "style_files": report["style_files"],
        "asset_map_files": report["asset_map_files"],
        "terms_files": [{"path": t.get("path"), "headers": t.get("headers"), "row_count": t.get("row_count")} for t in terms_info],
        "prior_reusable_configs": prior_configs,
        "output_contract": report["output_contract"],
        "available_png_renderers": {
            "cairosvg": report["runtime_tools"]["python_modules"]["cairosvg"],
            "PIL": report["runtime_tools"]["python_modules"]["PIL"],
            "cli": {k: v for k, v in report["runtime_tools"]["cli_binaries"].items() if v},
        },
        "resources_yaml_path": report["resources_yaml_path"],
        "report_written": args.out,
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
