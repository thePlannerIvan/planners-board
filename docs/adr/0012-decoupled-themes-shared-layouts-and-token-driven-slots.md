---
status: accepted
references: ./0003-surface-grammar-tokens-for-cross-engine-styling.md, ./0004-lean-workbench-and-single-surface-templates.md, ./0006-instant-theme-reskin-and-deferred-visual-audit.md, ./0008-curated-chart-presets-over-raw-vegalite.md
---

# 彻底解耦 Theme 与共享 Golden Layout、全令牌驱动插槽并退役静态预览图与 `verdictRail`

早期 `surface-grammar-pack/1` 将皮肤令牌与空间骨架捆绑在同一主题目录下，导致全部 6 份主题无关的 `var(--token)` 骨架 SVG 在 3 个内置主题里被原样复制 3 遍、并衍生 18 张静态 `.jpg` 缩略图与 Playwright/PIL 缩略图管线；同时插槽编译器在 JS 内部硬编码了 14 处 `surfaceMode` 分支（致使已声明的 `editorial-flat` 实为废码、新增主题必须改代码），`chart.mjs` 还夹带了越出 `spec.box` 的右侧结论卡片 `verdictRail`，破坏了插槽空间边界与换肤脏哈希隔离。

因此按 **Thin Core, Rich Data** 原则完成主题、版式与插槽的三项解耦：

1. **`Theme（主题）` 与 `Golden Layout（黄金版式）` 物理分家**：
   - `assets/themes/<id>/` 仅存放纯视觉身份资产（`tokens.css`、`SPEC.md` 与哈希清册），CLI 正名为 `board.py theme list|apply|extract|pack|verify|audit-done`（保留对存量项目 `_internal/template_pack/` 的静默只读回退，同步升级库级 `validate_library.py` 门禁）。
   - `assets/layouts/` 作为全库唯一共享的纯声明式骨架目录（`layouts.json` + 主题无关 SVG），不为版式另造 CLI 子命令族，由 `theme verify` 与库级门禁一并守护完整性。
   - **退役 18 张静态 `previews/*.jpg` 及相关 Playwright/PIL 缩略图管线**：工作台直接将当前主题 `tokens.css` 注入共享 `assets/layouts/*.svg` 实时渲染矢量缩略图；同步将 `Deferred Visual Audit` 清零改为显式触发（`resolve --audit-done` 或 `theme audit-done`），避免被无关单页任务静默误清。
2. **全令牌驱动插槽，清零 `surfaceMode` 硬分支**：将柱圆角、网格透明度、节点描边与圆角、象限底色透明度等造型参数全部下沉为 `tokens.css` 声明式变量（带安全默认值兼容老主题），并真实接线 `--density-default`，从 `chart.mjs` 与 `diagram.mjs` 清零硬编码主题分支；同时将 `diagram.mjs` 样式契约收敛为清晰二维接口（`role` + `shape`），对未知或跨模式不支持的字段显式报错而非静默丢弃。
3. **硬退役图表插槽内嵌的 `verdictRail`**：图表 `Slot Adapter` 严格受限于 `spec.box` 内部数据可视化，绝不越界绘制页面级结论侧栏；侧栏与任意位置结论卡回归由模型使用原生 SVG 与统一令牌自由排版（经全库排查真实商业项目零引用）。

## Considered Options

- **继续在每个主题目录下冗余保存 `layouts/` 与静态 `previews/*.jpg`，对外保留 `template` 命令名（否决）**：新增一个皮肤或微调一个通用骨架都要三倍复制与重跑浏览器截图，且命令行 `template` 持续与 `Theme` / `Golden Layout` 术语打架。
- **为 `Golden Layout` 增设独立的 `board.py layout` 子命令族，或在 `chart.mjs` 内保留 `verdictRail` 兼容分支（否决）**：徒增 Agent 面对的 CLI 暴露面与内核历史垫片，违背极简契约与单一职责原则。

## Consequences

- 新增一套商业主题缩减为「写 `tokens.css` + `SPEC.md` 两个纯文本文件、零代码改动、零浏览器截图」；新增一套黄金版式只需向 `assets/layouts/` 放一份纯令牌 SVG 并登记一行 JSON；插槽编译结果严格可控且无隐式越界副作用。
