---
status: accepted
references: ./0003-surface-grammar-tokens-for-cross-engine-styling.md, ./0005-open-source-kernels-and-thin-slot-adapters.md
---

# 图表插槽坚持精选窄预设接口而非暴露裸 Vega-Lite 语法

`chart` 插槽底层虽已封装完整 `Vega-Lite` 内核，但在支持排名条形、折线、堆叠柱、分组柱与四象限散点等商业提案图表时，面临「直接向模型开放原始 Vega-Lite JSON 逃生口」与「坚持高杠杆窄预设接口」的接口深度取舍。

决定**坚持窄预设接口（Deep Module Interface）**，不向调用方暴露裸 Vega-Lite 语法：转接器对外仅暴露精简业务数据与五类核心商业图型预设，将主题`视觉造型语法（Surface Grammar）`令牌绑定、直接数据标签（Direct Labeling）、坐标轴刻度免文本守卫标记、中文字宽留白以及最小可读字号门禁全部深藏于模块实现内部；长尾非标创意图形仍交由模型原生 SVG 绘制。

## Considered Options

- **向模型直接暴露原始 Vega-Lite JSON 规格（否决）**：浅模块接口迫使模型每次手写上百行底层配置，极易漏标 `Text Guard` 豁免属性、漏绑主题变量或触发中文标签截断，导致框架默认丑皮肤回潮与输出高方差。

## Consequences

- 模型仅凭十余行高层 `Slot Spec` 即可稳定生成符合出版规范、自动通过 `Text Guard` 与可读性`门禁（Gate）`的商业图表。
