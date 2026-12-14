---
status: accepted
references: ./0002-text-guard-and-unlocked-layout-geometry.md, ./0004-lean-workbench-and-single-surface-templates.md
---

# 自宿主工作台设计令牌分层与零编辑器依赖的资产清单导入解耦

为让 `planners-board` 作为独立公开仓库既保持家族一致的工具外壳质感，又不引入跨仓构建耦合或多余的必选安装依赖，确立两项解耦裁决：

1. **自宿主 Layer-1 工作台外壳令牌 + Layer-2 高辨识画布操控语义色**：在仓内托管自包含的 `workbench-tokens.css` 副本（受库级发布`门禁（Gate）` SHA-256 零漂移核验），彻底移除构建期跨目录读取外部样式文件的历史依赖；工作台外壳严格遵循无彩冷灰 chrome、朱红唯一品牌印记与微点节制原则，同时将画布内部的选区框、多选虚线、磁力吸附线与空间批注锚点明确划归 Layer-2 领域语义槽保留高辨识对比色，确保在纯白框线与深黑座舱两类 `Board / Canvas` 上均清晰易操控。
2. **纯 Python 本地图片校验，彻底解除对 `planners-note` 的隐式依赖**：v1.3 初版曾内置等价 `doc-assets/1` 资产清单校验器以移除对 `planners-note` 的强耦合；随上游 `planners-bypage` v2.0 与 `Planners-note` v2.0 协同退役 `doc-assets/1`（`by-page.assets.json`）旁路清单后，`planners-board` 同步移除旁路清单校验与 `planners-note validate-assets` 探测，保留仓内纯 Python Markdown 非正文代码块屏蔽与目录内相对/符号链接路径边界工具，直接在归一化阶段对 `by-page.md` 引用的本地相对路径图片执行目录包含性、常规文件与非空字节硬校验。

## Considered Options

- **将画布选框与吸附辅助线也强行改为黑白灰无彩色（否决）**：画布需同时承载深色座舱与亮白纸面主题，无彩辅助线在同明度画布内容上会丧失可辨识度。
- **将 `planners-note` 列为 `planners-board` 的强制前置安装依赖（否决）**：单独使用 `planners-board` 制作商业海报或从普通文档建画布的用户并不需要安装 Markdown 协作编辑器，直接内置纯 Python 本地图片边界与非空校验更符合最小依赖边界。

## Consequences

- `planners-board` 仅需配合 `planners-review-core` 与 `planners-fact-check` 即可独立完成从上游 `by-page.md` 资产包校验导入到交互审阅与 PPTX/PDF 导出的全闭环。
