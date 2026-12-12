# 工作流、守卫与偏好回流（Workflow & Guards）

`<B>` 为 `planners-board` 根目录，命令统一通过 `python3 "<B>/scripts/board.py" <subcmd>` 调用。

## 1. 统一 `N >= 1` 接收与定调

- **单一入口与多源输入**：`python3 "<B>/scripts/board.py" init` 统一承接单页商业图（`N = 1`）与多页商业 Deck（`N > 1`），支持指定任意画幅（默认 `1920×1080`）：
  - **上游纯净文档逐页稿（`by-page.md`）**：自动经 `planners-fact-check` 的 `fact-check.mjs gate` 校验严格 `fact-audit/1.1.0`（含原始字节 SHA-256 一致性）与 `by-page.assets.json` 图片完整性，绑定受保护正文（`copy_confirmed: true`）与来源资产。上游 `by-page.md` 合法修订并重新通过 `planners-fact-check` 后，运行 `python3 "<B>/scripts/board.py" sync-upstream <project>` 同步重绑上游基线。
  - **直接材料 / 图片目录 / 一句话需求**：Markdown、DOCX、平铺图片目录或 `--title` 直接规整进 `page_content.json` 与 `source_assets.json`；多源复杂研究需先建立来源台账（Source Index）时委派 `planners-bypage`。
- **`Deck Blueprint` 视觉节奏与母版锁定**：开画前锁定风格领词（Style Leading Words）、整套主辅色阶、字阶与逐页「密度模式 × 视觉焦点 × 插槽选型」；多章节并行委派子代理前，先锁定重复页型（如幕序页、双栏对比页）的共用 `Golden Layout` 骨架；`N = 1` 自然收束为一句话定调（风格、焦点与插槽选型）。

## 2. 双守卫、资产生命周期与并行自检

工作视图直接落在 `slides/<page_key>.svg`；主控运行 `python3 "<B>/scripts/board.py" check` 会原子入库、校验双守卫并渲染 PNG 与总览图，多子代理并行作画阶段各自调用 `python3 "<B>/scripts/board.py" check --pages <k> --lint-only` 完成只读语法与双守卫预检。

- **`Text Guard` 与确认改字通路**：`data-role="chrome"` 专用于页码与页眉页脚角标，`data-role="axis-tick"` 专用于坐标轴数字与刻度；图表数据标签与架构说明文本受基线保护。若发现疑似错别字或经用户同意需增补图注/重写文案，在取得明确同意后运行 `python3 "<B>/scripts/board.py" update-copy --page <k> --confirmed-by-user` 原子更新基线（默认保留其余工作台手工改字）。
- **`Asset Guard` 与后置配图检查**：保护工作台最新替换并冻结的 `kind=image` 本地资产，防止回写覆盖用户换图；项目中途新增图片先经 `python3 "<B>/scripts/board.py" asset add <project> <file> --page <k>` 登记，并用 `python3 "<B>/scripts/board.py" asset list` 核对像素宽高与安全 `slice` 比例范围后再落框。
- **自由几何排版**：局部改版在原 `slides/<page_key>.svg` 上就地微调以自然保留人工拖拽位置；需要整页重排或切换骨架时直接重新计算干净坐标。

## 3. `Instant Reskin` 与轻量模板提炼

- **零模型即时换肤与 `Deferred Visual Audit`**：用户在工作台点击 `Theme` 时，前端直接执行 `Instant Reskin`（更新 `:root` 令牌、按旁存 `Slot Spec` 自动重编未手改插槽、保留用户手改过的插槽并自动入库可回退版本），同时静默在版本库挂起 `theme_visual_audit.pending`。模型下次被常规修改任务唤醒时，先看总览图并逐张检查异常页单页 PNG 微调，在 `resolve` 时清零该标记。
- **快速借鉴参考风格**：运行 `python3 "<B>/scripts/board.py" template extract` 从客户 PPTX、PDF 或图片目录一键抽出 `contact_sheet.png` 样张总览与真实色板/字阶事实，目检样张后即可开画。
- **模板三件套**：`tokens.css`（唯一视觉造型语法 Surface Grammar 真源）+ 精简 `SPEC.md`（<= 40 行风格领词、留白与强调比例及边界）+ 结构不重复准入的 `Golden Layout`（`layouts/*.svg`）。新创意版式只要在空间与信息拓扑上区别于已有版式即可通过 `template pack` / `template verify` 纳入；模板正式审阅直接复用主 `Workbench`。

## 4. `Workbench` 交付、`wait` 唤醒、按需导出与偏好回流

- **默认交付终点与 `Session Lease` 自动唤醒**：运行 `python3 "<B>/scripts/board.py" review` 打开本地 `Workbench` 后，在无侧栏宿主中挂起 `python3 "<B>/scripts/board.py" wait <project>`（自动绑定会话 ID 与 3 秒心跳租约），浏览器提交任务或触发导出后即刻自动唤醒当前对话；挂入 DSH 侧栏时由侧栏自动接管租约，使旧 `wait` 干净退让（`superseded`）。核对待办 `resolve` 清零后停下等待审阅。
- **按需双格式导出**：仅在用户明确要求导出或工作台触发导出时运行 `python3 "<B>/scripts/board.py" export --format pptx|pdf|both`。导出基于不可变冻结快照（`snapshot.json` + SHA-256 校验）：`pptx` 生成原生可编辑 DrawingML（超出原生表达边界的复杂插槽自动优雅降级为高清内嵌图，外围标题与结论保持可编辑）；`pdf` 由无头 Chromium 打印零字体替换矢量文档。
- **无冲突偏好回流**：项目收尾时根据用户在工作台的改字、调色与位置修正提炼候选视觉偏好并呈交用户拍板；用户明确确认后，项目级通用偏好写入项目偏好记录（如 `.planners/preferences.md`），单模板边界写入对应模板 `SPEC.md`，保持项目与模板两处单一真源。
