# 原图与规则的对应

1. 先检查原图内部结构。区分背景、节点、标题、说明、箭头、供复用的定义和装饰。对照分组、稳定的 id、data-stage、完整标签与实际包围盒。相同序号不保证是同一阶段，换序时以科学含义为准。不同条件下名称相同的对象仍要保留各自数值。
2. 逐项比对输入与导出配置。未知字段需读懂后显式映射。可用字段包括 `palette.series_colors`、`palette.background`、`palette.stroke`、`palette.text`、`stage_colors`（标签到颜色）、`typography.font_family`、`typography.label_size`、`typography.title_size`、`typography.caption_size`、`geometry.stroke_width`、`geometry.corner_radius`、`connectors.stroke`、`connectors.stroke_width` 和 `icons.size`。按样式区分全局填色和逐角色填色。参考图仅提供视觉约束，不能抄入节点内容。如果样式要求所有文字同一字号，显式指定上述三种字号。若箭头样式有硬性规定，核对实际使用的 marker 起止方向、尺寸、路径及颜色。
3. 脚本接受如下素材映射，其他布局可在工作区转写后用 `--assets-map` 和 `--assets-dir` 指定。只按材料中真实语义映射别名。图名限定对应输入，数量默认按每个命中节点解释。若为全图总数，先拆解成具体的目标节点和数量。存在同名阶段时用唯一节点 ID 单独绑定。不同阶段可复用同一原始素材。检查每个目标位置的真实引用、透明度和边界。
   
```json
{"mappings":[{"stage":"Collect","aliases":["取样"],"file":"given.svg","count":2,"figures":["series_a.svg"],"placement":"top"}]}
```

4. 在配置和真实成品间建立对应。若合同规定另一组映射键，按要求导出，保留原图名称、阶段、素材原文件名、数量、规则与实际位置。即使无新增图标，仍应保留适用于下次的配色和字体规则，以及可复用的阶段身份。禁止凭空添加未要求的图标。
5. 术语表只有明确的源词与目标词才允许改字。转为 `alias,canonical` 两列，锁定词独占第二列。对跨 tspan 的词检查完整可见文本，保护上下标、单位、大小写、连字符和数字精度。若术语表只要求统一显示风格，则保持文字原样。
6. 版面紧张时优先利用节点内留白。先调整图标槽位，再调整对齐、行距和手工换行。不缩小到无法辨认，不删除箭头和标签。保持原始方向、连接端点和节点数量。若原图用 path 表示节点或图标，先手工确认其语义，勿让自动流程误判为连线。
