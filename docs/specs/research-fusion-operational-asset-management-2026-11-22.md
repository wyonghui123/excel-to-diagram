# Oracle Fusion 业务资产管理（Installed Base + Maintenance / EAM）：流程、对象关系与业务逻辑

> 版本 v1.0 · 2026-11-22 · 性质：只读研究（不含代码改动、不提交）
> 关联：[research-fusion-asset-management-2026-11-22.md](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-asset-management-2026-11-22.md)（模块总览）、[research-fusion-asset-management-deep-dive-2026-11-22.md](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-asset-management-deep-dive-2026-11-22.md)（**财务侧** FA 深度）、[research-fusion-asset-handoff-2026-11-22.md](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-asset-handoff-2026-11-22.md)（财务交接面）、[research-sap-operational-asset-management-2026-11-22.md](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-operational-asset-management-2026-11-22.md)（**SAP 对标**：功能位置/设备、维护计划/订单/通知）、[spec-asset-management-domain-model-2026-11-22.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-asset-management-domain-model-2026-11-22.md)（统一对象/关系/流程/业务逻辑草案）、[research-eam-vendors-benchmark-2026-11-22.md](file:///d:/filework/excel-to-diagram/docs/specs/research-eam-vendors-benchmark-2026-11-22.md)（头部 EAM 横向研究：Maximo / HxGN / IFS）
> 证据口径：Oracle Supply Chain and Manufacturing 26C《Using Maintenance》（`faumm`）与 Installed Base 相关章节
> 范围：设备/设施/车队的**运营侧**管理——台账、层级、位置、仪表、保养计划、工单、故障、保修；不展开折旧、账簿、分录

---

## 0. 结论摘要

| # | 结论 | 为什么重要 |
|---|---|---|
| 1 | 业务资产的主对象是 **Installed Base Asset**（资产号唯一、≤80 字符），Maintenance 资产是其扩展；财务资产是**另一套**主数据 | 两套资产不是一张表，不能混建 |
| 2 | 运营资产分 **Enterprise Asset** 与 **Customer Asset**：前者必须有运营组织，后者必须有客户与安装/启用日期 | 决定「谁维护、谁付费、保修怎么算」 |
| 3 | Fusion 要求资产**必须挂物料**；企业资产还要求物料是 full lifecycle + serial controlled | 设施/建筑物也要有物料载体；平台若允许非物料资产，是有意分叉 |
| 4 | **资产组（Asset Group）不是保养覆盖范围**：保养计划只按资产 / 物料 / 混合 / 资产路线覆盖 | 这是最常见的建模误解 |
| 5 | **仪表 ≠ 条件监控**：仪表读数只驱动保养预测；阈值/故障触发靠 condition event + operational rules | 两套机制不要混成一套 |
| 6 | 保养策略是四段链：**Work Definition（怎么做）→ Work Requirement（多久做）→ Program（覆盖谁）→ Forecast（何时到期）** | 缺任一段都生成不了正确的工单 |
| 7 | 工单**不是手工关闭**：末道 count point 工序完成即自动 `Completed`；之后 `Close` 才过账成本 | 「完工」和「关单」是两个动作、两个时点 |
| 8 | 工单状态机是受约束的：`Unreleased → Released / On Hold / Canceled`，`Completed → Closed`；**有未决事务不能关单** | 决定按钮可见性与后端守卫 |
| 9 | 资产转移 **≠ 搬家**：库存位置资产必须先做库存移动；未关闭工单不随资产走；跨组织保养需 Program 开关 | 转移会同时触发库存、工单、保养三层约束 |
| 10 | 仪表读数有硬规则：同一资产同一读数时间唯一；连续表升序新值不得小于上次；rollover 只允许特定组合 | 前端必须拦截，否则预测全错 |
| 11 | 保修只覆盖**企业资产**，期限取「时间或仪表」先到者；合同/索赔要跑 ESS，不是自动赔付 | 保修不是工单上的一个勾 |
| 12 | 运营资产 ↔ 财务资产是**带有效期的多对多**：可一个 IB 资产关联多个 FA；位置/退役同步要求 1:1 + 序列控制 + `Eligible to Sync` | 两套资产靠关联桥接，不合并主表 |

---

## 1. 范围与产品边界

### 1.1 运营侧 vs 财务侧

| 维度 | 业务资产管理（本稿） | 财务资产管理（FA，另一稿） |
|---|---|---|
| 回答的问题 | 设备在哪、谁在用、什么时候保养、坏过没有、保修到没到 | 值多少钱、怎么折旧、退役损益、进哪本账 |
| 主对象 | Installed Base Asset / Maintenance Asset | `FA_ADDITIONS_B` + `FA_BOOKS` |
| 核心流程 | 登记 → 建模 → 计量 → 保养 → 工单 → 故障/保修 | 取得 → 调整 → 折旧 → 减值/重估 → 退役 |
| 结果 | 工单历史、故障历史、保养计划执行率 | 折旧、账面净值、分录 |
| 计量单位 | 台/套/序列号/位置/运行小时 | 金额/期间 |

两者**通过关联桥接**，不共用主数据（见 §2.8）。

### 1.2 两类运营资产

| 类型 | 必备信息 | 典型场景 |
|---|---|---|
| **Enterprise Asset** | 运营组织（通常是 maintenance-enabled 组织）；物料须 full lifecycle + serial controlled | 自有设备、产线、车队、设施 |
| **Customer Asset** | 客户、发运日、客户购买日、注册日、安装日、启用日 | 售后设备、保修/订阅、现场服务 |

### 1.3 相邻产品边界

- **Oracle Maintenance**：资产台账、层级、仪表、保养计划、工单、故障、供应商保修（本稿主体）。
- **Field Service / Depot Repair / Service Logistics**：可在其中维护同一资产，但**供应商保修不覆盖**这三类流程，也不覆盖销售订单客户资产。
- **Fixed Assets**：财务侧，独立模块。
- **IoT / 条件监控**：资产可勾选 Enable IoT；connected assets 事件经 operational rules + condition event codes 自动建条件型工单。

证据：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/overview-of-assets.html>、<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/overview-of-supplier-warranty.html>

---

## 2. 对象模型与关系

### 2.1 核心 ER（业务对象，非物理表）

```
Installed Base Asset (assetNumber 唯一)
 ├──1:N── Physical Hierarchy (parent–child，多级，同组织)
 ├──1:N── Logical Hierarchy / Asset Route (仅顶层资产可挂；route 资产在第一层子级)
 ├──N:M── Asset Group (按 group rule 分类；不驱动保养)
 ├──1:N── Asset Meter ──N:1── Meter Template
 │            └──1:N── Meter Reading (读数时间唯一)
 ├──1:N── Maintenance Program coverage（按 asset / item / 混合 / route）
 │            └──1:N── Work Requirement ──1:N── Forecast Due Date ──0..1── Work Order
 ├──1:N── Maintenance Work Order
 │            ├──1:N── WO Operation（至少 1 个 count point，末道必须 count point）
 │            │        ├──1:N── Operation Item（领料）
 │            │        └──1:N── Operation Resource（人/机/工时）
 │            └──1:N── Failure Event
 ├──1:1── Warranty Coverage ──1:N── Contract ──1:N── Claim
 └──N:M── Fixed Asset（带 start/end date，失效后可不重叠重建）
```

### 2.2 资产台账

| 对象 | 粒度 | 关键语义 | 证据 |
|---|---|---|---|
| Installed Base Asset | 资产（assetId / assetNumber） | 资产号唯一、≤80、可改；不填时默认等于系统 id；必须挂物料 | [How You Create an Asset](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-create-an-asset.html) |
| 资产属性 | 资产 | 序列号、制造商、型号、位置、客户/账户、状态、保修起止 | [How You Edit Asset Attributes](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-edit-asset-attributes.html) |
| 零件清单（Parts List） | 资产 | 可更换部件清单，用于维修备件 | [Overview of Assets](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/overview-of-assets.html) |

**规则要点**：

- 可维护资产的序列号在**运营组织内唯一**。
- 企业资产必须满足物料属性：full lifecycle + serial controlled；客户资产必须挂物料。
- 资产号是 UI/报表/保养计划/工单的主标识，但**不是**财务资产号。

### 2.3 层级与分组

| 对象 | 关系 | 规则 |
|---|---|---|
| 物理层级 | 资产 1:N 子资产，多级 | 父子**必须同组织**；子资产继承**顶层父资产**的位置 |
| 逻辑层级 | 跨组织/厂区/车队/巡检路线 | **只有物理层级最顶层资产**可挂逻辑层级 |
| 资产路线（Asset Route） | 路线表头 + 资产 | route 资产只能放在第一层子级 |
| 资产组（Asset Group） | 资产 N:M 组 | 由 group rule 定义；用于订单/订阅/客户资产校验，**不是保养覆盖范围** |

证据：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-edit-asset-hierarchy.html>、<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-manage-an-asset-logical-hierarchy.html>、<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/manage-asset-group-rules.html>

> 设计含义：**「分组」与「保养覆盖」是两个维度**。想按「空压机」统一保养，应把 Program 覆盖到物料/资产，而不是建一个资产组。

### 2.4 计量（Meters）

| 对象 | 粒度 | 关键规则 |
|---|---|---|
| Meter Template | 仪表模板 | 定义 Continuous / Gauge、Absolute / Change、升/降序 |
| Asset Meter | 资产 × 仪表 | 资产上实例化 |
| Meter Reading | 资产仪表 × 读数时间 | **同一读数时间唯一**；连续表升序新值 ≥ 上次；乱序历史读数只能用 Enter Readings 录入，系统会取消并重算后续 |

**Rollover / Reset 限制**：

- Rollover：仅 `Continuous + Absolute + Ascending`。
- Reset：仅升序 `Absolute / Change`。
- 寿命累计值（lifetime）不归零。

证据：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-create-meter-templates.html>、<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/overview-of-meters-for-assets.html>、<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-record-meter-readings-for-an-asset.html>

### 2.5 保养策略：四段链

```
Work Definition（怎么做：工序/物料/资源，带版本）
        ↓
Work Requirement（多久做一次：挂在 Program 下，覆盖 asset / item / 混合 / route）
        ↓
Maintenance Program（覆盖谁：资产/物料/混合/路线 + 日历/仪表/条件触发）
        ↓
Forecast（何时到期）──生成──▶ Work Order（默认 Unreleased / Preventive / Planned）
```

| 对象 | 关键语义 | 证据 |
|---|---|---|
| Work Definition | 工序、物料、资源模板；有版本 | [Overview of Maintenance Work Definitions](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/overview-of-maintenance-work-definitions.html) |
| Work Requirement | 需求状态 `Draft → Ready to Forecast → Active`；首张工单生成后不可删除，只能改或设结束日 | [Overview of Work Requirements](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/overview-of-work-requirements.html) |
| Maintenance Program | 覆盖资产/物料/混合/路线；可组合日历、日间隔、利用率仪表（谁先到算谁）；只配条件事件的需求不参与预测 | [Overview of Maintenance Programs](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/overview-of-maintenance-programs.html) |
| Forecast | 到期预测；不生成过去到期日的工单；Draft / Manual / Allow=No 不生成 | [How You Manage Maintenance Forecasts](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-manage-maintenance-forecasts.html) |

**初始化锚点**（最易错）：日/仪表间隔必须给「上次完成日 + 上次读数 + 预测起始日」，否则会算出大量过去到期的预测行。

**跨组织**：Program 一旦生成首张工单，就不能再切换跨组织开关。

### 2.6 工单

| 对象 | 粒度 | 关键语义 |
|---|---|---|
| Work Order | 工单号（组织内唯一）× 组织 | 类型/子类型、优先级、计划与实际起止、保修维修标识、维修主因 |
| WO Operation | 工单 × 工序序号 | 至少 1 个 count point；**末道必须是 count point**；默认按序报工，例外可配置乱序 |
| Operation Item | 工单工序 × 物料 | 领料/退料需求 |
| Operation Resource | 工单工序 × 资源 | 人/机/工时 |

- 两类工单：**Preventive**（计划保养）、**Corrective**（按需维修/条件触发）。
- 支持：多资产同单、工单分组（OEM 更换、停机检修、车队活动）、文档引用、例外、历史。
- 生成默认值：`Unreleased`、优先级 1、08:00、Preventive / Planned。

证据：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/overview-of-maintenance-work-orders.html>、<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-generate-maintenance-work-orders-based-on-a-forecast.html>

### 2.7 故障与保修

| 对象 | 关键语义 | 证据 |
|---|---|---|
| Failure Set / Failure Code | 故障集、故障/原因/解决/交易码；Failure Set 设为 Yes / Corrective Work Only 时，未录故障数据**不能完工** | [Failure Capture for Work Order Assets](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/failure-capture-for-work-order-assets.html) |
| Failure Event | 是否停机、原因、解决、子资产致因 | 同上 |
| Warranty Coverage | 保修模板；只覆盖企业资产（full lifecycle / maintainable / serial / purchasable） | [How You Manage Warranty Coverages](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-manage-warranty-coverages.html) |
| Contract / Claim | 每资产唯一合同；合同 1:N 权益/索赔；需跑 ESS（合同处理、索赔） | 同上 |

**保修期限**：取「时间或仪表」先到者；覆盖率修改**不回溯**既有合同。

### 2.8 与财务资产的关联

- 关系：**IB 资产 N:M Fixed Asset，带 start/end date**；结束关联后可在不重叠的日期重新关联。
- 位置同步：仅当 IB 资产是序列控制且固定资产数量 = 1 时，支持 Internal Address / Inventory / 调拨单 / 子库存转移的位置同步；需勾选 `Eligible to Sync`。
- 退役同步：FA 退役时可勾选 `Terminate installed base asset`；要求 1:1、全退、`Eligible to Sync`。
- 维护成本若需资本化，必须先有「固定资产上下文」，再走成本转移链路（具体单据链路未验证）。

证据：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-connect-your-installed-base-assets-to-fixed-assets.html>

---

## 3. 端到端流程（业务视角）

```
① 资产登记 ──▶ ② 资产建模 ──▶ ③ 计量与状态 ──▶ ④ 保养策略
   (企业/客户)      (层级/路线/组/零件)   (仪表/读数/位置)     (定义→需求→计划→预测)
                                                                     │
                                                                     ▼
⑨ 保修/索赔 ◀── ⑧ 故障分析 ◀── ⑦ 关单与成本 ◀── ⑥ 工单执行 ◀── ⑤ 工单生成
```

| 步骤 | 输入 | 输出 / 门禁 |
|---|---|---|
| ① 登记 | 物料、序列号、组织/客户、位置 | 资产号唯一；企业资产需 full lifecycle + serial |
| ② 建模 | 父子关系、逻辑层级、路线、组、零件清单 | 同组织、顶层才能挂逻辑层级、route 只能第一层子级 |
| ③ 计量 | 仪表模板、初始读数、位置 | 读数时间唯一；连续表升序不可回退 |
| ④ 保养策略 | 工序模板、需求、Program 覆盖 | 需求 `Active` 才参与预测；初始化锚点必填 |
| ⑤ 工单生成 | Forecast / 手工 / 请求 / 条件事件 | 不生成过去到期；默认 Unreleased |
| ⑥ 执行 | 派工、领料、报工、count point | 至少 1 个 count point；末道必须 count point |
| ⑦ 关单 | 末道完工 → Completed → Close | 有未决事务不能关单；关单才过账成本 |
| ⑧ 故障 | 故障集、故障/原因/解决 | Failure Set 要求时，未录不能完工 |
| ⑨ 保修 | 覆盖、合同、索赔 | 仅企业资产；时间或仪表先到；需跑 ESS |

---

## 4. 状态机

### 4.1 保养工单状态（官方）

```
                 ┌──────────▶ On Hold ──────────┐
                 │               │              │
Unreleased ──────┼──▶ Released ──┴──────────────┼──▶ Completed ──▶ Closed
      │          │       │                      │        ▲
      └──────────┴──▶ Canceled ◀────────────────┘        │
                                                          │
                          末道 count point 工序完成 ──────┘（系统自动）
```

- `Released` 需要工作定义或至少 1 道工序。
- 最后一道 count point 完成 → 系统自动 `Completed`。
- `Completed → Closed`；**有未决事务时禁止 `Released → Unreleased`、`Released/On Hold/Canceled → Closed`**。
- `Closed` 可回到 `Unreleased/Released/Completed/Canceled`，但仅在对应日期存在时。

证据：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-update-work-order-status.html>

### 4.2 保养需求状态

```
Draft ──▶ Ready to Forecast（opt-in）──▶ Active
```

首张工单生成后不可删除，只能修改或设结束日。

### 4.3 预测 → 工单

```
Forecast Due Date ──生成──▶ Work Order（Unreleased / Preventive / Planned）
        │
        └─ 不生成：过去到期 / Draft / Manual / Allow=No
```

---

## 5. 业务硬规则（可直接当校验清单）

| # | 规则 | 证据 |
|---|---|---|
| R1 | 资产号唯一、≤80 字符；不填默认等于系统 id；创建后可改 | How You Create an Asset |
| R2 | 企业资产必须是 full lifecycle + serial controlled 物料；客户资产必须挂物料 | Overview of Assets |
| R3 | 可维护资产序列号在运营组织内唯一 | How You Edit Asset Attributes |
| R4 | 父子资产必须同组织；子资产随顶层父资产位置变更 | How You Edit Asset Hierarchy |
| R5 | 只有物理层级顶层资产可挂逻辑层级；route 资产只能在第一层子级 | How You Manage an Asset Logical Hierarchy |
| R6 | 资产组不驱动保养覆盖；Program 只按资产/物料/混合/路线覆盖 | Manage Asset Group Rules / Overview of Maintenance Programs |
| R7 | 同一资产仪表同一读数时间只能一条；连续表升序新值 ≥ 上次 | How You Record Meter Readings |
| R8 | Rollover 仅 Continuous + Absolute + Ascending；Reset 仅升序 Absolute/Change；寿命累计不归零 | How You Record Meter Readings |
| R9 | 乱序历史读数只能用 Enter Readings 录入，系统取消并重算后续读数 | How You Record Meter Readings |
| R10 | 工单至少 1 道 count point，末道必须 count point；默认按序报工 | Overview of Maintenance Work Orders |
| R11 | 末道 count point 完成自动 Completed；Completed 后才能 Close | How You Update Work Order Status |
| R12 | 有未决事务不能关单；Released 不能退回 Unreleased | How You Update Work Order Status |
| R13 | 关单时才过账成本（物料 + 资源，先转 Costing） | How You Close a Maintenance Work Order |
| R14 | Failure Set = Yes / Corrective Work Only 时，未录故障数据不能完工 | Failure Capture for Work Order Assets |
| R15 | 保修仅企业资产；期限取时间或仪表先到者；覆盖修改不回溯合同 | How You Manage Warranty Coverages |
| R16 | 库存位置资产转移前必须先做库存移动；未关闭工单不随资产走 | Considerations for Transferring an Asset to Another Organization |
| R17 | 跨组织 Program：首张工单生成后不能再切换跨组织开关 | Overview of Maintenance Programs |
| R18 | 预测不生成过去到期日工单；Draft / Manual / Allow=No 不生成 | How You Generate Maintenance Work Orders Based on a Forecast |

---

## 6. 最容易误解的 8 条

1. **资产组 = 保养范围**：错。组用于分类/订单/订阅/客户资产校验；保养覆盖按资产/物料/混合/路线。
2. **仪表 = 条件监控**：错。仪表驱动预测；阈值/故障触发靠 condition event + operational rules。
3. **工单手工关闭**：错。末道 count point 完成即自动 Completed，之后才 Close。
4. **转移 = 改位置字段**：错。库存位置资产要先做库存移动；未结工单留在原组织。
5. **有保修合同 = 自动赔付**：错。需日跑合同处理 ESS、完工后跑索赔 ESS，且范围不含客户销售资产与 FS/Depot/SL。
6. **资产号 = 财务资产号**：错。运营资产号与财务资产号是两套；关联是 N:M + 有效期。
7. **保养需求可以在运行中随意改**：错。首张工单生成后不可删除，只能改或设结束日；跨组织开关也锁定。
8. **仪表读数可以随便补**：错。时间唯一、连续表不可回退；乱序补录会取消并重算后续读数。

---

## 7. 与平台现状的映射

| 运营资产概念 | 平台现状 | 处置建议 |
|---|---|---|
| Installed Base Asset | 无资产对象；有 `serial_number`（物料 + 组织 + 序列唯一） | **新建资产主对象**，序列号作为来源之一；不要把资产合并进序列号表 |
| 物理层级 | 无 | 新建 `asset_relation`（parent/child + 有效期），校验同组织、防循环 |
| 逻辑层级 / 路线 | 无 | P1；可先用 `asset_group` + 路线表 |
| 资产组 | 无 | P1；明确它**不驱动保养** |
| 仪表 / 读数 | 无（`serial_number` 有 usage 状态，无累计读数） | 新建 `asset_meter` + `asset_meter_reading`；读数时间唯一索引 |
| 保养计划 / 需求 / 预测 | 无 | 新建四段链；预测生成可用平台调度器 |
| 保养工单 | 有 `work_order`（`order_type = service / production`） | 新增 `order_type = maintenance` 或独立域；复用工序/物料/资源结构 |
| 故障 | 无 | 新建 `failure_set` / `failure_code` / `asset_failure` |
| 保修 | 无 | P1；可先落覆盖字段 + 到期提醒，不做索赔 |
| IB ↔ FA 关联 | 无 | 方案 A 用交接清单；方案 B/C 用 `asset_fixed_asset_link`（有效期） |
| 采购/收货/库存 | 已有 PO、收货、序列、库存事务 | 新设备入场：采购 → 收货 → 序列 → 建资产；备件领用走库存 |
| 项目 | 已有 `project` / `project_task` | 维修成本可按项目归集（可选） |

**边界提醒**：

- 平台的 `serial_number` 是**运营身份**，不是资产；同一物料可能有序列但不需要按资产管理（如低值备件）。
- 资产可以有非序列化场景（设施/建筑物），但 Fusion 要求资产挂物料；平台若要支持「无物料资产」，需明确这是有意的模型分叉。
- `work_order` 现有 `service / production` 语义与 maintenance 不同：maintenance 有 count point、仪表触发、保修、故障集等专属规则，建议独立域或至少独立子类型，不要硬塞进 service。

---

## 8. 若平台做业务资产管理：最小切分

### P0（台账 + 保养 + 工单）

1. `asset`：资产号唯一、组织、物料、序列、位置、客户/保管人、状态、保修起止。
2. `asset_relation`：父子层级（同组织、防循环、有效期）。
3. `asset_meter` / `asset_meter_reading`：模板、读数、时间唯一、升序校验。
4. `maintenance_program` / `work_requirement` / `maintenance_forecast`：日历 + 仪表触发、提前期、初始化锚点。
5. 工单：复用/扩展 `work_order`，至少 1 个 count point、末道 count point、自动 Completed、Close 过账成本。
6. `asset_failure`：故障集 + 故障事件，按需强制录入。

### P1（保修 + 路线 + 分析）

1. 保修覆盖 / 合同 / 到期提醒（先不做索赔 ESS）。
2. 逻辑层级 / 资产路线 / 巡检。
3. 保养执行率、MTBF/MTTR、故障 Pareto。
4. 与财务资产关联（方案 B/C 时）。

### 不建议在 P0 做

- 条件监控/IoT 自动建单（依赖事件平台）。
- 索赔与合同结算。
- 多组织跨组织保养（先单组织跑通）。
- 维护成本资本化回写财务资产（依赖 GL/FA）。

---

## 9. 待验证清单

- [ ] Maintenance / Installed Base 的**物理表名与视图名**：官方用户指南未公开，勿按 `IB_*` / `WM_*` 猜表；需以目标环境的 REST 资源或 BI 主题区为准。
- [ ] 资产层级是否显式禁止循环引用（文档只说明多级与移动规则）。
- [ ] 是否支持资产借出/归还（check-out / check-in）。
- [ ] 资产「合并」能力（目前仅确认子资产替换、非序列资产拆分、工单 Transform）。
- [ ] 独立的保养「提前期」字段（目前只见 Forecast Horizon Days + Next Work Order 选项）。
- [ ] 维护成本资本化回写 FA 的具体单据与科目链路。
- [ ] 保修索赔 ESS 的作业名与频率。
- [ ] `Asset Group` 在客户资产/订阅场景下的完整校验规则。

---

## 10. 来源

> 以下均来自 Oracle Supply Chain and Manufacturing 26C《Using Maintenance》，基址 `https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/`

- 资产概览：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/overview-of-assets.html>
- 创建资产：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-create-an-asset.html>
- 编辑资产属性：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-edit-asset-attributes.html>
- 编辑资产层级：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-edit-asset-hierarchy.html>
- 逻辑层级：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-manage-an-asset-logical-hierarchy.html>
- 资产组规则：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/manage-asset-group-rules.html>
- 仪表模板：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-create-meter-templates.html>
- 资产仪表概览：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/overview-of-meters-for-assets.html>
- 录入仪表读数：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-record-meter-readings-for-an-asset.html>
- 保养计划概览：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/overview-of-maintenance-programs.html>
- 工作需求概览：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/overview-of-work-requirements.html>
- 维护预测：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-manage-maintenance-forecasts.html>
- 工作定义概览：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/overview-of-maintenance-work-definitions.html>
- 保养工单概览：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/overview-of-maintenance-work-orders.html>
- 工单状态更新：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-update-work-order-status.html>
- 关闭工单：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-close-a-maintenance-work-order.html>
- 按预测生成工单：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-generate-maintenance-work-orders-based-on-a-forecast.html>
- 工单资产故障捕获：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/failure-capture-for-work-order-assets.html>
- 保修覆盖管理：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-manage-warranty-coverages.html>
- 供应商保修概览：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/overview-of-supplier-warranty.html>
- 用运营规则自动建工单：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/use-operational-rules-to-automatically-create-maintenance-work-orders.html>
- 资产跨组织转移注意事项：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/considerations-for-transferring-an-asset-to-another-organization.html>
- IB 资产连接财务资产：<https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumm/how-you-connect-your-installed-base-assets-to-fixed-assets.html>
