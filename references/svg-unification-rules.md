# SVG Series Unification & Asset Reuse Rules

This reference documents the deterministic visual and structural rules implemented in `scripts/svg_utils.py`, `scripts/unify_series.py`, and `scripts/verify_series.py`.

## 1. Non-Negotiable Preservation Invariants
1. **Canvas orientation & flow direction**: Never rotate or transpose `viewBox` (`landscape` stays `landscape`, `portrait` stays `portrait`). Preserve left-to-right or top-to-bottom stage flow and 2D affine transforms (`matrix`/`translate`/`scale`/`rotate`).
2. **Exact stage node and text counts**:
   - Stage nodes include `rect`, `circle`, `ellipse`, `polygon`, **and closed filled `<path>` shapes** (excluding tiny arrowheads and open connectors).
   - **Background rectangles** (`>= 85%` canvas or `100%` or `bg`/`background` class/id) are updated in place without adding extra `<rect>`s. If no background rect exists, `background-color` is set on `<svg>`.
   - **Grouping / swimlane container boxes** (shapes enclosing `>= 2` inner stage nodes, dashed/unfilled frames enclosing child nodes, or explicit `container`/`swimlane`/`zone`/`group-frame` elements) are styled subtly (translucent neutral tint or `fill="none"`, thin muted stroke), never counted as stage nodes, never painted with opaque stage fills, and never assigned stage assets.
   - **Unspecified decorative shapes** (small unlabelled badges/swatches or explicit `decor`/`badge` classes) preserve their resolved CSS colors and are never overwritten or turned black.
3. **Scientific content & terminology**:
   - Apply `terms.csv` BEFORE stage matching using a single-pass longest-match alternation that locks `protected_terms` verbatim while replacing aliases cleanly even across `<tspan>` boundaries (e.g., `<tspan>样品</tspan><tspan>预处理</tspan>` → `样本前处理`).
   - Never run blind XML pretty-printing (`ET.indent`) inside `<text>` elements, which would inject spurious whitespace between `<tspan>`s.

## 2. CSS3 Colors & Cascade-Safe Styling
SVGs frequently combine `<style>` blocks, CSS3 named colors (`steelblue`, `darkslategray`, `aliceblue`, `crimson`, `linen`, `mintcream`), `rgb()`/`hsl()`, inline `style="..."`, and XML presentation attributes.
1. Parse all 148 standard CSS3/SVG named colors plus hex, `rgb()`/`rgba()`, and `hsl()`/`hsla()` into canonical `#RRGGBB` before WCAG contrast calculation and cross-figure comparison.
2. Run specificity-ordered CSS cascade resolution (`resolve_css_styles`) onto every matched element's inline `style` BEFORE modifying `<style>` blocks—so decorative and non-unified shapes keep their exact original CSS colors instead of falling back to default `#000000`.
3. Update both XML attributes and inline `style` consistently on unified nodes, connectors, and texts.

## 3. Canonical Stage Identity & WCAG Contrast
- Derive canonical stage keys by stripping leading numbering prefixes (`Step 1:`, `Stage 2 -`, `3.`, `(a)`, `步骤1：`) and indexing bilingual segments (`酶标仪检测 (Plate Reader)` → `酶标仪检测` & `plate reader`).
- Recurring stages across `series_a`, `series_b`, `series_c` receive identical `fill`, `stroke`, `text_color`, and `asset_id` regardless of node order, shape primitive (`<path>` vs `<rect>`), or numbering prefix.
- Compute WCAG relative luminance on every node fill; switch node text to `#1F2937` or `#FFFFFF` whenever configured text contrast falls below `4.0`.

## 4. Reusable Asset Injection (`<defs>` + `<use>`)
1. Harmonize each source icon SVG's stroke/fill to `style_config.json`, prefix all internal IDs (`<symbol_id>-<old_id>`, updating `url(#...)` and `href="#..."`) to prevent cross-asset ID collisions, and store once inside `<defs>`.
2. Distinguish **per-node** count (`count_scope: "per_node"`, default) vs **per-figure total** quota (`count_scope: "per_figure"` or `total_count`/`per_figure_count`, distributed evenly across matching nodes in that figure).
3. **CJK-aware collision avoidance**: Estimate real bounding boxes for CJK (`~1.02×` font size) and Latin text across multi-line `<tspan>`s. Test slots `top` → `left` (shifting text only if it stays cleanly inside the node box) → `right` → `top-left` → `above` (clamped to `viewBox`).
4. When input figures contain rough or unmarked hand-drawn placeholder icon sub-groups inside matched stage groups, pass `--replace-existing-icons` to remove them before injecting the unified asset so icons never double up.

## 5. Incremental Reuse for Added or Replaced Figures
- Pass `--reuse-config <confirmed_style_config.json>` and `--assets-map <confirmed_asset_map.json>` to `scripts/unify_series.py`.
- Previously locked `stage_styles` remain immutable; recurring stages inherit exact fill/stroke/text/icon rules while new stages use unused palette colors, then neutral and reserve colors, then the least-used palette color. Explicit solid node fills stay uniform.
- Missing arrowheads are **never** silently propagated from `style_config.json` (`has_arrowheads` is descriptive only); pass `--add-missing-arrowheads` (and `--allow-added-arrowheads` when verifying) only when explicitly authorized. Scale bars, axes, ticks, and non-node-to-node guides never receive arrowheads.
- On reuse, `unify_series.py` always recomputes each resolved asset file's SHA-256 and records the actual digest in `data-source-sha256` and `asset_map.json`, emitting a warning (and flagging drift in `verify_series.py`) if a same-named asset file changed.
- Re-render a comparison contact sheet and run `scripts/verify_series.py` across ALL figures in the updated series together.
