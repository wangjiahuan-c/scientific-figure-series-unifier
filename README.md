# Scientific Figure Series Unifier (`scientific-figure-series-unifier`)

A reusable Agent Skill for **asset reuse and visual style unification across a series of related scientific figures**, built for Agentic Science Playground challenge `challenge-c6011c12` (G01｜科研绘图·系列图的素材与风格统一).

## Overview

In papers and research presentations, multi-figure pipelines frequently suffer from inconsistent node styling, mixed typography, mismatched arrow weights, inconsistent scientific terminology, and non-reusable icons—especially when a figure is later added or replaced.

This Skill gives an AI agent a structured, verification-gated workflow and pure-Python standard-library tooling to:
- **Inspect** `/input/case.json` (`output_contract`), `task.md`, `environment/resources.yaml`, SVG/raster inputs, `style.json`, `assets_map.json`, and `terms.csv`.
- **Unify SVG figure series deterministically (Track 1)** across palette, stage-keyed fills, WCAG-safe text contrast, strokes, corner radii, arrowhead markers, and verbatim typography—while strictly preserving scientific content, canvas orientation, flow direction, and exact node/text counts.
- **Reuse and inject visual assets (`<defs>` + `<use>`)** from `assets_map.json` with harmonized strokes/fills, exact required counts per stage, and collision-aware placement.
- **Standardize and protect scientific terminology** via `terms.csv` (alias → canonical normalization + verbatim protected term enforcement).
- **Support incremental figure addition and replacement** via exported reusable `style_config.json` and `asset_map.json` (`--reuse-config`).
- **Support anchored image-generation workflows (Track 2 / Hybrid)** via `scripts/build_gen_spec.py` when a case provides raster inputs or an image-generation model in `environment/resources.yaml`.
- **Render PNG previews and verify all deliverables** (`scripts/render_previews.py` and `scripts/verify_series.py`) against the case's `output_contract`.

## Repository Structure

```text
.
├── SKILL.md                                # Skill entry point (YAML frontmatter + 5-phase workflow)
├── SUBMISSION.md                           # Submission summary (好任务 / 好作品 / 好效果)
├── GITHUB_URL.txt                          # Public repository link
├── README.md                               # Project documentation
├── LICENSE                                 # MIT License
├── scripts/
│   ├── inspect_case.py                     # Case, asset, style, terms, contract, and tool discovery
│   ├── unify_series.py                     # Deterministic SVG unification, asset injection, terms & reuse engine
│   ├── render_previews.py                  # Multi-backend SVG-to-PNG preview renderer + IHDR verification
│   ├── build_gen_spec.py                   # Track 2 style bible & asset-anchor prompt compiler
│   └── verify_series.py                    # End-to-end automated QA & output_contract validator
├── references/
│   ├── svg-unification-rules.md            # SVG styling hierarchy, WCAG contrast, and asset placement rules
│   ├── image-gen-consistency.md            # Track 2 anchored image-generation consistency protocol
│   └── output-contract-checklist.md        # Contract compliance and multi-turn reuse checklist
└── templates/
    ├── reusable_style_config.schema.json   # Reusable series-style-config/v1 JSON Schema
    ├── asset_stage_map.schema.json         # Reusable asset-stage-map/v1 JSON Schema
    └── result.template.json                # Baseline /app/output/result.json template
```

## Quick Usage

```bash
# 1. Inspect case inputs, output_contract, and runtime tools
python3 scripts/inspect_case.py --input-dir /input --out /app/work/case_inventory.json

# 2. Unify a series of SVG figures with assets and terminology rules
python3 scripts/unify_series.py \
  --case-id 01-03 \
  --series /input/inputs/series/series_a.svg /input/inputs/series/series_b.svg \
  --style /input/inputs/series/style.json \
  --assets-map /input/inputs/series/assets_map.json \
  --assets-dir /input/inputs/series \
  --out-dir /app/output \
  --style-out /app/output/style_config.json \
  --asset-map-out /app/output/asset_map.json

# 3. Reuse confirmed configs when adding or replacing a figure
python3 scripts/unify_series.py \
  --case-id 01-03 \
  --series /input/inputs/series/series_c.svg \
  --reuse-config /app/output/style_config.json \
  --assets-map /app/output/asset_map.json \
  --assets-dir /input/inputs/series \
  --out-dir /app/output

# 4. Render PNG previews (cairosvg -> rsvg-convert -> resvg -> inkscape -> magick -> Pillow fallback)
python3 scripts/render_previews.py \
  --svg-dir /app/output \
  --out-dir /app/output \
  --style-config /app/output/style_config.json

# 5. Verify structural, stylistic, asset, terminology, PNG, and output_contract integrity
python3 scripts/verify_series.py \
  --input-svgs /input/inputs/series/series_a.svg /input/inputs/series/series_b.svg \
  --output-svgs /app/output/series_a.svg /app/output/series_b.svg \
  --style-config /app/output/style_config.json \
  --asset-map /app/output/asset_map.json \
  --png-dir /app/output \
  --case-json /input/case.json \
  --result-json /app/output/result.json \
  --output-dir /app/output
```

## Dependencies

- Core workflow (`inspect_case.py`, `unify_series.py`, `build_gen_spec.py`, `verify_series.py`): **Python 3.8+ standard library only** (zero external packages required).
- PNG preview rendering (`render_previews.py`): automatically uses the highest-fidelity renderer available in the runtime (`cairosvg`, `rsvg-convert`, `resvg`, `inkscape`, ImageMagick `magick`/`convert`, or `Pillow` fallback).
