# SAP 业务资产管理（S/4HANA Asset Management / 原 PM-EAM）：流程、对象关系与业务逻辑

> 版本 v1.0 · 2026-11-22 · 性质：只读研究（不含代码改动、不提交）
> 关联：[research-fusion-operational-asset-management-2026-11-22.md](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-operational-asset-management-2026-11-22.md)（Fusion 业务侧对标）、[research-fusion-asset-management-2026-11-22.md](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-asset-management-2026-11-22.md)（Fusion 总览）、[research-fusion-asset-management-deep-dive-2026-11-22.md](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-asset-management-deep-dive-2026-11-22.md)（Fusion 财务侧 FA）、[spec-asset-management-domain-model-2026-11-22.md](file:///d:/filework/excel-to-diagram/docs/specs/spec-asset-management-domain-model-2026-11-22.md)（统一对象/关系/流程/业务逻辑草案）、[research-eam-vendors-benchmark-2026-11-22.md](file:///d:/filework/excel-to-diagram/docs/specs/research-eam-vendors-benchmark-2026-11-22.md)（头部 EAM 横向研究：Maximo / HxGN / IFS）
> **证据说明**：本环境可访问 SAP 产品页，但 `help.sap.com` 深链被拦截。因此：产品范围引用 SAP 官方产品页；对象、状态与规则基于 **SAP 标准 PM/EAM 模型**整理，凡标注 `〔待复核〕` 的条目需在 SAP Help Portal 按章名逐条核对后再用于实施。
> 范围：运营侧资产管理——功能位置、设备、层级、安装/拆卸、计量、保养计划、维护订单、维护通知、许可、保修；FI-AA 只讲边界与关联

---

## 0. 结论摘要

| # | 结论 | 为什么重要 |
|---|---|---|
| 1 | SAP 用**双轴模型**：**功能位置（Functional Location）** 是相对固定的空间/功能树，**设备（Equipment）** 是可移动的物理对象；二者用**安装/拆卸 + 使用期**关联 | 这是与 Fusion「单一资产 + 物理/逻辑层级」最根本的差异 |
| 2 | 设备**同一时点只能安装在一个功能位置**；功能位置层级是树，禁止循环 | 决定位置变更必须走「拆卸 + 安装」，而不是改字段 |
| 3 | 设备**可以没有物料**；序列号在物料内唯一；设备号与序列号不是同一个概念 | 设施/建筑物可用设备表达；不要假设「资产必有序列」 |
| 4 | 保养策略是**五段链**：任务清单（怎么做）→ 维护项目（做什么）→ 维护计划（多久做）→ 维护策略/周期（按什么节奏）→ 排程（何时生成订单） | 比 Fusion 的四段链多一层「策略/周期」 |
| 5 | 排程的关键参数是 **call horizon（调用地平线）**、**completion requirement（完成要求）**、**shift（工作日偏移）** | 决定「提前多久生成订单」「上次没完成是否还生成下一单」 |
| 6 | **通知（Notification）是独立对象**，不是工单的前置附件：可先登记故障/需求，再决定是否建单；通知完成 ≠ 订单关闭 | 现实流程是「先报修、后派工」，模型必须允许通知独立存在 |
| 7 | 订单状态是 **CRTD → REL → (PCNF/CNF) → TECO → CLSD**：技术完成（TECO）与财务关闭（CLSD）分离 | 这是 SAP 最值得借鉴的设计：干完活 ≠ 账结完 |
| 8 | **未 REL 不能领料/报工**；**TECO 后才能结算；CLSD 后禁止再改动/过账** | 状态不是标签，是硬门禁 |
| 9 | 计量用 **测量点 + 计数器 + 测量凭证**：计数器读数必须单调不减，更正靠冲销/补录，不能直接改 | 比 Fusion 的 Meter/Reading 更通用（支持上下限、类别） |
| 10 | 故障标准化靠 **通知类型 + 目录（Catalog：代码组/代码）**：故障、原因、活动、任务都可编码 | 这是做 MTBF/ Pareto 分析的前提 |
| 11 | 成本通过**订单结算（settlement）**流向成本中心 / WBS / 资产 / 物料；结算在 TECO 后、CLSD 前 | 与 Fusion「关单即过账成本」的时序不同 |
| 12 | 与 FI-AA 的关联是**设备/功能位置上的资产字段**，不是强制 1:1；折旧与账面仍在 FI-AA | 运营资产与财务资产仍是两套主数据 |

---

## 1. 产品与边界

### 1.1 产品范围

- 官方名称：**SAP S/4HANA Asset Management**，含 Maintenance Management（原 Plant Maintenance / PM）与 Enterprise Asset Management（EAM）能力。
- 覆盖：技术对象（功能位置/设备）、预防性维护、维护处理、维护通知、工作许可。
- 邻接能力：
  - **Linear Asset Management**：管线、道路、轨道等线性资产（线性参考模式 + 标记 + 起止点）。
  - **Predictive Maintenance / APM**：设备健康、风险与预测性维护。
  - **Asset Intelligence Network / Asset Collaboration**：运营方与 OEM 共享资产主数据与故障知识。

证据：<https://www.sap.com/products/erp/asset-management.html>、<https://www.sap.com/products/erp/cloud-erp-private/features/assets.html>、<https://www.sap.com/documents/2022/02/2884a035-187e-0010-bca6-c68f7e60039b.html>

### 1.2 模块边界

| 模块 | 职责 | 与本稿关系 |
|---|---|---|
| **FI-AA** 固定资产 | 资产主数据、折旧、账面价值、资本化 | 设备/功能位置通过「资产」字段挂接；折旧不在本稿 |
| **MM** 物料/库存 | 备件主数据、预留、收发料、库存 | 订单组件领料/退料走 MM |
| **CO** 成本控制 | 订单成本归集、结算规则、差异 | 维护订单结算到成本中心/WBS/资产/物料 |
| **CS** 客户服务 | 客户设备、服务通知、服务订单 | 客户资产场景通常走 CS，不是内部 PM |
| **QM** 质量管理 | 检验批、检验计划 | 校准/检验类维护可集成 |
| **PP** 生产计划 | 工单、能力、BOM | 维护工单与生产工单共享能力/工序概念 |
| **PS** 项目系统 | WBS、项目成本 | 大修/改造可挂 WBS 结算 |

> 边界结论：SAP 的「业务资产」在 PM/EAM；「财务资产」在 FI-AA。两者通过主数据字段和结算规则连接，不合并。

---

## 2. 对象模型与关系

### 2.1 核心 ER（业务对象）

```
Functional Location (功能位置，树形)
 ├──1:N── 子功能位置（禁止循环）
 ├──1:N── Equipment Installation（按使用期）
 │              └── N:1 ── Equipment（设备，可移动）
 ├──1:N── Measuring Point ──1:N── Measurement Document
 ├──1:N── BOM（功能位置 BOM）
 ├──1:N── Maintenance Plan / Item（按对象覆盖）
 └──1:N── Maintenance Notification / Maintenance Order

Equipment (设备)
 ├──N:1── 上级设备（设备层级，可选）
 ├──1:N── Measuring Point ──1:N── Measurement Document
 ├──1:N── BOM（设备 BOM）
 ├──N:M── Material / Serial Number（可无物料）
 ├──1:N── Maintenance Notification
 ├──1:N── Maintenance Order
 └──N:1── FI-AA Asset（资产字段，非强制 1:1）

Maintenance Task List（通用/设备/功能位置）
 └──1:N── Operation ──1:N── Material Component / PRT

Maintenance Plan ──1:N── Maintenance Item ──N:1── Task List
        │                        │
        │                        └──1:N── Maintenance Order / Notification（按调用）
        └──N:1── Maintenance Strategy ──1:N── Maintenance Cycle

Maintenance Order
 ├──1:N── Operation ──1:N── Material Component / PRT / Confirmation
 ├──1:N── Settlement Rule ──▶ Cost Center / WBS / Asset / Material
 └──N:1── Notification（可空；一个订单可关联多个通知）

Maintenance Notification
 ├──N:1── Technical Object（设备/功能位置）
 ├──1:N── Item / Cause / Activity / Task
 └──N:1── Catalog（故障代码、原因代码、活动代码）
```

### 2.2 技术对象：功能位置与设备

| 对象 | 粒度 | 关键语义 | 证据 |
|---|---|---|---|
| Functional Location | 功能位置编号（按结构标识生成） | 空间/功能层级锚点；有类别、计划工厂、工作中心、资产字段 | SAP AM〔待复核〕 |
| Equipment | 设备号（内部/外部编号） | 单台物理对象；有设备类别、物料、序列号、ABC 标识、计划工厂、工作中心、资产字段 | SAP AM〔待复核〕 |
| Installation / Dismantle | 设备 × 功能位置 × 使用期 | 记录「何时装在哪」；同一时点只能装一个功能位置 | SAP PM 标准〔待复核〕 |
| Equipment Hierarchy | 设备父子 | 设备也可组层级（如整机—部件），与功能位置树并行 | SAP PM 标准〔待复核〕 |
| BOM | 设备/功能位置 | 备件结构；订单可展开为组件需求 | SAP PM 标准〔待复核〕 |

**双轴模型怎么理解**：

- **功能位置**回答「这个位置/系统是干什么的」——如「1 号厂房 / 空压系统 / 干燥机」；相对固定。
- **设备**回答「具体是哪台机器」——可拆下、送修、换到另一个位置。
- 位置变更 = 拆卸（结束旧使用期）+ 安装（开始新使用期）；历史可追溯。

### 2.3 计量

| 对象 | 粒度 | 关键规则 |
|---|---|---|
| Measuring Point | 技术对象 × 测量点 | 类别（测量/计数器）、单位、上下限、位置 |
| Counter | 技术对象 × 计数器 | 累计读数（工时/里程/次数），驱动性能型维护 |
| Measurement Document | 测量点 × 时间 | 单次读数；计数器读数必须单调不减；更正走冲销/补录 |

证据：SAP AM「points of asset measurement」〔待复核〕

### 2.4 保养策略：五段链

```
Task List（怎么做：工序 + 物料 + PRT，通用/设备/功能位置三类）
        ↓
Maintenance Item（做什么：挂到维护计划下的具体任务）
        ↓
Maintenance Plan（多久做：时间型 / 性能型 / 条件型 / 多计数器）
        ↓
Maintenance Strategy + Cycle（按什么节奏：如 1-2-3 周期组合）
        ↓
Scheduling（何时生成：call horizon + completion requirement + shift）
```

| 对象 | 关键语义 | 证据 |
|---|---|---|
| Task List | 可复用作业模板；三类：通用、设备、功能位置 | SAP AM「reusable maintenance task lists」 |
| Maintenance Plan | 计划头：计划类别、排程参数、调用对象 | SAP AM「preventive plans」 |
| Maintenance Item | 计划下的任务行：对象、任务清单、周期、偏移 | SAP PM 标准〔待复核〕 |
| Maintenance Strategy | 周期组合（如按天/按计数器），可分配给计划 | SAP PM 标准〔待复核〕 |
| Scheduling | call horizon（提前生成窗口）、completion requirement（上次未完成是否继续）、shift（工作日偏移） | SAP PM 标准〔待复核〕 |

**与 Fusion 的差异**：Fusion 是 Program → Requirement → Forecast；SAP 多一层「策略/周期」，且把「任务清单」独立成可复用对象，计划只引用它。

### 2.5 维护订单

| 对象 | 粒度 | 关键语义 |
|---|---|---|
| Maintenance Order | 订单号 × 工厂 | 订单类型、对象、优先/优先级、计划与实际日期、结算规则 |
| Operation | 订单 × 工序 | 工作中心、时长、控制码（是否外协/是否报工） |
| Material Component | 订单/工序 × 物料 | 预留、领料/退料、备件 |
| PRT | 订单 × 生产资源/工具 | 专用工具、模具 |
| Confirmation | 订单 × 工序 × 时间 | 工时、数量、剩余工时；影响 PCNF/CNF |
| Settlement Rule | 订单 × 接收方 | 成本中心 / WBS / 资产 / 物料 / 订单 |

- 订单类型（如 PM01/PM02…，可配置）决定编号段、状态参数文件、结算规则、计划标识、驻留时间。
- 支持：多对象订单、外协工序、 refurbishment（翻新）订单、校准/检验订单。
- 成本：物料 + 内部作业 + 外协 + 间接费用，最终结算到接收方。

证据：SAP AM 订单页、SAP PM 标准〔待复核〕

### 2.6 维护通知与故障

| 对象 | 关键语义 |
|---|---|
| Maintenance Notification | 故障/需求/活动登记；可独立于订单存在 |
| Notification Type | 决定目录配置、状态参数文件、伙伴、任务；可要求必录故障代码 |
| Item / Cause / Activity / Task | 通知内的故障项、原因、措施、后续任务 |
| Catalog（代码组/代码） | 故障代码、原因代码、活动代码的标准化字典 |

- 常见通知类型：故障报告（M1）、维护请求（M2）、活动报告（M3）；S* 为客户服务，Q* 为质量通知（以配置为准）〔待复核〕。
- 通知状态：未处理 / 处理中 / 已完成 / 关闭（以状态参数文件为准）〔待复核〕。
- 通知「完成」与订单「关闭」是两条独立流程；通知可不建单，订单也可不挂通知。

### 2.7 许可、工作中心、保修

| 对象 | 作用 |
|---|---|
| Permit / Work Clearance（WCM） | 安全许可、隔离、挂牌上锁；与订单/工序绑定 |
| Work Center | 维护工作中心：能力、可用产能、工时公式 |
| Warranty | 设备/序列号上的保修主数据；保修期、计数器上限；索赔通常走 CS |

SAP AM 产品页提到工作中心与许可能力；细节〔待复核〕。

### 2.8 与 FI-AA 的关联

- 设备主数据与功能位置都有「资产」字段（账户分配），可挂 FI-AA 资产号；**不是强制 1:1**。
- 折旧、账面价值、资本化仍在 FI-AA；PM 不计算折旧。
- 维护成本资本化：通过订单结算规则结算到资产（或在建工程），再由 FI-AA 资本化；具体链路〔待复核〕。
- 设备退役与资产退役是否联动，取决于配置；标准 PM 不自动退役 FI-AA 资产〔待复核〕。

---

## 3. 端到端流程

```
① 建模            ② 需求/故障          ③ 计划              ④ 排程
功能位置树    ──▶  通知（可选）    ──▶  维护计划/项目   ──▶  call horizon
设备安装/拆卸      或直接建单            任务清单/策略        生成订单（CRTD）
                                                              │
                                                              ▼
⑧ 关闭 CLSD ◀── ⑦ 结算 ◀── ⑥ TECO ◀── ⑤ 执行（REL → 领料/报工/确认）
```

| 步骤 | 输入 | 输出 / 门禁 |
|---|---|---|
| ① 建模 | 功能位置结构标识、设备类别、物料/序列 | FL 树无循环；设备同一时点只装一个 FL |
| ② 需求 | 通知类型、对象、故障代码、优先级 | 通知可无订单；必录代码由通知类型控制 |
| ③ 计划 | 任务清单、维护项目、策略/周期 | 任务清单可复用；计划可停用 |
| ④ 排程 | 上次完成日/读数、call horizon、shift | 未完成是否继续由 completion requirement 决定 |
| ⑤ 执行 | 释放、领料、外协、报工 | **未 REL 不能领料/报工** |
| ⑥ TECO | 工序确认/强制作技术完成 | 技术完成，仍可结算/补记成本 |
| ⑦ 结算 | 结算规则 | 结算到成本中心/WBS/资产/物料 |
| ⑧ CLSD | 结算完成 | 财务冻结，禁止再改动/过账 |

---

## 4. 状态机

### 4.1 维护订单

```
CRTD（创建）──▶ REL（释放）──▶ PCNF（部分确认）──▶ CNF（已确认）
   │               │                                    │
   │               ├──▶ TECO（技术完成）◀───────────────┘
   │               │          │
   └──▶ Cancelled  └──────────┴──▶ CLSD（关闭，需结算完成）
```

| 状态 | 允许 | 禁止 |
|---|---|---|
| CRTD | 计划、修改、排程 | 领料、报工、结算 |
| REL | 领料/退料、外协、报工、确认 | 无（除业务限制） |
| PCNF / CNF | 部分/全部确认 | — |
| TECO | 技术完成、结算、补记成本 | 继续生产性作业 |
| CLSD | 查询、归档 | 任何修改与过账 |

> 关键：**TECO 不是 CLSD**。TECO 表示「活干完了」，CLSD 表示「账也结完了」。这与 Fusion 的 `Completed → Closed` 形似，但 SAP 在 TECO 后仍允许结算与成本补记。

### 4.2 维护通知

```
Outstanding（未处理）──▶ In Process（处理中）──▶ Completed（已完成）──▶ Closed（关闭）
```

- 通知完成不要求订单关闭；订单关闭也不自动完成通知（可配置联动）〔待复核〕。
- 通知类型可配置「完成前必须录故障代码/原因代码」。

### 4.3 维护计划

```
Active（启用）──排程──▶ 生成订单/通知
   │
   ├──▶ Deactivated（停用）
   └──▶ 修改周期/策略（已生成订单后受限制）
```

---

## 5. 业务硬规则（校验清单）

| # | 规则 | 说明 |
|---|---|---|
| R1 | 设备同一时点只能安装在一个功能位置 | 位置变更 = 拆卸 + 安装 |
| R2 | 功能位置层级禁止循环 | 结构标识决定编码掩码 |
| R3 | 设备可无物料；序列号在物料内唯一 | 设备号 ≠ 序列号 |
| R4 | 计数器读数单调不减 | 更正走冲销/补录，不直接改 |
| R5 | 订单未 REL 不能领料/报工 | CRTD 仅计划 |
| R6 | TECO 需工序确认或强制作技术完成 | 之后仍可结算/补记成本 |
| R7 | CLSD 需 TECO 且结算完成 | 之后禁止改动/过账 |
| R8 | 结算在 TECO 后、CLSD 前 | 结算规则决定接收方 |
| R9 | 通知可无订单；订单可无通知 | 通知完成 ≠ 订单关闭 |
| R10 | 通知类型可要求必录故障/原因代码 | 影响「完成」按钮可用性 |
| R11 | 已生成订单后修改计划周期受限制 | 需先处理已生成订单/停用计划 |
| R12 | 设备/功能位置停用受未关闭订单约束 | 有未结订单通常不允许停用 |
| R13 | 备件领用/退料、外协、工时确认计入订单成本 | 成本在结算时流出 |
| R14 | 维护订单可结算到资产/WBS/成本中心/物料 | 翻新订单通常结算到物料 |
| R15 | 一个订单可关联多个通知 | 通知 N:1 订单（以配置为准） |

---

## 6. SAP vs Fusion（业务资产方向）

| 维度 | SAP S/4HANA Asset Management | Oracle Fusion Maintenance |
|---|---|---|
| 资产身份 | 功能位置 + 设备（双轴） | Installed Base Asset（单对象 + 物理/逻辑层级） |
| 位置语义 | 功能位置是「功能/空间」树，设备安装在其上 | 位置是资产属性 + 物理层级；逻辑层级/路线另设 |
| 层级 | FL 树 + 设备层级 + 安装使用期 | 物理层级 + 逻辑层级 + 资产路线 |
| 计量 | 测量点 + 计数器 + 测量凭证（支持上下限/类别） | Meter + Meter Reading（模板定义连续/表盘、绝对/变化） |
| 保养策略 | 任务清单 → 维护项目 → 计划 → 策略/周期 → 排程 | Work Definition → Requirement → Program → Forecast |
| 排程参数 | call horizon、completion requirement、shift | Forecast Horizon Days、Next Work Order 等 |
| 工单 | Maintenance Order + 工序 + 组件 + PRT + 确认 | Maintenance Work Order + 工序 + 物料/资源 + count point |
| 故障 | Notification + 类型 + Catalog（代码组/代码） | Failure Set / Failure Code / Failure Event |
| 状态 | CRTD → REL → TECO → CLSD | Unreleased → Released → Completed → Closed |
| 成本 | 订单结算到 CO 接收方；TECO 后 CLSD 前 | 关单时过账成本（物料 + 资源） |
| 客户资产 | 通常走 CS 模块 | Customer Asset 在 Maintenance 内 |
| 线性资产 | Linear Asset Management（线性参考模式/标记） | Asset Route（路线）+ 逻辑层级 |
| 财务关联 | 设备/FL 上的资产字段，非强制 1:1 | IB ↔ FA 多对多 + 有效期，位置/退役同步要求 1:1 |

**一句话总结**：SAP 更强调「功能位置（稳定）+ 设备（可移动）」的双轴与「通知（需求）+ 订单（执行）」的双对象；Fusion 更强调「一个资产对象 + 多层覆盖（Program/Forecast）」。

---

## 7. 对平台的启示

### 7.1 对象骨架（若做业务资产管理）

| 层 | 建议对象 | 说明 |
|---|---|---|
| 技术对象 | `functional_location`、`equipment`、`equipment_installation`（使用期） | 双轴模型；安装/拆卸带时间片段 |
| 结构 | `equipment_relation`、`functional_location_relation`、`bom` | 两棵树都防循环；BOM 挂设备/功能位置 |
| 计量 | `measuring_point`、`measurement_document`、`counter` | 读数单调校验；更正走冲销 |
| 策略 | `task_list` / `task_list_operation`、`maintenance_plan`、`maintenance_item`、`maintenance_strategy` | 任务清单可复用；策略/周期独立 |
| 执行 | `maintenance_order` + `order_operation` + `order_component` + `order_confirmation` | 状态门禁；TECO/CLSD 分离 |
| 需求 | `maintenance_notification` + `notification_item` + `catalog_code` | 通知独立于订单 |
| 成本 | `order_settlement_rule`、成本归集视图 | 无 GL 时先做归集视图，不做正式结算 |
| 安全 | `permit` / `work_clearance` | P1 |
| 财务关联 | `asset_fixed_asset_link`（有效期） | 方案 A 用交接清单；B/C 用关联 |

### 7.2 与平台现状的映射

| SAP 概念 | 平台现状 | 处置 |
|---|---|---|
| Functional Location | 无 | 新建；可复用 `location` 主数据但语义不同（位置 vs 功能位置） |
| Equipment | 无；有 `serial_number` | 新建 `equipment`；序列号是来源之一，不是资产本身 |
| Installation | 无 | 新建使用期表；禁止直接改设备的位置字段 |
| Measuring Point / Counter | 无（`serial_number` 有 usage 状态） | 新建；读数时间唯一 + 单调校验 |
| Task List / Plan / Item | 无 | 新建五段链；排程用平台调度器 |
| Maintenance Order | 有 `work_order`（service/production） | 新增独立 `order_type = maintenance` 或独立域；不要复用 service 语义 |
| Notification | 无 | 新建；允许多通知挂一单 |
| Catalog | 无（可能有通用字典） | 复用字典/代码表，建立故障/原因/活动三类目录 |
| Permit | 无 | P1；与安全/作业许可流程结合 |
| FI-AA 关联 | 无 | 方案 A 交接；B/C 关联表 |

### 7.3 值得借鉴的三条设计

1. **双轴而不是单树**：功能位置（稳定）+ 设备（可移动）+ 安装使用期。比「一个资产挂一个父节点」更贴近工厂/设施现实。
2. **TECO / CLSD 分离**：技术完成与财务关闭分开，允许「活干完但账未结」的中间态。
3. **通知独立于订单**：先登记需求/故障，再决定是否建单；避免为了记录故障而必须先造一张工单。

### 7.4 不必照搬的部分

- 订单结算到 CO 的完整链路：平台若无 GL/CO，先做成本归集视图即可。
- 复杂的维护策略组合（1-2-3 周期、多计数器）：P0 先支持日历 + 单计数器。
- 线性资产管理、WCM 许可、预测性维护：P1/P2。
- FI-AA 的折旧与资本化：不在业务资产域内。

---

## 8. 待验证清单

> 本环境无法访问 `help.sap.com`，以下需在 SAP Help Portal 逐条核对（按章名搜索即可）：

- [ ] 功能位置结构标识与编码掩码规则。
- [ ] 设备安装/拆卸的使用期校验（同一时点唯一）与历史查询。
- [ ] 设备类别、物料/序列号、设备号编号规则的具体字段。
- [ ] 测量点类别、上下限、计数器回退/冲销的准确规则。
- [ ] 任务清单三类（通用/设备/功能位置）的适用与限制。
- [ ] 维护计划类别（时间/性能/条件/多计数器）与排程参数（call horizon、completion requirement、shift）的官方定义。
- [ ] 订单状态 CRTD/REL/PCNF/CNF/TECO/CLSD 的官方转换表与每个状态的允许操作。
- [ ] TECO 与 CLSD 的前置条件（工序确认、结算完成、未清预留）。
- [ ] 通知类型与目录配置、通知完成与订单关闭的联动开关。
- [ ] 通知与订单的基数（一单多通知/一通知多单）。
- [ ] 设备/功能位置停用与未关闭订单的约束。
- [ ] 设备/FL 的 FI-AA 资产字段、结算到资产的链路。
- [ ] 翻新（refurbishment）订单的成本与库存处理。
- [ ] Linear Asset Management 的线性参考模式与标记模型。

---

## 9. 来源

**已取证（SAP 官方产品页）**

- SAP Asset Management 产品页：<https://www.sap.com/products/erp/asset-management.html>
- S/4HANA Cloud ERP Private（EAM 能力）：<https://www.sap.com/products/erp/cloud-erp-private/features/assets.html>
- Predictive Maintenance / APM：<https://www.sap.com/documents/2022/02/2884a035-187e-0010-bca6-c68f7e60039b.html>
- Asset Intelligence Network / Asset Collaboration：<https://www.sap.com/documents/2024/01/503d52f3-a37e-0010-bca6-c68f7e60039b.html>

**待复核（SAP Help Portal 章名，非链接）**

- Asset Management → Technical Objects → Functional Location / Equipment
- Asset Management → Technical Objects → Measuring Points and Counters
- Asset Management → Preventive Maintenance → Task Lists / Maintenance Plans / Scheduling
- Asset Management → Maintenance Processing → Maintenance Orders / Order Status / Settlement
- Asset Management → Maintenance Processing → Maintenance Notifications / Catalogs
- Asset Management → Work Clearance Management
- Asset Accounting（FI-AA）→ Integration with Plant Maintenance

> 说明：SAP Help Portal 的文档 URL 随版本与文档 ID 变化，且本环境无法抓取；实施前请按上述章名在 <https://help.sap.com> 内检索对应版本页面，并把结论回填到本稿的待验证清单。
