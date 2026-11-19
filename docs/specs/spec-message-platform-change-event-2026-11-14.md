# Spec / RFC：消息平台 — 变更事件 · 订阅派发 · 消息中心

- 版本：**v2.4**（2026-11-18）
- 状态：P0/P1-a~i 已实现（2026-11-17，含 P1-g）；P2 技术债 P2-1~P2-5 已清理，产品级 P2 待排期
- 关联：`spec-notification-task-alert.md`、`meta/migrations/add_change_notification_tables.sql`、`meta/migrations/v228__change_events_retention.py`
- 变更记录：
  - v1.0：变更事件 + 订阅派发 + 飞书打通（P0-a~d）
  - v2.0：按消息中心全链路审计结论重写需求边界，补齐收件箱、投递记录、异步派发、安全隔离、前端与偏好中心；新增头部产品对标章节
  - v2.1：确定「消息中心为主 + task 可执行附件」的载体选型；新增 FR-13 Task 桥接；`notification_inbox` 增加 `task_id`；关闭 P2-6 双轨收件箱
  - v2.2：补 SAP E/W/I、Oracle Fusion Message Dictionary、Salesforce Severity 对标；新增 `message_definitions` / `message_occurrences` 设计；统一 E/W/I/S 与 `message_code`；按「单一事实」修正投递幂等键、事件状态投影、收件箱快照边界
  - v2.3：P1-g 落地——`change_subscriptions.action_required`（v289）+ 收件箱派生任务（幂等/降级）+ SLA 越线/改派/自动完成回流 `change_events(object_type='task')`；详见 §15
  - v2.4：P2 技术债收口——订阅唯一约束 + 事件组合索引 + 订阅 object_type/词表校验 + `/events` 过滤排序 + `change_events.retention_until` 补进 schema；详见 §2.4

---

## 1. 现状一句话

事件底座（拦截器 → `change_events` → 订阅匹配 → in_app/webhook/飞书投递）已跑通并有测试覆盖；
但「消息中心」作为产品尚不存在：**接口全部 401、无收件箱落库、无前端入口、`state_changed` 不派发、retry 不可用**。

---

## 2. 审计结论（已逐条代码验证）

### 2.1 P0 阻断项

| # | 问题 | 证据 |
|---|---|---|
| P0-1 | 通知接口恒返回 401：全部读 `g.get('user_id')`，鉴权中间件只写 `g.current_user`，全仓库无 `g.user_id` 赋值，也无 `@login_required` | `meta/api/notification_api.py` vs `meta/services/auth_middleware.py` |
| P0-2 | 无收件箱：无 `notification_inbox` 表，无 unread/read/read-all 端点；in_app 离线直接判 `delivered`，消息永久丢失 | `meta/services/change_event_dispatcher.py` 头注释自述 |
| P0-3 | 前端零实现：无通知页/路由/导航铃铛/服务层；`notificationStore.ts` 仅本地数组 + sessionStorage 假未读 | `src/stores/notificationStore.ts`、`src/router/modules/system.js`、`src/components/TopNavHeader.vue` |
| P0-4 | `state_changed` 不派发：`work_order_service` / `fulfillment_order_service` / `engineering_change_service` 直插 `change_events`（`status='pending'`）后不调用 dispatcher；拦截器只映射 create/update/delete | 三个 service 的 `_append_change_event` |
| P0-5 | retry 不可用：不校验归属、不重置 `status`/`retry_count`、非幂等、忽略 `event_types`/`filter_condition`、漏 in_app 与飞书 IM | `notification_api.py` retry 端点 |
| P0-6 | API 路径与既有 spec 不一致：蓝图前缀 `/api/v1/notifications`，而 `spec-notification-task-alert.md` 要求 `/api/v2/inbox*` | `notification_api.py` 蓝图定义 |

### 2.2 P1 重要项

| # | 问题 |
|---|---|
| P1-1 | 事件读取无用户/租户隔离，`/events` 可看他人 `old_values`/`new_values` |
| P1-2 | `webhook_url` 无协议/内网校验（允许 `file://`、内网 IP），存在 SSRF；`redirect` 未禁用 |
| P1-3 | `webhook_secret` 明文回显 |
| P1-4 | 状态语义丢信息：无订阅=delivered、全 skipped 仍 delivered、部分成功=delivered；**无 per-subscription 投递记录** |
| P1-5 | `publish_event` 同步内联 dispatch，webhook 30s 超时串行阻塞业务写入 |
| P1-6 | WebSocket `cors_allowed_origins="*"`、token 可走 query、可越权订阅他人 user |
| P1-7 | `/stats` 无鉴权，暴露在线客户端与 user_id |
| P1-8 | 归档脚本 `archive_change_events.py` 未接 `task_scheduler`，`get_pending_events` 无调用方 → 表无限增长 |
| P1-9 | channel 词表三不一致：API 默认 `websocket`、DDL CHECK 只有 `in_app/email/webhook/sms`、飞书 IM 只能塞 `webhook` + `feishu://` |
| P1-10 | 订阅配置 UI 缺失；后端无 `GET /subscriptions/available` |
| P1-11 | 飞书通道前端零认知（无 `feishu://` 说明与校验） |
| P1-12 | 无前端实时客户端；后端 `async_mode='threading'` 下实际退化为长轮询 |
| P1-13 | `test_notification_api.py` 对 401/500 放行，掩盖 P0-1 |
| P1-14 | 无消息类型：`ValidationDetail` 无 severity/message_code，错误与警告只靠 `errors[]`/`warnings[]` 数组区分；`MessageRegistry` 只有 key→文案，无类型/消息号/组件 |
| P1-15 | 投递幂等键 `(event_id, recipient_key, channel)` 依赖 `event_id`；消息来源投递若 `event_id` 为空，SQLite 唯一索引不生效，会重复投递 |
| P1-16 | 双计数/双时间：`change_events.retry_count` 与 `notification_deliveries.attempts` 并存，`change_events.delivered_at` 与 `notification_deliveries.delivered_at` 并存，口径可能分叉 |
| P1-17 | 快照越权：`change_events.old_values/new_values` 与 `audit_logs.old_value/new_value` 重复；`notification_inbox` 复制 `event_id/object_*/title/body`，未声明投影边界 |

> P1-14 ~ P1-17 为 v2.2 新增，决策已落在 §4.3 权威矩阵、FR-14（消息 DTO）与 FR-15（写入边界）。

### 2.3 P2 优化项

| # | 问题 | 状态 |
|---|---|---|
| P2-1 | `change_subscriptions` 缺 `UNIQUE(user_id, object_type, channel)` | ✅ v2.4：唯一索引 + API 409 + v290 去重合并 |
| P2-2 | 缺索引 `(object_type, created_at)`、`(status, created_at)`；`/events` 无 event_type/object_id/时间过滤与排序 | ✅ v2.4：组合索引 + `/events` 过滤/排序 |
| P2-3 | 创建订阅不校验 `object_type` 是否存在 | ✅ v2.4：按元数据注册表校验，未知 400 |
| P2-4 | `normalize()` 未知值原样落库；DDL 注释仍是旧词表 | ✅ v2.4：订阅词表严格收敛（内部发布保留可扩展） |
| P2-5 | `generated_schema.sql` 的 `change_events` 无 `retention_until`，`publish_event` 恒写该列 → 全新建库插入失败（现网靠 v228 补列） | ✅ v2.4：schema YAML 补列并重新生成 |
| P2-6 | `task_inbox_api.py` / `task_inbox.py` 是另一套收件箱，未复用，存在双轨（**v2.1 由 FR-13 关闭**：不合并，改为桥接） | 已关闭 |
| P2-7 | i18n 无通知词条；错误提示未统一 | ✅ P1-f 已补中英词条 + 统一错误处理，复核关闭 |
| P2-8 | 文档虚标不存在的 `notification_service.py` | ✅ 已无虚标引用（实际为 `change_notification_service.py`） |

### 2.4 P2 技术债完成记录（2026-11-18）

- **P2-1**：`change_subscriptions` 增唯一索引 `uq_change_subscriptions_user_object_channel`；`POST/PUT /subscriptions` 命中重复返回 409；`v290` 先按 `(user_id, object_type, channel)` 去重（保留最新行，合并 `event_types`/`enabled`/`action_required`）再建索引。
- **P2-2**：`change_events` 增 `idx_change_events_type_created`、`idx_change_events_status_created`；`GET /events` 支持 `event_type`、`object_id`、`start_date`、`end_date`、`order=asc|desc`。
- **P2-3**：`object_type` 必须能在元数据注册表解析（`get_meta_object`），注册表不可用时降级放行。
- **P2-4**：新增 `normalize_strict`（未知 → None），仅用于用户写入边界；`normalize` 保持宽松以兼容内部发布方。
- **P2-5**：`change_event.yaml` 补 `retention_until` 与保留期索引，`generated_schema.sql` 由 `sync_schema --generate` 重新生成。
- 测试：`meta/tests/test_notification_p2_guards.py`（11 passed）；`test_notification_api` 14 / `test_migration_runner` 9 / `test_schema_single_source` 26 / `test_schema_generator` 8 / `test_migrations_contracts` 17 passed。

---

## 3. 头部产品对标（2026-11）

### 3.1 Palantir Foundry

来源：[Action notifications](https://www.palantir.com/docs/foundry/action-types/notifications/)、[Monitoring views · external systems](https://www.palantir.com/docs/foundry/monitoring-views/external-systems/)

| 机制 | 做法 | 对本案的启示 |
|---|---|---|
| 收件人解析 | 静态用户/组；来自 Action 参数；来自对象属性；来自 Function 计算 | 订阅的 `user_id` 固定太死；P2 支持「对象字段/角色」解析收件人 |
| 逐人投递 | 通知对每个 recipient **单独发送**，组会展开成用户 | 必须有 per-recipient 投递记录，不能只记事件级状态 |
| 用户偏好 | 用户可只用站内 toast / 只用邮件 / 两者；关掉 Action 通知后**仍能在 Notifications → See All 看到** | 偏好只控制「推送渠道」，不得切断收件箱沉淀（采纳） |
| 内容模型 | `Subject` + `Body` + `Link(按钮)`，支持 handlebars 引用参数；邮件可单独 HTML | 我们当前是硬编码文本；P1 引入最小模板 `title/body/link`，P2 再做模板引擎 |
| 权限校验 | 收件人必须对内容引用的对象有读权限；可选「全员有权限才执行」/「任一有权限即执行，仅通知有权限者」 | 收件箱查询必须按 recipient 过滤（P1-1）；P2 增加对象级鉴权 |
| 监控告警 | 按 **severity** 绑定外部集成（PagerDuty/Slack/webhook），订阅页统一管理 | 订阅表需要 `filter_condition` 承载 severity/等级（我们已有字段，未使用） |
| 外部通道脱敏 | Slack 中资源名受 exportable markings 控制，不满足则显示 RID | 外发通道（webhook/飞书）应默认脱敏，只带最小字段 |

### 3.2 Salesforce

来源：[Platform Events Guide](https://developer.salesforce.com/docs/atlas.en-us.platform_events.meta/platform_events/platform_events_intro_emp.htm)、[Pub/Sub API durability](https://developer.salesforce.com/docs/platform/pub-sub-api/guide/event-message-durability.html)、[Notification Builder](https://admin.salesforce.com/blog/2019/get-buildspiration-with-summer-19-notification-builder)、[NotificationTypeConfig](https://developer.salesforce.com/docs/atlas.en-us.250.0.api_meta.meta/api_meta/meta_notificationtypeconfig.htm)

| 机制 | 做法 | 对本案的启示 |
|---|---|---|
| 事件总线 | 发布方与订阅方解耦，多订阅者各自消费同一条事件 | 已有 `change_subscriptions` 匹配即同构；但需要**独立投递记录**承载各自结果 |
| ReplayId | 事件在总线保留窗口（72h）内可按 ReplayId 重放；ID 不保证连续 | `retention_until` + 归档任务要真正跑起来（P1-8）；重放=retry 重新入队 |
| EventUuid | **唯一标识用 EventUuid，不能用 ReplayId**（维护期可能重复） | 幂等键必须是业务稳定键；本 spec 用 `(source_type, source_id, recipient_key, channel)`（v2.2 修正：不能把可空 `event_id` 放进唯一键） |
| 顺序 | 单发布请求内有序；跨请求不保证，订阅端按 replay ID 排序 | 收件箱按 `event_id` 倒序展示即可，不承诺全局时序 |
| 通知类型配置 | `NotificationTypeConfig` 支持组织级/用户级按通知类型开关 | 偏好中心维度 = `object_type × event_type × channel`（P2） |
| 通知构建器 | 管理员定义触发条件、受众、文案；站内桌面+移动统一 | 订阅配置页应支持「事件类型多选 + 渠道 + 目标 + 测试发送」 |

### 3.3 Oracle（Fusion / OCI Notifications）

来源：[OCI Notifications overview](https://docs.cloud.jpsovereigncloud.jp/en-us/iaas/Content/Notification/Concepts/notificationoverview.htm)、[Fusion announcements](https://docs.public.oneportal.content.oci.oraclecloud.com/en-us/iaas/Content/fusion-applications/about-notifications.htm)

| 机制 | 做法 | 对本案的启示 |
|---|---|---|
| 主题/订阅 | Topic + Subscription（email / HTTPS），管理员默认订阅，成员需自行订阅 | `change_subscriptions` 即订阅；需提供「默认订阅」与可见的订阅列表 |
| 通道限速 | Email 10 条/分钟、HTTPS 60 条/分钟 | 派发器按通道限速 + 并发上限，防止 webhook 风暴（P1-5） |
| 公告 vs 业务事件 | 生命周期公告与业务事件分流 | 系统公告与对象变更事件在收件箱用 `category` 区分（P2） |

### 3.4 通用站内消息中心（SaaS 惯例）

来源：[SuprSend in-app notification center](https://www.suprsend.com/post/in-app-notification-center)、[Visa notification tray](https://design.visa.com/patterns/notification-tray/)、[Material notifications](https://m1.material.io/patterns/notifications.html)

- 顶栏铃铛 + **未读数徽标**，点击展开最近 N 条 + 「查看全部」；
- **已读/未读**状态跟账号走，多端一致；打开即已读，可「全部已读」/「忽略」；
- 分组与上下文预览（按对象聚合、显示对象名而非 ID）；
- 空态、加载态、失败重试；深链跳转到对象详情；
- 偏好中心：按类别 × 渠道开关，支持免打扰时段（P2）。

### 3.5 对标结论（采纳 / 不采纳）

| 决策 | 结论 | 理由 |
|---|---|---|
| 收件箱落库（每收件人一行） | **采纳，P1** | 离线不丢消息，已读跨端一致 |
| 每订阅投递记录 | **采纳，P1** | 可回答「谁没收到、为什么」 |
| 偏好只关推送不关收件箱 | **采纳，P1 规则，P2 UI** | 对齐 Palantir |
| 幂等键 `(source_type, source_id, recipient_key, channel)` | **采纳，P1（v2.2 修正）** | 对齐 Salesforce EventUuid 思路；必须覆盖 event 与 message 两种来源，不能依赖可空 `event_id` |
| 通道限速 + 并发上限 | **采纳，P1** | webhook 串行阻塞是当前实际风险 |
| 收件人来自对象字段/角色/函数 | **不采纳（P2 再议）** | 当前订阅模型以用户为单位，先保证正确性 |
| 完整模板引擎 + 多语言模板 | **不采纳（P2）** | 先用固定结构化 `title/body/link` |
| 严重级别路由（severity → 通道） | **部分采纳（P2）** | 复用 `filter_condition` 扩展，不新增表 |
| 事件总线 ReplayId 语义 | **不采纳** | 单库 SQLite，`change_events.id` 即天然序列 |
| 对象级读权限校验 | **P2** | 当前系统权限粒度不足以做逐字段校验 |
| 收件箱载体 | **不自建第二套（P1）**：`notification_inbox` 为唯一收件箱，`tasks` 只作可执行附件 | `task_inbox` 是只读派生、无已读态、11 态状态机；直接复用会污染待办积压与 SLA 指标 |
| 任务与消息的关系 | **双向桥接（P1）** | 正向按需派生 task，反向 task 事件回流事件总线；两侧各守职责，UI 与 API 统一 |

### 3.6 外部证据：通知与任务是否分两套载体（2026-11 复核）

针对「用 task 承载消息」的备选方案，复核 7 个头部产品的数据模型：

| 产品 | 通知载体 | 任务/审批载体 | 两套实体 | 通知引用任务 | 入口合并 |
|---|---|---|---|---|---|
| ServiceNow | 通知记录 + 收件人级通知箱 | `task` 基类；审批 `sysapproval_approver` | 是 | 是（绑定 Table + 记录变量） | 否 |
| Oracle Fusion | 通知记录（一条任务可对应多条） | BPM Worklist 任务 | 是 | 是（多数通知针对工作流任务） | 否 |
| GitHub | notification thread（reason/read/Saved） | Issue / PR | 是 | 是（`subject.url`） | 否 |
| Salesforce | Custom Notification（必须带 `targetId`） | Task/Activity；审批 `ProcessInstanceWorkitem` | 是 | 是 | 否 |
| Jira / JSM | 通知抽屉 + notification scheme | Issue；审批为 issue 上的 approver | 是 | 是 | 否 |
| Asana | Inbox（官方定义为「更新/信息」） | My Tasks（「你要做的工作」） | 是 | 是 | 否 |
| Zendesk | 通知列表（30 天保留） | Ticket | 是 | 是 | 否 |

四条共性，与本 spec 选择一致：

1. **已读态只存在通知上**：Oracle 的「消除通知」不改变任务状态；Atlassian 的清计数绑定抽屉而非逐条标记。任务状态机不因通知已读而推进。
2. **通知是引用而非副本**：GitHub `subject.url`、Salesforce `targetId`、Zendesk 点击跳工单，对应本 spec 的 `task_id` + 深链。
3. **保留期在通知侧**（GitHub 3 个月、Oracle / Zendesk 30 天），任务表没有按收件人清理的生命周期。
4. **两个入口并存，靠「去处理」连接**：Inbox 承载含非任务事件的信息流，Worklist 承载待办。

**未找到任何产品把通知存入任务表、靠 `type` 区分**；最接近的 Jira JSM 也只把审批做成 issue 的字段，通知仍是外部记录。另有一条反向证据支持本方案：Oracle 中一条任务会产生多条通知（FYI、催办、已批准），这在「通知即任务行」的模型里无法表达。

> 证据强度：GitHub / Salesforce / Oracle / Asana 为一手文档；ServiceNow 为官方文档仓库 Markdown（`ui_notification_inbox` 的已读字段未证实）；Jira 部分依赖 Atlassian 支持文档。

### 3.7 消息类型对标：SAP E/W/I · Fusion Message Dictionary · Salesforce Severity

| 维度 | SAP | Oracle Fusion | Salesforce | 本 spec |
|---|---|---|---|---|
| 类型域 | E/W/I/S/A | Error/Warning/Information（后端固定四类）；UX 五类（+Processing/Confirmation） | CONFIRM/ERROR/FATAL/INFO/WARNING | **E/W/I/S；A 暂不纳入** |
| 消息标识 | 消息类 + 消息号 | Message Dictionary 名称 + 可选号（`FND-xxxx`） | 无统一消息号；Apex 用 summary/detail，DML 用 statusCode | **`message_code=<CLASS>-<NNNN>`；保留 `error_code` 作机器分类** |
| 结构 | 文本 + 参数 | Text / User Detail / Admin Detail / Cause / Action + Token | summary/detail/componentId；DML statusCode/message/fields | **text/params/field_id/detail/cause/action** |
| 类型语义 | E 阻断、W 确认、I 告知、S 成功、A 中止 | 类型决定组件、日志级别、是否生成 Incident | Severity 只影响展示；DML 错误带字段 | **`type`=处置语义，`kind`=展示意图** |
| 持久化 | BAPI RETURN / message log | Incident + diagnostic log | 页面消息集合；DML 结果；EventLogFile 另算 | **`message_occurrences` 事务级日志** |
| 与事件关系 | 业务事件独立 | Business Events 独立 | Platform Events/CDC 不可变，消息不属于事件 | **事件不承载 E/W/I；消息通过 `event_id` 反向关联** |

采纳结论：

1. **E/W/I/S 进入统一 DTO**；`A` 暂不进入枚举，用 `type=E` + `disposition=abort` 表达。
2. **Processing / Confirmation 不作为 severity**：`kind=processing` 映射 `type=I`，`kind=confirmation` 映射 `type=S`。
3. **消息定义与消息实例分离**：定义放 YAML 目录，实例落 `message_occurrences`；历史展示读实例快照，不回查当前目录。
4. **Error 必须带字段定位**（`field_id`），对齐 Salesforce `Database.Error.fields`。
5. **通知必须有 target**（`target_id` / `target_page`），对齐 Salesforce CustomNotification。

---

## 4. 目标与非目标

### 4.1 目标

1. 任何业务对象的 `created/updated/deleted/state_changed` 都能进入消息中心，**不丢、可追溯、可重试**。
2. 用户有稳定的站内收件箱：未读数、已读、全部已读、按对象/类型筛选、深链。
3. 订阅可配置、可测试、可解释（为什么没收到）。
4. 外发通道（webhook / 飞书）安全可控，失败不影响业务写入。
5. 全链路鉴权与用户隔离。

### 4.2 非目标

- 不做完整 IM 网关（email/sms 本期仍跳过，仅保留端点语义）。
- 不做跨租户/多组织隔离（当前单租户）。
- 不做事件溯源（event sourcing）与回放重建业务状态。
- 不做移动端推送。
- **不把 `tasks` 当作消息载体**：纯告知消息只进 `notification_inbox`；`tasks` 仅承载「需人工动作」的消息附件（见 FR-13）。

### 4.3 单一事实原则（v2.2 硬约束）

同一事实只允许一个可写真源；其他出现位置要么是**投影**（可重算），要么是**快照**（as-of，只读）。

| 事实 | 唯一真源 | 投影 / 快照（只读） | 禁止 |
|---|---|---|---|
| 字段级变更历史 | `audit_logs`（`field_name/old_value/new_value`） | `change_events.old_values/new_values` = 事件渲染快照 | 用 `change_events` 重建字段历史 |
| 业务变更事件 | `change_events` | WS 广播、前端缓存 | 把 E/W/I 写进 `change_events` |
| 事件投递状态 | `notification_deliveries.status/attempts/next_retry_at/last_error` | `change_events.status/status_reason/delivered_at/retry_count` = 聚合投影 | worker 手工改写事件状态而不重算 |
| 事件投递完成时间 | `MAX(delivery.delivered_at)` | `change_events.delivered_at` | 两处分别写入不同时间 |
| 重试次数 | `notification_deliveries.attempts` | `change_events.retry_count`（v2.2 起标记 deprecated） | 事件级与投递级双计数 |
| 实际投递地址 | `notification_deliveries.target` | — | 用当前订阅反推历史地址 |
| 收件箱已读 | `notification_inbox.read_at` | — | 用 task 状态代替已读 |
| 消息定义 | `message_catalog.yaml` | `MessageRegistry` 仅作加载器/兼容回退 | 代码里再维护一份文案 |
| 消息历史 | `message_occurrences`（类型/文案快照） | — | 用当前目录回放历史消息 |
| 消息确认/解决 | `message_occurrences.acknowledged_at/resolved_at` | — | 用 `inbox.read_at` 代替业务确认 |
| 运维告警 | `system_alert_log` | — | 把业务消息写进告警表 |
| 机器错误码 / HTTP | `meta/core/error_codes.py` | 前端 `errorCodes.ts`（自动生成） | 前后端各维护一套 |
| 请求关联 | API 边界生成的 `transaction_id` | — | 服务内部重新生成 |

三条落地规则：

1. **投影字段只能由聚合函数写入**：事件状态、`status_reason`、`delivered_at` 必须从投递集合重算，禁止 worker 直接 set。
2. **快照字段是 as-of**：`change_events.old_values/new_values`、`message_occurrences.text/type`、`notification_inbox.title/body` 记录当时的渲染结果，不随定义变更而改写。
3. **幂等键必须覆盖所有来源**：不能把可空列（如 `event_id`）放进唯一键；统一用 `source_type + source_id`。

---

## 5. 领域模型

```
业务写入 ──► ChangeEvent(published) ──► 订阅匹配 ──► Delivery × N
                                                        ├─ in_app   → Inbox（每收件人一行）
                                                        │              └─ 需动作 → Task（type=approval/review）
                                                        ├─ webhook  → HTTP 外发
                                                        └─ im       → 飞书应用 IM / 群机器人

校验/规则/导入 ──► MessageOccurrence ──► 通知规则匹配 ──► Delivery × N
                                                        └─ in_app → Inbox（带 message_code/type/target）

Task 生命周期 ──► publish_event(object_type='task') ──► 同上流水线（反向桥接）
```

六个实体 + 一个复用对象：

| 实体 | 语义 | 生命周期 |
|---|---|---|
| `change_events` | 事实：某对象发生了某事件 | 保留 `retention_until`（默认 180 天），到期归档 |
| `change_subscriptions` | 规则：谁想收哪类事件、走哪个通道 | 用户维护，启用/停用 |
| `message_catalog.yaml` | 定义：消息号、E/W/I/S 类型、文案、组件、Token | 随代码版本化，评审后发布 |
| `message_occurrences` | 事实：某事务产生的一条 E/W/I/S 消息（as-of 快照） | 默认 180 天；W 可确认，E 可解决，I 可过期 |
| `notification_deliveries` | 事实：某来源（事件或消息）对某收件人×通道的投递（一行；`attempts` 累计尝试） | 状态随尝试推进；记录错误与下次重试时间 |
| `notification_inbox` | 视图：收件人看到的一条消息（delivery 投影，title/body 为 as-of 快照）；可携带 `task_id` | 未读 → 已读 / 忽略；随事件保留期清理 |
| `tasks`（**复用，不改造**） | 动作：消息要求人工处理时派生的可执行任务 | 由任务引擎 11 态状态机管理；不承载纯告知消息 |

### 5.1 消息类型与生命周期（v2.2）

| 类型 | 语义 | 是否阻断 | 持久化 | 确认/解决 |
|---|---|---|---|---|
| `E` | Error | 阻断当前事务 | 必须 | 修复后 `resolved_at` |
| `W` | Warning | 不阻断，但需确认 | 必须 | `acknowledged_at` |
| `I` | Information | 不阻断 | 默认不落库；批量/导入可落 | `expires_at` |
| `S` | Success | 不阻断 | 状态变更类操作落库 | — |

- `A`（Abort）暂不纳入类型枚举：用 `type=E` + `disposition=abort` 表达。
- `kind` 只表达展示意图：`feedback / processing / confirmation / info`；`processing` 映射 `type=I`，`confirmation` 映射 `type=S`。
- `disposition` 是处置动作：`block / warn_ack / info / success / abort`；由目录默认值给出，调用方可覆盖但必须记录。
- `transaction_id` 在 API/任务边界生成一次（`req:<uuid>` / `job:<id>`），全链路透传，服务不得重新生成。

**统一服务与统一 UI（本方案的核心约束）**：

- 事件唯一写入口：`ChangeNotificationService.publish_event`；消息唯一写入口：`MessageRecorder.record()`；禁止各服务直插 `message_occurrences`。
- 唯一收件箱读口：`/api/v2/notifications/*`。
- 唯一消息 UI：顶栏铃铛 + `/notifications` + `/settings/notifications`；`task_id` 非空时条目上出现「去处理」，跳 `TaskDetailDrawer`。
- `TaskCenter` 保持现状（列表 + 详情抽屉），**不新增「通知」分区、不加已读列**；`meta/core/task_inbox.py` 的只读派生纪律不变。
- 事件与任务不共享表：`notification_inbox.task_id` 是单向弱引用（无 FK），语义等同 `tasks.doc_ref`。

事件状态（`change_events.status`）**由投递结果聚合推导**：

| 投递集合 | 事件状态 | `status_reason` |
|---|---|---|
| 无匹配订阅 | `delivered` | `no_subscriber` |
| 有 pending/sending | `pending` | — |
| 至少 1 delivered，其余 failed/skipped | `delivered` | `partial` |
| 全部 failed | `failed` | `all_failed` |
| 全部 skipped | `delivered` | `all_skipped` |

> 不新增 status 枚举，只新增 `status_reason` 列，避免破坏既有 CHECK 与前端。
>
> `processing` 不作为持久化状态：若需多 worker 抢占，新增 `dispatch_claimed_at` + `dispatch_claim_token` 租约；UI 的「处理中」由 `pending + 未过期 claim` 派生，避免事件状态出现第二个写源。

---

## 6. 功能需求

### FR-1 统一发布入口（P0 修复）

- 所有写入 `change_events` 的服务必须调用 `ChangeNotificationService.publish_event`，禁止直插。
- 拦截器（create/update/delete）与旁路服务（`work_order` / `fulfillment_order` / `engineering_change` 的 `state_changed`）共用同一发布函数。
- `publish_event` 只负责「落库 + 入队」，**不在请求线程内做网络投递**。
- 幂等：同一业务事务内 `(object_type, object_id, event_type, payload_hash)` 重复发布只保留一条（P2）。

### FR-2 订阅匹配

- 匹配键：`object_type` + `event_types`（空=全部）+ `filter_condition` + `enabled`。
- `filter_condition` 支持 `{"field": "priority", "op": "in", "value": ["P0","P1"]}`，`op ∈ eq/ne/in/contains`（P1 只做 eq/in）。
- 订阅创建时校验 `object_type` 在对象注册表中存在（P2）。
- `action_required`（新增列，默认 0）：声明该订阅命中的消息需要人工动作，仅 `channel='in_app'` 生效；命中时按 FR-13 派生任务。
- 唯一约束：`UNIQUE(user_id, object_type, channel)`（同一对象同一通道只能一条订阅，`event_types` 合并）。

### FR-3 站内收件箱（P1 核心）

- 每个 `in_app` 投递为**每个收件人**写一行 `notification_inbox`。
- 离线/在线一律落库；WebSocket 只做「实时提醒」，不作为投递成败依据。
- 已读：`read_at`；忽略：`dismissed_at`（仍在「全部」可见）。
- 未读数：`COUNT(*) WHERE user_id=? AND read_at IS NULL AND dismissed_at IS NULL`。
- 保留期：`notification_inbox.retention_until` 与事件一致，归档任务同时清理。
- `task_id`：仅「需动作」消息回填（见 FR-13），其余为 NULL；收件箱不因此引入任务状态语义。

### FR-4 投递记录与状态（P1）

- 每次投递前写/更新 `notification_deliveries`（`pending → sending → delivered/failed/skipped`）。
- 手写失败原因：`last_error`（截断 500 字符，敏感信息脱敏）。
- 事件状态由投递聚合推导（见 §5）。

### FR-5 重试（P1）

- 自动重试：仅 `failed` 且 `attempts < 5`，退避 `1m / 5m / 15m / 1h / 6h`。
- 手动重试：`POST /api/v2/notifications/events/<id>/retry`
  - 校验事件归属（当前用户是该事件订阅的收件人，或具备 `notification:retry:all`）；
  - 重置该事件下 `failed/skipped` 的投递为 `pending`，`next_retry_at=now`；
  - in_app 缺失收件箱行时补写；
  - 幂等：重复点击只产生一次新尝试（`UNIQUE(source_type, source_id, recipient_key, channel)`）。
- `delivered/partial` 也可重试失败的那部分，不影响已成功投递。

### FR-6 异步派发与限速（P1）

- 新增 `ChangeEventWorker`：进程内单线程循环，从 `change_events WHERE status='pending'` 取事件（`ORDER BY id`），逐条 `dispatch`。
- 发布只写库；worker 每 2s 轮询，空闲退避到 10s。
- 通道限速：`webhook/im` 串行 + 每秒最多 5 条；in_app 无限制。
- 测试环境通过 `META_CHANGE_EVENT_WORKER=off` 关闭，测试直接调用 `dispatch`。
- 归档：`archive_change_events` 接入 `task_scheduler`，每日 03:00 执行，归档 `retention_until < now` 的事件与收件箱。

### FR-7 通道词表收敛（P1）

Canonical `channel ∈ {in_app, webhook, im, email, sms}`：

| channel | target 语义 | 实现 |
|---|---|---|
| `in_app` | 无 | 写收件箱 + WS 提醒 |
| `webhook` | `http(s)://` | `WebhookService.deliver`（HMAC 签名） |
| `im` | `feishu://chat/<id>`、`feishu://default`、`feishu://bot/<hook>` | 飞书应用 IM 或群机器人 |
| `email` / `sms` | 本期 `skipped` | 保留语义 |

- 迁移：`channel='webhook' AND webhook_url LIKE 'feishu://%'` 的记录改写为 `channel='im'`。
- SQLite 无法修改 CHECK，需重建 `change_subscriptions` 表（迁移脚本 `v287__message_center.py`）。
- 兼容：v1 老数据 `websocket` 更新为 `in_app`。

### FR-8 安全与隔离（P1）

| 项 | 规则 |
|---|---|
| 鉴权 | 全部 API 统一取 `g.current_user['user_id']`；无用户 → 401 |
| 事件读取 | 默认只返回「当前用户有收件箱行」的事件；`notification:read:all` 可看全部 |
| 订阅归属 | CRUD 强制 `user_id = current_user`；管理员代操作需显式 `user_id` + 权限 |
| Webhook SSRF | 仅 `http/https`；禁止 userinfo；禁止 `localhost`/私网/链路本地/保留地址（DNS 解析后校验）；最多 2 次重定向且每跳校验；超时 10s |
| 密钥 | `webhook_secret` 只返回 `has_secret`；日志与 `last_error` 脱敏 |
| WebSocket | 仅 cookie 鉴权；移除 `?token=`；`cors_allowed_origins` 绑定前端域名；只能订阅 `user_id=自己` |
| `/stats` | 需要 `notification:stats` 权限 |

### FR-9 API 契约（P1）

统一前缀 `/api/v2/notifications`（v1 蓝图下线，不做兼容层）。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/inbox` | 分页 + `unread_only` + `object_type` + `event_type` + `q`；返回 `items/total/unread_count` |
| GET | `/inbox/unread-count` | 仅返回 `{count}`（顶栏轮询用） |
| POST | `/inbox/<id>/read` | 单条已读 |
| POST | `/inbox/read-all` | 全部已读（可带过滤条件） |
| POST | `/inbox/<id>/dismiss` | 忽略 |
| GET | `/subscriptions` | 当前用户订阅列表 |
| POST | `/subscriptions` | 创建（校验 channel/target/event_types） |
| PATCH | `/subscriptions/<id>` | 更新（含 enabled） |
| DELETE | `/subscriptions/<id>` | 删除 |
| POST | `/subscriptions/<id>/test` | 发送测试消息到该通道 |
| GET | `/subscriptions/available` | ~~可订阅的 `object_type` 列表 + 事件类型词表 + 通道能力~~ **已由 `GET /api/v1/meta/objects` 替代**（见 §14.1，不补该聚合路由） |
| GET | `/events` | 事件列表（仅自己的，支持 `status/object_type/event_type/object_id/start_date/end_date/order`） |
| GET | `/events/<id>` | 详情 + 该事件的投递记录（自己的部分） |
| POST | `/events/<id>/retry` | 重试失败投递 |
| GET | `/stats` | 需要权限 |
| WS | `/notifications` | 新消息提醒（仅推 `{inbox_id, unread_count}`，详情走 REST） |

### FR-10 前端（P1）

| 组件 | 要求 |
|---|---|
| 顶栏铃铛 | 徽标未读数（登录后拉 `/inbox/unread-count`，WS 推送实时更新，30s 轮询兜底） |
| 消息中心页 `/notifications` | 左列表 + 右详情；Tabs：未读/全部；筛选 `object_type`/`event_type`；打开即已读；「全部已读」；深链跳对象详情；空态/骨架屏 |
| 订阅设置 `/settings/notifications` | 对象类型多选 + 事件类型多选 + 通道（站内/飞书）+ 目标（`feishu://default` 或 chat_id）+ 测试发送 + 启用开关 |
| 飞书指引 | 说明 `feishu://default` 使用环境变量默认群；`has_chat_id=false` 时提示先配置 |
| 错误处理 | 统一走 httpClient + NotificationContainer，不裸 `alert` |
| i18n | 新增 `notification.*` 词条（中/英） |

### FR-11 偏好中心（P2）

- 维度：`user_id × object_type × event_type × channel`，`*` 为通配。
- 只影响「是否推送/外发」，不影响收件箱写入。
- UI 为矩阵开关 + 免打扰时段（P2 后期）。

### FR-12 数据保留（P1）

- `change_events.retention_until`：默认 180 天。
- `message_occurrences.expires_at`：默认 180 天；目录声明 `expires_in_days` 时以它为准（`I` 常见 30 天）。
- `notification_inbox.retention_until`：event 来源同事件；message 来源同 occurrence。
- 归档任务每日执行，归档后 `/inbox` 不再返回，但 `change_events` 归档表保留可查（只读）。

### FR-13 Task 桥接（P1，不做第二套收件箱）

**载体选型结论**：`tasks` 不承载纯告知消息。

- `meta/core/task_inbox.py` 是**只读派生**（不落列），分区固定 `alert/approval/todo/agent_handoff/claimable`，**无 notification 分区**；纯告知消息要么停在活跃态污染待办积压与 SLA 指标，要么置终态后从收件箱消失。
- `tasks.status` 受 11 态状态机约束（`requires_state_machine: true`），加 `read_at` 等可变列需绕开状态机并破坏只读派生纪律。
- 投递语义（`(source_type, source_id, recipient_key, channel)` 幂等、失败原因、下次重试）在 `tasks` 中无对应字段，`retry_policy` 是执行器语义而非通道投递语义。

**正向（消息 → 任务）**：订阅或模板声明 `action_required=true` 时，`notification_inbox` 落库后调用 `notification_task_bridge.create_task_for_inbox`：

| 项 | 取值 |
|---|---|
| `type` | `approval`（审批）/ `review`（复核） |
| `status` | `ready` |
| `executor_type` / `assign_policy` | `human` / `direct` |
| `executor_assignee` | `inbox.user_id` |
| `doc_ref` | `f"{object_type}:{object_id}"` |
| `app_id` | 事件 `payload.app_id`；缺失则为空（平台级） |
| `meta` | `{inbox_id, event_id, object_type, object_id}`，供反向追溯 |
| 回填 | `notification_inbox.task_id = tasks.id` |

- **幂等**：一条收件箱消息最多派生一个任务（`task_id` 只回填一次）；worker 重试、手动 retry 均不重复建任务。
- **降级**：任务创建失败不阻塞消息落库（`task_id` 留空，「去处理」按钮不渲染），错误进日志。

**反向（任务 → 消息）**：任务的逾期、SLA 越线、移交、完成统一经 `publish_event(object_type='task', object_id=task.id)` 进入同一流水线；禁止在任务侧另造通知表，禁止直插 `change_events`。

- **可多次**：同一任务的各个生命周期事件各产生一条消息（FYI / 催办 / 已批准），收件箱按**事件**而不是按任务聚合；`task_id` 因此不是唯一键（对齐 Oracle「一条任务对应多条通知」）。
- **终态收敛（P2）**：任务进入 `done` / `cancelled` 等终态时，可按 `task_id` 反查并选择性 dismiss 仍在未读的关联消息，避免过期待办提示堆积（对齐 ServiceNow 审批后通知消失）。

**UI 统一**：唯一消息入口为顶栏铃铛 + `/notifications`；条目 `task_id` 非空时显示「去处理」，跳 `TaskDetailDrawer`。`TaskCenter` 不新增「通知」分区、不加已读列，`BUCKETS` 保持五分区。

**P2 延伸**：手动「从消息创建任务」（`POST /inbox/<id>/task`）；受让人按对象字段/角色自动解析。

### FR-14 消息类型与统一 DTO（P1，v2.2）

统一 `Message` 契约（后端 dataclass / 前端 TS 类型同名）：

```
message_code: str          # <CLASS>-<NNNN>，如 VAL-0001
message_type: E|W|I|S
message_kind: feedback|processing|confirmation|info
text: str                  # 已渲染，含实际值
params: dict               # 渲染参数，入库前脱敏
field_id: str|null         # 字段级定位
detail / cause / action: str|null
source: validation|rule|import|integration|system|action
error_code: str            # 引用 error_codes.py 的机器分类
transaction_id: str
```

落地要求：

- `ValidationDetail`、`ValidationFinding`、`ActionResult.errors`、`ImportResult.errors` 全部输出该契约；禁止继续塞任意 dict。
- 响应信封规范：`messages[]` 为唯一可编辑数组；`errors[]` 仅作**派生的 E 类型视图**保留兼容，不得单独维护。
- `message_code` 由 `message_catalog.yaml` 定义，`error_code` 必须存在于 `meta/core/error_codes.py`；CI 增加引用完整性校验。
- `tech_debt` → `I`；`blocking` → `E` + `disposition=block`；`warning` → `W` + `warn_ack`。
- 前端 `validationErrors.js` 优先读 `messages`，缺失时回退 `errors`；按 E/W/I 分组，字段高亮逻辑不变。

验收：

- 同一问题只产生一条 `messages` 记录；`errors` 是它的过滤视图，不出现两套文案。
- 现有错误响应字段（`success/message/code/errors/error_code`）保持兼容。

### FR-15 单一事实与写入边界（P1，v2.2）

**投递来源**

- `notification_deliveries` 增加 `source_type('event'|'message')` + `source_id`（非空），`event_id` / `message_occurrence_id` 仅作上下文与联表。
- 唯一键改为 `(source_type, source_id, recipient_key, channel)`；另加 `(event_id, recipient_key, channel) WHERE event_id IS NOT NULL` 的部分唯一索引，防止同一事件的通知与消息双投。
- 同一条投递只能有一个来源；消息来源于事件时，`message_occurrences.event_id` 只作关联，不改变 `source_type`。

**事件状态投影**

- `change_events.status/status_reason/delivered_at` 只能由投递聚合写入；`retry_count` 标记 deprecated，展示改用 `MAX(delivery.attempts)`。
- 不持久化 `processing`；多 worker 用 `dispatch_claimed_at` + `dispatch_claim_token` 租约。

**消息写入**

- `MessageRecorder.record()` 统一写入 `message_occurrences`，禁止各服务直插。
- `E`：业务事务回滚前用独立连接写入，保证失败可追溯；写入失败 fail-open，不影响业务。
- `W/S`：业务成功后写入；`I`：默认只在响应中返回，批量/导入可显式落库。
- `transaction_id` 由边界生成并透传；`message_occurrences` 不负责生成。
- `dedupe_key = sha1(source|message_code|object_type:object_id|field_id|transaction_id)`：同一事务内同一字段的同一消息只留一条；跨事务不去重（不同用户/不同次提交应各自留痕）。

**收件箱边界**

- `notification_inbox` 是 delivery 的投影：`title/body/link/target/object_*` 为投递时快照；`read_at` 是唯一的已读真源。
- W 的业务确认写 `message_occurrences.acknowledged_at`，不得用 `inbox.read_at` 代替。
- 目录文案变更不回写历史 `message_occurrences.text` 与 `notification_inbox.title/body`。

**审计与事件边界**

- 字段级历史唯一真源是 `audit_logs`；`change_events.old_values/new_values` 仅作事件渲染快照。
- `change_events` 不新增 severity / message_type；消息通过 `message_occurrences.event_id` 反向关联。
- `system_alert_log` 保持运维告警独立，不承载业务 E/W/I。

验收：

- 并发派发同一来源只产生一行 delivery（唯一键生效，含 `event_id` 为空的 message 来源）。
- 任取一个事件，`change_events.status` 与投递聚合结果一致；`retry_count` 不再递增。
- E 导致业务回滚后，`message_occurrences` 仍有记录且可按 `transaction_id` 查到。
- 修改目录文案后，历史收件箱正文不变。

---

## 7. 非功能需求

| 项 | 目标 |
|---|---|
| 发布开销 | 请求线程内只做 1 次 INSERT + 1 次 SELECT（订阅）；P95 增量 < 15ms |
| 投递隔离 | 外发失败不影响业务事务（fail-open），错误进 `last_error` |
| 可观测 | 日志带 `event_id`/`subscription_id`/`channel`；`/stats` 提供 pending/failed 计数 |
| 数据量 | 收件箱按用户分页；索引 `(user_id, read_at, created_at)` |
| 兼容 | 现有 `change_events` 数据可继续读；新增列全部 NULL 兼容 |

---

## 8. 数据模型（P1 迁移 `v287__message_center.py`）

```sql
-- 1) 事件补充列（幂等判断 + 状态原因）
ALTER TABLE change_events ADD COLUMN status_reason VARCHAR(30);
ALTER TABLE change_events ADD COLUMN idempotency_key VARCHAR(200);
ALTER TABLE change_events ADD COLUMN dispatch_claimed_at TIMESTAMP;
ALTER TABLE change_events ADD COLUMN dispatch_claim_token VARCHAR(64);
CREATE UNIQUE INDEX IF NOT EXISTS uq_change_events_idem
    ON change_events(idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_change_events_type_time ON change_events(object_type, created_at);
CREATE INDEX IF NOT EXISTS idx_change_events_status_time ON change_events(status, created_at);
CREATE INDEX IF NOT EXISTS idx_change_events_claim
    ON change_events(status, dispatch_claimed_at, created_at);
-- retry_count / delivered_at 保留列但标记 deprecated：
-- 展示统一取 MAX(notification_deliveries.attempts) / MAX(notification_deliveries.delivered_at)

-- 2) 订阅：重建以放宽 channel CHECK
--    (SQLite 需 CREATE new → INSERT SELECT → DROP → RENAME)
--    channel ∈ in_app | webhook | im | email | sms
--    新增 action_required INTEGER NOT NULL DEFAULT 0（FR-13 正向桥接开关）
CREATE UNIQUE INDEX IF NOT EXISTS uq_change_subscriptions_user_object_channel
    ON change_subscriptions(user_id, object_type, channel);

-- 3) 投递记录（v2.2：来源二选一 + 覆盖全部来源的幂等键）
CREATE TABLE IF NOT EXISTS notification_deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_type VARCHAR(10) NOT NULL
        CHECK (source_type IN ('event','message')),
    source_id INTEGER NOT NULL,
    event_id INTEGER,
    message_occurrence_id INTEGER,
    subscription_id INTEGER,
    recipient_key VARCHAR(120) NOT NULL,
    rule_id VARCHAR(120),
    user_id INTEGER,
    connection_id INTEGER,
    channel VARCHAR(20) NOT NULL
        CHECK (channel IN ('in_app','webhook','im','email','sms')),
    target VARCHAR(500),
    target_type VARCHAR(200),
    direction VARCHAR(200),
    status VARCHAR(20) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','sending','delivered','failed','skipped')),
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    next_retry_at TIMESTAMP,
    delivered_at TIMESTAMP,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (
        (source_type='event' AND event_id=source_id AND message_occurrence_id IS NULL)
        OR
        (source_type='message' AND message_occurrence_id=source_id)
    )
);
-- 同一来源 × 收件人 × 通道只允许一行，覆盖 event 与 message 两种来源
CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_source_recipient_channel
    ON notification_deliveries(source_type, source_id, recipient_key, channel);
-- 同一事件的「事件通知」与「消息通知」不得双投到同一收件人×通道
CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_event_recipient_channel
    ON notification_deliveries(event_id, recipient_key, channel)
    WHERE event_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_delivery_status_retry
    ON notification_deliveries(status, next_retry_at);
CREATE INDEX IF NOT EXISTS idx_delivery_event ON notification_deliveries(event_id);
CREATE INDEX IF NOT EXISTS idx_delivery_occurrence ON notification_deliveries(message_occurrence_id);

-- 4) 站内收件箱（唯一收件箱；delivery 投影，title/body 为 as-of 快照）
CREATE TABLE IF NOT EXISTS notification_inbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    delivery_id INTEGER NOT NULL,
    message_occurrence_id INTEGER,
    event_id INTEGER,
    object_type VARCHAR(100),
    object_id INTEGER,
    event_type VARCHAR(50),
    message_code VARCHAR(40),
    message_type VARCHAR(1)
        CHECK (message_type IS NULL OR message_type IN ('E','W','I','S')),
    message_kind VARCHAR(20),
    title VARCHAR(250) NOT NULL,
    body VARCHAR(2000),
    link VARCHAR(500),
    target_id VARCHAR(64),
    target_page VARCHAR(500),
    task_id VARCHAR(64),
    read_at TIMESTAMP,
    dismissed_at TIMESTAMP,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    retention_until TIMESTAMP,
    UNIQUE(user_id, delivery_id)
);
CREATE INDEX IF NOT EXISTS idx_inbox_user_unread
    ON notification_inbox(user_id, read_at, created_at);
CREATE INDEX IF NOT EXISTS idx_inbox_user_type
    ON notification_inbox(user_id, message_type, read_at);
CREATE INDEX IF NOT EXISTS idx_inbox_task
    ON notification_inbox(task_id) WHERE task_id IS NOT NULL;

-- 5) 消息实例日志（v2.2：E/W/I/S 的事务级事实；as-of 快照）
CREATE TABLE IF NOT EXISTS message_occurrences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id VARCHAR(100) NOT NULL,
    message_code VARCHAR(40) NOT NULL,
    message_type VARCHAR(1) NOT NULL
        CHECK (message_type IN ('E','W','I','S')),
    message_kind VARCHAR(20) NOT NULL DEFAULT 'feedback'
        CHECK (message_kind IN ('feedback','processing','confirmation','info')),
    disposition VARCHAR(20) NOT NULL DEFAULT 'info'
        CHECK (disposition IN ('block','warn_ack','info','success','abort')),
    error_code VARCHAR(40),
    text VARCHAR(2000) NOT NULL,
    params_json TEXT,
    object_type VARCHAR(100),
    object_id INTEGER,
    field_id VARCHAR(100),
    user_id INTEGER,
    source VARCHAR(20) NOT NULL
        CHECK (source IN ('validation','rule','import','integration','system','action')),
    event_id INTEGER,
    audit_log_id INTEGER,
    acknowledged_at TIMESTAMP,
    resolved_at TIMESTAMP,
    expires_at TIMESTAMP,
    dedupe_key VARCHAR(200),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_message_tx ON message_occurrences(transaction_id, id);
CREATE INDEX IF NOT EXISTS idx_message_object
    ON message_occurrences(object_type, object_id, created_at);
CREATE INDEX IF NOT EXISTS idx_message_type_time
    ON message_occurrences(message_type, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS uq_message_dedupe
    ON message_occurrences(dedupe_key) WHERE dedupe_key IS NOT NULL;

-- 6) 偏好中心（P2 启用）
CREATE TABLE IF NOT EXISTS notification_preferences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    object_type VARCHAR(100) NOT NULL DEFAULT '*',
    event_type VARCHAR(50) NOT NULL DEFAULT '*',
    channel VARCHAR(20) NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    updated_at TIMESTAMP,
    UNIQUE(user_id, object_type, event_type, channel)
);
```

同步更新 `meta/core/generated_schema.sql`（含 `retention_until`、`status_reason`、三张新表），
否则全新建库仍会缺列（P2-5）。

### 8.1 `message_catalog.yaml`（消息定义唯一真源）

```yaml
version: 1
classes:
  VAL: 校验
  RUL: 规则
  IMP: 导入
  INT: 集成
  SYS: 系统
  ACT: 动作

messages:
  - code: VAL-0001
    type: E
    kind: feedback
    disposition: block
    error_code: VALIDATION_REQUIRED_FIELD
    source: validation
    persist: always
    text:
      zh-CN: "{field_name} 为必填项"
      en-US: "{field_name} is required"
    tokens: [field_name]
    components:
      action: "请补全后重试"

  - code: RUL-0102
    type: W
    kind: feedback
    disposition: warn_ack
    error_code: RULE_PRICE_BELOW_COST
    source: rule
    persist: always
    text:
      zh-CN: "{object_name} 售价低于成本价，是否继续？"
    tokens: [object_name]
    components:
      cause: "成本价来自当前生效版本"
      action: "确认低价原因，或调整售价后重试"

  - code: IMP-0201
    type: I
    kind: info
    disposition: info
    error_code: IMPORT_SKIPPED_ROWS
    source: import
    persist: batch        # always | batch | never
    expires_in_days: 30
    text:
      zh-CN: "已跳过 {count} 行空白数据"
    tokens: [count]
```

约束（CI 校验：`python meta/core/message_catalog.py --check`）：

| 规则 | 说明 |
|---|---|
| `code` 唯一且不可物理删除 | 格式 `<CLASS>-<NNNN>`；被 `message_occurrences` 引用后只能 `deprecated: true` |
| `type ∈ E/W/I/S` | `kind ∈ feedback/processing/confirmation/info`，组合必须落在 §5.1 映射内 |
| `disposition ∈ block/warn_ack/info/success/abort` | `block` 只能配 `type=E`；`warn_ack` 只能配 `W` |
| `error_code` 引用完整 | 非空时必须存在于 `meta/core/error_codes.py`；目录 ↔ 错误码表双向检查 |
| `tokens` 与文案占位一致 | 文案里出现的 `{x}` 必须在 `tokens` 声明；渲染缺参报错，不留空 |
| `persist` | `always`（E/W/S）、`batch`（导入/批量 I）、`never`（逐条 I） |
| 文案变更不回写历史 | `message_occurrences` / `notification_inbox` 存渲染后的 as-of 快照 |

加载方式：`meta/core/message_catalog.py` 启动时加载并冻结为只读 dict；`MessageRegistry` 退化为兼容层
（旧 key → `message_code` 映射），不再独立维护文案。

---

## 9. 派发流水线与状态机

```
API / 任务边界（生成一次 transaction_id）
  ├─ 校验/规则/导入/动作 ──► MessageRecorder.record(messages, transaction_id)
  │     └─ INSERT message_occurrences（E 用独立连接，业务回滚后仍保留）
  └─ 业务写入 ──► ChangeNotificationService.publish_event（唯一事件写入口）
        └─ INSERT change_events(status='pending', retention_until=+180d) + WS 广播

ChangeEventWorker（每 2s，单循环，两种来源）
  ├─ A. 事件来源
  │    ├─ claim: UPDATE change_events
  │    │          SET dispatch_claimed_at=now, dispatch_claim_token=:token
  │    │          WHERE status='pending'
  │    │            AND (dispatch_claimed_at IS NULL OR dispatch_claimed_at < now-60s)
  │    ├─ dispatch(source_type='event', source_id=event_id)
  │    │    ├─ match subscriptions（object_type + event_types + filter_condition + enabled）
  │    │    ├─ for each sub: upsert delivery ON CONFLICT(source_type,source_id,recipient_key,channel)
  │    │    ├─ deliver → delivered / failed / skipped（attempts+1）
  │    │    ├─ in_app: INSERT inbox(UNIQUE user_id,delivery_id) + WS 提醒
  │    │    │           └─ action_required → create_task_for_inbox → 回填 task_id
  │    │    └─ recompute_event_status(event_id)   ← 事件状态唯一写口
  │    └─ release claim（成败都清 token）
  └─ B. 消息来源（message_occurrences → delivery，不经 change_events）
       ├─ 条件：E 且有 recipient / W（warn_ack）/ 显式声明 action 的 S
       ├─ dispatch(source_type='message', source_id=occurrence_id)
       │    ├─ 收件人：occurrence.user_id；缺失则跳过并记录 status_reason
       │    ├─ 规则：按 object_type 匹配订阅，落 rule_id / subscription_id
       │    └─ 其余投递段与 A 相同；**不重算事件状态**
       └─ I/S 默认不派发（响应返回，或仅按 persist 落 occurrence）

Retry worker（每 30s）
  └─ SELECT deliveries WHERE status='failed' AND attempts<5 AND next_retry_at<=now
       └─ 重新 deliver；只更新 delivery，不回写 change_events.retry_count
```

`recompute_event_status(event_id)` 是 `change_events.status/status_reason/delivered_at` 的**唯一写入函数**：

| 投递集合 | status | status_reason |
|---|---|---|
| 无投递行 | `delivered` | `no_subscriber` |
| 含 pending/sending | `pending` | — |
| 至少 1 delivered | `delivered` | 其余有失败则 `partial`，否则 — |
| 全部 failed | `failed` | `all_failed` |
| 全部 skipped | `delivered` | `all_skipped` |

`deliver` 单订阅失败只影响该 delivery；事件级 fail-open。

---

## 10. 验收用例

| # | 场景 | 期望 |
|---|---|---|
| A1 | 未登录访问任一 notification 接口 | 401（且登录后 200） |
| A2 | 创建 `product` → 有 in_app 订阅 | 收件箱 +1，未读数 +1，WS 收到提醒 |
| A3 | 离线用户被投递 | 收件箱有记录，登录后可见 |
| A4 | 同一事件重复发布 | 不产生重复收件箱行 |
| A5 | webhook 返回 500 | delivery=failed，事件=partial/failed，业务写入成功 |
| A6 | webhook `file:///etc/passwd` | 400，不发起请求 |
| A7 | 用户 A 读用户 B 的事件详情 | 403/404 |
| A8 | 手写 retry 两次 | 只产生一次有效新尝试，attempts 单调 |
| A9 | `feishu://default` 且 `LARK_CHAT_ID` 已配置 | delivered；未配置 → skipped + 可读原因 |
| A10 | 订阅同一对象同一通道两次 | 第二次 409/合并，不产生双投递 |
| A11 | `state_changed`（工单状态流转） | 进入 change_events 且被派发（不再停留 pending） |
| A12 | 归档任务执行 | 过期事件与收件箱行被清理，计数一致 |
| A13 | 未读数在「全部已读」后归零 | `/inbox/unread-count` = 0 |
| A14 | `/stats` 无权限 | 403 |
| A15 | 订阅声明 `action_required=true` 的消息投递 | inbox 行 `task_id` 非空，任务可在 TaskCenter 打开；重复投递/重试不产生第二个任务 |
| A16 | 任务 SLA 越线 | 生成 `change_events(object_type='task')` 并被派发；`task_inbox` 五分区与待办计数不变 |
| A17 | 任务创建异常（模拟抛出） | 收件箱行仍落库且可读，`task_id` 为 NULL，接口返回 200 |
| A18 | 一次校验同时返回 E/W/I | 响应 `messages[]` 三条，`errors[]` 仅 E 的派生视图；`message_occurrences` 落 E/W 各一条（I 默认不落），三者同一 `transaction_id` |
| A19 | W 需确认 | 收件箱显示「需确认」；确认写 `message_occurrences.acknowledged_at`，`inbox.read_at` 仍为 NULL 也合法；重复确认无副作用 |
| A20 | 同一 message 来源并发派发（`event_id` 为 NULL） | 只产生一行 delivery（`(source_type,source_id,recipient_key,channel)` 唯一键生效） |
| A21 | 事件 3 条投递：1 delivered、1 failed、1 skipped | `status='delivered'`、`status_reason='partial'`、`delivered_at=MAX(delivery.delivered_at)`；`retry_count` 不再递增 |
| A22 | 修改 `message_catalog.yaml` 文案后查看历史 | 历史 `message_occurrences.text` 与 `notification_inbox.title/body` 不变 |
| A23 | 删除或改写被引用的 `message_code` | CI 校验失败；只能标记 `deprecated: true`，历史仍可读 |
| A24 | E 使业务事务回滚 | `message_occurrences` 仍有记录且可按 `transaction_id` 查到；业务接口返回原错误 |

新增测试文件：
`meta/tests/test_message_center_inbox.py`、`meta/tests/test_message_center_delivery.py`、
`meta/tests/test_message_center_security.py`、`meta/tests/test_change_event_worker.py`、
`meta/tests/test_notification_task_bridge.py`、`meta/tests/test_message_catalog.py`、
`meta/tests/test_message_occurrences.py`、`meta/tests/test_single_source_of_truth.py`。

---

## 11. 里程碑

| 阶段 | 内容 | 状态 |
|---|---|---|
| P0-a | canonical 词表 + 拦截器注册 | 已完成 |
| P0-b | `change_events` / 订阅表 + 发布入口 | 已完成 |
| P0-c | 派发器（in_app/webhook/email-sms skip） | 已完成 |
| P0-d | 旁路服务词表归一 | 已完成（dispatch 收敛见 P1-a） |
| P0-e | 飞书双通道（群机器人 + 应用 IM） | 已完成 |
| **P1-a** | 鉴权收口 + 事件隔离 + 统一发布（含 `state_changed`） | 已完成（2026-11-14） |
| **P1-b** | 收件箱表 + inbox API + in_app 落库 | 已完成（2026-11-14；同批落地 `notification_deliveries` 最小开/回单，retry 留 P1-c） |
| **P1-c** | 投递记录 + 状态语义 + 自动/手动 retry | 已完成（2026-11-14：status_reason / idempotency_key / 退避 1m-5m-15m-1h-6h / 手动重试 API / retry_due_deliveries） |
| **P1-d** | 异步 worker + 限速 + 归档接调度 | 已完成（2026-11-14：`change_event_worker.py` 轮询 pending（2s / 空闲 10s / 重试 30s，发布只写库 + notify；`META_CHANGE_EVENT_WORKER=off` 可关）/ `ChannelRateLimiter` webhook+im 同通道串行 5 条每秒 / `change_event_archive.py` 归档事件并清理 inbox+deliveries，接入运维调度器每日 03:00） |
| **P1-e** | 安全（SSRF/脱敏/WS/CORS）+ channel 词表迁移 | 已实施（2026-11-17：`meta/core/notification_security.py` URL 校验（仅 http/https、禁 userinfo、环回/私网/链路本地/元数据、域名解析后复查）+ 发送侧二次校验与禁重定向 / 订阅读接口只回 `has_secret` / `/stats` 需管理员 / WS CORS 白名单 `META_WS_ALLOWED_ORIGINS`、禁 query token、禁越权订阅 / `v288__subscription_channel_vocabulary.py` 增 `im` 并归一 websocket→in_app、飞书 webhook→im） |
| **P1-f** | 前端：铃铛 + 消息中心页 + 订阅设置 + 飞书指引 | 已实施（2026-11-17：铃铛未读徽标 + `/notifications` + `/settings/notifications` + `socket.io-client` 实时 + 30s 轮询兜底；补 `POST /subscriptions/<id>/test`；详见 §14） |
| **P1-g** | Task 桥接：`action_required` 派生任务 + 任务事件回流 | ✅ 已实现 |
| **P1-h** | 消息框架：`message_catalog.yaml` + `message_occurrences` + 统一 Message DTO（FR-14） | 已实施（catalog/recorder/BO `messages[]`） |
| **P1-i** | 单一事实迁移：delivery 来源键、事件状态投影、收件箱快照边界、事件 claim 租约（FR-15） | 已实施（`v287__message_center_messages.py`） |
| P2-1 | 偏好中心 + 免打扰 | 待排期 |
| P2-2 | 模板 / 摘要合并（digest）/ email-sms 接入 | 待排期 |
| P2-3 | 收件人来自对象字段/角色；severity 路由 | 待排期 |
| P2-4 | 手动「从消息创建任务」；受让人自动解析 | 待排期 |

建议实施顺序：**P1-a → P1-b → P1-c → P1-d → P1-h → P1-i → P1-e → P1-f → P1-g**。

- P1-h 与 P1-i 可串行也可合批（同一迁移脚本），但必须先于 P1-f（前端要读新 DTO 与 `message_type` 分组）。
- P1-i 必须早于 P1-g：任务桥接按 `source_type/source_id` 回填 `task_id`，键不稳定会重复建任务。

---

## 12. 变更文件清单（P1 预估）

| 文件 | 变更 |
|---|---|
| `meta/api/notification_api.py` | 鉴权统一；前缀改 v2；inbox/subscription/retry/stats 端点 |
| `meta/services/change_notification_service.py` | 发布只写库；幂等键；`retention_until` |
| `meta/services/change_event_dispatcher.py` | 写 delivery、inbox；通道限速；im 通道 |
| `meta/services/change_event_worker.py` | 新增：派发 worker + retry worker |
| `meta/services/change_event_archive.py` | 新增/改造：归档事件与收件箱；接 `task_scheduler` |
| `meta/services/change_subscription_service.py` | 新增：订阅 CRUD、校验、available 元数据 |
| `meta/services/notification_inbox_service.py` | 新增：收件箱查询/已读/未读计数 |
| `meta/services/notification_task_bridge.py` | 新增：`create_task_for_inbox`（幂等/降级）；任务事件回流 `publish_event` |
| `meta/services/webhook_service.py` | SSRF 校验、redirect 限制、脱敏 |
| `meta/core/generated_schema.sql` | 补列 + 新表（含 `message_occurrences`） |
| `meta/migrations/v287__message_center.py` | 新增：上述全部 DDL 与数据迁移 |
| `meta/messages/message_catalog.yaml` | 新增：消息定义唯一真源（E/W/I/S、code、token、components） |
| `meta/core/message_catalog.py` | 新增：加载 / 冻结 / 渲染 / `--check` 引用校验 |
| `meta/core/message_registry.py` | 改造：退化为 catalog 兼容层（旧 key → `message_code`） |
| `meta/services/message_recorder.py` | 新增：`record()` 唯一消息写入口（E 独立连接、事务号透传） |
| `meta/core/validation_messages.py` | 改造：`ValidationDetail` 增加 `message_code/message_type/message_kind/disposition` |
| `meta/core/rule_decisions.py` | 改造：`severity` 映射 E/W/I（`tech_debt`→I、`blocking`→E） |
| `meta/core/error_codes.py` | 改造：保留机器码；CI 与 catalog 双向引用校验 |
| `meta/api/bo_api.py` | 改造：响应信封统一 `messages[]`，`errors[]` 改为派生视图 |
| `src/utils/validationErrors.js` | 改造：优先读 `messages`，按 E/W/I 分组，字段高亮不变 |
| `src/composables/errorCodes.ts` | **生成物**：由 `error_codes.py` 生成，不手写 |
| `meta/api/task_inbox_api.py` | **不改**：保持只读派生；桥接只由通知侧回填 `task_id` |
| `meta/core/task_inbox.py` | **不改**：`BUCKETS` 五分区、不落列纪律保持 |
| `src/services/notificationService.ts` | 新增 |
| `src/stores/notificationStore.ts` | 重写为服务端数据源 |
| `src/views/notifications/MessageCenter.vue` | 新增；`task_id` 非空时「去处理」跳 `TaskDetailDrawer` |
| `src/views/settings/NotificationSubscriptions.vue` | 新增 |
| `src/components/TopNavHeader.vue` | 铃铛 + 徽标 + 跳转 |
| `src/router/modules/system.js` | 注册路由 |
| `package.json` | 新增 `socket.io-client` |

---

## 13. 决策与剩余待定

### 13.1 已决策（v2.2，不再提问）

| 问题 | 决策 | 理由 |
|---|---|---|
| 类型域取哪套 | **E/W/I/S** | SAP 后端四类可直接映射；UI 额外的「处理中/确认」用 `kind` 表达，不扩类型枚举 |
| 是否纳入 A（Abort） | **不纳入** | 系统无「事务中止」独立语义；用 `E + disposition=abort` 表达，避免出现无人产出的枚举值 |
| 消息号格式 | **`<CLASS>-<NNNN>`；`error_code` 继续做机器分类** | 消息号给人/日志看，`error_code` 给程序与 HTTP 映射用，职责不同 |
| 定义存 YAML 还是 DB | **YAML（代码内版本化）** | 可评审、可 CI 校验、随版本回滚；P2 若要运营改文案再加 DB 覆盖层 |
| `I` 是否落库 | **默认不落；批量/导入按 `persist: batch` 落库** | 逐条 I 落库会把 `message_occurrences` 变成日志表；批量场景需事后追溯 |
| 消息是否经 `change_events` 投递 | **不经**：`message_occurrences → notification_deliveries` 直达 | 校验/规则不是业务对象变更，硬塞事件表会污染事件语义与归档口径 |
| 事件状态要不要 `processing` | **不持久化**：用 `dispatch_claimed_at/token` 租约 | 避免第二个状态写源；UI 的「处理中」可派生 |
| 事件状态怎么来 | **只由 `recompute_event_status()` 从投递集合重算** | `retry_count/delivered_at` 降级为投影，消除双写 |
| 投递幂等键 | **`(source_type, source_id, recipient_key, channel)`** | 覆盖 event 与 message 两种来源；不依赖可空 `event_id` |
| 收件箱定位 | **`notification_inbox` 是 delivery 投影，`read_at` 是唯一已读真源** | `title/body` 为 as-of 快照；W 的业务确认写 occurrence |
| 保留期 | **180 天**（与 `change_events` 一致）；`I` 可按 `expires_in_days` 更短 | 收件箱与事件同生命周期，归档一条链路 |
| 历史数据是否回填 canonical | **不做** | 词表归一在写入侧；历史值保持原样，避免一次性大迁移风险 |
| 首期范围 | **DTO 覆盖 validation/rule/import/action；occurrence 覆盖全部 source；integration/system 接入留 P2** | 现网调用点集中在四处，先收敛契约；其余来源暂无稳定调用方 |

### 13.2 仍待定（不阻塞 P1）

1. 既有 `ValidationDetail` 调用点全量替换，还是先加 `to_messages()` 适配层分两批迁移（需先统计调用点数量）。
2. `notification_inbox` 是否需要冗余 `severity` 列（当前 `message_type` 足够；P2 做 severity 路由时再评估）。
3. 消息来源是否也走订阅匹配（当前只按 `user_id` + object 订阅），还是引入独立的「消息订阅」配置。
4. 归档后 `message_occurrences` 是进归档表还是直接删除（取决于是否需要长期留存审计）。
5. email/sms 模板与网关选型（P2）。
6. batch-create/update/delete 是否合并为单条汇总事件（当前不发）；`filter_condition` 表达式能力边界（当前 eq/in）。
7. `spec-notification-task-alert.md` 中的 `/api/v2/inbox*` 由本 spec 的 `/api/v2/notifications/inbox*` 承接，该文档下一版同步修订。

---

## 14. P1-f 实施设计（2026-11-17，决策完备）

### 14.1 后端契约核对与偏差（以现网可用端点为准）

| FR-9 契约 | 现网实际 | P1-f 处理 |
|---|---|---|
| 前缀 `/api/v2/notifications` | 蓝图仍为 `/api/v1/notifications`（P0-6 未闭环） | 前端调 v1；P1-f 不改前缀，偏差保留至后端契约迁移批次 |
| `GET /inbox` 返回 `items/total/unread_count` | `data[]` + `pagination.total` + 顶层 `unread_count` | 服务层归一为 `{items,total,unread_count}` |
| `GET /inbox/unread-count` 返回 `{count}` | `ok({'unread_count': n})` | 读取 `data.unread_count`，兼容 `data.count` |
| `PATCH /subscriptions/<id>` | `PUT /subscriptions/<id>` | 前端用 PUT |
| `GET /subscriptions/available` | **不存在** | 对象类型取 `GET /api/v1/meta/objects`（注册表唯一来源）；事件类型用 canonical 常量；`has_chat_id` 静默读 `GET /api/v2/system/settings/integrations`，失败则降级为通用指引 |
| `POST /subscriptions/<id>/test` | **不存在** | **新增该端点**（FR-9 已定义，属补齐而非改契约）；仅此一处后端改动 |
| `POST /inbox/read-all` 可带过滤 | 已支持 `object_type`/`event_type` body | 直接复用 |
| WS `/notifications` | Flask-SocketIO 默认命名空间 `/socket.io`，事件名 `change_event`，payload 含 `inbox_id/unread_count` | 前端连 `/`（同源），监听 `change_event`；仅作提醒，详情走 REST |

### 14.2 前端文件与职责（单一事实）

| 文件 | 变更 | 单一事实边界 |
|---|---|---|
| `src/services/notificationService.js` | 新增：inbox/subscription/object-type 全部 HTTP 调用与响应归一；导出 `EVENT_TYPES`（仅 id，文案走 i18n） | 服务端返回即唯一事实；不做本地缓存 |
| `src/stores/notificationStore.ts` | 重写：`unreadCount/items/total/loading/filters/activeTab`；`startRealtime/stopRealtime`（socket.io + 30s 轮询，二者写同一 `unreadCount`）；`fetchInbox/markRead/markAllRead/dismiss` | **删除 sessionStorage 持久化**；未读数只此一处 |
| `src/components/common/TopNavHeader/TopNavHeader.vue` | 右侧用户菜单前加铃铛 + 徽标（`99+`），点击 `emit('notification-click')` | 只读 store computed，不自行发请求 |
| `src/components/common/AppLayout/AppLayout.vue` | 透传已有事件（无需改） | — |
| `src/components/common/AppRootLayout.vue` | 监听 `@notification-click` → `router.push('/notifications')`；`onMounted`/`watch(isLoggedIn)` 启停 `startRealtime` | 实时连接生命周期唯一入口 |
| `src/views/NotificationCenter/NotificationCenterPage.vue` | 新增：左列表右详情、未读/全部 Tabs、`object_type/event_type` 筛选、分页、骨架屏、空态、打开即已读、全部已读、忽略、深链、「去处理」 | 状态全部来自 store |
| `src/views/Settings/NotificationSettingsPage.vue` | 新增：订阅列表 + 新建/编辑、对象类型多选、事件类型多选、通道（站内/飞书）、目标、启用开关、删除、测试发送、飞书指引 | 提交后以服务端返回刷新列表 |
| `src/router/modules/system.js` | 注册 `/notifications`、`/settings/notifications`（`requiresAuth: true`，不要求管理员） | — |
| `src/router/dynamicRoutes.js` | `STATIC_ROUTE_NAMES/PATHS` 登记两条路由，防止菜单动态注册重复 | — |
| `src/i18n/locales/zh-CN.json` / `en-US.json` | 新增顶层 `notification` 词条（标题/Tabs/筛选/空态/订阅/飞书指引/错误） | 文案唯一来源；组件用 `t(key, 中文兜底)` |
| `package.json` / lock | 新增 `socket.io-client@^4.8.4` | 已安装 |

### 14.3 关键交互规则

1. **未读数**：登录后立即 `GET /inbox/unread-count`；WS `change_event` 携带 `unread_count` 时直接覆盖；30s 轮询兜底；页面操作后以接口返回值覆盖。断线不置零。
2. **打开即已读**：选中未读行时先乐观置 `read_at`，再 `POST /inbox/<id>/read`；失败回滚并提示。
3. **全部已读**：携带当前 `object_type/event_type` 筛选调用 `POST /inbox/read-all`，用返回的 `unread_count` 覆盖。
4. **忽略**：`POST /inbox/<id>/dismiss`；仍留在「全部」，不计未读。
5. **深链**：`item.link`（站内路径或 http）优先 → `object_id>0` 时 `/objects/{object_type}/{object_id}` → 否则不显示；`task_id` 非空显示「去处理」，跳 `/system/task-management?task_id={id}`（P1-g 接详情抽屉后改为直达）。
6. **订阅提交**：对象类型多选 × 单个通道；对每个对象类型，若已有同 `object_type+channel` 订阅则 PUT 合并 `event_types`，否则 POST 新建，避免重复行。
7. **飞书**：通道 `im`，目标默认 `feishu://default`；`has_chat_id=false` 时警示「默认群未配置（FEISHU_CHAT_ID），投递会被跳过」；支持 `feishu://chat/<chat_id>`。站内通道不显示目标输入。
8. **错误**：统一 `useMessage().error(result.message)`；禁止 `alert`/`console` 直出用户可见错误。

### 14.4 新增测试发送端点（唯一后端改动）

`POST /api/v1/notifications/subscriptions/<int:sub_id>/test`（`meta/api/notification_api.py`）：

- 归属校验：`subscription.user_id == current_user`，否则 403；不存在 404。
- `channel='in_app'`：`websocket_manager.emit_to_user(user_id, 'change_event', {test: true, inbox_id: None, unread_count})`；返回 `status = delivered|skipped`（`sent>0` 为 delivered）+ `sent`。**不写收件箱**，避免测试污染真实未读。
- `channel in ('webhook','im')`：`ChangeEventDispatcher.deliver_test(sub)` 构造合成事件（`id=0`、`object_type` 取订阅、`event_type='created'`、`payload={title:'订阅测试', summary:'来自消息中心的测试消息'}`）并复用 `_deliver_webhook`（含限速、SSRF 已在创建时校验）；返回 `{status, channel}`。
- 不修改任何投递记录，不影响未读数。

**边界声明（2026-11-18）**：测试发送是**连通性探针**，不是业务事实——只发 WS / 复用
`_deliver_webhook`，不写 `message_occurrences`、`notification_deliveries`、`notification_inbox`。
`dispatch_message` 要求已持久化 occurrence 且 `message_type ∈ E/W`，接入会污染真实未读与投递统计，
与本节「不写收件箱」的既定决策冲突，故不迁移。

### 14.5 验证清单

1. 后端：`python d:\filework\test.py --file meta/tests/test_notification_subscription_test.py,meta/tests/test_notification_api.py`（项目根为 cwd）。新测试覆盖：非本人 403、in_app 无人在线 skipped、im 缺 chat_id skipped、webhook 成功/失败（monkeypatch `_deliver_webhook`）。
2. 前端静态：`npm run build:raw`（必须通过，验证 socket.io-client 与新增路由/页面可解析）；`npx eslint src/services/notificationService.js src/stores/notificationStore.ts src/views/NotificationCenter src/views/Settings/NotificationSettingsPage.vue src/components/common/TopNavHeader/TopNavHeader.vue`。
3. 手工验收：登录 → 铃铛拉取未读数；制造一条 `in_app` 事件 → 徽标实时 +1（WS）或 30s 内更新（轮询）；打开 `/notifications` → 未读列表、打开即已读、全部已读、筛选、深链；`/settings/notifications` → 新建 `in_app`/`im` 订阅、启停、测试发送、删除；`has_chat_id=false` 警示可见。
4. 回归：`npm run lint` 不新增错误；不改动其他并行会话未提交文件；不 commit。

**执行结果（2026-11-17）**：

- 后端：`test.py --file meta/tests/test_notification_subscription_test.py,meta/tests/test_notification_api.py` → 20 passed。
- 前端：`npm run build:raw` → ✓ built（socket.io-client 解析正常）；变更文件 eslint → 0 error（仅存量 warning）。

### 14.6 审批点

- 同意「**不迁移 v2 前缀、仅补 `POST /subscriptions/<id>/test`**」的后端边界；
- 同意订阅页仅暴露「站内 / 飞书」两种通道（`webhook` 旧数据只读展示）；
- 同意 `socket.io-client` 作为新前端依赖（已安装 4.8.4）。

## 15. P1-g 实施设计（2026-11-17，已落地）

### 15.1 事实边界

- **任务仍以 `tasks` 表为唯一真源**：桥接只做「派生 + 互相引用」，不复制任务状态到收件箱。
- **未读数不因任务变化**：`notification_inbox.unread_count` 仍是唯一未读事实源；任务数不参与未读计算。
- **任务事件不进 task_inbox**：`publish_task_event` 只写 `change_events` + 通知流水线，任务中心自身视图与分桶不变。
- `action_required` 仅对 `channel='in_app'` 生效（API 层强制归零外部通道），避免 webhook/im 产生无人处理的任务。

### 15.2 文件与职责

| 文件 | 变更 |
|---|---|
| `meta/schemas/change_subscription.yaml` | 新增 `action_required` boolean（默认 false） |
| `meta/migrations/v289__subscription_action_required.py` | ALTER TABLE 增列（幂等，缺表跳过） |
| `meta/services/notification_task_bridge.py` | 新增：`create_task_for_inbox` / `publish_task_event` |
| `meta/services/change_event_dispatcher.py` | `_deliver_in_app` 落库后按 `action_required` 派生任务；WS payload 增 `task_id` |
| `meta/services/notification_inbox_service.py` | `create_for_event` 从 `payload` 回退 `link` / `task_id`（任务事件 object_id 为 0） |
| `meta/core/task_tick.py` | SLA 越线 / 自动改派 → `publish_task_event`（幂等键按 sla/梯级） |
| `meta/services/task_stage.py` | 自动完成 → `publish_task_event('state_changed')` |
| `meta/api/notification_api.py` | 订阅 create/update 接受 `action_required`（仅 in_app） |
| `src/views/Settings/NotificationSettingsPage.vue` | 「需处理」开关 + 列表标识（仅 in_app 展示） |
| `meta/tests/test_notification_task_bridge.py` | 9 个用例：派生/互指/幂等/降级/正向钩子/反向事件/A16 |

### 15.3 幂等与降级

- 任务 id = `uuid5(固定命名空间, 'notification_inbox:{inbox_id}')`：重复触发、并发重试都落到同一主键。
- 派生失败（任务表不可用/唯一键冲突）只记 WARNING 并返回 `None`，收件箱消息照常展示（不阻塞投递）。
- 反向事件使用 `idempotency_key = task:{id}:{kind}:{...}`，`ChangeNotificationService.publish_event` 命中重复直接复用既有事件。
- `object_id` 固定 0：`tasks.id` 是 uuid 字符串，数值列无法承载；任务 id / 深链通过 `payload.task_id`、`payload.link` 传递，收件箱落库时回退读取。

### 15.4 验证结果（2026-11-17）

- `test.py --file meta/tests/test_notification_task_bridge.py` → 9 passed；
- `test.py --file meta/tests/test_notification_api.py` → 14 passed；
- `test.py --file meta/tests/test_notification_subscription_test.py` → 6 passed；
- `test.py --file meta/tests/test_task_tick.py` → 11 passed；
- 前端：`npm run build:raw` ✓ built；变更文件 eslint 0 error。

### 15.5 补全（2026-11-18）

- **人工决策完成回流**：`decision_effect._apply` 在任务归位（done / failed / in_progress）后发布
  `state_changed`，幂等键 `task:{id}:decision:{effect_key}`；发布失败不影响决策与 BO 生效。
- **消息来源 `action_required`**：`MessageDefinition` 新增 `action_required`（目录键），
  `dispatch_message` 落库后按「occurrence 显式标记 > 目录定义」派生任务；目录未标注即保持原行为。
- 新增用例：`TestMessageActionRequired`（occurrence 标记 / 目录标记）；桥接测试共 11 passed。

### 15.6 已知边界

- 目录中暂未标注具体 `message_code` 的 `action_required`（属产品语义决策，按需在
  `meta/messages/message_catalog.yaml` 显式声明即可生效）。
- 任务事件按 `object_type='task'` 独立订阅；目前不区分「我的任务」与「我关注的对象」的订阅粒度。

---

## 16. P0/P1/P2 收口实施规格（2026-11-18，待批准）

> 背景：审计发现 `MessageRecorder.record()` 无生产调用方（A2）、`alert_service` 自建
> `system_alert_log` 并直发飞书（A1 旁路）、测试发送绕过投递流水线、文档与实现漂移（P2）。
> 本节为决策完备的实施边界，批准后按 §16.5 顺序执行并逐项提交（commit 带 `[pm-authorized]`）。

### 16.1 P0：MessageRecorder 接入 BO 结果边界

**唯一改动文件**：`meta/core/bo_framework.py`

1. 在 `execute()` 内部、`context` 创建之后定义局部收尾函数：

   ```python
   def _finish(result):
       self._record_result_messages(meta_object, action, params, context, result)
       return result
   ```

   把 `try` 之后的全部 `return ...`（事务分支、非事务分支、6 个异常分支）改为
   `return _finish(...)`；`registry` 未命中的早退（L168）不记录。这样记录发生在
   **事务提交或回滚之后**，E 的独立连接不会与业务写事务抢锁（A24）。

2. 新增方法 `_record_result_messages(meta_object, action, params, context, result)`：

   - `result` 为空或无 `errors` 时直接返回；全程 `try/except` 记 WARNING（fail-open）。
   - `MessageRecorder(context.data_source or self._ds()).record(...)`，参数：
     `transaction_id=context.transaction_id`、`source='validation'`、
     `user_id=context.user_id`、`object_type=meta_object.id`、
     `object_id=(context.old_data or {}).get('id') or params.get('id') or params.get('object_id')`。
   - 透传 `context.transaction_id`，满足 FR-15「事务号由边界生成」；同事务重复记录由
     `dedupe_key` 收敛。

3. 新增模块级函数 `_error_to_message(error)`（同文件）：把拦截器产出的
   `ValidationDetail.to_dict()` 映射成统一 Message DTO：

   | 输入 | message_code | params |
   |---|---|---|
   | 已有 `message_code` | 原样使用 | `error['params']` |
   | `rule in ('required','conditional_required')` | `VAL-0001` | `{field_name}` |
   | 其余（unique_scope/immutable/no_delete/未知） | `VAL-0002` | `{field_name, reason=error['message']}` |

   输出的 `text` 保留原始 `message`（不二次渲染，保持 as-of 文案）；
   `message_type/kind/disposition/error_code` 优先取 error，缺省 `E/feedback/block/data_invalid`。
   无法映射（非 dict、无 code 且 rule 为空）返回 `None` 并跳过。

**测试**：新增 `meta/tests/test_bo_message_recording.py`
- `_error_to_message` 的 VAL-0001 / VAL-0002 映射；
- `_record_result_messages` 用平台临时库写入 `message_occurrences`（含 transaction_id、object_type）；
- 记录器抛异常时 `execute` 结果不变（fail-open）。

**验证**：`python d:\filework\test.py --file meta/tests/test_bo_message_recording.py,meta/tests/test_message_occurrences.py`

### 16.2 P1：alert_service 桥接消息平台（保留飞书作为运维通道）

**唯一改动文件**：`meta/core/alert_service.py`

- 新增 `_bridge_message(group, status)`：调用
  `ChangeNotificationService(ds).publish_event(ChangeEventRequest(...))`
  - `object_type='system_alert'`、`object_id=0`、`event_type='state_changed'`、`force=True`
  - `new_data={'fingerprint','error_code','endpoint','object_type','level','status','count','message'}`
  - `payload={'title': '[系统告警] {error_code} {status}', 'summary': last_message}`
  - `idempotency_key='alert:{fingerprint}:{status}:{int(first_seen)}'`（重复上报不产新事件）
- 触发点：`report()` 内 `group.count == 1`（新分组首次）→ `status='open'`；
  `resolve()` 成功后 → `status='resolved'`。聚合期重复上报不桥接（沿用 Alertmanager 语义）。
- 开关：`ALERT_MESSAGE_BRIDGE`（默认 `1`）；`ds` 不可用或发布异常 → DEBUG 日志后返回，
  不影响 `report/resolve`。**飞书 webhook 直发保持不变**，在本节声明为运维告警通道，
  与业务消息通道职责分离。
- 边界声明：`system_alert` 未注册为业务对象，订阅创建校验会拒绝该 `object_type`；
  因此事件只进入 `change_events` 审计链，不产生收件箱投递。需要值班投递时另立“系统告警订阅”
  （本 spec 不做，避免绕过对象注册表）。

**测试**：新增 `meta/tests/test_alert_service_bridge.py`
- 新分组上报 → `publish_event` 调用一次，`force=True`、幂等键含 `open`；
- 同组再次上报 → 不再发布；
- `resolve()` → 幂等键含 `resolved`，只发一次；
- 发布抛异常 → `report` 仍返回 fingerprint，`system_alert_log` 正常落库。

**验证**：`python d:\filework\test.py --file meta/tests/test_alert_service_bridge.py,meta/tests/test_alert_service.py`

### 16.3 P2：测试发送 / 可用订阅 / 过期文档

1. **测试发送（决策：保持探针语义，不接 dispatcher）**
   - `meta/api/notification_api.py` 的 in_app 测试发送**维持** `websocket_manager.emit_to_user`，
     不写 `message_occurrences / notification_deliveries / notification_inbox`。
   - 理由：`dispatch_message` 要求已持久化的 occurrence 且 `message_type ∈ E/W`，接入必然
     污染真实未读与投递统计，与 §14.4「不写收件箱」的既定决策冲突；测试发送是连通性探针，
     不是业务事实。
   - 在 §14.4 末尾补一句边界声明，并新增用例固定「测试发送后 inbox/未读数不变」。

2. **`/subscriptions/available`（决策：删承诺，不补路由）**
   - 前端实际取 `GET /api/v1/meta/objects`（§14.1 已记录），补一条无人调用的聚合路由属冗余。
   - 修改 spec API 表该行：标注「由 `GET /api/v1/meta/objects` 替代」，与 §14.1 对齐。

3. **`meta/docs/CHANGE_EVENT_RETENTION.md` 纠偏**
   - L39/L111/L142/L143 改为事实：归档脚本 `meta/services/change_event_archive.py` 已由
     `core/maintenance_scheduler.py` 每日 03:00 调度；`retention_until` 已在 schema 与
     `generated_schema.sql` 中；勾选文末清单并注明日期 2026-11-18。

**验证**：`python d:\filework\test.py --file meta/tests/test_notification_api.py,meta/tests/test_notification_subscription_test.py`

### 16.4 提交边界

- 只提交本任务文件；工作区存在并行会话的 tenant/rule/inventory 未提交改动，禁止 `git add -A`。
- 三个提交，message 前缀：`feat(message): P0 ...` / `feat(alert): P1 ...` / `docs(message): P2 ...`，
  均带 `[pm-authorized]`；每次提交后 `git log --oneline -1` 验证。

### 16.5 执行顺序与审批点

1. P0 接线 + 测试 → 提交
2. P1 桥接 + 测试 → 提交
3. P2 文档/测试 → 提交

**审批点**：① P0 用 `VAL-0001/VAL-0002` 兜底映射无消息号的校验错误；
② P1 `system_alert` 只进事件审计链、不产生收件箱投递，飞书直发保留为运维通道；
③ P2 测试发送保持探针语义，`/subscriptions/available` 删除文档承诺。

### 16.6 自动遵守保障（2026-11-18 落地）

| 闸 | 实现 | 覆盖 |
|---|---|---|
| 目录自检 | `.pre-commit-config.yaml` → `python -m meta.core.message_catalog --check` | code 格式、E/W/I/S、error_code、token 引用 |
| 契约测试 | `meta/tests/test_message_contract_adoption.py` | `/validate` 必须暴露 `messages[]`；DTO 关键字段完整 |
| 兜底单源 | `message_catalog.fallback_code_for_rule` + `ValidationDetail.__post_init__` | 无消息号的 rule 自动映射 VAL-0001/0002，BO 与校验共用一份 |
| 禁直插 | 同上测试文件扫描 `meta/` | 除 `MessageRecorder` 外禁止写 `message_occurrences` |

仍属人工评审：新增错误路径是否进入 `messages[]`（代码评审项，暂无静态规则）。
