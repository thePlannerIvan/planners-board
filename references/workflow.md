# 工作流、非对称守卫与主题解耦（Workflow & Guards）

CLI：`python3 "<B>/scripts/board.py" <subcmd>`。

## 1. 严格声明式接收（`init`）与 `Deck Blueprint`

`init` 承接 `N >= 1`（默认 `1920×1080`，支持任意画幅），严格接受 4 类输入：

- **受控逐页稿（`by-page.md`）**：须含 `contract: planners-doc/2` 与 `doc: by-page`；自动经 `planners-fact-check` 验真同目录 `fact-audit.json`（`fact-audit/2.0.0` 字节 SHA-256 一致且零阻断），直接校验并归一化文中本地相对路径图片（目录内非空常规文件，零旁路清单），锁定 `copy_confirmed: true` 与源图；正文内联 `mermaid` 代码块由 `Text Guard` 自动排除基线比对并交由主题化 `Visual Slot` 重绘，页末 `>` 出处按语法规则自动排除标准 Callout（`> [!TYPE]`）。修订数字或事实限定时先经 `planners-fact-check` 复核上游稿，再跑 `sync-upstream <project>` 重绑基线并清理已删页。
- **结构化清单（`pages.json`）**：非空 `pages` 数组（必填 `title`，可选 `content`/`mode`/`chapter`/`notes`/`source_assets`/`copy_confirmed`），原样入库。散乱 Markdown/Brief 对齐页纲整理为 `pages.json`；Word（`.docx`）先调 `/docx` 解包正文、表格与图片再整理 `pages.json`；多源调研建来源台账与事实核查委派 `planners-bypage`。
- **平铺图片目录 / `--title`**：图集直接入库绑定初始页；`--title` 极速建单页。

**`Deck Blueprint`**：开画前锁定 `Style Leading Words`、色阶、字阶与逐页「密度 × 焦点 × 插槽」；并行委派前锁定重复页型共用 `Golden Layout`；`N = 1` 收束为一句话定调。

## 2. 非对称 `Text Guard`、`Asset Guard` 与并行预检

工作视图在 `slides/<page_key>.svg`；主控运行 `check` 原子入库、守卫/门禁校验并出高清 PNG 与总览图；并行子代理用 `check --pages <k> --lint-only` 只读预检。

- **非对称 `Text Guard`（账本叠加）**：
  - **硬阻断（`error`）**：① 保护工作台人工改字与显式删除（元素级锁；仅授权 `rewrite_elements` 被并发改写才报 `stale_task`，同页无关编辑可共存）；② 确认基线全部子句与数字须留在画布（叠加 `human_text_ledger`，底稿只读）。整页锁字由任务显式字段 `freeze_text: true` 触发。
  - **透明新增（`added_text`）与角色豁免**：`data-role="chrome"`（页码/角标）与 `data-role="axis-tick"`（轴刻度）同时豁免文本守卫与对比度；`data-role="decorative"`（纯视觉非基线装饰字）仅豁免对比度。其余新增文本以 `COPY_ADDED_TEXT` `warning` 客观回显，限于极短结构引导词（箭头动词、序号）并在交付答复中全量透明列出；疑似错别字或新增论断/数字须先获用户确认再执行 `update-copy --page <k> --confirmed-by-user`。
- **`Asset Guard` 与几何**：保护工作台替换冻结的本地图片与比例；中途加图先 `asset add <project> <file> --page <k>` 再 `asset list` 查尺寸与安全 `slice` 比例。局部改版就地微调保留人工坐标，整页重排直接重算坐标。

## 3. 解耦 `Theme`、共享 `Golden Layout` 与 `Instant Reskin`

- **物理分家与实时矢量画廊**：纯主题位于 `assets/themes/`（`tokens.css`、`SPEC.md`、`manifest.json`，`surface-grammar-theme/2`）；共享骨架位于 `assets/layouts/`（`assets/layouts/layouts.json` + 纯 `var(--token)` SVG，`golden-layouts/2`），工作台实时注入令牌渲染矢量缩略图。
- **`Instant Reskin` 与显式兜底**：切换 `Theme` 时前端直刷令牌、重编未手改插槽并挂起 `theme_visual_audit.pending`。巡检调优后显式跑 `resolve --audit-done`（随待办）或 `theme audit-done <project>`（独立对话）清零。
- **风格提取与主题打包**：外部 PPTX/PDF/图集跑 `theme extract <source> --project <project>` 得 `contact_sheet.png` 与色板字阶，目检后开画。新主题写 `tokens.css`（单值令牌）与 `SPEC.md`（<= 40 行，色值统一归 `tokens.css`），经 `theme pack` / `theme verify`（联检主题与共享骨架）入库；新通用骨架放入 `assets/layouts/` 并登记 `assets/layouts/layouts.json`。

## 4. `Workbench` 交付、`wait`、按需导出与偏好回流

- **交付与 `Session Lease`**：`resolve` 结项（缺省 `--result` 自动绑定各页头修订版）后 `review` 交付 `Workbench`；无侧栏宿主挂起 `wait <project>`（自动承接未确认待办/导出），DSH 侧栏打开时自动接管使旧 `wait` 退让（`superseded`）。
- **按需导出与偏好回流**：仅显式要求或工作台触发时运行 `export --format pptx|pdf|both`（基于冻结 `snapshot.json` + SHA-256 校验，上游 `by-page.md` 同步记录语义变化）。收尾按工作台净改动摘要（文字、字号、字重、颜色、位置与图框尺寸）提炼候选偏好呈交确认：通用偏好写 `.planners/preferences.md`，单主题边界写对应 `SPEC.md`。
