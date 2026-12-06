# Planner's Board (`planners-board`)

面向商业提案、多页 Deck 与单页商业图（架构图、信息图、海报）的通用可视化画布工作台，以可控 SVG 画布为真源，按需挂载可换肤的组件引擎插槽并导出可编辑 PPTX 或矢量 PDF。

## Language

**Board / Canvas（画布）**:
承载单页或多页商业视觉作品的统一矢量空间（默认 `16:9`，支持任意画幅），是人机协作与按需导出的唯一真源。
_Avoid_: Slide File, SVG Draft

**Deck Blueprint（视觉节奏图）**:
开画前锁定的全套色阶、字阶与逐页「密度模式 × 视觉焦点 × 插槽选型」规划表，只管视觉编排、不改内容真源。
_Avoid_: Storyline, Content Outline

**Visual Slot（视觉插槽）**:
画布内由专用引擎按结构化参数生成的受控视觉区域，支持矢量（原生 SVG）与程序化静帧（参数化高清图）两类形态。
_Avoid_: Widget, Plugin Box, Raw Image

**Slot Spec（插槽规格）**:
驱动单个视觉插槽确定性重渲的结构化参数定义，使复杂图表、拓扑或 3D 视觉具备参数级可控性。
_Avoid_: Prompt, Render Config

**Slot Adapter（插槽转接器）**:
封装开源渲染内核的极薄无状态转换层，负责把 `Slot Spec` 与当前主题的 `Surface Grammar` 编译为兼容画布与导出的 SVG 片段或静帧资产。
_Avoid_: Custom Engine, Hardcoded Renderer

**Surface Grammar（造型语法）**:
声明在模板 `tokens.css` 中的视觉形态参数（框线、平面印刷、Bento 卡片或暗色座舱、圆角与描边等），供手写 SVG 与全部插槽转接器共同遵循，确保跨引擎视觉同源。
_Avoid_: Framework Default Theme, Hardcoded Chart Style

**Text Guard（文本守卫）**:
保护所有确认稿与人工直改文字不被静默篡改的硬守卫；模型发现错别字或措辞建议须先向人确认，绝不以排版为由自行改字。
_Avoid_: Coordinate Lock, Silent Copy-Edit

**Asset Guard（资产守卫）**:
保护用户在工作台直接替换或冻结的画布图片资产不被模型并发重写静默覆盖的硬守卫。
_Avoid_: Asset Overwrite, Unchecked Image Swap

**Workbench（视觉工作台）**:
保留完整浏览器端直接操控能力（选区、拖拽、吸附、缩放、原地改字、换图、空间批注、版本回溯）的持久交互面，是默认交付终点。
_Avoid_: Template Factory, Approval Gate

**Theme（主题）**:
模板包中跨页共享的视觉身份层，由声明 `Surface Grammar` 的令牌定义与简洁的风格领词说明书组成；在 `Workbench` 中切换 `Theme` 执行 `Instant Reskin`，区别于由模型重排空间结构的 `Golden Layout`。
_Avoid_: Master Slide, Style Sheet, Layout Switch

**Golden Layout（黄金版式）**:
遵循严格正交准入、不设死固定分类的代表性空间骨架；任何新创意版式皆可纳入，但须在信息拓扑上区别于已有版式。
_Avoid_: Fixed 8-Layout Menu, Redundant Primitive

**Visual Fallback（看图保底微调）**:
插槽编译渲染后模型必经的多模态目检回路：优先调整 `Slot Spec` 参数重编，必要时直接微调吐出的原生 SVG 片段。
_Avoid_: Blind Compile, Black-Box Output

**Instant Reskin（即时换肤）**:
在 `Workbench` 切换 `Theme` 时不唤醒模型、由确定性引擎直接同步整套画布造型与未手改 `Visual Slot` 并自动生成可回退版本快照的机制。
_Avoid_: Theme Task, Full Relayout, Live Preview Only

**Deferred Visual Audit（延迟视觉兜底）**:
每次 `Instant Reskin` 后在版本库静默挂起的待审查标记；界面不新增专属按钮或提示，待用户下次通过常规修改任务唤醒模型时由模型顺带看图巡检并微调异常页面。
_Avoid_: Auto-Wake on Theme Switch, Dedicated Audit Button

**Session Lease（会话租约）**:
单项目同时只绑定一个活跃对话监听器的排他租约机制，用于在非侧栏宿主（如 Antigravity）中将 `Workbench` 提交的任务自动唤醒回当前会话，并在新会话或侧栏接管时优雅退让。
_Avoid_: Global Daemon, Manual Polling, Shared Lock
