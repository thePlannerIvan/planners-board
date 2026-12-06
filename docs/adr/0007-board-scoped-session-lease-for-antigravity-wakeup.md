# 0007. 在 planners-board 内聚单项目会话租约与后台唤醒监听

- **Status**: accepted

## Context

在 DSH 侧栏宿主下，`Workbench` 通过 `postMessage` 通道 `review.wake` 直接唤醒当前对话；但在 Antigravity 等无侧栏宿主下，工作台运行于本地 HTTP 宿主，点击「修改本页」或「提交整套修改」仅落盘待办任务而无法自动唤醒对话，协作体验割裂。`planners-doc-workbench` 已通过 `doc-wait` 与单文档会话租约在 Antigravity 跑通后台自动唤醒。

## Decision

1. **在 `planners-board` 内聚实现 `wait` 监听与 `Session Lease`**：在统一 CLI 新增 `wait` 子命令，后台非 daemon 挂载监听项目待办任务与导出唤醒；默认绑定当前会话标识（如 `ANTIGRAVITY_CONVERSATION_ID`）与随机 `bind_token`，每 3 秒心跳续租，捕获新任务后向 stdout 输出结构化 JSON 并以退出码 `0` 结束，触发 Antigravity 自动唤醒对话。
2. **排他接管与双宿主零冲突**：新会话监听或 DSH 侧栏打开（`--surface-only`）自动接管项目租约，使旧监听检测到 `superseded` 后干净退出，避免串台与僵尸监听；工作台顶栏仅展示极简连接状态点（已连接对话短号 / 离线降级提示）。
3. **暂不下沉至 `planners-review-core`**：将租约与监听协议封闭在 `planners-board` 内，避免改动公共底座而波及旧版 `planners-ppt-hell` 与其他审阅面，待出现第三个同需求工作台时再统一抽象。

## Considered Options

- 直接修改 `planners-review-core` 公共底座把会话租约与唤醒下沉为全栈通用契约（改动面大，需联动回归多个既有 Skill 与审阅宿主）；
- 维持本地宿主不唤醒，继续由人切回对话手动告知模型（打断工作台共创流）。

## Consequences

- Antigravity 与 DSH 侧栏在「修改本页 / 提交整套修改 / 导出唤醒」上获得对等体验，且与 `planners-doc-workbench` 保持心智一致；
- 代价是 `planners-board` 需维护一份轻量本地租约状态与心跳/接管单测。
