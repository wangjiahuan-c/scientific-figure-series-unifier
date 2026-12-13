# Image-Generation Model Consistency Protocol (Track 2 / Hybrid)

Use this protocol **only** when a test case supplies raster figures (`.png`/`.jpg`/`.webp`), requests newly generated raster illustrations, or explicitly instructs invoking an image-generation model declared in `environment/resources.yaml`. When inputs are editable `.svg` diagrams and `output_contract` expects editable SVG (+ optional PNG preview), stay on Track 1 (`scripts/unify_series.py`) to avoid destroying vector editability and text accuracy.

## 1. Check Available Image-Generation Resources First
Before composing prompts or API calls:
1. Read `environment/resources.yaml` (discovered by `scripts/inspect_case.py`).
2. Identify the exact model name, endpoint, CLI wrapper, or Python helper provided by the environment, along with supported capabilities:
   - Text-to-image only vs. image-to-image / edit / multi-reference conditioning
   - Seed locking (`seed`) and explicit aspect ratio / resolution parameters (`width`, `height`, `aspect_ratio`)
   - Request limits and timeouts (stay well within the 64-request / 900s Harbor budget)
3. Never hardcode credentials, tokens, or external endpoints that are not provided in the runtime environment.

## 2. Compile a Reusable Generation Specification
Run `scripts/build_gen_spec.py` to turn `style.json`, `assets_map.json`, `terms.csv`, and figure descriptors into a single reusable `gen_spec.json` (`series-image-gen-spec/v1`):
- **Style Bible**: Locks exact background hex, primary/secondary/accent/stroke hexes, stroke weight, flat-vector aesthetic, and font family across all figures.
- **Asset Anchor Bindings**: Binds every specified stage/object to its reference asset image and exact required instance count.
- **Layout Lock**: Explicitly locks canvas orientation (`landscape`/`portrait`) and exact node/object count for each figure.
- **Terminology Lock**: Lists every protected scientific term and canonical replacement from `terms.csv`.
- **Shared Negative Prompt**: Suppresses 3D glossy drift, mixed fonts, garbled text, rotated layouts, and invented objects.

## 3. Anchored Multi-Figure Generation Workflow
1. **Generate or lock Figure 1 (Anchor Figure)** first using the style reference image(s) + asset reference image(s) + compiled prompt from `gen_spec.json` (with a fixed `seed` if the API supports it).
2. **Inspect the Anchor Figure** before generating the rest of the series:
   - Check orientation / aspect ratio matches the source figure.
   - Check exact object/node count and presence of every mandated asset.
   - Check color harmony against `style.json` and legibility of every text label.
3. **Propagate Anchor to Subsequent / Added / Replaced Figures**:
   - Pass BOTH the confirmed style/asset references AND Figure 1 as the visual style anchor when generating Figure 2, Figure 3, or any newly added/replaced figure.
   - Keep `style_clause`, `negative_prompt`, resolution scale, and style-strength parameters identical across the series.
   - Save the confirmed anchor path, prompt spec, seed, and `style_config.json` + `asset_map.json` in `/app/output` so future turns can reuse them verbatim.

## 4. Handling Raster Text Fidelity (Hybrid Fallback)
Image-generation models frequently misspell dense scientific labels (chemical formulas, units like `37 °C`, `pH 7.4`, gene/protein names). If a generated raster figure has acceptable illustration style/assets but garbled or misspelled text:
- Do NOT ship garbled scientific text.
- Either regenerate with explicit `text-free / clean label zones` and overlay crisp, exact scientific labels programmatically (using SVG wrapper + `<image>` + `<text>` or Pillow with the canonical font), OR retry once with tighter prompt constraints.
- Document the actual workflow and any retries honestly in `result.json`.
