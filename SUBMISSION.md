# 科研绘图·系列图的素材与风格统一（`scientific-figure-series-unifier`）提交说明

## 好任务

本 Skill 面向论文、技术报告与学术汇报中的**多图系列科研插图统一化与资产复用任务**，覆盖四类高频核心场景：
1. **系列图视觉风格统一**：将同一研究中的多张异构科研流程图、实验管线图或机理示意图（含矩形、圆形、多边形及闭合 `<path>` 节点、大分组框/泳道、局部 CSS `<style>` 与 CSS3 命名色）统一到给定配色方案、描边线宽、圆角、箭头与字体层级下，同时不破坏原有科学含义、横纵版式、节点数与装饰元素；
2. **指定对象与图标素材复用**：依据 `assets_map.json` 将给定可复用图标素材（如 `sample_tube.svg`、`incubator.svg`、`plate_reader.svg`）按指定阶段、对象与精确数量（区分单节点数量 `per_node` 与整图配额 `per_figure`）注入整套图稿，清理旧占位图标并防止中英文标签与图标重叠；
3. **跨图科学术语规范与保护**：依据 `terms.csv` 实现跨 `<tspan>` 边界的别名到标准术语单遍替换，同时锁死受保护的科学实体、数值与单位（如 `PBS buffer`、`pH 7.4`、`37 °C`、`OD450`）不被误改或遗漏；
4. **新增或替换图稿的增量复用**：当返修或扩展实验需新增或替换其中一张图时，直接复用已确认的 `style_config.json` 与 `asset_map.json`，确保新图与旧图在同类对象画法、配色、图标与字体上零漂移。

**典型输入与期望产出**：
- **典型输入**：`/input/case.json`（含 `case_id` 与 `output_contract`）、`task.md`、系列图稿（`.svg` 向量图稿或栅格图稿）、`style.json`、可选的 `assets_map.json` 及图标素材文件、可选的 `terms.csv`，以及运行环境说明 `environment/resources.yaml`。
- **期望产出**：实际生成的风格统一系列图稿（可编辑 `.svg` 及按契约要求的 `.png` 预览图）、可直接复用于新增/替换图稿的 `style_config.json` 与 `asset_map.json`（生图轨道额外产出 `gen_spec.json`）、以及严格满足 `output_contract` 的 `/app/output/result.json`。

**明确不处理的情况**：
- 不自行捏造或改写科研实验结论、定量数值、节点拓扑或流程步骤；
- 不以主观“顶刊滤镜”或复杂 3D 特效覆盖输入给定的样式规范；
- 不在运行环境未配置生图模型时把提示词编译或 SVG 转 PNG 伪报为模型生图，也不伪造未执行的视觉检查。

**为什么值得做**：科研论文多张插图常由不同工具或不同阶段绘制，手动逐张对齐配色、字体、圆角、箭头、图标与术语耗时高，且增删单图时极易出现视觉割裂或遗漏。通过模块化确定性工具带 + 强制目视比对与独立取证质检，可在零破坏科学内容的前提下实现跨图一致与增量零漂移复用。

---

## 好作品

本 Skill 采用**“透明分步 Agent 工作流 + 纯标准库确定性工具带 + 并排目视校验 + 独立取证审计”**架构，全包 17 个纯 UTF-8 文本文件（无二进制、无缓存，核心统一工具使用标准库，PNG 需可用渲染器，拼图和非空白检查需 Pillow），适配 Harbor / DeepSeek Harness 运行约定（`/skills/weekly-skill` 或 `/app/submission`）：

### 文件分工与关键机制
- `SKILL.md`：Skill 主入口，含规范 YAML frontmatter、路径解析、硬性不变量、基于 `environment/resources.yaml` 的双轨路由，以及“勘察 → 统一 → 渲染并排拼图目检 → 按 `output_contract` 写 `result.json` → 自动质检修复”5 阶段流程。
- `scripts/svg_utils.py`（共享纯标准库底层模块）：
  - 完整 **148 色 W3C CSS3/SVG 标准命名色表** + `#rgb`/`#rrggbb` + `rgb()`/`rgba()` + `hsl()`/`hsla()` 解析；
  - 完整 **2D 仿射变换矩阵栈**（`matrix`/`translate`/`scale`/`rotate`/`skewX`/`skewY`）；
  - 精确 `<path>` 命令几何解析与包围盒计算，区分**闭合填充 `<path>` 阶段节点**与开放连线箭头；
  - **按 CSS 特异性顺序内联解析 `<style>`**：在修改任何节点前将所有元素继承的 CSS 计算样式落盘到内联 `style`，保证未指定的装饰图形保留原色而不会变黑；
  - **语义元素分级分类器**：准确区分画布背景、大分组容器/泳道框（浅底细框、不遮子图、不计入阶段节点、不挂阶段图标）、未标记手绘占位图标子组、小装饰元素、阶段节点与连线；
  - **规范化阶段键与双语别名索引**：自动剥离 `Step 1:` / `3.` / `步骤1：` 等序号前缀并拆解中英双语标签，保证跨图乱序或带编号的同一阶段锁定相同颜色与图标；
  - **中英文感知文本宽度与多行 `<tspan>` 包围盒估算**，防止中文宽标签与图标碰撞。
- `scripts/inspect_case.py`：阶段 1 勘察工具，分离系列图与素材图标，报告闭合 `<path>` 节点、分组容器、占位图标、样式、术语、`output_contract`、`environment/resources.yaml` 与可用渲染器。
- `scripts/unify_series.py`：Track 1 向量统一与素材复用引擎：
  - 单遍最长匹配跨 `<tspan>` 术语替换（受保护术语与替换项联合匹配，避免局部误改，写回 SVG 时不破坏 `<text>`/`<tspan>` 内部空白）；
  - 图标嵌入 `<defs>` 时自动为内部 `id` 加前缀并重写 `url(#...)`/`href="#..."`，消除跨图标 ID 冲突；
  - 区分 `per_node`（单节点数）与 `per_figure`（整图总配额跨匹配节点分配）双模式素材计数；
  - 支持 `--replace-existing-icons` 清理匹配阶段组内旧占位图标，支持 `--reuse-config` 零漂移增量新增/替换图稿（已锁定 `stage_styles` 保持不可变）。
- `scripts/render_previews.py`：按 `cairosvg` → `rsvg-convert` → `resvg` → `inkscape` → ImageMagick → 升级版 `Pillow` 兜底（支持 148 CSS3 色、2D 矩阵、`<style>`、闭合 `<path>`、多行 `<tspan>` 及中文字体自动探测）渲染 PNG，校验 PNG 文件头/CRC/zlib 完整性，并支持 `--contact-sheet` 生成并排对比拼图供目视审查。
- `scripts/build_gen_spec.py`：Track 2 栅格/生图模型规格编译器，输出锁定风格圣经、素材锚点数量与术语锁的 `gen_spec.json`。
- `scripts/verify_series.py`：独立自动质检器，核验 XML/ID 唯一性/引用完整性、横纵方向与节点/文本数保留、跨图字体/描边/规范阶段色一致、双模式精确素材计数、图标重叠/越界与压字预警、术语保护、PNG CRC/zlib/非空白检查、传入渲染报告时的 SVG 与 PNG 配对摘要及 `result.json` 对 `output_contract` 的逐字段校验。
- `references/`（3 份规则手册）与 `templates/`（3 份 JSON Schema 与结果模板）。

---

## 好效果

### 历史基线的本地验证（基于公开清单结构 + 对抗反例集 + 渲染目检）
针对公开数据集 `paper2arm-task-challenge-c6011c12-86d907f2@1` 的 `01-01` 至 `01-04` 清单结构及新增的 3 组高难对抗反例，在本地 Python 3.12.13（纯标准库 + `uv run --with pillow --with jsonschema` 渲染与 Schema 校验环境）实际跑通全部 **11 项端到端验证**，并逐张打开并排渲染拼图完成目视检查：

1. **基线回归 8 项全部 0 错误通过**：
   - `01-01`（2 图横竖异构 + 嵌套 `style.json`）、`01-02`（3 图 + 扁平 `style.json` + 深底 `#1E3A5F` 自动白字对比度）、`01-03`（`sample_tube×2` / `incubator×1` / `plate_reader×1` 精确数量与素材分离）、`01-04`（`terms.csv` 别名替换 + 受保护术语保留）、`01-05`（复用配置增量加入 `series_c.svg` 并保留旧图记录）、`01-06`（Track 2 `build_gen_spec.py` 编译）、`edge-zh`（中文扁平 DOM + 列表 `assets_map.json`）、`negative-qa`（注入 4 项故障全部准确拦截）。
2. **对抗反例 `ADV-01`（闭合 `<path>` + 大分组框 + CSS3 命名色 + 局部 `<style>` 装饰图形 + `translate`/`scale` 乱序重排）**：
   - 旧 73.50 分基线版失败 19 项（9 个 CSS3 命名色未解析、闭合 `<path>` 节点漏检漏素材、大分组容器被刷实色且计为节点、装饰圆/带被误改、多图标 `id="g1"` 冲突）；
   - 新版 **0 错误 0 警告通过**，JSON Schema 校验通过，并排渲染图目检确认：`Wet-Lab Preparation Zone` 容器呈浅灰细框不遮子图，右上角 `cornflowerblue` 装饰徽标保留原色未变黑，闭合 `<path>` 与 `<rect>` 跨图同色且图标精确。
3. **对抗反例 `ADV-02`（带序号前缀 + 跨 `<tspan>` 中英双语标签 + 受保护术语 + 无 `class="icon"` 手绘占位图标 + 单节点 vs 整图配额计数）**：
   - 旧基线版失败 7 项（跨 `<tspan>` 术语替换失效、旧手绘占位图标未删且被计为 2 个多余节点、带序号阶段与不带序号阶段配色错位、整图配额 2 支试管被误刷成 4 支）；
   - 新版 **0 错误 0 警告通过**，并排渲染图目检确认：`Step 1: 样品`+`预处理` 跨 `<tspan>` 精准替换为 `Step 1: 样本前处理`，`PBS 缓冲液` 与 `pH 7.4` 原样保留，旧手绘占位图彻底清理无双图标，逆序图 B 两个 `样本前处理` 节点按 `count_scope="per_figure"` 各分得 1 支（整图共 2 支），中文字体清晰无压字。
4. **对抗反例 `ADV-03`（复用 `ADV-01` 输出配置增量加入含闭合 `<path>` 与带编号阶段 `Step 1: Sample Prep` 的 `series_c.svg`）**：
   - 旧基线版失败 3 项；新版 **0 错误 0 警告通过**，旧 `stage_styles` 逐字节无漂移，新增图闭合 `<path>` 自动继承 `#F0F8FF` 与 `sample_tube×2`，新阶段 `Data QC` 自动分配未用色 `#E6E6FA`，三图联合 `verify_series.py` 0 错误通过。

### 已知限制与未验证边界
- 本地环境未接入真实远程生图大模型 API，Track 2 仅验证了 `build_gen_spec.py` 规格编译与结构校验；实际生图质量取决于评测容器 `environment/resources.yaml` 提供的具体生图模型能力。
- 本地 Windows 环境未安装 `cairosvg` / `rsvg-convert` / `resvg`，本地 PNG 预览与拼图实测走的是 `render_previews.py` 的升级版 `pillow-fallback` 路径；该兜底路径遇到无法还原的自定义标记或缺少中文字体时会告警，需核对原图。它不支持复杂 SVG `<filter>` 滤镜或虚线描边渲染（SVG 源码中 `stroke-dasharray` 完整保留），在装有原生 SVG 渲染器的 Linux 评测环境中会自动优先切换原生后端。
- 若输入 SVG 的阶段节点既无文本标签也无任何 `id`/`data-stage` 语义属性，自动素材映射会输出告警，需 Agent 检查 DOM 并在工作区补充显式别名映射后重跑。
