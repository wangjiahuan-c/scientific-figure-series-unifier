# Output Contract & `result.json` Checklist

Platform verification grades every case from actual artifacts written under `/app/output/` and metadata recorded in `/app/output/result.json`. Follow this checklist before finishing any case.

## 1. Read `output_contract` Verbatim from `/input/case.json`
Never guess field names or output file paths. Inspect `/input/case.json` and `task.md` first:
- Copy `case_id` verbatim into `/app/output/result.json`.
- Check every required top-level key, nested key, and value type defined in `output_contract`.
- Check exact required output paths and filenames (e.g., `/app/output/series_a.svg` vs `/app/output/figures/series_a.svg`, whether `.png` previews are required alongside `.svg`, and what filenames are expected for the reusable style config and asset mapping).
- If `output_contract` specifies custom field names (e.g., `unified_figures`, `style_spec`, `asset_stage_map`, `preview_images`), populate those EXACT keys in `result.json` (you may retain supplemental diagnostic fields only if `output_contract` permits additional properties).

## 2. Mandatory Deliverables Per Case
Confirm all of the following exist on disk under `/app/output/` (never deliver suggestions-only text):
1. **Unified series figure files**:
   - Editable, well-formed `.svg` files for every figure in the series (preserving original orientation, node counts, and scientific content).
   - Valid `.png` previews rendered via `scripts/render_previews.py` whenever required by `output_contract` or `task.md`.
2. **Reusable configuration files**:
   - Normalized reusable style configuration (`style_config.json` or contract-specified filename) containing `palette`, `typography`, `geometry`, `connectors`, `icons`, `stage_styles`, and `raw_input_style`.
   - Reusable asset-to-stage mapping (`asset_map.json` or contract-specified filename) whenever assets are used or required by contract, recording `assets`, `stage_mappings`, and per-figure `figure_instances`.
   - For Track 2 (image-generation cases), also persist `gen_spec.json` with the locked style bible, anchor image references, and prompts.
3. **`/app/output/result.json`**:
   - Valid UTF-8 JSON containing `case_id` and every mandatory `output_contract` field.
   - Every output file path referenced inside `result.json` exists and is non-empty.

## 3. Multi-Turn / Add-or-Replace Figure Rules
If a case asks to add a new figure (e.g., `series_c.svg`) or replace an existing figure while reusing prior confirmed rules:
- Check `/app/output` and `/app/work` for existing `style_config.json` and `asset_map.json` first.
- Run `scripts/unify_series.py` with `--reuse-config` and `--assets-map` pointing to the confirmed configs so existing stage colors, fonts, strokes, and asset mappings stay 100% locked.
- Re-run `scripts/verify_series.py` across ALL figures in the updated series together (old + newly added/replaced) to confirm zero cross-figure drift.

## 4. Truthfulness & Audit Gate
- Run `scripts/verify_series.py` with `--input-svgs`, `--output-svgs`, `--style-config`, `--asset-map` (if applicable), `--terms` (if applicable), `--png-dir`, `--case-json /input/case.json`, and `--result-json /app/output/result.json`.
- Fix every reported error until `verify_series.py` exits `0`.
- Report the exact PNG renderer backend or image-generation model actually invoked, plus any real warnings or limitations. Never claim a visual check or tool execution that did not happen.
