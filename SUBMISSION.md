# 科研绘图·系列图的素材与风格统一（`scientific-figure-series-unifier` v2）提交说明

## 好任务

本 Skill 面向论文、技术报告与学术汇报中的**多图系列科研插图风格统一与素材复用任务**，围绕以下四类高频需求设计：

1. **多图视觉风格统一**：将同一研究中的多张异构 SVG 科研流程图、实验管线图或装置示意图（横版、纵版或混合版式）统一至同一套配色、节点描边、圆角半径、连线箭头与字体层级，严格遵循输入给定的显式视觉规范（包括受限色板与角色指定色），不以默认样式覆盖输入要求；
2. **指定对象与可复用素材落实**：依据输入给定的素材映射（兼容字典、列表、`asset_id` 嵌套及作用域限定等常见格式），将指定 SVG 素材按阶段、对象和精确数量注入各图，保留原始素材几何与来源摘要，并统一素材线宽与配色；
3. **跨图科学术语规范化与保真**：依据 `terms.csv` 完成别名到标准术语的替换（包含跨 `<tspan>` 拆分的词组），同时完整保留节点顺序、箭头流向、连接端点、受保护术语、实验条件、数值与单位；
4. **新增/替换与跨目录配置复用**：当系列图新增图稿、替换既有图稿或迁移至新工作目录时，直接复用导出的 `style_config.json` 与 `asset_map.json`，保持同类对象的画法、颜色、字体与图标绑定规则零漂移。

**典型输入与期望产出**：
- **典型输入**：`/input/case.json`（含 `case_id` 与本案例的 `output_contract`）、`task.md`、系列图稿（`.svg` 向量图或栅格图）、参考样式配置（如 `style.json`）、可选的素材映射（如 `assets_map.json`）与素材文件、可选的术语表（`terms.csv`），以及运行环境说明 `environment/resources.yaml`。
- **期望产出**：按本案例 `output_contract` 规定路径与命名生成的风格统一系列图稿（可编辑 `.svg` 及按需渲染的 `.png` 预览）、可跨目录复用的样式配置与素材映射文件（如 `style_config.json`、`asset_map.json`，以及生图工作流下的 `gen_spec.json`），以及包含正确 `case_id` 与全部必填字段的 `/app/output/result.json`。

**明确不处理的情况**：
- 不自行创造或篡改实验数据、科学结论、节点拓扑结构、箭头方向或未在术语表中授权改写的文字；
- 不在运行环境缺少生图模型能力或凭据时伪造模型调用记录，也不把提示词编译或 PNG 渲染冒充为生图模型调用；
- 不以主观装饰滤镜覆盖输入显式指定的色板、字体、圆角或线宽。

**为什么值得做**：多张科研配图常由不同成员或工具分别绘制，返修增补时极易出现色板漂移、字体混杂、图标漏放或条件错位。将“契约解析 → 原始语义锁定 → 确定性处理/锚定生图 → 真实渲染与独立验收 → 可迁移配置导出”封装为可复用 Skill，能把跨图一致性变成可验证、可审计、可增量延续的工程流程。

---

## 好作品

本 Skill 采用**“精简主入口 + 统一编排脚本 + 独立审计闭环”**的模块化设计，提交包全部为 UTF-8 纯文本（18 个文件，无二进制产物、无符号链接、无凭证），核心几何、映射、术语与校验逻辑仅依赖 Python 3.10+ 标准库，适配 Harbor / DeepSeek Harness 运行环境（`/skills/weekly-skill` 或 `/app/submission`）：

### 文件分工

- `SKILL.md`：精简主入口，含规范 YAML frontmatter、运行路径自适应发现、原始结构与素材需求前置核对、生图模型与矢量双轨规则、统一执行命令及核对修复闭环，降低长上下文下的指令漂移与模型请求开销。
- `scripts/run_series.py`：统一执行入口，串联 `inspect_case.py` → `unify_series.py` → `render_previews.py` → `result.json` 契约构建 → `verify_series.py` 终检。自动读取 `/input/case.json` 的 `case_id` 与 `output_contract`，支持通过 `--plan /app/work/plan.json` 适配任意输出目录、文件名、自定义字段名和路径风格，并支持手工修图后的 `--check-only` 重渲复核；诊断日志留在 `/app/work`，不污染 `/app/output`。
- `scripts/inspect_case.py`：输入勘察脚本，扫描 `/input/case.json`、`task.md`、`environment/resources.yaml` 与输入文件树，分离待处理系列图与可复用图标素材，提取每张图的 `viewBox`、横纵方向、节点与文本结构，并探测环境可用的渲染器与工具。
- `scripts/unify_series.py`：SVG 统一与素材复用核心引擎：
  - **严格样式保真**：解析扁平/嵌套 `style.json`，严格保留显式色板（如双色限制）与 `role_colors` 角色颜色，避免默认色板注入多余颜色或相邻阶段撞色；同步改写 `<style>` CSS、内联 `style` 与 XML 属性，按相对亮度保证文字可读性；
  - **健壮的节点与术语处理**：支持共用 `<g>` 分组多节点、嵌套 `translate`/`scale`/`matrix` 变换、无分组扁平 DOM；跨 `<tspan>` 合并识别并按单次扫描替换术语，保护科学符号、单位与未授权文字不产生重复词；
  - **精确素材注入与跨目录复用**：兼容字典、列表及 `asset_id` 嵌套映射，在 `<defs>` 中保留原始素材几何与 SHA-256 摘要，以 `<use>` 精确实例化到独立图层，导出的 `asset_map.json` 使用相对路径以便跨目录复用。
- `scripts/render_previews.py` 与 `scripts/browser_preview.js`：多后端预览渲染与真实布局测量。按 `browser`（本地无网络 Playwright/Chromium，仅解析静态 SVG 并剥离事件处理器）→ `cairosvg` → `rsvg-convert` → `resvg` → `inkscape` → `magick`/`convert` → `pillow-fallback` 自动选择最高保真后端；浏览器后端同步测量渲染后的实际文字字号、越界裁切、文字超出节点框、不可见元素及元素重叠，并如实记录所用后端。
- `scripts/verify_series.py`：独立交付验收脚本，直接从原始输入 SVG、原始素材映射、术语表、`case.json` 与最终产物交叉核对：
  - 保留画布尺寸方向、节点/连线几何与箭头标记、文本数量/锚点/内容；
  - 逐节点校验真实可见的 `<use>` 图标引用、来源摘要、几何指纹、画布边界、归属槽位、防重叠及精确数量（而非仅统计自定义标签）；
  - 完整解析 PNG 文件头、宽高比、CRC 校验与 `IDAT` 解压（有 Pillow 时进一步全图解码与空白图检测）；
  - 按 `output_contract` 校验 `case_id`、必填字段、字段类型、`additionalProperties` 约束及所引用交付文件的真实存在性与非空性。
- `scripts/build_gen_spec.py`：生图模型规格编译脚本，当任务要求调用环境提供的生图模型或存在栅格/待新绘插图时，将样式配置、素材绑定与术语锁编译为可复用的 `gen_spec.json`。
- `references/`（3 份规则手册）与 `templates/`（2 份 JSON Schema 与 1 份无预设成功态的 `result.template.json`）：沉淀映射转写、生图锚定与交付核对清单。

### 调用与复用方式

1. **首次处理**：按 `SKILL.md` 先读取 `/input/case.json`、`task.md` 并运行 `inspect_case.py` 核对原始结构；标准 SVG 案例直接运行 `python3 -B "$S/scripts/run_series.py"`，存在自定义目录或字段契约时配合 `--plan /app/work/plan.json` 运行。
2. **新增或替换图稿**：传入已确认配置执行 `run_series.py --reuse-config <style_config> --assets-map <asset_map> --assets-dir <素材目录>`，自动沿用原阶段配色、字体、连线与素材规则并更新实例统计。
3. **涉及生图模型时**：按 `references/image-gen-consistency.md` 真实调用运行环境提供的生图工具，以首张确认图与原始素材共同锚定后续图，并保持可编辑文字/矢量层可控。

---

## 好效果

> **说明**：官方隐藏测试案例与分项评分细则未公开，以下结果均来自本地基于公开数据集 `paper2arm-task-challenge-c6011c12-86d907f2@1` 的输入清单结构所重建的自建样例、边界样例、反例变异测试及独立案例，不代表官方隐藏测试成绩。

### 已完成的本地实际验证（Python 3.12.13 + Playwright Chromium / Pillow）

1. **原版回归与四组公开清单模拟（`checks/run_tests.py --render-png` 与 `checks/run_edge_tests.py`，共 8 项全部通过）**：
   - `01-01`（2 张横/纵异构 SVG + 嵌套 `style.json`）：版式方向、节点与文本数完整保留，字体收敛为 `DejaVu Sans`，0 错误 0 警告通过；
   - `01-02`（3 张系列 SVG + 扁平 `style.json` + 深色填充对比度）：三图统一为 `Arial`，深底文字自动切换为高对比度白色，0 错误通过；
   - `01-03`（2 张 SVG + `assets_map.json` + 3 个图标素材）：精确识别并统一 3 个素材，两张图均准确落地 `sample_tube=2, incubator=1, plate_reader=1` 并通过 PNG 预览与契约校验；
   - `01-04`（2 张 SVG + `terms.csv`）：完成 3 处别名规范化并完整保留 `PBS buffer`、`pH 7.4`、`37 °C`、`OD450` 等受保护术语，归一化后跨图同色；
   - `01-05`（增量新增 `series_c.svg`）：直接复用 `01-03` 导出的配置，自动沿用颜色与素材数量，三图联合校验 0 错误；
   - `01-06`（`build_gen_spec.py` 编译测试）：成功编译 2 张图的 `gen_spec.json`，保留样式条文、精确素材次数与受保护术语；
   - `edge-zh`（中文标签 + 无 `<g>` 扁平 DOM + 列表型素材映射）与 `negative-qa`（向成品注入错误字体与失效引用，准确拦截 4 项错误）均通过。

2. **旧版 10 类已复现缺陷反例拦截（`checks/mutations.py`，10/10 全部拦截）**：
   - 基于 `01-03` 合规基线（`baseline` 通过）构造 10 个错误反例：`extra_tube`（多放图标）、`missing_tube`（少放图标）、`wrong_icon`（替换错误图标引用）、`hidden_icons`（`opacity="0"` 隐藏图标）、`swapped_conditions`（调换实验条件文字）、`removed_arrow`（删除连线箭头）、`connector_style`（篡改连线颜色）、`wrong_case`（篡改 `case_id`）、`truncated_png`（截断损坏 PNG）、`wrong_font_size`（篡改字号）；
   - 新版 `verify_series.py` 全部 10 项准确拦截（旧版同类测试仅拦截 1/10）。

3. **边界、跨目录迁移与浏览器真实布局检查（`checks/advanced.py`，6 组场景 / 11 张预览全部通过）**：
   - 覆盖共用 `<g>` 多节点、嵌套 `translate + matrix` 缩放、严格双色色板（断言零第三色注入、圆角 `rx=0` 保留）、跨 `<tspan>` 术语替换无重复词、`asset_id` 嵌套映射、目录迁移新增图（`migrate`）、替换已有图（`replace`）、严格 `additionalProperties: false` 自定义嵌套 `output_contract` 以及 `--check-only` 复核；
   - 全部 11 张图通过本地 Playwright Chromium（`browser` 后端）真实渲染与布局测量（0 遮挡、0 越界、0 字号覆写），导出的 `theme.json` 与 `mapping.json` 均通过对应 JSON Schema 校验，并生成拼图 `checks/contact.png` 逐张目视核验。

4. **独立未参与开发案例端到端执行（`checks/independent`：`optics-dual-prism`）**：
   - 构造全新光学装置双图（横版 `beam_a.svg` + 纵版 `beam_b.svg`、中文标签、含 `532 nm` / `50 μm` 单位、`role_colors` 指定 `双棱镜` 颜色、外部目录 `assets/prism.svg` 每图 2 次、自定义 `panels`/`theme`/`icons` 契约且 `required_files` 显式列出 `result.json`）；
   - 通过 `run_series.py` 一键完成生成、`browser` 后端渲染与 `--check-only` 复核（0 错误 0 警告），并目视检查 `left.png` 与 `down.png` 确认 4 个不同阶段颜色区分清晰、`双棱镜` 双图标无遮挡、横纵方向与单位完整保留。

5. **提交包合规检查**：
   - `submission/` 目录共 18 个 UTF-8 文本文件，总大小约 190 KB（远低于 50 文件、单文件 500 KB、总计 2 MB 上限），已清理 `__pycache__`，不含图片/PDF/二进制文件、符号链接或任何凭证。

### 已知限制与失败边界

- 本地环境未配置外部远程生图模型 API，仅验证了 `build_gen_spec.py` 的规格编译流程，未在本地实际执行远端生图调用；在官方容器环境中，生图轨道的实际视觉还原度与栅格文字清晰度仍受容器内可用模型本身能力限制（已在 `references/image-gen-consistency.md` 约定文字不可靠时使用无字底图叠加可编辑矢量文字）。
- `run_series.py` 自动矢量处理主要覆盖以 `<rect>`/`<circle>`/`<ellipse>`/`<polygon>` 表达节点的常见科研流程图，且默认每个节点绑定一类素材；若遇到以复杂 `<path>` 表示节点、单节点混排多种不同素材、非标准 CSS 选择器或高度自由排版，需按 `SKILL.md` 指示在 `/app/work` 编写针对性转换脚本或手工微调后执行 `--check-only` 复核。
- 当运行环境既无 Playwright/Chromium 也无 `cairosvg`/`rsvg-convert`/`resvg`/`inkscape`/ImageMagick 时，`render_previews.py` 会回退至 `pillow-fallback` 仅提供基础图形近似预览，且不执行浏览器 DOM 级布局测量（报告中会如实标注 `backend: "pillow-fallback"`）。
