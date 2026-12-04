# RF 作业 UI 能力补齐 执行方案

> **版本**：v0.4 | **日期**：2026-12-04 | **状态**：待评审
>
> **上游规格**：[2026-12-03-rf-work-ui-spec.md](../specs/2026-12-03-rf-work-ui-spec.md)（v0.10）
>
> **范围**：`/m` 路由（RF 手持作业）前端增量 + 一个轻量遥测端点。

---

## 0. 基础能力确认（已取证）

| 能力 | 现状 | 证据 |
|---|---|---|
| 登录 | 已有：全局登录 + httpOnly cookie；`/m` 路由挂 `permission: 'task:read'`，无权限进不去 | [mobile.js#L10-L19](file:///d:/filework/excel-to-diagram/src/router/modules/mobile.js#L10-L19)、[authStore.js](file:///d:/filework/excel-to-diagram/src/stores/authStore.js) |
| 权限 | 已有：路由级 `task:read`；候选池与可见性由服务端 `_visible(role_apps / actor_roles / data_source)` 过滤，前端不另建权限位 | [task_board_api.py#L331-L332](file:///d:/filework/excel-to-diagram/meta/api/task_board_api.py#L331-L332)、[task_inbox.py#L164](file:///d:/filework/excel-to-diagram/meta/core/task_inbox.py#L164) |
| 任务队列 | 已有：服务端 `task-board`（pool / mine / exceptions）+ `claim`；“我的”= 已领/进行中 + 直接指派；RF 列表为手动刷新（无自动轮询），终态后不自动抢下一单 | [task_board_api.py#L182-L199](file:///d:/filework/excel-to-diagram/meta/api/task_board_api.py#L182-L199)、[MobileTaskList.vue](file:///d:/filework/excel-to-diagram/src/views/mobile/MobileTaskList.vue) |
| Launchpad | 无独立图标首页；`/m` 即作业入口（三视图：可抢池 / 我的 / 待人工处理），等价 launchpad | [MobileTaskList.vue#L20-L23](file:///d:/filework/excel-to-diagram/src/views/mobile/MobileTaskList.vue#L20-L23)、[wmsTaskAdapter.js](file:///d:/filework/excel-to-diagram/src/adapters/work/wmsTaskAdapter.js) |
| 获取下一个任务 | 已有：列表点任务 → `claimThenOpen`（`assign_policy='claim'` 时先调 `claimTask`）→ 进执行页 | [mobileTaskStore.js#L128-L136](file:///d:/filework/excel-to-diagram/src/stores/mobileTaskStore.js#L128-L136)、[taskService.js](file:///d:/filework/excel-to-diagram/src/services/taskService.js) |
| 任务完成回流 | 已有：确认后刷新任务，进入终态则 800ms 后回 `/m`（不自动认领下一单） | [MobileTaskExecute.vue#L183-L192](file:///d:/filework/excel-to-diagram/src/views/mobile/MobileTaskExecute.vue#L183-L192) |
| 幂等 / 409 | 已有：`client_token` 内存态 + 服务端去重；扫码证据不符 409 | [mobileTaskStore.js#L124](file:///d:/filework/excel-to-diagram/src/stores/mobileTaskStore.js#L124)、[wms_task_confirm_api.py](file:///d:/filework/excel-to-diagram/meta/api/wms_task_confirm_api.py) |

**结论**：登录、入口页、任务池/我的/异常三视图、抢单、进入执行、完成回流均已有，本期不新建登录或导航框架。
增强项：列表可见时 15s 刷新（隐藏暂停），终态提供「继续下一单」按钮（一键认领同池下一任务），不改变「默认不自动抢单」策略；列为 T17。

---

## 1. 任务总表

| ID | 里程碑 | 任务 | 主要文件 | 验证 |
|---|---|---|---|---|
| T1 | M1 | `useScanStepMachine` 增加 `restore()` | `src/composables/useScanStepMachine.js` | 扩展既有 spec |
| T2 | M1 | 新建 `useRfDraft`（指纹/读写/LRU/TTL） | `src/composables/useRfDraft.js` | 新增单测 |
| T3 | M1 | 执行页接线：进入恢复、变更保存、失效丢弃 | `MobileTaskExecute.vue` | 新增单测 + 手动 |
| T4 | M1 | RF-06 交互打磨（布局/文案/防重复/偏好） | `MobileTaskExecute.vue`、`ScanInput.vue`、`FeedbackBanner.vue`、`errorCopy.js` | 新增单测 |
| T5 | M1 | M1 回归与验收 | — | `npm run test:run -- src/...` |
| T6 | M2 | `client_token` 持久化 | `mobileTaskStore.js` | 扩展 store 单测 |
| T7 | M2 | 新建 `offlineQueue`（IDB/退避/串行重放/上限） | `src/services/offlineQueue.js`、`OutboxSheet.vue` | 注入 `idbFactory` 单测 |
| T8 | M2 | 在线状态 + 全局重放挂载 + 登出清理 | `useOnlineStatus.js`、`MobileLayout.vue`、`authStore.js` | 新增单测 |
| T9 | M2 | 新建 `rfTelemetry` + 批量上报 | `src/services/rfTelemetry.js` | 新增单测 |
| T10 | M2 | 新增 `POST /api/v1/rf/telemetry` + 独立表 | `meta/api/rf_telemetry_api.py`、migration | 后端单测 |
| T11 | M2 | M2 回归与验收 | — | 前端 + 后端测试 |
| T12 | M3 | 终端 Profile（本地覆盖 > `capabilities.ui_profile` > 屏宽） | `useRfTerminalProfile.js`、`wms_mobile_api.py`、CSS 变量 | 新增单测 |
| T13 | M4 | GS1 解析 + 相机入口（默认关） | `src/utils/gs1.js`、`ScanInput.vue`、`rfFlags.js` | 新增单测 |
| T14 | M5 | `/m` 列表任务类型白名单（非移动类防呆） | `mobileTaskStore.js`、`wmsTaskAdapter.js` | 新增单测 |
| T15 | M5 | 序列号扫码步骤 + 证据校验 | `defaultScanSteps.js`、`wms_task_confirm_api.py` | 前端 + 后端单测 |
| T16 | M5（待定） | 盘点最小闭环（扫库位→物料→实盘数→结果行） | `wms_mobile_api.py`、`MobileTaskExecute.vue` | 后端 + 手动 |
| T17 | M2 | 列表 15s 可见轮询 + 终态「继续下一单」（`rf_auto_next` 默认 off） | `MobileTaskList.vue`、`WorkTaskListShell.vue`、`MobileTaskExecute.vue`、`mobileTaskStore.js` | 新增单测 |
| T18 | M1 | RF-10 熟练度双模式（guided/fast） | `src/composables/useRfPreferences.js`、`MobileTaskExecute.vue` | 新增单测 + E2E |
| T19 | M1 | RF-11 常驻异常入口 | `src/components/mobile/ExceptionSheet.vue`、`MobileTaskExecute.vue` | 组件测试 |
| T20 | M1 | 数量自动截止 + 短拣异常复核 | `MobileTaskExecute.vue` | 新增单测 + 后端既有异常测试 |
| T21 | M1 | 下一步提示槽位（派生当前步骤） | `MobileTaskExecute.vue` | 新增单测 |
| T22 | M4（可选） | TTS 语音播报（`rf_tts_enabled` 默认 off） | `src/composables/useRfVoice.js`、`MobileLayout.vue` | POC + 单测（可选） |
| T23 | P2（待定） | 辅助条码 `alt_codes`（依赖 TBD-8） | `defaultScanSteps.js`、`wms_mobile_api.py` | 待确认，不排期 |
| T24 | M1 | 规则族矩阵登记（异常处置 `EXCEPTION_MATRIX`，只登记不改代码） | `docs/specs/spec-rule-model-scope-2026-12-03.md` §9.3.1、本 spec §1.8 | 文档评审 |

---

## 2. 任务详情

### T1 `useScanStepMachine.restore()`
- 签名：`restore({ stepIndex, evidence }) → boolean`。
- 规则：`stepIndex` 必须为 0..steps.length 的整数；只回填前缀步骤证据，越界/形状不符返回 `false` 且不改变当前状态；不触发成功反馈。
- 测试：正常恢复、越界拒绝、证据缺键拒绝、恢复后 `currentStep` 正确。

### T2 `useRfDraft`
- 身份：`tenant = tenantStore.current?.id ?? current?.code`，`user = authStore.user?.user_id ?? ...`；任一缺失直接禁用（读写均 no-op）。
- 指纹：canonical JSON（键排序）+ 同步 FNV-1a 32 位；`status` 不参与。
- 存储：`rf:progress:{tenant}:{user}:{taskId}`，JSON v1，单条 ≤ 8KB；保存做 300ms 防抖。
- 清理：确认成功/任务关闭/重新扫码/登出；每用户 20 条 LRU，TTL 12h；损坏 JSON 直接删除。
- 导出：`saveDraft`、`loadDraft`、`clearDraft`、`pruneDrafts`、`fingerprint`。
- 测试：指纹稳定/变化、TTL、LRU、损坏数据、`localStorage` 抛异常降级（内存态仅本会话）。

### T3 执行页接线
- `load()`：先 `loadDraft(taskId)`；`fingerprint` 一致则 `restore()`，不一致/过期则 `clearDraft` 并提示「任务已变更，已重新开始」；恢复后仍以服务端 `scan_evidence` 为准。
- 保存点：扫码成功、`form.qty` 变更（防抖）、`visibilitychange` 隐藏。
- 清理点：确认成功、`restartSteps`（重新扫码）、任务终态、登出。
- 测试：mock draft + step machine，校验恢复顺序与清理时机。

### T4 RF-06 交互打磨
- 布局：确认键固定底部、全宽、≥ 20vh；头部只留流程名/任务号/进度。
- 文案：新增 `src/utils/errorCopy.js`（服务端错误码 → 「怎么办」句式），保留 `error_code`。
- 重复扫描：同步骤 500ms 内同值忽略并提示「已扫过」。
- 反馈偏好：`rf:prefs:{user}` 控制声音/震动，`FeedbackBanner` 读取。
- 「继续下一单」按钮归入 T17，本任务不重复实现。
- 测试：错误码映射、500ms 去重、偏好持久化。

### T5 M1 验收
- `npm run test:run -- src/composables/__tests__/useScanStepMachine.spec.js src/composables/__tests__/useRfDraft.spec.js src/views/mobile/__tests__/`
- 手动：扫码 2 步 → 刷新 → 回到第 3 步；改任务数量后刷新 → 丢弃提示。

### T6 token 持久化
- Key：`rf:token:{tenant}:{user}:{taskId}`；`getOrCreateClientToken` 先读本地再生成。
- 清理：确认成功、不可执行、登出（与草稿同生命周期）。
- 测试：刷新复用同 token、成功后清理。

### T7 `offlineQueue`
- IndexedDB：`rf-offline` / `outbox`，`keyPath=opId`，索引 `by_status_nextAttemptAt(status, nextAttemptAt)`。
- 判定：仅 `isTransportFailure(res)`（`success===false && !httpStatus && errorCode ∈ {NETWORK_ERROR, TIMEOUT}`）入队；4xx/5xx/`ABORTED`/`PARSE_ERROR` 拒绝。
- 上限：200 条、payload ≤ 8KB、TTL 7 天；退避 `[2s,5s,15s,60s,300s]` 封顶；串行重放。
- 复用 `getOrCreateClientToken()`，重放不得重新生成 token。
- UI：`OutboxSheet.vue` 展示待重放/失败/手动清理。
- 测试：注入 `idbFactory`；入队、退避序列、4xx 停止、超限、登出清库。

### T8 在线状态与全局重放
- `useOnlineStatus` 监听 `online/offline`；`MobileLayout` 挂载时启动 `offlineQueue` 单例重放器，卸载/登出停止。
- 断网标识常驻但克制；`401` 跳登录并保留队列。
- 登出：清理草稿、token、队列、埋点缓冲。
- 测试：离线→在线触发重放、登出清库。

### T9 `rfTelemetry`
- `emit(type, props)`：内存数组 + `rf:telemetry` 缓冲 200 条；20 条/10s 批量；`pagehide` 用 `sendBeacon`。
- 事件白名单：`rf_task_open`、`rf_step_scan`、`rf_confirm_submit`、`rf_offline_replay`；不含条码/客户/库位明文。
- 失败静默计数，不阻塞作业。
- 测试：批量阈值、pagehide、超限丢弃计数、脱敏。

### T10 后端遥测端点
- `POST /api/v1/rf/telemetry`：批量信封 `{ events: [...] }`，`event_id` 幂等，总请求 ≤ 64KB，单事件类型白名单 `rf_*`。
- 独立表 `rf_telemetry_events`（保留 90 天），不写 `task_events` / `audit` / `device_events`。
- 幂等模式复用 `device_event_ingest_service` 的 `(tenant/user, event_id)` 唯一键做法。
- 测试：重复 `event_id` 返回 duplicate、非法类型 422、超限 413。

### T11 M2 验收
- 前端：`npm run test:run -- src/services/__tests__/offlineQueue.spec.js src/services/__tests__/rfTelemetry.spec.js src/stores/__tests__/mobileTaskStore.spec.js`
- 后端：`python d:\filework\test.py --file meta/tests/api/test_rf_telemetry_api.py`
- 手动：断网确认 → 刷新 → 联网自动重放且不重复过账。

### T12 终端 Profile
- 判定：`rf:profile:{user}` > `capabilities.ui_profile` > 屏宽（600/1024）。
- 后端：[wms_mobile_api.py#L208](file:///d:/filework/excel-to-diagram/meta/api/wms_mobile_api.py#L208) `capabilities` 增加 `ui_profile`（取值 `pda|tablet|desktop`，默认 `pda`）。
- 前端：`data-rf-profile` + CSS 变量（字号 16/18/20、确认键 20/16/12vh、字段 4/5/6）；不建通用参数服务。
- 测试：三档判定优先级、旋转重算去抖 200ms。

### T13 GS1 + 相机
- `parseGs1(value)`：括号形式与 FNC1（`\x1D`），仅识别 01/10/17/21/30/00，无 AI 返回 `null`，不做校验位强校验。
- 相机入口：`rf_camera_scan_enabled` 默认 `false`；仅平板显示；`BarcodeDetector` + `isSecureContext` 不可用则隐藏。
- 测试：AC2 示例、解析失败不阻断、开关关闭无入口。

### T14 `/m` 列表任务类型白名单（轻量防呆）
- 现状：`loadList` 只传 scope，非 WMS 的 `production_operation / acceptance` 也显示；非移动类（count/pack/inspection）打开会 409。
- 方案：`task-board` 已支持单值 `task_kind`（[task_board_api.py#L137-L141](file:///d:/filework/excel-to-diagram/meta/api/task_board_api.py#L137-L141)）；M5 增加逗号分隔 `task_kinds` 白名单（或前端按返回项过滤），前端只传参数。
- 兼容：被过滤类型不显示；如产品要求可见，则置灰 + 点击提示「请使用桌面端」，不进入执行页。
- 测试：白名单内显示、白名单外不显示、非 WMS 类型不进执行路由。

### T15 序列号扫码步骤
- 前端：`defaultScanSteps` 消费 `scan_targets.serial.{required,label}`，在 item 后追加 `serial_no` 步骤；重复值 500ms 内本地拒绝。
- 证据：单件 `evidence.serial_no`，多件 `evidence.serial_no_list`（按扫描顺序）；`assert_scan_evidence` 增加「属于该物料 / 不重复 / 逐件模式数量一致」校验。
- 模式：`rf_serial_scan_mode = per_item | none`，默认 `per_item`；`required=false` 不生成步骤。
- 测试：`defaultScanSteps.spec.js`（步骤生成/关闭）+ `test_wms_task_confirm_api.py`（证据通过/拒绝）。

### T16 盘点最小闭环（待产品确认后启动，默认盲盘）
- 范围：`wms_count` 扫库位 → 扫物料 → 输入实盘数 → 提交结果行；**默认盲盘，不显示账面数**（TBD-9），不含复盘、差异审批。
- 盲盘/明盘：由任务元数据 `blind_count` 决定；盲盘任务服务端不下发账面数，前端不得自行推算；明盘时服务端显式返回账面数。
- 后端：`GET /tasks/<id>/work` 对非移动类返回结果行 schema（或新增子路径），确认复用现有非移动 confirm。
- 前端：执行页按 `task_kind` 分支渲染结果录入表单，不改造移动类流程。
- 验收：盘点提交落结果行；盲盘任务不出现账面数、差异触发二次复盘提示；重复提交按 `client_token` 幂等；移动类回归不受影响。

### T17 列表自动刷新与连续下一单
- 轮询：`MobileTaskList` / `WorkTaskListShell` 每 15s 刷新当前视图；`document.hidden` 暂停；`visibilitychange` 回前台与 `online` 事件立即刷新；同视图 in-flight 去重，失败静默。
- 继续下一单：执行页终态区展示按钮（仅 `rf_auto_next=off` 时为手动按钮）；点击取列表排序首条可抢任务，复用 `claimThenOpen`；无可抢任务提示「暂无待作业任务」。
- 自动模式：`rf_auto_next=on` 时终态且视图为 pool 自动进入下一条；默认 `off`；不得绕过 `claim` 与 409。
- 测试：假定时器验证 15s/隐藏暂停/回前台刷新/in-flight 去重；连续点击只认领一次；无任务提示。

### T18 RF-10 熟练度双模式（M1）
- 新建 `src/composables/useRfPreferences.js`：读写 `rf:prefs:{user}`（与 T4 声音/震动同对象），暴露 `mode`（默认 `guided`）与 `setMode`；身份键与 T2 一致，身份缺失时用内存态。
- 执行页行为：guided = 步骤未完成禁用确认键 + 异常强确认 + 全量提示；fast = 提前显示确认键、减少二次确认，但保留错误硬阻断。
- 两档都不改变：`client_token` 幂等、`scan_evidence` 服务端校验、`TASK_QTY_EXCEEDED` 拦截。
- 设置入口：执行页提供模式切换（仅本地偏好，不新增权限位）。
- 测试：`useRfPreferences.spec`（默认 guided、切换持久化、坏 JSON 降级）；E2E guided/fast 差异。

### T19 RF-11 常驻异常入口（M1）
- 新建 `src/components/mobile/ExceptionSheet.vue`：底部抽屉/全屏，类型来自 `task.exceptions.allowed_types`（服务端 `EXCEPTION_MATRIX` 派生），不前端硬编码。
- 复用 `mobileTaskStore.submitException(payload)` 与既有 `reportTaskException`；提交后刷新 `exceptions.open`；`can_report_exception=false` 时隐藏/禁用入口。
- 入口在执行页头部常驻，不打断当前步骤；断网按 T7 白名单入离线队列。
- 测试：`ExceptionSheet.spec`（类型与 `allowed_types` 一致、禁用态、提交调用）；后端既有异常用例回归。

### T20 数量自动截止 + 短拣（M1）
- 数量输入上限 `work.qty_remaining`；达到目标自动停止并提示「已满足计划数量」；超量由 `TASK_QTY_EXCEEDED` 兜底。
- 短拣：剩余不足走 T19 的 `short_pick`；`manual_review` 使任务 `blocked`；再次确认展示 `TASK_EXCEPTION_OPEN` 并跳转异常视图。
- 不改服务端异常矩阵，仅消费既有 `EXCEPTION_MATRIX` / `RESOLUTION_STATUS`。
- 测试：`MobileTaskExecute.spec`（截止/超量/短拣 blocked）；`python d:\filework\test.py --file meta/tests/services/test_work_execution_service.py`（既有异常用例）。

### T21 下一步提示（M1）
- 执行页扫描框上方固定一行，派生自 `useScanStepMachine.currentStep`；不新增 store 或状态。
- 动作词表：扫库位/扫物料/扫批次/扫容器/扫序列号/改数量；已扫目标显示 `✓`；单行省略。
- 测试：步骤切换文案同步、恢复后文案正确。

### T22 可选 TTS（M4，可选）
- 新建 `src/composables/useRfVoice.js`：`speak(text)` 封装 `speechSynthesis`，不可用静默降级；`rf_tts_enabled` 默认 off。
- 先做目标 PDA WebView POC（中文语音包/离线可用性），通过后再接入 success/error/queued 三态。
- 测试：开关关闭不调用、不可用降级、文案 ≤8 字。

### T23 辅助条码（P2 / 待定，不排期）
- 前置 TBD-8：条码主数据表 + `scan_targets.item.alt_codes`（多值）。
- 前端仅在 `alt_codes` 下发时扩展 `defaultScanSteps` 匹配；未实现前不做映射或假容错。
- 未确认不排期。

### T24 规则族矩阵登记（M1，文档）
- 在 [规则模型适用范围 Spec](../../specs/spec-rule-model-scope-2026-12-03.md) §9.3.1 增一行 `task_exception`：载体 = `EXCEPTION_MATRIX` 代码常量；因子 = 无；命中 = 精确 `exception_type`；无命中 = `block`；动作 = 允许的处置集合；trace = 无；快照 = 无（配置化后再补）；本期 = 代码真源不变。
- 不改 `rule_scenarios.py`、不新增表、不新增 `rule_type`（FR-009）；不写前端判定。
- 评审项：T19/T20 的异常类型必须与 `allowed_types` 一致；若未来引入按仓/租户差异化，先走 `control_parameter` 扩因子。
- 验证：矩阵行与本 spec §1.8 一致；`meta/tests/test_layering_contract.py` 不受影响（无代码改动）。

---

## 3. 实施顺序与提交

1. M1：T1 → T2 → T3 → T4 → T5；同里程碑追加 T18 → T19 → T20 → T21 → T24（可拆两笔：恢复/交互；模式/异常/数量/下一步提示 + 矩阵登记）。
2. M2：T6 → T7 → T8 → T9 → T10 → T11 → T17（可拆两笔：前端队列/埋点；后端端点；T17 纯前端）。
3. M3：T12（前后端各一处小改）。
4. M4：T13（默认关闭，随灰度开启）；T22 TTS 先 POC，通过后随 M4 可选接入。
5. M5：T14 → T15（轻量，可独立提交）；T16 待产品确认「哪些非移动类上 RF」后启动（默认盲盘）；T23 待 TBD-8 确认，不排期。

**提交纪律**：隔离 worktree；commit message 用 UTF-8 文件 + `git commit -F`；测试统一入口（前端 `npm run test:run`、后端 `python d:\filework\test.py --file`）。

---

## 4. 开关与回滚

| 开关 | 默认 | 用途 |
|---|---|---|
| `rf_resume_enabled` | on | 步骤级恢复 |
| `rf_offline_queue_enabled` | on | 离线队列 |
| `rf_camera_scan_enabled` | off | 相机扫码 |
| `rf_telemetry_enabled` | on | 埋点（失败静默） |
| `rf_serial_scan_mode` | `per_item` | 序列号逐件扫 / 关闭（`none`） |
| `rf_auto_next` | off | 终态自动进入下一单（off 时仅显示「继续下一单」按钮） |
| `rf_mode_default` | `guided` | 熟练度默认档；用户可在 `rf:prefs` 切换 guided/fast |
| `rf_exception_entry_enabled` | on | 执行页常驻异常入口 |
| `rf_tts_enabled` | off | 语音播报（M4 可选，需 PDA WebView POC） |

M1 由 `src/config/rfFlags.js` 常量控制；灰度前下沉为控制参数，关闭即回旧行为。