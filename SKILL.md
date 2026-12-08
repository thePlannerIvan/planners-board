---
name: planners-board
description: 商业视觉画布与可换肤图表/架构图插槽工具。用于从零制作单页商业图或承接逐页稿制作多页提案 Deck，在工作台实时改字、换肤，并按需导出可编辑 PPTX 或矢量 PDF。
---

# Planner's Board (`planners-board`)

> 来源：阿祖不看 TVC · [demyth.info](https://demyth.info) · `Lawyif@163.com`。署名保留在 Skill 与审阅工作台，不写入客户最终 PPTX、导出 PDF/SVG 或 PNG。

以标准 SVG 画布（`N >= 1`，默认 `1920×1080`）为唯一真源画布，按需挂载遵循视觉造型语法（Surface Grammar）的 `diagram` / `chart` 换肤插槽，默认交付浏览器 **Workbench** 并按需导出可编辑 PPTX 或矢量 PDF。术语见 [GLOSSARY.md](GLOSSARY.md)，架构裁决见 `docs/adr/`。

## 统一主线（`N >= 1` Non-linear Playbook）

单页商业图（`N = 1`）与多页提案（`N > 1`）共用同一条非分支主线；已有项目或返修任务直接运行 `state` 定位并续接：

1. **接收与定调（`Intake & Deck Blueprint`）**：运行 `init` 接入 `by-page.md`、`page_content.json`、Markdown/DOCX、图片目录或 `--title`；传入已定稿材料或已确认上屏文字时同步加 `--copy-confirmed`（及 `--mode 讲|读`）原样锁定，未确认稿件先对话对齐拟上屏文本再导入材料，随后选主题并确立 `Deck Blueprint`。
   - **Completion Criteria**：项目已 `init` 或 `state` 恢复、源图片全数登记、视觉参考已实看且 `Deck Blueprint` 明确。
2. **画布与插槽制作（`Canvas & Visual Slots`）**：直接在 `slides/<page_key>.svg` 编排构图与 `var(--token)` 样式，落实唯一焦点与双密度调度；复杂拓扑与统计图表编写 `Slot Spec` 后运行 `slot` 编译注入。排版时保持受保护文案与冻结图片原样，若发现疑似错别字或措辞隐患，先在对话中向用户提问确认再改字。
   - **Completion Criteria**：`slides/<page_key>.svg` 已更新、全部插槽已编译注入且受保护正文与冻结图片资产完整无损。
3. **`check` 与看图自检（`Check & Visual QA`）**：运行 `check` 自动原子入库修订版、执行 `Text Guard` / `Asset Guard`、SVG 规范校验并生成高清 PNG（`N > 1` 同步输出总览拼图）；真实打开渲染 PNG 目检后执行 `Visual QA（看图自检与微调）`（优先调优 `Slot Spec` 参数重编，必要时微调局部 SVG）。
   - **Completion Criteria**：`check` 零硬错误与零守卫阻断，最新渲染 PNG（及总览拼图）已实际目检通过。
4. **交付 `Workbench`（默认终点）与唤醒续接**：待办经 `resolve` 结项后运行 `review` 打开或挂载 `Workbench`；无侧栏宿主随手在后台挂载 `wait` 等待唤醒（DSH 侧栏自动接管租约）。若存在工作台 `Instant Reskin` 挂起的 `theme_visual_audit.pending`，在下次任务唤醒时先跑 `check` 看总览图微调再随 `resolve` 清零。仅在明确要求导出时运行 `export`；收尾确认的视觉规律按 [workflow.md](references/workflow.md) 写回项目偏好记录（如 `.planners/preferences.md`）或模板 `SPEC.md`。
   - **Completion Criteria**：待办 `task_id` 已 `resolve` 清零、`Workbench` 已打开或刷新交付，无侧栏宿主已挂起 `wait` 等待唤醒。

## 命令行工具（唯一入口：`python3 scripts/board.py <subcmd>`）

在 Skill 根目录运行，参数与返回值以 `<subcmd> --help` 为唯一真源：

| 子命令 | 职责与调用时机（Seam） |
|---|---|
| `init` | 初始化 `N >= 1` 项目（`by-page.md` / Markdown / DOCX / 图片目录 / `--title`）及声明画幅。 |
| `state` / `get` | 读取页序、修订版、待办任务、`theme_visual_audit` 与 `session_lease`；`get` 读取单页源码与历史。 |
| `commit` / `add-page` / `delete-page` | 提交 `slides/<page_key>.svg` 变更，或增删画布页面（`add-page` 接入新页、`delete-page` 移除旧页）。 |
| `update-copy` | 传 `--confirmed-by-user` 按用户明确授权原子更新确认基线文案，同时保留未改动工作台人工编辑。 |
| `asset` | `add` / `list` 登记项目新图、同步页绑定，并查询像素尺寸与安全 `slice` 框比例范围。 |
| `template` | `list` / `apply` / `extract` / `pack` / `verify` 管理视觉造型语法（Surface Grammar）主题、自动重编未手改插槽与黄金版式。 |
| `slot` | 编译 `diagram` / `chart` 视觉插槽 Spec 并注入画布（含 5 种统计图表预设，详见 `slots.md`）。 |
| `check` | 原子提交 `slides/<page_key>.svg`、执行 `Text/Asset Guard` 与规范校验并渲染 PNG；并行子代理加 `--lint-only` 只读预检。 |
| `review` / `wait` | `review` 打开或挂载 `Workbench`（DSH 传 `--surface-only`）；`wait` 持 `Session Lease` 阻塞等待任务/导出唤醒。 |
| `resolve` | 结项工作台反馈待办 `task_id`、绑定结果修订版并按需清零 `theme_visual_audit`。 |
| `export` | 仅在显式要求导出时基于冻结快照输出原生可编辑 PPTX 与 Chromium 矢量 PDF。 |

## 按需参考（Disclosed References）

- 构图力学、双密度调度、商业视觉件工艺与 `var(--token)` 规范 → [design_craft.md](references/design_craft.md)
- `diagram` / `chart` 极简 `Slot Spec` 范例、哈希保护手改插槽与 `Visual QA` 回路 → [slots.md](references/slots.md)
- `N >= 1` 多源接收、双守卫防篡改、模板提炼、按需导出与偏好回流 → [workflow.md](references/workflow.md)
