# 科研绘图·系列图的素材与风格统一（`scientific-figure-series-unifier`）提交说明

## 好任务

本 Skill 面向论文、技术报告与学术汇报中的**多图系列科研插图统一化与资产复用任务**，特别覆盖以下四类高频场景：
1. **系列图视觉风格统一**：将同一研究中的多张独立流程图、实验管线图或机理示意图（如 `series_a.svg`、`series_b.svg`、`series_c.svg`）统一到同一套配色方案、边框线宽、圆角半径、箭头样式与字体层级下；
2. **指定对象与图标素材复用**：依据 `assets_map.json` 等映射规则，将给定可复用图标素材（如 `sample_tube.svg`、`incubator.svg`、`plate_reader.svg`）按指定阶段、对象与精确数量注入整套图稿，并同步统一素材自身的配色与线宽；
3. **跨图科学术语规范与保护**：依据 `terms.csv` 完成别名到标准术语的精准归一化，同时锁死受保护的科学实体、数值与单位（如 `PBS buffer`、`pH 7.4`、`37 °C`、`OD450`）不被误改或遗漏；
4. **新增或替换图稿的增量复用**：当论文返修或实验扩展需要新增一张图或替换其中一张图时，直接复用已确认的 `style_config.json` 与 `asset_map.json`，确保新图与旧图在同类对象画法、配色、图标与字体上零漂移。

**典型输入与期望产出**：
- **典型输入**：`/input/case.json`（含 `case_id` 与 `output_contract`）、`task.md`、系列图稿（`.svg` 向量图稿或栅格图稿）、`style.json`、可选的 `assets_map.json` 及图标素材文件、可选的 `terms.csv`，以及运行环境说明 `environment/resources.yaml`。
- **期望产出**：实际生成的风格统一系列图稿（可编辑 `.svg` 及按契约要求的 `.png` 预览图）、可直接复用于新增/替换图稿的 `style_config.json` 与 `asset_map.json`（栅格生图轨道额外产出 `gen_spec.json`）、以及完整满足 `output_contract` 的 `/app/output/result.json`。

**明确不处理的情况**：
- 不自行捏造或改写科研实验结论、定量数据、节点拓扑结构或流程步骤；
- 不以主观“顶刊滤镜”或复杂 3D 装饰特效替代输入的显式样式规范与科学可读性；
- 不在缺乏运行环境生图模型凭据/配置时伪造外部生图调用或未执行的视觉检查。

**为什么值得做**：科研论文写作与组会汇报中，多张配图往往由不同作者、在不同时间或不同软件中绘制，手动逐张对齐配色、字体、圆角、箭头与图标耗时极高，且一旦增删单张图极易出现视觉割裂。将“契约解析 → 规则锁定 → 确定性统一/锚定生图 → 自动质检 → 配置持久化复用”固化为可复用 Skill，既能保住 100% 的科学内容准确性，又能把多图风格一致性变成可审计、可复用的工程流程。

---

## 好作品

本 Skill 采用**“清晰路由 + 纯标准库确定性工具链 + 闭环自检”**的模块化架构，全部文件为 UTF-8 纯文本，核心脚本零第三方依赖，适配 Harbor / DeepSeek Harness 运行环境（挂载路径 `/skills/weekly-skill` 或 `/app/submission`）：

### 文件分工
- `SKILL.md`：Skill 主入口，含规范 YAML frontmatter、运行路径自适应解析、硬性不变量声明、双轨路由决策树及 5 阶段执行命令。
- `scripts/inspect_case.py`（阶段 1 勘察）：一次扫描 `/input/case.json`、`task.md`、`environment/resources.yaml`、全部输入文件与历史复用配置，自动区分系列图 SVG 与可复用图标 SVG，提取各图 `viewBox`、横纵版式方向、流向、节点数、文本标签、已有字体/颜色，并探测当前容器可用的 PNG 渲染后端与生图能力。
- `scripts/unify_series.py`（Track 1 向量统一核心引擎）：
  - **多格式自适应解析**：兼容扁平与嵌套 `style.json`、字典/列表/嵌套结构 `assets_map.json`、别名映射/受保护列表/分类绑定 `terms.csv`；
  - **三层 SVG 样式统一**：同步处理 `<style>` CSS 规则、内联 `style="..."` 与 XML 属性，确保统一字体、颜色、线宽与圆角真正生效；
  - **语义角色与对比度保护**：保留开放连线/箭头的 `fill="none"`，按归一化阶段名跨图锁定一致配色，并基于相对亮度计算自动切换高对比度文字色（避免深底黑字）；
  - **非侵入式素材注入**：将图标素材风格对齐后存入 `<defs><g id="asset-...">`，以 `<use>` 按精确 `count` 实例化到独立 `unified-assets` 图层，结合节点内部文本位置自动选择 `top` / `left` / `above` 防重叠槽位，且不破坏原图 `<rect>` 节点计数与版式方向；
  - **增量配置导出与复用**：输出规范化 `style_config.json`（含 `stage_styles` 映射表）与 `asset_map.json`（含 `figure_instances`），新增/替换图稿时通过 `--reuse-config` 零漂移继承。
- `scripts/render_previews.py`（预览渲染与校验）：按 `cairosvg` → `rsvg-convert` → `resvg` → `inkscape` → ImageMagick → `Pillow` 兜底顺序自动选择最高保真渲染器，渲染后直接校验 PNG 文件头与 IHDR 宽高并如实回报所用后端。
- `scripts/build_gen_spec.py`（Track 2 栅格/生图模型编译）：当案例提供栅格输入或显式要求调用 `environment/resources.yaml` 中的生图模型时，将 `style.json`、`assets_map.json`、`terms.csv` 与布局锁编译为可复用的 `gen_spec.json`（统一 Style Bible、资产锚点数量、负面提示词与首图锚定传播协议）。
- `scripts/verify_series.py`（阶段 5 自动质检与契约审计）：围绕评分四大维度自动校验 XML 合法性、横纵方向与节点/文本数量零篡改、跨图字体/描边/阶段配色一致性、`<use>` 引用完整性、指定素材与精确数量、术语替换与保护、PNG 有效性及 `result.json` 对 `output_contract` 的覆盖率；失败时返回非零退出码并输出精准错误清单驱动修复闭环。
- `references/`（3 份规则手册）与 `templates/`（3 份 JSON Schema / 模板）：沉淀 SVG 样式层级与对比度规则、生图锚定协议及 `result.json` 契约清单，减少 Agent 在长上下文中的判断偏差。

### 如何调用与复用到新案例
1. 首次处理新系列图时，Agent 先执行 `inspect_case.py` 读取 `output_contract` 并自动判定 Track 1（SVG 向量统一）、Track 2（栅格/生图模型）或 Hybrid；
2. Track 1 执行 `unify_series.py` → `render_previews.py` → 写入 `result.json` → `verify_series.py` 自检通过；
3. 当同一系列后续新增或替换单张图稿时，只需对新图调用 `unify_series.py --reuse-config <style_config.json> --assets-map <asset_map.json>`，再对整套图运行 `verify_series.py`，即可自动沿用原有对象画法、配色、字体与素材映射。

---

## 好效果

### 已完成的本地实际验证（基于公开输入清单结构与自建综合测试集）
针对公开数据集 `paper2arm-task-challenge-c6011c12-86d907f2@1` 披露的 `01-01` 至 `01-04` 四组输入文件清单结构，并补充增量复用、中文扁平 DOM 与 Track 2 生图规格编译测试，在本地（Python 3.12.13 纯标准库环境，以及 `uv run --with pillow` PNG 预览渲染环境）实际运行了全部 **8 项端到端验证**：

1. **样例 `01-01`（2 张异构风格 SVG + 嵌套 `style.json`）**：输入包含横向 `series_a.svg`（混用 Times New Roman / Georgia / Courier New 与 `<style>` 覆写）和纵向 `series_b.svg`（无背景 `<rect>`、含内联 `style` 覆写）。统一后两图版式方向（横/纵）与节点数 100% 保留，字体全部收敛为 `DejaVu Sans`，描边统一为 `#2B5B84` / `1.8px`，同名阶段跨图配色完全一致，`verify_series.py`（含 `--require-png` 与 `output_contract` 校验）0 错误通过。
2. **样例 `01-02`（3 张系列 SVG + 扁平 `style.json` + 深色对比度测试）**：主色设为深蓝 `#1E3A5F`、字体 `Arial`，验证三图跨图一致、扁平字段自动解析，且深色节点文字自动切换为 `#FFFFFF` 保障可读性；`verify_series.py` 0 错误通过。
3. **样例 `01-03`（素材复用 + 精确数量控制）**：加载 `assets_map.json` 与 `sample_tube.svg`（要求 `count: 2`）、`incubator.svg`（`count: 1`）、`plate_reader.svg`（`count: 1`）。`inspect_case.py` 准确分离 2 张系列图与 3 个素材图标；`unify_series.py` 统一素材配色并注入两张图稿，实测每张图均准确生成 `sample_tube=2, incubator=1, plate_reader=1` 且零文本重叠；通过 `render_previews.py` 渲染 PNG 并人工检视确认图标清晰、布局整洁、`verify_series.py` 0 错误通过。
4. **样例 `01-04`（科学术语归一化与保护）**：通过 `terms.csv` 将 `series_b.svg` 中 3 处非标准别名（`Sample Preparation`、`Incub.`、`ELISA Reader`）精准替换为标准术语，同时完整保留 `PBS buffer`、`pH 7.4`、`37 °C`、`OD450` 等受保护术语，并使归一化后的阶段自动对齐 `series_a.svg` 同色规则；`verify_series.py` 0 错误通过。
5. **样例 `01-05`（增量新增图稿配置复用）**：直接复用 `01-03` 导出的 `style_config.json` 与 `asset_map.json` 处理新增图稿 `series_c.svg`（含复用阶段 `Sample Prep`、`Plate Reader` 及新阶段 `Data QC`，且含独立 `<polygon>` 箭头）。实测新图自动继承原有颜色与精确素材数量（`sample_tube=2, plate_reader=1`），`asset_map.json` 保留旧图 `figure_instances` 记录，三图联合 `verify_series.py` 0 错误通过。
6. **样例 `01-06`（Track 2 栅格/生图规格编译）**：验证 `build_gen_spec.py` 将 `style.json`、`assets_map.json`、`terms.csv` 与图稿描述编译为含完整 Style Bible、素材数量锁定、术语锁定与负面提示词的 `gen_spec.json`。
7. **边界测试 `edge-zh`（中文标签 + 扁平无 `<g>` SVG + 列表型 `assets_map.json`）**：验证中文别名先归一化为标准术语（`样品预处理` → `样本前处理`）再命中列表型素材映射并成功注入，无 `<g>` 分组包裹的扁平 SVG 仍能准确关联节点与文本。
8. **负向测试 `negative-qa`**：人为向输出 SVG 注入错误字体与失效 `<use>` 引用，`verify_series.py` 准确捕获全部 3 项错误并返回退出码 `1`。

### 已知限制与失败边界
- 本次未在本地调用真实远程生图大模型 API，仅验证了 Track 2 规格编译脚本（`build_gen_spec.py`）的输出结构；实际生图效果仍受评测容器 `environment/resources.yaml` 所提供生图模型本身的指令遵循与文字清晰度上限影响（已在协议中配置文字模糊时的混合矢量叠字兜底策略）。
- 本地测试环境未安装 `cairosvg` / `rsvg-convert`，本地 PNG 预览测试实际使用的是 `render_previews.py` 的 `pillow-fallback` 渲染路径；该兜底路径对常见科研流程图元素（圆角矩形、圆/椭圆、折线、箭头、`M/L/H/V/C/Q/A/Z` 路径、`<use>` 缩放平移及文本）表现良好，但不支持复杂 SVG `<filter>` 滤镜或任意仿射 `matrix(...)` 变换。在安装了 `cairosvg`、`rsvg-convert`、`resvg` 或 `inkscape` 的 Linux 评测环境中，脚本会自动优先调用原生高保真渲染器。
- 若输入 SVG 中某阶段节点既无可读文本标签也无 `id`/`data-stage` 语义标识，自动素材匹配可能发出警告，需要 Agent 按 `SKILL.md` 阶段 5 流程检查 DOM 后补充映射键或手工指定放置。
