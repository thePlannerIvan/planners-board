---
status: accepted
references: ./0001-svg-ir-and-pluggable-visual-slots.md, ./0005-open-source-kernels-and-thin-slot-adapters.md
---

# Thin Core 门禁边界：保留物理与 PPTX 可编辑红线，退役土法几何估算与文档启发式拆页

随着真实项目演进，静态校验与文档导入层不断堆积局部补丁：静态校验内嵌了个人水印、特定 16:9 坐标区间、浅灰白名单、字宽估算与伪浏览器空间碰撞判断，却又因全局封堵 `<filter>` / `rotate()` 截断了 `ADR-0001` 设计的复杂插槽高清图降级通道；导入层则维护脆弱的 Markdown / DOCX 正则拆页与 Word XML 扁平化解析，频发静默丢前言与丢小节问题。与此同时，日常校验已每次经真实无头 Chromium 渲染高清 PNG 并要求多模态 `Visual QA`，且生态内已有专用 `/docx` Skill 可直接解包 Word。

因此确立 **Thin Core（薄内核不变式）与 Agent 灵活判断的清晰切分**：

1. **日常 `门禁（Gate）` 只守确定性不变式与 PPTX 原生可编辑红线**：
   - **安全与结构完整性**：合法 XML、禁止 `<script>` 与路径越界、无未定义 `var(--token)` 残留、本地图片存在且无拉伸失真、具名首字体（禁裸通用字体）。
   - **PPTX 原生可编辑语法红线留在日常 `check`**：继续拦截普通元素上的 `<filter>`、`<marker>`、`<mask>`、`rotate()` / `skew()` / `matrix()`、`textLength` 与非法字重，确保从第一稿起即 100% 保持 PowerPoint 原生可编辑属性，避免临近导出才大面积返工或被静默栅格化；仅对**显式声明 `data-slot-export="image"`** 的局部复杂插槽放行降级，并由图表插槽显式声明 `data-slot-export="native"`，从导出器内核移除硬编码引擎特例。
   - **去特例后的线性化 WCAG 2.1 对比度**：移除作者水印、浅色 `rgb >= 216` 暗底误判与写死色号白名单，补齐 `axis-tick` 豁免；当文字落在 `<image>` 背景之上时自动降级为 `warning` 交由 `Visual QA` 目检，不再盲猜白底硬阻断。
2. **彻底退役土法 Python 空间估算与风格禁令**：删除穿线猜测、容器溢出估算、手算文本重叠、绝对像素边距/字号下限与 Emoji 字符硬禁令；空间呼吸感、对齐与排版审美统一回归真实 Chromium PNG + `Visual QA` 与提示词约束。
3. **收窄导入为严格声明式契约，退役内置文档启发式拆页**：`init` 仅承接上游受控 `by-page.md`（保留 `fact-audit/2.0.0` 硬验真与文中本地相对路径图片目录边界及非空常规文件校验，随上游 v2.0 退役 `doc-assets/1` 旁路清单，并对齐代码块感知拆页、Callout 排除页末出处与 `Text Guard` 排除内联代码块）、标准结构化 `pages.json`、纯图片目录与 `--title`；彻底移除普通 Markdown 正则拆页与内置 `.docx` 解析，杂乱文档拆页交由 Agent 对齐页纲，Word 解包直接组合调用 `/docx`。

## Considered Options

- **将 PPTX 图形限制全移至 `export --format pptx` 阶段（否决）**：会导致日常创作期间混入大量不可转为 DrawingML 的图形，导出时要么集中报错返工、要么被静默栅格化，破坏用户对 PPTX 原生可编辑性的核心要求。
- **连同线性化 WCAG 对比度一并删除，或改为在 Python 内内置 `.docx` 轻量解包命令（否决）**：模型即便执行 `Visual QA` 仍易漏掉微弱低对比灰/黄字，保留去特例的线性化 WCAG 收益远大于维护成本；而 `.docx` 解包在生态内已有成熟 `/docx` Skill，内置重复轮子违背最小核心边界。

## Consequences

- `check_svg.py` 与 `intake.py` 大幅瘦身，彻底消除个人规则、平台字宽猜测与伪浏览器误报；日常创作既守住 PPTX 100% 原生可编辑底线，又真正打通显式 `data-slot-export="image"` 的局部降级出口。
