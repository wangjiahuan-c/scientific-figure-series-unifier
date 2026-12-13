# SVG Series Unification & Asset Reuse Rules

This reference documents the deterministic visual and structural rules enforced by `scripts/unify_series.py` and verified by `scripts/verify_series.py`.

## 1. Non-Negotiable Preservation Invariants
1. **Canvas orientation & flow direction**: Never rotate or transpose `viewBox` (`landscape` stays `landscape`, `portrait` stays `portrait`). Preserve left-to-right or top-to-bottom stage flow.
2. **Exact node and text counts**: Do not delete, merge, or invent scientific stage nodes or `<text>` labels.
   - If the input SVG has an existing background `<rect>` (covering ≥ 85% of canvas), update its `fill` in place without adding a second `<rect>`.
   - If the input SVG has NO background `<rect>`, apply `style="background-color: <bg>"` on `<svg>` and pass `--background` to `render_previews.py` so the `<rect>` count stays identical to the input.
3. **Scientific content & terminology**:
   - Every text change must be authorized by `terms.csv` (alias → canonical normalization).
   - Protected terms listed in `terms.csv` must appear verbatim after unification.
   - Apply `terms.csv` normalization BEFORE stage matching so aliased stage names match both `stage_styles` and `assets_map.json` consistently.

## 2. Three-Layer SVG Styling Hierarchy
SVGs often mix `<style>` CSS rules, inline `style="..."` declarations, and XML presentation attributes (`fill`, `stroke`, `font-family`, `font-size`). Updating only XML attributes fails whenever CSS or inline styles override them.
- Neutralize conflicting `fill`, `stroke`, `stroke-width`, and `font-size` rules inside `<style>` blocks, and rewrite `font-family` rules to the canonical series font.
- Update both XML attributes AND matching keys inside inline `style="..."`.
- Use the **verbatim** `font_family` string from `style.json` across all `<text>` and `<tspan>` elements.

## 3. Semantic Color Roles & WCAG Contrast
Never flatten all shapes to a single fill color:
- **Canvas background**: `palette.background`
- **Stage/node fills**: Assign deterministically by normalized stage label (`stage_styles[stage_key]`) from `palette.role_colors`, `terms.csv` colors, or `palette.series_colors`. Recurring stages across `series_a`, `series_b`, `series_c`, ... MUST receive identical `fill`, `stroke`, `text_color`, and `asset_id`.
- **Connectors & arrows**: Preserve `fill="none"` on open `<line>`, `<polyline>`, and `<path>` elements. Harmonize stroke color, stroke width, `stroke-linecap="round"`, and `<marker>` / standalone arrowhead polygons to `connectors.stroke` / `connectors.arrow_fill`.
- **Text contrast**: Compute relative luminance of each node's `fill`. If the configured text color has contrast ratio `< 4.0` against the node fill, switch that node's label color to high-contrast `#1F2937` or `#FFFFFF`.

## 4. Reusable Asset Injection (`<defs>` + `<use>`)
When `assets_map.json` specifies reusable icon SVGs (e.g., `sample_tube.svg`, `incubator.svg`, `plate_reader.svg`):
1. Harmonize each icon's stroke color/width and accent fills to match `style_config.json` (preserving `fill="none"` on hollow outlines).
2. Store each icon once inside `<defs>` as `<g id="asset-<id>" data-asset-id="<id>" data-asset-file="<filename>">...</g>`.
3. Instantiate the exact required `count` at each matched stage inside `<g id="unified-assets-layer" data-layer="unified-assets">` using `<g class="unified-asset-instance" data-asset-id="<id>" data-stage="<stage>"><use href="#asset-<id>" xlink:href="#asset-<id>" transform="translate(...) scale(...)"/></g>`.
4. **Collision avoidance**:
   - Prefer `top` inside the node when vertical headroom above the label fits the icon cleanly.
   - Otherwise prefer `left` inside wide nodes and gently shift colliding centered/left-aligned labels to the right while keeping text inside the node box.
   - Fall back to `above` for compact nodes.
   - If the original figure contains rough placeholder icons inside matched stage groups, pass `--replace-existing-icons` after inspecting the SVG DOM.

## 5. Incremental Reuse for Newly Added or Replaced Figures
When a new figure (`series_c.svg`) is added or an existing figure (`series_b.svg`) is replaced:
- Pass `--reuse-config <confirmed_style_config.json>` and `--assets-map <confirmed_asset_map.json>` to `scripts/unify_series.py`.
- Previously confirmed `stage_styles`, palette, typography, connectors, and asset-to-stage bindings are preserved verbatim; any brand-new stage receives the next deterministic slot from `palette.series_colors` and is appended to the exported config.
