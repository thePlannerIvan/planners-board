# Planners Board

[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-2563eb)](LICENSE)
[![Node](https://img.shields.io/badge/node-%3E%3D20-339933)](https://nodejs.org)
[![Python](https://img.shields.io/badge/python-%3E%3D3.9-3776ab)](https://www.python.org)

**把商业构想或逐页提案文案，变成浏览器里直接可点选、拖拽改字、一键换肤的矢量视觉画布——无论是单页架构图、信息图还是整套商业提案 Deck，都能在工作台实时看图共创，需要外发时再导出可编辑 PPTX 或矢量 PDF。**

> 作者：阿祖不看 TVC（小红书同名）· [demyth.info](https://demyth.info) · [Lawyif@163.com](mailto:Lawyif@163.com)

> **面向单页商业图与多页提案的通用商业视觉画布**：集可控 SVG 唯一真源画布、可换肤图表/架构图插槽、浏览器实时工作台与可编辑 PPTX / 矢量 PDF 导出于一体。

---

<p align="center">
  <a href="https://demyth.info/skills/#planners-board" title="点击观看 1080p 有声完整产品演示">
    <img src="https://demyth.info/skills/media/planners-board-preview-v1.webp?v=2" alt="Planners Board 产品交互演示：AI 时代的 PPT 工作台，大改交 AI，微调自己来" width="100%" />
  </a>
</p>

<p align="center">
  <em>AI 时代的 PPT 工作台：大改交 AI，微调自己来 · <a href="https://demyth.info/skills/#planners-board">观看 1080p 有声完整演示 ↗</a></em>
</p>

<p align="center">
  <img src="assets/showcase/board-workbench.png" alt="Planner's Board 实时可视化工作台" width="100%" />
</p>

<p align="center">
  <img src="assets/showcase/board-themes-3up.png" alt="三套内置主题同源换肤对照：editorial-wireframe / soft-bento / dark-cockpit" width="100%" />
</p>

## 一句话看懂：它帮你做什么

让 AI 直接写代码生成 PPT，最常遇到三件事：**每次改一个字就要整页重画**、**复杂流程图和统计图表总是歪斜重叠**、以及**换一套配色就得推倒重来**。

**Planners Board** 用“统一画布 + 浏览器实时工作台 + 自动插槽布线”解决了这三道坎：

```text
一句话需求 / 外部参考文档 / 已核查的逐页提案稿
  → 1. 自动确立版面结构，按需提取外部 PPTX / PDF 参考风格
  → 2. 绘制清晰矢量画布，并把复杂流程图与数据图表自动计算布局、绝不重叠
  → 3. 弹出高清看图自检并打开浏览器工作台：直接改字、拖移微调、框选批注、一键换肤
  → 4. 确认定稿后，按需导出原生可编辑 PPTX 与零字体替换的矢量 PDF
```

- **开箱自带 3 套极简商业主题，工作台一键即时换肤**：

| 主题 ID | 风格定位 | 视觉特征 |
| --- | --- | --- |
| `editorial-wireframe` | 框线印刷 | 直角细线、高留白秩序、单点朱红破局 |
| `soft-bento` | 柔润 Bento | 无描边浮岛、大圆角呼吸、冷雾底衬与钴蓝焦点 |
| `dark-cockpit` | 暗色座舱 | 深空曜黑阶梯、精密微框线、演播高对比焦点 |

- **浏览器工作台直接动手改（常用快捷键）**：

| 操作 / 快捷键 | 功能说明 |
| --- | --- |
| `V` | 切换到**选择模式**：单击选中元素，空白拖拽蓝框多选，`Shift+点击` 增减选区 |
| `M` | 切换到**空间批注模式**：连续框选或点选区域、附加参考图并写修改意见 |
| `Esc` | 取消批注弹窗并返回选择模式，或退出当前编辑态 |
| 拖拽 + 按住 `Alt` | 拖拽元素自动触发磁力对齐参考线；按住 `Alt` 临时屏蔽磁力吸附 |
| `方向键` / `Shift+方向键` | 以 1px（配合 `Shift` 为 10px）微调选中元素位置 |
| `Delete` / `Backspace` | 删除选中元素并自动登记 |
| `Cmd/Ctrl+Z` / `Cmd/Ctrl+Shift+Z` | 撤销 / 重做当前画布编辑 |
| `Cmd/Ctrl+F` | 打开查找与替换面板，快速定位并改字 |
| 双击文字 / 单击图片 | 双击文字原地改字自动保存；单击图片一键换图、裁切缩放与恢复历史版本 |

---

## 什么时候选我 vs 选别的 Skill

| 你的当下需求 | 用哪个 Skill | 分工 |
| --- | --- | --- |
| 画单页商业架构图、信息图、海报，或把定稿文案做成多页商业 Deck 并导出 PPTX / PDF | **本 Skill (`planners-board`)** | 专注矢量视觉编排、图表/架构图自动布局与看图返修工作台 |
| 还在从零讨论策略方向、排商业提案的主线故事线 | [`planners-proposal`](https://github.com/thePlannerIvan/planners-proposal) | 负责前置策略研讨与主线共创 |
| 已经有主线或资料，要先写出每页完整可见正文并完成独立事实核查 | [`planners-bypage`](https://github.com/thePlannerIvan/planners-bypage) | 负责逐页文案撰写与事实审计，定稿后直接交给我画图 |
| 只想让一份现成 HTML 报告或静态网页加上框选批注功能 | [`planners-review-core`](https://github.com/thePlannerIvan/planners-review-core) | 轻量化静态 HTML 空间批注，不建 PPTX 画布与矢量插槽 |

---

## 30 秒上手与安装

### 方式一：通用 Agent 平台（Claude Code / Codex / Antigravity / Cursor，零插件本地浏览器即用）

**安装提示词（直接发给你的 Agent）**：

```text
请帮我安装 planners-board Skill 及它的配套工具：使用 npx skills add 依次安装 planners-review-core、planners-fact-check 和 planners-board，并按 scripts/requirements.txt 安装 Python 依赖和 Playwright Chromium。
```

或自己手动在终端依次运行（需 Node.js 20+ 与 Python 3.9+）：

```bash
# 1. 安装必需配套底座与本 Skill
npx skills add https://github.com/thePlannerIvan/planners-review-core --skill planners-review-core -y
npx skills add https://github.com/thePlannerIvan/planners-fact-check --skill planners-fact-check -y
npx skills add https://github.com/thePlannerIvan/planners-board --skill planners-board -y

# 2. 在 planners-board 目录安装 Python 渲染/导出依赖与 Chromium
pip install -r scripts/requirements.txt
playwright install chromium
```

### 方式二：DSH（DeepSeek Harness 桌面端）用户（可选增强：原生右侧栏体验）

如果你使用 DeepSeek Harness（DSH），可以通过一键安装器 [Planners Form](https://github.com/thePlannerIvan/planners-form) 在设置页勾选安装 `planners-board`（自动一并勾选配套底座），并配合 [DSH Review Dock](https://github.com/thePlannerIvan/dsh-review-dock) 获得原生右侧栏审阅体验；没有 DSH 也不影响任何功能，工作台会自动在本地浏览器打开。

### 装完怎么对 AI 开口？（直接复制）

```text
用 $planners-board 帮我画一张 16:9 的「企业数据治理闭环架构图」，选用 soft-bento 主题，完成后打开工作台让我看图微调。
```

或者承接上游提案稿：

```text
用 $planners-board 接入当前项目 .planners/by-page.md 制作整套提案画布，先出初版并在浏览器工作台打开给我审阅，确认后再导出可编辑 PPTX。
```

---

<details>
<summary>开发者说明：CLI、架构细节、目录结构与测试（普通用户可忽略）</summary>

### 架构与机制细节

- **统一 `N >= 1` 无分支主线与唯一真源画布**：单页视觉图（`N = 1`）与多页提案（`N > 1`）共用 `slides/<page_key>.svg` 作为唯一矢量真源。
- **解耦主题与共享黄金版式，全令牌驱动插槽**：`assets/themes/` 仅存放纯视觉身份（`tokens.css`、`SPEC.md`、`manifest.json`），`assets/layouts/` 存放全库共享的主题无关骨架 SVG 与 `layouts.json`；内置 `diagram`（`elkjs`）与 `chart`（`Vega-Lite` 5 种预设）插槽全量消费 `tokens.css` 视觉造型语法（Surface Grammar）变量，工作台直接实时渲染矢量缩略图并支持零模型 `Instant Reskin`。
- **非对称双守卫与自由排版**：`Text Guard` 保护确认稿正文与工作台人工直改/删除不被覆盖，画布新增短引导词透明回显；`Asset Guard` 保护冻结图片资产，同时支持自由重排与重算布局坐标。
- **公共模组解析**：`scripts/lib/planners_modules.py` 按 `$PLANNERS_MODULES_HOME`、兄弟/分类目录、`~/.planners-modules` 与标准运行时技能目录（`~/.agents|~/.codex|~/.claude|~/.gemini/config/skills`）只读解析 `planners-review-core` 与 `planners-fact-check`（不自动克隆）。
- **核心术语与裁决**：词表见 [GLOSSARY.md](GLOSSARY.md)，架构决策记录见 `docs/adr/0001..0012.md`，后端名片见 [review-backend.json](review-backend.json)。

### 命令行工具（`python3 scripts/board.py <subcmd>`）

```bash
# 1. 初始化项目（N = 1 单页或 N > 1 受控逐页稿 / pages.json / 图片目录）
python3 scripts/board.py init /path/to/project --title "系统治理架构"
python3 scripts/board.py init /path/to/project --source /path/to/by-page.md

# 2. 列出/应用主题、提取外部参考（PPTX / PDF / 图片目录）或清零换肤巡检
python3 scripts/board.py theme list
python3 scripts/board.py theme apply /path/to/project --theme-id editorial-wireframe
python3 scripts/board.py theme extract /path/to/ref.pptx --project /path/to/project
python3 scripts/board.py theme audit-done /path/to/project --note "已完成换肤视觉巡检"

# 3. 编译 diagram / chart 插槽并注入页面
python3 scripts/board.py slot diagram --project /path/to/project --page p01 --spec /path/to/diagram.json
python3 scripts/board.py slot chart --project /path/to/project --page p01 --spec /path/to/chart.json

# 4. 原子入库、守卫与门禁校验及渲染 PNG/总览图
python3 scripts/board.py check /path/to/project --summary

# 5. 打开 Workbench 审阅（DSH 侧栏加 --surface-only）与处理反馈结项
python3 scripts/board.py review /path/to/project
python3 scripts/board.py resolve --root /path/to/project --task-id <id> --note "已落实批注"

# 6. 基于冻结快照导出可编辑 PPTX 与矢量 PDF
python3 scripts/board.py export /path/to/project --format both
```

### 目录结构

```text
planners-board/
├── SKILL.md
├── GLOSSARY.md
├── review-backend.json          # planners-board/1 后端发现名片
├── assets/
│   ├── themes/                  # 解耦 Theme（tokens.css / SPEC.md / manifest.json）
│   ├── layouts/                 # 全库共享 Golden Layout（layouts.json + 纯令牌 SVG）
│   └── workbench/               # Workbench 实时矢量前端与样式
├── references/                  # design_craft.md / slots.md / workflow.md
├── docs/                        # ADR 0001..0012 与迭代规范
├── scripts/
│   ├── board.py                 # 统一 CLI 入口
│   ├── requirements.txt         # Python 渲染与 PPTX/PDF 导出依赖
│   ├── slot_src/                # elkjs / Vega-Lite 单文件插槽源码与 bundle
│   └── test/                    # 核心、守卫、导出、卫生与浏览器测试
└── evals/                       # 行为回归用例
```

### 回归测试

```bash
BOARD_BROWSER_TESTS=1 python3 -B -m unittest discover -s scripts/test -v
```

</details>

---

## 品牌边界、开源协议与商业合作

- **许可协议**：以 [AGPL-3.0-only](LICENSE) 发布，可商业使用；修改版或通过网络提供的服务须公开对应源码。第三方开源核（如 `elkjs`、`Vega-Lite`）版权说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
- **署名与商标**：请保留 [NOTICE](NOTICE) 中的作者与来源信息；署名保留在 Skill 与审阅工作台，默认不写入客户最终 PPTX、导出 PDF/SVG 或 PNG。修改或衍生版本请标注 fork 且不得暗示官方背书，详见 [TRADEMARK.md](TRADEMARK.md)。
- **商业支持**：企业专属主题与模板体系定制、私有部署或闭源授权，请联系 `Lawyif@163.com` 或访问 [demyth.info](https://demyth.info)，详见 [COMMERCIAL.md](COMMERCIAL.md)。

## 相关项目

- [Planners Bypage](https://github.com/thePlannerIvan/planners-bypage) —— 上游逐页 PPT 正文、内容示意图与事实核查门禁
- [Planners Proposal](https://github.com/thePlannerIvan/planners-proposal) —— 商业提案策略与提案主线（Storyline）共创
- [Planners Review Core](https://github.com/thePlannerIvan/planners-review-core) —— 双宿主审阅底座
- [Planners Fact Check](https://github.com/thePlannerIvan/planners-fact-check) —— 来源台账与事实核查底座

## English Summary

Planners Board is a general commercial visual canvas system for single-page infographics, architecture diagrams, and multi-slide decks. Using controllable SVG canvases, themeable diagram/chart slots, and an interactive browser Workbench, it lets humans directly refine layouts and export editable PPTX or vector PDFs on demand.
