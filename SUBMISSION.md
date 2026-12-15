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

本 Skill 采用**“透明分步 Agent 工作流 + 纯标准库确定性工具带 + 并排目视校验 + 独立取证审计”**架构，全包 17 个纯 UTF-8 文本文件（无二进制、无缓存、无外部依赖），适配 Harbor / DeepSeek Harness 运行约定（`/skills/weekly-skill` 或 `/app/submission`）：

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
- `scripts/render_previews.py`：按 `cairosvg` → `rsvg-convert` → `resvg` → `inkscape` → ImageMagick → 升级版 `Pillow` 兜底渲染 PNG，写入标准 `tEXt` `svg_sha256` 溯源块，校验 PNG 文件头/CRC/zlib 完整性，并支持 `--contact-sheet` 生成并排对比拼图供目视审查。
- `scripts/build_gen_spec.py`：Track 2 栅格/生图模型规格编译器，输出锁定风格圣经、素材锚点数量与术语锁的 `gen_spec.json`。
- `scripts/verify_series.py`：独立自动质检器，核验实际 `<use>` 的 `href`/`xlink:href` 与忽略授权重着色的规范化素材几何指纹（不盲信外层 `data-asset-id`）、节点级有向连接图（起止节点与箭头方向，对等价路径写法与编号变化零误拦，歧义连接标出局部预览复核而不强行补线）、冻结 `stage_styles` 同对象颜色一致性、PNG 嵌入 `svg_sha256` 与实时分块像素对比（拦截错配旧预览），并输出结构化 `repair_actions`。
- `scripts/repair_series.py`：消费 `repair_actions` 执行定点手术修复（仅恢复错引用、补回缺失连线或翻转反向箭头，严守节点数/方向/科学文本零变更一票否决护栏），并从终稿 SVG 重渲染 PNG 与拼图。
- `references/`（3 份规则手册）与 `templates/`（3 份 JSON Schema 与结果模板）。

---

## 好效果

### 已完成的本地实际验证（含 v3 #161365 基线对照、四项破坏测试、零误拦变体、定向修复与盲验第三图）
1. **旧版 A（#161365，76.50 分）vs 候选版 B 同输入对照（基于 `adv01` 临时副本）**：
   - **四项破坏测试（断线 `M 230 170 L 305 170`、错 `<use>` 引用 `#asset-sample_tube → #asset-incubator` 且保持外层 `data-asset-id` 不变、箭头反向、保留错配旧 PNG）**：旧版 A 全部返回 `passed=true, errors=0, warnings=0`；候选版 B **4/4 全部检出并定位到图名、节点、期望/实得对象或连接方向**，同时识别错配旧 PNG。
   - **三项合法变体零误拦**：将连线改写为等价路径（`H` 水平命令与三次贝塞尔曲线 `C`）、对授权素材内部做合法重着色、更改阶段编号前缀（`Sample Prep → Step 3: Sample Prep`），候选版 B **0 误拦通过**。
   - **定向修复与重渲染闭环**：运行 `repair_series.py` 对断线、错引用、反向箭头三份错图分别执行定点修复并从终稿 SVG 重渲染 PNG 与拼图，复核 `verify_series.py` 全部回到 **0 错误**，节点数与科学文本 100% 未变更。
   - **盲验新增重排第三图（`series_c.svg`）**：仅读取前两张冻结的 `style_config.json` 与 `asset_map.json` 统一并重排节点顺序（`1. Plate Reader → 2. Sample Prep → 3. Incubation`），三图与拼图逐张目检一致；人为向 `series_c` 注入同对象变色、借错图标、箭头反向后全部被定位检出。
2. **既有基线与高难对抗回归保持 0 退步**：`01-01` 至 `01-06`、`ADV-01`/`ADV-02`/`ADV-03` 既有能力完整保留。

### 已知限制与未验证边界
- **生图路径声明**：纯 SVG 验证不能证明远程生图模型 API 路径已通过；本地环境未接入真实远程生图大模型 API，Track 2 仅验证了 `build_gen_spec.py` 规格编译与结构校验。若正式题面要求实际生图，须按容器可用工具真实调用并核对参考图与标签、保留真实调用证据。
- 本地 Windows 环境未安装 `cairosvg` / `rsvg-convert` / `resvg`，本地 PNG 预览与拼图实测走 `render_previews.py` 的 `pillow-fallback` 路径（不支持复杂 `<filter>` 滤镜）；在装有原生 SVG 渲染器的 Linux 评测环境中会自动优先切换原生后端。
- 若连线起止端无法可靠归属至两个不同阶段节点，工具仅在 `ambiguous_connector_reviews` 中给出局部包围盒供视觉复核，绝不强行补线。
