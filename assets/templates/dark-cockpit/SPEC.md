# 暗色座舱 · Dark Cockpit

- **风格领词**: 深空曜黑 · 高能荧光焦点 · 精密微框线 · 演播屏张力
- **空间与强调比例**: 深空暗底占 78%+，卡片内部留白 >= 22%；高亮度强调色（`--accent`）严格控制在 6% 以内作为唯一视觉灯塔。

## 审美边界（代码不可判定）
1. 暗底页面必须靠明度阶梯（`--bg` → `--surface` → `--surface-muted`）与极细微框线分层，严禁大面积亮色块刺眼。
2. 强调色仅承载 1 个核心数字或主枢纽徽章，绝不用于整段长正文。
3. 适合现场演播与高层战情展示（默认 `讲` 模式），单页文字量保持精炼高信噪比。
4. 保持冷峻工程精密感，避免霓虹发光滤镜或装饰性光晕。

## 正交黄金版式（Golden Layouts）
| layout_id | family | 适用场景 |
| --- | --- | --- |
| spotlight-manifesto | hero-manifesto | 暗底大字宣言、关键战情指标封面 |
| split-2to1-chart | asymmetric-split-chart | 左侧核心洞察 + 右侧高对比图表插槽 |
| architecture-flow | layered-topology | 引擎拓扑总线、全链路架构图 |
| consulting-ledger | multi-column-ledger | 战情分栏账本、里程碑与关键 KPI |
| polar-comparison | polar-contrast | 旧范式 vs 新座舱双极对照 |
| visual-evidence | annotated-evidence | 全画幅实景图证 + 暗色指标注脚 |
