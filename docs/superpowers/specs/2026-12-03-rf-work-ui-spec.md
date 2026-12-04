# RF 作业 UI 能力补齐规格草案

> **版本**：v0.10 | **日期**：2026-12-04 | **状态**：草案（待评审）
>
> **上游研究**：`D:\workplace\research\RF作业UI_Pattern头部产品研究_2026.html`（七类 Pattern + 检查清单）
>
> **关联实现**：
> - [MobileTaskList.vue](file:///d:/filework/excel-to-diagram/src/views/mobile/MobileTaskList.vue) / [MobileTaskExecute.vue](file:///d:/filework/excel-to-diagram/src/views/mobile/MobileTaskExecute.vue) / [MobileLayout.vue](file:///d:/filework/excel-to-diagram/src/layouts/MobileLayout.vue)
> - [useScanStepMachine.js](file:///d:/filework/excel-to-diagram/src/composables/useScanStepMachine.js) / [useScanGun.js](file:///d:/filework/excel-to-diagram/src/composables/useScanGun.js) / [defaultScanSteps.js](file:///d:/filework/excel-to-diagram/src/adapters/work/defaultScanSteps.js)
> - [mobileTaskStore.js](file:///d:/filework/excel-to-diagram/src/stores/mobileTaskStore.js) / [taskBoardService.js](file:///d:/filework/excel-to-diagram/src/services/taskBoardService.js)
> - [FeedbackBanner.vue](file:///d:/filework/excel-to-diagram/src/components/mobile/FeedbackBanner.vue) / [ScanInput.vue](file:///d:/filework/excel-to-diagram/src/components/mobile/ScanInput.vue)
> - [wms_task_confirm_api.py](file:///d:/filework/excel-to-diagram/meta/api/wms_task_confirm_api.py)（409 扫码证据校验、`client_token` 幂等）
>
> **范围**：WMS RF 手持作业（`/m` 路由）的前端交互与本地容错；不含仓内作业流程引擎重构。
>
> **非目标**：绿屏转译、语音/穿戴/车载终端、no-code 拖拽式屏幕编辑器、离线认领与跨仓调拨。

---

## 0. 实现契约摘要（实现期只读本节）

> 目的：固化「改哪些文件、依赖哪些既有契约」，避免实现期重读全文。

| 项 | 契约 |
|---|---|
| 新增文件 | `src/composables/useRfDraft.js`、`src/services/offlineQueue.js`、`src/services/rfTelemetry.js`、`src/composables/useRfTerminalProfile.js`、`src/composables/useOnlineStatus.js`、`src/components/mobile/OutboxSheet.vue`、`src/config/rfFlags.js`、`src/utils/gs1.js`、`src/composables/useRfPreferences.js`（含 `mode`）、`src/components/mobile/ExceptionSheet.vue`、`src/composables/useRfVoice.js`（M4 可选） |
| 修改文件 | [useScanStepMachine.js](file:///d:/filework/excel-to-diagram/src/composables/useScanStepMachine.js)（新增 `restore()`）、[MobileTaskExecute.vue](file:///d:/filework/excel-to-diagram/src/views/mobile/MobileTaskExecute.vue)（恢复/保存/埋点接线）、[mobileTaskStore.js](file:///d:/filework/excel-to-diagram/src/stores/mobileTaskStore.js)（token 持久化 + 入队）、[ScanInput.vue](file:///d:/filework/excel-to-diagram/src/components/mobile/ScanInput.vue)（重复扫描抑制）、[FeedbackBanner.vue](file:///d:/filework/excel-to-diagram/src/components/mobile/FeedbackBanner.vue)（偏好开关） |
| 身份键 | `tenant = tenantStore.current?.id ?? current?.code`；`user = authStore.user?.user_id ?? authStore.user?.id ?? authStore.user?.username`；任一缺失时禁用本地能力（不写任何 key） |
| 存储键 | 统一 `rf:` 前缀 + tenant/user 隔离，见 §4 |
| 指纹 | 同步 FNV-1a 32 位（**禁止 `crypto.subtle`**：PDA 多为 `http://` 非安全上下文，`subtle` 不可用） |
| 网络错误判定 | 复用 httpClient 契约：`success === false && !httpStatus && errorCode ∈ {NETWORK_ERROR, TIMEOUT}` 才入队；`ABORTED / PARSE_ERROR` 不入队 |
| 后端改动 | M1 无；M2 仅新增可选遥测端点；确认/异常接口形状与 `client_token` 语义不变 |
| 开关 | 统一由 `src/config/rfFlags.js` 导出；M1 常量，灰度前下沉为控制参数。RF-04 终端 Profile 不走开关，由 `capabilities.ui_profile` 下发（见 TBD-6） |
| 终端基线 | Android 10+ / WebView Chrome 90+；4" 480×800 ≈ 320 CSS px，5.5–6" 720×1440 ≈ 360–412 CSS px；实体键盘为一级输入；PDA 默认不启用相机扫码 |
| 交互契约 | 执行页状态机、键盘映射、焦点与软键盘、反馈时序、布局 CSS 变量见 §3.0（唯一真源）；下一步提示与可选语音播报见 §3.0.7 / §3.0.8；错误码中文文案见 §5.1 |
| 测试入口 | `npm run test:run -- <spec 路径>`；IndexedDB 通过注入 `idbFactory` 测试，不为测试引入运行时依赖 |

---

## 0.1 结论摘要

1. **底座已具备，不做重构**：扫描优先（键盘楔入 + 步骤机自动跳步）、多通道反馈（蜂鸣/震动/红绿/409 硬阻断）、任务队列与抢单、`client_token` 幂等已落地。
2. **P0 只补一项**：步骤级断点恢复。当前刷新/锁屏/换电池后从第 1 步重扫（`load()` 置 `stepIndex=0`），是现场效率损失最大点。
3. **P1 补两项**：离线确认队列（复用已有 `client_token` 幂等）与作业度量埋点（灰度对比的前提）。
4. **P2 两项按需**：终端 Profile（PDA/平板/桌面三档，先 CSS 变量不做可视化编辑器）与相机扫码 + GS1 解析（设备或条码规范明确后再启用）。
5. **交互规范补齐**作为 P1 打磨项并入上述需求，不单独立项。

---

## 1. 背景与目标

### 1.1 问题

仓库现场为三班倒、戴手套、噪音大、Wi-Fi 有死角。头部 WMS（SAP EWM、Oracle Redwood、Manhattan、万里牛）的共识是：**扫描是主路径、确认成本最小、错误即拦截、中断可续做、弱网不停摆**。我们当前在「中断可续做」和「弱网不停摆」两处存在明确缺口：

- 执行页重新进入即 `stepIndex=0`（[MobileTaskExecute.vue#L207-L214](file:///d:/filework/excel-to-diagram/src/views/mobile/MobileTaskExecute.vue#L207-L214)），已扫步骤全部丢失。
- `pendingTokens` 仅存于 Pinia 内存（[mobileTaskStore.js#L51](file:///d:/filework/excel-to-diagram/src/stores/mobileTaskStore.js#L51)），刷新后重新生成 `client_token`，离线重试无法跨刷新复用。
- 无 Service Worker / IndexedDB / 请求队列；断网时确认直接失败，只能人工记住后补。
- 无步骤级耗时、错扫率等埋点，无法验证改版收益。

### 1.2 对标差距（摘要）

| Pattern | 现状 | 差距等级 | 对应需求 |
|---|---|---|---|
| P1 三段式布局 | 头部/步骤/确认已有，非列式 | 打磨 | RF-06 |
| P2 扫描优先 | 键盘楔入、自动聚焦、自动跳步 | 仅缺相机/GS1 | RF-05（条件项） |
| P3 确认成本最小化 | 扫完自动进入确认、单次确认 | 按钮尺寸/位置、高风险二次确认 | RF-06 |
| P4 多通道反馈与硬阻断 | 蜂鸣+震动+颜色+服务端 409 | 偏好设置、错误文案 | RF-06 |
| P5 任务队列与断点恢复 | 队列/抢单有（手动刷新）；步骤级恢复无 | **高** | RF-01 |
| P6 角色与设备自适应 | 仅路由级切 MobileLayout | 中 | RF-04 |
| P7 离线优先与弱网容错 | 完全缺失 | **高** | RF-02 |
| 度量 | 无 | 中 | RF-03 |

### 1.3 目标

- **O1**：任务执行中断（刷新/锁屏/换电池/断网恢复）后，回到原步骤且已扫证据不丢；恢复成功率 ≥ 99%（本地草稿有效时）。
- **O2**：离线状态下确认/异常上报 100% 暂存本地，联网后自动重放且不产生重复过账。
- **O3**：每行确认点击数、错扫率、步骤耗时、任务完成时长可按版本/终端对比。
- **O4**：PDA 窄屏（≥ 360px 宽）下确认键固定可达、单屏字段 ≤ 4 行、错误文案说明「怎么改」。

### 1.4 术语

| 术语 | 含义 |
|---|---|
| 草稿（Draft） | 单任务单用户的扫码进度快照：`stepIndex + evidence + qty` |
| 工作指纹（Work Fingerprint） | 任务关键字段的稳定哈希，用于判断草稿是否仍适用 |
| 离线队列（Outbox） | 断网时暂存的确认/异常请求，联网后按序重放 |
| 终端 Profile | 按设备形态渲染的视觉与密度配置（pda / tablet / desktop） |
| 可离线动作 | 允许暂存后重放的动作白名单（确认、异常上报） |

### 1.5 单一事实（SSOT）审视

RF 是纯前端增量，重复声明风险集中在「状态副本」与「常量散落」，强制约定如下：

| 语义 | 唯一真源 | 禁止的重复声明 |
|---|---|---|
| 扫码进度（步骤/证据） | `useScanStepMachine` 的 `stepIndex/stepStates/evidence` | 草稿、组件、store 各自再存一份进度 |
| 草稿读写 | `useRfDraft` | 组件直接 `localStorage.getItem/setItem` |
| 草稿结构版本 | 草稿内 `v` + `useRfDraft` 单一迁移点 | 各调用方自行判断字段兼容 |
| 工作指纹 | `useRfDraft` 内的单一 `fingerprint(work, steps)` | 保存与恢复各写一套字段顺序 |
| 步骤定义与顺序 | `defaultScanSteps.buildSteps(scan_targets)` | 按 `task_kind` 在前端硬编码步骤 |
| 任务状态/剩余数量 | 服务端 `currentTask.status` / `work.qty_remaining` | 前端本地递减或推算状态（现状保持） |
| 幂等键 | `mobileTaskStore.getOrCreateClientToken()` | 队列/重放器另生成 token |
| 入队判定 | `offlineQueue.isTransportFailure(res)` 单一谓词 | 各调用点自定义「算不算断网」 |
| 队列状态 | IndexedDB `outbox.status` | 内存再维护一份 pending 列表 |
| 重放调度 | `offlineQueue` 单例（MobileLayout 挂载） | 页面各自起定时器，或 Service Worker 另起队列 |
| 终端 Profile | `useRfTerminalProfile` 的 `profile` 计算属性 | 组件各写媒体查询阈值 |
| 反馈偏好 | `rf:prefs:{user}` + 单一读取函数 | 声音/震动分别存 key |
| 错误文案 | `errorCopy` 映射表（键为服务端错误码） | 页面散落中文文案 |
| 功能开关 | `src/config/rfFlags.js` 单一导出 | 各处直接读 `import.meta.env` 或裸常量 |
| 埋点事件形状 | `rfTelemetry.emit(type, props)` | 业务代码拼 JSON 或直连上报端点 |
| 熟练度模式 | `useRfPreferences` 的 `mode` 计算属性（读 `rf:prefs:{user}`） | 各组件自行读 localStorage 或散落布尔开关 |
| 异常类型白名单 | 服务端 `EXCEPTION_MATRIX` → `exceptions.allowed_types` | 前端硬编码异常类型清单 |
| 数量截止 | 服务端 `work.qty_planned / qty_remaining` | 前端本地递减或自行推算剩余 |
| 下一步提示 | `useScanStepMachine.currentStep` 派生 | 页面另写一套步骤顺序或文案 |
| 语音播报文案 | `useRfVoice.speak(text)` 单一函数（M4 可选） | 各组件直接调 `speechSynthesis` |
| 辅助条码 | 服务端 `scan_targets.item.alt_codes`（TBD-8） | 前端维护条码映射表 |

判定规则：同一语义只允许一处写，其余为派生或引用；新增字段先改真源再消费。

### 1.6 元数据模型驱动审视

平台对象/字段/状态/动作/权限以 `meta/schemas/*.yaml` 为声明源，前端只消费。RF 属展示与本地容错层，逐项结论：

| 检查项 | 规范要求 | 本 spec 处置 |
|---|---|---|
| 业务对象 | 新增对象须在 YAML 声明 `bo_category` + `semantics.category` | **不新增**：RF 无业务实体，仅消费 `wms_task` |
| 状态机 | 状态与迁移只声明在 YAML `states` | **不改**：沿用 `wms_task` 状态；前端只按允许集合渲染 |
| 动作 | 动作走 `actions` + `action_runtime`，能力经 `capabilities` 下发 | **不改**：确认/异常沿用既有动作，`can_confirm` / `allowed_types` 服务端驱动 |
| 扫码步骤 | 由任务元数据 `scan_targets` 派生 | **已符合**：`defaultScanSteps` 只做映射，不写死任务类型 |
| 权限 | 菜单/路由由 RBAC 派生，前端不另建权限位 | **不改**：`/m` 走既有 `task:read`，不新增角色 |
| 编号/单据副作用 | 单据走 `number_range`、`doc_effect` | **不适用**：RF 不产生单据与凭证 |
| 控制参数 | 灰度开关应登记为受控参数并支持回滚 | **过渡**：M1 用 `rfFlags.js` 常量；灰度前登记 `rf_resume_enabled` 等参数 |
| 错误码 | 业务错误码由服务端定义，前端只做映射 | **符合**：本地伪码统一 `RF_LOCAL_*` 前缀，且不作为业务码上报 |
| 埋点/审计 | 需持久化的事件应复用事件/审计模型，不自建自由 JSON 表 | **新增专用表**：UX 遥测与 `task_events`（不可删的迁移账）、`audit`（合规）语义不同，不复用；新增 `POST /api/v1/rf/telemetry` + 独立表，事件类型登记为 `rf_*` 白名单（TBD-1） |
| 视图/字段权限 | 派生值走视图，敏感字段做字段级权限 | **不适用**：无新金额字段，仅展示既有任务字段 |
| 终端 Profile | 属展示配置，不进业务元数据 | **符合**：`data-rf-profile` + CSS 变量；默认值由 `capabilities.ui_profile` 随任务能力下发，不新建控制参数（TBD-6） |
| 熟练度 / 播报模式 | 属用户本地偏好，不进业务元数据 | **符合**：`rf:prefs:{user}` 本地偏好，服务端不感知 |
| 异常类型 | 受控枚举应来自既有矩阵，前端只消费 | **已符合**：`EXCEPTION_MATRIX` → `allowed_types` 下发；不新增第二份清单 |
| 数量截止 / 短拣 | 数量真源在服务端；短拣走异常 + 复核 | **符合**：`qty_planned / qty_remaining` 服务端计算；短拣用 `short_pick` + `manual_review`（任务保持 `blocked`） |
| 盲盘 | 是否显示账面数须由任务元数据下发 | **调整**：默认盲盘，服务端按任务元数据 `blind_count` 决定是否下发账面数；未实现前前端不得推算（TBD-9） |
| 辅助条码 | 条码主数据应进主数据表 / 元数据 | **待建**：当前无条码主数据表，列 TBD-8；未实现前不做前端假容错 |
| 规则模型 | 条件→处置须登记规则族矩阵；计算/推导留域对象 | **登记 1 项**：异常处置矩阵按 `disposition` 登记（代码真源不变）；其余为复用或非规则，见 §1.8 |

结论：RF 不新增业务 YAML 声明；仅灰度开关（控制参数）、遥测事件类型（`rf_*` 白名单）与异常处置矩阵（规则族矩阵登记）需要登记。

### 1.7 性能审视

**热路径预算**（低端 Android PDA，Chrome 90+，基线为当前执行页）：

| 路径 | 频次 | 预算 | 实现手段 |
|---|---|---|---|
| 单次扫码匹配 | 每步 1 次 | ≤ 5ms | 纯内存 `match` + 一次响应式赋值 |
| 草稿保存 | 300ms 至多 1 次 | P95 ≤ 5ms，单条 ≤ 8KB | 防抖 + 单次 `setItem`，不做全量枚举 |
| 草稿恢复 | 每次进入任务 1 次 | P95 ≤ 100ms | 单 key 读取 + `JSON.parse` + 同步指纹 |
| 入队/出队 | 每次提交 1 次 | P95 ≤ 50ms | IDB 单事务 + 连接复用 |
| 重放单条 | 每条 1 次 | 不额外占用主线程 | 串行 + 退避定时器 |
| 埋点写入 | 每事件 1 次 | ≤ 1ms | 内存数组 + 200 条封顶 |
| 埋点批量上报 | 20 条 / 10s | 序列化 ≤ 5ms，`sendBeacon` ≤ 64KB | 批量信封，`pagehide` 兜底 |
| 步骤切换渲染 | 每步 1 次 | ≤ 16ms（1 帧） | 复用现有组件，不新增重列表 |

**关键约束与对策**

- `localStorage` 为同步 API：草稿只在保存点写单 key，不扫描全部草稿；LRU 清理只在进入任务、登出、启动时执行。
- IndexedDB 首次 `open` 可能 50–100ms 冷启动：`MobileLayout` 挂载后空闲时打开并复用连接；打开超过 500ms 则本次会话禁用离线队列（与 §6 降级一致）。
- 队列查询禁止全表扫描：`outbox` 建索引 `by_status_nextAttemptAt(status, nextAttemptAt)`，重放只取 `status='pending'` 且 `nextAttemptAt <= now`，上限 200 条。
- 单条请求体、草稿均 ≤ 8KB；埋点批量 ≤ 64KB。超限拒绝并提示，避免 `QuotaExceededError`。
- 禁止在扫码/确认路径上做大对象 `JSON.stringify`、深拷贝或同步 XHR；埋点序列化只在批量 flush 时执行。
- 不引入 Service Worker 与大型解码库；RF-05 仅在 `BarcodeDetector` 可用时启用，解码不阻塞扫描框输入。

**测量与验收**

- 用 `PerformanceObserver({ type: 'longtask' })` 观察 RF 路由下 > 50ms 长任务；RF 新增代码不得产生可归因长任务。
- 计时埋点：`rf_step_scan.duration_ms`、`rf_confirm_submit.duration_ms`；草稿保存/恢复耗时仅在开发构建输出。
- P-AC1：200 条队列 + 20 条草稿时，恢复 P95 ≤ 100ms、入队 P95 ≤ 50ms。
- P-AC2：连续扫 3 步 + 确认，RF 增量耗时 ≤ 20ms（不含网络）。
- P-AC3：埋点 flush 20 条时主线程阻塞 ≤ 5ms，`pagehide` 不丢最后一批。
- P-AC4：IDB 打开失败或超时，页面在 500ms 内进入「必须在线」模式，不卡死。

### 1.8 规则模型适用性

**判据**（引用 [规则模型适用范围 Spec](../../specs/spec-rule-model-scope-2026-12-03.md)）：

- FR-001：只有 `disposition`（判定→处置）与 `routing`（路由）进规则场景注册表；`computation`（计算/推导）留域对象，不套处置矩阵。
- FR-007：每个规则族必须显式声明无命中语义，只允许 `allow / block / warn`。
- FR-009：零新增引擎、零新增 `rule_type`；不新造求值器。
- 垂直结论：**RF 前端不做业务规则判定**，只消费服务端下发的规则结果；否则会形成第二份不可审计真源。

**RF 能力落层矩阵**

| RF 能力 | 语义类型 | 应落层 | 本期动作 |
|---|---|---|---|
| RF-11 异常类型 → 可处置集合 | disposition / routing | **规则模型（新增登记 `task_exception`）** | 只在矩阵登记，代码真源 `EXCEPTION_MATRIX` 不变（T24） |
| RF-11 短拣/未处置异常阻断完成 | disposition（状态门禁） | 既有 `state_transition` | 复用 `RESOLUTION_STATUS`，不新增场景 |
| RF-08 序列号发运/库位/已领用校验 | disposition | 既有 `control_parameter`（`asset.serial.*`） | 只消费 |
| 库位混装/容量/温区/危化隔离 | disposition | 既有 `control_parameter` + `RULES` + trace（`LOC_*`） | 只消费 |
| 收货超收 / 领料超拣容差 | disposition | 既有 `control_parameter`（`receipt_over_tolerance_percent`、`asset.issue.over_issue_tolerance_pct`） | 只消费 |
| RF-11 数量截止 | computation | 物理事实 `qty_remaining` | 不建模 |
| RF-11 超量拦截 | 入参校验 | 服务端校验码 `TASK_QTY_EXCEEDED` | 不入 `RULES`、不写 trace |
| RF-07 非移动任务准入 | 声明式配置 | `task_kind_profiles` | 不是规则场景 |
| RF-09 连续作业 / 领下一单 | routing（任务级） | `assign_policy` + 任务状态机 | 不建模；延迟策略 fail-closed |
| 盲盘 / 明盘（TBD-9） | 任务元数据 | 任务模板 `inputs.blind_count` | 不是规则参数 |
| RF-02 离线动作白名单 | 能力位 | 技术常量（必要时 1 个 bool 参数） | 不建模 |
| RF-10 熟练度、RF-04 Profile、TTS、下一步提示、文案、键盘映射、GS1、刷新间隔 | UI / 用户偏好 / 常量 | 前端本地 | 不建模 |

**唯一新增登记项的治理字段**

| 字段 | 取值 | 说明 |
|---|---|---|
| 真源 | `meta/services/work_execution_service.py` 的 `EXCEPTION_MATRIX` | 代码常量；不建表 |
| 作用域因子 | 无（全局） | 如需按仓/租户差异化，先用 `control_parameter` 扩因子 |
| 命中策略 | 精确匹配 `exception_type` | `first` 类语义 |
| 无命中语义 | **block** | 未知类型/非法组合直接拒绝（符合 FR-007） |
| trace | 无 | `task_exceptions` 表即业务事实，不重复写规则 trace |
| 快照 | 落 `type / resolution`，无规则版本 | 一旦配置化，必须按 FR-008 快照矩阵版本 |
| 本期动作 | 矩阵登记 + 代码不变 | 不配置化、不接 explain |

**结论**

- RF 全程 **零新增规则表、零新增 `rule_type`、零新增求值器**（FR-009）。
- 异常处置是唯一需要 `disposition` 登记的新增项；其余能力均为「复用既有规则」或「非规则」。
- 若后续出现「按仓/租户差异化异常处置」需求，优先扩 `control_parameter` 因子；不得在前端另写判定。

---

## 2. 现状基线

### 2.1 已有能力（不改动）

- 步骤机：[useScanStepMachine.js](file:///d:/filework/excel-to-diagram/src/composables/useScanStepMachine.js) 维护 `stepIndex/stepStates/evidence`，本地 `match` 仅提前报错，最终以服务端 `scan_evidence` 为准。
- 扫码输入：[useScanGun.js](file:///d:/filework/excel-to-diagram/src/composables/useScanGun.js) 键盘楔入（字符间隔阈值 + Enter），[ScanInput.vue](file:///d:/filework/excel-to-diagram/src/components/mobile/ScanInput.vue) 自动聚焦、`inputmode="none"`、手输入口。
- 反馈：[FeedbackBanner.vue](file:///d:/filework/excel-to-diagram/src/components/mobile/FeedbackBanner.vue#L24-L28) success/error/warn 三档蜂鸣 + 震动 + 时长。
- 幂等：`client_token` 按任务生成并在成功/不可执行时清理；服务端确认接口按 `client_token` 去重，扫码证据不符返回 409。
- 任务队列：`/api/v1/task-board`（pool/mine/exceptions）+ 抢单（`claim_policy='claim'`）；RF 列表为手动刷新，当前无自动轮询，终态后不自动认领下一单。
- 权限与可见性：`/m` 与 `/m/task/:taskId` 均要求 `task:read`；候选池与「我的」由服务端 `_visible()` 按角色应用/角色/数据源过滤；动作能力由 `capabilities` 下发，前端不另建权限位。

### 2.2 约束

- 终端以工业 PDA 的 Android WebView 为主（Android 10+ / Chrome/WebView 90+），部分为平板浏览器；不能依赖原生 App。
- 设备分两类：**4" 480×800 + 实体键盘**（CSS 宽约 320px）与 **5.5–6" 720×1440 全触屏**（约 360–412 CSS px）；最低按 **320px** 设计，不假设 360px。
- **实体键盘为一级输入**：扫描键/Enter/Tab/方向键必须可完成主流程；扫码默认键盘楔入模式，不依赖厂商广播/Intent 模式。
- 国产机普遍无 GMS，WebView 不随系统自动升级；不依赖 `BarcodeDetector` 与相机扫码，采购要求 Android ≥13 且 WebView 可升级。
- 多用户共用同一台 PDA：本地数据必须按 `tenant + user` 隔离，登出即清理。
- 服务端接口形状不变（确认/异常已有 `client_token`），新增能力尽量前端闭环。

### 2.3 PDA UX 基线（研究结论）

> 依据：Zebra EC30/WS50 小屏规范、Material 3 触控目标、WCAG 2.1 对比度、现场作业可用性研究。逐条落到 RF-04/RF-06 验收。

| # | 规则 | 具体要求 | 依据 |
|---|---|---|---|
| U1 | 一屏一任务 | 每屏只做一件事；次要信息收进「信息」按钮，不堆同屏 | Zebra 小屏指南：任务拆分为连续屏，补充信息收起 |
| U2 | 扫描优先 | 进入步骤即聚焦扫描框；扫中自动跳步；手输入口二级可达 | 既有 RF 底座 |
| U3 | 触控目标 | ≥ 48×48dp；主操作 ≥ 56dp；相邻目标间距 ≥ 8dp；手套场景按 10mm 校验 | Material 3；Zebra 手套指 0.40in |
| U4 | 字号与对比 | 正文 ≥ 16px，关键数量 24–32px；正文对比 ≥ 4.5:1，大文本 ≥ 3:1；禁用浅灰说明字 | WCAG 2.1；现场强光研究 |
| U5 | 组合反馈 | 颜色 + 声音 + 震动同时给；噪音环境不得只靠声音 | 工厂现场 UX 研究 |
| U6 | 错误可改 | 错误文案说明「怎么改」，保留 `error_code`；本地先拦、服务端 409 兜底 | 既有 RF-06 |
| U7 | 拇指区 | 主操作固定底部；返回/取消右上文字链；顶部不做密集按钮 | 单手/戴手套研究 |
| U8 | 少输入 | 默认值、步进器、数字键盘；避免下拉与长表单；数量默认剩余量 | 现场作业研究 |
| U9 | 中断可续 | 每步自动存草稿；恢复提示明确；离线/待同步状态常驻可见 | RF-01/RF-02 |
| U10 | 键盘可达 | 焦点顺序稳定、焦点框可见；Enter 确认、Esc 返回；扫描键映射与软键盘抑制 | 4" 键盘机仍是主力形态 |

---

## 3. 功能需求

### 3.0 通用交互契约（所有 RF 页面共用）

> 本节是交互实现的唯一真源；RF-01 ~ RF-09 只描述差异，不重复定义。

**3.0.1 执行页状态机**

| 状态 | 进入条件 | UI 表现 | 可执行动作 | 允许的下一状态 |
|---|---|---|---|---|
| `loading` | 打开任务 / 恢复草稿中 | 骨架屏 + 任务号 | 返回 | `ready` / `blocking_error` |
| `ready` | 草稿恢复完成，无待扫步骤遗留 | 步骤列表 + 首步扫描框聚焦 | 扫描 / 手输 / 返回 | `scanning` |
| `scanning` | 当前步骤等待输入 | 扫描框高亮，进度 `n/N` | 扫描 / 手输 / 返回 | `scanning` / `submitting` / `recoverable_error` |
| `submitting` | 确认请求在途 | 确认键 loading，禁止重复点击 | 无（取消按 ABORTED 处理） | `terminal` / `queued` / `recoverable_error` / `blocking_error` |
| `queued` | 断网入队成功 | 横幅「已暂存，联网后自动提交」 | 返回列表 / 继续下一单 | `terminal` / `blocking_error` |
| `terminal` | 服务端返回终态 | 结果摘要 + 「继续下一单」 | 下一单 / 返回列表 | — |
| `recoverable_error` | 错扫 / 超量 / 证据不符 | 红色横幅 + 保留当前步骤与已扫证据 | 重扫 / 改数量 / 返回 | `scanning` / `submitting` |
| `blocking_error` | 409 任务已关闭、无权限、非作业任务 | 红横幅 + 仅返回 | 返回 / 刷新列表 | — |

规则：`submitting` 期间不得并发第二次提交；`queued` 与 `terminal` 不得回退到 `scanning`；状态切换必须同步更新 `data-rf-state` 属性，供 E2E 断言。

**3.0.2 键盘映射（`pda-keypad` 必测，其他 Profile 兼容）**

| 键 | 行为 | 约束 |
|---|---|---|
| `Tab` / `Shift+Tab` | 下一 / 上一可聚焦控件 | 顺序严格等于视觉顺序：头部 → 步骤列表 → 数量 → 确认键 |
| `Enter` | 触发当前主操作：扫描框内提交扫码值；确认键上执行确认 | 扫描值自带的 Enter 后缀不得重复触发一次提交 |
| `Esc` | 等同右上「返回」；有未提交草稿时二次确认 | 有 in-flight 请求时忽略 |
| `↑` / `↓` | 步骤列表内移动焦点 | 仅列表获得焦点时生效，不劫持滚动 |
| 数字键 | 数量输入 | 输入框 `inputmode="numeric"` |
| 扫描键 | 与服务端键盘楔入等价 | 扫描头模拟键入，无需业务映射 |

**3.0.3 焦点与软键盘**

- 进入 `ready` 自动聚焦扫描框；每次跳步后焦点回到扫描框；草稿恢复后焦点停在当前步骤扫描框，不聚焦数量框（防误触）。
- 扫描框与数量框在实体键盘场景下不得弹出软键盘：扫描框 `inputmode="none"`，数量框 `inputmode="numeric"` 且由用户显式点击才聚焦。
- 焦点框：2px 高对比描边 + 2px 外扩，任何背景可见（对比 ≥ 3:1）；所有可聚焦元素均有 `:focus-visible` 样式。
- 弹层（确认/OutboxSheet）打开时焦点移入弹层并锁定，关闭后归还触发元素。

**3.0.4 反馈时序（颜色 + 声音 + 震动三通道）**

| 结果 | 颜色 | 声音 | 震动 | 持续 |
|---|---|---|---|---|
| success | 绿 `#16A34A` | 短滴 80ms | 轻震 50ms | 600ms 后自动消失 |
| warn（重复扫描） | 琥珀 `#D97706` | 双滴 | 双短震 | 800ms |
| error（错扫/证据不符） | 红 `#DC2626` | 长鸣 400ms | 连续震 300ms | 保持至改对或返回 |
| offline_queued | 蓝 `#2563EB` | 无 | 单短震 | 横幅常驻至重放成功 |

- 颜色不得作为唯一通道；1m 外可辨（§2.3 U5）。
- 同一错误 1s 内不重复鸣叫；声音/震动受 `rf:prefs:{user}` 开关控制，关闭声音仍有视觉 + 震动。

**3.0.5 布局槽位与 CSS 变量**

| 变量 | `pda-keypad` | `pda-touch` | `tablet` | `desktop` |
|---|---|---|---|---|
| `--rf-font-base` | 16px | 17px | 18px | 20px |
| `--rf-font-qty` | 28px | 28px | 30px | 32px |
| `--rf-tap-min` | 48px | 48px | 48px | 44px |
| `--rf-primary-h` | 22vh | 20vh | 16vh | 12vh |
| `--rf-gap` | 8px | 8px | 12px | 12px |
| `--rf-row-h` | 56px | 56px | 64px | 64px |
| 单屏字段数 | 3 | 4 | 5 | 6 |

- 三段式：`header`（流程名 / 任务号 / 进度，固定 ≤ 56px）→ `body`（可滚动，单屏字段超限拆步骤）→ `footer`（确认 / 返回，固定）。
- 底部安全区：`padding-bottom: env(safe-area-inset-bottom)`；软键盘弹起时 footer 贴键盘上沿，确认键始终可达。
- 窄屏禁止横向滚动；长文本单行省略 + 点击展开，不换行挤压布局。

**3.0.6 危险操作**

- 仅「改批次/容器、强制过账、删除行」弹二次确认；普通确认不弹窗（RF-06）。
- 二次确认按钮默认焦点在「取消」，避免 Enter 误确认。

**3.0.7 下一步提示**

- 扫描框上方固定一行 `下一步：{动作} {目标}`，派生自 `useScanStepMachine.currentStep`（与步骤机同源，不新增状态）。
- 动作词表：扫库位 / 扫物料 / 扫批次 / 扫容器 / 扫序列号 / 改数量；目标取当前步骤目标值（已扫显示 `✓`）。
- 文案最多 1 行，超出省略；不占用底部主操作区。

**3.0.8 可选语音播报（TTS，M4 可选）**

- 默认关闭（`rf_tts_enabled=off`）；开启后仅在 `success / error / queued` 三态播报短句（≤ 8 字），复用 §3.0.4 结果判定。
- 单一入口 `useRfVoice.speak(text)`，内部使用 `speechSynthesis`；不可用时静默降级，不阻断扫描。
- 需先在目标 PDA WebView 做 POC（中文语音包 / 离线可用性），未通过不启用。

---

### RF-01 步骤级断点恢复（P0）

**Description**：系统 MUST 在本机按「租户 + 用户 + 任务」保存扫码进度草稿，并在重新进入任务时恢复；草稿与服务端任务状态不一致时必须丢弃并提示。

**状态与存储**
- Key：`rf:progress:{tenant}:{user}:{taskId}`，值为 JSON v1：
  ```json
  {
    "v": 1, "taskId": "123", "stepIndex": 2,
    "evidence": { "location_code": "A-01-02", "item_code": "SKU001" },
    "qty": "10", "fingerprint": "fnv1a:1a2b3c4d", "savedAt": "2026-12-03T09:30:00+08:00"
  }
  ```
- 触发保存：每次扫码成功、数量输入变更（300ms 防抖）、页面 `visibilitychange` 隐藏时。
- 恢复条件（全部满足）：任务状态 ∈ `ready|claimed|in_progress`；`workFingerprint` 与当前一致；草稿未过期（TTL 12h）。
- 指纹：对 `{task_id, qty_remaining, from_location.code, to_location.code, item.code, batch.batch_no, handling_unit.hu_no, step_keys}` 做 canonical JSON（键排序、`null/undefined` 归一为 `''`）后取 **FNV-1a 32 位**，编码为 `fnv1a:xxxxxxxx`。必须同步实现，不用 `crypto.subtle`。`status` 不参与指纹（`ready → claimed/in_progress` 属正常流转），只用允许状态集合校验。
- 清理时机：确认成功、任务关闭/取消、用户点「重新扫码」、登出、TTL 过期、指纹不一致。
- 容量：每用户最多 20 条，单条 ≤ 8KB，超出按 `savedAt` LRU 淘汰或丢弃。
- 降级：`localStorage` 抛异常（隐私模式 / 配额满）时 `enabled=false`，功能静默关闭，不影响作业。
- 多标签：同一任务以 `savedAt` 较新者为准，旧草稿不得覆盖新草稿。

**Acceptance Criteria**
- AC1：扫完 2/3 步后刷新页面或锁屏再进入，焦点停在第 3 步，前两步证据与已录入数量保留，进度显示 `3/3`。
- AC2：换电池后重新登录进入原任务，若任务仍可执行则恢复；若任务已 `completed/cancelled`，草稿被清除且不报错。
- AC3：任务剩余数量被他人改变（指纹不一致）时，不恢复草稿，提示「任务已变化，请重新扫码」并从第 1 步开始。
- AC4：确认成功后再次进入同一任务，无残留草稿、无旧证据。
- AC5：同一设备切换用户后，看不到上一用户的草稿。
- AC6：`localStorage` 不可用时（隐私模式模拟），作业流程正常，无报错弹窗。
- AC7：草稿结构损坏（非法 JSON / `v` 不符 / `stepIndex` 越界 / 步骤 key 不匹配）时丢弃并从第 1 步开始，不抛异常。

**接口契约**

1. `useScanStepMachine` 新增 `restore({ stepIndex, evidence }) → boolean`：仅当快照步骤 key 是当前步骤列表的前缀时生效；生效时清空 `stepStates/evidence`，把 `[0, stepIndex)` 标记为 `ok` 并回填证据，`stepIndex = n`；否则返回 `false` 且不改状态。
2. 新增 `useRfDraft({ taskId, work, task, steps })`，返回 `{ enabled, restore(), save({ stepIndex, evidence, qty }), clear() }`：
   - `enabled`：身份键齐全且 `localStorage` 可读写。
   - `restore()`：读草稿 → `JSON.parse` 容错 → 校验 `v === 1`、TTL、任务状态、指纹 → 调 `machine.restore()` → 返回 `{ status: 'none'|'restored'|'stale'|'expired', qty: '' }`；`restored` 时 `qty` 回填 `form.qty`；`stale/expired` 自动删除草稿。
   - `save()`：仅当 `stepIndex > 0` 或 `evidence` 非空时写入；任一异常静默。
   - `clear()`：删除当前任务 key。
3. 接线（`MobileTaskExecute`）：`load()` 在 `openTask` 成功后先 `restore()`，`status === 'restored'` 时保留 `stepIndex` 并提示「已恢复第 N 步」；`onScan` 成功 / `form.qty` 变更（300ms 防抖）/ `visibilitychange → hidden` 调 `save()`；`submitConfirm` 成功、`restartSteps()`、任务进入终态时调 `clear()`。

---

### RF-02 离线确认队列与重放（P1）

**Description**：系统 MUST 在断网或网络错误时把「确认执行 / 异常上报」暂存到本地队列，联网后按序自动重放；业务性 4xx 错误必须停止重试并保留上下文。

**可离线动作白名单**：`task_confirm`、`task_exception`。**必须在线**：认领（claim）、任务列表刷新、跨仓调拨、强制过账、改批次/容器。

**队列存储**：IndexedDB 数据库 `rf-offline`，对象仓库 `outbox`，`keyPath=opId`：

| 字段 | 说明 |
|---|---|
| `opId` | 即 `client_token`，重放幂等键 |
| `taskId` / `type` | `confirm` / `exception` |
| `payload` | 原始请求体（含 `client_token`） |
| `createdAt` / `attempts` / `nextAttemptAt` | 重排与退避 |
| `status` | `pending` / `sending` / `failed` |
| `lastError` | 最后一次错误码/文案 |

- 索引：`by_status_nextAttemptAt(status, nextAttemptAt)`；重放只查 `status='pending'` 且 `nextAttemptAt <= now`，禁止全表扫描（见 §1.7）。
- 单条 `payload` ≤ 8KB，超限拒绝入队并提示。

**规则**
- 入队判定（先尝试后判定）：`navigator.onLine === false` 时直接入队、不发请求；否则正常发请求，仅当 `res.success === false && !res.httpStatus && errorCode ∈ {NETWORK_ERROR, TIMEOUT}` 入队。`ABORTED`（用户取消）、`PARSE_ERROR`（已收到响应）不入队。超时入队是安全的：`client_token` 保证服务端幂等。
- 重放触发：`online` 事件、应用回到前台、进入 `/m`、30s 定时器；按 `createdAt` + `opId` 串行，同一时刻只允许 1 个 in-flight。
- 退避：2s → 5s → 15s → 60s，最多 5 次；仍失败标记 `failed` 并横幅提示「有 N 条待补提交，请到任务页处理」。
- 业务错误（409/422 等）：立即停止重试，标记 `failed`，刷新任务详情，提示具体原因（如「任务已关闭/超量」）；payload 与证据保留，供人工处理，不自动重放。
- 幂等：`client_token` 从内存改为 `localStorage` 持久化（`rf:token:{tenant}:{user}:{taskId}`），跨刷新复用；确认成功或业务性不可执行时清除。`localStorage` 不可用时退回内存并**禁用离线队列**（否则重放会破坏幂等）。
- 可用性降级：IndexedDB 不可用（隐私模式/配额/被禁用）时禁用离线队列并在确认页提示「当前离线不可提交」，不放宽为普通请求。
- 队列项成功后：删除本地草稿、清除 token、若当前页是该任务则刷新状态；离线期间 UI 显示「已暂存，联网后自动提交」，恢复后给一次性汇总提示。

**Acceptance Criteria**
- AC1：断网时确认，界面提示已暂存，任务列表保留该任务，本地队列可见 1 条 `pending`。
- AC2：恢复网络 10s 内自动重放成功，任务状态刷新为服务端最新值，且服务端只有一笔过账。
- AC3：重放遇到 409（任务已被他人完成），停止重试并提示原因，队列标记 `failed`，不删除证据、不重复提交。
- AC4：离线暂存后刷新页面/重启浏览器，队列与 `client_token` 仍在，恢复网络后可继续重放。
- AC5：登出后本地队列、草稿、token、埋点缓冲全部清理（防跨用户泄露，不提供保留选项）。
- AC6：请求超时（`TIMEOUT`）入队后重放，服务端仅 1 笔记录。
- AC7：`/m` 顶部横幅可进入待补提交列表，对 `failed` 项可重试或丢弃（丢弃需二次确认，丢弃后不再重放）。

**实现要点**：新增 `src/services/offlineQueue.js`（IDB 封装 + 重放器）与 `src/composables/useOnlineStatus.js`；重放器挂载在 [MobileLayout.vue](file:///d:/filework/excel-to-diagram/src/layouts/MobileLayout.vue)，覆盖 `/m` 下所有页面而不依赖执行页；`mobileTaskStore.submitConfirm/submitException` 统一走「失败分类 → 入队」；新增 `src/components/mobile/OutboxSheet.vue` 承载失败项列表与「重试/丢弃」；不在 Service Worker 中做业务逻辑（避免升级不可控）。

---

### RF-03 作业度量埋点（P1）

**Description**：系统 MUST 采集 RF 作业关键事件，支持按版本、终端 Profile、任务类型对比效率与质量。

**事件**

| 事件 | 关键字段 |
|---|---|
| `rf_task_open` | task_id, task_kind, terminal_profile, resume（bool） |
| `rf_step_scan` | task_id, step_key, result(ok/error), duration_ms, input_mode(gun/camera/manual) |
| `rf_confirm_submit` | task_id, result, duration_ms, error_code, offline（bool） |
| `rf_exception_report` | task_id, exception_type |
| `rf_offline_enqueue` / `rf_offline_replay` | task_id, op_type, attempts, result |

**规则**
- 事件信封：`{ event_id, type, ts, app_version, session_id, props }`；`event_id` 由前端生成（复用 `newClientToken()`），服务端按 `event_id` 去重；`props` 只放上表字段。
- 前端缓冲：内存 + `localStorage`（上限 200 条，超出丢最旧并累加 `dropped`），每 20 条或 10s 批量上报；`pagehide` 用 `sendBeacon`。
- 上报失败静默丢弃并计数，不阻塞作业；埋点不得包含条码值、客户名称、库位编码等业务明文（`task_id` / `step_key` / `terminal_profile` 足够）。
- 指标口径：每行确认点击数、错扫率（`rf_step_scan error / total`）、平均行时长、任务完成时长、恢复使用率。

**Acceptance Criteria**
- AC1：完成一次 3 步扫码 + 确认，可查到 1 条 `rf_task_open`、3 条 `rf_step_scan`、1 条 `rf_confirm_submit`。
- AC2：断网完成确认，`rf_confirm_submit.offline=true`，重放成功后补一条 `rf_offline_replay`。
- AC3：埋点接口超时/500 时作业流程不受影响（无弹窗、无阻塞）。

**落点**：新增 `POST /api/v1/rf/telemetry`（批量信封、`event_id` 幂等、≤64KB、独立表保留 90 天），不使用 `task_events` / `audit`（见 TBD-1）。本规格只约束前端事件形状与批量策略。

---

### RF-04 终端 Profile 与角色自适应（P2）

**Description**：系统 SHOULD 按设备形态渲染不同密度与控件尺寸，菜单仍由 RBAC 收敛（菜单即权限）。

- 四档内置 Profile：`pda-keypad`（4" 键盘机，默认）、`pda-touch`（5.5–6" 全触屏）、`tablet`、`desktop`；判定顺序：用户手动覆盖（`rf:profile:{user}`）> `capabilities.ui_profile` > 屏宽 + 输入形态（< 600px 且存在实体键盘 = `pda-keypad`；< 600px = `pda-touch`；600–1024px = `tablet`；> 1024px = `desktop`）。不新建控制参数服务（TBD-6）。
- 差异项：字号基准（`pda-keypad` 16px / `pda-touch` 17px / tablet 18px / desktop 20px）、确认键高度（22%/20%/16%/12% 视口）、单屏字段数（3/4/5/6）、列表行高、是否显示物料图、键盘导航开关。
- 只做 CSS 变量 + `data-rf-profile` 属性，不做可视化编辑器；Profile 默认值随构建发布，不依赖后端配置。
- 角色差异不新增权限模型，仅按 `task:read` 与任务类型过滤菜单；主管视图不在本期。

**Acceptance Criteria**
- AC1：320×568（4" 键盘机）下无横向滚动、确认键固定底部且高度 ≥ 22vh、单屏字段 ≤ 3 行、字号 ≥ 16px；360×640 下字段 ≤ 4 行。
- AC2：手动切换 Profile 后立即生效并持久化，刷新不丢。
- AC3：无 `task:read` 权限的用户无法进入 `/m` 与任务详情（现状保持）。
- AC4：无手动覆盖时按视口宽度判定；旋转/缩放后 200ms 内重算并切换（去抖）。
- AC5：仅用实体键盘（Tab/Enter/方向键/扫描键）可完成「选任务 → 扫描 → 确认」主流程，焦点框始终可见。

---

### RF-05 相机扫码与 GS1 解析（P2，条件项）

**Description**：当终端无硬件扫描头或客户明确要求时，系统 SHOULD 支持摄像头扫码，并能解析常用 GS1 AI；默认关闭，由参数 `rf_camera_scan_enabled` 控制。

- 实现：优先 `BarcodeDetector`（Chrome/Android WebView 支持时），不支持则隐藏入口；不引入大型解码库。摄像头与 `BarcodeDetector` 均要求安全上下文：`window.isSecureContext !== true` 时直接隐藏入口（PDA 常见 `http://` 内网地址）。
- GS1 解析为纯函数 `parseGs1(value) → { gtin, batch, expiry, serial, qty, sscc } | null`：支持括号可读形式 `(01)...` 与原始 FNC1 形式（分隔符 `\x1D`）；仅识别 AI 01/10/17/21/30/00，未识别到任一 AI 返回 `null`；不做校验位强校验（保留原值）。解析结果只作为扫码步骤 `evidence` 的候选来源，匹配仍走 `defaultScanSteps` 的 `match`。
- 相机与键盘楔入并存：焦点仍在扫描框，相机仅作为扫码值来源；失败回落手输入口。
- **PDA 默认不启用**：4" 键盘机与 Android WebView / OpenHarmony ArkWeb 下隐藏入口（`BarcodeDetector` 不可依赖）；仅平板/手机且 `isSecureContext` + `BarcodeDetector` 可用时显示。
- 隐私：不保存图像、不做录像，帧仅在本地解码。
- **辅助条码（TBD-8）**：一物多码场景依赖服务端 `scan_targets.item.alt_codes`（多值）下发，`defaultScanSteps` 才接受辅助条码匹配；当前无条码主数据表，**未实现前前端不得维护条码映射表或做假容错**。GS1 解析仍按本任务 P2 范围处理。

**Acceptance Criteria**
- AC1：参数关闭时无相机入口，键盘楔入行为不变。
- AC2：`parseGs1('(01)06901234567892(10)B2026(17)261231(30)10')` 返回 GTIN/批次/效期/数量四个字段。
- AC3：GS1 解析失败时按原始字符串走既有匹配逻辑，不阻断。

---

### RF-06 交互规范补齐（P1，打磨项）

- **布局**：头部只保留流程名、任务号、进度（`2/3`）；确认键贴底、全宽、高 ≥ 20vh、位置固定；取消/返回移至右上文字链；单屏字段 > 4 行时拆步骤而不是缩小字号。
- **反馈偏好**：用户可开关声音/震动（`rf:prefs:{user}`），默认全开；三档反馈保持 success 短滴/轻震、error 长鸣/连续震、warn 双滴。
- **文案**：错误码映射为「怎么办」句式（如 `TASK_QTY_EXCEEDED` → 「数量超出剩余 3，请改为 3 或更少」），保留 `error_code` 供排障。
- **高风险二次确认**：仅改批次/容器、强制过账、删除行三类动作弹确认；普通确认不弹窗。
- **防重复扫描**：同一步骤 500ms 内相同值视为重复扫描，忽略并提示「已扫过」。

**Acceptance Criteria**
- AC1：戴手套触控目标 ≥ 48dp，主操作 ≥ 56dp；确认键在 320×568、360×640 与 800×1280 下均固定底部。
- AC2：关闭声音后无蜂鸣、仍有视觉与震动；偏好刷新后保持。
- AC3：超量错误文案包含「改为 N 或更少」且保留当前扫码上下文。
- AC4：500ms 内重复扫同一码只计一次成功。

---

### RF-07 非移动类任务与列表过滤（P2，轻量项）

**Description**：`/m` 列表 MUST 只展示 RF 可执行任务；非移动类任务不得以可点击态进入执行页（当前会返回 `TASK_NOT_WORK_TASK` 409）。

- **可执行判定**：仅移动类（pick / putaway / replenish / move / stage）具备 `warehouse_tasks` 行，可走现有 `/tasks/{id}/work` 与确认链路。
- **M5-A 列表过滤**：`listWorkItems` 增加任务类型白名单（或消费服务端 `capabilities.rf_supported`）；非移动类默认不显示；若需保留可见性，置灰并提示「请使用桌面端」，点击不得进入执行页。
- **M5-B 盘点最小闭环（待产品确认）**：`wms_count` 仅做「扫库位 → 扫物料 → 显示账面数 → 输入实盘数 → 提交结果行」，不含盲盘/复盘/差异审批；复用非移动 confirm 载荷，详情端点扩展返回结果行结构。
- **不做**：包装 / 检验 / VAS / 验收的 RF 表单（保持桌面端）。

**Acceptance Criteria**
- AC1：非移动类任务不出现在可抢池/我的列表。
- AC2：若保留展示，点击给出明确提示，不出现 409 弹窗。
- AC3（M5-B）：盘点提交后结果行落库，重复提交按 `client_token` 幂等。

---

### RF-08 序列号扫码（P1，小改动）

**Description**：序列号 tracked 物料 MUST 在 RF 步骤中包含序列号扫码，避免确认时服务端证据缺失。

- **步骤**：`defaultScanSteps` 消费 `scan_targets.serial.required`，在 item 之后、batch 之前追加 `serial_no` 步骤。
- **证据**：`evidence.serial_no`（单件字符串）；多件用 `evidence.serial_no_list`（按扫描顺序的数组）。`assert_scan_evidence` 增加校验：序列号属于当前物料、不得重复、逐件模式数量与序列号数一致。
- **交互**：重复序列号即时拒绝（本地校验 + 服务端校验双保险）；`serial.required=false` 时不显示该步骤。
- **模式**：参数 `rf_serial_scan_mode = per_item | none`，默认 `per_item`（按件扫）；`none` 仅允许未启用序列号强控的场景。
- **不做**：序列号追溯视图、混批序列号拆分。

**Acceptance Criteria**
- AC1：`serial_tracked` 任务出现序列号步骤；扫错物料的序列号即时报错。
- AC2：重复扫同一序列号被拒且不跳步。
- AC3：非 tracked 任务步骤与现状一致；`rf_serial_scan_mode=none` 时无序列号步骤。

---

### RF-09 任务池自动刷新与连续作业（P2，可选）

**Description**：列表页在可见时自动刷新任务池；任务完成后可一键「继续下一单」，但 MUST NOT 静默自动抢单。

- **自动刷新**：`/m` 列表可见时每 15s 拉取当前视图（pool / mine）；`document.hidden` 时暂停，回前台或 `online` 事件立即刷新一次；同视图请求 in-flight 去重，失败静默跳过本轮、不弹错。
- **连续作业**：任务进入终态后，执行页展示「继续下一单」按钮；点击按当前列表排序取首条可抢任务，复用既有 `claimThenOpen`（`assign_policy='claim'` 时先 `claimTask`）；无可抢任务时提示「暂无待作业任务」并回列表。
- **默认不自动抢单**：`rf_auto_next` 默认 `off`。开启后仅在「任务终态 + 当前视图为可抢池」时自动进入下一条，仍受 `claim` 规则与 409 校验约束；任何时候都不得跳过服务端可见性过滤。
- **权限**：沿用路由 `task:read`、服务端 `_visible()` 与 `claim` 规则，不新增权限位或角色。
- **不做**：跨仓/跨班组调度、按绩效自动配单（对标 Oracle 后台 AI 配单属调度层，不在 RF 端实现）。

**Acceptance Criteria**
- AC1：列表可见时 15s 刷新，页面隐藏时停止；回前台/恢复网络立即刷新。
- AC2：「继续下一单」只对服务端返回的可抢任务生效；连续点击不产生重复认领。
- AC3：`rf_auto_next=off` 时终态只回列表，不自动进入下一条；`on` 时无任务给出明确提示。

---

### RF-10 熟练度双模式（P0，M1，v0.9 新增）

**Description**：系统 SHOULD 提供「引导模式 guided / 熟练模式 fast」两档操作节奏，兼顾新手上手与熟练工效率；两档均不得绕过服务端证据校验与幂等。

**存储与切换**
- `rf:prefs:{user}` 内 `mode: 'guided' | 'fast'`，默认 `guided`；与声音/震动同对象，由 `useRfPreferences` 单一读取。
- 默认用户可切换；生产建议加「准确率 / 主管授权」门槛，本期先用本地开关（不新增权限位），灰度后再定。

**行为差异**
- guided：步进锁死（未扫完不显示/禁用确认键）、异常需显式确认、全量提示（下一步提示 + 语音若开启）。
- fast：允许提前给出确认键、减少二次确认与步骤停顿；保留错误硬阻断与全量提示中的关键项。
- 两档都保留：`client_token` 幂等、`scan_evidence` 服务端校验、`TASK_QTY_EXCEEDED` 等硬拦截。

**不做**：按绩效自动升降级（属调度 / 绩效域）。

**AC**
- AC1：guided 下步骤未完成时确认键禁用；fast 下可提前确认，但服务端证据不符仍 409 拦截。
- AC2：切换模式刷新后保持；默认 `guided`。
- AC3：fast 下错扫 / 证据不符仍硬阻断并保留已扫证据。
- AC4：两模式均不改变幂等与离线队列行为。

### RF-11 异常与数量治理（P0，M1）

**Description**：每屏常驻异常入口；数量到达目标自动截止；短拣必须走异常复核，不得静默跳过。

**常驻异常入口**
- 执行页头部固定「异常」按钮，打开 `ExceptionSheet`；类型来自 `exceptions.allowed_types`（服务端 `EXCEPTION_MATRIX` 派生），不前端硬编码。
- 提交复用 `mobileTaskStore.submitException(payload)`；`capabilities.can_report_exception=false` 时隐藏或禁用。
- 异常上报断网按 RF-02 白名单入离线队列。

**数量截止**
- 数量输入上限为 `work.qty_remaining`；达到目标自动停止累加并提示「已满足计划数量」。
- 超量提交由服务端 `TASK_QTY_EXCEEDED` 兜底拦截。

**短拣与未处置异常**
- 剩余数量不足时选 `short_pick` 异常；`RESOLUTION_STATUS.manual_review` 使任务保持 `blocked`，形成授权 / 复核路径，不得静默完成或改数量绕过。
- `TASK_EXCEPTION_OPEN`（409）：存在未处置异常时阻止完成并跳转异常视图展示 `exceptions.open`。

**不做**：异常处置审批流（复核在桌面端 / 后台），RF 只发起。

**AC**
- AC1：异常入口在可作业状态常驻，且不打断当前步骤。
- AC2：类型与 `allowed_types` 完全一致；`can_report_exception=false` 时隐藏/禁用。
- AC3：数量达到 `qty_remaining` 自动停止且可确认；超量被 `TASK_QTY_EXCEEDED` 拦截。
- AC4：提交 `short_pick` 后任务 `blocked`，再次确认返回 `TASK_EXCEPTION_OPEN`。
- AC5：异常上报纸质断网时进入离线队列。

---

## 4. 本地存储与清理

| 数据 | 位置 | Key / DB | TTL / 上限 | 清理时机 |
|---|---|---|---|---|
| 扫码草稿 | localStorage | `rf:progress:{tenant}:{user}:{taskId}` | 12h / 每用户 20 条 | 确认成功、任务关闭、重新扫码、登出 |
| 幂等 token | localStorage | `rf:token:{tenant}:{user}:{taskId}` | 随草稿 | 成功/不可执行/登出 |
| 离线队列 | IndexedDB | `rf-offline/outbox` | 7 天 / 200 条 | 重放成功、用户手动清理、登出 |
| 终端 Profile 覆盖 | localStorage | `rf:profile:{user}` | 长期 | 用户修改 |
| 反馈偏好 | localStorage | `rf:prefs:{user}` | 长期 | 用户修改 |
| 埋点缓冲 | localStorage | `rf:telemetry` | 200 条 | 上报成功 / 丢弃 |

- 所有本地数据必须含 `tenant`、`user` 维度，读写前校验当前会话一致。
- 登出时清理草稿、token、离线队列、埋点缓冲（不做跨用户保留；避免上一位作业员的任务证据泄露）。

---

## 5. 接口与错误处理

- 复用现有：`POST /api/v1/wms-tasks/{id}/confirm`、异常上报；服务端 `client_token` 唯一键与 409 证据校验不变（[wms_task_confirm_api.py](file:///d:/filework/excel-to-diagram/meta/api/wms_task_confirm_api.py#L36-L50)）。
- 新增：`POST /api/v1/rf/telemetry`，批量事件，`event_id` 幂等，失败不影响作业（见 TBD-1）。
- 错误分类（对齐 httpClient 返回值）：
  - `NETWORK_ERROR` / `TIMEOUT`（无 HTTP 响应）→ 白名单动作入队；其他动作提示重试。
  - 409 / 422 等业务错误 → 停止重试、刷新任务、展示中文原因，不自动重放。
  - 5xx（有 HTTP 响应）→ 不入队，提示「服务异常，请稍后重试」，避免故障期放大重放。
  - 401 → 跳登录并保留队列（token 刷新后重放）。
  - `ABORTED` / `PARSE_ERROR` → 不入队；前者视为用户取消，后者按系统错误提示。

---

### 5.1 错误码文案表（`errorCopy.js` 唯一真源）

> 文案统一「怎么办」句式，保留 `error_code` 供排障；表中未列出的错误码回落到「操作失败，请重试或联系主管」。错误码来自 `work_execution_service` 既有抛出点，不新增业务码。

| 错误码 | 类别 | 文案 | 前端处置 |
|---|---|---|---|
| `TASK_SCAN_EVIDENCE_INCOMPLETE` | 可改 | 还缺{缺少项}，请继续扫描 | 保持当前步骤 |
| `TASK_SCAN_LOCATION_MISMATCH` | 可改 | 库位不符，请核对后重扫库位码 | 重扫当前步骤 |
| `TASK_SCAN_ITEM_MISMATCH` | 可改 | 物料不符，请核对后重扫物料码 | 重扫当前步骤 |
| `TASK_SCAN_BATCH_MISMATCH` | 可改 | 批次不符，请核对后重扫批次码 | 重扫当前步骤 |
| `TASK_SCAN_HU_MISMATCH` | 可改 | 容器码不符，请核对手持单元后重扫 | 重扫当前步骤 |
| `TASK_QTY_EXCEEDED` | 可改 | 数量超出剩余 {n}，请改为 {n} 或更少 | 聚焦数量框 |
| `TASK_SERIAL_NOT_FOUND` | 可改 | 序列号不存在或不属于该物料，请核对后重扫 | 重扫序列号 |
| `TASK_SERIAL_MISMATCH` | 可改 | 序列号数量与确认数量不一致（已扫 {x} / 需要 {y}） | 补扫或删除 |
| `TASK_SERIAL_STATUS_INVALID` | 阻断 | 该序列号状态不可移动，请联系主管 | 保持并提示 |
| `TASK_SERIAL_LOCATION_MISMATCH` | 可改 | 序列号不在当前库位，请核对后重扫 | 重扫序列号 |
| `TASK_NOT_WORK_TASK` | 阻断 | 该任务需在桌面端处理 | 返回列表 |
| `TASK_STATUS_INVALID` | 阻断 | 任务状态已变化（当前 {status}），请刷新列表 | 返回并刷新 |
| `TASK_NOT_FOUND` | 阻断 | 任务不存在或已被移除 | 返回列表 |
| `TASK_PAYLOAD_INVALID` | 可改 | 提交内容不完整，请重新核对后提交 | 保留上下文 |
| `TASK_TOKEN_REQUIRED` | 本地 | 本地校验异常，请重新打开任务 | 重新打开 |
| `TASK_USE_PRODUCTION_REPORTING` | 阻断 | 该任务需通过生产报工完成 | 返回列表 |
| `TASK_EXCEPTION_OPEN` | 阻断 | 存在未处置异常，请先处理异常 | 跳转异常视图 |
| `TASK_EXCEPTION_NOT_FOUND` | 阻断 | 异常记录不存在，请刷新后重试 | 刷新详情 |
| `TASK_EXCEPTION_MATRIX_INVALID` | 可改 | 该异常类型不支持，请刷新后重试 | 重新选择类型 |
| `NETWORK_ERROR` / `TIMEOUT` | 传输 | 网络不可用，已暂存，联网后自动提交 | 白名单动作入队 |
| `ABORTED` | 传输 | 已取消 | 不入队 |
| `PARSE_ERROR` | 系统 | 系统返回异常，请重试 | 不入队 |
| `RF_LOCAL_DUP_SCAN` | 本地 | 已扫过，请扫下一步 | 忽略本次 |
| `RF_LOCAL_STALE_DRAFT` | 本地 | 任务已变化，请重新扫码 | 清草稿重扫 |
| `RF_LOCAL_NO_PERMISSION` | 本地 | 无作业权限，请联系主管 | 返回 |
| `RF_LOCAL_STORAGE_DISABLED` | 本地 | 本机无法保存进度，请一次完成 | 继续作业 |

约束：本地伪码统一 `RF_LOCAL_*` 前缀，只用于 UI 提示，不作为业务错误码上报；文案中的 `{n}` / `{x}` / `{y}` / `{status}` 取自服务端响应字段，缺失时省略括号内容。

---

## 6. 非功能需求

- **性能**：预算、约束与 P-AC 见 §1.7；RF 新增代码不得产生 > 50ms 的可归因长任务。
- **可用性**：弱网（RTT 2s、10% 丢包）下操作可继续，不出现阻塞式弹窗；断网标识常驻但克制。
- **兼容**：Chrome/Android WebView ≥ 90；不支持 IndexedDB 时**禁用离线队列**并提示「当前离线不可提交」，不降级为 localStorage 队列（避免幂等与容量双重风险）。
- **包体**：RF 增量代码 gzip < 20KB；RF-05 不引入解码库，仅用平台 `BarcodeDetector`。
- **触控**：所有可点目标 ≥ 48dp，手套操作可命中。
- **安全**：本地数据按租户/用户隔离；埋点不含条码与客户明文；不透传原始 payload 到日志。
- **可观测**：队列长度、重放成功率、草稿恢复率纳入埋点。

---

## 7. 验收与灰度

- **单测**（`npm run test:run -- <path>`）：
  - `src/composables/__tests__/useScanStepMachine.spec.js`（扩展 `restore()`：前缀匹配、越界拒绝、证据回填）
  - `src/composables/__tests__/useRfDraft.spec.js`（指纹一致/不一致、TTL、LRU、损坏 JSON、localStorage 抛异常）
  - `src/services/__tests__/offlineQueue.spec.js`（注入 `idbFactory`；网络错误入队、4xx 停止、退避序列、串行重放）
  - `src/utils/__tests__/gs1.spec.js`（括号形式、FNC1 形式、无 AI 返回 null）
  - `src/stores/__tests__/mobileTaskStore.spec.js`（token 持久化与清除；列表任务类型白名单）
  - `src/adapters/work/__tests__/defaultScanSteps.spec.js`（序列号步骤生成、`serial.required=false` 不生成）
  - `src/views/mobile/__tests__/MobileTaskList.spec.js`（15s 可见轮询、隐藏暂停、回前台立即刷新、in-flight 去重、继续下一单）
  - `src/composables/__tests__/useRfPreferences.spec.js`（guided/fast 读取、默认 guided、刷新后保持）
  - `src/components/mobile/__tests__/ExceptionSheet.spec.js`（类型来自 `allowed_types`、`can_report_exception=false` 禁用、调用 `submitException`）
  - `src/views/mobile/__tests__/MobileTaskExecute.spec.js`（数量截止、短拣 blocked、`TASK_EXCEPTION_OPEN` 跳转、下一步提示与步骤机一致）
- **组件测试**：`ScanInput` 重复扫描抑制、`FeedbackBanner` 偏好开关（关闭声音仍震动）、`OutboxSheet` 重试/丢弃/二次确认、`ExceptionSheet` 类型白名单与禁用态。
- **PDA UX 验收**（对应 §2.3 U1–U10，手动 + E2E 结合）：
  - 视口 320×568 与 360×640 下执行页无横向滚动，单屏字段分别为 ≤3 / ≤4（RF-04 AC1）。
  - 触控目标 ≥48×48dp、主操作（确认）≥56dp；确认键在 310–400px 宽区间均固定底部且不被软键盘顶出视口（RF-06 AC1）。
  - 纯实体键盘流：Tab/Shift-Tab 焦点顺序符合视觉顺序、Enter 触发当前主操作、Esc 返回、扫描键输入自动跳步；焦点框始终可见；**不出现软键盘**（U10、RF-04 AC5）。
  - 反馈不为纯颜色：成功/失败同时有颜色 + 声音 + 震动，且 1m 外可辨（U5）。
  - 强光模式（亮度 100%）下正文与背景对比度抽检 ≥4.5:1，关键数量字号 ≥24px；戴 10mm 手套可命中所有主操作（U3/U4）。
  - 弱网/断网时草稿本地可见并有「已保存于本机」提示，恢复联网后可续做（U9）。
- **E2E**：断网确认 → 恢复网络 → 单笔过账；扫 2 步 → 刷新 → 第 3 步恢复；409 重放停止；完成任务 → 点「继续下一单」进入下一条；叠加键盘流场景（仅用键盘完成「选任务 → 扫描 → 确认」）。
- **熟练度双模式（RF-10）**：guided 下未完成步骤确认键禁用；fast 下可提前确认但服务端证据不符仍 409；切换后刷新保持，默认 guided。
- **异常与数量治理（RF-11）**：异常入口在所有可作业状态常驻且不打断步骤，类型与 `allowed_types` 一致；`can_report_exception=false` 时隐藏/禁用；数量达到 `qty_remaining` 自动停止，超量被 `TASK_QTY_EXCEEDED` 拦截；提交 `short_pick` 后任务 `blocked`，再次确认返回 `TASK_EXCEPTION_OPEN`。
- **下一步提示（§3.0.7）**：提示文案与 `useScanStepMachine.currentStep` 每步同步，不新增状态。
- **可选 TTS（§3.0.8，M4）**：`rf_tts_enabled=off` 时不播报；开启且 `speechSynthesis` 不可用时静默降级，不阻断扫描。
- **灰度**：先对 1 个仓 1 个班组开启 RF-01/02，采集 2 周基线（每行点击、错扫率、行时长）后单变量放量；RF-05 默认关闭。
- **回滚**：`src/config/rfFlags.js`（M1）→ 控制参数（灰度前）：`rf_resume_enabled`、`rf_offline_queue_enabled`、`rf_camera_scan_enabled`、`rf_auto_next`、`rf_mode_default`、`rf_exception_entry_enabled`、`rf_tts_enabled`，关闭即回旧行为。

---

## 8. 优先级与里程碑

| 里程碑 | 内容 | 依赖 |
|---|---|---|
| M1 | RF-01 步骤级恢复 + RF-06 布局/反馈打磨 + RF-10 熟练度双模式 + RF-11 异常与数量治理 | 无（纯前端；异常类型/数量均来自既有服务端能力，见 §1.6） |
| M2 | RF-02 离线队列 + token 持久化；RF-03 埋点；RF-09 自动刷新 + 连续下一单（可选） | 离线队列无外部依赖；埋点需新增 `/api/v1/rf/telemetry`（见 TBD-1）；RF-09 复用 `task-board` 与 `claim`，无后端改动 |
| M3 | RF-04 终端 Profile | 无（宽度 + 本地覆盖；默认值取 `capabilities.ui_profile`，见 TBD-6） |
| M4 | RF-05 相机扫码 + GS1（+ 可选 TTS，`rf_tts_enabled` 默认 off） | 客户设备/条码规范确认（TBD-3 / TBD-4）；TTS 需 WebView POC |
| M5 | RF-07-A 列表过滤 + RF-08 序列号扫码（+ RF-07-B 盘点最小闭环，待产品确认，默认盲盘） | 序列号需服务端证据校验扩展；盘点需产品定范围 + `blind_count` 任务元数据（TBD-9） |

---

### 8.1 追溯矩阵（需求 → 任务 → 测试）

| 需求 | 里程碑 | 执行方案任务 | 主要验证 |
|---|---|---|---|
| RF-01 步骤级恢复 | M1 | T1 / T2 / T3 | `useScanStepMachine.spec`、`useRfDraft.spec`、E2E 刷新恢复 |
| RF-02 离线队列 | M2 | T6 / T7 / T8 | `offlineQueue.spec`、`mobileTaskStore.spec`、E2E 断网重放 |
| RF-03 埋点 | M2 | T9 / T10 | `rfTelemetry.spec`、后端 telemetry 单测 |
| RF-04 终端 Profile | M3 | T12 | `useRfTerminalProfile.spec`、320/360 视觉验收 |
| RF-05 相机 + GS1 | M4 | T13 | `gs1.spec`、入口隐藏用例 |
| RF-06 交互打磨 | M1 | T4 | `ScanInput` / `FeedbackBanner` 组件测试、PDA UX 验收 |
| RF-07 列表过滤 / 盘点 | M5 | T14 / T16 | 列表白名单单测、盘点提交幂等 |
| RF-08 序列号 | M5 | T15 | `defaultScanSteps.spec`、后端证据校验单测 |
| RF-09 自动刷新 / 下一单 | M2 | T17 | `MobileTaskList.spec` |
| RF-10 熟练度双模式 | M1 | T18 | `useRfPreferences.spec`、E2E guided/fast |
| RF-11 异常与数量治理 | M1 | T19 / T20 | `ExceptionSheet.spec`、`MobileTaskExecute.spec`、后端异常测试 |
| RF-11 异常处置规则登记（§1.8） | M1 | T24 | 规则族矩阵行评审（文档） |
| §3.0.7 下一步提示 | M1 | T21 | `MobileTaskExecute.spec`（步骤切换文案） |
| §3.0.8 可选 TTS | M4 | T22 | POC 记录、`useRfVoice` 单测（可选） |
| 辅助条码（TBD-8） | P2 / 待定 | T23（待定） | 依赖条码主数据，未实现不排期 |
| §2.3 U1–U10 PDA UX | M1 / M3 | T4 / T12 | §7「PDA UX 验收」全部条目 |
| §3.0 交互契约 | M1 | T4 | 键盘流 E2E、状态机 `data-rf-state` 断言 |
| §5.1 错误文案 | M1 | T4 | 文案映射单测（每个错误码一条） |

---

## 9. TBD / 开放问题

> 研究日期 2026-12-03。证据来自 SAP / Oracle 官方文档与实施资料，链接见 §9.1。

| 编号 | 问题 | 头部做法（证据） | 结论 |
|---|---|---|---|
| TBD-1 | 埋点上报落点：新增端点 vs 复用审计/事件通道 | SAP Fiori 使用独立匿名遥测与 RUM 监控，与业务审计分离；平台内 `task_events` 是不可删的迁移/工作日志，`device_events` 是 IoT 入站（幂等、4KB、仅停机/测量），两者都不适合 UX 明细 | **新增轻量端点** `POST /api/v1/rf/telemetry`：批量信封、`event_id` 幂等、≤64KB，独立表保留 90 天；复用 `device_events` 的幂等模式，不写 `task_events` / `audit` |
| TBD-2 | 离线队列登出策略：清理 vs 保留 | 共用 PDA 必须隔离用户数据 | **已定**：清理（见 §4） |
| TBD-3 | 相机扫码是否产品化 | Oracle Redwood Mobile WMS（PWA）相机与激光扫描并存；官方明确相机速度/精度低于专用扫描头，受 OS/浏览器/相机质量影响 | **产品化但定位补充通道**：默认关闭、仅平板显示入口、优先 `BarcodeDetector`、始终保留手输；PDA 仍以扫描头为主 |
| TBD-4 | GS1 规则集范围（是否含 AI 02/37/8003 等） | Oracle WMS Cloud 默认多字段条码类是 GS1 子集，字段标识与长度可配置；GS1 中 8003 属退货/可回收容器，00 是物流单元，02/37 用于容器内物流 | 默认 01/10/17/21/30/00；02/37 按客户物流标签启用；**不含 8003**（容器/资产域）；AI 映射做成配置表，不硬编码 |
| TBD-5 | 草稿是否跨任务保留（人员临时支援其他任务） | SAP EWM RF 登录时执行 recovery：检测该资源被中断的 warehouse order 并重显原屏幕，恢复粒度是「被中断任务」 | 保留 20 条 LRU 以支持临时支援，但**不提供跨任务草稿列表**；仅在进入具体任务时恢复，任务关闭即清理 |
| TBD-6 | 终端 Profile 配置通道（前端暂无参数读取服务） | SAP EWM Personalization Profile 按用户/角色/设备定义屏幕格式（8×40、25×40 语音、15×26 竖屏）；Oracle 用 Group Configuration 参数控制移动菜单模式 | **不建通用参数服务**：后端在 `capabilities` 增加 `ui_profile`，前端优先级「本地覆盖 > `capabilities.ui_profile` > 屏宽」；零新基础设施 |
| TBD-7 | 任务池刷新频率与是否自动分配下一单 | SAP EWM 资源向 RF Queue 请求工作，后台按队列/资源匹配与行走路径自动选下一 WO，队列不匹配是最常见「不自动分配」原因；Oracle `auto-assign-task` 默认 `No`，设 `Yes` 才自动分配，无任务提示 “No valid Tasks found/created”；Manhattan 在每次确认后按位置/路径动态交错下一任务 | **默认不自动抢单**：列表可见时 15s 刷新 + 终态「继续下一单」按钮；`rf_auto_next` 默认 `off`，开启需仓方明确确认（RF-09） |
| TBD-8 | 辅助条码（一物多码）来源 | 吉客云、聚水潭等支持扫辅助条码匹配；当前库内无条码主数据表（migrations 无 `barcode` / `alt_code`） | **待建主数据**：新增条码表 + `scan_targets.item.alt_codes`（多值）下发；未实现前前端不做映射或假容错；列 P2/TBD，不排入 M5 |
| TBD-9 | 盲盘 vs 明盘 | 通天晓等国产 WMS 支持盲盘（不显示账面数）；原盘点设计「显示账面数」与国内盲盘实践冲突 | **默认盲盘**：由任务元数据 `blind_count` 下发，服务端在盲盘任务中不下发账面数；明盘需显式配置。前端不得自行推算账面数 |

### 9.1 研究来源

- SAP EWM RF 显示 profile（8×40 / 25×40 / 15×26）：[Mastering the RF Framework in SAP EWM](https://keyusertraining.com/en/mastering-the-rf-framework-in-sap-ewm/)、[SAP EWM Personalization Profile](https://www.sapewmhelp.com/question-tag/presentation-device/)
- SAP EWM RF 登录 recovery（中断任务重显）：[RF Framework dans SAP EWM](https://keyusertraining.com/maitriser-le-rf-framework-dans-sap-ewm/)
- Oracle Redwood Mobile WMS（PWA、相机 + 激光扫描并存）：[Redwood Mobile WMS](http://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmms/redwood-mobile-wms1.html)、[26B Mobile 指南（Camera Options）](https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmma/redwood-mobile-wms-guide.pdf)
- Oracle 多字段条码（GS1 AI 子集、可配置）：[Working with Multi-Field Barcode Classes](http://docs.oracle.com/en/cloud/saas/warehouse-management/24c/owmld/working-with-multi-field-barcode-classes-application-identifiers.html)
- GS1 AI 定义（00 / 01 / 10 / 17 / 21 / 30 / 8003）：[GS1 Application Identifiers](https://gs1go2.azureedge.net/standards/barcodes/application-identifiers)、[GS1 DK AI list](https://www.gs1.dk/en/about-gs1/overview-of-gs1-standards/application-identifiers)
- SAP Fiori 遥测/RUM 与业务审计分离：[SAP UX telemetry](https://www.npmjs.com/package/@sap-ux/telemetry)、[Monitor SAP Fiori UX with RUM](https://aws.amazon.com/it/blogs/awsforsap/monitor-and-optimize-sap-fiori-user-experience-on-aws/)

### 9.2 补充研究（2026-12-04）

针对 Launchpad 权限、任务队列与连续作业、列表过滤、序列号、非移动类盘点：

| 主题 | 头部做法（证据） | 本项目结论 |
|---|---|---|
| 入口与菜单权限 | SAP EWM 由 RF Profile + RF Menu 限定可见事务，Profile 分配给用户决定「允许做什么」；用户组用于授权范围/汇报，不直接限菜单。Oracle 移动端按 Group/Menu 控制界面，Redwood 另需 4 个 `lgfapi` 权限 | 维持 `/m` 路由 `task:read` + 服务端 `_visible()` + `capabilities` 驱动，不新增前端权限位 |
| 任务队列与下一单 | SAP EWM 资源向 RF Queue 请求下一 WO，后台按队列匹配与行走路径自动分配；Oracle `auto-assign-task` 默认 `No`；Manhattan 每次确认后按位置/路径交错下一任务 | 默认不自动抢单；15s 可见轮询 + 「继续下一单」；`rf_auto_next` 默认 `off`（RF-09） |
| 列表过滤 | SAP RF Menu 只放作业员真正使用的事务，冗余事务造成误选与培训成本 | 白名单只保留移动类；盘点单独开（RF-07-A） |
| 序列号 | Oracle 收货序列号需公司参数启用；`Receive by SKU` 无法收序列号 tracked 物料，需 LPN 模式；Shipment Type 的 serial prompt 可设 Always prompt；SAP EWM RF 盘点序列化物料按 HU 计数并录入序列号 | 默认逐件扫 `per_item`、可配 `none`；服务端证据校验（RF-08） |
| 非移动类盘点 | SAP EWM RF 盘点：扫 HU/库位 → 计数 → Next HU → Submit，仅做计数与提交，差异审批在后台 | 仅盘点做最小闭环，包装/检验留桌面端（RF-07-B，待产品确认） |

补充来源：

- SAP EWM RF Queue（主数据对象、按队列/资源组派工）：[SAP EWM RF Queue](https://sap.gugulii.com/docs/s4-ewm/ewm-a09-05/)
- SAP EWM WO 未自动分配资源的首要原因（队列不匹配）：[Warehouse Order Not Assigned to Resource Automatically](https://www.sapewmhelp.com/?question=warehouse-order-not-assigned-to-resource-automatically-in-sap-ewm-what-could-be-the-reason&show=recent)
- SAP EWM RF Profile 控制 RF 菜单与行为：[SAP EWM User – RF Profile](https://sap.gugulii.com/docs/s4-ewm/ewm-a04-06/)
- Oracle Mobile Execute Task `auto-assign-task` 默认 `No`：[Mobile Execute Task Module](http://docs.oracle.com/en/cloud/saas/warehouse-management/26c/owmol/rf-execute-task-module.html)
- Oracle 自动分配无任务提示：[Just-in-Time Replenishment Based on Movement Request](https://docs.oracle.com/en/cloud/saas/warehouse-management/26c/owmol/just-in-time-replenishment-based-on-movement-request.html)
- Oracle 后台 AI 任务分配（按班次/容量/优先级/绩效）：[Inventory Task Allocation Assistant](https://docs.oracle.com/en/cloud/saas/readiness/scm/26b/inv26b/26B-inventory-wn-f43075.htm)
- Manhattan 按位置/路径动态交错下一任务：[Task interleaving: how a WMS decides](https://www.optioryx.com/blog/what-is-task-interleaving)、[Manhattan Active WM](https://www.manh.com/solutions/supply-chain-management-software/warehouse-management)

---

### 9.3 国内 PDA 兼容矩阵（2026-12-04）

> 目标：确认「最低设计基线」在国内主流国产 PDA 上可达，并给出选型与 POC 清单。价格为 1688 挂牌量级，仅作选型参考。

| 类别 | 代表机型 | 关键参数 | 与 RF 规格的适配结论 |
|---|---|---|---|
| 4" 键盘机（扫描主力） | Urovo RT40 | 4" 480×800、38 键、Android 10、5200mAh 可换电、IP68、1.8m 跌落、-30~50°C | 命中 `pda-keypad` Profile；320 CSS px 需按 AC1 验无横向滚动；38 键可映射 Tab/Enter/Esc |
| 4" 键盘机（扫描主力） | Seuic Q9 Pro | 4" 800×480 400nit、IP67、1.8m、5200mAh 可换电（约 14h） | 同上；强光 400nit 需高对比肤色板（U4） |
| 4" 键盘机（高频输入） | Chainway C61 | 27/37/47 键、Android 11/13、6700mAh、IP65（已停产） | 多键型需在 POC 验证扫描键映射；停产不作新采购主选 |
| 4" 键盘机（高频输入） | iData K1S | 键盘型、IP65 | 命中 `pda-keypad`；键盘布局需映射确认 |
| 5.5–6" 全触屏（复核/大屏） | Urovo DT50 | 5.7" 720×1440、Android 13、5000mAh、265g | 命中 `pda-touch`；≈360–412 CSS px，字段 ≤4 |
| 5.5–6" 全触屏（复核/大屏） | Newland MT95 | 6"、Android 15、IP67、1.5m、5100mAh、314g、5G | 命中 `pda-touch`；Android 15 WebView 版本新，可作为上限对照 |
| 5.5–6" 全触屏（预算） | Supoin RH-50 | 5.5" 720×1440、Android 10、4+64 | 命中 `pda-touch`；低配内存需关注 §1.7 长任务与 IDB 冷启动 |
| 三防（粉尘/冷库） | iData K8 Pro | Android 14、IP68、1.8m、6700mAh | 命中 `pda-keypad`/`pda-touch` 按配置；低温场景需验证触屏与电池 |
| 信创（国产 OS） | Seuic CRUISE2 5G 鸿蒙版 | OpenHarmony 5.0、工业 PDA | **先 POC**：ArkWeb 内核与 Chrome 90 行为差异未验证；RF-05 相机默认关闭 |
| 白牌/低端 | 1688 白牌 4" 键盘机 | ¥783–1139 | 仅最低基线验证用；WebView 版本不可控，不推荐生产 |

**选型建议**：扫描主力 RT40 / Q9 Pro；高频手工输入 K1S / C61；复核与大屏 MT95 / DT50；粉尘冷库 K8 Pro / RT40；预算敏感 Supoin；信创场景东集 CRUISE2 5G 鸿蒙版先 POC。

**POC 必测清单**（每个候选机型）：

1. WebView / ArkWeb 实际版本（`navigator.userAgent`），确认 ≥ Chrome 90 等效能力。
2. 扫描键输入是否丢字符、Enter 后缀是否为 `\n`/`\r`/无、连续扫描是否粘包。
3. 软键盘是否被 `inputmode="none"` 抑制；实体键盘下焦点顺序与 Esc 行为。
4. 320px / 360px 视口下 320×568、360×640 布局与确认键可达性。
5. 断网确认 → 恢复重放（离线队列）；锁屏 / 换电池后草稿恢复。
6. 8h 班次续航、Wi-Fi 漫游断连重连、10mm 手套操作、1.5m 跌落。

**UX 与设备来源**：

- Zebra 一屏一任务与补充信息收起（EC30 / WS50 / WS301）：[Zebra Warehouse Wearable](https://www.zebra.com/us/en/products/mobile-computers/wearable-computers.html)
- Material 3 触控目标 48dp 与间距：[Material Design 3 – Accessibility](https://m3.material.io/foundations/accessible-design/accessibility-basics)
- WCAG 2.1 对比度 4.5:1 / 大文本 3:1：[WCAG 2.1 Contrast](https://www.w3.org/WAI/WCAG21/Understanding/contrast-minimum.html)
- 单平面扫描视线（TC8000）：[Zebra TC8000](https://www.zebra.com/us/en/products/mobile-computers/handheld/tc8000.html)
- SAP EWM RFUI 动态字号/按钮/输入宽度：[SAP EWM RFUI](https://www.sapewmhelp.com/)
- 强光高对比与手套现场操作：[Bold Factory – Warehouse UI](https://boldfactory.com/)、[PoliteTech – Warehouse App UX](https://polite.tech/blog/warehouse-app-development)
- 国内品牌与机型（Urovo / Seuic / Chainway / iData / Newland / Supoin）：各厂商官网及 1688 挂牌页

---

## 10. 明确不做

- 绿屏/字符终端转译与 F 键映射。
- 语音拣选、穿戴、车载终端专用界面。
- no-code 拖拽式屏幕/字段编辑器（本期用内置三档 Profile + 既有元数据配置）。
- 离线认领、离线跨仓调拨、离线强制过账。
- 仓库作业流程引擎重构（上架/拣货仍由 task_kind + wave 派生）。
- PDA 打印（标签/面单/task 单据）。
- 双码验证、一单两拣（同单多货位并行拣选）。
- 跨班任务交接与接力（任务仍归属单一作业员）。

---

## CHANGELOG

| 版本 | 日期 | 变更 |
|---|---|---|
| v0.1 | 2026-12-03 | 首版：基于头部产品七类 Pattern 差距，定义 RF-01 ~ RF-06 与里程碑 |
| v0.2 | 2026-12-03 | 补齐实现契约：身份键/同步指纹/网络错误判定/降级策略/测试路径；闭环 TBD-2；新增 TBD-6（Profile 参数通道） |
| v0.3 | 2026-12-03 | 补 §1.5 单一事实、§1.6 元数据模型驱动、§1.7 性能审视；队列加索引与体积上限；开关收敛到 `rfFlags.js` |
| v0.4 | 2026-12-03 | 头部产品研究闭环 TBD-1/3/4/5/6：新增 `/api/v1/rf/telemetry`、相机定位补充通道、GS1 默认 AI 子集、任务级恢复、Profile 走 `capabilities.ui_profile`；同步回写 §1.6/RF-03/RF-04/§8 |
| v0.5 | 2026-12-04 | 纳入 RF-07（非移动类与列表过滤，含盘点最小闭环待定）与 RF-08（序列号扫码）；补 M5 与测试项 |
| v0.6 | 2026-12-04 | 新增 RF-09（任务池 15s 可见轮询 + 「继续下一单」，`rf_auto_next` 默认 off）；补 TBD-7 与 §9.2 补充研究（队列/权限/列表/序列号/盘点）；同步 §7/§8 |
| v0.7 | 2026-12-04 | 纳入国内 PDA 与 PDA UX 研究：§0 终端基线（320px / 实体键盘 / PDA 默认关相机）；§2.2 约束重写 + 新增 §2.3 PDA UX 基线（U1–U10）；RF-04 四档 Profile（pda-keypad / pda-touch / tablet / desktop）+ 新 AC1/AC5；RF-05 明确 PDA 与 ArkWeb 默认不启用；RF-06 触控 ≥48dp、主操作 ≥56dp；§7 补 PDA UX 验收；新增 §9.3 国内 PDA 兼容矩阵与 POC 清单 |
| v0.8 | 2026-12-04 | 实现期细化：新增 §3.0 通用交互契约（执行页状态机 / 键盘映射 / 焦点与软键盘 / 反馈时序 / 布局 CSS 变量 / 危险操作）；新增 §5.1 错误码文案表（`errorCopy.js` 唯一真源，覆盖既有 `TASK_*` 与 `RF_LOCAL_*`）；新增 §8.1 需求→任务→测试追溯矩阵；§0 增「交互契约」行 |
| v0.9 | 2026-12-04 | 国内头部 WMS PDA UE 二次研究落地：新增 RF-10 熟练度双模式（guided/fast，`rf:prefs`）、RF-11 异常与数量治理（常驻异常入口 + 数量自动截止 + 短拣复核）；§3.0 增 3.0.7 下一步提示、3.0.8 可选 TTS；RF-05 增辅助条码（TBD-8）；§5.1 增 3 个 `TASK_EXCEPTION_*` 文案；§1.5/§1.6 补 SSOT 与元数据审视；§7/§8/§8.1 同步；新增 TBD-8/TBD-9（辅助条码、盲盘）；§10 补非目标 |
| v0.10 | 2026-12-04 | 规则模型适用性分析落地：新增 §1.8（RF 能力落层矩阵 + 异常处置登记治理字段 + FR-001/007/009 合规结论）；§1.6 增「规则模型」审视行；§8.1 增 RF-11→T24 |