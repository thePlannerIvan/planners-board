# 商业画布构图工艺与门禁边界（Design Craft）

与皮肤解耦的商业构图力学、双密度调度、视觉件工艺，以及原生 PPTX 可编辑门禁与 `Visual QA` 边界。

## 1. 画幅节奏与唯一焦点

- **Canvas Aspect Balance**：默认 `1920×1080`（其他画幅按同比例留白缩放）。顶区 `y=60..240` 放 Kicker、动作标题与一句结论；主舞台 `y=260..900` 居中舒展核心内容；底区 `y=920..1020` 放来源脚标与页码（`data-role="chrome"`）。
- **Single Focal Gravity**：每页立住唯一主张（`One Claim per Canvas`）与唯一第一眼焦点——`Hero Metric` 巨数、占主舞台 `35%–55%` 的主图表/图证，或高对比枢纽卡——其余模块退居次级字阶与轻容器。
- **Style Leading Words 与克制层级**：自定义项目开画前在 `Deck Blueprint` 锁定 `3–5` 个 `Style Leading Words`。可见容器控制在 `2` 层以内，靠留白、发丝线或表面色阶分层，连续页面切换骨架保持节奏。

## 2. 动态双密度调度

同一套 Deck 按每页体量混排两类密度：

- **High-Density Consulting Ledger & Grid**：多维对比、架构拆解、参数矩阵与排期。采用无竖线水平数据表、发丝网格、`2:1` 图文拆分或战略屋；正文 `15–18px`（表头/图注 `12–14px`），靠列基线与表头明暗建立 3 秒扫读秩序。
- **Low-Density Spotlight & Manifesto**：封面、转场、追问与金句。采用大跨度字阶（`110–160px+` 主标题/巨数配 `18–22px` 短句）与 `50%–70%` 负空间聚焦主张。

## 3. 商业视觉件工艺卡

- **图表**：Direct Labeling 数值直标柱端/线端，仅 `var(--accent)` 高亮焦点项；轴刻度自动标 `data-role="axis-tick"`，外围结论卡用原生 SVG + `var(--token)` 编排。
- **数据表**：对比表头 + 水平细线分隔，数字列右对齐用 `var(--font-num)`，焦点行单点强调或轻底色凸显。
- **图片**：引用项目相对路径图（或 `data:` URI），完整展示用 `preserveAspectRatio="xMidYMid meet"`，裁切铺满用 `xMidYMid slice`；贴真图时移除 `<g data-slot="image-placeholder">` 占位组。

## 4. 令牌、原生 PPTX 门禁与 `Visual QA` 边界

- **Surface Grammar 令牌透传**：颜色、字体与造型统一引用 `var(--token)`（`--bg`、`--surface`、`--ink`、`--accent`、`--font-sans`、`--font-num`），每处 `<text>` 带显式 `fill`，所有变量均在 `:root` 或主题 `tokens.css` 定义（或附回退值）且具名中英文字体置顶；图标用原生 SVG 几何图形或等宽编号替代系统 Emoji。
- **DrawingML 可编辑红线与 `data-slot-export="image"`**：日常 `check` 守住普通元素的原生可编辑红线（合法 XML、具名首字体、合法字重、轴对齐 `translate`/`scale`、旋转 `<polygon>` 箭头），确保初稿即 100% PPTX 可编辑。局部复杂 `Visual Slot` 确需滤镜、遮罩或自由旋转时，仅对该插槽子树显式包裹 `<g data-slot-export="image">`：`check` 放行该子树 DrawingML 语法（安全、XML、路径与双守卫仍全程生效），`export --format pptx` 转为高清透明 PNG，外围标题与正文保持 100% 原生可编辑。
- **对比度与图片叠字 `Visual QA`**：`check` 执行线性化 WCAG 2.1（正文 `>= 4.5:1`，大字 `>= 24px` 或加粗 `>= 19px` 达 `>= 3.0:1`）；`data-role="chrome"` / `axis-tick` / `decorative` 豁免规则统一见 `workflow.md` §2。文字叠在 `<image>` 之上时降级为 `warning`，在 Chromium PNG `Visual QA` 目检可读性，按需补半透明暗幕（scrim）或调对比。
