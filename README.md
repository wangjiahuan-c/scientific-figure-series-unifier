# Scientific Figure Series Unifier (`scientific-figure-series-unifier`)

A reusable Agent Skill for **asset reuse and visual style unification across a series of related scientific figures**, built for Agentic Science Playground challenge `challenge-c6011c12` (G01｜科研绘图·系列图的素材与风格统一).

## Overview

This Skill gives an AI agent a modular, verification-gated workflow and pure-Python standard-library tooling to:
- **Inspect** `/input/case.json` (`output_contract`), `task.md`, `environment/resources.yaml`, SVG/raster inputs, `style.json`, `assets_map.json`, and `terms.csv`.
- **Unify SVG figure series deterministically (Track 1)** with complete 148-color CSS3 + `rgb()`/`hsl()` parsing, full 2D affine transform stacks, closed `<path>` stage node support, grouping/swimlane container preservation, cascade-safe `<style>` resolution (preventing decorative shapes from turning black), canonical stage matching across reordered/numbered/bilingual labels, and WCAG text contrast protection.
- **Reuse and inject visual assets (`<defs>` + `<use>`)** from `assets_map.json` with internal ID prefixing (zero duplicate IDs), both `per_node` and `per_figure` total quotas, unmarked placeholder icon cleanup (`--replace-existing-icons`), and CJK-aware text-icon collision avoidance.
- **Standardize and protect scientific terminology** via `terms.csv` across `<tspan>` boundaries without clobbering protected terms.
- **Support incremental figure addition and replacement** via exported reusable `style_config.json` and `asset_map.json` (`--reuse-config`).
- **Support anchored image-generation workflows (Track 2 / Hybrid)** via `scripts/build_gen_spec.py` when `environment/resources.yaml` provides an image-generation model.
- **Render PNG previews + side-by-side comparison contact sheets and verify all deliverables** (`scripts/render_previews.py`, `scripts/verify_series.py`).

## Repository Structure

```text
.
├── SKILL.md                                # Skill entry point (YAML frontmatter + 5-phase workflow)
├── SUBMISSION.md                           # Submission summary (好任务 / 好作品 / 好效果)
├── GITHUB_URL.txt                          # Public repository link
├── README.md                               # Project documentation
├── LICENSE                                 # MIT License
├── scripts/
│   ├── svg_utils.py                        # 148 CSS3 colors, 2D affine math, <path> bbox, CSS cascade, classifier
│   ├── inspect_case.py                     # Phase 1 case, asset, style, terms, contract, and tool discovery
│   ├── unify_series.py                     # Deterministic SVG unification, asset injection, terms & reuse engine
│   ├── render_previews.py                  # Multi-backend SVG-to-PNG renderer, CRC/zlib check & contact sheet
│   ├── build_gen_spec.py                   # Track 2 style bible & asset-anchor prompt compiler
│   └── verify_series.py                    # End-to-end automated QA & output_contract validator
├── references/
│   ├── svg-unification-rules.md            # SVG styling hierarchy, container/CSS/CJK/asset rules
│   ├── image-gen-consistency.md            # Track 2 anchored image-generation consistency protocol
│   └── output-contract-checklist.md        # Contract compliance and multi-turn reuse checklist
└── templates/
    ├── reusable_style_config.schema.json   # Reusable series-style-config/v1 JSON Schema
    ├── asset_stage_map.schema.json         # Reusable asset-stage-map/v1 JSON Schema
    └── result.template.json                # Baseline /app/output/result.json template
```

## Quick Usage

```bash
# 1. Inspect case inputs, output_contract, environment/resources.yaml, and runtime tools
python3 -B scripts/inspect_case.py --input-dir /input --out /app/work/case_inventory.json

# 2. Unify a series of SVG figures with assets and terminology rules
python3 -B scripts/unify_series.py \
  --case-id 01-03 \
  --series /input/inputs/series/series_a.svg /input/inputs/series/series_b.svg \
  --style /input/inputs/series/style.json \
  --assets-map /input/inputs/series/assets_map.json \
  --assets-dir /input/inputs/series \
  --out-dir /app/output \
  --style-out /app/output/style_config.json \
  --asset-map-out /app/output/asset_map.json \
  --report-out /app/work/unify_report.json

# 3. Reuse confirmed configs when adding or replacing a figure
python3 -B scripts/unify_series.py \
  --case-id 01-03 \
  --series /input/inputs/series/series_c.svg \
  --reuse-config /app/output/style_config.json \
  --assets-map /app/output/asset_map.json \
  --assets-dir /input/inputs/series \
  --out-dir /app/output

# 4. Render PNG previews + side-by-side comparison contact sheet for visual inspection
python3 -B scripts/render_previews.py \
  --svg-dir /app/output \
  --out-dir /app/output \
  --style-config /app/output/style_config.json \
  --contact-sheet /app/work/series_comparison_sheet.png \
  --report-out /app/work/render_report.json

# 5. Verify structural, stylistic, asset, terminology, PNG, and output_contract integrity
python3 -B scripts/verify_series.py \
  --input-svgs /input/inputs/series/series_a.svg /input/inputs/series/series_b.svg \
  --output-svgs /app/output/series_a.svg /app/output/series_b.svg \
  --style-config /app/output/style_config.json \
  --asset-map /app/output/asset_map.json \
  --png-dir /app/output \
  --require-png \
  --render-report /app/work/render_report.json \
  --case-json /input/case.json \
  --result-json /app/output/result.json \
  --output-dir /app/output
```

## Dependencies

- Core workflow (`svg_utils.py`, `inspect_case.py`, `unify_series.py`, `build_gen_spec.py`, `verify_series.py`): **Python 3.8+ standard library**. Contact sheets and non-blank pixel checks require Pillow.
- PNG preview & contact sheet rendering (`render_previews.py`): automatically selects the highest-fidelity available backend (`cairosvg`, `rsvg-convert`, `resvg`, `inkscape`, ImageMagick `magick`/`convert`, or upgraded `Pillow` fallback with 148 CSS3 colors, 2D affine matrices, and CJK font detection).
