# 框线印刷 · Editorial Wireframe

- **风格领词**: 锐利直角 · 印刷细线 · 高留白秩序 · 单点朱红破局
- **空间与强调比例**: 画布外留白 >= 28%；主墨阶占 80%+，强调色（`--accent`）仅用于核心数字、结论标签与关键枢纽（<= 8% 面积）。

## 审美边界（代码不可判定）
1. 卡片与区块依赖明确线框与留白分隔，严禁添加阴影、渐变或圆角软化。
2. 同页最多一处高对比重色枢纽块（`--hub-bg`），避免多块争抢视线。
3. 标题区保持左对齐天际线节奏，正文行宽不超过画幅 62%。
4. 表格与账本优先用细横线分隔，而非满格粗框线。

## 正交黄金版式（Golden Layouts）
| layout_id | family | 适用场景 |
| --- | --- | --- |
| spotlight-manifesto | hero-manifesto | 封面、核心宣言、单页总纲 |
| split-2to1-chart | asymmetric-split-chart | 左侧结论论述 + 右侧图表插槽 |
| architecture-flow | layered-topology | 机制架构、分层流程与拓扑插槽 |
| consulting-ledger | multi-column-ledger | 三栏咨询账本、指标矩阵与动作清单 |
| polar-comparison | polar-contrast | 方案对照、现状 vs 终局张力对比 |
| visual-evidence | annotated-evidence | 核心图证主画幅 + 旁注证据条 |
