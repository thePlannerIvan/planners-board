---
name: planners-board
description: 商业视觉画布与可换肤图表/架构图插槽工具。用于从零制作单页商业图或承接逐页稿制作多页提案 Deck，在工作台实时改字、换肤，并按需导出可编辑 PPTX 或矢量 PDF。
---

# Planner's Board (`planners-board`)

> 来源：阿祖不看 TVC · [demyth.info](https://demyth.info) · `Lawyif@163.com`。署名保留在 Skill 与审阅工作台，不写入客户最终 PPTX、导出 PDF/SVG 或 PNG。

术语见 [GLOSSARY.md](GLOSSARY.md)，架构裁决见 `docs/adr/`。

## 目标与判据（OKR）

- **目标**：以标准 SVG 画布（`N >= 1`，默认 `1920×1080`）为唯一真源，按需挂载遵循视觉造型语法（Surface Grammar）的 `diagram` / `chart` 可换肤插槽，默认交付浏览器 **Workbench** 并按需导出可编辑 PPTX 或矢量 PDF。
- **核心边界**：受 `Text Guard` 与 `Asset Guard` 保护的确认文案与冻结图片保持原样；结构性文案编写与全面事实核查归属 `planners-bypage` 与 `planners-fact-check`。

## 工具（Tools）

`<B>` 为本 Skill 根目录；唯一入口 `python3 "<B>/scripts/board.py" <subcmd>`，参数与返回值以 `<subcmd> --help` 为唯一真源：

| 子命令 | 职责与调用时机（Seam） |
|---|---|
| `init` | 初始化 `N >= 1` 项目（`by-page.md` / `page_content.json` / Markdown / DOCX / 图片目录 / `--title`）及声明画幅。 |
| `state` / `get` | 读取页序、修订版、待办任务、`theme_visual_audit` 与 `session_lease`；`get` 读取单页源码与历史。 |
| `commit` / `add-page` / `delete-page` | 提交 `slides/<page_key>.svg` 变更，或增删画布页面（`add-page` 接入新页、`delete-page` 移除旧页）。 |
| `update-copy` / `sync-upstream` | `update-copy --confirmed-by-user` 原子锁定并更新确认基线文案；`sync-upstream` 在上游 `by-page.md` 复核后重绑基线。 |
| `asset` | `add` / `list` 登记项目新图、同步页绑定，并查询像素尺寸与安全 `slice` 框比例范围。 |
| `template` | `list` / `apply` / `extract` / `pack` / `verify` 管理视觉造型语法（Surface Grammar）主题、自动重编未手改插槽与黄金版式。 |
| `slot` | 编译 `diagram` / `chart` 视觉插槽 Spec 并注入画布（含 5 种统计图表预设，详见 [slots.md](references/slots.md)）。 |
| `check` | 原子提交 `slides/<page_key>.svg`、执行 `Text/Asset Guard` 与版面门禁校验并渲染 PNG；并行子代理加 `--lint-only` 只读预检。 |
| `review` / `wait` | `review` 打开或挂载 `Workbench`（DSH 传 `--surface-only`）；`wait` 持 `Session Lease` 阻塞等待任务/导出唤醒。 |
| `resolve` | 结项工作台反馈待办 `task_id`、绑定结果修订版并按需清零 `theme_visual_audit`。 |
| `export` | 仅在显式要求导出时基于冻结快照输出原生可编辑 PPTX 与 Chromium 矢量 PDF。 |

## 统一主线（`N >= 1` Non-linear Playbook）

单页商业图（`N = 1`）与多页提案（`N > 1`）共用同一条非分支主线；已有项目或返修任务先运行 `state` 定位并续接：

1. **接收与定调（`Intake & Deck Blueprint`）**：若用户文案尚未确认，先在对话中对齐拟上屏文本并**停顿等待用户确认**后再导入；就绪后按 [workflow.md](references/workflow.md) 运行 `init`（已确认稿件同步附 `--copy-confirmed` 与 `--mode 讲|读`），选定 `Theme` 并确立 `Deck Blueprint`。
   - **Completion Criteria**：项目已 `init` 或 `state` 恢复、拟上屏文案获用户确认、源图片全数登记、若提供视觉参考则已实际目检，且 `Deck Blueprint` 明确。
2. **画布与插槽制作（`Canvas & Visual Slots`）**：开画前必读 [design_craft.md](references/design_craft.md)（构图力学、双密度与 `var(--token)`），绘制拓扑或统计图表前必读 [slots.md](references/slots.md)。直接在 `slides/<page_key>.svg` 编排构图与令牌样式，复杂图表编写 `Slot Spec` 后用 `slot` 注入；受保护文案与冻结图片保持原样，发现疑似错别字或措辞隐患先在对话中向用户确认再改字。
   - **Completion Criteria**：`slides/<page_key>.svg` 已更新、全部插槽已编译注入且受保护正文与冻结图片完整无损。
3. **`check` 与看图自检（`Check & Visual QA`）**：运行 `check` 原子入库、执行双守卫与版面门禁校验并渲染高清 PNG（`N > 1` 同步输出总览拼图）；实际打开每张新增或修改页的单页 PNG 渲染图（多页同时查看总览拼图）执行 `Visual QA（看图自检与微调）`（优先调优 `Slot Spec` 参数重编，必要时微调局部 SVG）。
   - **Completion Criteria**：`check` 零门禁硬错误与零守卫阻断，所有改动页的单页 PNG 渲染图（及多页总览拼图）均已实际目检通过。
4. **交付 `Workbench`（默认终点）与唤醒**：待办经 `resolve` 结项后运行 `review` 打开或挂载 `Workbench`；无侧栏宿主随手在后台挂载 `wait` 等待唤醒（DSH 侧栏自动接管租约）。
   - **Completion Criteria**：待办 `task_id` 已 `resolve` 清零、`Workbench` 已打开或刷新交付，无侧栏宿主已挂起 `wait` 等待唤醒。

### 后续分支：换肤兜底、按需导出与偏好回流

- **审阅唤醒时的换肤兜底（`theme_visual_audit`）**：被工作台常规修改任务唤醒时，先用 `state` 核对 `Instant Reskin` 挂起的 `theme_visual_audit.pending`；若有，先跑 `check` 看总览图并逐张查看异常页单页 PNG 微调，最后随 `resolve` 清零。**Completion Criteria**：受换肤影响页面均已目检修清，`theme_visual_audit.pending` 已随 `resolve` 清零。
- **按需导出（`export`）**：仅在用户明确要求导出或工作台触发导出时运行 `export --format pptx|pdf|both` 输出原生可编辑 PPTX 或矢量 PDF。**Completion Criteria**：`export` 退出码为 `0`，目标 PPTX/PDF 文件与冻结 `snapshot.json` 均已落盘且校验无误。
- **完结后偏好回流**：项目收尾时按 [workflow.md](references/workflow.md) 将用户拍板确认的通用视觉偏好写回项目偏好记录（如 `.planners/preferences.md`），单模板边界写回对应模板 `SPEC.md`。**Completion Criteria**：仅经用户确认的偏好落入对应单一真源，项目与模板配置无冲突。
