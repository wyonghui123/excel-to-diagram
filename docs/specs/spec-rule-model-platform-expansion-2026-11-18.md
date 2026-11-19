# Spec: 规则模型横向扩展（消息 / 集成 / 租户 / 运维）

> 版本: v0.9（草案细化，2026-11-18）
> 实现: P1-1~P1-8 已落地（场景 + DTO + 载体校验 + 加载器 + 求值接线 + trace/目录接线 + 失败策略 + 样例事件试算；`/replay` 延后）
> 变更: v0.5 新增 §6.8 路由真源边界（A 方案：订阅=用户级 / 规则=系统级 / 通知人 vs 送系统）、§14.5 价值排序与裁剪；§1 目标与非目标同步
> 历史: v0.4 新增 §16「单一事实与元数据驱动审计」（F-1~F-8 + P1 净增量）；F-1 已修复（a480b138）；原「来源」顺延为 §17
> 历史: v0.3 补 §2.2 五个产品对照、§6.7 P1 剩余项缺口 G-1~G-10、§14.1 P1 任务补强、TBD-9~11、来源补充（现 §17.1）；P1-1/P1-2 已实现（f5917691）
> 历史: v0.2 补 §3.1 现有能力盘点、§5.8/§5.9、§6.5/§6.6、§7.5、§8.4、§14 任务级拆分与观测指标；把 v0.1 的设想改为「已有 / 缺口」对照
> 上游: [spec-rule-model-2026-11-10.md](./spec-rule-model-2026-11-10.md)（五层模型 + §13 notification 场景）
> 定位: 承接「哪些平台能力应由规则模型承载」的横向盘点，给出四个候选域的细化设计与分期。

---

## 1. 背景与目标

### 1.1 问题

规则模型（L0 事实 → L1 条件 → L2 typed 判定 → L3 动作矩阵 → L4 治理）已在校验、审批、状态机、通知四个场景落地。但随着消息平台、集成平台、租户、运维平台继续加功能，判定逻辑容易各自长成"第二套规则引擎"：

- 消息侧：发送条件写在代码 `if` 里，渠道选择散落在 dispatcher；
- 集成侧：订阅路由靠硬编码映射表；
- 租户侧：同一对象按租户复制多份规则；
- 运维侧：告警阈值写死在脚本。

### 1.2 目标

1. 用统一判据给出"进/不进规则模型"的结论，而不是凭感觉；
2. 对四个候选域给出可实现的细化设计（DTO / 载体 / 矩阵 / 治理 / explain）；
3. 明确边界，防止把机制类能力（重试、隔离、探活）错误配置化；
4. 给出路由真源边界：规则与 `change_subscriptions` 各管一层，不产生第二真源（§6.8）。

### 1.3 非目标

- 不新建第二套条件编辑器或第二套求值器；
- 不改动 `TENANT_SCOPED_TABLES` 等安全机制；
- 不在本期支持窗口函数/跨事件聚合类条件（见 §9.2）；
- 不接管用户级订阅，也不把订阅表迁移成规则实例（§6.8）；
- 规则内不出现 URL / 密钥 / 收件人，只引用连接（§6.8）。

---

## 2. 头部产品研究

### 2.1 判定框架

采用四判据（沿用上游 §13.2）：**条件分支 / 处置动作 / explain 与治理 / 业务频改**。四条全中才进规则模型；缺一条则降级为静态元数据、契约或机制。

### 2.2 横向对照

| 产品 | 相关能力 | 关键做法 | 对本设计的启示 |
|---|---|---|---|
| SAP S/4HANA（BRF+ / Output Management） | 输出确定（输出类型 → 收件人 → 表单模板） | 用决策表（decision table）按顺序判定输出参数，命中即定 | 通知/集成路由本质是"决策表 + 动作"，条件层可复用 |
| ServiceNow | Notification「When to send」 | 三选一触发源：记录插入/更新、事件触发、Triggered；再叠加条件、收件人、Digest 汇总 | 触发源必须是**显式枚举**，不能只用一个条件表达式含糊表达"何时" |
| Workday | Business Process 条件规则 | 四类条件规则：entry / validation / while running / exit；组织角色路由 + routing restriction | 规则要绑定**阶段（stage）**；"不满足则跳过"是一等语义 |
| Salesforce | Validation Rule / Flow Decision / Approval Entry Criteria / OmniStudio Decision Matrix | 条件→动作；审批入口条件；决策矩阵按优先级取首个命中 | 与 L1/L2 同构；`hit_policy=first + order_by` 是主流 |
| Camunda DMN | 决策表 hit policy | Unique / Any / Priority / First / Collect；Unique 下重叠即报错 | 我们的 `hit_policy` 应采用同名词表，并支持建模期重叠检查 |
| Jira Automation | When / If / Then | 事件触发 + 条件 + 动作的可视化规则 | 事件域规则（集成/运维）可复用同一形态 |
| AWS EventBridge | 规则 = event pattern + target + input transformer | 模式过滤；映射只做 JSON 路径重写；每个 target 有 RetryPolicy（默认 185 次 / 最长 24h）与 SQS DLQ；TestEventPattern / Sandbox 发布前验证模式 | 过滤、映射、重试、死信、试算必须分开建模；映射不得引入表达式 |
| n8n | 节点级错误处理 | continueOnError / retryOnFail / error output / error workflow；只对 network、408、429、5xx 重试，指数退避 + jitter；执行记录带 retryOf、lastNodeExecuted | "可重试错误"要显式白名单；每次重试要能关联上一次执行 |
| Zapier | Filter + Paths + Zap history replay | Paths 取首个匹配；replay 明确不重放 Filter/Paths（不重算路由条件）；可用历史运行 "Use as test record" | `replay`（重投）与 `simulate`（求值）语义分离；试算要支持真实历史事件 |
| Workato | On Error / Monitor 块 + RecipeOps | Monitor 块内最多 3 次自动重试；RecipeOps 负责重跑、重启、错误聚合 | 重试属机制；业务处置只描述"终态之后做什么" |
| MuleSoft Anypoint | 集中映射库 + API Governance | DataWeave 映射集中版本化、激活即生效（无需重部署）；治理规则集在生命周期校验 | 映射是版本化资产；声明校验应前移到发布前而非只在加载时 |
| Palantir Foundry Automate | condition + effect + 审计 | 规则执行留痕，支持模拟 | explain/试算应是所有规则的标配 |
| Stripe | Idempotency-Key | 客户端生成、仅 POST、至少保留 24h | 幂等属于**传输层契约**，不进规则模型 |
| Oracle EBS/Cloud | Holds / Incompletion Log | 可保存、不可推进 | 对应既有 `hold` 动作，不是 severity |

### 2.3 结论

1. **事件域规则**（通知路由、集成分发、运维告警）是同一族：`事件 → 条件 → 目标解析 → 动作 → explain`。可共用一个求值器与动作词表，但**治理域与 DTO 分开**。
2. 头部产品没有一个把"租户隔离/配额"做成业务规则；隔离是机制，配额是配置，**只有"租户差异化策略"才通过 scope 承载**。
3. 触发源、阶段、命中策略、抑制原因必须显式建模——这是"可解释"的最低要求。

---

## 3. 承载结论矩阵

| 域 | 进规则模型 | 形态 | 不进（机制/契约/静态元数据） |
|---|---|---|---|
| 消息平台 | 发送条件、收件人组、渠道、模板选择、抑制/频控、升级 | `scenario=notification`（已注册） | 投递、重试退避、死信、模板内容、已读、用户自订阅、消息目录 E/W/I/S |
| 集成平台 | 事件→订阅路由、字段变更条件、目标端点、失败后转人工/告警、受控字段映射 | 新增 `scenario=integration_route` | 连接池、凭证、TLS、超时、outbox 投递、幂等键 |
| 租户 | 租户差异化业务阈值 | **scope 因子 + 覆盖层**，不新增 rule_type | tenant_id 注入、SQL 改写、隔离表清单、加密/驻留 |
| 运维平台 | 告警条件（指标+持续时长）、静默/维护窗口、升级链 | 新增 `scenario=ops_alert`（独立治理域） | 采集、探活、端口/进程、部署灰度、备份、发布门禁 |
| 相邻（已有） | 校验 / 审批 / 状态机 / 权限字段策略 | 已注册场景 | 编号模板、保留期（`persist/expires_in_days`）、数据映射物理执行 |

### 3.1 现有能力盘点（决定了"改哪里"）

| 模块 | 现状 | 本 spec 的用法 |
|---|---|---|
| [rule_scenarios.py](../../meta/core/rule_scenarios.py) | 8 个 `ScenarioSpec`：default / control_parameter / line_type / approval / state_transition / doc_flow / sourcing / notification | **新场景唯一入口**；末尾追加，不改既有条目 |
| [rule_action_matrix.py](../../meta/core/rule_action_matrix.py) | 动作闭集 7 个（block/warn_ack/hold/route/notify/default/lock）+ `allowed_actions(rule_type)` | 不扩词表；`trigger` 已含 route/notify/hold |
| rule_hit_policy / rule_combine_mode | 命中策略与合并模式 | 直接复用，不新写判定 |
| [rule_targets.py](../../meta/core/rule_targets.py) | 仅 2 个可发布目标（control_parameter_value / line_type_assignment） | integration_route 若要求"业务可配置发布"，需注册目标；一期不注册 |
| [rule_center_api.py](../../meta/api/rule_center_api.py) | list / get / draft / **simulate** / explain / trace / config publish+rollback | 复用 `/simulate` 与 `/explain`，**不加新端点** |
| rule_simulate_service / rule_explainer / rule_trace_service | 试算、explain、trace 已实现 | 复用；新场景只补装配分支 |
| [notification_contract.py](../../meta/core/notification_contract.py) | 收件人 5 类（record_owner/creator/role/user/followers）、去重 2 模式、抑制原因 5 个、渠道 5 个 + 别名 | 扩展闭集需同步指标标签与前端下拉 |
| notification_rule_evaluator / notification_rule_service | 规则求值与收件人解析 | 补 trigger 语义与升级 |
| notification_inbox_service / notification_template_service / notification_task_bridge | 收件箱、模板、待办桥接 | 不改 |
| [change_event_dispatcher.py](../../meta/services/change_event_dispatcher.py) | 订阅投递、退避 1m/5m/15m/1h、`retry_max` 硬上限 10、`ChannelRateLimiter` | integration_route 的**执行侧**，只增加"规则来源" |
| event_outbox | 出站事件与幂等基础 | 幂等键取事件 id |

> 结论：**四个域里真正需要"新建"的只有 integration_route 与 ops_alert 两个场景；notification 是补齐缺口，tenant 是扩 scope 因子。**

---

## 4. 统一抽象（事件域三场景共用）

### 4.1 结构

```text
EventPolicy {
  trigger: { source, event_name, stage }        # 何时
  condition: ConditionNode                       # 是否（L1 复用）
  target: TargetResolver                         # 对谁（收件人 / endpoint / 指标订阅者）
  action: Action                                 # 做什么（封闭词表）
  explain: ExplainItem[]                         # 为什么
}
```

### 4.2 共用约束

| 约束 | 内容 |
|---|---|
| 条件 | 复用 L1 `ConditionNode` 与唯一求值器；禁止场景内自写表达式解析 |
| 命中策略 | `first / all / unique`（对齐 DMN）；`first` 必须配 `order_by` |
| 动作 | 只允许 §10 矩阵内的动作；新增动作需改矩阵 + 加载期校验 |
| 时间语义 | 规则只做"此刻判定"；窗口/比率类能力见 §9.2 |
| 执行边界 | `notify / route` 必须异步；规则求值本身必须无副作用 |

---

## 5. 场景 A：notification（细化）

### 5.1 触发源（对齐 ServiceNow）

| trigger.source | 语义 | 事件上下文 |
|---|---|---|
| `record_created` | 记录插入后 | `new.*`, `actor.*` |
| `record_updated` | 记录更新后，且条件成立 | `old.*`, `new.*`, `changed_fields` |
| `event_fired` | 领域事件（`change_events`） | `event.*`, `payload.*` |
| `triggered` | 规则显式触发（手工/流程节点） | `event.*`, `actor.*` |

**约束**：`record_updated` 必须声明至少一个 `changed_fields` 过滤，否则每次保存都会命中，等同噪声源。

### 5.2 收件人解析（封闭词表，不是表达式）

```yaml
target:
  resolvers:
    - role: sales_manager        # 角色（按对象/组织上下文解析）
    - owner                      # 记录属主
    - creator                    # 创建人
    - watchers                   # 关注者
    - group: FIN_AP              # 用户组
    - external: { connection: mail_gw, address_field: customer_email }
  dedupe: true                   # 多解析器结果去重
  exclude_actor: true            # 操作人默认不收自己触发的通知
```

不允许写 `email = "a@b.com" or role = "x"` 这类自由表达式——收件人是**词表 + 参数**，条件才用谓词。

### 5.3 渠道与降级

```yaml
channel:
  prefer: [in_app, email]        # 顺序即降级链
  fallback_on: [delivery_failed, unread_24h]
```

渠道选择进规则，投递失败与降级执行在 dispatcher（机制）。

### 5.4 抑制与频控（decision 输出，不存状态）

```yaml
suppression:
  dedupe_key: [object_type, object_id, rule_key]
  window: 10m
  max_per_window: 3
  quiet_hours: "22:00-08:00"
  quiet_action: defer            # defer（顺延）| drop（丢弃）
```

规则只输出 `suppressed: true + reason`；计数与窗口状态由执行侧维护（避免规则求值带状态、避免 A-5）。

### 5.5 升级

```yaml
escalation:
  after: 30m
  condition: unread             # unread | unacked
  then: { channel: [im], target: [role: duty_manager] }
```

一期只支持"单级升级 + 定时检查"，多级升级链需调度器支持（见 §15 TBD-2）。

### 5.6 Decision DTO

```json
{
  "decision": "notify",
  "rule_key": "NTF-SO-001",
  "channel": ["in_app", "email"],
  "template_code": "SO_APPROVAL_PENDING",
  "recipients": [{"type": "role", "value": "sales_manager", "resolved": ["u1", "u2"]}],
  "suppressed": false,
  "suppress_reason": null,
  "explain": [
    {"field": "new.approval_status", "op": "=", "expected": "submitted", "actual": "submitted", "passed": true}
  ]
}
```

**`suppress_reason` 是一等字段**：ServiceNow/Workday 的运维痛点正是"为什么没发"，必须能在试算里展示。

### 5.7 载体

沿用上游 §13.3：BO YAML `rules`（`type: trigger` + `source_tags: [notification]`），零 DDL；`configurable=false` 一期不开配置写口。

### 5.8 与现有实现的对照（已有 / 缺口）

| 设计项 | 现状 | 缺口 |
|---|---|---|
| 触发源 | 已有 `event_name` + 记录插入/更新语义 | 缺显式 `trigger.source` 枚举；缺 `changed_fields` 过滤 |
| 收件人 | 已有 5 类闭集（`RECIPIENT_KINDS`），fail-closed | 缺 `group`；`external` 需新连接 + 地址字段校验 |
| 渠道 | 已有 5 渠道 + `CHANNEL_ALIASES` + `normalize_channel` | 缺"渠道降级链"（prefer/fallback_on） |
| 去重 | 已有 `per_event` / `per_recipient` | 缺窗口频控（`ChannelRateLimiter` 是通道级，不是规则级） |
| 抑制原因 | 已有 5 个（`no_rule_matched` / `channel_unsupported` / `recipient_unresolved` / `duplicate_suppressed` / `rule_disabled`） | 缺 `quiet_hours` / `rate_limited` / `maintenance_window` |
| 升级 | 无 | 全套（状态表 + 定时检查） |
| explain / 试算 | rule_explainer + `/simulate` 已有 | 需把 `suppress_reason` 纳入试算输出 |

### 5.9 变更清单（文件级）

| # | 文件 | 变更 |
|---|---|---|
| 1 | `meta/core/notification_contract.py` | `RECIPIENT_KINDS` 增 `group`（`external` 待 TBD-1）；`SUPPRESS_REASONS` 增 3 个；新增 `SUPPRESS_WINDOW_DEFAULTS` |
| 2 | `meta/core/notification_rule_evaluator.py` | 读取 `trigger.source` 与 `changed_fields`；返回 `suppress_reason` |
| 3 | `meta/core/rule_declaration_validator.py` | 校验 `trigger.source` 枚举、`changed_fields` 非空（record_updated 时）、`escalation.after` 格式 |
| 4 | `meta/services/change_notification_service.py` | 频控窗口计数（读执行侧状态，不进求值） |
| 5 | 前端规则中心「通知」页签 | 触发源下拉、变更字段选择器、抑制/升级折叠区 |

---

## 6. 场景 B：integration_route（细化，新增）

### 6.1 定位

回答：**一次领域事件发生后，要不要推给外部系统、推给谁、推什么、失败怎么办**。是 `change_events` 的"出站路由"，与 notification（内部触达）并列。

| 属于本场景 | 不属于本场景 |
|---|---|
| 订阅条件（事件名、对象、字段变化、payload 内容） | 连接/凭证、TLS、超时、重试退避、死信 |
| 目标端点选择（connection_id + endpoint） | 幂等键实现（契约） |
| 受控字段映射（白名单内取值） | 任意脚本/转换 DSL |
| 失败后的业务处置（转人工 / 告警 / 挂起） | HTTP 客户端与序列化 |

### 6.2 声明形态

```yaml
rule_key: INT-SO-001
type: trigger
source_tags: [integration_route]
trigger:
  event_name: sales_order.confirmed
  condition:
    and:
      - field: new.total_amount
        op: ">="
        value: 100000
      - field: changed_fields
        op: contains
        value: approval_status
target:
  connection: erp_prod
  endpoint: /api/sales-orders
  method: POST
payload:
  map:                            # 受控映射：source(路径白名单) → target(固定键)
    sales_order_id: new.id
    customer_code: new.customer_account_id
    amount: new.total_amount
  include_changed_only: false
failure_policy:
  on: [timeout, http_5xx]
  after: 3                        # 仅作提示，重试由机制执行
  then: route                     # route（转人工任务）| notify（告警）| hold
  route_to: { role: integration_ops }
```

**映射的边界**：只允许"源路径 → 目标键"的直取，禁止函数、表达式、脚本。一旦需要函数，就应升级为受版本管理的适配器代码，而不是把规则语言做成第二套脚本引擎（A-2）。

### 6.3 Decision DTO

```json
{
  "decision": "route",
  "rule_key": "INT-SO-001",
  "targets": [{"connection": "erp_prod", "endpoint": "/api/sales-orders", "method": "POST"}],
  "payload_keys": ["sales_order_id", "customer_code", "amount"],
  "failure_action": "route",
  "explain": [ ... ],
  "idempotency": {"key": "<event_id>", "ttl_hours": 168}
}
```

`idempotency.key` 由平台生成（事件 id），不由规则配置；规则只能声明 `ttl_hours` 上限（契约约束见 §13）。

### 6.4 与 notification 的复用

| 复用 | 不复用 |
|---|---|
| L1 条件、`hit_policy`、治理字段、explain 结构 | DTO（`IntegrationRouteDecision` vs `NotificationDecision`） |
| `trigger` 动作族的 `route/notify` 词汇 | 执行链路（`change_event_dispatcher` vs 通知投递） |
| 注册表与 trace 装配 | 治理域（集成 owner ≠ 通知 owner） |

### 6.5 注册与装配清单（P1 全部改动点）

| # | 文件 | 变更 | 校验方式 |
|---|---|---|---|
| 1 | `meta/core/rule_scenarios.py` | 追加 `ScenarioSpec(scenario='integration_route', source='integration', semantic_class='decision', semantic_type='routing', legacy_rule_type='trigger', trace_policy='all', factor_keys=('event_name','object_type','connection_id'), stage='route', handler='integration', global_projection=False)`；`SOURCE_ORDER` 追加 `'integration'` | 导入即校验；`validate_catalog` 类自检 |
| 2 | `meta/core/rule_decisions.py` | 新增 `IntegrationRouteDecision`（§6.3） | 单测断言字段齐全 |
| 3 | `meta/core/rule_action_matrix.py` | **不改**（`trigger` 已允许 route/notify/hold） | 现有矩阵测试 |
| 4 | `meta/core/rule_trace_service.py` | 补 `integration_route` 的装配分支（§13.3 静默错高危点） | trace 快照测试 |
| 5 | `meta/core/rule_declaration_validator.py` | 校验 `target.connection` 非空、`failure_policy.then ∈ {route,notify,hold}`、`payload.map` 仅"路径→键" | 负例单测 |
| 6 | `meta/services/change_event_dispatcher.py` | 订阅候选 = `change_subscriptions` ∪ 规则命中的目标；投递复用既有重试/退避/限流 | 集成测试（事件→投递记录） |
| 7 | 新载体 `meta/integrations/integration_routes.yaml` | 规则声明（TBD-3） | 启动加载 + 声明校验 |
| 8 | `meta/tests/test_integration_route_*.py` | 命中/未命中/字段变更/失败策略 4 类用例 | `python d:\filework\test.py --file ...` |

### 6.6 执行链（明确机制边界）

```text
BO 保存提交
  → event_outbox 写事件（同事务）
  → change_event_worker 轮询
  → 求值 integration_route（本场景，纯函数）
  → 命中：写 delivery 记录（pending, idempotency_key=event_id）
  → change_event_dispatcher 投递
      ├─ 2xx → delivered
      ├─ 可重试 → 退避 1m/5m/15m/1h（attempts < retry_max ≤ 10）
      └─ 终态失败 → failure_policy.then（route 转人工 / notify 告警 / hold 挂起）
```

- **幂等**：`idempotency_key = event_id`，TTL 由规则 `ttl_hours` 声明（上限 168h）；
- **重试**：机制，规则不可配置退避曲线；
- **转人工**：复用 `rule_hold_service`（已有 hold 语义），不新建工单系统。

### 6.7 P1 剩余项（P1-3~P1-8）头部产品补充

把 EventBridge / n8n / Zapier / Workato / MuleSoft / Stripe 的做法逐条对照 P1 剩余任务后，
识别出 10 个缺口（G-1~G-10）。**G-1~G-7 需并入 P1**；G-8~G-10 属 P2 及以后。

| # | 缺口（我们原来的做法） | 头部做法 | 补法（落点） |
|---|---|---|---|
| G-1 | §6.6 只写"可重试→退避；终态→failure_policy"，没有定义**哪些错误可重试**，也没有重试总时限 | n8n 只重试 network / 408 / 429 / 5xx，其余 4xx 直入死信；EventBridge RetryPolicy 有 attempts 与 **最大保留 24h** | 机制层加 `RETRYABLE_STATUS = {408,429,5xx}` + `retry_max_age_hours`（默认 24，对齐 EventBridge）；规则侧仍不可配置退避（P1-7） |
| G-2 | 终态失败直接执行 failure_policy，payload 随流水丢失 | EventBridge 失败事件落 SQS DLQ；Zapier 可从历史任务重投 | 先落**死信**（delivery `status=dead`，保留 payload 与最后一次错误），再执行 `failure_action`；两者分列记录（P1-7） |
| G-3 | 幂等键写死 `event_id` | Stripe：同一逻辑变更可能产生两个 Event，需 `object.id + event.type` 复合去重；thin event 用 `snapshot_event` 作键 | 默认仍 `[event_id]`；预留 `idempotency.key_fields`（平台生成、规则不可写值）→ TBD-9 |
| G-4 | 未定义多规则同时命中时的运行期语义 | Zapier Paths 首个匹配；EventBridge 所有匹配规则并行触发 | 声明默认 `hit_policy=all`（fan-out 多目标），按 `(connection, endpoint)` 去重，排序键 `(priority, rule_key)` 保证确定性（P1-5） |
| G-5 | explain 只能解释"命中了什么"，不能解释"**为什么没发**" | Zapier Filter 不生效是头号排障痛点；notification 已有 `SUPPRESS_REASONS` | 新增闭集 `ROUTE_SKIP_REASONS = no_rule_matched / condition_false / rule_disabled / target_unresolved / duplicate_suppressed / effectivity_expired / event_schema_mismatch`，写入 explain 与试算（P1-5/P1-6） |
| G-6 | 声明校验只在加载时做 | EventBridge TestEventPattern / Sandbox 发布前验证；Anypoint Governance 在生命周期校验 | 同一校验器同时被"发布/启用"与"启动加载"调用，单真源（P1-3）；试算支持外部样例事件（P1-8） |
| G-7 | `/simulate` 与"重投"混为一谈（都重新求值） | Zapier replay 明确**不重放** Filter/Paths，只重投失败动作 | 拆成两个入口：`/simulate`（dry-run 求值、不写 delivery）与 `/replay`（复用已存 decision+payload，不重新求值，带 `retry_of` 关联）（P1-8） |
| G-8 | 载体热更新语义未定义 | MuleSoft 集中映射库：集中版本化、激活即全流程生效、无需重部署 | 载体 reload = 全量替换 + 版本号原子切换，校验失败保留旧版本；规则可钉 `event_schema_version`，不匹配时 skip 并给 `event_schema_mismatch`（P2） |
| G-9 | `payload.map` 源路径取不到值时行为未定 | MuleSoft REST Validator / DataWeave 映射缺失即抛错，不产出半成品报文 | 缺键 → 该规则判定 `mapping_incomplete`，按终态失败处理，**不投递部分报文**（P1-3 校验 + P1-5 求值） |
| G-10 | 转换需求可能诱使把规则语言做成第二套脚本引擎 | EventBridge input transformer 只做 JSON 路径重写；n8n 的 Code 节点属代码资产 | 不新增任何表达式/函数；确需转换时声明 `handler: adapter/<name>`（受版本管理的代码资产），P1 不做 |

**明确不采纳**：

- 每个 target 独立配置重试曲线（EventBridge 允许，但我们统一由机制固定，避免规则层出现"运维参数"）；
- 新建熔断器 / 排队系统（现有 `change_event_dispatcher` 的退避 + 限流已够；熔断留作运维平台 P3 观测项）；
- Zapier Paths 式多分支编排（本场景是"单次事件 → 目标集合"，分支属于工作流引擎的职责）。

### 6.8 路由真源边界（A 方案，2026-11-18 决策）

**事实**：`change_subscriptions`（`user_id` / `object_type` / `event_types` / `filter_condition` / `channel` / `webhook_url` / `connection_id` / `webhook_secret`）+ `change_event_dispatcher` 已在运行，字段上已能表达"事件 → 渠道目标"。规则若再声明一份目标，就是第二真源。

**决策（A：分层，不合并）**

| 归属 | 回答的问题 | 关键约束 |
|---|---|---|
| `change_subscriptions` | "**我这个人**要收什么" | `user_id` 必填；站内 / 邮件 / 短信 / 用户自带 webhook；属用户数据 |
| `integration_route` 规则 | "这个事件要送给**哪个外部系统**" | target 只能引用 `integration_connection`；URL / 密钥 / 收件人的唯一真源在连接元数据 |
| `notification` 场景 | "这个事件要**通知哪个人**" | 收件人解析 + 站内/邮件；与 integration_route 分工为"通知人" vs "送给系统" |

**去重与优先级（必须确定性）**

1. 同一 `(connection_id, event_name)` 同时被规则与订阅命中 → **以规则为准**，订阅侧记 `duplicate_suppressed`，不投第二次；
2. 同一事件命中多条规则 → `hit_policy=all` 扇出，按 `(connection_id, endpoint)` 去重，排序 `(priority, rule_key)`；
3. 规则禁用 / 失效 / 条件不满足时**不回退到订阅**（避免"关了还在发"）；回退只发生在规则层内部，且必须留下 skip 原因。

**不做**

- 不把订阅表迁移成规则实例（订阅是用户数据，规则是配置；迁移成本高、收益低）；
- 规则里不写 channel / URL / secret / 收件人；
- 不为 `failure_action=notify` 新建通道（走消息平台既有通道）。

**立项条件（三者任一满足才动工；否则不建第二场景）**

- 一条事件需要扇出到 ≥ 2 个系统目标；
- 需要在规则中心查看 / 试算"这个事件会发到哪"；
- 业务方需要自助调整路由而不发版。

都不满足时，最便宜方案是给 `change_subscriptions.filter_condition` 加 schema 校验，复用现有条件模型即可。

---

## 7. 场景 C：tenant（细化，scope 而非新类型）

### 7.1 结论

**不新增 `rule_type=tenant`**。租户/组织差异表达为 **scope 因子 + 覆盖层**：

```yaml
rule_key: VAL-SO-010            # 全局基础规则
scope: { object: sales_order }
...

rule_key: VAL-SO-010@t42        # 租户覆盖（同一 rule_key 的覆盖版本）
base_rule_key: VAL-SO-010
tenant_id: 42
priority: 100                   # 覆盖层优先级高于基础规则
...

rule_key: VAL-SO-010@org7       # 组织覆盖
base_rule_key: VAL-SO-010
org_id: 7
priority: 90
```

### 7.2 解析顺序（确定性）

```text
候选集 = 基础规则 + 命中的覆盖层（tenant > org > global）
→ 按 (layer, priority, effective_from) 排序
→ hit_policy=first 取第一条；unique 时若同层重叠 → 加载期报错
```

### 7.3 治理约束

| 约束 | 说明 |
|---|---|
| 覆盖必须 `base_rule_key` | 禁止孤儿覆盖，避免规则库按租户碎片化 |
| 覆盖不可放宽安全类规则 | `permission` / 状态机守卫 / 租户隔离相关规则禁止租户覆盖（加载期报错） |
| 覆盖不可新增动作 | 动作集合继承基础规则，只能调条件与参数 |
| 停用语义 | 停用进入下一层，而不是"全部失效"（显式 `enabled=false` 需带 `fallback: inherit`） |

### 7.4 不承载

- `TENANT_SCOPED_TABLES`、`TENANT_ENFORCE_ENABLED`、SQL 改写：**机制，永远不进规则**；
- 配额阈值：静态配置；超限后的"阻断/提醒"才可用规则表达。

### 7.5 实现路径

| # | 位置 | 变更 |
|---|---|---|
| 1 | `ScenarioSpec.factor_keys` | 现有 8 个场景逐个评估是否加入 `tenant_id`（validation / approval / state_transition 优先） |
| 2 | `rule_declaration_validator.py` | 新字段 `base_rule_key` / `tenant_id` / `org_id`；校验 base 存在、动作集合 ⊆ base、安全类场景禁覆盖 |
| 3 | `rule_dispatcher.py` | 解析顺序：`layer(tenant=2, org=1, global=0)` → `priority` → `effective_from`，`first` 取首条 |
| 4 | `rule_trace_service.py` | trace 输出 `layer` 与 `overridden_by`，便于回答"为什么这条没生效" |
| 5 | `rule_center_api` 列表接口 | 支持 `layer` 过滤；覆盖层标记 base_rule_key |

**禁止覆盖清单（加载期硬校验）**：`permission`、`state_transition` 守卫、租户隔离机制（本身不在规则库内，需防误加）。

---

## 8. 场景 D：ops_alert（细化，新增）

### 8.1 定位

回答：**指标异常时要不要告警、告给谁、多久升级**。与 notification 共用求值器与动作词表，但**独立治理域**（owner=运维），且不读业务对象字段，只读指标上下文。

| 属于本场景 | 不属于本场景 |
|---|---|
| 指标条件（阈值 + 持续时长 + 聚合口径） | 指标采集、存储、查询引擎 |
| 静默 / 维护窗口 / 抖动抑制（flap） | 探活、端口、进程、部署、回滚 |
| 告警级别与升级链 | 发布门禁（PM_GATE，属流程契约） |
| 收件人组与渠道 | 值班表维护（外部系统） |

### 8.2 声明形态

```yaml
rule_key: OPS-DB-001
type: trigger
source_tags: [ops_alert]
trigger:
  metric: db.lock_wait_p95
  condition:
    and:
      - { field: metric.value, op: ">", value: 500 }
      - { field: metric.duration, op: ">=", value: "5m" }
severity: warning                # warning | critical（映射到 notify 的告警级别）
suppression:
  flap: { window: 10m, min_breaches: 3 }
  maintenance_windows: [ "sun 02:00-04:00" ]
escalation:
  - after: 15m
    if: unacked
    then: { channel: [im], target: [role: sre_oncall] }
```

### 8.3 边界

- **不做**窗口聚合的新求值能力：`duration` / `min_breaches` 由指标侧预计算为事实（L0 派生度量），规则只读结果——避免规则求值带时间状态。
- 发布门禁、灰度、回滚一律留在脚本（机制），不进规则中心。

### 8.4 实现路径与最小 DDL

| # | 位置 | 变更 |
|---|---|---|
| 1 | `rule_scenarios.py` | 追加 `ScenarioSpec(scenario='ops_alert', source='ops', semantic_class='action', semantic_type='alert', legacy_rule_type='trigger', trace_policy='all', factor_keys=('metric','severity','org_id'), stage='alert', handler='ops', global_projection=False)` |
| 2 | 新载体 `meta/ops/alerts.yaml` | 告警规则（独立治理域，owner=运维）；`OPS-*` 消息码不并入 `message_catalog.yaml` 主类 |
| 3 | 新表 `ops_alert_state` | `(rule_key, subject, first_breach_at, last_notified_at, level, acked_at, updated_at)`；仅存状态，不存判定逻辑 |
| 4 | 指标侧 | `duration` / `min_breaches` 由指标窗口预计算为 L0 事实 |
| 5 | 升级执行 | 复用 `notification_task_bridge` 生成待办，复用 `notification_*` 渠道投递 |
| 6 | `rule_metrics.py` | 增 `ops_alert_fired_total{severity}`、`ops_alert_suppressed_total{reason}` |

**不做**：指标采集、时序存储、探活脚本、值班表（均为外部系统或机制）。

---

## 9. 条件模型扩展

### 9.1 事件上下文命名空间（新）

| 命名空间 | 可用场景 | 示例 |
|---|---|---|
| `new.* / old.*` | notification、integration_route | `new.approval_status` |
| `changed_fields` | 同上 | `contains approval_status` |
| `event.* / payload.*` | integration_route、notification(event_fired) | `event.name` |
| `actor.*` | notification | `actor.user_id` |
| `metric.*` | ops_alert | `metric.value`、`metric.duration` |

### 9.2 明确不支持（一期）

| 能力 | 原因 | 替代 |
|---|---|---|
| 窗口函数（过去 1 小时均值） | 规则求值需状态，破坏确定性与可重放 | 预计算为 L0 派生度量 |
| 跨事件序列（A 后 5 分钟无 B） | 需事件流引擎 | 调度器 + 状态表实现，规则只判当前状态 |
| 正则捕获后引用 | 表达力强但不可治理 | 受控字段映射 + 适配器代码 |

**原则**：条件语言宁可弱一点，也不要让配置逃逸成代码（A-2）。

---

## 10. 动作矩阵扩展

在既有 §9.5.3 矩阵上追加两行（动作词表不变）：

| rule_type | block | warn_ack | hold | route | notify | default | lock |
|---|:--:|:--:|:--:|:--:|:--:|:--:|:--:|
| `trigger` + `integration_route` | — | — | 可（失败挂起） | 主（转人工） | 可（告警） | — | — |
| `trigger` + `ops_alert` | — | — | — | 可 | 主 | — | — |

**不为抑制/升级新增动作**：它们是 decision 的输出字段（`suppressed` / `escalation`），不是操作语义。新增动作必须同时满足：影响操作结果、需要同步决定、无法用现有动作组合表达。

---

## 11. 治理与 explain

### 11.1 必备治理字段（四场景统一）

`rule_key / rule_type / version / effective_from / effective_to / priority / hit_policy / scope / enabled / owner / source_tags`

`integration_route` 需额外必填：`target.connection`（外键到连接注册表）、`failure_policy.then`。

### 11.2 explain 契约

```json
{"explain": [
  {"field": "event.name", "op": "=", "expected": "sales_order.confirmed", "actual": "sales_order.confirmed", "passed": true},
  {"field": "new.total_amount", "op": ">=", "expected": 100000, "actual": 86000, "passed": false}
]}
```

要求：
1. 顺序 = AST 深度优先，稳定可复现；
2. 未命中规则也要能解释（"哪条条件为 false"）；
3. 抑制场景输出 `suppress_reason`；无收件人输出 `unresolved_recipients`。

### 11.3 试算

四场景统一 `simulate(input)`：给定事件/记录快照 + 上下文，返回 decision + explain，**不产生副作用**。

---

## 12. 同步 / 异步与事务边界

| 场景 | 求值时机 | 执行时机 | 落库 |
|---|---|---|---|
| notification | 事件提交后 | 异步 | `notification_inbox` / outbox |
| integration_route | 事件提交后 | 异步 | `event_outbox` |
| ops_alert | 指标窗口闭合后 | 异步 | 告警事件表 |
| tenant 覆盖解析 | 随原场景（校验/审批） | 同步 | 与基础规则同一事务 |

**禁止**：在保存事务内求值并投递通知/HTTP（A-5）。

---

## 13. 反模式（本次新增部分）

| # | 反模式 | 具体表现 | 后果 |
|---|---|---|---|
| B-1 | 把"何时发"塞进一个条件表达式 | 用 `record_updated AND changed_fields contains x` 代替显式 trigger | 无法区分"插入/更新/事件"，解释不清 |
| B-2 | 收件人用自由表达式 | `role = 'a' or email = 'b'` | 无法静态校验、无法解析成实际用户 |
| B-3 | 频控状态进规则求值 | 规则内部计数 | 求值有副作用、不可重放、并发错 |
| B-4 | 集成映射长成 DSL | 映射里写函数/条件/循环 | 第二套脚本引擎，治理失效 |
| B-5 | 租户覆盖放宽安全规则 | 覆盖层改 `permission` 或隔离相关规则 | 数据越界 |
| B-6 | 运维告警读业务表 | 告警规则里 join 业务对象 | 耦合、性能不可控 |
| B-7 | 复用 `notify` 传集成 payload | 用通知渠道发业务报文 | 语义混淆、重试/幂等失效 |

---

## 14. 分期与验收

### 14.1 任务级拆分

**P1 integration_route（8 项，见 §6.5 / §6.7）**

| 任务 | 产物 | 测试 | 状态 |
|---|---|---|---|
| P1-1 场景注册 | `rule_scenarios.py` + `SOURCE_ORDER` | 启动自检 + `test_rule_scenarios.py` | 已完成（f5917691） |
| P1-2 Decision DTO | `rule_decisions.py::IntegrationRouteDecision` | 字段契约单测 | 已完成（f5917691） |
| P1-3 声明校验 | 三条规则 + 发布/加载共用同一校验器（G-6）+ 映射源字段必须在字段白名单（G-9） | 负例：缺 connection / 非法 failure_policy / map 带表达式 / 引用不存在字段 | 已完成（1de06e02） |
| P1-4 载体加载 | `meta/integrations/integration_routes.yaml` + loader（全量替换、原子切换） | 加载 2 条样例规则；坏文件保留旧版本 | 已完成（5653833d） |
| P1-5 求值接线 | `integration_route_evaluator` 求值 + `change_event_dispatcher` 接线；`hit_policy=all` 确定性排序（G-4，`ScenarioSpec.order_by`，F-6）；skip 原因闭集（G-5）；映射缺键即终态失败（G-9）；与订阅重叠按 §6.8 以规则为准 | 命中→delivery；重叠→`duplicate_suppressed`；未命中→skip 原因；target 去重 | 已完成 |
| P1-6 trace/explain | `rule_trace_service` 装配 integration 分支 + handler 注册表 import 期断言（F-3）；explain 含 skip 原因（G-5）；规则进入规则目录只读来源 | trace 快照（命中 / 跳过 / 字段变更 / 映射缺键）；未知 handler 报错 | 已完成 |
| P1-7 失败策略 | 可重试白名单 + `retry_max_age_hours` + 死信 `status=dead`；`failure_action` 只处理死信后的业务处置（G-1/G-2） | 4xx 直死信 / 5xx 退避 / 超龄终态 / 3 分支处置 | 已完成（极简版：`failure_action` 暂只记录，处置执行留 P2） |
| P1-8 模拟试算 | `/simulate` 支持样例事件（G-6）；`/replay` 复用 decision 不重新求值（G-7） | 3 类事件 explain 正确；replay 不改 decision | 部分完成（样例事件已接线；`/replay` 延后） |

**P2 tenant 覆盖（5 项，见 §7.5）**

| 任务 | 产物 | 测试 |
|---|---|---|
| P2-1 scope 因子 | `ScenarioSpec.factor_keys` 增 `tenant_id` | 按租户命中不同规则 |
| P2-2 覆盖解析 | `rule_dispatcher` 分层排序 | 顺序/优先级/生效期 3 用例 |
| P2-3 覆盖校验 | 禁放宽、动作子集 | 负例 2 条 |
| P2-4 trace | `layer` / `overridden_by` | 快照 |
| P2-5 列表过滤 | `rule_center_api?layer=` | API 用例 |

**P3 ops_alert（6 项，见 §8.4）**

| 任务 | 产物 | 测试 |
|---|---|---|
| P3-1 场景注册 | `rule_scenarios.py` + `SOURCE_ORDER` | 自检 |
| P3-2 载体与加载 | `meta/ops/alerts.yaml` | 样例加载 |
| P3-3 状态表 | `ops_alert_state` 迁移 | 迁移 + CRUD |
| P3-4 抑制 | flap / 维护窗口 | 4 用例 |
| P3-5 升级 | 单级升级 + 待办 | 15 分钟未确认 → 升级 |
| P3-6 指标 | `ops_alert_*` 计数器 | 指标打点断言 |

### 14.2 观测指标

| 指标 | 标签 | 用途 |
|---|---|---|
| `rule_evaluated_total` | scenario | 各场景求值量 |
| `rule_matched_total` | scenario, rule_key | 命中分布 |
| `notification_suppressed_total` | reason | 抑制归因（扩展 3 个 reason） |
| `integration_route_matched_total` | connection, result | 出站路由效果 |
| `ops_alert_fired_total` | severity | 告警量 |
| `rule_eval_duration_ms` | scenario | 性能预算：P95 < 20ms |

### 14.3 验收命令

```powershell
python d:\filework\test.py --file meta/tests/test_integration_route.py
python d:\filework\test.py --file meta/tests/test_rule_tenant_override.py
python d:\filework\test.py --file meta/tests/test_ops_alert.py
python -m meta.core.message_catalog --check
```

### 14.4 共同验收（每期）

1. 动作矩阵校验通过（无新增动作词）；
2. 治理字段齐全，缺字段加载即报错；
3. `simulate` 无副作用（同一输入重复调用结果一致）；
4. 异步执行不出现在保存事务内；
5. 新场景进入 `rule_trace` 且有快照测试（防 §13.3 静默错）。

### 14.5 价值排序与裁剪（2026-11-18）

判据：价值 =（故障损失 × 发生概率 × 发现时长）÷（实现成本 + 长期维护成本）。"只防一次"的检查价值低，"持续防每次配置"的价值高。

| 项 | 价值 | 处置 | 理由 |
|---|---|---|---|
| P1-3 声明校验 / F-2 / F-4 | 高 | 做 | 配置即代码，加载期拦截是唯一低成本防线；AI 写配置更易拼错 |
| F-3 handler 注册表断言 | 高 | 做 | ~10 行；已两次出现"元数据登记了、代码没实现" |
| P1-4 载体加载 | 必要 | 做 | 后续所有项的前提 |
| P1-5 求值 | 必要 | 做（先落 §6.8 边界） | 核心；不定边界就会与订阅双投 |
| P1-7 失败策略 | 中高 | 极简版（已完成） | 4xx→dead、5xx→退避、超龄→dead；不建独立死信表；`failure_action` 执行留 P2 |
| P1-6 trace | 中 | 轻量版 | 只把 `decision + skip_reason` 落 delivery/explain，不接全量 trace 节点 |
| F-6 order_by | 中 | 顺手 | 3 行；仅多规则命中时有意义 |
| P1-8 试算 | 中低 | 部分（已完成） | `/simulate` 已支持样例事件；`/replay` 等真实运维诉求再做 |
| F-5 yaml 清单双写 | 低 | 延后 P2 | 已有启动等式校验兜底，收益只是"少改一处" |
| F-8 租户身份 | 低 | 延后 P2 | 租户尚未实现，不给不存在的场景写代码 |

**裁剪结论**：F-2 / F-3 / F-4 + P1-3/4/5/7 极简 + trace 轻量，覆盖约 80% 真实风险；`/replay`、独立死信表、全量 trace、F-5、F-8 全部延后。

---

## 15. 待拍板

| ID | 问题 | 建议 |
|---|---|---|
| TBD-1 | 收件人解析器是否允许 `external`（外部邮箱/群） | 允许，但必须绑定连接与地址字段，且默认关闭 |
| TBD-2 | 升级链是否支持多级 | 一期单级；多级随调度器能力再开 |
| TBD-3 | `integration_route` 载体：BO YAML 还是独立 `integration_routes.yaml` | 独立文件（跨对象、独立治理域） |
| TBD-4 | tenant 覆盖层是否需要独立审批流 | 需要；覆盖属高风险变更，走 approval 场景 |
| TBD-5 | `ops_alert` 是否与 notification 共用消息目录 | 不共用；告警 code 单独分类（`OPS-*`） |
| TBD-6 | `integration_route.payload.map` 是否允许携带 PII 字段 | 默认拒绝；需在连接注册表声明 `pii_allowlist` 才放行 |
| TBD-7 | 两个新场景是否进入规则中心 UI（而非仅 YAML） | P1/P3 先只读展示；写入口等审计与审批就绪再开 |
| TBD-8 | tenant 覆盖层的审批走哪条流 | 复用 `approval` 场景，`rule_type=approval` 的 target 为规则变更单 |
| TBD-9 | 幂等键是否支持复合字段（`object_id + event_name`） | 默认 `event_id`；需要时由平台生成复合键，规则不可自定义取值（G-3） |
| TBD-10 | 死信留存形态：delivery `status=dead` 还是独立死信表 | 先用 delivery 状态位（已有 payload 与错误列则不建表）；量级超阈值再拆表（G-2） |
| TBD-11 | `event_schema_version` 钉住是否强制 | P1 只做 `event_schema_mismatch` skip 原因与告警；强制拦截留到 P2 载体版本化（G-8） |

---

## 16. 单一事实与元数据驱动审计（2026-11-18）

判据（用于判定"是否真的单一事实"）：

- **单一事实**：同一语义只声明一次，其余位置只能引用或派生。增删一处而另一处无需同步修改；若必须同步修改，即为双写。
- **元数据驱动**：行为由声明决定，代码只解释声明；声明了却没有实现时，必须在启动期报错，不得静默回落。

### 16.1 已符合（保留为范式）

| 事实 | 唯一声明处 | 派生 / 校验 |
|---|---|---|
| 规则来源清单 | `rule_scenarios.SCENARIOS` | `rule_keys.RULE_SOURCES`、`SOURCES`、`NOT_INSTRUMENTED_SOURCES` 全部派生；P1-1 未改 `rule_keys` 即生效 |
| 动作词表 | `rule_action_matrix.RULE_ACTIONS` | `allowed_actions()` / `validate_action()` |
| 场景 + 因子轴 | `SCENARIOS` | `SCENARIO_FACTOR_KEYS`、`TRACE_SCENARIO_HANDLERS`、`TRACE_STAGES`、`DIMENSION_FIELDS` |
| 逻辑来源 → 物理载体 | `SOURCE_CARRIERS` | `validate_registry()` 校验载体存在且已接 trace；notification 规则只有一条记录（`source_tags` 过滤，不复制） |
| 判定类别 | `DECISION_KINDS` | 视图 yaml 的 `decisions` / `trace.kinds` 与之双向校验（`_validate_view_config`） |
| 表结构 | schema YAML | `sync_schema --check` 快照比对 |
| 消息文案 | `message_catalog.yaml` | `--check` + 前端按 code 渲染 |

### 16.2 违规与修法

| # | 违规（反模式） | 证据 | 修法 | 归属 |
|---|---|---|---|---|
| F-1 | **动作词表被复制**：`FAILURE_ACTIONS` 手写 `{route, notify, hold}`；`ACTION_WORDS` 也复制了 7 词表 | `rule_decisions.py`（本次 P1-2 引入；`ACTION_WORDS` 为旧债） | 两处均改为从 `rule_action_matrix` 派生：`FAILURE_ACTIONS = allowed_actions('trigger') - {default}`，`ACTION_WORDS = frozenset(RULE_ACTIONS)`。矩阵原本缺 `hold` @ trigger（所以旧代码只能复制集合绕开），已在 `RULE_ACTION_MATRIX` 补齐 | **已完成** |
| F-2 | **事件名 / 字段路径是自由字符串**：规则可写元数据中不存在的 `event_name`、`payload.map` 源路径 | §6.2 样例；G-9 只覆盖映射缺键，不覆盖拼写 | P1-3 校验：`event_name` ∈ 事件目录（BO trigger/订阅声明），`map` 源路径 ∈ 该对象字段路径白名单（含 `new.` / `old.` 前缀语义）；否则加载期即报错，而不是等 G-5 事后解释 | **P1-3** |
| F-3 | **handler 静默回落**：元数据声明 `handler=X`，代码无 X 分支时落到 `_doc_flow` | `rule_trace_service.py` L418-438（含"已知坑"注释） | 改为 `_HANDLERS: Dict[str, Callable]` 注册表；import 时断言 `TRACE_SCENARIO_HANDLERS.values() ⊆ _HANDLERS`，缺失即启动失败。P1-6 加 integration handler 时一并做 | **P1-6** |
| F-4 | **校验器与场景注册表脱节**：10 个 `validate_*` 按规则类型手写聚合，无 scenario 维度；"场景已登记但无校验器"无法自检 | `rule_declaration_validator.validate_all()` L556-584 | 加 `SCENARIO_VALIDATORS: Dict[str, Callable]`，`validate_all()` 遍历 `SCENARIOS` 并按注册表调度；断言 instrumented / configurable 场景必须有校验器（旧函数原样挂载，不改逻辑） | **P1-3** |
| F-5 | **展示清单双写**：`rule_center_view.yaml` 的 sources(11)/scenarios(8)/stages(9) 与 registry 各写一份，靠启动等式校验防漂移 | yaml L19-41 / L246 / L258-267 + `_validate_view_config` | 目标态：yaml 只做 `id → label` 覆盖表，清单由 registry 派生（缺 label 回落 id，yaml 已有该约定）。P1 暂不动，避免改造期引入展示回归；P2 载体扩张时收敛 | P2 |
| F-6 | **命中顺序是口头约定**：`hit_policy=all` 的排序键（priority, rule_key）未进入元数据 | `ScenarioSpec` 字段无 `order_by` | `ScenarioSpec` 增 `order_by`（默认 `('priority', 'rule_key')`），求值与 trace 都从声明取，不各写一份排序 | **P1-5** |
| F-7 | **机制参数可能被误暴露**：重试白名单 / 最大重试时长属机制常量 | §6.7 G-1 | 明确定义为模块常量或连接级配置，**不进** `rule_center_view` 的规则字段；规则层只允许 `failure_action`（业务处置） | **P1-7** |
| F-8 | **租户维度会打破 rule_key 唯一性**：同 `rule_key` 在不同层/租户有不同覆盖 | §7 / TBD | 唯一身份定为 `(rule_key, layer, tenant_id)`，`rule_key` 仍是规则自身身份；列表与 explain 必须同时呈现三要素，否则"同 key 不同值"无法解释 | P2（P1 只登记字段） |

### 16.3 对 P1 的净增量

- P1-2：`FAILURE_ACTIONS` 改为派生（F-1），补一条"新增动作词表必须经 `rule_action_matrix`"的契约测试。
- P1-3：校验器加事件名 / 字段路径的元数据校验（F-2），并接入 `SCENARIO_VALIDATORS` 覆盖断言（F-4）。
- P1-5：`ScenarioSpec.order_by` 驱动排序（F-6）。
- P1-6：handler 注册表 + 启动断言（F-3）。
- P1-7：机制常量与规则字段的边界写进 DDL / 视图契约（F-7）。

## 17. 来源

- [Output Management via BRF+（SAP 输出确定）](https://learning.scmgurus.com/wp-content/uploads/2024/07/Output-Management-via-BRF-1.pdf)
- [ServiceNow: When to Send（通知触发源）](https://devportaldocs.service-now.com/dev.do#!/learn/courses/orlando/app_store_learnv2_automatingapps_orlando_automating_application_logic/app_store_learnv2_automatingapps_orlando_notifications/app_store_learnv2_automatingapps_orlando_when_to_send)
- [Workday: Advanced Business Process Configurations（条件规则四类）](https://doc.workday.com/workday-education/en-us/course-manuals/hcm-core-supplemental-for-administrators/advanced-business-process-configurations.html)
- [Workday: Condition Rules to Route Business Processes](https://doc.workday.com/admin-guide/en-us/education-and-government/grants-management/award-spending/example--set-up-expense-report-business-process-co.html)
- [Camunda DMN（hit policy）](https://camunda.com/dmn/)
- [DMN 1.2 Decision Table hit policy 定义](https://issues.omg.org/secure/attachment/13905/DMN12-97.pdf)
- [ServiceNow Notification 配置示例（条件/收件人）](https://www.servicenow.com/community/developer-forum/creating-and-configuring-notifications/m-p/3058742)

### 16.1 P1 剩余项补充调研（2026-11-18）

- [Amazon EventBridge: Retry policies and dead-letter queues](https://docs.aws.amazon.com/eventbridge/latest/userguide/eb-custom-bus-retry.html)
- [Amazon EventBridge: TestEventPattern API](https://docs.aws.amazon.com/eventbridge/latest/APIReference/API_TestEventPattern.html)
- [Amazon EventBridge: 创建规则（重试次数/最大保留/DLQ）](https://docs.aws.amazon.com/eventbridge/latest/userguide/eb-create-rule-wizard.html)
- [n8n: Error handling（retryOnFail / error workflow / execution 记录）](https://docs.n8n.io/flow-logic/error-handling/)
- [n8n: 指数退避 + DLQ 模板（仅重试 408/429/5xx）](https://n8n.io/workflows/21136-retry-webhook-deliveries-with-exponential-backoff-and-a-dead-letter-queue-webhook/)
- [Zapier: Replay Zap runs（Filter/Paths 不重放）](https://help.zapier.com/hc/en-us/articles/19220226086797-What-is-replay)
- [Zapier: Use as test record（历史运行当样例）](https://community.zapier.com/how-do-i-3/how-to-pull-useful-test-records-in-zapier-52361)
- [Workato: On Error 块 / Monitor 块自动重试（最多 3 次）](https://docs.workato.com/en/recipes/steps/steps-faqs.html)
- [Workato: 运行时错误分类与 RecipeOps](https://docs.workato.com/en/recipes/run-time-errors/internal-upstream-errors)
- [MuleSoft: Anypoint API Governance](https://docs.devx.mulesoft.com/api-governance/)
- [MuleSoft: 集中映射库（DataWeave 版本化、激活即生效）](https://blogs.mulesoft.com/news/anypoint-partner-manager-centralized-mapping-optimized-payloads-ai-insights/)
- [Stripe: Webhooks 重复事件处理与签名时间戳](https://docs.stripe.com/webhooks)
- [Stripe: snapshot → thin events 的幂等键迁移](https://docs.stripe.com/webhooks/migrate-snapshot-to-thin-events)
