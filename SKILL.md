---
name: scientific-figure-series-unifier
description: Unify visual style (object drawing, icons, palette, stroke widths, arrows, typography, and terminology) and reuse assets across a series of related scientific figures while preserving scientific content, layout orientation, and node counts. Supports deterministic editable SVG unification (including closed <path> nodes, grouping containers, CSS3 named colors, <style> cascade preservation, numbered/bilingual cross-<tspan> stages, per-node and per-figure asset quotas, and reusable configs for newly added or replaced figures) plus anchored image-generation workflows and side-by-side PNG visual verification.
---

# Scientific Figure Series Asset Reuse & Style Unification

Use this skill to unify visual style across a series of scientific figures, embed reusable icon assets with exact required counts, normalize scientific terminology while protecting locked terms, and reuse confirmed rules when adding or replacing figures.

## Path & Runtime Conventions

Resolve `SKILL_DIR` in every new shell session:

```bash
if [ -d /skills/weekly-skill/scripts ]; then
  SKILL_DIR=/skills/weekly-skill
elif [ -d /app/submission/scripts ]; then
  SKILL_DIR=/app/submission
else
  SKILL_DIR="$(cd "$(dirname "$0")" && pwd)"
fi
mkdir -p /app/work /app/output
```

Standard runtime paths:
- Inputs: `/input/case.json`, `/input/task.md` (or `./task.md`), and figure/style/asset/terms files under `/input/`
- Environment resources: `environment/resources.yaml` (or `/environment/resources.yaml`)
- Working scratch directory: `/app/work` (keep intermediate reports and comparison sheets here)
- Deliverables directory: `/app/output` (only final requested deliverables + `/app/output/result.json`)

## Hard Invariants

1. **Deliver real generated files, never suggestions only**: Produce actual unified figures (editable `.svg` and `.png` previews where required), reusable `style_config.json` & `asset_map.json`, and `/app/output/result.json`.
2. **Preserve scientific content strictly**: Keep original scientific meaning, labels, numeric values/units, layout orientation (`landscape`/`portrait` and flow direction), connectors, and exact stage node counts. Only modify text when explicitly authorized by `terms.csv` or `task.md`.
3. **Never distort non-node geometry**: Grouping/swimlane container boxes are styled subtly without obscuring child nodes and are NOT counted as stage nodes. Unspecified decorative CSS elements retain their original colors and never turn black. Closed filled `<path>` nodes are unified alongside `rect`/`circle`/`ellipse`/`polygon`.
4. **Honor exact asset objects and counts**: Match every mandated object/stage in `assets_map.json` or `task.md` (explicitly distinguishing **per-node** count vs **per-figure total** quota). Remove rough placeholder icons when replacing them so icons never double up or overlap labels.
5. **Lock cross-figure stage identity & reusability**: Same scientific stage across figures (even if reordered, numbered like `Step 1:`, or bilingual CN/EN across `<tspan>`s) receives identical fill, stroke, typography, and icon. Export reusable configs that apply identically via `--reuse-config` to added or replaced figures.
6. **Inspect visually & obey `output_contract` verbatim**: Render previews + a side-by-side comparison sheet, inspect them before finalizing, map `/app/output/result.json` strictly from `/input/case.json`'s `output_contract`, and report actual tools/renderers/limitations truthfully.

---

## Step-by-Step Workflow

### Phase 1: Inspect Case, Inputs, Contract & Environment

Run `inspect_case.py` first:

```bash
python3 -B "$SKILL_DIR/scripts/inspect_case.py" \
  --input-dir /input \
  --output-dir /app/output \
  --work-dir /app/work \
  --out /app/work/case_inventory.json
```

Read immediately:
1. `/input/case.json` (`case_id` and `output_contract` — exact filenames, paths, required fields, types) and `task.md`.
2. Raw contents of discovered `style.json`, `assets_map.json`, and `terms.csv`.
   - For `assets_map.json`: verify whether each rule specifies a **per-node** count (`count_scope: "per_node"`, default) or a **whole-figure total** quota (`count_scope: "per_figure"` / `total_count`). If the raw JSON uses an unusual key structure, normalize a working copy in `/app/work/assets_map_norm.json` without editing `/input`.
3. `environment/resources.yaml` (if present): check whether an image-generation model/API is actually provided, and check available PNG renderers.
4. Any prior reusable configs in `/app/output` or `/app/work` (for incremental add/replace figure turns).

### Track Routing Decision

- **Track 1 — Vector SVG Unification (Primary)**: Input figures are `.svg` (e.g., `series_a.svg`, `series_b.svg`, `series_c.svg`) or `output_contract` requires editable `.svg` outputs. Proceed to **Phase 2A**.
- **Track 2 — Image-Generation Model / Raster Unification**: Input figures are raster (`.png`/`.jpg`/`.webp`) or `task.md` explicitly requires calling an image-generation model available in `environment/resources.yaml`. Read `references/image-gen-consistency.md` and proceed to **Phase 2B**. Never record prompt compilation or SVG-to-PNG rendering as an image-generation model call; if no image-gen model exists in `environment/resources.yaml`, state the limitation honestly.
- **Track 3 — Hybrid**: Generate text-free raster illustrations via Track 2, then compose into editable SVG layout and verify via Track 1.

---

### Phase 2A (Track 1): Deterministic SVG Series Unification & Asset Reuse

Read `references/svg-unification-rules.md` for details on CSS3 color parsing, closed `<path>` nodes, container frames, CJK spacing, and incremental reuse.

Confirm from `/app/work/case_inventory.json`:
- Which `.svg` files are **series figures** (`--series`) vs. **reusable icon assets** (never pass icons into `--series`).
- Whether `placeholder_icon_groups > 0` in the series SVGs (if so, add `--replace-existing-icons`).
- Whether `output_contract` requires specific output paths/filenames (`--out-dir`, `--style-out`, `--asset-map-out`, `--filename-prefix`, `--filename-suffix`).

Run the unification engine:

```bash
python3 -B "$SKILL_DIR/scripts/unify_series.py" \
  --case-id "<CASE_ID>" \
  --series /input/inputs/series/series_a.svg /input/inputs/series/series_b.svg \
  --style /input/inputs/series/style.json \
  --assets-map /input/inputs/series/assets_map.json \
  --assets-dir /input/inputs/series \
  --terms /input/inputs/series/terms.csv \
  --out-dir /app/output \
  --style-out /app/output/style_config.json \
  --asset-map-out /app/output/asset_map.json \
  --report-out /app/work/unify_report.json
```

Omit `--assets-map` or `--terms` when the case does not provide them.

**For incremental add/replace figure tasks (reusing confirmed rules)**:

```bash
python3 -B "$SKILL_DIR/scripts/unify_series.py" \
  --case-id "<CASE_ID>" \
  --series /input/inputs/series/series_c.svg \
  --reuse-config /app/output/style_config.json \
  --assets-map /app/output/asset_map.json \
  --assets-dir /input/inputs/series \
  --out-dir /app/output \
  --style-out /app/output/style_config.json \
  --asset-map-out /app/output/asset_map.json \
  --report-out /app/work/unify_report_incremental.json
```

Inspect `/app/work/unify_report.json`:
- Verify `node_count`, `container_count`, `placed_assets`, `removed_placeholders`, `term_changes`, and `warnings`.
- If any mandated stage failed to match automatically (e.g., due to a custom abbreviation), supply an explicit alias in `/app/work/assets_map_norm.json` and re-run — never lower required counts to pass QA.

### Phase 3A (Track 1): Render PNG Previews & Side-by-Side Visual Inspection

Render PNG previews (to `/app/output` if required by `output_contract`, or `/app/work/previews` for QA only) AND build a side-by-side comparison sheet:

```bash
python3 -B "$SKILL_DIR/scripts/render_previews.py" \
  --svg-dir /app/output \
  --out-dir /app/output \
  --style-config /app/output/style_config.json \
  --scale 2.0 \
  --contact-sheet /app/work/series_comparison_sheet.png \
  --report-out /app/work/render_report.json
```

**Mandatory Visual Check**:
Open `/app/work/series_comparison_sheet.png` (and individual PNGs if needed) and verify visually:
- Same stages across all figures have identical fill color, stroke, font, and icon.
- Original orientation (landscape/portrait), flow direction, arrows, and labels are intact.
- Zero icon-text overlap, zero double icons, zero clipped labels, containers do not cover child nodes, and decorative elements did not turn black.
- If any layout issue appears, adjust `--icon-placement` (`top`/`left`/`right`/`above`) or refine the specific SVG, then re-render and re-inspect.

---

### Phase 2B (Track 2): Image-Generation Model / Raster Workflow

Follow `references/image-gen-consistency.md`:
1. Compile `gen_spec.json` via `scripts/build_gen_spec.py` locking palette, asset references, exact counts, orientation, node counts, and protected terminology.
2. Call the actual image-generation tool/API declared in `environment/resources.yaml`: generate Figure 1 (anchor) first, inspect it, then pass Figure 1 + asset references + identical `style_clause`/`negative_prompt` for subsequent, added, or replaced figures.
3. If raster labels are blurred or misspelled, regenerate with clean label zones and overlay exact vector typography.
4. Save actual generated image files plus `style_config.json`, `asset_map.json`, and `gen_spec.json` in `/app/output`.

---

### Phase 4: Build `/app/output/result.json`

Read `references/output-contract-checklist.md` and `templates/result.template.json`:
1. Populate `case_id` and EVERY required field from `/input/case.json`'s `output_contract` using the exact required key names, path format (relative vs absolute), and types. Never guess unknown contract keys.
2. Ensure every file referenced in `/app/output/result.json` exists on disk under `/app/output` and is non-empty.
3. Record the actual renderer/model backend used and any genuine limitations truthfully.

---

### Phase 5: Automated QA, Geometry/Connector Audit & Targeted Repair Loop

Run `verify_series.py` across **all** figures in the series (original + added/replaced). It checks NOT only counts, but also:
- **Actual `<use>` `href`/`xlink:href` resolution & normalized asset geometry** (compared against authorized source SVGs ignoring authorized recoloring; never trusting `data-asset-id` alone),
- **Directed connector graph** (`from_stage -> to_stage` start/end & arrow direction, allowing equivalent path expressions and legal slight moves while flagging missing lines, reversed arrows, and unattachable ambiguous connectors for local preview review without guessing),
- **Frozen `stage_styles` color consistency** across existing and newly added figures, and
- **SVG-to-PNG preview freshness** (embedded PNG `tEXt` `svg_sha256` digest + localized 32×32 tile pixel diff on legacy PNGs).

```bash
python3 -B "$SKILL_DIR/scripts/verify_series.py" \
  --input-svgs /input/inputs/series/series_a.svg /input/inputs/series/series_b.svg \
  --output-svgs /app/output/series_a.svg /app/output/series_b.svg \
  --style-config /app/output/style_config.json \
  --asset-map /app/output/asset_map.json \
  --asset-dir /input/inputs/series \
  --terms /input/inputs/series/terms.csv \
  --png-dir /app/output \
  --require-png \
  --case-json /input/case.json \
  --result-json /app/output/result.json \
  --output-dir /app/output \
  --report-out /app/work/verify_report.json
```

(Omit `--asset-map`, `--terms`, or `--require-png` only when not applicable to the case; use `--png-files` if PNG filenames differ from SVG stems.)

If `verify_series.py` exits non-zero (`passed: false`) and outputs structured `repair_actions`: run targeted surgical repair (which ONLY fixes wrong asset references, restores missing connectors from input SVGs, or reverses flipped arrows — aborting if node count, orientation, or scientific text would change — then re-renders fresh PNGs and contact sheet from the final SVGs):

```bash
python3 -B "$SKILL_DIR/scripts/repair_series.py" \
  --verify-report /app/work/verify_report.json \
  --input-svgs /input/inputs/series/series_a.svg /input/inputs/series/series_b.svg \
  --output-svgs /app/output/series_a.svg /app/output/series_b.svg \
  --style-config /app/output/style_config.json \
  --png-dir /app/output \
  --contact-sheet /app/work/contact_sheet.png
```

Re-run `verify_series.py` until `passed: true` (`exit 0`), and inspect each final PNG at actual size plus the contact sheet. For Track 2 cases requiring an actual image-generation API call, verify the real tool invocation, generated reference images, and labels directly (pure SVG checks do not verify the raster generation path).

---

## Script & Resource Index

- `scripts/svg_utils.py` — Shared pure-stdlib 148 CSS3 color parser, 2D affine matrix stack, `<path>` geometry/bbox parser, CSS `<style>` cascade resolver, CJK text width estimator, and element classifier.
- `scripts/inspect_case.py` — Phase 1 case, input SVG/asset/style/terms, `output_contract`, `resources.yaml`, and tool discovery.
- `scripts/unify_series.py` — Track 1 deterministic SVG unification, `<defs>`/`<use>` asset injection (`per_node` & `per_figure`), cross-`<tspan>` `terms.csv` normalization/protection, and reusable config export/reuse.
- `scripts/render_previews.py` — Multi-backend SVG-to-PNG preview renderer embedding `svg_sha256` PNG `tEXt` provenance, PNG CRC/zlib validator, and side-by-side comparison contact sheet generator.
- `scripts/build_gen_spec.py` — Track 2 style bible and asset-anchor prompt compiler for raster/image-generation workflows.
- `scripts/verify_series.py` — Independent QA verifying actual `<use>` `href` & recolor-invariant asset geometry, directed connector graph, cross-figure & frozen `stage_styles` consistency, orientation/node/text preservation, SVG↔PNG preview freshness, structured `repair_actions`, and `output_contract`.
- `scripts/repair_series.py` — Targeted surgical SVG repairer with zero-content-drift guard and fresh PNG/contact-sheet re-render.
- `references/` — Detailed rules for SVG unification, image-gen consistency, and `output_contract` compliance.
- `templates/` — JSON Schemas for `style_config.json`, `asset_map.json`, and baseline `result.json`.
