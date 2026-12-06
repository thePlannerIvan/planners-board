# 柔润 Bento · Soft Bento

- **风格领词**: 无框浮岛 · 大圆角呼吸 · 冷雾底衬 · 克制钴蓝焦点
- **空间与强调比例**: 卡片间保持 >= 24px 负空间沟槽；表面白与冷雾灰占 85%+，强调色（`--accent`）仅用于焦点指标与主行动标记（<= 10% 面积）。

## 审美边界（代码不可判定）
1. 卡片靠底色反差（`--surface` vs `--bg`）建立层级，默认无框线（以 `tokens.css` 为准），禁止重描边破坏呼吸感。
2. 维持轻盈块面节奏，单页 Bento 分区不超过 5 个主岛，避免碎格化。
3. 图标与数字胶囊居中对齐留足内边距，不贴边挤压文字。
4. 图表与拓扑节点沿用圆角与柔和底色，与外围浮岛视觉同源。

## 正交黄金版式（Golden Layouts）
| layout_id | family | 适用场景 |
| --- | --- | --- |
| spotlight-manifesto | hero-manifesto | 封面、核心宣言、单页总纲 |
| split-2to1-chart | asymmetric-split-chart | 左侧结论卡片 + 右侧图表插槽 |
| architecture-flow | layered-topology | 分层能力群岛与拓扑插槽 |
| consulting-ledger | multi-column-ledger | 多维 Bento 指标看板与支柱拆解 |
| polar-comparison | polar-contrast | 双岛对比、前后态收益落差 |
| visual-evidence | annotated-evidence | 大圆角图证主卡 + 侧边洞察胶囊 |
