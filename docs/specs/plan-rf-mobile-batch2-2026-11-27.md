# P3-B 批 2：RF / 移动端最小可用 — 实施方案（2026-11-27）

> 依据：[WMS RF/移动端研究](research-wms-rf-mobile-benchmark-2026-11-27.md) 第 4、7 章；[P3 优先级研究](research-work-execution-p3-prioritization-2026-11-27.md)；[作业执行实施规格](spec-wms-work-execution-impl-2026-11-23.md)。
> 状态：待评审（未提交）。本文档只覆盖批 2，可直接拆任务开发。

---

## 0. 结论先行

1. **不加新表、不加新枚举**：任务列表复用 `GET /api/v1/task-board`（扩展 `scope`/`sort` 与 3 个附加字段），执行详情新增只读 `GET /api/v1/tasks/<id>/work`，确认复用 `POST /api/v1/tasks/<id>/confirm`，异常上报新增 `POST /api/v1/tasks/<id>/exceptions`（幂等锚点用现有 `task_events.doc_ref`）。
2. **服务端仍是唯一权威**：终端不做库存决策；所有确认带 `client_token`；扫码结果作为 `scan_evidence` 上送，由服务端校验（错料/错批/错库位/过期/冻结硬阻断）。
3. **前端新增独立 `/m` 布局**：全屏、大按钮、单手操作，不复用桌面多栏；`ScanInput` 统一「键盘楔入 + 摄像头兜底」。
4. **实时以 WebSocket 为主、轮询兜底**：消费既有 `task.state_changed` / `task_exception.created`，断线重连 + 15s 兜底刷新。
5. **本批不做**：离线执行、语音拣货、RFID、标签打印、GS1-128 AI 解析、多语言、设备硬件绑定（用「空闲自动锁定」替代）。

---

## 1. 范围与非目标

### 1.1 范围内（Must）

| # | 能力 | 说明 |
|---|---|---|
| S1 | `/m` 独立移动布局 | 全屏、字号 ≥16px、主操作区固定在底部，适配 Android 7–11 WebView |
| S2 | 任务列表三视图 | 待领取 / 我的任务 / 异常任务；排序 = 优先级 → 计划时间 → 库位码 |
| S3 | 单步执行页 | 库位 → 物料 → 批次/HU → 数量 → 确认；每步扫码校验，不匹配阻断 |
| S4 | 一次扫码直达 | 扫任务号/任务码直接进入执行页 |
| S5 | 部分确认 | `qty < planned` → 任务留在 `in_progress`，提示剩余量 |
| S6 | 异常上报 | 损坏/错料/空库位/数量不符/其他；必选原因，`manual_review` 交主管 |
| S7 | 反馈规范 | 成功绿+短音、失败红+长音+震动、按钮 ≥56px |
| S8 | 实时刷新 | 确认/异常后列表与执行页自动更新；断线提示「未提交」 |
| S9 | 空闲锁定 | 5 分钟无操作切回登录（共享 PDA） |
| S10 | 构建降级 | Vite `build.target = 'es2019'`，覆盖 WebView 70–90 |

### 1.2 明确不做（Out of scope）

离线作业、语音拣货/指环枪、RFID、GS1-128 AI 解析、标签/面单打印、装箱/3D、多人协同拣货、设备注册与硬件白名单（批 3）、多语言。

### 1.3 完成定义（DoD）

主流程在手持设备上单手可完成，除数量外无需键盘输入；错料/错批/错库位/过期/冻结零放行；重复提交不产生重复库存事务；断网不出现本地假成功。

---

## 2. 代码现状核对（已核实的复用点与缺口）

| 能力 | 现状 | 结论 |
|---|---|---|
| 任务列表 | [task_board_api.py](file:///d:/filework/excel-to-diagram/meta/api/task_board_api.py#L57-L80) 返回任务 + `warehouse_tasks` 物理事实（起止库位、物料、批次、计划量、库位码），已做行级可见性 | **复用**，扩展参数与字段 |
| 任务确认 | [work_execution_service.py](file:///d:/filework/excel-to-diagram/meta/services/work_execution_service.py#L206-L320) `confirm_task`：`client_token` 幂等、库存事务、`_next_status` 部分确认、事件广播 | **复用**，增加扫码证据校验 |
| 确认入口 | [wms_task_confirm_api.py](file:///d:/filework/excel-to-diagram/meta/api/wms_task_confirm_api.py#L111-L152) `POST /api/v1/tasks/<id>/confirm`，权限 `warehouse_task:confirm` | **复用**，路由层加守卫 |
| 异常 | `confirm` 内联 `exception`；[`_write_exception`](file:///d:/filework/excel-to-diagram/meta/services/work_execution_service.py#L1448)；`EXCEPTION_MATRIX`（[L88](file:///d:/filework/excel-to-diagram/meta/services/work_execution_service.py#L88)）；已有 `/exceptions/<id>/escalate` | **缺口**：无「不移动货物」的独立异常上报 |
| 任务详情 | [task_inbox_api.py](file:///d:/filework/excel-to-diagram/meta/api/task_inbox_api.py#L491) `GET /api/v1/tasks/<id>` 只返回任务本体，不含 `warehouse_tasks` | **缺口**：移动执行页需物理事实 |
| 领取 | [task_inbox_api.py](file:///d:/filework/excel-to-diagram/meta/api/task_inbox_api.py#L507) `POST /api/v1/tasks/<id>/claim`（仅 `login_required`；服务层强制 `assign_policy='claim'` + 候选池 + 条件更新防并发，见 [task_assignment.py](file:///d:/filework/excel-to-diagram/meta/core/task_assignment.py#L255-L285)） | **复用**；池子过滤口径必须与之对齐 |
| 实时事件 | 服务端已发布 `task.state_changed` / `task_exception.created`（批 1）；前端 [notificationStore.ts](file:///d:/filework/excel-to-diagram/src/stores/notificationStore.ts#L143-L175) 已有 `io('/')` + `change_event` 订阅 + 轮询兜底 | **复用现有连接**，禁止新建第二个 `io('/')` |
| 双端适配 | [`useBreakpoints.js`](file:///d:/filework/excel-to-diagram/src/composables/useBreakpoints.js)（<768px = mobile）+ [AppShell.vue](file:///d:/filework/excel-to-diagram/src/components/common/AppShell/AppShell.vue#L173) 已有 ≤768px 抽屉式适配 | **复用**断点与 CSS 变量；`/m` 只做业务形态，不重建适配层 |
| 事件表 | `task_events`（含 `task_id`/`event_type`/`doc_ref`/`payload`）；**唯一索引仅覆盖 `event_type IN ('confirm','production_report')`**（[task_event.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/task_event.yaml#L115-L120)） | `exception_report` 需事务内先查后写，**不能依赖 DB 唯一约束防并发** |
| 状态枚举 | `ready / claimed / in_progress / blocked / done / cancelled`（[task_schema.py](file:///d:/filework/excel-to-diagram/meta/core/task_schema.py#L38)） | 直接使用 |
| 前端路由 | 静态路由集中在 `src/router/helpers.js`（`buildStaticRoutes`），模块清单在 `src/router/modules/*.js` | 新增 `modules/mobile.js` |
| 前端外壳 | [App.vue](file:///d:/filework/excel-to-diagram/src/App.vue) 恒定套 `AppRootLayout` | 需按 `route.meta.layout` 分支 |
| 构建目标 | [vite.config.js](file:///d:/filework/excel-to-diagram/vite.config.js#L97) 未设置 `build.target` | 降为 `es2019` |

---

## 3. 信息架构与入口

### 3.1 路由

| 路径 | 组件 | meta | 说明 |
|---|---|---|---|
| `/m` | `views/mobile/MobileTaskList.vue` | `{ layout: 'mobile', title: '现场作业', permission: 'task:read' }` | 三视图列表 |
| `/m/task/:taskId` | `views/mobile/MobileTaskExecute.vue` | `{ layout: 'mobile', title: '作业执行', permission: 'task:read' }` | 执行页 |

- `App.vue` 分支（已核实结构）：`App.vue` 的 `<AppRootLayout>` 恒定包裹 `<router-view>`。落地方式选其一：
  - **推荐**：在 [`AppRootLayout.vue`](file:///d:/filework/excel-to-diagram/src/components/common/AppRootLayout.vue#L1-L19) 内部读 `useRoute().meta.layout`，等于 `'mobile'` 时只渲染 `<slot/>`（跳过 `AppLayout` 的侧栏/多标签）。改动 1 处，PC 路径零影响。
  - 备选：`App.vue` 用 `v-if` 分支包两个 `router-view`（须保持 `sessionReady`/登录/改密三态在外层，避免重复）。
- keep-alive：移动端页面组件名**不加入** `cachedRouteNames`，并加入 `excludeRouteNames`（进出页面须重置扫码缓冲与步骤状态）。
- 路由 `beforeEach` 沿用现有权限守卫；确认按钮的写权限在前端用 `permissionService.can('warehouse_task:confirm')` 二次判断，服务端仍是最终校验。

### 3.2 菜单与角色

在 [init_menu_permissions.py](file:///d:/filework/excel-to-diagram/meta/scripts/init_menu_permissions.py) 的「仓储执行」菜单组下新增：

```
code: mobile-execution      path: /m        sort_order: 1
required_permissions: ['task:read']         show_in_sidebar: 1
```

- 叉车/拣货/收货角色：给 `task:read` + `warehouse_task:confirm`；主管：额外保留桌面异常处理权限。
- 任务过滤不新增角色体系：`scope=pool/mine/exceptions` + 现有行级可见性 + 领取人。

---

## 4. 页面与交互规格

### 4.1 任务列表（/m）

顶部：当前用户、仓库/作业区、连接状态点（在线绿/离线灰）、退出。

三个分段（Tab）：

| Tab | scope | 数据条件 | 卡片主信息 |
|---|---|---|---|
| 待领取 | `pool` | `status=ready` 且 `assign_policy='claim'` 且当前用户在候选池（口径同 `claim_task`） | 任务号、类型、物料、计划量、库位、优先级色条 |
| 我的 | `mine` | `status in (claimed,in_progress)` 且 `executor_assignee=me`（API 仍暴露别名为 `assignee`） | 同上 + 已确认/剩余 |
| 异常 | `exceptions` | `status='blocked'` 且存在 `resolution='manual_review'` 的异常行 | 异常类型标签、上报时间 |

> 口径提醒：`blocked` 也可能来自 hold 等其他原因，不能只按状态判定。因 `manual_review` 的异常行落 `status='resolved'`，所以**不能**用 `task_exceptions.status='open'` 反查，须用 `resolution='manual_review'`（见开放问题 6）。

- **`direct` 派工任务不进「待领取」**：这类任务由引擎锁定认领人，`claim` 会报「策略 direct 不可抢单」。若 `executor_assignee=me`，直接出现在「我的」。
- 排序：`priority`（P0→P3）→ `due_at`（空值最后）→ `from_location_code`。
- 扫码直达：列表页保持隐藏输入焦点，扫到任务号 → 命中则进入执行页；未命中提示「无此任务或无权查看」。
- 空态：文案 + 「刷新」大按钮；下拉刷新。
- 卡片点击：`assign_policy='claim'` 且 `ready` → 先调 `claim`，成功后进入执行页；`direct` 或已 `claimed/in_progress` → 直接进执行页。`claim` 失败（已被他人领取）提示并刷新列表。

### 4.2 执行页（/m/task/:taskId）

**步骤状态机（一屏一步）**

```
① 扫库位 ──匹配──> ② 扫物料 ──匹配──> ③ 扫批次/HU（若要求）──> ④ 输入数量 ──> 确认
    │失败              │失败                 │失败
    └─红屏+长音，停留当前步，可重扫（不提供“跳过”）
```

| 步 | 校验 | 失败提示 |
|---|---|---|
| 库位 | 与 `work.scan_targets.location` 匹配（上架/移库校验目标库位，拣货/发货校验来源库位） | 「库位不符：应为 A-01-02」 |
| 物料 | 优先 `items.barcode`，兼容 `items.code` | 「物料不符：应为 SKU-001」 |
| 批次 | `batches.batch_no`；任务无批次则跳过 | 「批次不符：应为 LOT20261101」 |
| HU | `handling_units.hu_no`；任务无 HU 则跳过 | 「容器码不符」 |
| 数量 | 默认剩余量，可改；`0 < qty ≤ 剩余量` | 「数量需在 1–N 之间」 |
| 序列号 | 仅 `items.serial_tracked=1`：数量步之后进入 SN 列表，逐个扫入，条数必须等于数量；服务端 [`_assert_serials`](file:///d:/filework/excel-to-diagram/meta/services/work_execution_service.py#L1761-L1799) 再校验存在/在库/位置 | 「序列号不足：还差 N 个」/「序列号不在库」 |

序列号 UI：SN 以可删除的标签列表展示，扫码追加、点击删除、支持连续扫；提交时 `lines[0].serial_nos` 带上全部 SN。非序列化物料整步跳过，不显示。

**双码校验**（对齐 C-WMS/FLUX 做法）：库位与物料都匹配后才解锁数量输入；任一不符保持锁定。

**页面信息区**：任务号、类型、优先级、来源/目标库位、物料编码/名称、批次/效期、HU、计划量/已确认/剩余、库存状态。

**确认**：请求体附 `scan_evidence`；成功后显示「已完成」并自动返回列表/串下一单；若 `confirmed < planned`，提示「部分确认，剩余 N」并留在任务（状态 `in_progress`）。

**异常入口**：右下角「上报异常」→ 选择类型（损坏/错料/空库位/数量不符/容器不符/其他）+ 原因文本（≥5 字）→ 提交后任务转 `blocked`，返回列表。

### 4.3 反馈规范

| 事件 | 视觉 | 声音 | 震动 |
|---|---|---|---|
| 扫码/确认成功 | 绿色横幅 1s | 短促「嘀」 | 50ms |
| 校验失败 | 红色横幅 + 抖动 | 长「嗡」 | 200ms |
| 网络失败 | 黄色横幅「未提交，请重试」 | 双短音 | 100ms |

按钮最小 56×56px，主按钮占满宽度，数量输入使用大号数字键盘（`inputmode="numeric"`）。

### 4.4 断网 / 超时 / 重复提交

- 请求超时 8s；失败不写本地状态，明确「未提交」，保留已扫步骤供重试。
- 确认按钮提交后立即禁用并显示「提交中」；`client_token` 由前端生成（`crypto.randomUUID` 不可用时用时间戳+随机数）。
- 同一 `client_token` 重放 → 服务端返回既有结果（`idempotent_replay: true`），前端按成功处理但不重复提示。
- 顶部常驻连接状态；离线时允许浏览/扫码，禁止提交。

---

## 5. 前端实现设计

### 5.1 文件清单

新增：

```
src/router/modules/mobile.js                 # /m 路由（meta.layout='mobile'）
src/layouts/MobileLayout.vue                 # 全屏外壳：头部状态条 + <slot> + 底部安全区
src/views/mobile/MobileTaskList.vue
src/views/mobile/MobileTaskExecute.vue
src/components/mobile/ScanStep.vue           # 单步扫码卡片（标题/期望值/输入/状态）
src/components/mobile/ScanInput.vue          # 键盘楔入 + 摄像头兜底
src/components/mobile/ExceptionSheet.vue
src/components/mobile/FeedbackBanner.vue
src/composables/useScanGun.js                # 扫码枪缓冲解析（纯函数，可单测）
src/composables/useCameraScan.js             # BarcodeDetector / ZXing 懒加载兜底
src/composables/useIdleLock.js
src/composables/useWorkTaskSocket.js
src/stores/mobileTaskStore.js                # 列表/当前任务/连接状态（Pinia）
```

修改：

```
src/components/common/AppRootLayout.vue      # meta.layout='mobile' 时只渲染 <slot/>
src/services/taskBoardService.js             # 追加 fetchWorkDetail / reportTaskException
src/router/helpers.js                        # 合并 mobileRoutes
vite.config.js                               # build.target = 'es2019'
```

### 5.2 ScanInput / 键盘楔入

> 技术依据见 [RF/移动端技术研究](file:///d:/filework/excel-to-diagram/docs/specs/research-rf-mobile-tech-2026-11-27.md) §2.2–§2.3。

硬件扫码枪等价于「高速键盘输入 + Enter」。解析规则（`useScanGun.js` 纯函数）：

1. 全局监听 `keydown`（capture），维护字符缓冲区；
2. 相邻按键间隔 > 120ms 视为人工输入（清空缓冲，避免误吞手工键入）；
3. 字符长度 ≥4 且遇到 `Enter` → 判定为一次扫码，`emit('scan', value)`；
4. 扫码后 300ms 内同值去重，提交中禁用（防长按/连扫双提交）；
5. 焦点保持：隐藏 `<input>` 常驻聚焦；`visibilitychange`、页面点击、弹窗关闭后自动重聚焦（blur 后 50ms 内恢复）。

必须处理的 6 个输入链路问题（验收逐条过）：

| # | 问题 | 实现要求 |
|---|---|---|
| F1 | 中文输入法吞字 | 隐藏 input 设 `inputmode="none"`、`autocomplete="off"`、`spellcheck="false"`；以 `keydown` 为准，不依赖 `input` 组字；设备锁定英文键盘 |
| F2 | 快速扫码丢字符 | 缓冲 + 时间窗；仍丢则要求设备「字符间延迟」调至 50–100ms（写入设备验收清单） |
| F3 | Enter 误触发 | 捕获阶段一律 `preventDefault()`，不依赖表单默认行为 |
| F4 | 失焦后扫码无效 | `focusGuard` + `visibilitychange` 恢复 |
| F5 | 字符进错输入框 | 捕获阶段统一拦截，按当前步骤路由；数量框也走同一缓冲 |
| F6 | 重复触发 | 同码窗口去重 + 最小长度 + 提交锁 |

设备侧固定配置（避免把配置问题误判成系统 bug）：后缀统一 Enter（不同时兼容 Tab）、关闭或固定单字符前缀、特殊字符按 KeyEvent 发送。GS1 条码本批按原始字符串精确匹配，但解析函数**预留 AI 剥离入口**，批 3 接 GS1 时不改扫描链路。

摄像头兜底：仅当 `navigator.mediaDevices` 与 `BarcodeDetector` 可用时显示「相机」按钮；不可用则动态 `import('@zxing/browser')`；再失败则隐藏入口。**主路径始终是扫码枪**（对齐研究结论）。

### 5.3 匹配与错误码（前端）

`ScanStep` 只做「期望值 vs 扫描值」的规范化比较（`trim + toUpperCase`），不自行判定业务；最终以服务端 `scan_evidence` 校验为准。前端错误码与后端一一对应（见 6.3），文案直接展示后端 `message`。

### 5.4 实时同步 `useWorkTaskSocket.js`

**前置约束（已核实）**：`notificationStore` 已建立同源 socket（`io('/', { withCredentials: true })`）并监听 `change_event`。同一页面再建第二个连接会造成重复推送与连接数翻倍，**必须复用**：

- 方案 A（推荐）：抽出 `src/services/realtimeSocket.js` 单例（`getSocket()` 返回已存在连接），`notificationStore` 改为调用该单例；`useWorkTaskSocket` 只 `on('change_event', handler)` / `off`，不 `io()`。
- 方案 B（最小改动）：在 `notificationStore` 内增加对 `task` / `task_exception` 的分发（`watchQueue`），`useWorkTaskSocket` 只订阅 store 暴露的事件队列。

- 订阅对象类型：`task`、`task_exception`；收到事件后：
  - 列表：按 `task_id` 局部更新或 300ms 防抖整表刷新；
  - 执行页：若当前任务状态变为 `done/blocked` 或出现新异常 → 弹出提示并回到列表。
- 重连：沿用 socket.io 默认策略（`notificationStore` 已有的 `reconnection: true`）；`disconnect` 时状态点变灰并启动 15s 轮询兜底；`connect` 后立即拉一次全量。
- 事件去重：按 `(object_type, object_id, event_id)` 记忆最近 50 条。
- 离开 `/m` 路由时 `off` 监听并停轮询，避免与消息中心重复刷新。

### 5.7 与「双端自适应基础设施」的关系（避免重复建设）

项目已有手机端基础设施（[responsive-adaptive-infra.md](file:///d:/filework/excel-to-diagram/.trae/rules/scenarios/5-development/responsive-adaptive-infra.md)）：<768px 单列、侧栏抽屉、`useBreakpoints`、`100dvh`、安全区。因此：

- `/m` **不是**「PC 页面的手机适配」，而是 RF 作业专用形态（一屏一步、大按钮、硬件扫码焦点）——两者目标不同，允许并存。
- `/m` 仍必须复用：`useBreakpoints`（判断是否提示「请用手机」）、CSS 变量与 SCSS mixins、`100dvh`/`env(safe-area-inset-*)`、`index.html` 的 viewport 设置。
- **不新增**第二套断点常量或第二套品牌名机制；不修改 `AppShell` 的 768px 适配逻辑。
- 保留逃生口：`/m` 在桌面宽屏下可用，但顶部提示「建议使用移动设备」，不强制跳转。

### 5.5 空闲锁定

`useIdleLock(5 * 60 * 1000)`：监听 `click/keydown/scan/touchstart`，到期后清空 Pinia 中的任务态、跳转登录页；登录成功后回到 `/m`。页面卸载清理计时器。

### 5.6 兼容性

- `build.target: 'es2019'`；禁止顶层 `await`、`Array.prototype.at`、`structuredClone`。
- 不引入新 UI 框架；复用 Element Plus 的 `el-input`/`el-dialog`，样式在 `MobileLayout` 内以 CSS 变量放大。
- 不新增 Service Worker；沿用现有静态资源缓存策略，顶部展示构建版本号（`import.meta.env.VITE_BUILD_ID`），版本不一致时提示刷新。

---

## 6. 后端实现设计

### 6.1 API 契约

#### (1) `GET /api/v1/task-board`（扩展，向后兼容）

新增 query：

| 参数 | 取值 | 说明 |
|---|---|---|
| `scope` | `pool` / `mine` / `exceptions` | 缺省 = 现状（全部）。`pool` 口径**必须**与 `claim_task` 一致：`status='ready' AND assign_policy='claim' AND is_candidate(actor)`；`mine` = `status in (claimed,in_progress) AND executor_assignee=actor`；`exceptions` = `status='blocked' AND EXISTS(SELECT 1 FROM task_exceptions e WHERE e.task_id=t.id AND e.resolution='manual_review')` |
| `mine` | `1` | 等价 `scope=mine`（保留兼容写法，二选一） |
| `sort` | `priority`（默认）/ `due` / `location` | 排序策略 |

行对象追加字段（只追加，不调整既有下标）：`priority`、`assign_policy`、`uom_code`、`item_barcode`、`qty_confirmed`、`qty_remaining`（`assignee_name` 本批不做，见 13.1-C1-6）。

落地要点（已核实 SQL）：

- `priority`：`_BASE_SELECT` 已含 `t.priority`（索引 5），只需 [`_row`](file:///d:/filework/excel-to-diagram/meta/api/task_board_api.py#L97-L126) 输出，**不改 SQL**。
- `assign_policy`：已含 `t.assign_policy`（索引 10），仅 `_row` 输出；前端据此决定「领取」还是「直接开始」。
- `uom_code` / `item_barcode`：需在 `_BASE_SELECT` 追加 `u.code AS uom_code`（join `uoms u ON u.id = wt.uom_id`）与 `i.barcode AS item_barcode`。
- `qty_confirmed` / `qty_remaining`：**禁止逐行调用 `_confirmed_qty`**（每行一次 SQL，N+1）。改为一条批量聚合：

```sql
SELECT source_doc_id, COALESCE(SUM(qty),0) qty FROM inventory_transactions
WHERE source_doc_type='warehouse_task' AND direction='out'
  AND reversal_of_transaction_id IS NULL
  AND id NOT IN (SELECT reversal_of_transaction_id FROM inventory_transactions
                 WHERE reversal_of_transaction_id IS NOT NULL)
  AND source_doc_id IN (<当页 task_id 列表>)
GROUP BY source_doc_id
```

在 `_row` 之后按 `task_id` 回填；`qty_remaining = max(qty_planned - qty_confirmed, 0)`。若当页为空则跳过查询。

权限：`task:read`；行级可见性沿用现状。

#### (2) `GET /api/v1/tasks/<task_id>/work`（新增，只读）

权限：`task:read`（并复用 `task_detail` 的可见性校验）。

```json
{
  "task": { "id": "...", "code": "T-001", "task_kind": "pick", "status": "ready",
            "priority": "P1", "due_at": "2026-11-27T10:00:00",
            "assignee": null, "assign_policy": "claim" },
  "work": {
    "seq": 1,
    "from_location": { "id": 12, "code": "A-01-02" },
    "to_location":   { "id": 15, "code": "STAGE-01" },
    "item": { "id": 33, "code": "SKU-001", "name": "矿泉水 550ml", "barcode": "6901234567890",
              "serial_tracked": false },
    "batch": { "id": 7, "batch_no": "LOT20261101", "expiry_date": "2027-05-01" },
    "handling_unit": { "id": 5, "hu_no": "HU0001" },
    "qty_planned": 12, "qty_confirmed": 0, "qty_remaining": 12, "uom_code": "EA",
    "stock_status": "unrestricted"
  },
  "scan_targets": {
    "location": { "role": "from", "required": true },
    "item": { "required": true },
    "batch": { "required": true },
    "handling_unit": { "required": false }
  },
  "exceptions": { "open": [...], "allowed_types": ["damage","wrong_item","empty_location","qty_mismatch","hu_mismatch","other"] },
  "capabilities": { "can_confirm": true, "can_report_exception": true }
}
```

错误：`404 TASK_NOT_FOUND` / `403 FORBIDDEN` / `409 TASK_NOT_WORK_TASK`（非作业类任务，取不到 `task_kind`，见 [wms_task_confirm_api.py](file:///d:/filework/excel-to-diagram/meta/api/wms_task_confirm_api.py#L121-L124)）。

#### (3) `POST /api/v1/tasks/<task_id>/confirm`（复用 + 扩展请求体）

```json
{
  "client_token": "b1c2...",
  "lines": [{ "seq": 1, "qty": 10, "serial_nos": [] }],
  "scan_evidence": {
    "location_code": "A-01-02",
    "item_code": "6901234567890",
    "batch_no": "LOT20261101",
    "hu_no": null
  }
}
```

- `scan_evidence` 可选；提供即校验（见 6.2），不提供则保持现状（桌面端不受影响）。
- 现有内联 `exception` 规则不变：`type/resolution/reason_code/note`；移动端只使用 `resolution=manual_review`。
- 响应沿用服务投影（键名以代码为准）：`task_status / previous_status / confirmed_qty / remaining_qty / transaction_ids / exception_ids / reversal_ids / idempotent_replay`（见 [`_confirm_task` 返回](file:///d:/filework/excel-to-diagram/meta/services/work_execution_service.py#L313-L321) 与 [`_summary`](file:///d:/filework/excel-to-diagram/meta/services/work_execution_service.py#L1747-L1756)）。**是 `remaining_qty`，不是 `remaining`。**
- `scan_evidence` 的 `hu_no` 允许为 `null`；`batch_no` 仅在任务要求批次时必填。

#### (4) `POST /api/v1/tasks/<task_id>/exceptions`（新增）

用于「不移动货物」的异常上报（空库位、破损、错料）。

```json
{
  "client_token": "e9f0...",
  "type": "empty_location",
  "reason_code": "STOCK_NOT_FOUND",
  "note": "库位无货，实物已核对",
  "actual_qty": 0
}
```

规则：

- 权限 `warehouse_task:confirm`；任务须处于 `ready/claimed/in_progress`。
- **幂等（已核实限制）**：服务内先查 `task_events(task_id, event_type='exception_report', doc_ref=client_token)`，命中直接返回上次结果；写事件与写异常在同一事务内。**`task_events` 的唯一索引不覆盖 `exception_report`**（只覆盖 `confirm/production_report`），因此并发下需依赖「事务内先查后写 + SQLite 单写者」，或在 migration 中扩展该部分索引的 `event_type` 列表（推荐后者，见 6.2-5）。
- 复用既有服务：`_write_exception(task_id, task, {type, resolution:'manual_review', reason_code, note}, planned, actual_qty, actor)` → 因 `resolution != 'escalate_case'`，异常行 `status='resolved'`、`resolved_by/at` 落值；再 `_apply_resolution` → `RESOLUTION_STATUS['manual_review']='blocked'` 置任务 `blocked`。
- 因此 `actual_qty` 只是异常行的 `actual_qty` 列（`expected_qty=planned`），**不产生库存事务**。
- 不允许移动端创建 `escalate_case`（白名单校验，复用既有码 `TASK_EXCEPTION_MATRIX_INVALID`）。
- 广播 `task_exception.created` + `task.state_changed`（复用 `_publish_execution_events` 的两条通道）。

响应：`{ "exception_id": 17, "task_status": "blocked", "idempotent_replay": false }`。

### 6.2 服务层改动（`work_execution_service.py`）

1. `assert_scan_evidence(task_id, payload)`（新增，公开方法）：
   - 读取 `tasks` + `warehouse_tasks` + `items/batches/handling_units/locations`；
   - 逐项规范化比较；不一致抛 `InventoryError`（6.3 错误码）；
   - 批次 `expiry_date < today` → `TASK_BATCH_EXPIRED`；
   - `stock_status != 'unrestricted'` → `TASK_STOCK_FROZEN`。
2. 路由层在**两条执行分支**（生产报工 / 作业确认）之前调用该守卫，保证只实现一处（`wms_task_confirm_api.py`）。
3. `report_exception(task_id, payload)`（新增）：
   - 事务内第一步做幂等查询（`exception_report` + `client_token`，见 13.1-C4 的顺序说明）；
   - 事务内：`task = _load_task`、`wt = _load_warehouse_task`、`planned = wt.qty`；调 `_write_exception(task_id, task, {'type','resolution':'manual_review','reason_code','note'}, planned, actual_qty, actor)` → `_apply_resolution(...)`；
   - 写 `task_events(event_type='exception_report', doc_ref=client_token, payload=...)`；
   - 不生成库存事务，不调用 `_refresh_reservation`。
4. `task_board_api.py`：在内存分页/可见性过滤之后追加 `scope` 过滤与排序（优先级映射 `P0>P1>P2>P3`），避免 SQL 排序与可见性打架；`qty_confirmed` 用 6.1(1) 的批量聚合，**禁止逐行 `_confirmed_qty`**。
5. （可选，推荐）migration 扩展 `uq_task_events_confirm` 的 `event_type` 列表加入 `exception_report`，使异常上报获得 DB 级幂等保障；若不做，必须在服务内以事务串行化保证。

### 6.3 错误码（新增项 + 复用项）

| code | HTTP | UI 文案 |
|---|---|---|
| `TASK_SCAN_LOCATION_MISMATCH` | 409 | 库位不符，请重扫 |
| `TASK_SCAN_ITEM_MISMATCH` | 409 | 物料不符，请重扫 |
| `TASK_SCAN_BATCH_MISMATCH` | 409 | 批次不符，请重扫 |
| `TASK_SCAN_HU_MISMATCH` | 409 | 容器码不符 |
| `TASK_BATCH_EXPIRED` | 409 | 批次已过期，禁止作业 |
| `TASK_STOCK_FROZEN` | 409 | 库存已冻结，禁止作业 |
| `TASK_NOT_WORK_TASK` | 409 | 该任务不是作业类任务（沿用既有码） |
| `TASK_EXCEPTION_TYPE_INVALID` | 422 | 异常类型不支持（**沿用既有码**，不新增 `INVALID_EXCEPTION_TYPE`） |
| `TASK_EXCEPTION_MATRIX_INVALID` | 422 | 该处置方式不可在终端使用（**沿用既有码**，不新增 `INVALID_RESOLUTION`） |

既有错误码（`TASK_TOKEN_REQUIRED`、`TASK_STATUS_INVALID`、`TASK_OVER_CONFIRM`、`TASK_QTY_EXCEEDED`、`TASK_SERIAL_MISMATCH` 等）沿用；`wms_task_confirm_api._HTTP_STATUS` 未列出的码默认 422。

### 6.4 注册与权限

- 新蓝图 `meta/api/wms_mobile_api.py`，在 [server.py](file:///d:/filework/excel-to-diagram/meta/server.py#L1291) 附近注册（import 同处）。
- 不改权限种子码，仅复用 `task:read`、`warehouse_task:confirm`。

---

## 7. 状态机与异常矩阵

### 7.1 状态流转（本批涉及）

```
ready ──claim──> claimed ──confirm(部分)──> in_progress ──confirm(足量)──> done
  │                  │                          │
  └────confirm───────┴──────────────────────────┴──> done
任一可执行态 ──上报异常(manual_review)──> blocked ──主管处理(桌面)──> ready/in_progress/done
```

- 部分确认：`confirmed < planned` → `in_progress`（[`_next_status`](file:///d:/filework/excel-to-diagram/meta/services/work_execution_service.py#L1354-L1360)）。
- 存在 open 异常时不得 `done`（EX-12 既有约束）。
- **语义注意（已核实）**：`_write_exception` 对非 `escalate_case` 一律记 `status='resolved'`，而 `manual_review` 由 `_apply_resolution` 把任务置 `blocked`。即「异常行已 resolved、任务仍 blocked」，不会触发 EX-12；主管在桌面处理后再放行。若产品要求异常行保持 `open` 直到主管关闭，属于服务语义变更，需单独确认（见开放问题 6）。
- 移动端不允许把 `blocked` 直接推回 `ready`（仅主管在桌面处理）。

### 7.2 移动端可用异常类型

| type | 场景 | 移动端 resolution | 任务结果 |
|---|---|---|---|
| `empty_location` | 库位无货 | `manual_review` | blocked |
| `damage` | 实物破损 | `manual_review` | blocked |
| `wrong_item` | 实物与任务不符 | `manual_review` | blocked |
| `qty_mismatch` | 实物数量不符 | `manual_review` | blocked |
| `hu_mismatch` | 容器码/托盘不符 | `manual_review` | blocked |
| `other` | 其他（必填说明） | `manual_review` | blocked |
| `short_pick` | 部分确认场景 | 仍走 `confirm` 内联异常 | 由现有矩阵决定 |

---

## 8. 实时同步契约

- 服务端事件（已存在）：`task.state_changed`（payload 含 `task_id/status/previous_status/confirmed_qty`）、`task_exception.created`（含 `task_id/exception_id/type`）。
- 前端事件封装为 `change_event`，携带 `object_type/object_id/payload/event_id`。
- 连接失败降级：15s 轮询 `GET /api/v1/task-board?scope=...`，不阻断操作。
- Cookie 失效（401）时停止重连，跳转登录。

---

## 9. 权限与设备治理

| 项 | 本批方案 |
|---|---|
| 菜单可见 | `task:read`；无确认权限者可看不可提交（`capabilities.can_confirm=false` 隐藏确认按钮） |
| 确认/异常 | `warehouse_task:confirm`（服务端强制） |
| 数据范围 | 复用现有任务行级可见性；`mine` 额外限定领取人 |
| 共享设备 | 5 分钟空闲锁定（前端），锁屏需重新登录 |
| 设备硬件绑定 | **本批不做**，批 3 与标签打印/GS1 一并设计（避免半成品设备档案） |
| 版本漂移 | 顶部展示构建 ID；检测到新版本提示强制刷新 |

---

## 10. 验收标准与测试计划

### 10.1 验收用例（可直接转测试）

| ID | 场景 | 期望 |
|---|---|---|
| AC-M01 | 扫错库位后确认 | 409 `TASK_SCAN_LOCATION_MISMATCH`，任务状态不变 |
| AC-M02 | 扫错物料 | 409 `TASK_SCAN_ITEM_MISMATCH`，数量输入保持锁定 |
| AC-M03 | 扫错批次 | 409 `TASK_SCAN_BATCH_MISMATCH` |
| AC-M04 | 过期批次 | 409 `TASK_BATCH_EXPIRED`，无库存事务 |
| AC-M05 | 冻结库存 | 409 `TASK_STOCK_FROZEN` |
| AC-M06 | 部分确认 10/12 | 200，`confirmed_qty=10`，任务 `in_progress`，剩余 2 |
| AC-M07 | 足量确认 | 200，任务 `done`，事务数 1 |
| AC-M08 | 同 `client_token` 重放 | 200，`idempotent_replay=true`，事务数仍为 1 |
| AC-M09 | 异常上报（空库位） | 200，异常行 1 条，任务 `blocked`，广播两条事件 |
| AC-M10 | 异常上报重放同 token | 200，异常仍 1 条，无重复事件 |
| AC-M11 | 无确认权限调用 confirm/exceptions | 403 |
| AC-M12 | 非作业类任务（无 `task_kind`）取 work | 409 `TASK_NOT_WORK_TASK` |
| AC-M13 | 列表排序 | 优先级 P0 在 P1 前，同优先级按计划时间，再按库位码 |
| AC-M14 | 断网提交 | 前端提示「未提交」，刷新后服务端无新增事务 |
| AC-M15 | `pool` 口径 | `direct` 派工任务不出现在待领取；对 `direct` 任务调 claim 返回 4xx |
| AC-M16 | 列表已确认量 | 一页 N 行的 `qty_confirmed` 与逐行 `_confirmed_qty` 结果一致，且聚合查询为常数次（1 次） |
| AC-M17 | 异常上报并发重放 | 同 `client_token` 并发两次，`task_exceptions` 仅 1 行、`task_events` 仅 1 条 |
| AC-M18 | 异常 Tab 口径 | hold 导致的 `blocked` 任务不出现在异常 Tab；`manual_review` 异常任务出现 |

### 10.2 测试文件与命令（唯一入口：`test.py`，禁直跑 pytest）

| 层 | 文件（实际落点） | 覆盖 |
|---|---|---|
| 后端 API | `meta/tests/service/test_wms_mobile_api.py`（新增） | AC-M09~M13、AC-M17（含扫码守卫矩阵，未单建 scan_guard 文件） |
| 后端 API | `meta/tests/api/test_wms_task_confirm_api.py`（扩展） | AC-M01~M08 |
| 后端服务 | `meta/tests/service/test_task_board_mobile.py`（新增） | scope / sort / 已确认量回填、AC-M18 |
| 前端单测 | `src/composables/__tests__/useScanGun.spec.js`（新增） | 楔入解析、间隔阈值、去重 |
| 前端单测 | `src/services/__tests__/taskBoardService.spec.js`（扩展） | 请求参数（scope/sort/workAreaId/分页）、错误归一 |
| E2E | `e2e/features/mobile-execution.spec.js`（**已跑通**，Playwright `features` + `mobile-features` 两个 project 各 4 passed） | 列表三视图按 `scope` 请求、卡片/空态渲染、非法任务 id 错误态并可返回列表（写路径由后端 API 测试覆盖） |

执行：

```
python d:\filework\test.py --file meta/tests/service/test_wms_mobile_api.py
python d:\filework\test.py --file meta/tests/api/test_wms_task_confirm_api.py
python d:\filework\test.py --file meta/tests/service/test_task_board_mobile.py
npm run test:run -- src/composables/__tests__/useScanGun.spec.js
npm run test:run -- src/services/__tests__/taskBoardService.spec.js
# E2E（需先起 FE/BE 服务）：npx playwright test e2e/features/mobile-execution.spec.js
```

回归：改动后跑 `python d:\filework\test.py --failed`（`--all` 有并发假失败，须再 `--failed` 确认）。

### 10.3 容量口径（技术依据：研究文档 §3.5）

本项目写路径是 **WAL + 单一 `sql_write_queue` 串行化**，吞吐上限 = 1 / 单次 confirm 事务耗时，与终端数量无关。因此压测不按 QPS，按「并发终端 × 每单间隔」测：

- 场景：20 / 50 台终端，每台 8s 一单，持续 5 分钟；
- 指标：confirm P95 延迟、写队列排队长度、读接口 P95（列表查询是否被写队列拖慢）；
- 通过线：P95 confirm ≤ 1s，列表接口 P95 ≤ 500ms，无 SQLITE_BUSY；
- 若不过：先减少事务内工作量（已要求推送/事件在事务外），再考虑按仓限流，**不引入 MQ**。

---

## 11. 里程碑（每步可独立评审）

| 里程碑 | 内容 | DoD |
|---|---|---|
| **M1 后端契约** | task-board `scope/sort` + 追加字段；`GET /tasks/<id>/work`；`scan_evidence` 守卫；`POST /exceptions`；单测 | AC-M01~M13 通过；桌面任务看板回归无变化 |
| **M2 前端骨架与扫码** | 路由/`MobileLayout`/`ScanInput`/`useScanGun`/反馈组件；`vite target` | 手持设备扫枪可稳定触发；单测通过 |
| **M3 执行主流程** | 列表三视图、领取、步骤校验、部分确认、异常上报 | AC-M06~M10 手工+E2E 通过 |
| **M4 实时与硬化** | socket 订阅/重连/轮询兜底、空闲锁定、断网提示、版本提示 | AC-M11~M14 通过；真机 30 分钟连续作业无假成功 |

---

## 12. 风险、回滚与开放问题

### 12.1 风险

| 风险 | 影响 | 对策 |
|---|---|---|
| WebView 版本低（70–90） | 白屏/语法错误 | `es2019` + 禁用新 API；真机验证清单 |
| 摄像头不可用 | 无法扫码 | 扫码枪为主路径，摄像头仅兜底 |
| 隐藏输入失焦 | 扫枪无响应 | 常驻隐藏输入 + 点击/可见性自动重聚焦 + 手动「手动输入」入口 |
| Wi-Fi 抖动 | 提交超时/重复 | 8s 超时 + `client_token` 幂等 + 明确「未提交」 |
| 过期/冻结硬阻断误伤处置类任务 | 合法作业被拦 | 守卫仅在携带 `scan_evidence` 时生效；处置类任务不经过 RF 确认（开放问题 1） |
| 共享设备串号 | 数据归属错误 | 空闲锁定 + 顶部常显当前用户 |

### 12.2 回滚

- 后端：四个改动均为新增路由/可选参数，回滚 = 摘除蓝图与守卫调用，不改表、不回滚数据。
- 前端：`/m` 为独立懒加载路由；回滚 = 移除菜单种子 + 路由模块，其余页面不受影响。

### 12.3 开放问题（需产品/主管确认）

1. 过期/冻结是否对**所有** `task_kind` 硬阻断？处置/报废类是否豁免？
2. 部分确认是否必须附异常原因？（当前允许仅部分确认）
3. 异常 `blocked` 后，终端是否允许「放弃任务」？（当前不允许，只能找主管）
4. 是否需要在列表按 `work_area` 过滤？（现有行级可见性是否已足够）
5. 共享设备锁定后是否必须重新输入密码，还是允许 4 位 PIN？（涉及认证改造，建议批 3）
6. **[P0]** `manual_review` 的异常行当前记 `resolved`，「待主管处理」只能由 `blocked ∧ EXISTS(resolution='manual_review')` 复合推导。任务若因 hold 解除等路径回到 `ready`，异常 Tab 会立刻不再显示该异常，而人从未处置过 → 事实被抹掉（详见 14.2-R4）。是否新增 `pending_review` 独立事实？若需要，改动 `_write_exception`/`_apply_resolution` 与 `task_exceptions` 结构（影响面：EX-12 与桌面异常列表），须单独立项，不夹带进批 2。
7. `assign_policy='direct'` 的任务在移动端「我的」里是否允许执行？（若不执行，需要额外入口或直接不展示）
8. 列表 `qty_confirmed` 是否必须显示？若要显示，接受每页一次性聚合查询；若可省略，则列表更轻，只在执行页显示。

### 12.4 决策与实现细化（2026-11-27）

> 调研依据：SAP EWM 异常码独立表 `/SCWM/ORDIM_E` + response task；D365 SCM `work exceptions log` 可配置处置 + hard cancel 仅管理员；Manhattan 主管处置拣货/处置异常；富勒/通天晓/小蜜蜂均将拣货异常做成独立模块/状态机，并设三级权限（作业员→组长→主管）与「缺货挂起」独立状态。

| # | 决策 | 实现落点 | 批次 |
|---|---|---|---|
| 1 | 默认硬阻断；按「是否有库存后果」分流，豁免走 `task_kind_profile` 配置而非硬编码 kind | `assert_scan_evidence` 读取 profile 开关（批 3） | 批 3 |
| 2 | 部分确认**不强制**原因；短拣关闭走异常上报（当前无「差异关闭」路径，需另立项） | 不改确认接口 | — |
| 3 | 终端不提供「放弃」；只提供报异常并退出。退回池依赖 release API（现无公开 API） | 移动端维持现状 | 批 3 |
| 4 | 不默认按 `work_area` 过滤（登录用户无作业区字段）；保留 service 参数供管理端传参 | `fetchTaskBoard` 已支持 `workAreaId` | 已具备 |
| 5 | 锁定后 PIN 重认证（4–6 位 + 失败计数） | 认证改造 | 批 3 |
| 6 | **新增 `pending_review`**：`manual_review` 不再写 `resolved`；待处理口径与任务状态解耦 | `_write_exception` / `_open_exception_count` / `task_board_api` / `wms_mobile_api` + 迁移 v387 | 批 2（P0） |
| 7 | `mine` = `claimed/in_progress` **或** `ready ∧ assign_policy='direct'`，且 `executor_assignee=actor` | `task_board_api._apply_scope`；前端 `claimThenOpen` 已兼容 direct，无需改 | 批 2 |
| 8 | 列表保留「计划/已确认/剩余」三字段（`qty_confirmed>0` 才有意义，但保留占位成本低） | `MobileTaskList.vue` 已实现 | 已具备 |

**#6 状态模型（落地口径）**

```
open ──(manual_review)──> pending_review ──(主管处置)──> resolved
open ──(escalate_case)──> escalated     ──(案结)──────> resolved
open ──(reallocate/adjust/...)──────────> resolved
```

- `status='resolved'` 只表示「已处置关闭」，不再表示「已送审」。
- 「待处理」查询 = `task_exceptions.status IN ('open','pending_review','escalated')`，**不再依赖** `tasks.status='blocked'`。
- EX-12（done 前禁止未处置异常）计数同步扩到上述三态。
- 迁移 `v387`：`exception_status` 枚举补 `pending_review`；存量
  `status='resolved' AND resolution='manual_review'` 回填为 `pending_review`。

**#7 口径**：`mine` 纳管「已领取/进行中」与「direct 直接指派且 ready」两类；`pool` 仍只放 `claim` 候选池，避免 direct 任务被抢。

---

## 13. 实现级细化（可直接编码）

> 本章把前 12 章的「做什么」落到「改哪个函数、什么顺序、什么签名」。事实依据均为已读代码，不含推测。

### 13.1 后端改动顺序（4 个改动，按依赖排列）

```
C1  task_board_api.py 扩展（scope/sort/字段/批量回填）        无依赖
C2  GET /tasks/<id>/work（新蓝图）                            与 C1 可并行
C3  scan_evidence 守卫 + confirm 路由接线                      依赖 C2 的扫描目标口径
C4  POST /tasks/<id>/exceptions +（可选）唯一索引 migration    依赖 C3 的错误码表
```

#### C1：`task_board_api.py`

1）函数签名扩两个参数（保持关键字参数风格，路由层透传）：

```python
def task_board_list(*, user, data_source=None, task_kind=None, status=None,
                    work_area_id=None, wave_id=None, group_id=None, item_id=None,
                    scope=None, sort='priority', page=1, page_size=50):
```

2）流水线顺序**不可调换**（`scope=pool` 需要 `is_candidate` 的 task dict，只有原始 SELECT 行才能构造；`_row` 之后字段不够）：

```python
rows = ds.execute(sql, tuple(params)).fetchall()      # 既有 SQL，不加 scope
rows = [r for r in rows if admin or _visible(_visibility_task(r), actor=actor, ...)]
rows = _apply_scope(rows, scope, actor)               # 新增：按 scope 过滤原始行
items = [_row(r) for r in rows]                       # 再投影
items = _sort_items(items, sort)                      # 新增：排序
total = len(items)                                    # 既有语义：total=过滤后全量
paged = items[start:start + page_size]
_fill_confirmed(paged, ds)                            # 新增：当页一次性聚合回填
```

3）`_apply_scope(rows, scope, actor)`：

| scope | 实现 |
|---|---|
| `None` | 原样返回 |
| `pool` | `r[4]=='ready' and (r[10] or 'direct')=='claim'` 且 `is_candidate(_visibility_task(r), actor)`（`is_candidate` 已从 `meta.core.task_assignment` 导入，见 [task_inbox_api.py](file:///d:/filework/excel-to-diagram/meta/api/task_inbox_api.py#L44)） |
| `mine` | `(r[4] in ('claimed','in_progress') or (r[4]=='ready' and (r[10] or 'direct')=='direct')) and (r[8] or '')==actor`（v387：direct 直接指派也进「我的」，见 §12.4-#7） |
| `exceptions` | `r[0] in _pending_exception_task_ids(ds, [x[0] for x in rows])`（存在未处置异常，与 task.status 解耦，见 §12.4-#6） |

`_pending_exception_task_ids` 一条 SQL，避免逐行：

```sql
SELECT DISTINCT task_id FROM task_exceptions
WHERE status IN ('open','pending_review','escalated') AND task_id IN (<候选集占位符>)
```

候选集为当次可见性过滤后的 `task_id`（上限 `_MAX_SCAN=2000`），为空则跳过查询。

4）`_sort_items(items, sort)`：

```python
_PRIORITY_RANK = {'P0': 0, 'P1': 1, 'P2': 2, 'P3': 3}
def _sort_items(items, sort):
    if sort == 'due':
        return sorted(items, key=lambda x: (x.get('due_at') or '9999-12-31', x['task_id']))
    if sort == 'location':
        return sorted(items, key=lambda x: ((x.get('from_location_code')
                     or x.get('to_location_code') or '~'), x['task_id']))
    return sorted(items, key=lambda x: (_PRIORITY_RANK.get(x.get('priority'), 9),
                                        x.get('due_at') or '9999-12-31',
                                        x.get('from_location_code')
                                        or x.get('to_location_code') or '~',
                                        x['task_id']))
```

5）`_fill_confirmed(paged, ds)` —— WHERE 与 [`_confirmed_qty`](file:///d:/filework/excel-to-diagram/meta/services/work_execution_service.py#L586-L598) **逐字同口径**，只把单参改成 IN + GROUP BY：

```sql
SELECT source_doc_id AS task_id, COALESCE(SUM(qty), 0) AS qty
FROM inventory_transactions
WHERE source_doc_type = 'warehouse_task' AND direction = 'out'
  AND reversal_of_transaction_id IS NULL
  AND id NOT IN (SELECT reversal_of_transaction_id FROM inventory_transactions
                 WHERE reversal_of_transaction_id IS NOT NULL)
  AND source_doc_id IN (<当页 task_id 占位符>)
GROUP BY source_doc_id
```

- 回填 `item['qty_confirmed'] = round(qty, 6)`；未命中的行置 `0`；`qty_remaining = max(qty_planned - qty_confirmed, 0)`（`qty_planned` 为 None 时两者都置 None）。
- `inventory_transactions` 表不存在时整体跳过（与 `_confirmed_qty` 的 `_table_exists` 守卫一致）。
- **口径说明**：`_confirmed_qty` 只统计 `direction='out'`，因此上架类任务恒为 0。这是既有语义，本批不改，也不要在列表里另造算法。

6）字段落地：

| 字段 | 来源 | 改动 |
|---|---|---|
| `priority` | `r[5]` | 仅 `_row` 追加 |
| `assign_policy` | `r[10]` | 仅 `_row` 追加 |
| `uom_code` | 新增 `LEFT JOIN uoms u ON u.id = wt.uom_id`，取 `u.code` | `_BASE_SELECT` 尾部追加列（索引 38） |
| `item_barcode` | `i.barcode` | `_BASE_SELECT` 尾部追加列（索引 39） |
| `qty_confirmed` / `qty_remaining` | 批量聚合 | `_fill_confirmed` 回填 |
| `assignee_name` | 需 `users` 表 join | **本批不做**：`_row` 已输出 `executor_assignee`（工号/用户名），前端直接展示；姓名映射留到用户系统接入（与「不臆造权限/组织表」纪律一致） |

> `_BASE_SELECT` 顶部注释写明「新增列必须追加到尾部，不得插队」——必须遵守，`_visibility_task` / `_row` 全是硬下标。

7）路由层（`task_board_route`）：解析 `scope`（`scope=mine` 与 `mine=1` 等价，同时给出时以 `scope` 为准）与 `sort`（非法值回落 `priority`，不返回 4xx，避免旧前端误传导致白屏）。

#### C2：`GET /api/v1/tasks/<task_id>/work`

新蓝图 `meta/api/wms_mobile_api.py`，骨架：

```python
@wms_mobile_bp.route('/api/v1/tasks/<task_id>/work', methods=['GET'])
@require_permission('task:read')
def work_detail_route(task_id):
    ds = _data_source()
    task = task_detail(ds, str(task_id), actor=_actor(get_current_user()))
    if task is None:                       # task_detail 返回 None = 不存在或不可见
        raise InventoryError('TASK_NOT_FOUND', '任务不存在或无权查看')
    if not (task.get('task_kind') or '').strip():
        raise InventoryError('TASK_NOT_WORK_TASK', '任务不是作业类任务',
                             {'task_id': task_id})
    ...
```

- `task_detail` 从 `meta.core.task_inbox` 导入（与 [task_inbox_api.py](file:///d:/filework/excel-to-diagram/meta/api/task_inbox_api.py#L52) 同源），**不要**复制一套可见性逻辑。
- 校验顺序固定：不存在/不可见 → 404 `TASK_NOT_FOUND`；非作业类 → 409 `TASK_NOT_WORK_TASK`（对齐 AC-M12）。

装配 SQL（一次查询，不用 `_BASE_SELECT`，因为要 `expiry_date` / `serial_tracked` / `uom` / `barcode`）：

```sql
SELECT wt.seq, wt.qty, wt.uom_id, wt.stock_status, wt.hu_id, wt.batch_id,
       wt.from_location_id, wt.to_location_id, wt.item_id,
       fl.code AS from_code, tl.code AS to_code,
       i.code AS item_code, i.name AS item_name, i.barcode AS item_barcode,
       i.serial_tracked, u.code AS uom_code,
       b.batch_no, b.expiry_date, hu.hu_no
FROM warehouse_tasks wt
LEFT JOIN locations fl ON fl.id = wt.from_location_id
LEFT JOIN locations tl ON tl.id = wt.to_location_id
LEFT JOIN items i ON i.id = wt.item_id
LEFT JOIN uoms u ON u.id = wt.uom_id
LEFT JOIN batches b ON b.id = wt.batch_id
LEFT JOIN handling_units hu ON hu.id = wt.hu_id
WHERE wt.task_id = ?
ORDER BY wt.seq
LIMIT 1
```

- 无 `warehouse_tasks` 行 → 409 `TASK_NOT_WORK_TASK`（作业任务必然有物理事实行；缺行说明不是作业任务或数据异常）。
- `qty_confirmed` 调 `WorkExecutionService(ds)._confirmed_qty(task_id)`（单任务一次 SQL，可接受；**不要**在列表里这么做）。
- `qty_remaining = max(qty - qty_confirmed, 0)`。

`scan_targets` 推导（不按 `task_kind` 硬编码清单，避免漏新类型）：

```python
role = 'from' if wt['from_location_id'] not in (None, '') else 'to'
scan_targets = {
    'location': {'role': role, 'required': True},
    'item': {'required': True},
    'batch': {'required': wt['batch_id'] not in (None, '')},
    'handling_unit': {'required': wt['hu_id'] not in (None, '')},
    'serial': {'required': bool(wt['serial_tracked'])},
}
```

`exceptions.open` 复用 `task_exceptions` 的 `status='open'` 行（只读展示）；`allowed_types` **不做常量表**，直接从 `EXCEPTION_MATRIX` 派生（见 14.2-R2）：

```python
from meta.services.work_execution_service import EXCEPTION_MATRIX
ALLOWED_TYPES = sorted(t for t, rs in EXCEPTION_MATRIX.items() if 'manual_review' in rs)
```

`capabilities`：`can_confirm = user_has_permission(user, 'warehouse_task:confirm')`（**不要**复刻权限判断），`can_report_exception` 同源。

#### C3：`assert_scan_evidence`

```python
def assert_scan_evidence(self, task_id, payload, *, task=None, wt=None) -> Dict[str, Any]:
    """移动端扫码证据校验；返回规范化证据（供事件 payload 落审计）。"""
```

校验顺序固定（AC-M01~M05 依赖顺序，不可改）：

| # | 项 | 比对 | 失败码 |
|---|---|---|---|
| 1 | 库位 | `wt.from_location_id or wt.to_location_id` 对应 `locations.code` | `TASK_SCAN_LOCATION_MISMATCH` |
| 2 | 物料 | `items.barcode` 优先，其次 `items.code`（证据值命中其一即通过） | `TASK_SCAN_ITEM_MISMATCH` |
| 3 | 批次 | `batches.batch_no`（任务有批次才校验） | `TASK_SCAN_BATCH_MISMATCH` |
| 4 | 容器 | `handling_units.hu_no`（任务有 HU 才校验） | `TASK_SCAN_HU_MISMATCH` |
| 5 | 效期 | `batches.expiry_date < today` | `TASK_BATCH_EXPIRED` |
| 6 | 库存状态 | `wt.stock_status != 'unrestricted'` | `TASK_STOCK_FROZEN` |

规范化：`_norm(v) = (v or '').strip().upper()`。

「提供即校验」语义（必须写死，否则测试口径含糊）：

- `payload` 无 `scan_evidence` 键 → 整个守卫跳过（桌面端零影响）；
- 有该键 → `location_code`、`item_code` 必填（缺 → 复用 `TASK_TOKEN_REQUIRED` 同级的新码 `TASK_SCAN_EVIDENCE_INCOMPLETE`，422）；`batch_no` / `hu_no` 按任务是否需要决定必填；
- `hu_no` 允许显式 `null`（任务无 HU 时）。

接线（`wms_task_confirm_api.confirm_task_route`，在 `profile` 分流**之前**，只此一处）：

```python
if payload.get('scan_evidence') is not None:
    service.assert_scan_evidence(task_id, payload, task=task)
```

证据落审计：`_confirm_task` 写 `task_events(payload=...)` 时把规范化证据并入 payload 的 `scan_evidence` 键（不改表结构）。

#### C4：`report_exception`

```python
def report_exception(self, task_id: Any, payload: Dict[str, Any],
                     actor: Optional[str]) -> Dict[str, Any]:
```

事务边界与幂等都放在**同一个** `with self.ds.transaction():` 内（此处修正 6.2 的「事务外先查」：SQLite 单写者下，事务内先查后写才不会与并发请求交错）：

```python
with self.ds.transaction():
    hit = self.ds.query(
        "SELECT payload FROM task_events WHERE task_id = ? "
        "AND event_type = 'exception_report' AND doc_ref = ? LIMIT 1",
        [task_id, client_token])
    if hit:                                   # 幂等命中：原样返回
        return {..., 'idempotent_replay': True}
    task = self._load_task(task_id)           # 私有方法，服务内可用
    if task['status'] not in ('ready', 'claimed', 'in_progress'):
        raise InventoryError('TASK_STATUS_INVALID', ...)
    wt = self._load_warehouse_task(task_id)
    planned = wt['qty'] if wt else None
    exc_type = payload.get('type')
    if exc_type not in MOBILE_EXCEPTION_TYPES:
        raise InventoryError('TASK_EXCEPTION_TYPE_INVALID', ...)
    ex = self._write_exception(task_id, task,
                               {'type': exc_type, 'resolution': 'manual_review',
                                'reason_code': payload.get('reason_code'),
                                'note': payload.get('note')},
                               planned, payload.get('actual_qty'), actor)
    status = self._apply_resolution(task_id, task, ex, task['status'], actor)
    self._append_task_event(task_id, 'exception_report', actor,
                            doc_ref=client_token, payload={...})
```

- 广播在事务提交后（与 `confirm_task` 相同位置），两条：`task_exception.created` + `task.state_changed`。
- 不调 `_refresh_reservation`、不产生 `inventory_transactions`。
- `_write_exception` 已产生自增 `seq`（`_next_exception_seq`），无需另行处理。
- 幂等命中时返回上次的 `exception_id` / `task_status`：从事件 payload 反解（写入时把 `exception_id` 存进 payload），避免再查一次。

### 13.2 前端：文件级契约

> **修正（本会话核实）**：`src/services/taskBoardService.js` 已存在并已封装 `fetchTaskBoard` / `confirmTask` / `escalateException`。因此**不新建 `mobileTaskService.js`**，改为在该文件追加两个函数（避免两套同源封装分叉）。

| 文件 | 导出 | 关键契约 |
|---|---|---|
| `src/services/taskBoardService.js`（改） | `fetchTaskBoard` 加 `scope/sort`；新增 `fetchWorkDetail(taskId)`；新增 `reportTaskException(taskId, payload)` | 请求体/响应键名与第 6 章完全一致 |
| `src/stores/mobileTaskStore.js` | `useMobileTaskStore` | state/actions 见下 |
| `src/composables/useScanGun.js` | `useScanGun(options)` | 返回 `{ bufferLength, lastScanAt, focus, pause, resume }`，纯逻辑可单测 |
| `src/components/mobile/ScanInput.vue` | 默认导出 | props：`active:Boolean`、`minLength:Number`；emits：`scan(value)`、`manual-open()` |
| `src/components/mobile/ScanStep.vue` | 默认导出 | props：`title`、`expected`、`status('idle'|'ok'|'error')`、`disabled`；emits：`rescan()`、`manual(value)` |
| `src/components/mobile/FeedbackBanner.vue` | 默认导出 | props：`tone('success'|'error'|'warn')`、`text`；内部调 `navigator.vibrate` + `AudioContext` 短音 |
| `src/components/mobile/ExceptionSheet.vue` | 默认导出 | props：`allowedTypes`；emits：`submit({type, reason_code, note, actual_qty})` |
| `src/views/mobile/MobileTaskList.vue` | 页面 | 只有 scope 切换、卡片、下拉刷新 |
| `src/views/mobile/MobileTaskExecute.vue` | 页面 | 步骤机见 13.3 |
| `src/layouts/MobileLayout.vue` | 默认导出 | 顶部状态条（用户/在线点/退出）+ `<slot/>` + `env(safe-area-inset-bottom)` |

Store 结构（最小集，不做泛化）：

```js
state: {
  scope: 'pool',            // pool | mine | exceptions
  items: [], total: 0, page: 1,
  loading: false, error: null,
  taskId: '',               // 当前任务标识（归一后唯一来源，见 14.2-R1）
  currentTask: null, work: null,
  pendingTokens: {},        // taskId → client_token（幂等键，重试复用，见 14.2-R3）
  submitting: false,
  connection: 'online'      // online | offline | degraded
}
actions:
  loadList({ reset })       // 调 fetchTaskBoard({scope, page, pageSize:20, sort})
  openTask(taskId)          // 调 fetchWorkDetail → normalizeTask 后写 taskId/currentTask/work
  getOrCreateClientToken(taskId)
  clearClientToken(taskId)  // 仅确认成功 / 任务变为不可执行时清理
  claimThenOpen(taskId)     // 仅 assign_policy==='claim' && status==='ready'
  submitConfirm(payload)    // 包一层：submitting 开关 + 错误归一
  submitException(payload)
```

注意事项：

- **不要**把 `qty_confirmed` 的语义在前端重算；列表直接显示后端值，为 `null` 时显示「—」。
- 错误归一：后端 `{success:false, message, error_code}` → `error.message` 直接展示，`error.code` 驱动「重扫当前步 / 提示找主管」分支。前端**不维护**错误码→文案表（避免与后端漂移），仅对 3 类做行为分支：`TASK_SCAN_*`（留在当前步）、`TASK_STATUS_INVALID`（回列表刷新）、网络错误（提示未提交）。

### 13.3 执行页步骤机（`MobileTaskExecute.vue`）

```js
const step = ref('location')   // location → item → batch? → hu? → qty → serial? → done
const scanned = reactive({ location: '', item: '', batch: '', hu: '' })
const qty = ref(null)
const serials = ref([])
const clientToken = ref(store.getOrCreateClientToken(taskId))  // 唯一定义在 store，见 14.2-R3

// 由 work.scan_targets 决定跳过项，不硬编码 task_kind
function nextStep(cur) {
  if (cur === 'location') return 'item'
  if (cur === 'item')     return work.scan_targets.batch.required ? 'batch' : 'qty'
  if (cur === 'batch')    return work.scan_targets.handling_unit.required ? 'hu' : 'qty'
  if (cur === 'hu')       return 'qty'
  if (cur === 'qty')      return work.scan_targets.serial.required ? 'serial' : 'done'
  if (cur === 'serial')   return 'done'
}
```

- 扫码分派：`handleScan(value)` 按 `step` 写入 `scanned[step]`；本地做规范化比较（`trim().toUpperCase()`）用于即时红/绿反馈，**不替代**服务端校验。
- 批次步支持「任务无批次则跳过」，但 `scan_targets.batch.required=false` 时若用户扫了值不阻断（服务端也不校验）。
- 数量步：默认值为 `work.qty_remaining`；`inputmode="numeric"`；`1 ≤ qty ≤ qty_remaining`。
- 序列号步：`serials.length` 必须等于 `qty`，不足时确认按钮禁用并提示「还差 N 个」。
- 确认：`step==='done'` 前先调 `submitConfirm({client_token, lines:[{seq:work.seq, qty, serial_nos:serials}], scan_evidence:{location_code, item_code, batch_no, hu_no}})`。
- 失败：`TASK_SCAN_*` → 回到对应步并清空该步值；其余错误保留已扫值，只提示。

### 13.4 工作拆解（WBS，可逐项分配）

| # | 任务 | 主要文件 | 依赖 | 验证 |
|---|---|---|---|---|
| T1 | board 扩展（C1） | `meta/api/task_board_api.py` | — | `python d:\filework\test.py --file meta/tests/api/test_task_board_api.py`（扩展 scope/sort/聚合用例） |
| T2 | work 详情（C2） | `meta/api/wms_mobile_api.py`、`meta/server.py` | — | `python d:\filework\test.py --file meta/tests/api/test_wms_mobile_api.py` |
| T3 | scan 守卫（C3） | `meta/services/work_execution_service.py`、`meta/api/wms_task_confirm_api.py` | T2 | `python d:\filework\test.py --file meta/tests/service/test_work_execution_scan_guard.py` |
| T4 | 异常上报（C4） | 同 T3 + 可选 migration | T3 | `python d:\filework\test.py --file meta/tests/api/test_wms_mobile_exception_api.py` |
| T5 | 前端骨架 + 扫码 | `router/modules/mobile.js`、`layouts/MobileLayout.vue`、`components/mobile/ScanInput.vue`、`ScanStep.vue`、`composables/useScanGun.js`、`vite.config.js` | — | `npm run test:run -- src/composables/__tests__/useScanGun.spec.js` |
| T6 | 列表三视图 | `views/mobile/MobileTaskList.vue`、`stores/mobileTaskStore.js`、`services/taskBoardService.js` | T1、T5 | 手工 + `tests/e2e/mobile-list.spec.js` |
| T7 | 执行主流程 | `views/mobile/MobileTaskExecute.vue`、`components/mobile/ExceptionSheet.vue` | T2、T3、T4、T5 | `tests/e2e/mobile-execution.spec.js` |
| T8 | 实时/锁定/硬化 | `composables/useWorkTaskSocket.js`、`useIdleLock.js`、`stores/notificationStore.ts` | T6、T7 | 真机 30 分钟连续作业 |

并行建议：T1 与 T2/T5 可三线并行；T3 等 T2 的 `scan_targets` 口径定稿后再动；T4 复用 T3 的错误码表。

### 13.5 真机验收前置清单（设备侧，非代码）

| # | 项 | 值 | 判定 |
|---|---|---|---|
| D1 | 扫码输出模式 | 键盘楔入（Keystroke） | 能触发 `keydown` |
| D2 | 后缀 | 统一 Enter | 无 Tab 混发 |
| D3 | 前缀 | 关闭或固定单字符 | 解析结果不含设备前缀 |
| D4 | 字符间延迟 | 50–100ms | 连扫 50 次无丢字符 |
| D5 | 键盘 | 默认英文，禁用中文输入法 | 无组字吞键 |
| D6 | 特殊字符 | 按 KeyEvent 发送 | `-` `/` 正常入缓冲 |
| D7 | 系统 | Android 7–11，WebView 70–90 | 无白屏 |
| D8 | 屏幕 | 最小 720×1280 | 按钮 ≥56px 可点 |
| D9 | 网络 | Wi-Fi 弱网（丢包 5%） | 超时提示「未提交」 |
| D10 | 音量 | 媒体音量 > 0 | 成功/失败音可辨 |

### 13.6 落地回写（2026-11-27 实测）

**完成范围**：C1–C4 后端 + T5–T8 前端代码均已落地；未提交 git。

后端（对应 §13.1）：

| # | 文件 | 结果 |
|---|---|---|
| C1 | `meta/api/task_board_api.py`（scope/sort/字段/批量回填）、`meta/api/wms_mobile_api.py` 新增蓝图、`meta/server.py` 注册 | 完成，`test.py --file` 通过 |
| C2 | `GET /api/v1/tasks/<task_id>/work` | 完成 |
| C3 | `work_execution_service.assert_scan_evidence` + `wms_task_confirm_api` 接线 | 完成 |
| C4 | `POST /api/v1/tasks/<task_id>/exceptions`（白名单 = `EXCEPTION_MATRIX` 派生） | 完成 |

前端（对应 §13.2/§13.3）：

| # | 文件 | 结果 |
|---|---|---|
| T5 | `router/modules/mobile.js`、`layouts/MobileLayout.vue`、`AppRootLayout.vue`（`meta.layout==='mobile'` 分支）、`composables/useScanGun.js`、`components/mobile/ScanInput.vue`、`ScanStep.vue`、`FeedbackBanner.vue`、`vite.config.js`（`target:'es2019'`） | 完成 |
| T6 | `views/mobile/MobileTaskList.vue`、`stores/mobileTaskStore.js`、`services/taskBoardService.js` | 完成 |
| T7 | `views/mobile/MobileTaskExecute.vue`、`components/mobile/ExceptionSheet.vue` | 完成 |
| T8 | `composables/useWorkTaskSocket.js`（复用唯一 socket + 15s 轮询）、`useIdleLock.js`、`stores/notificationStore.ts`（新增 `onChangeEvent` 订阅） | 完成 |

**实测修正（与方案假设的偏差，均已按事实编码）**：

1. `warehouse_tasks` 无 `seq` 列（一行一任务，`task_id UNIQUE`）→ 协议固定 `work.seq = 1`。
2. `meta.core.task_inbox.task_detail` 不返回 `task_kind`/`code` → 可见性闸门（fail-closed）通过后，再经 `WorkExecutionService.load_task` 取完整字段；不改 task_detail 签名。
3. 辅助字段（`items.barcode`、`items.serial_tracked`、`batches.expiry_date`、`handling_units.hu_no`、`uoms.code`）全部走 `_scalar` 单列读取，缺表/缺列/无行一律 `None`，不让整页 500。
4. `task_events.id` 无默认值 → 写事件必须显式生成 uuid。
5. `httpClient.apiV1` 不抛异常，错误经 `res.code / res.error_code / res.message` 返回 → store 统一 `normalizeError` 归一化，不依赖 try/catch。
6. 项目 ESLint `max-lines-per-function: 30` → `useScanGun`/`useIdleLock`/`useWorkTaskSocket` 均拆为「纯逻辑工厂 + 生命周期绑定」两段，行为不变。

**验证证据（本轮实际执行）**：

- `npm run build:raw` → `✓ built in 57.66s`，exit 0；产物含 `MobileTaskList` / `MobileTaskExecute` chunk。
- `npx vitest run src/composables/__tests__/useScanGun.spec.js` → 6 passed。
- `npx eslint`（15 个新增/修改文件）→ 0 error；仅 2 个既有 `URLSearchParams no-undef` warning（`AppRootLayout.vue`、`taskBoardService.js` 既有写法）。
- 未执行：真机 D1–D10（需真实手持设备）；`e2e/features/mobile-execution.spec.js` 已在本地 FE/BE 跑通（见 §13.6.1）。

**13.6.1 v387 增量（2026-11-27，回应 §12.3-#6 / #7）**：

| # | 文件 | 结果 |
|---|---|---|
| 迁移 | `meta/migrations/v387__task_exception_pending_review.py` | 新增 `exception_status.pending_review` + 回填 `resolved ∧ manual_review → pending_review`（清空 resolved_by/at），幂等/可校验，`test_migrations_contracts.py` 24 passed |
| 后端 #6 | `work_execution_service._write_exception`（manual_review→pending_review）、`_open_exception_count` ×3（work_execution / asset_task / production_reporting）、`task_board_api._pending_exception_task_ids`、`wms_mobile_api._open_exceptions` | 待处理口径统一为 `status IN ('open','pending_review','escalated')`，与 `tasks.status` 解耦；EX-12 不放行 |
| 后端 #7 | `task_board_api._apply_scope` | `mine` 纳入 `ready ∧ direct ∧ assignee=actor`，direct 任务在 RF 端有入口；`pool` 仍只放 claim 候选 |
| 测试 | `test_task_board_mobile.py` / `test_wms_mobile_api.py` / `test_work_execution_service.py` / fixture | 口径注释与断言同步；新增 direct→mine、异常与任务状态解耦用例，全部通过（11 / 21 / 26 passed） |
| E2E | `e2e/features/mobile-execution.spec.js`（新增） | `npx playwright test e2e/features/mobile-execution.spec.js --project=features` / `--project=mobile-features` → 各 4 passed。首次运行暴露真实集成缺陷：`GET /api/v1/task-board` 被 v1 弃用中间件判 410（页面显示 "has moved to /api/v2/bo/task-board"），`meta/server.py` 的 `V1_SPECIAL_PREFIXES` 补 `'task-board'` 后 `curl.exe` 验证返回 401（非 410），重跑通过 |

§10 的 8 条开放问题已在 §12.4 给出决策：#6 本批落地，其余按表延后/维持。

---

## 14. 单一事实审视（SSoT）

> 判据：同一业务事实在系统里只有一个**权威源**，其余位置只能是「投影/快照/派生视图」，且不得写回。本节逐项对照本方案与代码现状，标出已存在或本方案引入的重复定义。

### 14.1 事实 → 权威源 → 本方案中的副本

| # | 事实 | 唯一权威 | 本方案中的副本/派生 | 禁止行为 |
|---|---|---|---|---|
| 1 | 任务状态 | `tasks.status`（唯一写入口在服务层 `_next_status` / `_set_task_status`） | 列表、详情、`task.state_changed` 推送均为读 | 前端确认成功后自行置 `done`；从事件回放推导状态并写回 |
| 2 | 计划量/物料/批次/库位 | `warehouse_tasks`（选择快照 W-06，只读，不参与对账） | task-board `qty_planned`、work `work.qty` 是投影 | 用扫码值覆盖计划事实；异常处置时改写快照 |
| 3 | 已确认量 | `inventory_transactions` 未冲销出账腿（`_confirmed_qty`） | 列表批量聚合、work 单任务聚合、confirm 响应 `confirmed_qty` | 前端累加本地提交量；用「上次 remaining」反推本次 |
| 4 | 剩余量 | 服务端派生（`remaining_qty` / `qty_remaining`） | 列表、work、confirm 三处输出 | 前端重算；三者混用（以最新响应覆盖） |
| 5 | 幂等 | `task_events` 部分唯一索引 + `client_token` | 前端仅保存 token 用于重试 | 每次重试新生成 token；用本地 flag 当「已提交」 |
| 6 | 扫码证据 | 服务端校验结论 + `task_events.payload` | 前端 `scanned` 只做即时反馈 | 把扫码值当作物料事实展示为「已核对」 |
| 7 | 异常待处理 | `task_exceptions.resolution` + `tasks.status` 的**复合**推导 | 异常 Tab 的 `EXISTS` 查询 | 只按 `status='blocked'` 判定；按 `status='open'` 反查 |
| 8 | 扫描目标 | `GET /tasks/<id>/work` 的 `scan_targets`（服务端由 from/to、batch_id、hu_id、serial_tracked 推导） | 无 | 前端按 `task_kind` 硬编码步骤与必填项 |
| 9 | 异常类型白名单 | `EXCEPTION_MATRIX` | work 的 `allowed_types`（派生输出） | 新蓝图自建类型常量表 |
| 10 | 权限 | `require_permission` + `user_has_permission` | `capabilities` 只表达按钮可用性 | 把前端 `meta.permission` 当安全边界 |
| 11 | 步骤机状态 | 前端 `step`（纯 UI 状态） | — | 用 `step` 判断任务是否可确认；把 UI 状态回写服务端 |
| 12 | 数量与单位 | `wt.qty` + `wt.uom_id`（`uom_code` 展示） | `base_qty` 仅基本单位参考 | 把 `base_qty` 当确认量；两列同屏混显 |
| 13 | 会话/锁定 | 服务端会话（安全边界） | 前端 5 分钟闲置锁定（体验） | 把前端锁定当安全机制 |
| 14 | 任务标识 | 列表 `task_id` / 详情 `id`（**既有分叉**） | store 单点归一为 `taskId` | 各处写 `task.task_id \|\| task.id` 兜底 |

### 14.2 本次审视发现的问题与处置

**R1｜任务标识双命名（既有分叉，本方案会放大）**
- 证据：`task_board_api._row` 输出 `task_id`；[task_inbox.py](file:///d:/filework/excel-to-diagram/meta/core/task_inbox.py#L92-L94) `_row_to_task` 输出 `id`。移动端两页都会碰到两种键。
- 处置：`mobileTaskStore.normalizeTask(task)` 是**唯一**映射点（`taskId = task.task_id || task.id`），组件只读 `store.taskId`；service 层不做兜底。

**R2｜异常类型白名单差点被复制成第二份清单**
- 原设计：新蓝图写 `MOBILE_EXCEPTION_TYPES` 常量 + 启动期断言。断言只能发现漂移，不能消除第二份定义。
- 已改：`allowed_types` 由 `EXCEPTION_MATRIX` 派生（13.1-C2 代码块）。UI 若要隐藏 `short_pick`，仅在组件内做展示过滤并注明，**不新增服务端清单**。

**R3｜幂等键归属在组件，重挂载即换 token**
- 原设计：`clientToken` 为 `MobileTaskExecute` 的局部 `ref`，离开页面再进入会重新生成 → 上一次超时的请求可能已落库，重试变成第二笔。
- 已改：token 由 store 的 `pendingTokens[taskId]` 持有（13.2/13.3），只在成功或任务不可执行时清理。组件卸载不影响。

**R4｜「待主管处理」没有独立事实落点（本方案唯一实质性 SSoT 缺陷）**
- 现状：`_write_exception` 对非 `escalate_case` 一律写 `status='resolved'`；`manual_review` 的「待处理」只能由 `blocked ∧ EXISTS(resolution='manual_review')` 复合推导。
- 风险：任务若经 hold 解除等路径回到 `ready`，异常 Tab 立即不再显示该异常，而人对该异常从未处置 → 事实被抹掉且不可追溯。
- 处置：批 2 **不改** `_write_exception`（避免夹带 migration 与桌面口径变更）；但把「是否需要 `pending_review` 独立事实」升级为 P0 产品决策（原开放问题 6）。若决策为「需要」，最小改动是 `task_exceptions` 增 `pending_review INTEGER` 并在 `_apply_resolution` 复位，影响 EX-12 与桌面异常列表，需单独评估。

**R5｜`qty_planned` 与 `base_qty` 同屏易误读**
- 处置：RF 界面只展示 `qty_planned + uom_code`；`base_qty` 不进移动端 UI，确认请求的 `lines[].qty` 一律用任务单位。

### 14.3 审视结论

| 判定 | 项 |
|---|---|
| 一致，无需改动 | 状态、计划量、已确认量、剩余量、幂等、扫码证据、扫描目标、权限 |
| 本轮已修正 | R2（白名单派生）、R3（token 归 store） |
| 写入实现约束 | R1（唯一归一函数）、R5（数量展示口径） |
| 待产品决策 | R4（`pending_review` 是否独立落点，P0） |

结论：方案没有新增**写路径**，所有新增接口只读既有事实或复用既有服务方法；不足以构成「同一事实两处可写」的结构性问题。唯一需要决策的是 R4 的事实落点。

---

## 附录 A：契约便签（实现时先看这里）

```
task-board row 实际键名（_row 现状，前端必须以这些键为准）：
  task_id(不是 id), code, title, type, status, task_kind, group_id,
  from_location_code, to_location_code, item_code, item_name,
  qty_planned(不是 qty), base_qty, batch_no, stock_status, hu_no,
  reservation_id, wave_id, wave_no, work_area_id, group_no,
  executor_assignee(唯一领取人字段，无 assignee 别名), due_at, updated_at
  → 注意：_row 不输出 id / from_location_id / to_location_id / item_id /
    batch_id / uom_id / warehouse_id；需要 id 时前端用 task_id

task-board 新增键（本批追加）：
  priority, assign_policy, uom_code, item_barcode, qty_confirmed, qty_remaining
  （assignee_name 本批不做，见 13.1-C1-6）

task-board scope：pool = ready + assign_policy='claim' + is_candidate(actor)
                   mine = claimed/in_progress + executor_assignee=actor
                   exceptions = blocked + EXISTS(task_exceptions.resolution='manual_review')

confirm 请求：{ client_token, lines:[{seq,qty,serial_nos?}], scan_evidence?, exception? }
confirm 摘要：{ task_status, previous_status, confirmed_qty, remaining_qty,
                transaction_ids, exception_ids, reversal_ids, idempotent_replay }

异常上报请求：{ client_token, type, reason_code, note, actual_qty? }
异常上报响应：{ exception_id, task_status, idempotent_replay }

错误码新增：TASK_SCAN_*_MISMATCH / TASK_BATCH_EXPIRED / TASK_STOCK_FROZEN
错误码复用：TASK_NOT_WORK_TASK / TASK_STATUS_INVALID / TASK_EXCEPTION_OPEN /
            TASK_EXCEPTION_TYPE_INVALID / TASK_EXCEPTION_MATRIX_INVALID

socket：复用 notificationStore 的 io('/') + change_event，不新建连接
```

---

## 附录 B：二次核查修正记录（2026-11-27）

| # | 原方案问题 | 核查依据 | 修正 |
|---|---|---|---|
| 1 | 「前端尚无 socket 客户端」 | [notificationStore.ts](file:///d:/filework/excel-to-diagram/src/stores/notificationStore.ts#L143-L175) 已有 `io('/')` + `change_event` + 轮询 | 改为复用/抽单例，禁止第二个连接（5.4） |
| 2 | 池子 = `status=ready` | [claim_task](file:///d:/filework/excel-to-diagram/meta/core/task_assignment.py#L255-L285) 强制 `assign_policy='claim'` + 候选池 | pool 口径对齐；`direct` 不进池且不调 claim（4.1） |
| 3 | `remaining` 字段 | 实际键为 `remaining_qty`（`_confirm_task`/`_summary`） | 契约与附录改正（6.1） |
| 4 | 新增 `INVALID_RESOLUTION` / `INVALID_EXCEPTION_TYPE` | 已有 `TASK_EXCEPTION_MATRIX_INVALID` / `TASK_EXCEPTION_TYPE_INVALID` | 改为复用既有码（6.3） |
| 5 | 异常上报幂等「无需改表」 | 唯一索引仅覆盖 `confirm/production_report` | 补事务内先查后写；推荐 migration 扩索引（6.1(4)、6.2-5） |
| 6 | 列表 `qty_confirmed` 未定来源 | `_confirmed_qty` 每任务一次 SQL | 改为单次批量聚合，禁 N+1（6.1(1)） |
| 7 | 行内缺 `priority` 表述为缺 SQL | `_BASE_SELECT` 已含 `t.priority`/`t.assign_policy` | 只需 `_row` 输出；仅 uom_code/barcode 需加 join（2、6.1） |
| 8 | 「手机端适配」无规范对齐 | 项目已有 `useBreakpoints` + AppShell 768 抽屉 + 双端规范 | 新增 5.7：`/m` 为业务形态，复用断点与 CSS 变量 |
| 9 | 序列号仅一句话 | `_assert_serials` 强制 SN 数 = 确认量 | 补 SN 列表 UI 与提交契约（4.2） |
| 10 | `App.vue` 分支未落点 | `AppRootLayout` 恒定包裹 | 改为在 `AppRootLayout` 内读 `meta.layout`（3.1） |
| 11 | 异常 Tab 只按 `blocked` | `blocked` 含 hold 等来源；`manual_review` 异常行是 `resolved` | 改为 `blocked` + `EXISTS(resolution='manual_review')`（4.1、6.1） |
| 12 | 新建 `mobileTaskService.js` | [taskBoardService.js](file:///d:/filework/excel-to-diagram/src/services/taskBoardService.js) 已封装 `fetchTaskBoard`/`confirmTask` | 改为在既有文件追加两个函数（5.1、13.2） |
| 13 | 附录 A 字段名失真（`id`/`qty`/`assignee`/`warehouse_id`） | `_row` 实际输出 `task_id`/`qty_planned`/`executor_assignee`，且不含 id 类字段 | 附录 A 重写为真实键名；`assignee_name` 降为本批不做（附录 A） |
| 14 | 异常上报幂等「事务外先查」 | SQLite 单写者，事务外查询会与并发写交错 | 改为事务内第一步查后写（13.1-C4） |
| 15 | 单一事实审视（第 14 章） | 白名单复制、token 归组件、`id`/`task_id` 双键、「待处理」无独立落点 | 白名单改派生、token 归 store、归一函数唯一、R4 升级 P0（13/14 章） |

---

## 15. 批 3 通用化设计：作业层 PDA 底座（Shell + Domain Adapter）

> 前置：批 2 已交付 WMS 单域的「列表三视图 + 扫码执行 + 异常上报」。本章定义如何在不改变现有行为的前提下，把页面拆成「通用壳 + 领域适配器」，供生产报工 / 资产巡检等作业域复用。
> 原则：**先等价迁移，再抽象**；抽象以「第二个域接入成本 ≤ 200 行适配器」为验收，不以「配置项齐全」为目标。

### 15.1 目标与非目标

| | 内容 |
|---|---|
| 目标 | 1) 页面骨架 / 扫码输入 / 步骤机 / 生命周期（闲置锁、socket 刷新）抽为通用层；2) WMS 特化逻辑下沉到 `wmsTaskAdapter`；3) 新域只写适配器 + 路由，不改通用层；4) 迁移期间现有 E2E 与单测全程绿 |
| 非目标 | 不做桌面端复用；不做通用表单引擎；不抽象后端 confirm 语义；不做多任务批量作业（批 4）；不为「可能存在的差异」预留配置项 |

### 15.2 现状耦合点（必须拆开的 4 处）

| # | 位置 | 耦合内容 |
|---|---|---|
| C1 | `MobileTaskExecute.vue` 的 `steps` computed | 直接读取 `work.item / from_location / to_location / batch / handling_unit`，WMS 结构写死 |
| C2 | `MobileTaskExecute.vue` 的 `submitConfirm` | 写死 `lines:[{seq:1, qty}]` 与单一数量输入 |
| C3 | `MobileTaskList.vue` | 三视图 `TABS` 固定、卡片模板绑定 `qty_planned / from_location_code ...` |
| C4 | `mobileTaskStore.js` | 同时承担「领域字段归一」与「通用分页 / 错误归一 / 幂等 token」 |

### 15.3 目标结构

```
src/
├─ components/work-exec/            # 通用层（不含任何 WMS 字段）
│  ├─ WorkTaskListShell.vue         # tabs + 计数 + 错误/空态 + 加载更多（卡片走 slot）
│  ├─ WorkTaskCard.vue              # 默认卡片（可被 slot 覆盖）
│  ├─ WorkExecutionShell.vue        # 头部卡 + 步骤区 + 确认区 + 异常入口 + 锁定层
│  ├─ WorkScanStep.vue              # = 现 ScanStep（改名，逻辑不变）
│  ├─ ScanInput.vue                 # 位置不动
│  ├─ FeedbackBanner.vue            # 位置不动
│  └─ ExceptionSheet.vue            # 位置不动
├─ composables/
│  ├─ useScanStepMachine.js         # 新增：步骤机（从页面抽取）
│  ├─ useWorkBoard.js               # 新增：列表分页/scope/错误归一（adapter 注入）
│  ├─ useWorkTask.js                # 新增：详情/提交/幂等 token（adapter 注入）
│  └─ useScanGun / useIdleLock / useWorkTaskSocket    # 不动
├─ adapters/work/
│  ├─ wmsTaskAdapter.js             # 批 2 的 WMS 特化逻辑全部落此
│  ├─ defaultScanSteps.js           # scan_targets → 通用步骤的默认映射
│  └─ index.js                      # registry：domain → adapter（lazy import）
└─ views/mobile/
   ├─ MobileTaskList.vue            # ~40 行：组装 Shell + adapter
   └─ MobileTaskExecute.vue         # ~60 行：组装 Shell + adapter
```

### 15.4 Adapter 契约

```js
/**
 * @typedef {Object} WorkTaskAdapter
 * @property {string} id                         // 'wms'
 * @property {'wms'|'production'|'asset'} domain
 * @property {Array<{value:string,label:string}>} scopes
 * @property {Record<string,string>} statusLabels
 * @property {(task:object)=>string} taskIdOf
 * @property {(task:object)=>string} statusOf
 * @property {(item:object)=>{code:string,title:string,meta:string[][]}} cardView
 * @property {(p:{scope,page,pageSize,sort})=>Promise<any>} fetchBoard
 * @property {(res:any)=>{items:Array,total:number,hasMore:boolean}} normalizeBoard
 * @property {(taskId:string)=>Promise<any>} fetchWork
 * @property {(ctx:{work:object,scanTargets:object})=>Array<ScanStepDef>} buildSteps
 * @property {(ctx:{evidence:object,form:object,clientToken:string})=>object} buildConfirmPayload
 * @property {(taskId:string,payload:object)=>Promise<any>} submitConfirm
 * @property {(taskId:string,payload:object)=>Promise<any>} submitException
 * @property {(work:object)=>Array<{value:string,label:string}>} allowedExceptionTypes
 * @property {(work:object)=>{can_confirm?:boolean,can_report_exception?:boolean}} capabilities
 */

/** @typedef {{key:string,title:string,expected:string,match:(v:string)=>boolean,required?:boolean}} ScanStepDef */
```

约束：

1. `buildSteps` 默认实现 = `defaultScanSteps(work, scanTargets)`，按 `scan_targets` 的 `required` 与 `work` 字段生成；WMS 直接复用，不重写。
2. 异常类型必须来自服务端 `work.allowed_types`（派生自 `EXCEPTION_MATRIX`），adapter **不维护清单**（§14.2-R2）。
3. `buildConfirmPayload` 只负责形状，不决定后端语义；其它域可产出多行 / 测量值 / 序列号。
4. `capabilities` 只表达按钮可用性，不作为安全边界（§14.1-#10）。

### 15.5 通用组件接口

| 组件 | props | emits | slots |
|---|---|---|---|
| `WorkTaskListShell` | `scopes, activeScope, items, total, loading, error, hasMore, statusLabels, taskIdOf, cardView` | `switch-scope, refresh, load-more, open` | `card(item)` |
| `WorkExecutionShell` | `task, work, capabilities, statusLabels, step, stepIndex, stepCount, stepStatus, evidence, locked, submitting, error` | `scan, rescan, restart-steps, confirm, exception, back, unlock` | `header-fields`, `confirm-form`, `exception-form` |
| `useScanStepMachine(stepsRef)` | — | 返回 `{stepIndex,currentStep,stepStatus,evidence,rescan,restart,isComplete}` | — |

`WorkExecutionShell` 不含任何业务字段渲染：头部字段走 `header-fields` slot（WMS 传 8 个字段），确认区走 `confirm-form` slot（WMS 传数量输入）。

### 15.6 状态归属

| 状态 | 归属 | 说明 |
|---|---|---|
| 列表 scope / 分页 / 错误 | `useWorkBoard(adapter)` | adapter 提供 `fetchBoard / normalizeBoard` |
| 详情 work / 提交中 / 幂等 token | `useWorkTask(adapter)` | token 存 `sessionStorage['pendingToken:<domain>:<taskId>']`，卸载不丢（沿用 §14.2-R3） |
| 步骤机（步序/状态/证据） | `useScanStepMachine` | 纯 UI 状态，不回写服务端（§14.1-#11） |
| 闲置锁 | `useIdleLock` | 体验层，非安全边界（§14.1-#13） |
| `mobileTaskStore` | 过渡期保留 | 内部改调上述 composable；对外 API 不变，迁移完可删 |

### 15.7 路由与注册

- 现有 `/m`、`/m/task/:taskId` 的 `meta` 补 `domain: 'wms'`。
- 新域路由示例：`/m/prod`、`/m/prod/task/:taskId`，`meta.domain='production'`。
- `adapters/work/index.js` 用 `lazy import` 注册，避免把其它域打进 WMS chunk。

### 15.8 实施步骤（每步行为等价、可单独验收）

| 步 | 内容 | DoD |
|---|---|---|
| S1 | 抽 `useScanStepMachine` + 单测（搬迁现执行页步骤机逻辑） | 匹配 / 不符 / 重扫 / 完成四类用例通过；执行页行为不变 |
| S2 | 抽 `WorkTaskListShell` + `WorkTaskCard`，`MobileTaskList` 变薄 | `mobile-execution.spec.js` 列表用例两 project 绿；类名保持 `.mobile-list__*`、`.task-card` |
| S3 | 抽 `WorkExecutionShell` + `wmsTaskAdapter` | 执行页 / 错误态用例绿；`buildSteps` / `buildConfirmPayload` 单测通过 |
| S4 | 第二个域试点（建议生产报工）：只写 adapter + 路由 + 一个 E2E | 适配器 ≤ 200 行；不改 `components/work-exec/*`；新 E2E 绿 |
| S5 | 补异常上报 E2E（当前仅后端测试） | 上报后任务转 `blocked`、异常 Tab 可见 |

> 落地进度（2026-11-27）：S1–S3 已完成。新增 `useScanStepMachine`（7 用例）、`WorkTaskListShell` / `WorkTaskCard`、`WorkExecutionShell` / `WorkScanStep`、`adapters/work/{wmsTaskAdapter,defaultScanSteps}`（6 用例）；`MobileTaskList` / `MobileTaskExecute` 改为组装层。验证：`mobile-execution.spec.js` 两 project 6 passed；`eslint` 通过。S4 待第二作业域确定后再做。

### 15.9 测试矩阵

| 层 | 文件 | 覆盖 |
|---|---|---|
| 单测 | `src/composables/__tests__/useScanStepMachine.spec.js`（新增） | 步序推进、错扫不前进、重扫清证据、完成回调 |
| 单测 | `src/adapters/work/__tests__/wmsTaskAdapter.spec.js`（新增） | `buildSteps` 按 `scan_targets.required` 生成、`buildConfirmPayload` 形状、`cardView` 键名 |
| 单测 | 现有 `taskBoardService.spec.js` / `useScanGun.spec.js` | 不改，保持绿 |
| E2E | `e2e/features/mobile-execution.spec.js` | 迁移全程保持两 project 各 4 passed |
| E2E | 新域 `mobile-<domain>.spec.js` | 列表三视图 + 非法 id 错误态（最小集） |
| 后端 | `test_server_app_integration.py` | 新域若新增 `/api/v1/<segment>` 路由，必须登记 `V1_SPECIAL_PREFIXES` 并断言非 410（`task-board` 已踩坑） |

### 15.10 风险与对策

| 风险 | 对策 |
|---|---|
| 抽象泄漏（WMS 字段混进通用层） | 通用组件用 slot，不用字段配置；review 时检查 `components/work-exec/` 无 `qty_planned / from_location` 等字样 |
| 过早抽象（只有 1 个域） | S1-S3 只做等价迁移，由现有 E2E 守住；S4 用真实第二域验证，适配器超 200 行则回看契约缺口 |
| 差异过大（无扫码步骤的域） | shell 允许 `steps=[]` 直接进确认区；`confirm-form` slot 可为空（只读任务） |
| bundle 膨胀 | adapter `lazy import`，按路由拆 chunk |
| 幂等 token 丢失 | token 键含 `domain + taskId`，存 `sessionStorage`，刷新/重进复用 |

### 15.11 验收总则

- 新域接入的**唯一改动面** = `src/adapters/work/<domain>Adapter.js` + 路由 + 页面组装（≤ 40 行/页）+ 一个 E2E。
- 通用层 `components/work-exec/`、`composables/` 不得出现具体业务字段名。
- 现有 WMS E2E 与单测每步之后全绿；新增后端路由必须过 `V1_SPECIAL_PREFIXES` 断言。
