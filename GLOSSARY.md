# Planner's Board (`planners-board`)

面向商业提案、多页 Deck 与单页商业图（架构图、信息图、海报）的通用可视化画布工作台，以可控 SVG 画布为唯一真源，按需挂载可换肤的视觉插槽并导出可编辑 PPTX 或矢量 PDF（与视频制作产线完全正交独立）。

## Language

**Board / Canvas（画布）**:
承载单页或多页商业视觉作品的统一矢量空间（默认 `16:9`，支持任意声明画幅），是人机协作与按需导出的唯一真源。
_Avoid_: Slide File, SVG Draft

**Deck Blueprint（视觉节奏图）**:
开画前锁定的全套色阶、字阶与逐页「密度模式 × 视觉焦点 × 插槽选型」规划表，只管视觉编排、不改内容真源。
_Avoid_: Storyline, Content Outline

**Visual Slot（视觉插槽）**:
画布内由专用引擎按结构化参数在声明区域边界内生成的受控视觉区域，支持原生矢量与显式声明图片降级两类导出形态。
_Avoid_: Widget, Plugin Box, Raw Image, 越界侧栏卡片

**Slot Spec（插槽规格）**:
驱动单个视觉插槽确定性重渲的结构化参数定义，使复杂图表、拓扑或程序化视觉具备参数级可控性。
_Avoid_: Prompt, Render Config

**Slot Adapter（插槽转接器）**:
封装开源渲染内核的极薄无状态转换层，负责把 `Slot Spec` 与当前主题的`视觉造型语法（Surface Grammar）`编译为兼容画布与导出的矢量片段或静帧资产。
_Avoid_: Custom Engine, Hardcoded Renderer

**视觉造型语法（Surface Grammar）**:
声明在 `Theme（主题）` 中的声明式视觉形态令牌体系（色彩、字体、圆角、描边与网格透明度等），供手写 SVG 与全部`Slot Adapter（插槽转接器）`直接消费，确保跨引擎视觉同源且新增主题无需改动内核。
_Avoid_: 单独简称 `surface`、审阅面、预扫结果、框架默认皮肤、硬编码样式

**Text Guard（文本守卫）**:
保护确认稿正文不被删改缩写、保护人工直改与显式删除不被覆盖复活的`守卫（Guard）`；画布超出底稿的新增短词客观回显，由提示词纪律与人工核验约束不编造新论断。
_Avoid_: 静默改字、以排版为由改写文案、反向改写底稿

**Asset Guard（资产守卫）**:
保护用户在工作台直接替换或冻结的画布图片资产不被模型并发重写静默覆盖的`守卫（Guard）`。
_Avoid_: Asset Overwrite, Unchecked Image Swap

**Workbench（视觉工作台）**:
保留完整浏览器端直接操控能力（选区、拖拽、吸附、缩放、原地改字、换图、空间批注、版本回溯）的持久交互面，是默认交付终点。
_Avoid_: Template Factory, Approval Gate

**Theme（主题）**:
独立于空间版式、跨页共享的视觉身份资产，由声明`视觉造型语法（Surface Grammar）`的完整令牌定义与简洁的`风格领词（Style Leading Words）`说明组成；在 `Workbench` 中切换 `Theme` 执行 `Instant Reskin`。
_Avoid_: Master Slide, Style Sheet, Layout Switch, 模板包

**Golden Layout（黄金版式）**:
与具体皮肤正交、全库共享的代表性空间骨架，按结构不重复准入、不设死固定分类；任何在信息拓扑上区别于既有版式的新创意骨架皆可纳入。
_Avoid_: 固定版式菜单、同质化重复版式、主题私有版式

**Visual QA（看图自检与微调）**:
画布或视觉插槽渲染完成后模型必经的多模态看图自检回路，核对排版、遮挡、对比度与空间比例并调优至符合出版标准。
_Avoid_: 盲编交付、报错降级、Visual Fallback

**Instant Reskin（即时换肤）**:
在 `Workbench` 切换 `Theme` 时不唤醒模型、由确定性引擎直接同步整套画布造型与未手改 `Visual Slot` 并自动生成可回退版本快照的机制。
_Avoid_: Theme Task, Full Relayout, Live Preview Only

**Deferred Visual Audit（延迟视觉兜底）**:
每次 `Instant Reskin` 后在版本库静默挂起的待审查标记；界面不新增专属按钮或提示，待模型看图巡检并微调异常页面后显式清零。
_Avoid_: Auto-Wake on Theme Switch, Dedicated Audit Button, 隐式误清

**Session Lease（会话租约）**:
单项目同时只绑定一个活跃对话监听器的排他归属凭证，用于在非侧栏宿主中将 `Workbench` 提交的任务自动唤醒回当前会话，并在新会话或侧栏接管时显式退让。
_Avoid_: Global Daemon, Manual Polling, Shared Lock

**门禁（Gate）**:
画布入库或交付导出前执行的确定性阻断检查（覆盖上游事实核查放行、XML 与资源完整性、PPTX 原生可编辑语法红线、线性化对比度以及 `Text/Asset Guard`），硬检查未通过即停止放行。
_Avoid_: 守卫、闸门、护栏、防线、围栏、软警告

**守卫（Guard）**:
保护已确认文案、人工手改资产或工作台基础令牌不被并发写回与跨仓漂移破坏的确定性规则约束（含 `Text Guard` 与 `Asset Guard`）。
_Avoid_: 门禁、闸门、护栏、防线、围栏、只读锁
