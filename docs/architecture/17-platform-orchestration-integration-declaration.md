# 平台层声明化：编排协同与集成

> 版本：v1.2（2026-11-22，单一事实源修正）
> 状态：分析 + 建议（未排期）
> 变更：v1.1 新增 §6 二次对标；v1.2 按 SSOT 审视修正 §4（平台已有 `seeds:` / `bo_completeness`，不再新建要素清单机制）
> 关联：
> - `docs/architecture/16-platform-layering-and-domain-partition.md`（分层模型）
> - `docs/specs/spec-platform-layering-2026-11-22.md`（依赖守卫，P0）
> - `docs/specs/research-platform-modeling-head-products-2026-11-21.md`（22 平台建模研究）
> - `docs/specs/spec-platform-case-2026-11-19/spec-k9-service-case-draft.md`（case 定位）
>
> 核心问题：平台层的三个子层（元模型/运行时、编排协同、集成）中，哪些能力可以进一步「面向元数据模型」，使新 BO、新流程、新集成只写声明、少写代码且不遗漏要素。

---

## 0. 结论摘要

1. **平台层实际不是三层，而是「一个声明底座 + 两个消费面」**：L1/L2 提供可被引用的元数据与执行原语；编排协同（C1）与集成（C2）都应只做「引用 + 解释」，不复制业务定义。
2. 三个子层的声明化成熟度差异很大：
   - 元模型与运行时：**较成熟**，`defaults / validations / guards / actions / states / doc_flow` 已有加载期校验；
   - 编排协同：**半声明化**，`workflow` 定义存在数据库版本表、审批声明在对象 `approval` 块、`case` 是平台对象，但 `workflow / approval / notification` 三段**没有进入加载期校验**；
   - 集成：**对象化而非声明化**，连接/凭据/订阅是业务对象（数据行），字段映射与触发逻辑仍以代码为主。
3. 面向未来的薄开发，关键不是「再造一层」，而是三件事：
   - **引用而非复制**：编排/集成只允许引用 `object_type / field / action / state / doc_flow pool`；
   - **加载期 fail-closed**：声明中的引用必须存在，缺依赖在保存/发布时失败，而非运行期；
   - **要素清单化**：每个 BO 必须通过「平台要素完整性」检查，才能发布（防遗漏）。
4. 建议先补 **校验** 而不是补 **引擎**：把 `approval / workflow / notification / integration` 纳入 declaration gate 的引用校验，收益最高、风险最低。

---

## 1. 三个子层的现状拆解

| 子层 | 现有承载 | 定义存哪里 | 加载期校验 | 成熟度 |
|---|---|---|---|---|
| **元模型与通用运行时**（L1/L2） | `yaml_loader / models / declaration_schema / defaults_resolver / record_validations / guard_registry / bo_framework` | YAML（`meta/schemas/*.yaml`） | 有：`fields`、`actions`、`states(+guards)`、`guards`、`defaults`、`validations`、`doc_flow(pools)` | **M3 声明+校验** |
| **编排协同**（C1） | `workflow.yaml / workflow_run.yaml`、`doc_flow_service`、`subflow_engine / subflow_template_store`、`approval_task_service / approval_policy_admin_service`、`notification_rule_service / notification_template_service / notification_inbox_service / notification_task_bridge`、`change_event_dispatcher / change_event_worker / change_event_archive`、`case_service / case_intake / case_action_policy / case_hold_bridge / case_overdue_scanner / case_remediation_task` | 混合：workflow 定义 = DB 版本表；审批 = 对象内 `approval` 块 + 策略服务；通知规则/模板 = DB 对象；事件订阅 = `change_subscription` 对象；case = 平台对象 | **无**（`workflow / approval / notification` 段不在 `declaration_schema` 的校验键内） | **M1–M2** |
| **集成**（C2） | `integration_connection.yaml / integration_credential_service / change_subscription.yaml / notification_delivery.yaml`、导入导出 | 连接与凭据引用 = 业务对象；订阅 = 业务对象；字段映射/触发/重试 = 代码 | **无** | **M1** |

> 成熟度标尺：M0 硬编码 → M1 数据库配置 → M2 YAML/对象声明但无加载校验 → M3 声明 + 加载期校验 → M4 声明 + 模拟/版本/迁移。

---

## 2. 编排协同层：哪些应面向元数据

### 2.1 判断原则

编排层只应回答三个问题，且三个问题的答案都必须「引用」元模型：

| 问题 | 应引用 | 不应内联 |
|---|---|---|
| 流程作用在什么对象上？ | `object_type` + 字段 id | 直接写表名/列名 |
| 每一步做什么？ | `actions` 声明中的动作 id | 在流程里写业务分支判断 |
| 什么时候允许/阻断？ | `states.guards` / `guards` 声明 | 在引擎里 `if 对象 == 'receipt'` |

**判据**：编排引擎源码中不允许出现业务对象名。出现即为编排层职责越界。

### 2.2 能力逐项评估

| 能力 | 现状 | 面向元数据的改造 | 价值 |
|---|---|---|---|
| `doc_flow` 单据流 | 池声明在对象 YAML，`declaration_schema` 已校验 `pools / require_resolved_refs` | 保持；补「池引用对象/字段存在性」校验 | 高（已是差异化） |
| `workflow` 定义 | DB 版本表（`workflows` + 节点/边行），可版本化但不可 diff/review | 声明为 YAML（源）→ 发布时物化为版本表（运行时）；发布期校验引用 | 高 |
| `workflow_run` | 运行实例表 | 不动（运行时事实） | — |
| 审批 `approval` | 对象内 `approval` 块 + `approval_policy_admin_service` | 纳入 declaration gate：审批角色/动作/阈值必须引用存在的权限与动作 | 高 |
| 通知规则/模板 | DB 对象 + `notification_*_service` | 规则条件改为引用 `guards` 谓词原子；模板变量引用字段 id | 中 |
| 事件 | `change_event_dispatcher / worker / archive`；订阅在 `change_subscription` 对象 | 事件类型声明化（事件名 + payload 字段清单），订阅只引用事件名 | 中高 |
| `case` | 平台对象（`case / case_action / case_links`），审批声明在 `case_action.approval` | 保持对象化；把「case 类型 → 允许动作 → 审批」做成声明校验 | 中 |
| `subflow` | `subflow_engine / subflow_template_store / subflow_metrics` | 模板引用 workflow 定义；不复制节点 | 中 |

### 2.3 编排层的目标形态

```
对象 YAML（声明）
  ├── states / actions / guards        ← 已有校验
  ├── doc_flow.pools                   ← 已有校验
  ├── approval                         ← 待纳入校验（角色/动作/阈值引用）
  └── events[]（建议新增）             ← 事件名 + payload 字段，供订阅引用

workflow 声明（YAML，源） ──发布──► workflows / 节点 / 边（DB，运行时）
                                    └── 发布期校验：引用的 object/action/state 必须存在

订阅（change_subscription）只引用 events 名 + 通道 + connection_id
```

---

## 3. 集成层：从「对象配置」到「三段式声明」

### 3.1 现状

- `integration_connection.yaml`：外部系统连接（渠道、方向、端点、认证引用），密钥只存引用 → 方向正确。
- `integration_credential_service`：凭据解析，避免明文入库。
- `change_subscription.yaml`：事件类型 + 通道 + `webhook_url` + `connection_id` → 订阅已对象化。
- `notification_delivery.yaml`：`事件 × 订阅 × 通道` 的投递事实与重试状态机。
- 缺口：**字段映射、触发条件、重试/补偿语义**仍在代码里；没有加载期校验。

### 3.2 建议的三段式声明

| 段 | 声明内容 | 运行时职责 | 现状 |
|---|---|---|---|
| **connection** | 渠道、端点、认证引用、超时/限流 | 建立连接、解析 secret | 已有对象 |
| **mapping** | 本地对象/字段 ↔ 外部字段，必填/转换 | 序列化与转换 | **复用既有**：doc_flow 映射链（`field_map` / `transform` / `lookup_ref`）+ 连接上的 `mapping_ref` / `mapping_version`；**不新建对象** |
| **subscription** | 事件名 + 过滤条件（引用 guards 谓词）+ 目标 connection + 重试策略 | 匹配、投递、重试 | 部分有（订阅对象），条件仍偏代码 |

**约束**：
- 凭据只允许写 `credential_ref`，禁止任何密钥字面量进 YAML（可在 gate 中做正则扫描）；
- 事件名必须引用已声明的事件（否则加载期 ERROR）；
- 映射字段必须存在于对象声明（否则 ERROR）。

### 3.3 不建议做的

- 不在 YAML 里写脚本/表达式做数据转换（会退化成「配置里的代码」，比代码更难测）；
- 不为每种外部系统预置专用 schema（用通用 connection + mapping）。

---

## 4. 「新 BO 不遗漏平台要素」的机制

### 4.1 平台要素清单（14 项）

| # | 要素 | 声明位置 | 当前是否强制 |
|---|---|---|---|
| 1 | 标识/表名/主键 | `id / table_name / fields` | 是 |
| 2 | 字段与类型 | `fields` | 是 |
| 3 | 默认值 | `defaults` | 是（有校验） |
| 4 | 字段校验 | `validations` | 是（有校验） |
| 5 | 动作 | `actions` | 是（`check_actions`） |
| 6 | 状态与守卫 | `states` / `guards` | 是 |
| 7 | 单据流池 | `doc_flow.pools` | 是 |
| 8 | 审批 | `approval`（结构）+ `seeds.approval`（策略种子） | 部分：`bo_completeness` 仅 WARN，未校验动作/角色引用 |
| 9 | 编号规则 | `seeds.numbering` + `document.number_field` | 是（`seed_declaration` 比对） |
| 10 | 权限/授权 | `authorization` + `seeds.permissions` | 是（`seed_declaration` 比对） |
| 11 | 视图/菜单 | 视图配置 + `seeds.menus` | 是（`seed_declaration` 比对） |
| 12 | 审计 | 框架自动 | 是（隐式） |
| 13 | 事件 | 建议新增 `events[]` | **否** |
| 14 | 集成映射 | 复用 doc_flow 映射链（不新建对象） | 是（缺 `mapping_ref` / `mapping_version`） |

### 4.2 完整性检查（防遗漏的关键）

不是写一份 checklist 文档，而是让**加载期计算「该对象应有哪些要素」**：

| 触发条件 | 必须存在 | 级别 |
|---|---|---|
| 有 `states` | 每个状态的可用 `actions`；状态流转守卫 | ERROR |
| 有 `doc_flow.pools` | 池引用的对象与数量字段存在 | ERROR |
| 有 `approval` | 审批角色存在、动作在 `actions` 中 | ERROR |
| 有外部 `connection` | `credential_ref` 存在且非明文 | ERROR |
| 字段带 `required` | 对应 `validations` 或 UI 必填 | WARNING |
| 对象进通用 CRUD | `authorization` 声明 | WARNING |
| 声明了事件 | payload 字段存在 | ERROR |

落地方式：**不新建机制**。平台已有 `meta/core/bo_completeness.py`（ERROR/WARN + 核对真实库）与 `meta/core/seed_declaration.py`（对象 YAML `seeds:` 声明 vs 库，只读比对），应扩展这两者，并由统一入口 `platform_check.py` 组合，避免出现第三套「要素清单」。与头部产品（金蝶苍穹 error/warning、Odoo ParseError、Power 缺依赖拒装）一致。

### 4.3 新 BO 的「薄开发」边界

允许写 Python 的只有 3 类注册点：

1. **resolver**：来源算法（如 `shipment_from_order`）；
2. **guard**：需要查库的判断（如法人一致）；
3. **handler**：外部副作用（过账、发消息）。

出现第 4 类（在 API/服务里为单个对象写分支）即视为平台缺口，应补声明能力而不是继续写代码。

---

## 5. 路线建议（按价值/成本排序）

| 优先级 | 动作 | 状态（2026-11-22 核实） |
|---|---|---|
| P0 | 扩 declaration gate：引用存在性校验 + error/warning 分级 + 豁免留痕 | **已完成**：豁免留痕、订阅事件词表、明文密钥扫描、种子棘轮；**审批块引用校验**（`table` / `amount_fields` / `title_field` / `decision_actions` / `context_object`）已接入。`workflow` 定义在 DB 运行数据中，不做静态引用校验 |
| P1 | `workflow` 改为「YAML 声明为源」 | **降为可选**：版本化、发布期结构校验、运行固定版本已具备；YAML 源无真实诉求 |
| P2 | 集成 `mapping` 段/对象 + `events[]` 声明 + 凭据明文扫描 | **已收敛**：映射复用 doc_flow 链（不建对象），`events[]` 由既有词表校验替代，明文密钥扫描已完成 |
| P3 | `new_bo.py` + `bo_completeness` 输出「平台要素清单 + TODO」 | **未做**（仍有效） |
| P4 | 编排/集成模拟（复用 `rule_simulate_service`） | **未做** |

> 不建议：重写编排引擎、统一事件总线、把所有 workflow 立即迁 YAML。这些都是「为架构而架构」，当期收益低。

---

## 6. 二次对标：遗漏的要素与补充

> 第一轮回答的是「定义在哪里、谁校验」；第二轮针对 Camunda / Temporal / CMMN / Pega / iPaaS / ArchUnit 复核，发现漏的主要是**运行语义**：版本迁移、投递可靠性、案例裁量、契约标准、豁免留痕。这些不补，声明再完整也会在运行期分叉。

### 6.1 遗漏清单

| # | 要素 | 行业机制（来源） | 我们的缺口 | 补充方式 | 优先级 |
|---|---|---|---|---|---|
| 1 | 案例语义 | CMMN 1.1：case file / milestone / discretionary task / sentry（多事件组合的 entry/exit 条件） | 只有 `cases + case_actions + case_links`，无「目标」与「多事件触发」 | case 声明增加 `milestones`、`sentries`、`discretionary_actions`；case file 继续用 `case_links` 聚合 | P2 |
| 2 | 阶段模型 | Pega case lifecycle：stages → steps，含 alternate stage | `states` 是单维状态机，无粗粒度阶段与回退 | 在 `states` 之上加可选 `stages`，状态归属 stage | P3 |
| 3 | 在途实例迁移 | Camunda process instance migration（含 element mapping）；Temporal patching / worker versioning | 只做了版本化，未定义旧实例怎么办 | workflow 声明 `on_version_change: continue \| migrate \| terminate`；`migrate` 必须给节点映射；发布期强制选择 | P1 |
| 4 | 投递语义 | transactional outbox、inbox 去重、幂等键、DLQ、at-least-once（Kafka/AWS） | `change_subscription` / `notification_delivery` 无投递语义字段 | 订阅增加 `delivery: {mode, idempotency_key, max_attempts, dlq_after}`；引擎落 outbox/inbox | P1 |
| 5 | 补偿 | Saga orchestration + semantic lock | `reversal_primitives` 是逆向原语，但未与流程失败绑定 | workflow 节点声明 `compensation: <action_id>`，失败按逆序执行 | P2 |
| 6 | 事件契约 | CloudEvents 属性 + AsyncAPI message schema | 已有全局词表 `change_event_types.py`；缺口是订阅不校验、payload 无契约 | 订阅校验词表；按需 `event_payload` 裁剪；CloudEvents 属性在投递层生成 | P1 |
| 7 | 集成安全 | Stripe 式 HMAC+timestamp 防重放；Vault 动态凭据/轮换 | 只有 `credential_ref` | connection 声明 `signature` 与 `rotation_days`；gate 扫描明文密钥 | P1 |
| 8 | 豁免留痕 | Pega Enhanced Guardrails：warning 分级 + justification 留痕 | 白名单只有 reason/expires | 增加 `approved_by` + `justification`；缺失不允许豁免 | P0 |
| 9 | 发布前 check-only | Salesforce `checkOnly`；`pac solution check` | 只有本地 gate | `declaration_gate --check`（不落库）供 CI 与发布流水线使用 | P0 |
| 10 | 基线自动收缩 | ArchUnit `FreezingArchRule` + ViolationStore | 基线要手工下调 | 棘轮测试在实际值 < 基线时自动写回基线，只降不升 | P0 |

### 6.2 三条新增设计约束

1. **运行语义必须可声明**：版本变更策略、投递语义、补偿动作，三者缺一即为「半个编排」。
2. **契约先于实现**：事件先有 CloudEvents 属性与 schema，再谈订阅；否则订阅的只是一个字符串。
3. **豁免必须留痕**：任何 gate 豁免都要 justification + 批准人，否则白名单会变成永久债。

### 6.3 补充后的优先级

| 批次 | 内容 | 成本 | 说明 |
|---|---|---|---|
| P0 | #8 豁免留痕、#9 check-only、#10 基线自动收缩 | 低 | 都在 gate 侧，不碰运行时 |
| P1 | #3 版本迁移、#4 投递语义、#6 事件契约、#7 集成安全 | 中 | 运行语义与契约，需改引擎/表 |
| P2 | #1 案例语义、#5 补偿 | 中高 | 涉及 case 与流程执行 |
| P3 | #2 阶段模型 | 中 | 可先用 `states` 近似，不急于引入 |

> 本节不推翻 §5 的第一轮路线，只在其上增加 P1/P2 项。

---

## 7. 已研究结论（原待确认项）

1. **事件契约**：不新增 `events[]` 目录；`change_event_types.py` 已是全局唯一词表，订阅改为词表校验，payload 默认全字段、按需 `event_payload` 裁剪。
2. **审批阈值**：`control_parameters.*_approval_threshold`（要不要审）与 `approval_policy.steps.min/max_amount`（几级审）是两类事实，非重复；加一致性校验。
3. **outbox 同事务**：`datasource.transaction()` 已具备，`action_executor` 写路径已使用，P1-2 可落地。
4. **Case 生命周期**：status 固定在内核、stages 来自 `case_types`（待 seeds 化）、审批来自 policy；`case.yaml` 只声明字段。

> 详细实现与验收见 `docs/specs/spec-platform-orchestration-integration-2026-11-22.md` §7。
