# Oracle Fusion 售后服务（After-Sales Service）深度研究：Service · Field Service · Service Logistics · Depot Repair · Retail OMS Returns

> 日期：2026-12-17
> 目的：盘清 Oracle Fusion 售后服务的核心对象、权益判定与「服务 ↔ 备件 ↔ 返修 ↔ 订单 ↔ 结算」融合链路，对照本项目既有 `service_request` / `work_order` / `equipment` / `sla_coverage` / `case` / 退货与红字票据底座，给出差距清单与分期建议。
> 范围：Oracle Fusion Cloud Service（Service Center / Field Service）、Service Logistics（含 Depot Repair、Parts Exchange、Route Customer Returns）、Order Management / Inventory / Receivables / Tax 接缝，以及 Oracle Retail OMS 的 Returns & Refunds 三段式。**不含** EBS 旧版 Depot Repair（`docs.oracle.com/cd/E26401...`）与纯 CRM 营销/客户主数据。
> 置信度口径：**高** = 厂商官方文档原文；**中** = 官方帮助中心 / 开发者文档可推；**低** = 第三方资料或推断。文中「【推】」= 本文推断，非厂商文档原文。

---

## 0. 结论先行

| # | 结论 | 置信度 | 本项目落点 |
|---|---|---|---|
| 1 | Fusion 的「售后服务」不是一个模块，而是**四层组合**：Fusion Service（请求 / 工单 / 权益）+ Field Service（现场执行）+ Service Logistics（备件、debrief、计费）+ Depot Repair（返修 RMA），再经 Order Management / Inventory / Receivables / Tax 落单、扣库、开票、计税 | 高 | 售后应作为**跨域编排**，不是新建单一「售后单」 |
| 2 | 售后三张主单：**Service Request**（需求/故障/维修申请）→ **Work Order**（执行派工）→ **RMA Sales Order**（退运 / 返修 / 换件）；资产（Installed Base）与权益（Entitlement）决定「免费还是收费、覆盖什么」 | 高 | `service_request`、`work_order` 已有；缺 RMA 与 entitlement |
| 3 | 权益是三路径判定：保修 / 订阅 / 服务合同（Entitlement + Milestone）→ 合同内服务；否则单次收费；Milestone 即对响应/解决的 SLA 承诺 | 高 | `sla_coverage` 只解决 SLA，不解决权益（spec-shared 已列 S11） |
| 4 | 备件与退运都经 **Order Management 落单**：RMA 是销售订单（负额 / RETURN 行类别），不是独立库存单；收货与发运反向更新 Installed Base 与订阅合同 | 高 | 退货/换货应复用 `sales_order` / 退货链；不建第二套单据 |
| 5 | **Parts Exchange**：SR 下同时生成退回 RMA 与替换件发运单，两行关联；收、发各自回写资产与保修/订阅 | 高 | 换货/换件的「两单关联」可落到 doc_flow 关联 |
| 6 | **Depot Repair 标准链路**：SR 校验保修/合同 → 诊断 → 建 RMA 销售订单并给客户 RMA 号 → 返修仓收货 → 按 work definition 建维修工单 → 技师维修并记 debrief → Create Charges → Post 生成 bill-only 销售订单行 → OM 发运修复件并开票 | 高 | `work_order(order_type='repair')` 已有骨架，缺 RMA、返修仓与 debrief→计费 |
| 7 | 费用产生于 **debrief**（工时、用量/回收备件、费用），再聚合为 charges；两类 SAC 分工：Depot Repair Logistics（零收费，管退/发运）、Depot Repair（计费，映射 resource activity）；**charges Post 后不可改**；税经 Fusion Tax/Pricing 进 Receivables | 高 | 计费应「先归集后出单」，且过账后只能红冲 |
| 8 | **Route Customer Returns**：SR Parts tab → Add Part（SAC / 退货原因 / 路由规则决定目标仓）→ Order 生成 RMA 负额行 → 收货后生成 credit invoice；是「客户退回备件进退货仓」的标准化入口 | 高 | 对应我方「服务场景的客户退件」缺口 |
| 9 | Fusion Service ↔ Field Service 是**跨系统异步集成**：Fusion WO 触发 Field Service activity；Fusion 侧 Update / Reschedule / Cancel，Field Service 侧 Update / Move / Start / Suspend / Cancel / Not Done / Complete 回写 WO，经 Oracle Integration 同步，不是同库事务 | 高 | 现场派工只能做「外部事件回写」边界，不做内嵌调度引擎 |
| 10 | Installed Base 是**全局 opt-in** 的资产模型，与默认 Asset 模型不可混用；上资产模型前必须先定，否则会两套资产并行 | 高 | 对应我方 `equipment` 资产域；应作为唯一资产真源 |
| 11 | 对本项目：SR / WO / 设备 / SLA / 服务事件 / 服务目录 / case / 退货 / 红字票据底座已齐，**缺 4 块**：① 权益判定（entitlement）② RMA / 返修闭环 ③ debrief / charges → 收费单 ④ 备件需求寻源；另有现场派工与售后工作台 UI | 高 | 见 §5 差距表 |
| 12 | 落地原则：**不建第二套订单 / 库存 / 红字**——RMA、收费单、维修领料分别映射到既有 `sales_order`、`customer_invoice`、`requisition` / `inventory_issue` 语义，只新增「权益与返修闭环」必要对象 | 推 | §6 分期 |

---

## 1. 能力地图：Fusion 售后服务由哪几块拼成

| 能力块 | 官方文档域 | 核心职责 | 主要承载对象 |
|---|---|---|---|
| Fusion Service（Service Center） | `fusion-service/fauec`、Service Center Redwood Guide | 受理服务请求、建工单、挂权益与 SLA、知识/全渠道受理 | Service Request、Work Order、Entitlement、Knowledge |
| Field Service | `fusion-service/faiec`（Overview of Oracle Field Service） | 现场技师执行：路线、派工、现场状态、回写 | Activity（Field Service 侧）↔ Work Order（Fusion 侧） |
| Service Logistics | `service-logistics/fasul` | 为 SR/WO 订备件、现场/车尾库存、debrief、费用与计费 | Parts Requirement、Debrief、Charges |
| Depot Repair | `service-logistics/fasul`（Overview of Depot Repair） | 返修退货授权、返修仓收货、维修工单、修复发运、开票 | RMA Sales Order、Repair Work Order、Debrief/Charges |
| 订单 / 库存 / 财务 / 税 | Order Management、Inventory、Receivables、Fusion Tax | RMA 与发运行、扣库/入库、bill-only 开票、贷项、税 | Sales Order Line、Shipment/Receipt、Invoice、Credit Memo |
| Retail OMS Returns | `retail-oms-suite-cloud/.../returnsRefunds.htm` | 零售退货三段：授权 → 退货入库 → 客户贷项 | Return Authorization、Receipt、Credit |

> 读法：Fusion 把「售后」拆成**服务受理（Service）」+「执行（Field/Depot）」+「物资与计费（Logistics）」+「交易与账务（OM/AR）」四段；每段都有明确单据，段间靠「来源单据 + 行关联 + 状态回写」缝合【高】。

---

## 2. Fusion Service 核心对象与规则

### 2.1 Service Request（服务请求）

- 全渠道受理入口，承载问题描述、类别、标题、客户与联系人等；有自己的生命周期（受理 → 处理/分派 → 解决 → 关闭）【高（存在与职责）/ 中（状态细分随版本 UI）】。
- SR 是「需求与记录」层：维修、投诉、咨询、备件需求都从 SR 发起；它本身不是执行单，执行落到 Work Order / Field Service Activity / RMA【高】。
- 官方来源：[Using Service Center](https://docs.oracle.com/en/cloud/saas/fusion-service/fauec/toc.htm)、[Using Service Center in the Redwood User Experience (PDF)](https://docs.oracle.com/cd/G12028_01/trans/F77886-03/using-service-center-in-the-redwood-user-experience.pdf)。

### 2.2 Work Order（服务工单）

- Work Order 记录客户联系方式、服务地点、工作类型、排程时间、**SLA milestone（如 resolution due）**、产品维护信息（资产/序列），并在需要现场服务时触发 Field Service activity【高】。
- 来源：[Overview of Work Orders](https://docs.oracle.com/en/cloud/saas/fusion-service/faefs/overview-of-work-orders.html)。
- 对我方映射：`work_order` 的 `order_type ∈ service / repair / install / maintenance / production`、`schedule_id` 强制 `schedule_kind='service'`、`coverage_id`、`equipment_id`、`budget_amount`（超预算审批 `WO_OVER_BUDGET`）已经对标；`sla_milestone` + `service_event` 承载里程碑推进，`Waiting` 暂停计时（R-ST-0..8）【证据：`meta/schemas/work_order.yaml`】。

### 2.3 Installed Base（客户资产 / 装机基础）

- Fusion 的 Installed Base 是**客户侧资产模型**：记录客户拥有/使用的资产（序列化或非序列化）、资产关系与维护信息；可被 SR、WO、Entitlement、RMA、订阅合同引用【高（模型定位）/ 中（字段粒度）】。
- 官方明确：Installed Base 是**全局 opt-in** 能力，启用后不能与默认 Asset 模型混用【高】。
- 资产变更可由 Order Management 的发运/收货联动更新（如修复件发运、退件收货）【高，见 Depot Repair 与 OM 文档】。
- 来源：[Overview of Oracle Field Service](https://docs.oracle.com/en/cloud/saas/fusion-service/faiec/overview-of-oracle-field-service.html)、Service Logistics 文档集中的 Installed Base 说明。

### 2.4 Entitlement / Coverage / Milestone（权益、覆盖、承诺）

| 概念 | 含义 | 关键点 |
|---|---|---|
| Entitlement | 客户/资产享有的服务权益 | 决定「是否覆盖、覆盖哪些服务、是否收费」；是售后受理与 WO 的前置判定 |
| Milestone | 对服务级别的承诺（如响应/解决时限） | 是权益的一部分，落到 WO 上形成 resolution due 等时限 |
| Standard Coverage | 标准覆盖模板 | 预先定义可复用的覆盖与 milestone 组合 |
| Default Coverage | 默认覆盖 | 未命中特定合同时的兜底 |
| Subscription Coverage / Service Contract | 按资产/订阅/服务合同授予的覆盖 | 新客户默认走 Subscription Management 的订阅模式 |

- 来源：[Entitlements Background and Terminology](http://docs.oracle.com/en/cloud/saas/fusion-service/fafqa/entitlements-background-and-terminology.html)。

### 2.5 三条收费路径（权益判定输出）

| 路径 | 触发条件 | 客户收费 | 我方对应 |
|---|---|---|---|
| 保修内 | 资产在保修期/保修范围内 | 免费（受权益约束，可能限次数/范围） | 缺：entitlement 判定；`equipment` 无保修期字段（需核） |
| 合同内 | 订阅/服务合同有效且覆盖该服务 | 已付费（合同层收入） | 合同域已有骨架，缺「合同 → 服务覆盖」映射 |
| 单次收费 | 无权益或超出覆盖 | 建收费行（bill-only 订单行 / 服务订单） | 缺：服务完成后生成收费单的闭环 |

---

## 3. 融合链路（重点）

### 3.1 Service ↔ Field Service

```
Fusion Service                        Oracle Integration              Oracle Field Service
  Work Order  ── 创建/派发 ──────────────────────────────────────▶  Activity
  更新/改期/取消（Update / Reschedule / Cancel）── 同步 ─────────▶  Activity 更新
  WO 状态 ◀── 回写 ─────────────────────────────────────────────  Update / Move / Start /
                                                                   Suspend / Cancel /
                                                                   Not Done / Complete
```

- 两侧是独立产品，通过 Oracle Integration 做动作级同步；Fusion 侧重工单与 SLA，Field Service 侧重技师、路线、现场作业状态【高】。
- 来源：[Overview of Oracle Field Service](https://docs.oracle.com/en/cloud/saas/fusion-service/faiec/overview-of-oracle-field-service.html)。

### 3.2 Service Logistics（备件、debrief、计费）

- 为 SR / WO 创建备件需求，支持现场库存/车尾库存、寻源与补货；主要角色包括 field service administrator、technician、depot repair manager【高】。
- **Debrief**：技师回填实际工时、使用/回收的备件、费用；debrief 是费用归集的事实来源；后续 Create Charges → Post 转为可开票行【高】。
- 来源：[Using Service Logistics (PDF)](https://docs.oracle.com/en/cloud/saas/service-logistics/25d/fasul/overview-of-managing-work-orders-charges-and-billing.html)（Managing Work Orders, Charges, and Billing）。

### 3.3 Depot Repair 端到端

按官方概览与 RMA 创建文档整理【高】：

| 步骤 | 系统/角色 | 动作 | 产出 |
|---|---|---|---|
| 1 | Fusion Service | 建 SR，校验保修 / 服务合同（权益） | SR |
| 2 | 服务/返修团队 | 诊断，确定返修 | 诊断结论 |
| 3 | Order Management | 建 RMA Sales Order（对应 shipment order line），向客户提供 RMA 号；RMA 也可从 OM / 接口进入（行类别 RETURN，行类型须绑定 Depot Repair Logistics 业务过程的 RETURN SAC） | RMA 号 + 销售订单行 |
| 4 | 返修仓（depot 库存组织） | depot repair manager 查询 RMA，收货 | 收货记录，更新 Installed Base / 订阅（如需） |
| 5 | 返修仓 | 按 work definition 建维修工单并派技师（dispatch list）；一张 RMA 可拆多张维修工单，支持多地点调拨 | Repair Work Order |
| 6 | 技师 | 执行维修，在 Maintenance Management 记 debrief（工时、用量/回收备件、费用） | Debrief |
| 7 | 返修经理 | Create Charges → Post，按 debrief 生成 labor / parts / expenses 收费行 | 收费行（Post 后不可编辑） |
| 8 | Order Management | Post 生成 **bill-only 销售订单行**；修复件发运并开票；退/发运行保持关联 | 发运单 + 发票（Receivables） |
| 9 | Tax / Pricing | 税务经 Get Tax Determinants Tax API 调 Fusion Tax / Pricing，进入 Receivables | 税额与应收 |

- 两类 SAC（Sales Agreement Category）分工：**Depot Repair Logistics**（零收费，用于退回/发运）；**Depot Repair**（计费，映射 resource activity）【高】。
- RMA 来源：SR Parts tab、Create Part Requirements、OM；序列化/资产跟踪数量可 > 1【高】。
- 来源：[Overview of Depot Repair](https://docs.oracle.com/en/cloud/saas/service-logistics/25c/fasul/overview-of-depot-repair.html)、[Create a Depot Repair RMA](https://docs.oracle.com/en/cloud/saas/service-logistics/25c/fasul/create-a-depot-repair-return-material-authorization.html)。

### 3.4 Parts Exchange（换件）

- 在 SR 下创建：一张**退回 RMA** + 一张**替换件发运单**，两行互相关联；源行经自动寻源 / Order 落单；收货与发运分别更新 Installed Base、订阅/保修；退货原因来自 Return Reason lookup【高】。
- 来源：[Exchange Parts](https://docs.oracle.com/en/cloud/saas/service-logistics/25c/fasul/exchange-parts.html)。

### 3.5 Route Customer Returns（客户退件路由）

- SR → Parts tab → Add Part（填 SAC、退货原因，按路由规则决定目标仓）→ Order 生成 **RMA（负金额行）** → 收货 → 生成 **credit invoice**（贷项）【高】。
- 即「客户退回备件」的标准化三段：授权（RMA）→ 收货入库 → 贷项；与 Retail OMS 的退货三段同构【高】。
- 来源：[Route Customer Returns](https://docs.oracle.com/en/cloud/saas/service-logistics/26a/fasul/route-customer-returns.html)。

### 3.6 账实边界总图

```
                     ┌───────────── Fusion Service ─────────────┐
 客户/渠道 ──▶ Service Request ──▶ Work Order ──▶ Field Service Activity
                     │                  │
                     │                  ├─▶ 备件需求 ─▶ Order Management ─▶ Inventory（发料/回库）
                     │                  └─▶ Debrief ─▶ Charges ─Post─▶ bill-only SO 行 ─▶ Receivables
                     │
                     └─▶ Depot Repair：RMA Sales Order（RETURN 行）
                              ─▶ 返修仓收货 ─▶ 维修工单 ─▶ Debrief/Charges
                              ─▶ 修复件发运 ─▶ OM 发运单 ─▶ 发票
```

- Installed Base 与订阅合同由「收货 / 发运」事件驱动更新，不由服务单直接改资产字段【高】。
- OM 指南明确建议在返修/备件退回的收货之后加入 Asset Management 步骤（更新资产）【高，来源：[Order Management](https://docs.oracle.com/en/cloud/saas/service-logistics/25c/fasgs/order-management.html)】。

---

## 4. 退货 / 换货 / 维修三类售后形态映射

| 形态 | 触发 | 实物流动 | 执行载体 | 资金/账务 | Fusion 口径来源 |
|---|---|---|---|---|---|
| 商品退货（零售原路退） | 消费者退货 | 门店/仓收货 → 回库或冻结 | Return Authorization / 交易退货 | 原路退款 / 贷项 | Retail OMS 三段、Xstore 退货（另见 [research-retail-returns-2026-12-15.md](file:///d:/filework/excel-to-diagram/docs/specs/research-retail-returns-2026-12-15.md)） |
| 服务备件退回 / 贷项 | 客户退回备件 | 路由到目标仓 → 收货 | RMA（负额行） | credit invoice 贷项 | Route Customer Returns |
| 换货 / 换件 | 以新换旧 | 退件回 + 替换件发运，两行关联 | RMA + 替换件发运单 | 补差 / 零额 / 合同内 | Parts Exchange |
| 返修（Depot） | 设备故障返修 | 客户退运 → 返修仓收货 → 维修 → 发运 | RMA SO + 维修 WO | debrief 计费（bill-only 行）或契约内免费 | Overview of Depot Repair |
| 现场维修（Field） | 上门维修/保养 | 备件发到技师/车尾库；消耗后回填 | WO + Field Service Activity | debrief → charges | Overview of Work Orders / Field Service |
| 服务退货（纯服务无实物） | 服务未履约/多开票 | **无实物流** | 仅红字票据（贷项 / 采购红字） | 红字贷项 | 我方 [spec-service-return-2026-11-19.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-service-return-2026-11-19.md) |

关键判断：

1. **实物退回 ≠ 维修**：RMA 负责「实物收回」，维修工单负责「修」，收费单负责「算钱」，三者是关联但独立的单据【高】。
2. **换件 = 两行关联**（退回收紧 + 替换发运），不是「负一行冲正」【高】。
3. **纯服务退货仍只走红字**（我方既有决策 D1–D6）；Fusion 的 RMA/Depot 流程不适用无实物服务【推，与我方 spec 一致】。

---

## 5. 与本项目对照

### 5.1 已有底座（证据）

| 能力 | 本项目载体 | 与 Fusion 的对应 | 证据 |
|---|---|---|---|
| 服务请求 + 行（goods/service） | `service_request`、`service_request_line`，取号 `SR-{DATE:yyyymmdd}-{SEQ:6}`，双组织、需求层与 `requisition` 并列 | Service Request | [service_request.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/service_request.yaml) |
| 服务目录 | `service_catalog_item` | Service Catalog（目录是入口不报价，S-D6） | [spec-shared-service-center-object-model-2026-10-31.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-shared-service-center-object-model-2026-10-31.md) |
| 服务工单 + 工序/组件/设备/许可/成本 | `work_order`（service/repair/install/maintenance）、`work_order_operation`、`work_order_component`、`work_order_equipment`、`work_order_permit`、`work_order_cost`、`work_order_cost_snapshot` | Work Order / Repair Work Order | `meta/schemas/work_order*.yaml`、[work_order.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/work_order.yaml) |
| 服务工单计划行强制 | `schedule_id` 必填且 `schedule_kind='service'`（R-ST-0），完成不写 `fulfillment_status`，取消同步计划行（R-ST-0..8） | WO 与排程耦合 | [work_order.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/work_order.yaml) |
| 设备（我方 Installed Base 等价物） | `equipment`（`equipment_no` 唯一、安装投影 `equipment_installation`、BOM、停机、序列号唯一且同物料），退役前置校验未关闭工单/case | Installed Base / Asset | [equipment.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/equipment.yaml) |
| SLA 覆盖 + 里程碑 + 服务事件 | `sla_coverage`、`sla_coverage_rule`、`sla_milestone`、`service_event`；`Waiting` 暂停计时，里程碑按业务日历 | Entitlement Milestone + SLA | [sla_coverage.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/sla_coverage.yaml) |
| 受理 / 投诉 / 关联 | `case`、`case_line`、`case_action`、`case_link`、`case_message`、`case_type`；可关联 `inventory_txn`、`service_request` 等 | Service Request / 投诉记录 | `meta/schemas/case*.yaml`、`meta/services/case_service.py` |
| 自助请求 | `self_service_request_payload` | 自助受理 | `meta/schemas/self_service_request_payload.yaml` |
| 零售退货 + 过账 | `retail_returns`、`retail_return_lines`、三段式（授权/收货处置/资金退回）、D-R80..R90、冲正过账 | Retail OMS 三段 + Xstore 退货 | [spec-retail-module-scope-2026-12-13.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-retail-module-scope-2026-12-13.md) |
| 销售/采购退货与红字 | `sales_order.create_return` / `return_order` / `return_delivery` / `return_receipt`、`customer_invoice.create_credit_from_invoice`、`vendor_invoice.reverse` | RMA + Receipt + Credit Memo | [spec-service-return-2026-11-19.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-service-return-2026-11-19.md) |
| 任务 / 审批 / 派工引擎 | `tasks`（11 态、候选池、认领超时、`waiting_approval`）、审批任务；外部劳动力 `external_work_order`（HCM，与制造/服务 `work_order` 分离） | 任务派工与审批 | [spec-shared-service-center-object-model-2026-10-31.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-shared-service-center-object-model-2026-10-31.md)、`meta/schemas/external_work_order.yaml` |

### 5.2 缺口清单

| # | 缺口 | 等级 | 说明 | 建议落点 |
|---|---|---|---|---|
| F1 | **权益判定（entitlement）** | P0 | `sla_coverage` 只定义 SLA 模板，不判定「保修内 / 合同内 / 单次收费」；SR/工单受理时无法自动决定免费或收费。spec-shared 已列 S11 | 新增 `entitlement`（或 `service_entitlement`）+ 判定服务；先只读判定、后自动带出收费策略 |
| F2 | 保修 / 订阅 / 服务合同的覆盖映射 | P0 | `equipment` 有生命周期与安装，但没有保修期/覆盖字段；合同域有合同骨架但未映射「覆盖哪些资产/服务/次数」 | 权益按资产 + 服务类型 + 有效期 + 次数/额度建模；与合同域用引用不复制 |
| F3 | **RMA 对象与返修闭环** | P1 | 无 RMA 号、无返修仓收货-维修-发运的状态链；现有退货链面向销售/零售，不承载「代客维修」 | 新增 RMA 薄对象或复用 `sales_order` RETURN 行 + 返修任务，挂接 SR / WO / 序列号 |
| F4 | 返修仓 / 维修中心组织与派工 | P1 | 无 depot 库存组织概念，无「按 RMA 在返修仓收货 → 派生维修工单 → dispatch list」流程 | 库存组织 + `work_order(order_type='repair')` 派生规则；一 RMA 多工单、多地点调拨 |
| F5 | **Debrief 与费用归集** | P1 | `work_order_cost` / `cost_snapshot` 有成本骨架，但没有技师回填（工时、用量/回收备件、费用）作为计费事实源 | 新增 `service_debrief`（或工单成本明细扩展），区分成本与可计费项 |
| F6 | Charges → 收费单（bill-only 行） | P1 | 无「服务完成/DEBRIEF 过账后生成收费销售订单行」的链路；费用 Post 后不可改只能红冲 | 复用 `sales_order` 服务/费用行 + `customer_invoice` 期次；过账加锁，红字走既有反向引擎 |
| F7 | 备件需求与寻源 / 现场库存 | P1/P2 | 无「SR/WO 派生备件需求 → requisition 寻源 → 发运/领用」链路，无现场库存位 | 复用 `requisition` / `sourcing_rule` / `inventory_issue`；现场库可用库存地点表达，不新建库存表 |
| F8 | Field Service 现场派工与外部同步 | P2 | 无外部技师调度、无动作级回写（Start / Suspend / Complete / Not Done）| 以 `work_order` 为真源，外部派工走事件回写适配器（不内嵌调度引擎） |
| F9 | Parts Exchange（换件两行关联） | P2 | 换货按「退货 + 新单」；缺少「退回行 ↔ 替换发运行」显式关联与自动寻源 | 用单据流/doc_flow 关联两行；换件自动补齐替换需求 |
| F10 | 客户退件路由（Route Customer Returns） | P2 | 服务场景的客户退回备件无「按原因/路由规则选目标仓 → RMA 负额行 → 收货 → 贷项」标准入口 | 复用既有退货收据与贷项引擎，补路由规则与 SR 入口 |
| F11 | 资产自动回写 | P1 | 收货 / 发运 / 换件未联动更新设备安装、序列号归属、保修状态 | OM/退货收货事件驱动 `equipment` / `equipment_installation` 更新（按既有安装投影规则） |
| F12 | 售后工作台 UI / CSAT / 知识 | P1/P2 | 无售后台账 UI（TODOS G-07）；知识库与满意度无载体（spec-shared S6/S8） | 售后工作台合并 SR/WO/RMA/权益视图；知识/CSAT 延后 |

### 5.3 边界提醒

- **RMA 不是我方现有「退货单」的复制品**：`return_order` 属销售实物退货链（`reverse_policy.return_order.enabled=false`），RMA 更接近「带授权号的退运请求 + 关联维修/替换」，应作为独立薄对象或订单行视图，不改变既有退货链规则【推】。
- **服务退货仍只走红字票据**（[spec-service-return-2026-11-19.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-service-return-2026-11-19.md) D1–D6）：Fusion 的 Depot/RMA 只适用于有实物的返修/换件/备件退回；纯服务退货不借 RMA 造物流段【推】。
- **不建第二套收费单**：Fusion 的 bill-only 销售订单行在我方就是 `sales_order` 的服务/费用行 + `customer_invoice`；charges 只是「收费行草稿」，过账后不可改、只能红冲，与现有财务纪律一致【推】。

---

## 6. 分期建议（供立项参考）

### P0 — 权益与入口裁决（先定规则，不动大表）

- 目标：SR/工单受理时能回答「这台设备这项服务是否免费、覆盖几次、走哪条收费路径」。
- 范围：`entitlement`（资产 × 服务类型 × 有效期 × 次数/额度）+ 判定服务（只读）；`sla_coverage` 继续只管 SLA，不混入权益；合同/订阅只做引用。
- 验收判据：同一 SR 在「保修内 / 合同内 / 无权益」三种输入下输出三条路径；无权益时关联出收费单草稿指向；判定结果落 SR/WO 引用字段（不复制权益明细）。

### P1 — 返修闭环与收费（Depot + debrief）

- 目标：跑通「SR → RMA → 返修仓收货 → 维修工单 → debrief → 收费行 → 发运/开票」最小闭环。
- 范围：RMA 薄对象（或订单行视图）+ 返修派生工单 + `service_debrief`（工时/用量/回收备件/费用）+ charges 过账到 `sales_order` / `customer_invoice`；资产在收货/发运时回写；一 RMA 多工单、支持多地点调拨标记。
- 验收判据：返修全链路状态可追踪；charges 过账后不可改、红冲可逆；修复件发运触发资产状态与序列归属更新；未 `issued` 单可作废/冲正。

### P2 — 备件、现场与换件

- 目标：补齐备件需求寻源、现场派工回写、换件关联、客户退件路由。
- 范围：SR/WO → `requisition` 行（备件需求）+ 现场库存地点；Field Service 风格事件回写适配器；Parts Exchange 两行关联；Route Customer Returns 路由规则 + credit invoice 复用。
- 验收判据：备件需求不绕过寻源；外部技师动作可回写 WO 且幂等；换件两行可互相追溯；客户退件收货后生成贷项并非库存直接调账。

---

## 7. 待裁决问题

| # | 问题 | 默认建议 |
|---|---|---|
| Q1 | 权益判定放在 SR 受理、WO 生成，还是两者都做（快照）？ | 两者都做：SR 判定给出路径，WO 固化判定快照，后续变更不追溯已开工单 |
| Q2 | 权益独立建对象，还是复用合同行 + 扩展属性？ | 独立 `entitlement`（资产 × 服务），合同只被引用；避免把保修/订阅/默认覆盖硬塞进合同表 |
| Q3 | RMA 独立对象，还是复用 `sales_order`（RETURN 行）？ | 先做 RMA 薄对象（号 + 状态 + 关联 SR/资产/序列），实物流转复用订单/收货/发运，不造第二套库存 |
| Q4 | 服务收费行是否新建「服务收费单」？ | 不建；复用 `sales_order` 服务/费用行 + `customer_invoice`，charges 仅作草稿事实 |
| Q5 | 返修仓用库存组织表达，还是新建 depot 对象？ | 库存组织 + 库存地点，不新建仓对象；depot 作为组织属性/类型 |
| Q6 | 现场派工一期是否做？ | 不做内嵌调度，只做外部系统事件回写边界（P2） |
| Q7 | 换件是否自动生成替换需求？ | 是，但需寻源校验；退货行与发运行强制互链，禁止只有一侧 |
| Q8 | 售后工作台先做后端台账视图还是 UI？ | 先做聚合只读视图（复用元数据搜索），UI 随 TODOS G-07 统一排期 |

---

## 8. 官方来源与置信度

| 主题 | 文档 | 链接 | 置信度 |
|---|---|---|---|
| Service Center / Service Request | Using Service Center | https://docs.oracle.com/en/cloud/saas/fusion-service/fauec/toc.htm | 高 |
| Service Center（Redwood） | Using Service Center in the Redwood User Experience (PDF) | https://docs.oracle.com/cd/G12028_01/trans/F77886-03/using-service-center-in-the-redwood-user-experience.pdf | 高 |
| Work Orders | Overview of Work Orders | https://docs.oracle.com/en/cloud/saas/fusion-service/faefs/overview-of-work-orders.html | 高 |
| Entitlements / Milestone / Coverage | Entitlements Background and Terminology | http://docs.oracle.com/en/cloud/saas/fusion-service/fafqa/entitlements-background-and-terminology.html | 高 |
| Installed Base / Field Service | Overview of Oracle Field Service | https://docs.oracle.com/en/cloud/saas/fusion-service/faiec/overview-of-oracle-field-service.html | 高 |
| Service Logistics 总览 | Using Service Logistics（Managing Work Orders, Charges, and Billing） | https://docs.oracle.com/en/cloud/saas/service-logistics/25d/fasul/overview-of-managing-work-orders-charges-and-billing.html | 高 |
| Depot Repair | Overview of Depot Repair | https://docs.oracle.com/en/cloud/saas/service-logistics/25c/fasul/overview-of-depot-repair.html | 高 |
| Depot Repair RMA | Create a Depot Repair Return Material Authorization (RMA) | https://docs.oracle.com/en/cloud/saas/service-logistics/25c/fasul/create-a-depot-repair-return-material-authorization.html | 高 |
| Parts Exchange | Exchange Parts | https://docs.oracle.com/en/cloud/saas/service-logistics/25c/fasul/exchange-parts.html | 高 |
| Route Customer Returns | Route Customer Returns | https://docs.oracle.com/en/cloud/saas/service-logistics/26a/fasul/route-customer-returns.html | 高 |
| OM ↔ Asset 回写建议 | Order Management（Service Logistics 集成） | https://docs.oracle.com/en/cloud/saas/service-logistics/25c/fasgs/order-management.html | 高 |
| Retail OMS Returns | Returns and Refunds | https://docs.oracle.com/en/industries/retail/retail-oms-suite-cloud/26.2.301.0/rommh/returnsRefunds.htm | 高 |

> 说明：EBS 旧版 Depot Repair 文档（`docs.oracle.com/cd/E26401_01/...`）流程与 Fusion 版不同（旧版基于 EBS Order Management / Inventory），本文不采用。部分 Fusion 表单/状态细粒度名称随季度版本调整（25c/25d/26a 路径可见），涉及 UI 状态命名的推断均标【中】或【推】。
