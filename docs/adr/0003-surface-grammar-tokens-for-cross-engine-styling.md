# 0003. 用 `tokens.css` 视觉造型语法（Surface Grammar）统一手写 SVG 与跨引擎皮肤

- **Status**: accepted

## Context

旧模板体系把数值（色值/字号）散落在 `tokens.css`、`SPEC.md` 表格和 32 个旧版 `primitives/*.svg` 中，既容易出现空值与脱同步（如 `G-44`），又无法指导可插拔的第三方图表/拓扑引擎保持视觉风格统一（例如框线印刷、柔润 Bento 与暗色座舱之间的形态差异）。同时，硬性限定“8 类固定版式”会限制真实商业提案的版式创造力。

## Decision

确立极简三件套模板契约：
1. **`tokens.css` 升级为唯一的视觉造型语法（`Surface Grammar`）机器真源**：除基础色板（含成对对比约束如 `--accent` 与 `--accent-ink`）和具体置顶字体名外，显式声明 `--surface-mode`（`wireframe` | `editorial-flat` | `bento` | `dark-cockpit`）、`--radius`、`--stroke-width`、`--density-default` 等造型变量，同时供给模型手写 SVG 与所有 `Slot Adapter` 消费。
2. **`SPEC.md` 严格控制在 40 行以内**：借鉴风格领词机制，只写风格领词、空间留白/强调色比例、机器查不出的风格边界及版式选用表，不重复抄录 `tokens.css` 数值。
3. **开放式结构不重复准入的黄金版式（`Golden Layouts`）**：不设定死板固定分类，允许持续吸纳新创意版式，但准入标准严格——新增版式必须在空间与信息拓扑上区别于已有版式，防止同质化膨胀。

## Consequences

- 切换主题 `tokens.css` 时，手写主画布、拓扑图和统计图表会同步完成换肤（从线条、圆角到填充形态），消灭“拼凑感”和框架默认皮肤；
- 模板体积与认知负担大幅降低，同时保持版式进化的开放性。
