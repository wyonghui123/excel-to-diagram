# 研究：共享服务中心（SSC）的对象模型

> 范围：服务目录 → 请求 → 任务 → 队列 → 履约 → 契约（SLA/OLA/UC）→ 成本。
> 目的：判断现有对象能否承载「共享中心」，并给出最小新增集。

## 0. 结论先行

| 问题 | 结论 |
|---|---|
| 行业有没有统一模型 | 有。全行业都是同一个五件套：**目录 → 请求 → 任务 → 队列 → SLA**，差异只在「请求是否与工单合并」和「是否做 OLA/UC」。 |
| 我们现有底座够不够 | **执行底座够，服务前端缺**。`tasks` 的 11 态 + 候选池 + 认领超时 + 审核态，已经是标准派工引擎；缺的是目录、请求单、队列对象、契约分层。 |
| 最大的结构差异 | **双组织**。共享中心是「A 组织提需求、B 组织提供服务」，普通服务台只有单边。请求必须同时携带 `requester_org_id` 与 `provider_org_id`。 |
| 请求能不能塞进 `work_order` | **不能**。请求是「我要什么」（客户视角、可未受理），工单是「谁去做、怎么做」（执行视角、必有承接方）。合表会让未受理请求被迫生成工单。 |
| 最小新增集 | `service_catalog_item`、`service_request`（+ 行）、`assignment_group`（队列）、`requester/provider_org_id` 两个字段、SLA 的 `agreement_level`。 |

## 1. 行业实态

| 产品 | 目录 | 请求 | 任务 | 队列 | 契约 |
|---|---|---|---|---|---|
| ServiceNow（含 GBS / HR Service Delivery） | `sc_catalog` / `sc_cat_item` | `sc_request` → `sc_req_item` | `sc_task` | `assignment_group` | SLA / OLA / UC 三件套 |
| Jira Service Management | Request type + Portal | Request | Issue（子任务） | Queue | SLA（按 request type 绑定） |
| Zendesk | 无独立目录（表单近似） | Ticket | 子任务 | Group | SLA policy |
| Freshservice | Service Catalog | Incident / Service Request | Task | Group | SLA |
| SAP SuccessFactors EC Service Center | 服务项 | Case | Activity / Task | 服务团队 | SLA |
| SAP S/4 财务共享（Financial Shared Services） | 业务类型（报销 / 应付 / 总账） | Case / 单据 | Task | 处理组 | SLA + 分摊 |
| Workday Help | 服务目录 | Case | Task | 支持组 | SLA |
| 金蝶（任务共享中心 / 财务共享） | 无独立目录（业务单据即入口） | 业务单据（报销 / 应付 / 收款） | 共享任务 | 任务池（待分配 / 待办 / 已办 / 我管理的） | 时效 + 质检 |

五条共性：

1. **目录是"可申请清单"，不是价格表**。目录项绑定的是流程、表单、SLA、审批策略，不是金额。
2. **请求与任务是两层**。一个请求可拆多个任务、可跨团队；任务才是可认领、可计时的最小单元。
3. **队列是对象，不是字段**。队列承载技能、容量、SLA、派工策略；人员变动不改任务数据。
4. **契约是三层**。SLA 对请求人、OLA 对内部协作团队、UC 对供应商；三层共用同一事实载体，靠层级字段区分。
5. **共享中心必有分摊**。财务/HR/IT 共享都要把成本分摊回请求方组织，这是与普通客服的实质区别。

### 1.1 金蝶：单据即请求

金蝶的「共享任务中心」不走目录 + 请求，而是：

```
业务单据（报销单 / 应付单 / 收款单，可来自多组织、甚至 EAS/SAP 等异构系统）
   → 单据流程中的「共享服务节点」
   → 共享任务入任务池
   → 任务分配规则（按组织 / 金额 / 技能 / 负载）派给共享会计或机器人
   → 处理（含影像核对）→ 审核 → 归档
```

四个关键差异：

1. **请求被折叠进业务单据**。没有独立 `service_request`：单据本身就是请求。因此不需要「未受理请求」这个阶段，单据流程节点决定任务何时产生。
2. **任务池是核心对象**，分「待分配 / 待办 / 已办 / 流程消息 / 我管理的任务」五种视图，说明队列不是简单字段，而是带状态与可见范围的容器。
3. **影像与质检是对象级能力**：影像扫描点（OCR）作为单据附件通道；智能质检按抽检规则与质检方案抽单，**不合格自动生成整改任务**。
4. **服务多组织 + 异构系统**：共享中心同时处理各组织的单据，印证了「双组织」判断——请求方组织来自单据，服务方是共享中心组织。

对我们的直接启示：财务型共享**不需要** `service_request`，业务单据即请求；只有服务型共享（HR / IT 服务台）才需要目录 + 请求。这条把 S2 从「必建」收窄为「服务型必建」。

## 2. 我们的实态（代码取证）

| 能力 | 现状 | 证据 |
|---|---|---|
| 任务与派工 | 已有：11 态、`executor_type/assignee/candidates`、`assign_policy`（direct / claim / round_robin / skill_based / ai_routed）、`claim_timeout_seconds`、`waiting_approval`、父子任务 | `meta/core/task_schema.py` |
| 编排 | 已有：workflow 定义 + `trigger_kind=schedule` 作业派生 + `workflow_run` 执行实例 | `meta/core/workflow_schedule_scheduler.py` |
| 时限 | 部分：`sla_milestone` + `service_event`，只有单层，无 OLA/UC | `meta/schemas/work_order.yaml`、`service_event.yaml` |
| 履约 | 已有：`work_order`（service / production）+ `work_order_operation` | `meta/schemas/work_order.yaml`、`work_order_operation.yaml` |
| ITSM 邻接 | 仅 `change_request` 一个对象，无 incident / problem / request | `meta/schemas/change_request.yaml` |
| 服务目录 | **无** | 全仓无 `service_catalog` / `cat_item` |
| 请求单 | **无** | 全仓无 `service_request` / `case` / `ticket` |
| 队列 / 组 | **无**（只有任务上的 `executor_candidates` JSON） | 全仓无 `queue` / `assignment_group` / `workgroup` |
| 知识 | **无** | 全仓无 `knowledge` |
| 分摊 / 费率 | **无**（只有 `worklogs`） | 无费率 / 分摊对象 |

## 3. 设计：SSC 五层对象模型

```
服务层   service_catalog_item ──(流程/表单/SLA/审批策略)──> workflow 定义
                    │
请求层   service_request ──1:N──> service_request_item
          requester_org_id / provider_org_id（双组织）
                    │
分解层   tasks（11 态，app_id=ssc，doc_ref=service_request）
          queue_id ──> assignment_group（技能/容量/派工策略/SLA）
                    │
履约层   work_order（现场/实物） ｜ purchase_order ｜ knowledge_article
                    │
契约层   sla_milestone（agreement_level = SLA / OLA / UC） ｜ 审批 = tasks(type=approval)
成本层   task_worklogs ──派生视图──> 分摊到 requester_org_id（不落汇总表）
```

关键约束：

- **请求不生成动作，任务才生成动作**（与 `project_task` 同一纪律）。
- **队列是对象**：`tasks.queue_id` 只引用 `assignment_group`；`executor_candidates` 由队列的技能/容量派生，不手工填人。
- **双组织必填**：`requester_org_id` 决定数据权限（走 org 维度），`provider_org_id` 决定派工范围（走队列/组）。
- **契约只加一个层级字段**：`sla_milestone.agreement_level ∈ {SLA, OLA, UC}`，不新建三张表。
- **审批复用任务**：不新增审批表，沿用 `waiting_approval` + 审核子任务（`type=approval`）。
- **分摊先做视图**：与项目侧 D11 一致，等对账/结账出现再固化。

### 3.1 SR 与 SO 的关系：同为需求单，不是子类型

| 维度 | 销售订单（SO） | 服务请求（SR） |
|---|---|---|
| 当事人 | 外部客户 `customer_account` | 内部员工 / 组织 `party_internal` |
| 行内容 | 物料 + 价格 | 目录项 + SLA（可能无物料） |
| 金额 | 有价、有收入确认 | 无价（或按成本分摊） |
| 履约判定 | 发货 + 开票 | 验收 / 关闭 + SLA |
| 成本 | 毛利 | 分摊到请求方组织 |

结论：SR 与 SO、`project_task`、补货点处于**同一层**——都是「需求单」，各表达「谁要什么、何时要」。供给方式由 `sourcing_rule` 决策（自制 / 采购 / 调拨），执行落在 `work_order` / `purchase_order` / 调拨单。SR 因此**不是** SO 的子类型，也不复用 `sales_order` 表。

实物场景：SR 要实物时，SR 仍是需求壳，实物走 sourcing_rule → 调拨 / 采购 / 生产；若为「服务 + 备件」，一个 SR 产出 1 张 `work_order` + N 条物料需求。

术语提醒：SAP 的 "internal sales order" 指法人间交易（有价有票），与 SR 语义不同，不沿用该词。

口径补充：我们的 `sales_order` 已统一承载实物与服务（按行类型区分），因此 SR 可视为**同一订单形状的内部版本**——行是目录项而非 SKU，价是 SLA 而非金额，完成是关闭而非开票。若内部需要收费，生成内部结算 / 分摊，不改变请求对象本身。三层术语仍须分开：Service Order（有价服务订单）≠ Service Request（内部请求）≠ Work Order（执行派工）。

对外场景同样复用 SR。判断要不要换对象，不看当事人是内是外，而看**履约是否计价**：① 保修内（免费但受权益约束）；② 合同内（已付费）；③ 单次收费（需订单行）。三种都由「服务权益（entitlement）」判定，SR 本身不携带价格。因此外部维修 / 维护走同一个 SR，只是多一步权益校验。

### 3.2 SR 行：服务与实物都承载

区分放在**行**，不放在单据头——与 `sales_order` 已统一的 `line_type` 一致。

| 行类型 | 必填 | 履约路径 | 完成判定 |
|---|---|---|---|
| service | `catalog_item_id`（不强制 `item_id`） | `work_order` / `tasks` | 验收关闭 |
| goods | `item_id` + 数量 + 需求日期 | `sourcing_rule` → 调拨 / 采购 / 生产 | 出库 / 收货 |

四条规则：

1. **单据头不带价格与开票字段**；计价只在订单 / 合同层。
2. **实物行必须有 `item_id`**；服务行只要求目录项，允许无物料（如权限开通）。
3. **完成按行判定**，单据状态取「全部行关闭」。
4. **拆履约不拆需求**：一个混合 SR 可产出多张执行单据（如 2 张 `work_order` + 1 张调拨单），但请求只有一张。
5. **goods / service 行都派生 `requisition` 行，或按轻路径直连执行单据**：service 行若承接方已定且无需结算，可直连 `work_order(service)`（T-D18 轻路径）；goods 行一律派生 `requisition` 行再走 sourcing。行类型**不决定**「买还是自供」——买 / 做由 sourcing 判定（T-D17）。

### 3.3 纯实物 SR：内部请购 / 领用 / 调拨

判断「是不是新对象」仍按履约路径分，不按物料占比分：

| 场景 | 执行载体 | 是否计价 |
|---|---|---|
| 同组织、同库存地点 | 领用 / 出库（issue） | 无价，成本转到请求方成本中心 |
| 跨库存地点 / 工厂（同法人） | 调拨单（transfer / STO） | 无价，成本随货转移 |
| 跨法人 / 跨 BU | 内部销售订单（internal SO）+ 内部发票 | **有价**，这才是真正意义上的「内部销售订单」 |
| 库存不足 / 需外购 | 采购申请（PR）→ 采购订单 | 有价（外部价） |

三条结论：

1. 纯实物 SR 就是**内部请购 / 领用申请**，不新造对象；SR 仍是申请，领用单 / 调拨单 / PR 才是执行。
2. 「SR 是不是内部销售订单」**只在跨法人时成立**；同法人内它只是领用需求。
3. SAP 的 Reservation（预留）是占库机制，不是需求单据，不能拿它替代 SR。

### 3.4 转换机制：sourcing 只回答「谁供」

`sourcing_rule` 的职责边界是**选源**（自制 / 采购 / 调拨 / 内部供应），产出只是「供方组织 / 供应商」。真正落单还要四个条件同时成立：

1. **供应关系**：Oracle 要求供方组织配置为 internal supplier、请求方为 internal customer，且有 shipping network；SAP 要求 source list / 供货工厂。
2. **转换方式**：push（保存即自动生成供方单据）或 pull（供方在任务池认领后再转，金蝶 / 共享中心模式）。
3. **转移价**：跨法人必须有内部转移价，否则无法开内部发票；同法人按成本价或成本中心转移。
4. **转换动作**：由单据服务执行，失败要能回退到需求态。

### 3.5 内部销售订单是怎么生成的

| 产品 | 同法人 | 跨法人 |
|---|---|---|
| Oracle EBS / Fusion | Internal Requisition → Internal Sales Order（不开发票） | 同上 + Intercompany AR/AP 与内部发票 |
| SAP | STO（一单兼具采购订单与销售订单身份，无 billing） | 跨公司 STO + intercompany billing（或公司间销售订单） |
| Dynamics 365 SCM | Transfer Order | 成对生成「公司间销售订单 + 公司间采购订单」 |
| NetSuite | Transfer Order | 成对生成 Intercompany SO / PO（Advanced Intercompany） |
| Epicor | Transfer Order | Intercompany Sales Order / Purchase Order 成对 |

结论：「跨法人才有内部销售订单」只在**开票**层面成立——跨法人才开内部发票。载体是否叫 ISO 取决于产品：SAP 看起来没有 ISO，是因为 STO 一单两身份。纯采购平台（Coupa / Ariba）没有内部需求模型，不参与这一层。

我们的载体选择与判据（A + D、三问切换、信息统一锚点）见 [采购任务对象模型](./spec-procurement-task-object-model-2026-10-31.md) §3.1 / T-D8。

## 4. 缺口清单

| # | 缺口 | 等级 | 影响 |
|---|---|---|---|
| S1 | 无服务目录（`service_catalog_item`） | P0 | 用户无「可申请清单」，请求只能自由文本 |
| S2 | 无请求单（`service_request` + 行） | P0（仅服务型） | 服务型共享缺请求载体；财务型共享以业务单据为请求，不需此对象 |
| S3 | 无队列对象（`assignment_group`） | P0 | 派工靠 `executor_candidates` 手填，无技能/容量/队列级 SLA |
| S4 | 无双组织字段 | P0 | 共享中心跨组织服务无法表达「谁提的 / 谁服务的」 |
| S5 | SLA 只有单层，无 OLA / UC | P1 | 内部协作与供应商时限无契约，升级路径断裂 |
| S6 | 无知识对象 | P1 | 自助解决率无载体，复用经验无落点 |
| S7 | 无审批策略对象 | P1 | 审批人靠流程硬编码，无法按目录项/金额自动选 |
| S8 | 无满意度 / 回访（CSAT） | P2 | 服务质量不可度量 |
| S9 | 无分摊 / 费率 | P2 | 共享中心无法向内收费 |
| S10 | 无质检抽检与整改任务 | P1 | 共享中心运营质量不可度量（对标金蝶「智能质检」） |
| S11 | 无合同 / 服务权益（entitlement） | P0 | 对外保修、合同内服务无法判定「是否免费、是否覆盖、限几次」 |

## 5. 决策建议

| # | 决策 | 理由 |
|---|---|---|
| S-D1 | 服务型共享新建 `service_request`（不复用 `work_order`）；财务型共享以业务单据为请求载体 | 工单是执行视角、必有承接方；金蝶证明财务共享「单据即请求」成立，但服务台无单据可依 |
| S-D2 | `assignment_group` 作为独立对象，`tasks.queue_id` 单一引用 | 队列承载技能/容量/SLA/派工策略；人员变动不该改写任务数据 |
| S-D3 | 双组织字段落在请求单，不落在任务 | 权限判据是「请求属于谁」，任务只继承 |
| S-D4 | SLA / OLA / UC 共用 `sla_milestone`，加 `agreement_level` | 三者的计时、暂停、升级逻辑同构，分表会造成三套实现 |
| S-D5 | 审批复用 `tasks(type=approval)` | 已有 `waiting_approval` 与审核子任务，保持 11 态唯一状态机 |
| S-D6 | 目录项只绑定流程/表单/SLA/审批策略，不绑定价格 | 价格属于商务层（`sales_order` / 合同），目录是入口不是报价 |
| S-D7 | 分摊先出派生视图，不落汇总表 | 与项目侧一致，避免过度设计 |
| S-D8 | 权限双向但分轨：requester 走 org 维度，provider 走队列范围 | 两套判据语义不同，混用会互相污染 |

## 6. 开放问题

- Q1 请求单与 `work_order` 是否要 1:1 强绑（一次请求一次上门），还是允许「一个请求多张工单」？建议后者。
- Q2 队列与组织是否合并（队列 = org + 能力标签），还是独立对象？建议独立，避免组织调整打散派工历史。
- Q3 知识对象首版是否只做「文章 + 关联目录项/请求」，不做版本与评审？
- Q4 SSC 是否需要「服务目录版本化」（目录项下线不影响历史请求）？
- Q5 `requester_org_id` 是否允许为空（外部客户提请求时用 `customer_account` 代替）？
- Q6 是否需要「一次请求跨法人」的分摊规则，还是按请求行拆组织？

## 7. 证据清单

- `meta/core/task_schema.py`（11 态、`executor_candidates`、`assign_policy`、`claim_timeout_seconds`、`waiting_approval`）
- `meta/core/workflow_schedule_scheduler.py`（workflow 定义 → 作业派生）
- `meta/schemas/work_order.yaml`、`work_order_operation.yaml`（履约与工序）
- `meta/schemas/service_event.yaml`、`sla_milestone` 相关定义（单层时限）
- `meta/schemas/change_request.yaml`（唯一 ITSM 邻接对象）
- `meta/services/org_admin_scope_service.py`、`meta/schemas/dimension_object_mapping.yaml`（org 数据权限载体）
- `docs/specs/spec_权限体系升级/23_primary_org_data_permission.md`（requester 侧权限）
- `docs/specs/spec-project-type-object-model-research-2026-10-31.md`（分层与「计划不产动作」纪律）

### 外部样本（公开资料）

- 金蝶云·星瀚《共享任务中心整体介绍》：接收各组织及异构系统单据，按任务分配规则智能派工，机器人智能审批，任务分布 / 时效 / 质量统计
- 金蝶云产品手册《任务共享中心》：任务池分待分配 / 待办 / 已办 / 流程消息 / 我管理的任务；影像扫描点
- 金蝶 EAS Cloud 财务共享：费用任务池、OCR / RPA、多组织批量处理
- 金蝶云·星瀚财务共享解决方案：智能质检（抽检规则 + 质检方案 + 不合格自动生成整改任务）

### 变更记录

| 日期 | 变更 |
|---|---|
| 2026-10-31 | 初版研究稿 v1.0（仅取证与设计建议，未改代码、未提交） |
| 2026-10-31 | v1.1：补金蝶「任务共享中心」样本（§1.1）；S2 收窄为「服务型必建」；新增 S10 质检；S-D1 同步 |
| 2026-10-31 | v1.2：补 §3.1 SR 与 SO 关系、对外场景与权益；§3.2 SR 行承载服务与实物；§3.3 纯实物 SR = 内部请购 / 领用 / 调拨；新增 S11 合同 / 权益 |
| 2026-10-31 | v1.3：补 §3.4 转换四条件、§3.5 各产品 ISO 生成差异；修正「同法人不转 ISO」的表述 |
| 2026-10-31 | v1.4：§3.5 增加与采购 spec §3.1（内部交易载体与判据）的交叉引用，避免两份研究各自演化出口径分裂 |
| 2026-12-18 | v2.0：补 §8 通用 SSC 实施规格（平台级内核 / 双请求模式 / 队列与 SLA 通用化 / 域适配协议 / 费控首个接入 / 单一事实门禁与验收） |
| 2026-12-18 | v2.1：采纳头部产品研究补充（§8.8 问询/异常 Case 复用 service_request；§8.9 通用质量抽检与整改；§8.10 运营指标口径；§8.11 AI 审核与数字员工边界）；同步队列容量/技能/可用性、SLA 优先排序与施检门禁 |

---

## 8. 实施规格 v2：通用共享服务中心内核（2026-12-18）

> **定位修订**：共享服务中心（SSC）是**平台级通用能力**，不专属费控，也不专属财务。
> 费控（报销审计/付款处理）、采购、售后、HR/IT 服务台都只是不同 `service_catalog_item` 与域 Adapter。
> **禁止**在费控域新增 `expense_shared_service_relation` / `expense_work_item` / `expense_sla` / `expense_queue` 等域私有共享中心表；费控只提供「业务单据即请求」的适配与少量 facet 字段。

### 8.1 总体架构

```
[域业务单据 / service_request]  ──(域动作/状态事件，域内唯一真源)
              │
              ▼  Adapter 协议（域注册：谁提的、谁服务、何时开/关、动作权限）
       SSC 通用内核（平台能力）
        ├─ 服务目录 service_catalog_item（request_mode × request_kind）
        ├─ 队列 assignment_group（技能/容量/可用性/派工策略）
        ├─ 任务 tasks（11 态唯一状态机；queue_id 单一引用队列）
        ├─ 契约 sla_milestone（SLA/OLA/UC）+ service_event（append-only）
        ├─ 路由 shared_service_routing_service（决策表/规则，不写死）
        ├─ 质量计划 service_quality_plan（Phase 2 抽检/整改）
        └─ 权限/数据范围/指标服务（实时聚合，不建计数器表）
```

核心边界：
1. **SSC 内核不写域业务字段**：域状态迁移只由域 Service 执行；SSC 只创建/推进任务、里程碑并记录服务事件。
2. **任务 11 态是唯一任务状态机**：`tasks.queue_id` 单一引用 `assignment_group`；不新建工作项状态机。
3. **SLA 契约单源**：`sla_milestone` + `service_event` 通用 subject，不再为各域建 SLA 表。
4. **目录/队列/路由是配置，不是代码**：目录项、队列、路由规则元数据/决策表声明，禁止按域 if-else 硬编码。
5. **权限分轨**：SSC 通用权限控制「能看/能领/能派队列」，域动作权限（如 `expense_claim:audit`）控制「能对单据做什么」，两者同时满足。

### 8.2 两种请求模式（统一 Adapter 协议）

| request_mode | 请求载体 | 适用域 | SSC 行为 |
|---|---|---|---|
| `service_request` | `service_request` + 行 | HR/IT 服务台、内部综合服务、**问询/异常 Case** | 现有链路：提交请求 → 任务/审批 → 履约（`work_order`/采购等）→ 关闭 |
| `business_document` | 域业务单据本身（如 `expense_claim`） | 财务/费控/采购审核等「单据即请求」场景 | 不建 `service_request`；单据进入服务态时由 Adapter 触发 SSC 开任务/里程碑；单据动作完成时回调关闭 |

> **问询/异常 Case 不新建第三张请求表**：由 `service_request` 承载（可选 `related_source_type/related_source_id` 关联源单据，目录项 `request_kind ∈ {service, inquiry, exception}` 区分）。来源参考 ServiceNow APO Invoice Inquiry Case 与金蝶「流程消息/问询」；细则见 §8.8。

**Adapter 契约（域在 YAML `shared_service` profile 声明 + 少量域 Service 钩子）**

```yaml
shared_service:
  enabled: true
  request_mode: business_document
  source_object_type: expense_claim       # 对应 service_catalog_item.source_object_type
  catalog_item_code: EXPENSE_AUDIT        # 服务目录项编码（唯一确定 SLA/流程）
  requester_org_field: org_id             # 复用现有字段，禁止复制第二份请求组织
  provider_org_field: provider_org_id     # 源单据新增字段（快照）
  catalog_item_field: catalog_item_id     # 源单据新增字段（快照）
  title_field: claim_no
  open_on: { state: audit_pending }       # 或域事件名；开任务/里程碑
  close_on: { states: [approved, rejected, returned, withdrawn, cancelled] }
  action_permission: expense_claim:audit  # 域动作权限，SSC 不另建动作权限
  route_decision_table: expense_ssc_route # 可选；缺省用队列默认派工策略
```

Adapter 必须实现/注册的通用接口（平台服务层，不新增 HTTP 路由）：
- `resolve_open_context(source_id)`：返回 `requester_org_id/provider_org_id/catalog_item_id/priority_key/amount/risk_tags`；
- `on_open(source_id, context)`：在同一事务内调用 `ssc_service.open_work(...)`（幂等）；
- `on_close(source_id, outcome)`：域动作成功后关闭当前任务/里程碑（幂等）；
- `validate_action(source_id, task_id, action_code)`：仅做上下文校验，**不直接改域状态**；真正动作仍调用域服务。

### 8.3 对象模型增量（在现有平台对象上扩展，不另起炉灶）

| 对象 | 变更 | 说明 |
|---|---|---|
| `service_catalog_item`（已有） | 新增字段：`request_mode`、`request_kind ∈ {service, inquiry, exception}`（默认 `service`）、`source_object_type`、`default_queue_id`、`sla_policy`（JSON：SLA/OLA/UC 各里程碑时长、warn 提前量、暂停条件）、`workflow_code`（可选） | `service_request` 模式沿用现有字段；`business_document` 模式必须绑 `source_object_type`、`default_queue_id`、`sla_policy`；`request_kind` 只影响语义/筛选/指标，不新增状态机 |
| `assignment_group`（新增队列对象） | 字段：`code`、`name`、`provider_org_id`、`assign_policy`（direct/claim/round_robin/skill_based/capacity_skill/ai_routed；`capacity_skill` 为推式派工）、`required_skills`（JSON）、`capacity`（队列在办上限）、`max_open_per_assignee`（人均在办上限）、`work_calendar_code`（可选，用于可用性判断）、`claim_timeout_seconds`、`active`、`tenant_id` | 队列是对象不是字段；人员/技能调整不改历史任务；队列数据权限按 `provider_org_id` 收敛；可用性缺失时退化为容量+技能 |
| `tasks`（已有 11 态） | 新增 `queue_id` 引用 `assignment_group`；`assign_policy` 以队列为唯一配置源；`executor_candidates` 保留为派工结果快照（可审计，不允许手工填）；`task_kind` 记录业务语义（`service_review`/`quality_inspection`/`rectification` 等） | 禁止新增 `expense_work_item` 等第二任务表；现有 `type` 复用 `TASK_TYPES`（审核默认 `review`、审批 `approval`），不新增任务类型体系 |
| 源业务单据（`business_document` 模式） | 由 `shared_service` profile 声明的两个 facet 字段：`provider_org_id`、`catalog_item_id`（均建索引）；`requester_org_id` 复用现有组织字段映射 | 快照开单时的服务方/目录项；不在任务上重复存双组织（S-D3） |
| `sla_milestone`（已有，仅 `work_order`） | 泛化为 `subject_type` + `subject_id` + `agreement_level ∈ {SLA, OLA, UC}`；旧 `work_order_id` 迁移回填 `subject_type='work_order'` 后退出唯一判据 | 唯一约束：`(tenant_id, subject_type, subject_id, milestone_type, agreement_level)`；`due_at/warn_at` 按 `sla_policy` 快照计算 |
| `service_event`（已有，仅 `work_order`） | 泛化为 `subject_type` + `subject_id`（旧 `work_order_id` 兼容回填）；事件类型含 `open/accept/start/hold/resume/resolve/close/cancel/escalate/qa_result/rectified`；可选 `outcome_reason_code`、`manual_intervention`、`touchless` | append-only + `idempotency_key` 唯一；SLA 暂停/恢复/升级只由事件推进；域状态事件由 Adapter 映射 |
| `service_request`（已有） | 新增可选 `related_source_type`、`related_source_id`（弱引用源单据，索引 `(tenant_id, related_source_type, related_source_id)`）；审批仍复用 `tasks(type=approval)` | 用于问询/异常 Case 关联业务单据；`business_document` 模式仍不建请求单；源单据是业务事实，SSC 不复制其状态 |
| `service_quality_plan`（新增，Phase 2 通用质检） | 字段：`code`、`name`、`catalog_item_id`（被质检目录项）、`provider_org_id`、`sample_method`（`random`/`risk_stratified`/`llm_risk`）、`sample_ratio`/`sample_size`、`inspection_mode`（`manual`/`auto`/`hybrid`）、`checklist`（JSON 质检点）、`rectification_hours`、`active`、`effective_from/to`、`tenant_id` | 抽检计划是通用配置；抽检与整改仍是 `tasks` + `service_event`，不建质检结果汇总表；细则见 §8.9 |

> 迁移/兼容纪律：`sla_milestone`/`service_event` 泛化必须在同一迁移内完成回填与唯一键切换；旧代码若仍按 `work_order_id` 查询，改走 `SlaMilestoneService` 通用接口，不保留第二套计时逻辑。

### 8.4 通用内核服务与生命周期

| 服务 | 职责 | 关键约束 |
|---|---|---|
| `shared_service_catalog_service` | 目录项（含 `request_kind`）/队列/质检方案/路由配置的 CRUD 与启停；写审计 | 权限码：`shared_service_catalog:read/manage`、`shared_service_queue:manage`、`shared_service_quality:read/manage`；全部 YAML 声明 |
| `shared_service_routing_service` | 根据目录项 + 路由决策表（金额、风险、组织、技能、容量、可用性、账龄、AI 建议）决定队列/优先级/SLA 快照 | 决策表优先复用平台规则引擎；结果快照进 `tasks.inputs`/`meta`，禁止硬编码 |
| `shared_service_task_service` | `open_work` / `close_work` / 认领 / 转派 / 释放 / 升级 / 完成 / 推式派工排序；复用 `tasks` 既有 11 态迁移动作 | `origin_key = ssc:{source_type}:{source_id}:{cycle_no}:{task_kind}` 幂等；任务完成必须由域动作成功回调触发；`close_work` 记录 `outcome_reason_code`/`manual_intervention` |
| `shared_service_sla_service` | 里程碑创建/暂停/恢复/结算/逾期查询；写 `service_event` | SLA/OLA/UC 同一实现；逾期只提优先级/发升级事件/可转派，不改域状态 |
| `shared_service_permission_service` | 数据范围解析：requester 侧按 org；provider 侧按 `assignment_group.provider_org_id` + 队列权限；问询 Case 额外校验关联源单据读权限 | 方向分轨（S-D8）；generic 权限 ≠ 域动作权限；禁止仅凭角色码放开全租户；问询快照按白名单字段返回 |
| `shared_service_quality_service` | Phase 2：质检方案管理、抽检触发（定时/手动）、生成质检/整改任务、汇总质检结果事件 | 抽检/整改复用 `tasks` + `service_event`；SSC 不直接改域状态；域问题由 Adapter 写 finding/审计；细则 §8.9 |
| `shared_service_metrics_service` | 队列积压/待处理时长/SLA 达成/逾期/一次通过率/无人工干预率/返工率/退回原因分布/抽检率/质检通过率/整改关闭率/AI 采纳率，按 provider/client/catalog/queue 维度实时聚合 | 从 `tasks`/`sla_milestone`/`service_event`/源单据/finding 事实表算，不建计数器表；口径见 §8.10 |

**单据即请求主链路（以费控为例）**
1. 域动作把单据迁入 `audit_pending`（域状态机单源）→ 同事务调用 Adapter `on_open`。
2. SSC 解析目录项 `EXPENSE_AUDIT` → 路由到 `assignment_group` → 建 `tasks(type=review, queue_id=...)` + `sla_milestone`（SLA/OLA/UC）→ 写 `service_event(open)`。
3. 审计员在通用工作台按队列/权限认领任务（任务 `ready→claimed→in_progress`）；业务处理仍调用域 `expense audit_action`。
4. 域动作成功 → Adapter `on_close` → SSC 完成任务、结算里程碑、写 `service_event(resolve/close)`；域动作失败/并发冲突则任务不变。
5. 退回重提：域 `cycle_no` 递增 → 新任务新里程碑；旧任务关闭为取消/完成，指标按周期统计，不重复消费旧任务。
6. 抽检（P1）：对自动通过/低风险单据按抽检规则在 SSC 生成 `review` 任务；发现问题写域 finding + 审计，是否付款冻结走域规则，不篡改已通过状态。

### 8.5 SLA / 队列 / 路由细则

- **SLA 计时**：开单时快照 `sla_policy`（日历/时区/暂停条件）；`due_at = started_at + 时长`；暂停仅由 `hold/resume` 事件驱动，暂停时长累计到 `paused_total_minutes`；升级 = 写 `escalate` 事件 + 提优先级/通知/转派（不改任务状态机无合适目标时保持终态语义）。
- **队列容量、技能与可用性（推拉并存）**：
  - 拉式：`assign_policy` 为 `claim/round_robin/skill_based` 时，从 `assignment_group.required_skills` 与执行人技能/组织匹配生成 `executor_candidates`；
  - 推式：`assign_policy=capacity_skill` 时，按 **可用性（工作日历/排班/请假事实，缺失退化容量）→ 在办量 < `max_open_per_assignee` → 技能匹配 → 队列总在办 < `capacity`** 排序候选人并预占/推送；推送不跳过任务 11 态迁移，自动认领需显式配置并写审计；
  - `executor_candidates`/`executor_assignee` 为结果快照；`claim_timeout_seconds` 超时由现有任务超时/重派机制处理；
  - 工作台默认排序：未完成且存在活跃里程碑时按 **最早 `due_at` 升序（SLA 风险优先）→ 优先级 → 创建时间**；排序为查询派生，不新增持久化计数器/排序表。
- **批量处理**：仅限同队列、同动作权限；逐单执行域状态迁移 + 逐单审计 + 逐单任务回调；接口返回逐单成功/失败，禁止批量绕过校验。
- **AI 审核/路由**：规则/决策表先行，LLM 只产出 `inputs.ai_suggestion`（含建议/理由/证据/模型版本）；不可直接完成域动作；AI 工具策略沿用平台 overlay（default deny，write/execute 默认禁止）；边界见 §8.11。

### 8.6 现状差距与决策修订（对照代码取证）

已有：`service_catalog_item`（主数据+审批策略+payload schema）、`service_request`/`service_request_line`、`tasks`（11 态/executor/assign_policy/claim_timeout/due_at/sla）、`task_group`、`sla_milestone`（仅 `work_order_id`）、`service_event`（仅 `work_order_id`）。

仍需补齐（本规格增量）：
1. `assignment_group` 队列对象 + `tasks.queue_id`；`executor_candidates` 禁止手填；
2. `service_catalog_item` 的 `business_document` 模式字段（`request_mode/source_object_type/default_queue_id/sla_policy/workflow_code`）；
3. `sla_milestone`/`service_event` 通用 `subject_type/subject_id` + `agreement_level` 与回填迁移；
4. SSC 内核服务（catalog/routing/task/sla/permission/metrics）与 Adapter 注册机制；
5. 源单据 `shared_service` profile 声明校验（字段存在、权限存在、目录项存在、开/关状态/动作在域声明内）；
6. 通用权限码/菜单/路由绑定与运营指标查询工具；
7. `service_request` 的 `related_source_type/related_source_id` 与目录项 `request_kind`（问询/异常 Case 复用请求单，不建第三张表）；
8. 队列容量/技能/可用性推式派工（`capacity_skill` + `max_open_per_assignee` + 可选 `work_calendar_code`）与工作台 SLA 风险优先排序；
9. 指标口径补齐：`pending_age`、`touchless_rate`、`sla_attainment`、`rework_rate`、`reject_reason_distribution` 及质检/AI 指标；
10. 通用 `service_quality_plan`、抽检/整改任务链路与 AI 审核/数字员工边界（Phase 2，见 §8.8~§8.11）。

决策修订：
- **S-D1 保持**：服务型共享建 `service_request`；财务型「单据即请求」不建请求单。新增 `request_mode=business_document` 协议使其可被通用内核统一处理。
- **S-D2 保持并强化**：`assignment_group` 独立对象；`tasks.queue_id` 单一引用；派工策略唯一来源在队列。
- **S-D3 细化**：双组织字段落在请求载体（`service_request` 或源业务单据 facet），任务只继承；不重复落在任务。
- **S-D4 细化**：`sla_milestone`/`service_event` 以通用 subject 承载 SLA/OLA/UC；旧 work_order 用法迁移后统一走通用服务。
- **新增 S-D9**：SSC 是平台通用能力，域表不得出现 `*_shared_service_*` 私有队列/工作项/任务表。
- **新增 S-D10**：域状态与任务状态解耦；SSC 任务完成不推导域业务结论，域动作才是业务事实。
- **新增 S-D11**：问询/异常 Case 复用 `service_request` + `related_source_*`，不新增第三张请求表；关联源单据须通过源域读权限校验与字段白名单投影。
- **新增 S-D12**：队列推式派工（容量/技能/可用性）只影响候选人排序/预占，不绕过 `tasks` 11 态；工作台 SLA 风险排序为派生查询，不落计数器。
- **新增 S-D13**：质量抽检/整改是通用 SSC Phase 2 能力；质检结果落 `tasks.outputs.inspection_result` + `service_event(qa_result/rectified)`，不建域私有质检表/结果汇总表；SSC 不直接改域状态。
- **新增 S-D14**：AI 审核规则先行；LLM 只产出建议/理由/证据；数智员工复用 `executor_type=agent` 与现有任务状态机；全自动仅限确定性规则 + 域显式授权并留审计。

### 8.7 实施分期与验收

| 阶段 | 内容 | 验收 |
|---|---|---|
| Phase 0（平台通用内核） | 迁移（`assignment_group` 含容量字段、`tasks.queue_id`、`service_catalog_item` 扩展含 `request_kind`、`service_request.related_source_*`、`sla_milestone`/`service_event` 泛化）；内核服务/权限/路由/SLA 风险排序；契约测试 | 队列拉/推派工基础、双模式目录+问询关联、通用 subject 里程碑、SLA 暂停/逾期、权限分轨（含问询源权限）单测通过；旧 `work_order` SLA 回归通过 |
| Phase 1（费控首个 Adapter） | `expense_claim` 增加 `provider_org_id`/`catalog_item_id` 与 `shared_service` profile；`audit_pending` 开单、域动作回调关单（带 `outcome_reason_code`/`manual_intervention`）；通用工作台按队列展示费控任务；费控问询/异常 Case 可选走 `service_request` 关联 `expense_claim` | 提交→建任务/里程碑→审计认领→approve/return/reject→任务/里程碑关闭；问询 Case 仅见源单据白名单；无费控私有队列/SLA/工作项表；投影校验通过 |
| Phase 2A（共享运营增强） | 第二个域 Adapter 验证通用性（采购/售后/付款队列）；`capacity_skill` 推式派工（容量/技能/可用性）、工作台 SLA 风险排序；指标口径补齐（§8.10）；OLA/UC 协作升级；AI 审核规则+LLM 建议、数字员工（§8.11） | 新域接入不改 SSC 内核表/状态机；推式派工不绕过 11 态；指标可由事实重算；LLM 结果不可直接完成域动作 |
| Phase 2B（通用质量） | `service_quality_plan`、手动/定时抽检（随机/风险分层/LLM 风险）、人工/自动/混合质检、整改任务与跟踪、质量指标（§8.9） | 抽检/整改幂等；质检不合格→整改任务→闭环事件；SSC 不改域状态；无质检私有表/汇总表 |

**SSOT / 契约测试清单（新增）**
1. 静态扫描：域模块不得新建/声明 `*_work_item`、`*_queue`、`*_sla*`、`*_quality*` 共享中心私有对象；`queue_id` 只通过 `shared_service_task_service` 写入。
2. 字段/权限声明：`shared_service` profile、目录项、队列、质检方案、权限码全部在 YAML 声明且绑定检查（`check_expense_route_bindings` 同类工具泛化）通过。
3. 任务 11 态迁移只走既有 transition 引擎；SSC 不直接 UPDATE 域状态；域服务不直接 UPDATE 任务状态。
4. `sla_milestone`/`service_event` 仅由 `shared_service_sla_service` 写入；app-end-only 校验事件幂等。
5. `expense_claim` 开单/关单幂等：重复提交/回调不产生重复任务或重复里程碑；退回重提生成新 cycle 不消费旧任务。
6. 指标服务对同一事实重算结果一致；无计数器表；口径断言符合 §8.10。
7. 费控现有 EX-01~EX-08 回归与 §18 门禁不退化。
8. 问询 Case 源权限：无权读关联单据的用户/队列不能通过 `service_request` 读取源单据敏感字段；投影仅返回目录项白名单字段。
9. 推式派工：容量/技能/可用性排序可重复，超容量/无候选人按 fallback 队列；不绕过 `ready→claimed` 等既有迁移。
10. 质量抽检/整改：抽检任务幂等、整改闭环幂等、SSC 不改源单据状态；AI 建议与数字员工不直接执行域动作（必须走域权限+审计）。

### 8.8 问询/异常 Case 接入（复用 service_request）

**定位**：表格式/工单式共享中心通常把「交易处理」与「问询/异常」分开（ServiceNow APO 的 Invoice Inquiry Case、金蝶「流程消息/问询」）。我们**不新增 `service_case`/`ticket` 表**，统一复用 `service_request`：

| 要素 | 设计 |
|---|---|
| 目录项 | `service_catalog_item.request_mode=service_request`、`request_kind=inquiry` 或 `exception`、`default_queue_id`、`sla_policy` |
| 请求单 | `service_request` 新增可选 `related_source_type`、`related_source_id`；至少 1 条 `service_request_line` 指向目录项；`line_type=service` 即可，无需实物行 |
| 关联语义 | 弱引用、不设跨域 FK；源单据仍是业务事实（如 `expense_claim`），SSC 不复制/不改写其状态；状态仍为 `service_request.status` 既有状态机 |
| 源数据投影 | 目录项/Adapter 声明 `related_snapshot_fields`（白名单：单号/状态/摘要/退回原因等）与脱敏字段；查询时校验调用方对源单据的读取权限，无权则拒绝或仅返回白名单快照 |
| 流程 | 提请求（员工/供应商/客服代提）→ 路由到队列（与普通任务同一路由/SLA）→ Agent 用只读投影答复/转异常→完成/关闭；需源单据动作时调用域动作（权限双校验） |
| 异常升级 | `request_kind=exception` 可关联源单据并生成关联 `tasks`；若需冻结付款/重审，只发域事件/写域 finding，由域规则决定，SSC 不直接改单据状态 |
| 指标 | 问询量、首次响应时长、解决时长、SLA 达成、一次解决率（按 `request_kind`/目录项/队列维度） |

**Adapter 补充契约（可选，仅问询/异常 Case 使用）**
- `resolve_related_context(source_type, source_id, requester_id)`：返回字段白名单投影；无权限返回 `not_visible`，不泄露存在性；
- `on_exception_escalate(source_type, source_id, request_id, payload)`：可选钩子，把异常登记为域 finding/事件；域状态仍由域动作迁移。

### 8.9 通用质量抽检与整改（Phase 2B）

**对象**：`service_quality_plan`（字段见 §8.3）是通用配置；抽检/整改不建结果汇总表，结果落 `tasks.outputs.inspection_result` + `service_event(qa_result/rectified)`。

**抽检流程**
1. **触发**：手动触发或复用平台现有 schedule/workflow 定时触发，不新建调度器；实现前校验计划 `active` 且 `effective_from/to` 有效。
2. **抽单**：
   - `random`：按比例/固定数量随机；
   - `risk_stratified`：按金额、风险标签、finding、AI 风险、客户/组织分层抽取；
   - `llm_risk`：LLM 仅给风险评分/排序辅助抽样，不直接判定质检结论；
   - 抽样清单与随机种子/分层条件快照写入质检任务 `inputs`，保证可追溯/可重放；幂等键 `qa:{plan_id}:{source_type}:{source_id}:{cycle_no}`。
3. **质检任务**：`tasks(type=review, task_kind=quality_inspection)`，队列/权限沿用 `service_quality_plan.provider_org_id` + 通用权限；`inspection_mode`：
   - `manual`：人工按 `checklist` 检查；
   - `auto`：仅确定性规则/模板自动检查；
   - `hybrid`：规则自动预检 + 人工确认；AI/LLM 仅输出建议与理由，不直接判不合格。
4. **结果**：完成时写 `tasks.outputs.inspection_result = {result: pass|fail, score, failed_points[], evidence_refs[], inspector_type, model_version?}`，并写 `service_event(qa_result)`；质检结果只追加/纠正留痕，不覆盖历史。
5. **不合格整改**：自动生成 `tasks(type=review, task_kind=rectification)`，引用原质检任务/源单据，派给源域 `provider_org_id` 队列；`due_at = now + plan.rectification_hours`；通过 Adapter 钩子 `on_quality_issue(...)` 在域侧写 finding/审计（如费控 `expense_compliance_finding`），需要整改/重审时由域动作驱动，SSC 不篡改已通过/已付款状态。
6. **闭环**：整改任务完成 → 域侧整改动作成功 → Adapter 回调写 `service_event(rectified)` 并关闭整改任务；必要时生成复检任务（新 `qa` 周期）。
7. **权限与指标**：权限码 `shared_service_quality:read/manage` 声明在 YAML；新增指标 `sampling_rate`、`qa_pass_rate`、`rectification_close_rate`、`rectification_avg_hours`，从任务/事件实时聚合。

**边界**：质检是独立任务集合，不阻塞主流程（除非域侧规则/冻结策略决定）；不改域状态机、不新建域私有质检表；AI 抽单/预检遵循 §8.11。

### 8.10 运营指标口径（实时聚合，无计数器）

**统一维度**：`tenant_id`、`provider_org_id`、`client_org_id`、`catalog_item_id`、`queue_id`、`request_kind`、时间桶；数据权限按 `shared_service_permission_service` 收敛。所有指标按事实实时/派生视图计算，不落计数器或汇总表；缓存仅限短 TTL 且可重建。

| 指标 | 口径 | 事实来源 |
|---|---|---|
| `backlog_count` | 未完成任务数（`pending/ready/claimed/in_progress/waiting_approval/blocked` 等非终态） | `tasks` |
| `pending_age` | 未完成任务：`now - ready_at/created_at`；已完成：`completed_at - created_at`；输出 P50/P90/分桶 | `tasks` + `service_event` |
| `sla_attainment` | 已结算里程碑中 `completed_at <= due_at` 的占比；按 `agreement_level`（SLA/OLA/UC）分层 | `sla_milestone` |
| `overdue_rate` / `escalation_count` | 逾期未完成里程碑占比；`escalate` 事件数 | `sla_milestone` + `service_event` |
| `processing_duration` | 任务 `started_at/finished_at` 与里程碑 `started_at/completed_at` 差值；暂停时长按 `paused_total_minutes` 扣除 | `tasks` + `sla_milestone` |
| `touchless_rate` | 完成工作项中 `manual_intervention=false`（无人工介入完成，由 Adapter 在 `close_work` 标记）的占比；未标记不计入分子 | `service_event` / `tasks.outputs` |
| `rework_rate` | 同一源单据 `cycle_no > 1` 的完成数 / 完成源单据数（或退回重提次数/完成数），口径固定后不可混算 | `tasks`（`origin_key`/`inputs.cycle_no`）+ 源单据 |
| `reject_reason_distribution` | 关闭工作项按 Adapter 传入的 `outcome_reason_code` 分组计数；未传归 `unspecified`；不存自由文本 | `service_event` + `tasks.outputs` |
| `ai_adoption_rate` | 有 AI 建议的任务中，人工采纳建议数 / 有建议任务数；无建议不计分母 | `tasks.inputs.ai_suggestion` + `service_event`/域审计 |
| `sampling_rate` / `qa_pass_rate` / `rectification_close_rate` | 已抽检数/应可抽检完成数；质检通过数/已出结果数；整改关闭数/整改生成数 | 质检/整改 `tasks` + `service_event(qa_result/rectified)` |

> `outcome_reason_code` 统一由域 Adapter 在 `close_work` 时映射域原因码（如费控 `return_reason_code`/`reject_reason_code`）；禁止把用户自由文本直接作为分组键；如需展示说明另走白名单字典。

### 8.11 AI 审核与数字员工边界

**1) AI 审核分层（规则先行）**
```
域事件/任务 → 确定性规则/决策表校验（可解释、可自动）
           ├─ 明确通过/拒绝 → 按域策略执行；全自动仅限域显式授权 + 规则结论 + 审计
           └─ 不确定/高风险 → LLM 预审建议（仅建议）
                             → 人工在任务中查看理由/证据 → 人工执行域动作
```
- `tasks.inputs.ai_suggestion` 结构：`{suggestion, confidence?, rationale, evidence_refs[], model_version, prompt_version, generated_at}`；LLM 不得直接调用域 `transition/action`，不得写 `claim.status`/`finding`/付款结论。
- 全自动通过（低风险简单单据）必须同时满足：① 确定性规则/决策表命中且域配置显式允许 `auto_approve`；② 无未关闭高风险 finding；③ 写 `service_event(auto_resolve)` + 域审计；**LLM 建议不得作为全自动依据**；默认关闭自动过单。
- AI 建议刷新/重算写审计并保留历史版本；超时/异常回退人工，不阻塞队列；输入最小化，敏感/个人信息按平台脱敏策略，不把无权数据送模型。
- 人工推翻 AI 建议时记录原因码（可进入 `ai_adoption_rate` 与质量分析），不改变业务结论的事实归属（仍由域动作产生）。

**2) 数字员工（数智员工）**
- 复用 `tasks.executor_type=agent` 与现有 11 态任务机；不新建数字员工表/状态机/任务类型。
- 数字员工执行域动作必须走域权限 + AI overlay 白名单（write/execute 默认 deny）；每次动作/拒绝写审计（含 agent 标识、模型/提示版本、trace_id）。
- 数字员工只能作为队列候选人/执行人；`executor_candidates` 与容量/技能排序同人工规则；失败/超时按任务重试/fallback，不直接改域状态。
- 可解释性：任务 `inputs.ai_suggestion`/`outputs` 保存理由与证据引用；工作台同时展示 AI 建议与规则命中结果，人工可一键采纳（调用域动作）或修正。
