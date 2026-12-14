# 视觉插槽规格与看图自检（Slots & Visual QA）

入口：`python3 "<B>/scripts/board.py" slot <diagram|chart>`。编译器严格校验键名，未知或跨模式/跨类型字段直接报 `INVALID_SLOT_SPEC` 并返回允许键清单。

## 1. `diagram` 字段参考（双轴样式）

- **公共顶层**：`slot_id`, `engine`（`"diagram"`）, `mode`（`"anchored"` 默认 | `"elk"`）, `density`（`"读"` | `"讲"`，默认 `--density-default`）, `canvas`（`{width, height}`）, `nodes`, `edges`。
- **节点双轴（跨主题保真）**：`role` 控语义层级（`"node"` 默认 | `"hub"` | `"accent"` | `"muted"`）；`shape` 控几何形态（`"rect"` 默认 | `"pill"` | `"ellipse"` | `"circle"`）；通用键 `id`（必填）, `label`, `sublabel`, `labelSize`, `subSize`, `w`, `h`, `accent`, `dashed`。

| 域 | `mode="anchored"`（中心坐标 + 切线箭头） | `mode="elk"`（`elkjs` 自动分层布线） |
|---|---|---|
| 顶层 | `annotations`（`[{text, x, y, size?, anchor?, accent?, halo?}]`） | `box`（按画幅等比默认）, `direction`（`RIGHT\|LEFT\|DOWN\|UP`）, `edgeRouting`（`ORTHOGONAL\|POLYLINE\|SPLINES`）, `nodeSpacing`, `layerSpacing` |
| 节点 | `cx`, `cy`, `w`, `h`（均必填数值） | `w?`, `h?`, `maxTextWidth?` |
| 连线 | `from`, `to`, `label`, `labelSize`, `accent`, `dashed`, `gap`, `fromAnchor`/`toAnchor`（`auto\|top\|bottom\|left\|right`）, `bidirectional`, `curve`（`{cx1?, cy1?, cx2?, cy2?, offsetX?}`）, `labelX`, `labelY`, `labelDx`, `labelDy`, `labelAnchor`（`start\|middle\|end`） | `from`, `to`, `label`, `labelSize`, `accent`, `dashed` |

## 2. `chart` 字段参考（5 类精选预设）

- **公共顶层**：`slot_id`, `engine`（`"chart"`）, `kind`（5 选 1，默认 `"ranked-bar"`）, `density`（默认 `--density-default`）, `box`（按当前画幅等比默认）, `canvas`, `data`, `xTitle`, `tickFontSize`, `titleFontSize`, `valueFontSize`, `highlight`（单值或数组；全预设同步支持行内 `highlight: true`）。
- **插槽边界**：输出自带 `data-slot-export="native"` 且严格收束在 `spec.box` 内；结论卡/侧栏用外围原生 SVG + `var(--token)` 自由编排。

| `kind` | 顶层专属键 | `data[]` 行键 |
|---|---|---|
| `ranked-bar` | `unit`, `xMax`, `labelFontSize`, `labelLimit` | `label`, `value`, `highlight?` |
| `line` | `unit`, `yTitle`, `yMin`, `yMax`, `xType`（`quantitative\|temporal\|ordinal`）, `xFormat`, `seriesName`, `seriesHighlight`, `rightPadding`（自动按中文字宽预留） | `x\|label\|period\|date\|t`, `value`, `series\|category\|group?`, `highlight?` |
| `stacked-bar` | `unit`, `yTitle`, `yMax`, `labelFontSize`, `normalized`（`true` 占比柱） | `category\|label\|x`, `series\|categoryGroup\|group?`, `value`, `highlight?` |
| `grouped-bar` | `unit`, `yTitle`, `yMax`, `labelFontSize` | `category\|label\|x`, `series\|categoryGroup\|group?`, `value`, `highlight?` |
| `quadrant` | `yTitle`, `xMin`, `xMax`, `yMin`, `yMax`, `xMid`, `yMid`, `quadFontSize`, `quadrantLabels`（`{tl, tr, bl, br}` 或视觉序 `[tl, tr, bl, br]`） | `label`, `x`, `y`, `size?`, `highlight?` |

## 3. 最小 `Slot Spec` 示范

`diagram`（`anchored` / `elk`）：

```json
{"slot_id":"arch1","engine":"diagram","mode":"anchored","nodes":[
{"id":"core","role":"hub","shape":"ellipse","cx":960,"cy":300,"w":460,"h":110,"label":"核心枢纽"},
{"id":"leaf","role":"node","shape":"pill","cx":960,"cy":640,"w":460,"h":100,"label":"执行底座","sublabel":"SVG 真源","accent":true}],
"edges":[{"from":"core","to":"leaf","accent":true,"label":"下发"}]}
```

```json
{"slot_id":"flow1","engine":"diagram","mode":"elk","direction":"RIGHT","edgeRouting":"ORTHOGONAL",
"box":{"x":96,"y":260,"width":1728,"height":640},"nodes":[
{"id":"in","role":"muted","label":"输入","w":260,"h":110},
{"id":"hub","role":"hub","label":"画布编译","w":280,"h":120},
{"id":"out","role":"accent","label":"Workbench","w":280,"h":110}],
"edges":[{"from":"in","to":"hub","label":"规整"},{"from":"hub","to":"out","label":"校验","accent":true}]}
```

`chart`（5 类预设）：

```json
{"slot_id":"bar1","engine":"chart","kind":"ranked-bar","box":{"x":96,"y":270,"width":1120,"height":620},
"unit":"%","xTitle":"耗时 (%)","xMax":100,"highlight":"插槽编译",
"data":[{"label":"手工布线","value":82},{"label":"插槽编译","value":26,"highlight":true}]}
```

```json
{"slot_id":"line1","engine":"chart","kind":"line","unit":"%","yTitle":"留存 (%)","highlight":"新版",
"data":[{"x":"Q1","series":"旧版","value":38},{"x":"Q2","series":"旧版","value":41},
{"x":"Q1","series":"新版","value":46},{"x":"Q2","series":"新版","value":68}]}
```

```json
{"slot_id":"stk1","engine":"chart","kind":"stacked-bar","normalized":true,"highlight":"直客",
"data":[{"category":"2024","series":"代理","value":70},{"category":"2024","series":"直客","value":30},
{"category":"2025","series":"代理","value":45},{"category":"2025","series":"直客","value":55}]}
```

```json
{"slot_id":"grp1","engine":"chart","kind":"grouped-bar","unit":"%","yTitle":"留存 (%)","highlight":"新方案",
"data":[{"category":"30天","series":"基准","value":41},{"category":"30天","series":"新方案","value":68}]}
```

```json
{"slot_id":"quad1","engine":"chart","kind":"quadrant","box":{"x":96,"y":260,"width":1120,"height":620},
"xTitle":"复杂度","yTitle":"价值","xMid":50,"yMid":50,
"quadrantLabels":{"tl":"速赢杠杆","tr":"优先攻坚","bl":"低优观察","br":"长尾维护"},
"data":[{"label":"即时换肤","x":28,"y":86,"size":32,"highlight":true},{"label":"手工微调","x":74,"y":30,"size":16}]}
```

## 4. 全令牌换肤、保护机制与 `Visual QA`

- **全令牌驱动（`var(--token)`）**：造型参数消费 `--bar-radius`、`--grid-opacity`、`--node-radius`、`--node-stroke-width`、`--quadrant-tint-opacity`、`--density-default`，箭头用旋转 `<polygon>`，换肤即跨引擎生效。
- **脏哈希（`data-slot-hash`）与可读下限（`LAYOUT_ASPECT_MISMATCH`）**：插槽包在 `<g data-slot-id data-slot-engine data-slot-hash>`，手改插槽重编时暂停覆写，确认覆盖传 `--force`；字号守住 `读 >= 12px` / `讲 >= 14px`，触限时切 `direction`、拆分层级或放大 `box`。
- **`Visual QA` 回路**：`slot` 注入 -> `check` 出高清 PNG（多页出总览图）-> 目检密度、连线与标签 -> 优先调 `Slot Spec` 重编，终版润色再微调局部 SVG 并重跑 `check`。
