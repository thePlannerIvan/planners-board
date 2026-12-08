# 0008. 图表插槽坚持窄预设接口而非暴露裸 Vega-Lite 语法

- **Status**: accepted

## Context

`chart` 插槽底层已打包完整 Vega-Lite 内核，但目前转接器仅暴露 `ranked-bar` 与 `line`。面对咨询提案常见的堆叠柱、分组对比柱、2×2 散点象限图，存在「直接暴露原始 Vega-Lite JSON」与「持续扩充精选窄预设」两条路线。

## Decision

坚持**窄预设接口**，不向模型暴露裸 Vega-Lite JSON 逃生口；在现有 `ranked-bar` 与 `line` 基础上优先补齐 `stacked-bar`、`grouped-bar`、`quadrant` 三类高频商业图表，凑齐 5 种核心商业图型，长尾非标图表仍由模型手写 SVG 承接。

## Considered Options

- 直接暴露原始 Vega-Lite JSON（模型需手写 80–120 行 spec，极易漏配 `var(--token)` 视觉造型语法（Surface Grammar）、`Direct Labeling`、`data-role="axis-tick"` 文本守卫标记、中文 `PingFang SC` 字宽预留与 `LAYOUT_ASPECT_MISMATCH` 可读下限，导致框架默认皮肤回潮与高方差）。

## Consequences

- 模型只需 10–15 行极简 `Slot Spec` 即可稳定产出出版级、自动通过 `Text Guard` 与可读性门禁的商业图表；
- 代价是每新增一类高频统计图需在极薄转接器里补一个受控预设分支。
