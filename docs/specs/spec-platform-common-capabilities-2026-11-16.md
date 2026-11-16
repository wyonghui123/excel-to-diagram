# 平台通用能力 Spec（Platform Common Capabilities）

> 版本：v0.3 ｜ 日期：2026-11-16 ｜ 状态：设计稿（待评审，未实施）
> 变更：v0.2 增加 §0.2.1 二次对标（Workday / SAP / Atlassian / Camunda / Stripe / Cosmos DB），据此强化 D-PC-02/03/05，并新增 D-PC-11/12/13
> 变更：v0.3 增加 §0.2.2 二次对标（下），验证 D-PC-01/04/06/07/08/09/10，并新增 D-PC-14/15/16
> 定位：把「附件 / 集成 / 任务 / 消息」四域各自重复实现的通用件，收敛为 **L1 平台能力层**；四域退化为消费者。
> 判尺：单一事实源（SSOT）+ 元数据驱动 + 不造重型框架 + 不新增第二套真源。
> 前序：[`spec-approval-workflow-2026-11-15.md`](./spec-approval-workflow-2026-11-15.md)｜[`spec-message-platform-change-event-2026-11-14.md`](./spec-message-platform-change-event-2026-11-14.md)｜[`plan-integration-p1p2-2026-11-16.md`](./plan-integration-p1p2-2026-11-16.md)｜[`spec-meta-driven-ui-2026-11-16.md`](./spec-meta-driven-ui-2026-11-16.md)｜[`spec-print-platform-2026-11-15.md`](./spec-print-platform-2026-11-15.md)
> 证据等级：`C` = 仓内已核实；`F` = Oracle Fusion；`S` = SAP；`P` = 其他头部产品公开文档（Salesforce / ServiceNow / Atlassian）；`D` = 本 Spec 决策。

---

## 0. 结论先行

### 0.1 一句话结论

四域**能力不缺，缺的是「同一件事只定义一次」**：多态关联、actor 引用、事件出口、通知模板、作业账本、幂等键、文件存储、数据范围、审计，每一件都被实现了 2~4 遍，且字段名/契约各不同。本 Spec 不做新功能，只做 **9 件通用件的契约收口 + 4 域消费者改造**。

### 0.2 头部产品对标结论（`F`/`P`，公开文档）

| 能力 | 头部产品做法 | 对本项目的直接启示 |
|---|---|---|
| 文件/附件 | Fusion：**attachment entity + attachment category** 两级配置，category 上挂 security policy，策略对所有关联该 category 的业务对象生效（`F`）；Salesforce：**ContentDocument（元数据容器）+ ContentVersion（每版字节）+ ContentDocumentLink（多态挂接）** 三层，另有 `ContentDistribution` 对外分享（`P`） | 我方 `attachments` 已近似 ContentVersion、`attachment_links` 已近似 ContentDocumentLink，**缺 ContentDocument 那一层「逻辑文件」与 category/security** |
| 附件目标 | Fusion 用 **entity 注册 + category 关联**，配置在「管理附件实体/管理附件类别」两处互通（`F`） | 我方是「全量表派生 + 黑名单」，方向相反 ⇒ 应改**声明式白名单** |
| 审批 | Fusion AMX/BPM Worklist：审批人类型注册（经理/指定人/审批组/职位层级/代表），并有 **action 级 access rule**（如禁止某组 withdraw）（`F`）；Salesforce：`ApprovalProcess` 元数据（entry criteria + 有序 steps + 三桶动作 + history + recall/reassign），多阶段用 Flow Orchestration 的 stage/step（`P`） | 我方策略快照 + 参与流水方向正确；**缺「动作级权限」与「审批人类型注册表」的显式化** |
| 事件 | Salesforce Platform Events：每个事件分配 **ReplayId** 并持久化，订阅方存 replay id 断点续传；跨请求顺序不保证；外部投递要求**幂等**（`P`） | 我方 `event_outbox` 已有 id（可作 replay_seq），但 `change_events` 另立一套 ⇒ 应合流 |
| 通知 | Salesforce：**Bell 收件箱 + Notification REST API（列表/单条/已读状态）+ Notification Builder 模板**（`P`）；Fusion：BPM Worklist 通知 + 通知偏好 | 我方 `notification_inbox` 已对，**缺模板表与已读状态 API 的显式契约** |
| 批量导入 | Fusion **FBDI**：下载模板 → 填数 → 生成 CSV ZIP → 「Load Interface File for Import」作业入 interface 表 → 产品导入作业 → 报错回到模板修正再提交（`F`）；ServiceNow：**Import Set + staging 表 + transform map + coalesce 字段 + transform history（inserted/ignored/updated）**（`P`） | 我方 `import_staging_rows` 方向对；**缺「映射配置对象化」「coalesce/冲突策略执行器」「运行历史计数」三段** |
| 后台作业 | Fusion **ESS scheduled process** 统一承载导入/导出/打印/批处理（`F`）；Salesforce Batch Apex / Async Apex；ServiceNow scheduled job | 我方 `task_runs` + `job_dispatcher` 已是正确形态，问题只在**导入导出仍有第二套进度写** |
| 身份/组织 | Fusion：**HCM person ↔ work relationship ↔ 法人**，user account 独立；Salesforce：User（许可）与 Employee/Contact（HR）分离；SAP：BP + employee + user 三件套 | 我方 `party → person_profile → employee → user` 分层正确 ⇒ **不要再造，只补解析器** |

### 0.2.1 二次对标：三项核心决策的跨产品验证（`P`）

| 决策 | 二次取证 | 结论 |
|---|---|---|
| **D-PC-02** Actor 用稳定系统 ID | Workday：**Worker（HR 人员）与 Workday Account（登录账号）是两个数据源**，账号「可能关联也可能不关联 Worker 档案」，人员合并时保留目标系统账号；SAP S/4HANA：**Business User 与 Employee 角色 BP 为 1:1，与自然人 BP 为 1:n**；Atlassian：因 `username`/`userKey` 含 PII 且可变，全量废弃并迁移到不透明 `accountId` | 三产品一致：**账号层与人员层分离，对外只暴露稳定 opaque ID**。我方 `user_id` 即该稳定 ID；`username` 只能展示，不能作标识 ⇒ D-PC-02 成立（并由 D-PC-13 加严） |
| **D-PC-03** outbox 单出口 | Azure Cosmos DB：业务写与事件文档在**同一事务**（TransactionalBatch）提交，change feed 异步中继；业界共识：中继只保证 **at-least-once**，消费者必须自建 `processed_events(event_id PK)` 去重表，且**去重校验与状态变更同事务**；Stripe：事件有唯一 ID，但**同一业务变更可能产生两个不同 Event 对象**，需再用 `data.object.id + event.type` 去重；重试最长 3 天、指数退避 | 我方 outbox 方向正确；但**只靠 event_id 不够**，需补业务幂等键；并要求退避 + 死信 + 积压可观测 ⇒ D-PC-03 成立并加严（D-PC-11/12） |
| **D-PC-05** 人任务 vs 机器作业 | Camunda：**User Task（Tasklist，认领/完成）与 Service Task / Job Worker（技术作业，锁 + 重试）是两类任务**，产品面分离（Tasklist vs Operate）；Zeebe 明确 Service Task 由外部 worker 执行 | 我方 `tasks`=User Task、`task_runs`=Service Task、`TaskCenter` vs `TaskRuns` 的产品面切分与 Camunda 同构 ⇒ D-PC-05 成立，反向证明现状切分不是过度设计 |

### 0.2.2 二次对标（下）：其余 7 条决策的跨产品验证（`P`）

| 决策 | 二次取证 | 结论 |
|---|---|---|
| D-PC-01 多态关联不建总表 | ServiceNow：多态字段 `table_name` + `table_sys_id` **内建在附件表**，且 `sys_attachment`（元数据）与 `sys_attachment_doc`（内容）分表 | 多态字段内建是主流做法；不建 link 总表成立 |
| D-PC-04 通知模板独立 | Salesforce：`CustomNotificationType`（按 Desktop/Mobile 渠道启用）+ Notification Builder 模板；Flow 侧用 `messageTemplate` + `{0}` 占位符数据 | 模板与事件解耦成立；模板需带**渠道能力声明** |
| D-PC-06 元数据/内容分离 | ServiceNow 同左；Fusion 附件记录携带 `Attached Document Id` 与 repository 共享标记 | 内容进 CAS、元数据留表成立 |
| D-PC-07 幂等键 | Stripe：幂等键由**客户端生成**、≤255 字符、建议 UUID、**至少保留 24h**、仅对 POST 生效、比对请求参数、禁止含 PII | 内部派生键可行，但**对外写接口需支持客户端键** ⇒ 新增 D-PC-14 |
| D-PC-08 数据范围 | Salesforce：**OWD 先设最严**，再用角色层级 / sharing rules / teams / manual / programmatic 逐层放开 | 我方需补 **default-deny 对象级默认** ⇒ 新增 D-PC-15 |
| D-PC-09 审计 | SAP：`CDHDR`（一次变更一条 header：用户/时间/事务）+ `CDPOS`（每字段一行 old/new）；Salesforce Field Audit Trail：**独立保留策略**（默认 18 个月，可延长至 10 年），不占业务存储配额 | 审计双层 + 独立保留策略 ⇒ 新增 D-PC-16 |
| D-PC-10 附件白名单 | ServiceNow 附件按目标表启用（`table_name` 指向目标），非全库默认可用 | 声明式启用成立 |

### 0.3 Decision Log

| ID | 决策 | 备选 | 理由 |
|---|---|---|---|
| **D-PC-01** | 多态关联统一命名 `target_type/target_id`；**不新建 link 总表**，先统一「目标声明 + 角色词表 + 级联策略」三件契约，存量表各自保留 | 建 `links` 总表并迁移全部消费者 | 迁移 6 处消费者风险远大于收益；先统一契约即可消除语义漂移 |
| **D-PC-02** | Actor 引用统一 `user_id`（整数）为系统主体；`party_id` 为业务主体；`employee/person/org` 一律经解析器派生，禁止在业务表新增 `username` 型 actor | 全面改用 party_id | 现有 tasks/audit/notification 全是 user_id，改 party 要动全部历史数据 |
| **D-PC-03** | 事件唯一出口 = `event_outbox`（与业务写同事务）；`change_events` 降级为**派生读模型**（由 outbox dispatcher 投影） | 反向（outbox 消费 change_events） | outbox 已有 at-least-once + 死信 + 幂等消费；change_events 无投递保障 |
| **D-PC-04** | 通知与事件严格分层：域只发事件，通知服务消费事件；新增 `notification_templates` 表 | 各域自带模板字符串 | 当前无模板表，标题/正文散落在各域代码 |
| **D-PC-05** | `tasks` = 人的待办（11 态）；`task_runs` = 机器执行尝试；**禁止跨用**（审批不写 run；导入导出/打印/批量必须写 run） | 合并两表 | 生命周期与责任主体不同，合并会重造语义混叠 |
| **D-PC-06** | 文件唯一存储 = CAS；打印归档与导出产物也挂 `attachments`（`target_type=print_run/export_job`），不再直写目录 | 保留多套目录 | 现有 `uploads/attachments` 已出现旁路，不收敛会产生第二份文件真源 |
| **D-PC-07** | 幂等键统一由 `meta/core/idempotency.py` 生成：`{scope}:{subject_id}:{attempt}[:s{stage}]` | 各域继续自造 | 现有 5 处实现，格式不一致无法互相校验 |
| **D-PC-08（TODO）** | 数据范围统一 `org_scope` 解析入口；字段统一命名为 `org_id`（业务归属）与 `owner_org_id`（可空冗余） | 每域自写过滤 | 现有 `org_data_permissions` / `employee_data_scope` / `permission_set_dimension_scope` 三套并存 |
| **D-PC-09** | 审计由领域事件派生（订阅 `audit.*`），手写 `_write_audit` 只保留在作业/连接等平台端点 | 全量手写 | 手写覆盖率不可控，事件派生可验证 |
| **D-PC-10** | 附件目标改**声明式白名单**（BO YAML `attachment.enabled: true`），删除黑名单模式 | 维持全量派生 + 黑名单 | 头部产品均为 entity 注册制；黑名单会让新系统表默认暴露 |
| **D-PC-11** | 事件消费采用**双幂等键**：传输键 `event_id`（投递去重）+ 业务键 `dedupe_key = hash(event_name, entity, entity_id, state_fingerprint)`（同一变更重复发事件去重） | 仅用 `event_id` | Stripe 明确「同一变更会生成两个 Event 对象」，仅 `event_id` 无法识别（`P`） |
| **D-PC-12** | outbox 投递采用**指数退避 + 最大窗口 + 死信可重放**，并暴露「积压深度 / 中继延迟 / 死信数」三项指标 | 固定间隔轮询、无窗口、无指标 | 对齐 Stripe 3 天重试窗口与 Cosmos DB 中继观测口径（`P`） |
| **D-PC-13** | 对外只暴露稳定 opaque ID（`user_id`）；`username`/`email` 仅作展示字段；任何接口禁止以 username 作为查询主体 | 兼容 username 查询 | Atlassian 因 PII 与可变性全量移除 `username`/`userKey`，是明确反例（`P`） |
| **D-PC-14** | 幂等分两层：内部作业用派生键（D-PC-07）；对外写接口额外接受客户端 `Idempotency-Key` 头，服务端保留 ≥24h 并比对请求参数 | 全用派生键 / 全用客户端键 | Stripe 证明客户端键是外部集成事实标准（`P`）；内部作业无客户端可依赖 |
| **D-PC-15（TODO）** | 数据范围采用 **default-deny**：对象级 `default_access ∈ {private, org, public}`（对齐 OWD，默认 private），越权放开必须走显式共享记录，禁止隐式全量 | 维持现有 direct/field 两模式 | Salesforce 安全模型证明「先锁最严再放开」是唯一可审计路径（`P`）；依赖 D-PC-08 先行 |
| **D-PC-16** | 审计双层语义显式化：`audit_operation` = header（actor/时间/事务/关联 id），`audit_log` = detail（每字段 old/new）；新增**独立保留策略**（默认 18 个月），不随业务 GC | 单层 JSON 存 before/after | 与 SAP `CDHDR`/`CDPOS`、Salesforce Field Audit Trail 同构（`P`）；现有两表已是该形态，只需补语义与保留策略 |

> **TODO 说明**：**D-PC-08 / D-PC-15 本期不实施**，标记 TODO。原因：切换 default-deny 前必须先完成「存量可见性盘点 + 显式共享记录回填」，否则会造成大面积「数据突然不可见」（见 R11）。M1–M4 仅保留接口占位（`org_scope.resolve_scope` 可被调用，但**不接入判定路径**），待盘点完成后单独立项。

### 0.4 不采纳

| # | 不采纳项 | 出处 | 理由 |
|---|---|---|---|
| N-PC-01 | 建通用 BPMN 流程引擎 | `F` BPM / `P` Flow Orchestration | 我方审批是「条件 + 串行步骤」，画布解决的是我没有的问题（沿用 D-AP-08） |
| N-PC-02 | 引入独立消息中间件（Kafka/RabbitMQ） | — | SQLite + outbox 当前量级足够；引入后多一套运维与一致性边界 |
| N-PC-03 | 附件内容级版本树（多版本并存 + 版本对比） | `P` ContentVersion 多版 | 我方场景是「单据附件」，`supersedes_id` 链已够；多版本 UI 无明确需求 |
| N-PC-04 | 把 `change_subscriptions` 重命名为 `notification_subscriptions` | — | 重命名需全仓改表名 + 迁移，收益仅是名字；改为**扩列**即可 |
| N-PC-05 | 统一 `party_id` 作为全平台外键 | `F` | 历史数据与全部现有 API 是 user_id；成本 >> 收益 |

---

## 1. 范围与非目标

### 1.1 范围

1. **能力层（L1）**：9 件通用件的目标契约与最小实现。
2. **消费者改造（L2）**：附件 / 集成 / 任务审批 / 消息四域接入通用件。
3. **关联层**：批量导入导出与用户-员工-人员-组织模型在上述契约中的引用口径。

### 1.2 非目标

- 新 UI 产品（消息中心页面、附件中心页面）——本 Spec 只交付后端契约与最小前端接入。
- 审批引擎能力扩展（加签/转签/会签/SLA 升级）——见审批 Spec §8 分期。
- 跨库分布式事务——沿用 outbox + 重试 + 死信。
- 多租户改造。

---

## 2. 事实基线（仓内取证 `C`）

### 2.1 通用件当前分布

| 通用件 | 现有实现 | 问题 |
|---|---|---|
| 多态关联 | `attachment_links(target_type,target_id,link_role,is_primary,visibility,status)`；`annotation(parent_type,parent_id)`；`doc_flow_edge`；`party_relation`；`tasks.doc_ref_type/doc_ref_id` | 命名 `target_type` vs `parent_type`；角色词表不统一；`cascade_delete: false` 无统一策略 |
| Actor | `tasks.created_by`(str) / `task_participations.participant`(str) / `notification_inbox.user_id`(int) / `audit_log.user_id` / `attachment_links.created_by` | 类型与语义均不统一；审批冒烟曾因 int/str 失配导致阶段不推进 |
| 事件 | `change_events`（业务写库，无投递保障）；`event_outbox`（at-least-once + 死信）；`cdc_bus`（内存）；`websocket_manager` | **双轨未桥接**；`state_changed` 未派发 |
| 通知 | `change_subscriptions`（user_id + object_type + event_types + channel）；`notification_deliveries`（唯一 `(event_id, subscription_id, channel)`，状态机 + 重试）；`notification_inbox`（含 `task_id` 回链） | **无模板表**；收件箱无「已读状态」显式 API 契约；订阅不带过滤条件 |
| 作业 | `tasks`（11 态）+ `task_runs`（run_key/lease/attempt/progress）+ `task_queues`/`task_executions` + `task_async` + `job_dispatcher`/`job_executor_registry` | 4 层概念边界只在 docstring；导入导出仍有 legacy 进度双写 |
| 文件 | `attachment_storage`（sha256 CAS，`storage_backend`/`storage_key`）；打印归档直写 `uploads/attachments`；导出产物独立目录 | 文件真源分裂；无保留期/GC |
| 幂等 | `decision_effect.build_effect_key`；`task_idempotency`；`print.payload_hash`；`task_runs.run_key`；staging 去重 | 5 处格式各异 |
| 数据范围 | `org_data_permissions`；`employee_data_scope`；`permission_set_dimension_scope`；`org_scope: direct|field` | 三套解析入口；字段名不统一 |
| 审计 | `audit_log`（字段级）+ `audit_operation`；`job_admin_api._write_audit` 等手写 | 附件/消息/导入导出覆盖不全 |

### 2.2 组织人员模型现状（复用，不改造）

```
party (自然人/法人主体)
  └─ person_profile (1:1, PII 载体)
       └─ employee (雇佣关系：法人 org、地点、岗位、在职区间)
user (系统账号)
  ├─ party_id      (可空、不唯一；仅"当前指向"，不参与判定)
  ├─ primary_org_id(可空；仅默认业务上下文，不参与授权)
  └─ org_members   (M:N → orgs)
orgs (组织树 parent_id, org_type, status)
  ├─ org_permission_sets / org_data_permissions
  └─ employee_data_scope
```

**结论**：身份分层已达到 Fusion/Salesforce 同级；缺口是**没有统一解析器让业务侧"一次调用拿到人"**，导致各域分别拼装。

---

## 3. 通用能力模型（L1 契约）

> 每件包含：目标契约 / 与现状差距 / 最小改动 / 验收。

### 3.1 多态关联（Link Registry）

**目标契约**

| 项 | 契约 |
|---|---|
| 列名 | 统一 `target_type`（BO id，snake_case）+ `target_id`（int） |
| 角色词表 | `link_role ∈ {primary, attachment, reference, evidence, generated, related}`，常量模块 `meta/core/link_roles.py` |
| 目标声明 | BO YAML 新增 `link_targets: [x, y]`（可选）；缺省沿用注册表，但**目标必须在白名单内** |
| 级联 | YAML `link_policy: {on_target_delete: cascade|restrict|orphan, on_link_delete: soft}` |
| 唯一性 | 同一 `(target_type,target_id,link_role,attachment_id)` 唯一；`primary` 每 `(target,role)` 至多 1 条 |

**差距 / 改动**：新增 `link_roles.py` + `link_policy` 解析；`attachment_links` 与 `annotation` 先对齐列名与角色词表；`doc_flow_edge` 不动（有独立语义）。

**对标**：ServiceNow 把多态字段 `table_name`/`table_sys_id` **内建在附件表**（`sys_attachment` 元数据 + `sys_attachment_doc` 内容分表），未使用 link 总表（`P`）⇒ 与 D-PC-01 同向。

**验收**：`attachment_links` 的 `link_role` 全部落在词表内；新增 BO 不声明白名单时**不可**挂附件。

### 3.2 Actor 目录

**目标契约**

```python
# meta/core/actor_directory.py
resolve_actor(user_id: int) -> {
    "user_id": int, "username": str, "display_name": str,
    "party_id": int|None, "person_profile_id": int|None,
    "employee_id": int|None, "org_ids": list[int],
    "primary_org_id": int|None, "status": str,
}
```

- 所有 API 的 `_actor` 统一返回 `int`；JSON 输出统一 `actor_id` + 可选 `actor_name`。
- 审批参与、任务指派、通知收件人、审计留痕**全部落 user_id**。
- `on_behalf_of`（代理/委托）保留现有语义：`actor_id` = 实际操作人，`on_behalf_of` = 被代理人。
- 对外禁止以 `username`/`email` 作为查询或关联键（D-PC-13），二者仅作展示字段；`resolve_actor` 只接受 `user_id`。

**差距 / 改动**：新增 1 个模块 + 缓存（TTL 60s）；5 个 task API 的 `_actor` 收敛调用它。

**验收**：全仓 grep 无 `str(user.get('id'))` 型临时转换；审批两阶段 live 冒烟不回归。

### 3.3 事件总线（Outbox 单出口）

**目标契约**

| 项 | 契约 |
|---|---|
| 出口 | 业务写事务内写 `event_outbox`；`job_dispatcher` 轮询投递 |
| 信封 | `event_id, event_name, event_version, source_app, entity, entity_id, actor_id, occurred_at, correlation_id, causation_id, payload` |
| Replay | `event_outbox.id` 作为单调 `replay_seq`，订阅方存断点（对齐 Platform Events 的 ReplayId，`P`） |
| 语义 | at-least-once；**消费端双键幂等**（D-PC-11）；重试上限后 `dead` + 告警 |
| 传输幂等 | 消费方维护 `processed_events(event_id PK, processed_at)`；**去重校验与状态变更同事务** |
| 业务幂等 | `dedupe_key` 写入 `processed_events` 第二唯一索引；同一 `(entity, entity_id, state_fingerprint)` 只生效一次 |
| 退避 | 指数退避（1s → 2s → 4s…，上限 5min），最大窗口 24h（可配置），超窗进 `dead` |
| 窗口 | 保留最近 N 天事件供 `replay_seq` 断点续传；超窗要求全量重放走补偿作业 |
| 观测 | 指标：outbox 积压深度、中继延迟、死信数；积压超阈值告警 |
| 投影 | `change_events` 由 dispatcher 幂等投影（`(event_id, projection_version)` 唯一；`dedupe_key` 二次去重） |

**事件词表（v1）**

```
business.object.created | .updated | .deleted | .state_changed
task.created | .assigned | .claimed | .completed | .cancelled
approval.submitted | .step_decided | .approved | .rejected | .withdrawn
attachment.uploaded | .linked | .unlinked | .deleted
job.started | .progressed | .succeeded | .failed | .dead
import.staged | .validated | .committed | .failed
export.generated
notification.delivered | .failed
```

**差距 / 改动**：`manage_service._publish_change_event` 与各域 `_append_change_event` 改为「写 outbox，由 dispatcher 投影 change_events」；新增 `meta/core/event_names.py`。

**验收**：审批通过后，outbox 出现 `approval.approved`；`change_events` 有对应行且 `event_id` 可回链；重放不产生重复投递。

### 3.4 通知服务（事件 → 模板 → 投递 → 收件箱）

**目标契约**

| 表 | 关键列 |
|---|---|
| `notification_templates`（新） | `code`(unique)、`name`、`event_name`、`channels`(json: desktop/mobile/email/webhook)、`locale`、`title_template`、`body_template`、`variables`(json)、`status`、`version` |
| `change_subscriptions`（扩列） | 新增 `scope_type`(object/role/user/org)、`scope_ref`、`filter_json`、`template_code`、`digest`(none/daily)、`enabled` |
| `notification_deliveries`（扩列） | 新增 `template_id`、`template_version`；保留 `(event_id, subscription_id, channel)` 唯一 |
| `notification_inbox` | 保留 `task_id` 回链；明确 `read_at` / `dismissed_at` / `retention_days` |

**API 契约**

```
GET  /api/v1/notifications?status=unread&limit=...
POST /api/v1/notifications/{id}/read
POST /api/v1/notifications/read-all
GET  /api/v1/notifications/subscriptions
POST /api/v1/notifications/subscriptions
```

**差距 / 改动**：新增模板表 + 3 个收件箱状态端点；域侧不再拼标题。

**验收**：审批驳回 → 收件箱 1 条 + `task_id` 可跳转 + 已读后 `unread` 计数减 1；同一 `(event, subscription, channel)` 重投不产生第二条。

### 3.5 作业服务（tasks vs task_runs）

**边界（D-PC-05）**

| 概念 | 表 | 责任主体 | 典型 |
|---|---|---|---|
| 业务待办 | `tasks` | 人 | 审批、评审、人工处理 |
| 执行尝试 | `task_runs` | 机器 | 导入、导出、打印、批量重算 |
| 队列/执行 | `task_queues`/`task_executions` | 调度器 | 内部调度，不外露 |

**字段语义映射（对齐 Camunda User Task / Service Task，`P`）**

| 能力 | `tasks`（User Task） | `task_runs`（Service Task / Job） |
|---|---|---|
| 认领 | `claim` → `assignee` | `lease_owner` + `lease_expires_at` |
| 完成 | `decision` / `complete` | `status=succeeded` |
| 拒绝 | `reject` / `cancel` | `failed` → 重试耗尽转 `dead` |
| 重试 | **不自动重试**（业务语义） | `attempt` / `max_attempts` + 退避 |
| 输入 | `inputs`（业务参数） | `params`（运行快照） |
| 产品面 | TaskCenter / 收件箱 | TaskRuns 运行面（`/api/v2/jobs/runs`） |

**目标契约**

- `task_runs.task_id` 弱引用业务任务；**审批任务不得有 run**（启动期/写入期校验）。
- 导入导出/打印/批量：`run.params` 快照 + `run.progress{current,total,percent,stage}` + `run.attempt/max_attempts`。
- 统一端点 `GET /api/v2/jobs/runs`、`/{id}`、`/{id}/retry`、`/{id}/cancel` 为唯一运行面。

**差距 / 改动**：删除 `export_import_api._update_export_task_progress` 的 legacy 双写路径；`print_runs.job_run_id` 保持。

**验收**：一次导出只产生 1 条 `task_runs` 记录；`/jobs/runs` 可见且 retry 生效；无 `tasks.status` 与 `task_runs.status` 并写。

### 3.6 文件服务（CAS + 生命周期）

**目标契约**

- 唯一存储：`attachment_storage` CAS（`sha256`/`storage_key`/`byte_size`/`mime`）。
- 打印归档、导出产物：`attachments` + `attachment_links(target_type=print_run|export_job)`，禁止直写 `uploads/attachments`。
- 新增列：`retention_days`、`expires_at`、`last_accessed_at`（GC 依据）。
- GC 任务：`task_runs` 作业，先软删（`status=expired`），再物理清理。

**差距 / 改动**：`print_service` 归档改走 `attachment_service`；新增 GC job（可延后到 M4）。

**验收**：打印产出可在附件面板按 `target_type=print_run` 查到；同一文件重复上传只占一份 CAS 对象。

### 3.7 幂等规范

**目标契约**

```python
# meta/core/idempotency.py
build_key(scope: str, subject_id: str, attempt: int = 1, stage_no: int | None = None) -> str
# scope ∈ {decision, print, import, export, job, notification}
# 输出: f"{scope}:{subject_id}:{attempt}" + (f":s{stage_no}" if stage_no and stage_no > 1)
```

对外写接口（决策 / 导入提交 / 导出提交）额外支持 `Idempotency-Key` 请求头（≤255 字符，建议 UUID），服务端保留 ≥24h 并比对请求参数；键内禁止包含 PII（D-PC-14）。

- `decision_effect.build_effect_key` 改为薄封装调用（保持现有字符串格式，避免历史失效）。
- 导入：`import:{import_job_id}:{attempt}`；导出：`export:{run_id}`；投递：`notification:{delivery_id}`。

**验收**：单测覆盖 6 个 scope 的格式；历史审批幂等键不变（`T-1:1` / `T-1:1:s2`）。

### 3.8 数据范围（org_scope）

> **状态：TODO（D-PC-08 / D-PC-15）** —— 本期不实施；仅保留接口占位，不接入任何判定路径。

**目标契约**

- 唯一入口 `meta/core/org_scope.py::resolve_scope(user_id) -> {org_ids, include_descendants}`。
- 对象级 `default_access ∈ {private, org, public}`（对齐 OWD，**默认 private**）；跨组织访问必须存在显式共享记录（D-PC-15）。
- 字段命名：业务归属 `org_id`；可空冗余 `owner_org_id`；`user.primary_org_id` **只作默认值**。
- 附件可见性：`visibility=private|org|public` 与目标对象数据范围**取交集**。

**验收**：跨组织用户看不到他人组织附件；任务收件箱行级可见性与 `org_scope` 一致。

### 3.9 审计

**目标契约**

- 事件派生：`audit.*` 订阅者把 `business.object.*` / `approval.*` / `attachment.*` / `import.*` 投影到 `audit_log`。
- 双层语义：`audit_operation` = header（actor/时间/事务/关联 id），`audit_log` = detail（每字段 old/new）—— 与 SAP `CDHDR`/`CDPOS` 同构（D-PC-16）。
- 保留策略：BO YAML `audit.retention_months`（默认 18，可按对象覆写）；审计数据不随业务 GC 清理。
- 手写 `_write_audit` 仅保留平台端点（连接凭据、作业重试、权限变更）。
- 审计必须含：`actor_id`、`action`、`object_type`、`object_id`、`before/after`（字段级）、`correlation_id`。

**验收**：附件上传/下载、导入提交、审批决策、通知投递四类操作在 `audit_log` 可查且 `correlation_id` 串联。

---

## 4. SSOT 收口设计

### 4.1 目标态真源清单

| 事实 | 唯一真源 | 派生/副本（禁止参与判定） |
|---|---|---|
| 业务对象结构 | BO YAML（`meta/schemas/*.yaml`） | 元数据注册表（内存）、`.schema_version.json` |
| 审批接入点 | YAML `approval.table` | `APPROVAL_TASK_SPECS`（**删除**） |
| 审批规则 | `approval_policies` 三表 | `tasks.inputs.policy_snapshot`（冻结副本） |
| 审批状态 | `tasks` | `purchase_orders.approval_status`（只读投影） |
| 任务状态 | `tasks.status` + 状态机 | 前端 label（单文件派生） |
| 作业状态 | `task_runs.status` | 前端 `TaskRuns.vue` 投影 |
| 文件字节 | CAS（`attachments.storage_key`） | 无 |
| 附件挂接 | `attachment_links` | 无 |
| 事件 | `event_outbox` | `change_events`（投影） |
| 通知投递 | `notification_deliveries` | `notification_inbox`（用户视图） |
| 通知文案 | `notification_templates` | 各域不得硬编码 |
| 身份 | `party` / `person_profile` / `employee` / `user` / `orgs` | 业务表 actor 仅存 `user_id` |
| 组织范围 | `org_data_permissions` + `orgs` 树 | `employee_data_scope`（派生视图） |
| 导入映射 | BO YAML `import_export` | `integration_connection`（连接参数） |
| 审计 | `audit_log` | `audit_operation`（操作级汇总） |

### 4.2 跨域引用口径

| 引用 | 存什么 | 怎么取 |
|---|---|---|
| 操作人 | `user_id` | `resolve_actor` |
| 代理审批 | `actor_id` + `on_behalf_of` | 同上 |
| 单据归属 | `user_id`（owner） | 需要 HR 信息时 `resolve_actor(...).employee_id` |
| 组织 | `org_id` | `resolve_scope` |
| 附件目标 | `target_type`(BO id) + `target_id` | 元数据注册表白名单 |

### 4.3 权限码（平台域补全）

```
attachment:read | attachment:upload | attachment:delete
task:read | task:claim | task:decision | task:cancel | task:assign | task:delegate
job:read | job:retry | job:cancel
notification:subscribe | notification:manage
import:run | export:run
audit:read
```

规则：沿用双段式 `{domain}:{action}`；审批仍用 `{bo}:approve`（D-AP-06）；附件权限**先查自身码，再回落目标对象 read/update**（兼容存量）。

---

## 5. 跨域关联矩阵（目标态）

| ↓复用 / 使用→ | 附件 | 集成 | 任务/审批 | 消息 | 导入导出 |
|---|---|---|---|---|---|
| Link Registry | 主消费者 | 映射目标 | `doc_ref` 可归并 | 事件主体 | staging 行挂接 |
| Actor 目录 | 归属/可见性 | 操作者 | 参与人/审批人/委托人 | 收件人 | 操作者/回执 |
| 事件总线 | `.uploaded/.deleted` | 入站/出站 | `.created/.completed` | 消费方 | `.committed` |
| 通知服务 | 事件触发 | webhook 渠道 | 待办/审批提醒 | 核心 | 完成提醒 |
| 作业服务 | — | 同步作业 | 后台任务 | — | 核心 |
| 文件服务 | 核心 | 映射文件 | 附件校验 | — | 模板/产物 |
| 数据范围 | 可见性 | 连接归属 | 任务可见性 | 订阅范围 | 行级过滤 |
| 审计 | 上传/下载 | 连接变更 | 决策留痕 | 投递留痕 | 导入导出留痕 |

---

## 6. 实施计划

### M1 契约收口（不改表结构）

| # | 改动 | 文件 |
|---|---|---|
| 1 | 新增 `actor_directory.py`（含 TTL 缓存） | `meta/core/actor_directory.py` |
| 2 | 5 个 task API `_actor` 统一走解析器 | `meta/api/task_*_api.py` |
| 3 | 新增 `event_names.py` + `link_roles.py` | `meta/core/` |
| 4 | `change_events` 写入改「先 outbox」 | `meta/services/manage_service.py` 及各域 `_append_change_event` |
| 5 | 附件目标白名单声明 | `meta/services/attachment_service.py` + BO YAML `attachment.enabled` |
| 6 | 审批投影 lint 门禁 | `scripts/lint_approval_projection.py`（新增） |
| 7 | outbox 退避 / 死信重放端点 / 三项指标 | `meta/core/event_outbox.py`、`meta/api/job_admin_api.py` |

**验证**：`python d:\filework\test.py --failed`；审批 live 冒烟四场景不回归；`npm run build`。

### M2 表结构补齐

| # | 改动 |
|---|---|
| 1 | 新表 `notification_templates`（+ 种子 5 个模板：审批待办/通过/驳回/导入完成/导出完成） |
| 2 | `change_subscriptions` 扩列（scope/filter/template/digest） |
| 3 | `notification_deliveries` 扩列（template_id/version） |
| 4 | `attachments` 扩列（retention_days/expires_at/last_accessed_at） |
| 5 | `import_row_errors` 新表（行号/字段/错误码/原文） |

**验证**：迁移幂等重跑；`meta/tests/test_notification_*` 全绿。

### M3 消费者迁移

| # | 改动 |
|---|---|
| 1 | 审批决策后发 `approval.approved/rejected`；通知服务按订阅投递 |
| 2 | 附件上传后发 `attachment.uploaded`；打印归档并入 attachments |
| 3 | 导入导出改用统一校验器（复用 YAML `import_export.conflict_strategy/conflict_key`）；删除双账本 |
| 4 | 收件箱已读 API + 前端最小接入 |

**验证**：导入一份 Excel → staging → transform（inserted/ignored/updated 计数与 ServiceNow 口径一致）→ `task_runs` 一条；驳回审批 → 收件箱可见。

### M4 治理

| # | 改动 |
|---|---|
| 1 | 权限码补全 + 批量操作服务端预检 |
| 2 | 保留期 GC 作业（附件/事件/收件箱） |
| 3 | 状态词表 registry（task/print/delivery/document 共用 label 端点） |

---

### 6.5 实现方案细化（M1/M2 可直接开工）

> 范围说明：**D-PC-08 / D-PC-15（数据范围）整体移出本期**，M1–M4 不含任何数据范围判定改造；仅保留 `org_scope.resolve_scope` 占位函数（不接入调用链）。
> 依赖顺序：`M1-01/02/03` 互相独立可并行 → `M1-04` 依赖 `M1-03` → `M2-*` 依赖 `M1` → `M3-*` 依赖 `M2`。

#### 6.5.1 任务清单与可回滚性

| ID | 任务 | 依赖 | 表结构变更 | 回滚方式 |
|---|---|---|---|---|
| M1-01 | Actor 目录 | — | 否 | 删除模块，API 回退旧 `_actor` |
| M1-02 | 事件词表 | — | 否 | 校验降级为 warning |
| M1-03 | 关联角色词表 | — | 否 | 校验降级为 warning |
| M1-04 | 附件目标白名单 | M1-03 | 否 | `ATTACHMENT_TARGET_STRICT=0` |
| M1-05 | 审批投影 lint | — | 否 | 删脚本 |
| M2-01 | outbox 可靠性 | M1-02 | 是（列可空） | 停用 dispatcher，回退 `change_events` 直写 |
| M2-02 | 通知模板 | M1-02 | 是（新表） | 模板缺省回落 payload 原文 |
| M2-03 | 幂等统一 | — | 是（复用现有表） | `CLIENT_IDEMPOTENCY_ENABLED=0` |
| M2-04 | 审计保留 | — | 否（YAML 配置） | 关闭归档作业 |
| M3 | 消费者迁移 | M2 | 部分 | 灰度开关逐域切换 |
| M4 | 治理 | M3 | 部分 | — |

#### 6.5.2 M1-01 Actor 目录

新增 `meta/core/actor_directory.py`：

```python
@dataclass(frozen=True)
class Actor:
    user_id: int
    username: str
    display_name: str
    party_id: int | None
    person_profile_id: int | None
    employee_id: int | None
    org_ids: tuple[int, ...]
    primary_org_id: int | None
    status: str

def resolve_actor(user_id: int) -> Actor
def resolve_actor_optional(user_id: int | None) -> Actor | None
def invalidate_actor(user_id: int) -> None
```

- 查询链：`users` → `party`(LEFT) → `person_profile`(LEFT) → `employee`(LEFT, 仅取在职) → `org_members`(IN)。
- 缓存：进程内 `{user_id: (expires_at, Actor)}`，TTL 60s；`invalidate_actor` 供雇佣/组织变更调用（M3 接线）。
- 异常：`ActorNotFound`，API 层映射 `ACTOR_NOT_FOUND` / 404。
- 接入点：5 个 task API 的 `_actor` 统一返回 `int`；`on_behalf_of` 保持独立字段。
- 单测 `meta/tests/test_actor_directory.py`：无 party / 多组织 / 离职 / 缓存命中 / 未知 user 五例。
- 不变量：`org_ids` 与 `org_members` 同源（为后续 D-PC-08 预留，不参与判定）。

#### 6.5.3 M1-02 事件词表

新增 `meta/core/event_names.py`：事件常量 + `ALL_EVENTS: frozenset` + `validate_event_name(name)`。
`enqueue_event` 增加事件名校验：未知事件名 → `EventContractError`（避免拼写错误造成静默丢事件）。

#### 6.5.4 M1-03 关联角色词表

新增 `meta/core/link_roles.py`：`LINK_ROLES = {primary, attachment, reference, evidence, generated, related}` + `validate_link_role`。
`attachment_service` 建链时校验；历史未知值统一映射 `related`，不阻断读取。

#### 6.5.5 M1-04 附件目标白名单

1. `meta/core/models.py`：`MetaObject` 增加 `attachment_enabled: bool = False`、`attachment_max_size_mb: int | None = None`。
2. `meta/core/yaml_loader.py`：解析顶层 `attachment: {enabled, max_size_mb, allowed_mime}`。
3. `attachment_service.resolve_allowed_targets()`：改读 `attachment_enabled`；`ATTACHMENT_TARGET_STRICT=0`（默认）时并入旧集合。
4. 盘点脚本 `scripts/audit_attachment_targets.py`：输出 `SELECT target_type, COUNT(*) FROM attachment_links GROUP BY 1` 与「未声明 BO」清单。
5. 灰度：先补 `purchase_order` / `transfer_order` / `work_order` 三个 YAML 声明，确认盘点为空后再开 strict。

#### 6.5.6 M1-05 审批投影 lint

`scripts/lint_approval_projection.py`：扫描 `meta/**/*.py`，命中 `approval_status` 且处于 `if` / `WHERE` / `filter` 上下文即报错；白名单仅 `meta/services/document_approval_service.py`（唯一写入方）。退出码 0/1，纳入 §7 验收。

#### 6.5.7 M2-01 outbox 可靠性（D-PC-11 / D-PC-12）

迁移 `vNNN__platform_common_capabilities.py`：

```sql
ALTER TABLE event_outbox ADD COLUMN dedupe_key VARCHAR(80);
ALTER TABLE event_outbox ADD COLUMN next_retry_at VARCHAR(40);
ALTER TABLE event_outbox ADD COLUMN dead_at VARCHAR(40);
CREATE UNIQUE INDEX IF NOT EXISTS ux_outbox_dedupe
    ON event_outbox(dedupe_key) WHERE dedupe_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_outbox_pending
    ON event_outbox(status, next_retry_at);
```

- `enqueue_event(..., dedupe_key=None)`：唯一冲突即幂等返回既有 id。
- `fetch_pending` 增加 `next_retry_at IS NULL OR next_retry_at <= now`。
- `mark_failed`：`attempts >= max` → `status='dead'` + `dead_at`；否则 `next_retry_at = now + min(300, 2**attempts)`。
- 新增 `outbox_stats(ds) -> {pending, oldest_age_seconds, dead, delivered_24h}`。
- API：`GET /api/v2/jobs/outbox/stats`、`POST /api/v2/jobs/outbox/{id}/replay`（权限 `job:retry`）。

#### 6.5.8 M2-02 通知模板（D-PC-04）

新表 `notification_templates` + 5 条种子：`approval.pending` / `approval.approved` / `approval.rejected` / `import.committed` / `export.generated`。
渲染：`{var}` 占位；缺失变量保留占位并记 warning（不阻断投递）。
渠道校验：订阅渠道必须属于模板 `channels`，否则投递记 `skipped`（不报错）。

#### 6.5.9 M2-03 幂等统一（D-PC-07 / D-PC-14）

`meta/core/idempotency.py`：

```python
def build_key(scope, subject_id, attempt=1, stage_no=None) -> str
def read_client_key(headers) -> str | None      # Idempotency-Key
def assert_key_sane(key) -> None                # ≤255；禁止 PII 模式提示
```

- `decision_effect.build_effect_key` → 调 `build_key('decision', ...)`，**输出格式不变**。
- 对外写接口（决策 / 导入提交 / 导出提交）读取请求头，落 `task_idempotency`（`scope='http'`），24h 清理作业。
- 同键不同参数 → 409 `IDEMPOTENCY_KEY_REUSED`。

#### 6.5.10 M2-04 审计保留（D-PC-16）

- BO YAML `audit: {retention_months: 18}` → `MetaObject.audit_retention_months`。
- 归档作业：按对象 + 月份把 `audit_log` 明细迁至归档表 / 按 `created_at` 软删；审计数据不受附件与事件 GC 影响。

#### 6.5.11 验证矩阵

| 任务 | 命令 | 期望 |
|---|---|---|
| M1-01 | `python d:\filework\test.py --file meta/tests/test_actor_directory.py` | 5 passed |
| M1-02/03 | 对应单测 | 全绿 |
| M1-04 | `python scripts\audit_attachment_targets.py` | 未声明清单为空 |
| M1-05 | `python scripts\lint_approval_projection.py` | exit 0 |
| M1 整体 | `python d:\filework\test.py --failed` + `npm run build` | 全绿 / exit 0 |
| M2-01 | `curl.exe localhost:3010/api/v2/jobs/outbox/stats` | 四字段齐全 |
| M3 | 审批 live 冒烟四场景 | 与 spec-approval §9.13.6.6 一致 |

#### 6.5.12 灰度开关

| 开关 | 默认 | 作用 |
|---|---|---|
| `ATTACHMENT_TARGET_STRICT` | 0 | 1 = 仅允许白名单 |
| `OUTBOX_PROJECTION_ENABLED` | 1 | 0 = 关闭 `change_events` 投影 |
| `CLIENT_IDEMPOTENCY_ENABLED` | 0 | 1 = 校验 `Idempotency-Key` |
| `ORG_SCOPE_ENFORCE` | 0 | **本期恒为 0（D-PC-08 TODO）** |

## 7. 验收标准（整体）

1. **SSOT**：§4.1 表中每个「真源」只有一个写入方；副本列不得出现在任何分支条件中。
2. **事件**：任一业务变更在 outbox 可查，且 `change_events` / `notification_deliveries` / `audit_log` 可通过 `event_id` 回链。
3. **身份**：`resolve_actor` 覆盖 user/party/person/employee/org 五要素；业务表无 `username` 型 actor。
4. **文件**：任何落盘文件都有 `attachments` 行；无旁路目录。
5. **作业**：导入/导出/打印/批量在 `task_runs` 各产生唯一 run；审批任务无 run。
6. **回归**：`python d:\filework\test.py --failed` 全绿；`npm run build` exit 0；审批 live 冒烟四场景通过。

---

## 8. 风险与已知限制

| # | 风险 | 缓解 |
|---|---|---|
| R1 | outbox 投影 `change_events` 期间存在双写窗口 | 投影按 `event_id` 幂等；切换期读侧兼容两者 |
| R2 | 附件白名单会让部分现有挂接失效 | 迁移前扫描 `attachment_links.target_type` 并补 YAML 声明 |
| R3 | `resolve_actor` 缓存导致组织变更延迟 60s | TTL 60s + 组织变更时主动失效 |
| R4 | 导入导出删双写可能影响存量前端进度条 | 前端统一读 `/jobs/runs`；灰度一个版本后再删 |
| R5 | 通知模板引入后历史投递无 `template_id` | 列可空；历史按 `payload` 原文展示 |
| R6 | 平台 SQLite 共享连接并发写（冒烟曾见 1 次 500） | 本 Spec 不改并发策略；M4 评估连接池/写序列化 |
| R7 | 双幂等键引入后，历史事件无 `dedupe_key` | 迁移期以 `event_id` 单键兼容；仅新事件写业务键 |
| R8 | 指数退避改变现有轮询时序，可能影响冒烟断言 | 退避参数可配置，测试固定为 0 |
| R9 | Atlassian 式「移除 username 查询」会破坏存量调用方 | 查询主体切换为 `user_id`，username 查询保留为过渡别名并标 `deprecated` |
| R10 | 客户端不带 `Idempotency-Key` 时，网络重试仍可能重复提交 | 服务端对决策/导入提交保留参数指纹兜底（24h 窗口） |
| R11 | default-deny 切换会导致存量数据「突然不可见」 | 迁移时按现有可见性生成显式共享记录，再切默认值 |

---

## 9. 与既有 Spec 的关系

| 既有 Spec | 关系 |
|---|---|
| `spec-approval-workflow-2026-11-15.md` | 审批是 M1/M3 的消费者；D-AP-01~12 全部保留 |
| `spec-message-platform-change-event-2026-11-14.md` | 本 Spec §3.3/§3.4 补齐其「消息中心产品不存在 / retry 不可用 / 模板缺失」三项 |
| `plan-integration-p1p2-2026-11-16.md` | §3.5/§3.7 补齐导入导出双账本与 staging 校验器 |
| `spec-print-platform-2026-11-15.md` | §3.6 把打印归档并入 CAS |
| `spec-meta-driven-ui-2026-11-16.md` | 运行面统一复用 `/api/v2/jobs/runs` |
