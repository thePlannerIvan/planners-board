# 0009. 接入工作台设计令牌并解耦 intake 对 planners-note 的隐式依赖

- **Status**: accepted

## Context

`planners-board` 的 `Workbench` 壳层此前在构建期跨 Skill 读取 `planners-review-core` 的旧版 `dsh-tokens.css`（残留 146 处 `--dsw-*` 引用），同时存在实心橙色主按钮、彩色状态胶囊、闲置页绿色圆点（违背工作台设计系统 `DESIGN.md` 与 `Dot Scarcity`）、暗色模式下 base64 品牌印记失明以及 `transport.js` 强写 `data-ds-dark-theme` 与 DSH 浅色主题冲突的问题。

区域批注框选后弹出的命中提示区直接平铺底层 SVG 图元胶囊（`色块` / `线条` / `文字`），视觉杂乱且泄漏工程图元；多选悬浮条也保留旧式大蓝圆球与边框方块。

与此同时，`intake` 校验 `by-page.md` 旁路 `doc-assets/1` 清单时无条件调用 `planners-note`，而 `planners-board` 的公开依赖声明仅包含 `planners-review-core` 与 `planners-fact-check`，导致未安装 `planners-note` 的独立环境导入带图逐页稿直接报错。

## Decision

1. **自宿主 `workbench-tokens.css` 统一外壳，但保留三栏画布骨架与高可见度画布操作层**：在 `planners-board` 内托管一份由库级 `sync-tokens.mjs` 同步校验的 `workbench-tokens.css` 副本，彻底清零 `--dsw-*` 与大面积橙色/彩色装饰外壳；品牌印记改为内联 `<svg>` 适配明暗双色，删除前端强写暗色属性的补丁。同时明确采用渐进换肤边界（保留既有顶栏 + 工具条 + 底栏画布骨架与 DOM 契约），并将画布内部的选框、多选虚线、磁力吸附线与区域批注框/编号针作为 Layer-2 领域语义槽保留高辨识蓝/琥珀色，确保在深色座舱与纯白印刷两类 `Board / Canvas` 上均清晰易用；左侧缩略图选中态去除 `3px` 装饰竖条改用中性墨色边框，遵循微点节制原则（闲置已保存页不亮圆点，离线连接态改空心细环）。
2. **重构框选命中反馈与多选悬浮条**：区域批注浮卡顶部由「蓝底 + 多色图元胶囊堆」改为「单行静默语义摘要 + 可展开明细」，底部改写勾选文案同步去重收短，底层仍完整保留全部命中 `targets` 传给模型；多选悬浮条升级为深曜石紧凑浮条（去掉蓝色圆点胶囊并加暗底画布外轮廓护边）。
3. **内置 Python `doc-assets/1` 等价校验器实现零 `planners-note` 硬依赖**：导入 `by-page.md` 遇到旁路 `.assets.json` 时，若本地已安装 `planners-note` 则优先委托其 `validate-assets`，缺失时自动回落至内置 Python 校验器，严格对齐 `doc-assets/1` 全部 16 条错误码（含 frontmatter / 代码块 / 行内代码屏蔽、相对路径与 `realpath` 穿越阻断、SHA-256、字节数、`kind`、`anchors == []`、`alt` 及 `replaced_from_sha256` 血缘校验），绝不静默跳过。

## Considered Options

- **一次性重构整套三栏画布骨架为单顶栏 + 悬浮底条（暂缓）**：改造面大且涉及多处工作台操作习惯与 E2E 选择器变更，本轮优先低风险统一视觉令牌并解决具体痛点（框选 UI 与隐式依赖）。
- **把画布选框与吸附线也全改为纯黑白无彩色（否决）**：画布同时承载深黑座舱与纯白框线页面，现有蓝/琥珀操作层经实战验证极易辨识，强行去色反而降低直接操控效率。
- **将 `planners-note` 升级为 `planners-board` 的必选安装依赖（否决）**：仅导入上游 `by-page.md` 时才需要校验 `doc-assets/1`，强制要求独立画布用户额外安装 Markdown 编辑器违背最小依赖原则。

## Consequences

- `planners-board` 纳入库级 `workbench-tokens.css` 哈希守卫，不再在构建期依赖 `planners-review-core/assets/dsh-tokens.css`，同步移除 `THIRD_PARTY_NOTICES.md` 中的 DSH Design Tokens 声明。
- `planners-board` 只需配合 `planners-review-core` 与 `planners-fact-check` 即可完整导入上游 `by-page.md` 资产包；若未来 `doc-assets/1` 契约演进，需保持内置 Python 校验器与上游规范同步。
- 既有项目的 `Workbench` HTML 会因 `template_fingerprint()` 变化在下一次 `review` 时自动无痛重建，不破坏历史版本库与草稿。
