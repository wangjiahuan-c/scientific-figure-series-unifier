---
name: scientific-figure-series-unifier
description: Unify visual style (object drawing, icons, palette, stroke widths, arrows, typography, and terminology) and reuse assets across a series of related scientific figures while preserving scientific content, layout orientation, and node counts. Supports both deterministic editable SVG unification with PNG previews and anchored image-generation workflows, plus reusable style and asset-mapping configs for newly added or replaced figures.
---

# Scientific Figure Series Asset Reuse & Style Unification

Use this skill whenever asked to unify the visual style of a multi-figure scientific illustration series, enforce reusable object/icon asset mappings across figures, standardize scientific terminology across panels, or add/replace a figure in an existing series while preserving confirmed visual rules.

## Path & Runtime Conventions

Resolve `SKILL_DIR` first (check `/skills/weekly-skill`, then `/app/submission`, or the directory containing this `SKILL.md`):

```bash
if [ -d /skills/weekly-skill/scripts ]; then
  SKILL_DIR=/skills/weekly-skill
elif [ -d /app/submission/scripts ]; then
  SKILL_DIR=/app/submission
else
  SKILL_DIR="$(cd "$(dirname "$0")" && pwd)"
fi
```

Standard runtime paths:
- Case inputs: `/input/case.json`, `/input/task.md` (or `./task.md`), and files under `/input/`
- Environment capabilities: `environment/resources.yaml` (or `/environment/resources.yaml`)
- Working directory: `/app/work`
- Required deliverables directory: `/app/output`
- Contract metadata output: `/app/output/result.json`

## Hard Invariants (Check Before Every Action)

1. **Deliver real generated files, never suggestions only**: Produce the actual unified figures (editable `.svg` and `.png` previews where required), reusable style and asset-mapping configs, and `/app/output/result.json`.
2. **Preserve scientific content strictly**: Keep original scientific meaning, labels, layout orientation (`landscape`/`portrait` and horizontal/vertical flow), and exact node/stage counts. Only modify text when explicitly authorized by `terms.csv` or `task.md`.
3. **Honor specified objects, assets, and counts**: Every object/stage mapped in `assets_map.json` or `task.md` must embed the exact specified asset with the exact required count and zero text-icon overlap.
4. **Enforce cross-figure consistency and reusability**: Recurring stages/objects across all figures in the series must share identical colors, strokes, corner radii, typography, arrows, and icons. Export machine-readable reusable configs (`style_config.json`, `asset_map.json`) that produce identical styling when re-applied to added or replaced figures.
5. **Follow `output_contract` verbatim**: Read `/input/case.json` before choosing filenames or `result.json` keys.
6. **Be strictly truthful**: Never fabricate scientific data, verification checks, or tool outputs. Record the exact renderer or model backend actually used.

---

## Step-by-Step Workflow

### Phase 1: Inspect Case, Inputs, Contract & Environment

Run `inspect_case.py` first to map the entire case in one command:

```bash
python3 "$SKILL_DIR/scripts/inspect_case.py" \
  --input-dir /input \
  --output-dir /app/output \
  --work-dir /app/work \
  --out /app/work/case_inventory.json
```

Immediately read:
1. `/input/case.json` (especially `case_id` and `output_contract`) and `task.md`.
2. The raw contents of any discovered `style.json`, `assets_map.json`, and `terms.csv`.
3. `environment/resources.yaml` (if present) to check available PNG renderers or image-generation models.
4. Any prior reusable configs in `/app/output` or `/app/work` (for incremental add/replace figure tasks).

### Track Routing Decision

Choose the execution track based on the inspected inputs and `output_contract`:

- **Track 1 — Vector SVG Unification (Primary)**: Use whenever input figures are `.svg` (e.g., `series_a.svg`, `series_b.svg`, `series_c.svg`) or `output_contract` requires editable `.svg` outputs (with optional `.png` previews). Go to **Phase 2A**.
- **Track 2 — Image-Generation Model / Raster Unification**: Use when input figures are raster images (`.png`/`.jpg`/`.webp`) or `task.md`/`case.json` explicitly asks to call an image-generation model declared in `environment/resources.yaml`. Read `references/image-gen-consistency.md` and go to **Phase 2B**.
- **Track 3 — Hybrid**: If raster assets/illustrations must be generated and then composed into editable SVG panels, run Track 2 for the raster assets first, then Track 1 for unified layout, vector labels, and final QA.

---

### Phase 2A (Track 1): Deterministic SVG Series Unification & Asset Reuse

Read `references/svg-unification-rules.md` if the input SVGs have complex nested CSS, placeholder icons, or custom `assets_map.json` layouts.

Before running `unify_series.py`, verify from `case_inventory.json`:
- Which `.svg` files are **series figures** (`--series`) vs. **reusable icon assets** (referenced by `assets_map.json`).
- Whether `series_*.svg` already contain rough placeholder icons inside stage groups (if so, add `--replace-existing-icons`).
- Whether exact output filenames/subdirs are dictated by `output_contract` (match them with `--out-dir`, `--style-out`, `--asset-map-out`, `--filename-prefix`, `--filename-suffix`).

Run the unification engine:

```bash
python3 "$SKILL_DIR/scripts/unify_series.py" \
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

Omit `--assets-map` / `--terms` when the case does not provide them.

**For incremental add/replace figure tasks (reusing confirmed rules)**:
Pass `--reuse-config <confirmed_style_config.json>` and `--assets-map <confirmed_asset_map.json>` so the newly added or replaced figure inherits the exact confirmed `stage_styles`, palette, typography, connectors, and asset bindings:

```bash
python3 "$SKILL_DIR/scripts/unify_series.py" \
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

Inspect `/app/work/unify_report.json` carefully:
- Check `warnings`: if any stage in `assets_map.json` failed to match a node automatically (e.g., because the SVG used an abbreviated label or `id`), inspect the SVG DOM and align the stage mapping key or adjust the node placement directly so 100% of required assets and counts are placed cleanly.
- Check `term_changes`: confirm every text change matches `terms.csv` and no protected scientific term was altered.

### Phase 3A (Track 1): Render PNG Previews

Whenever `output_contract` or `task.md` requires PNG previews (or to visually verify layout, contrast, and icon placement):

```bash
python3 "$SKILL_DIR/scripts/render_previews.py" \
  --svg-dir /app/output \
  --out-dir /app/output \
  --style-config /app/output/style_config.json \
  --scale 2.0 \
  --report-out /app/work/render_report.json
```

`render_previews.py` automatically selects the highest-fidelity installed renderer (`cairosvg` → `rsvg-convert` → `resvg` → `inkscape` → `magick`/`convert` → `pillow-fallback`) and validates every PNG header (`width`, `height`, non-zero bytes).

---

### Phase 2B (Track 2): Image-Generation Model / Raster Workflow

Follow `references/image-gen-consistency.md`:
1. Compile a locked style bible and asset-anchor prompt spec:
   ```bash
   python3 "$SKILL_DIR/scripts/build_gen_spec.py" \
     --case-id "<CASE_ID>" \
     --raster-inputs /input/inputs/series/fig_a.png /input/inputs/series/fig_b.png \
     --style /input/inputs/series/style.json \
     --assets-map /input/inputs/series/assets_map.json \
     --terms /input/inputs/series/terms.csv \
     --out-dir /app/output \
     --spec-out /app/output/gen_spec.json
   ```
2. Invoke the image-generation tool/API declared in `environment/resources.yaml`:
   - Generate the anchor figure first with locked palette, asset references, layout orientation, and fixed seed (if supported).
   - Pass the confirmed anchor figure + asset references + shared `style_clause` and `negative_prompt` for every subsequent, added, or replaced figure.
3. Verify each generated raster image for aspect ratio, node/object counts, palette match, and verbatim scientific spelling. If raster text is blurred or misspelled, re-render with clean label zones and overlay crisp vector text programmatically.
4. Export both `style_config.json`, `asset_map.json`, and `gen_spec.json` to `/app/output`.

---

### Phase 4: Build `/app/output/result.json`

Read `references/output-contract-checklist.md` and `templates/result.template.json`.
1. Map every mandatory field specified in `/input/case.json`'s `output_contract` verbatim.
2. Include `case_id`, all actually produced SVG/PNG file paths, reusable config paths (`style_config.json`, `asset_map.json`, and `gen_spec.json` if Track 2), terminology summary, verification status, renderer/model backend actually used, and any real limitations or warnings.
3. Ensure every file path referenced in `/app/output/result.json` exists on disk.

---

### Phase 5: Automated QA, Visual Verification & Repair Loop

Run `verify_series.py` across ALL figures in the series (including both original and newly added/replaced figures):

```bash
python3 "$SKILL_DIR/scripts/verify_series.py" \
  --input-svgs /input/inputs/series/series_a.svg /input/inputs/series/series_b.svg \
  --output-svgs /app/output/series_a.svg /app/output/series_b.svg \
  --style-config /app/output/style_config.json \
  --asset-map /app/output/asset_map.json \
  --terms /input/inputs/series/terms.csv \
  --png-dir /app/output \
  --require-png \
  --case-json /input/case.json \
  --result-json /app/output/result.json \
  --output-dir /app/output \
  --report-out /app/work/verify_report.json
```

(Omit `--asset-map`, `--terms`, or `--require-png` only when not applicable to the case.)

If `verify_series.py` returns non-zero (`passed: false`):
- Read `errors` and `warnings` in `/app/work/verify_report.json`.
- Fix the root cause (e.g., update stage mapping key, adjust icon placement with `--icon-placement`, fix output filenames or missing `output_contract` keys in `result.json`, or resolve SVG font/color overrides).
- Re-render previews if SVGs changed and re-run `verify_series.py` until `passed: true` (`exit 0`).

---

## Script & Resource Index

- [scripts/inspect_case.py](scripts/inspect_case.py) — Phase 1 case, input SVG/asset/style/terms, contract, and tool discovery.
- [scripts/unify_series.py](scripts/unify_series.py) — Track 1 deterministic SVG unification, `<defs>`/`<use>` asset injection, `terms.csv` normalization/protection, and reusable config export/reuse.
- [scripts/render_previews.py](scripts/render_previews.py) — Multi-backend SVG-to-PNG preview renderer with PNG header validation.
- [scripts/build_gen_spec.py](scripts/build_gen_spec.py) — Track 2 style bible and asset-anchor prompt compiler for raster/image-generation workflows.
- [scripts/verify_series.py](scripts/verify_series.py) — End-to-end automated QA for cross-figure consistency, content/orientation/node-count preservation, asset counts, terminology, PNG integrity, and `output_contract`.
- [references/svg-unification-rules.md](references/svg-unification-rules.md) — Styling hierarchy, WCAG contrast, asset placement, and incremental reuse rules.
- [references/image-gen-consistency.md](references/image-gen-consistency.md) — Track 2 anchored image-generation consistency protocol.
- [references/output-contract-checklist.md](references/output-contract-checklist.md) — Contract compliance and truthfulness checklist.
- [templates/reusable_style_config.schema.json](templates/reusable_style_config.schema.json) — Schema for reusable `style_config.json`.
- [templates/asset_stage_map.schema.json](templates/asset_stage_map.schema.json) — Schema for reusable `asset_map.json`.
- [templates/result.template.json](templates/result.template.json) — Baseline `result.json` structure (always adapted to `output_contract`).

## Explicit Boundaries & Limitations

- Does not invent or alter scientific findings, data values, or experimental workflows; only unifies visual encoding, embeds mandated assets, and applies authorized terminology rules.
- In Track 1, deterministic SVG manipulation preserves 100% editability and exact node/text counts, whereas in Track 2 raster image generation depends on the model capabilities configured in `environment/resources.yaml` (requiring hybrid vector text overlay if a raster model distorts dense scientific labels).
- Complex custom SVG `<filter>` effects, arbitrary nested matrix transforms (`matrix(...)`), or curved Bézier `<path>` outlines in the optional `pillow-fallback` PNG renderer are rendered with simplified geometry compared to native `cairosvg`/`rsvg-convert`/`resvg`/`inkscape`; always prefer a native SVG renderer when installed and report the actual backend used.
