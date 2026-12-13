#!/usr/bin/env python3
"""Compile a reusable Style Bible and Asset-Anchor Generation Specification.

Used for Track 2 (raster / image-generation model workflows) and Track 3
(hybrid vector + raster workflows) when a case requires invoking an image
generation model declared in environment/resources.yaml.

Ensures every generated figure in a series shares the exact same palette,
rendering grammar, typography rules, asset anchors, object counts, and
protected scientific terminology — and exports a reusable JSON spec for
newly added or replaced figures.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from unify_series import load_terms_rules, normalize_style_config, parse_assets_map


def build_style_clause(style_cfg: Dict[str, Any]) -> str:
    pal = style_cfg["palette"]
    typo = style_cfg["typography"]
    geom = style_cfg["geometry"]
    conn = style_cfg["connectors"]
    return (
        f"Clean flat scientific illustration style on solid {pal['background']} background. "
        f"Unified palette: primary fill {pal['primary']}, secondary fill {pal['secondary']}, "
        f"accent {pal['accent']}, borders {pal['stroke']} ({geom['stroke_width']}px stroke, "
        f"rounded corners {geom['corner_radius']}px), connectors/arrows {conn['stroke']} ({conn['stroke_width']}px), "
        f"series fills {', '.join(pal['series_colors'][:6])}. "
        f"Typography: {typo['font_family']} only (title {typo['title_size']}pt bold, "
        f"node labels {typo['label_size']}pt medium, captions {typo['caption_size']}pt regular), "
        f"text color {pal['text']} with high contrast. Crisp vector-like edges, zero decorative clutter."
    )


def build_negative_prompt() -> str:
    return (
        "photorealistic noise, 3D glossy gradients, neon glow, drop shadows, handwritten fonts, "
        "mixed font families, misspelled scientific labels, garbled text, altered node counts, "
        "rotated layout orientation, watermark, extra invented objects, inconsistent icon styles"
    )


def compile_generation_spec(
    case_id: str,
    figure_specs: List[Dict[str, Any]],
    style_cfg: Dict[str, Any],
    asset_map: Dict[str, Any],
    terms_rules: Dict[str, Any],
    reference_images: List[str],
    output_dir: Path,
) -> Dict[str, Any]:
    style_clause = build_style_clause(style_cfg)
    negative_prompt = build_negative_prompt()
    protected_terms = terms_rules.get("protected_terms", [])
    replacements = terms_rules.get("replacements", [])

    stage_mappings = asset_map.get("stage_mappings", [])
    assets_registry = asset_map.get("assets", {})

    compiled_figures: List[Dict[str, Any]] = []
    for idx, fspec in enumerate(figure_specs):
        fname = str(fspec.get("name") or fspec.get("file") or f"figure_{idx + 1}.png")
        orientation = str(fspec.get("orientation") or "landscape")
        node_count = fspec.get("node_count")
        description = str(fspec.get("description") or fspec.get("prompt") or f"Scientific series figure {Path(fname).stem}")
        labels = list(fspec.get("labels") or [])

        # Determine applicable asset rules for this figure
        fig_low = Path(fname).name.lower()
        fig_stem = Path(fname).stem.lower()
        applicable_assets = []
        asset_refs_for_call = list(reference_images)

        for m in stage_mappings:
            figs = [f.lower() for f in m.get("figures", [])]
            if figs and fig_low not in figs and fig_stem not in figs:
                continue
            aid = m["asset_id"]
            ainfo = assets_registry.get(aid, {})
            src = ainfo.get("source_path") or ainfo.get("filename") or aid
            applicable_assets.append(
                {
                    "stage": m["stage"],
                    "asset_id": aid,
                    "source_path": src,
                    "count": m["count"],
                }
            )
            if src and src not in asset_refs_for_call:
                asset_refs_for_call.append(src)

        asset_lines = [
            f"- Stage '{a['stage']}': use asset '{a['asset_id']}' ({Path(a['source_path']).name}) exactly {a['count']} time(s)."
            for a in applicable_assets
        ]

        prompt_parts = [
            f"Series Figure: {Path(fname).stem}.",
            f"Scientific Content (preserve verbatim): {description}",
            f"Layout Lock: preserve {orientation} orientation"
            + (f" and exact count of {node_count} main stage/object nodes." if node_count else "."),
            f"Visual Style Bible: {style_clause}",
        ]
        if asset_lines:
            prompt_parts.append("Mandatory Asset Bindings:\n" + "\n".join(asset_lines))
        if labels:
            prompt_parts.append("Exact Required Labels (verbatim spelling): " + "; ".join(labels))
        if protected_terms:
            prompt_parts.append("Protected Scientific Terms (must appear verbatim where used): " + ", ".join(protected_terms))
        if replacements:
            repl_str = "; ".join(f"'{s}' -> '{d}'" for s, d in replacements[:25])
            prompt_parts.append("Terminology Standardization: " + repl_str)

        compiled_figures.append(
            {
                "figure_id": Path(fname).stem,
                "source_input": fspec.get("input_path"),
                "target_output": str(output_dir / f"{Path(fname).stem}.png"),
                "orientation": orientation,
                "node_count": node_count,
                "reference_images": asset_refs_for_call,
                "mandatory_assets": applicable_assets,
                "prompt": "\n\n".join(prompt_parts),
                "negative_prompt": negative_prompt,
                "post_generation_checks": [
                    "Verify output aspect ratio matches input orientation",
                    "Verify exact count of stages/nodes and specified objects/assets",
                    "Verify dominant palette aligns with style_config.json",
                    "Verify every scientific term and label is spelled verbatim (apply clean vector/text overlay if raster text is blurred)",
                ],
            }
        )

    return {
        "schema_version": "series-image-gen-spec/v1",
        "case_id": case_id,
        "style_clause": style_clause,
        "negative_prompt": negative_prompt,
        "style_config": style_cfg,
        "asset_map": asset_map,
        "protected_terms": protected_terms,
        "figures": compiled_figures,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Compile a reusable image-generation prompt and style-anchor specification.")
    parser.add_argument("--case-id", default="unknown", help="Case identifier")
    parser.add_argument("--figures-json", default=None, help="JSON file listing figure descriptors (name, orientation, node_count, description, labels)")
    parser.add_argument("--raster-inputs", nargs="*", default=[], help="Raster input image paths to unify")
    parser.add_argument("--references", nargs="*", default=[], help="Style or object reference image paths")
    parser.add_argument("--style", default=None, help="Path to style.json")
    parser.add_argument("--reuse-config", default=None, help="Path to previously confirmed reusable style_config.json")
    parser.add_argument("--assets-map", default=None, help="Path to assets_map.json")
    parser.add_argument("--assets-dir", default=None, help="Directory containing asset files")
    parser.add_argument("--terms", default=None, help="Path to terms.csv")
    parser.add_argument("--out-dir", required=True, help="Target output directory for generated figures")
    parser.add_argument("--spec-out", required=True, help="Output JSON path for compiled generation spec")
    args = parser.parse_args()

    raw_style: Dict[str, Any] = {}
    if args.style and Path(args.style).is_file():
        raw_style = json.loads(Path(args.style).read_text(encoding="utf-8"))

    reuse_cfg: Optional[Dict[str, Any]] = None
    if args.reuse_config and Path(args.reuse_config).is_file():
        reuse_cfg = json.loads(Path(args.reuse_config).read_text(encoding="utf-8"))

    style_cfg = normalize_style_config(raw_style, args.case_id, args.style, reuse_cfg)
    terms_rules = load_terms_rules(Path(args.terms) if args.terms else None)

    search_dirs: List[Path] = []
    if args.assets_dir:
        search_dirs.append(Path(args.assets_dir))
    if args.assets_map:
        search_dirs.append(Path(args.assets_map).parent)

    raw_assets_map: Any = None
    if args.assets_map and Path(args.assets_map).is_file():
        raw_assets_map = json.loads(Path(args.assets_map).read_text(encoding="utf-8"))
    asset_map = parse_assets_map(raw_assets_map, search_dirs, args.case_id)

    figure_specs: List[Dict[str, Any]] = []
    if args.figures_json and Path(args.figures_json).is_file():
        loaded = json.loads(Path(args.figures_json).read_text(encoding="utf-8"))
        if isinstance(loaded, list):
            figure_specs.extend(loaded)
        elif isinstance(loaded, dict) and isinstance(loaded.get("figures"), list):
            figure_specs.extend(loaded["figures"])

    for rpath in args.raster_inputs:
        p = Path(rpath)
        figure_specs.append({"name": p.name, "input_path": str(p)})

    spec = compile_generation_spec(
        case_id=args.case_id,
        figure_specs=figure_specs,
        style_cfg=style_cfg,
        asset_map=asset_map,
        terms_rules=terms_rules,
        reference_images=list(args.references),
        output_dir=Path(args.out_dir),
    )

    spec_out = Path(args.spec_out)
    spec_out.parent.mkdir(parents=True, exist_ok=True)
    spec_out.write_text(json.dumps(spec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"status": "compiled", "spec_out": str(spec_out), "figures": len(spec["figures"])}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
