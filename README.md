# 系列科研图统一工具

入口为 [SKILL.md](SKILL.md)。适用于已有 SVG 科研流程图、配套素材和跨图风格复用。脚本采用 Python 3.10+，几何处理、术语、映射和结构校验只使用标准库。需要预览时使用现有的 Playwright 与 Chromium、CairoSVG、librsvg、resvg、Inkscape、ImageMagick 或 Pillow。不同后端的字体、滤镜和路径支持存在差异。Pillow 仅用于基础图形近似预览。

## 从原图到成品

```sh
python3 -B scripts/run_series.py --input-dir /input --work-dir /app/work --output-dir /app/output
```

输入根目录包含 `case.json` 和任务材料。脚本递归查找 SVG、样式 JSON、素材映射 JSON 与术语 CSV。每个案例使用独立工作目录，优先按任务书和案例输出约定确定路径。`--style`、`--assets-map`、`--terms` 可选定预先转写的文件。不同角色的输入图、复杂字段和特殊格式需由执行者读题后明确指定。

默认沿用原图文件名，输出 SVG 和同名 PNG，写入 `style_config.json`、`asset_map.json` 与 `result.json`。如案例要求不同，传入 `--plan /app/work/plan.json`。下例适用于两张图、自定义相对路径及严格字段名称的案例，按实际情况删改。

```json
{
  "inputs": ["inputs/series/series_a.svg", "inputs/series/series_b.svg"],
  "svg": ["figures/a.svg", "figures/b.svg"],
  "png": ["preview/a.png", "preview/b.png"],
  "style": "config/style.json",
  "mapping": "config/assets.json",
  "fields": {"panels": "figures", "theme": "style_config", "icons": "asset_mapping"},
  "scale": 2,
  "absolute": false
}
```

`inputs` 相对输入根目录，`svg` 和 `png` 按输入顺序一一对应。只有不需要 PNG 时可用空数组。`fields` 左侧是任务字段，右侧可选 `figures`（含 svg 和可选 png 的对象列表）、`svg_files`、`png_files`、`style_config`、`asset_mapping`、`renderer_backend`、`status`。`absolute` 控制结果路径。额外内容按合同用 `extra` 传真实值。复杂嵌套按原始要求补齐工作区草稿，保存至输出目录后执行 `--check-only`，该模式会重建预览。

## 新增或替换

```sh
python3 -B scripts/run_series.py --input-dir /input --work-dir /app/work --output-dir /app/output \
  --reuse-config /app/work/confirmed/style_config.json \
  --assets-map /app/work/confirmed/asset_map.json --assets-dir /input/inputs/series
```

将配置与原始素材一起保存。映射以相对文件名和摘要引用素材，配置保留阶段、字体、连线及术语规则。新增图继承旧规则，替换时沿用同一目标文件名以更新实例统计。发生歧义时明确指定别名和图稿作用域。

## 限制

自动处理主要覆盖矩形、椭圆、圆和多边形构成的常见科研流程图。每个节点默认匹配一类素材，可有多个实例。复杂曲线路径节点、同一节点多种素材、非标准 CSS、外部字体、栅格中文字和任意自由布局需专项处理。生图必须由执行者调用运行环境的真实模型，详见 [模型工作流](references/image-gen-consistency.md)。
