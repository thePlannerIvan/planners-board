# 视觉插槽与看图自检（Slots & Visual QA）

复杂拓扑连线与统计图表通过 `python3 "<B>/scripts/board.py" slot <diagram|chart>`（`<B>` 为 `planners-board` 根目录）编译为原生 SVG `<g>` 注入画布，兼具开源布局精度与主题同源换肤能力。

## 1. 极简 `Slot Spec` 示范

### `diagram` — `anchored` 模式（指定节点坐标 + 自动算边界交点与切线箭头）

```json
{
  "slot_id": "arch_anchored",
  "engine": "diagram",
  "mode": "anchored",
  "nodes": [
    {"id": "apex", "role": "apex", "shape": "ellipse", "cx": 960, "cy": 300, "w": 460, "h": 110, "label": "核心枢纽", "accent": true},
    {"id": "leaf", "role": "node", "shape": "pill", "cx": 960, "cy": 640, "w": 460, "h": 100, "label": "执行底座", "sublabel": "SVG 真源"}
  ],
  "edges": [
    {"from": "apex", "to": "leaf", "accent": true, "label": "策略下发"}
  ]
}
```

### `diagram` — `elk` 模式（全自动分层正交布线）

```json
{
  "slot_id": "flow_elk",
  "engine": "diagram",
  "mode": "elk",
  "direction": "RIGHT",
  "edgeRouting": "ORTHOGONAL",
  "box": {"x": 96, "y": 260, "width": 1728, "height": 640},
  "nodes": [
    {"id": "in", "role": "node", "label": "输入材料", "w": 260, "h": 110},
    {"id": "hub", "role": "hub", "label": "画布编译", "w": 280, "h": 120},
    {"id": "out", "role": "apex", "label": "Workbench 交付", "w": 280, "h": 110}
  ],
  "edges": [
    {"from": "in", "to": "hub", "label": "规整"},
    {"from": "hub", "to": "out", "label": "校验", "accent": true}
  ]
}
```

### `chart` — 5 类精选预设（Direct Labeling + 单色焦点 + `var(--token)`）

1. **`ranked-bar`**（排序对比条形图，支持可选 `verdictRail`）：

```json
{
  "slot_id": "impact_chart",
  "engine": "chart",
  "kind": "ranked-bar",
  "box": {"x": 96, "y": 270, "width": 1120, "height": 620},
  "unit": "%",
  "xTitle": "耗时占比 (%)",
  "xMax": 100,
  "highlight": "插槽编译 + Visual QA 微调",
  "data": [
    {"label": "手工算椭圆交点", "value": 82},
    {"label": "插槽编译 + Visual QA 微调", "value": 26, "highlight": true}
  ]
}
```

2. **`line`**（单/多系列趋势折线图，自动端点直标）：

```json
{
  "slot_id": "trend_line",
  "engine": "chart",
  "kind": "line",
  "box": {"x": 96, "y": 270, "width": 1120, "height": 620},
  "unit": "%",
  "yTitle": "活跃留存 (%)",
  "highlight": "新工作台",
  "data": [
    {"x": "Q1", "series": "旧版", "value": 38},
    {"x": "Q2", "series": "旧版", "value": 41},
    {"x": "Q1", "series": "新工作台", "value": 46},
    {"x": "Q2", "series": "新工作台", "value": 68}
  ]
}
```

3. **`stacked-bar`**（堆叠柱/占比柱，`normalized: true` 为 100% 占比）：

```json
{
  "slot_id": "mix_stacked",
  "engine": "chart",
  "kind": "stacked-bar",
  "normalized": true,
  "box": {"x": 96, "y": 260, "width": 1120, "height": 620},
  "highlight": "直客",
  "data": [
    {"category": "2024", "series": "代理", "value": 70},
    {"category": "2024", "series": "直客", "value": 30},
    {"category": "2025", "series": "代理", "value": 45},
    {"category": "2025", "series": "直客", "value": 55}
  ]
}
```

4. **`grouped-bar`**（多维分组对比柱状图）：

```json
{
  "slot_id": "cmp_grouped",
  "engine": "chart",
  "kind": "grouped-bar",
  "box": {"x": 96, "y": 260, "width": 1120, "height": 620},
  "unit": "%",
  "yTitle": "留存率 (%)",
  "highlight": "新方案",
  "data": [
    {"category": "30天", "series": "基准", "value": 41},
    {"category": "30天", "series": "新方案", "value": 68}
  ]
}
```

5. **`quadrant`**（2×2 战略散点象限图，自动十字分割线与四角标签）：

```json
{
  "slot_id": "matrix_quad",
  "engine": "chart",
  "kind": "quadrant",
  "box": {"x": 96, "y": 260, "width": 1120, "height": 620},
  "xTitle": "执行复杂度",
  "yTitle": "战略价值",
  "xMid": 50,
  "yMid": 50,
  "quadrantLabels": ["优先攻坚", "速赢杠杆", "低优观察", "长尾维护"],
  "data": [
    {"label": "即时换肤", "x": 78, "y": 86, "size": 32, "highlight": true},
    {"label": "手工微调", "x": 28, "y": 30, "size": 16}
  ]
}
```

## 2. 跨引擎换肤与保护机制

- **零重编换肤（`var(--token)`）**：插槽输出全部消费 `var(--surface)`、`var(--ink)`、`var(--line)`、`var(--accent)`、`var(--font-sans)` 等视觉造型语法（Surface Grammar）变量，箭头使用显式旋转 `<polygon>`（零 `<marker>` 与 `<filter>`）。切换模板主题 `tokens.css` 后，画布、架构图与图表同步完成跨引擎换肤。
- **哈希保护手改插槽（`data-slot-hash`）**：插槽包裹在 `<g data-slot-id="..." data-slot-engine="..." data-slot-hash="...">` 内；若工作台或手改微调了插槽内容，重编时因哈希差异会暂停覆写并提示确认，避免误清人工精修（确认覆盖时传入 `--force`）。
- **可读下限门禁（`LAYOUT_ASPECT_MISMATCH`）**：编译器按密度模式强制守住最小有效字号（`读 >= 12px`，`讲 >= 14px`）。遇到 `LAYOUT_ASPECT_MISMATCH` 时，按诊断中的缩放比与外接框提示切换 `direction`（如 `RIGHT` 改为 `DOWN`）、拆分层级或放大 `box`。

## 3. `Visual QA`（看图自检与微调）回路

1. 调用 `slot` 编译并注入目标页面后，运行 `check` 生成高清 PNG（多页同步生成总览拼图）。
2. 真实打开图片目检密度平衡、连线穿插与标签对齐。
3. 需要微调时优先调整 `Slot Spec` JSON 参数重编以保持可复现性；若属最终细节打磨，可直接微调生成的原生 SVG `<g>`，再跑 `check` 验收。
