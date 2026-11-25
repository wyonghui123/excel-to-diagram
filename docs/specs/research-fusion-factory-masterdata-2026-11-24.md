# Fusion 工厂内主数据研究：组织轴 / 物理轴 / 生产轴

> 输入：[Fusion WMS 深入](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-wms-deep-dive-2026-11-23.md)（Facility ⊃ Company、库位角色）· [WMS 主数据深化](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-masterdata-foundation-2026-11-23.md) · [主数据实现规格](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-masterdata-foundation-impl-2026-11-23.md)
> 本文只回答：**Fusion 的"工厂"由哪些主数据构成，它们怎么分层，和我们的 `site / warehouse / zone / bin / work_area` 怎么对。**

---

## 0. 一句话结论

Fusion 的工厂主数据是**三轴叠加**，不是一棵树：

| 轴 | 回答什么 | Fusion 对象链 |
|---|---|---|
| **组织轴** | 谁拥有、谁核算 | Legal Entity → Business Unit → Inventory Organization（工厂/仓库都是它） |
| **物理轴** | 货放在哪 | Inventory Organization → Subinventory → Locator（WMS 再叠 Facility → Zone） |
| **生产/人力轴** | 谁在哪个区域、用多少产能干活 | Plant → Work Area → Work Center → Resource（→ Resource Instance）；WMS 侧是 Facility → Work Area → Activity |

**关键结论：`Work Area` 在 Fusion 里不是库位字段，也不在 location 树里。**
- 制造侧：Work Area 属于**工厂（plant）**，是"生产活动的区域"，下挂一个或多个 **Work Center**；
- WMS 侧：Work Area 属于**设施（facility）**，是"员工活动的逻辑分组"，用于 VAS 工时/活动，不是存储维度。

这直接回答上一问：**工厂内的 location 不会"有" work area；work area 是独立对象，且层级比仓库更高（plant/facility 级）。**

---

## 1. 组织轴：工厂 = 一种库存组织

### 1.1 事实

| 层级 | 说明 | 证据 |
|---|---|---|
| Enterprise | 共享一套配置/科目的法人集合 | 〔高〕Oracle 企业结构指南 |
| Legal Entity（法人） | 拥有库存；库存组织必须映射到一个法人 + 主账簿 | 〔高〕"Legal Entities Own Inventory Organizations" |
| Business Unit（业务单元） | 一个库存组织由**单一 BU** 管理；BU 可服务多个法人 | 〔高〕同上 |
| **Inventory Organization（库存组织）** | 存储设施、仓库、DC、**制造工厂**都用它实现；分两类：**制造设施** 与 **存储设施** | 〔高〕Fusion 实施指南 / 26C Manufacturing |

### 1.2 制造工厂的特殊性

- **"A manufacturing plant is a type of inventory organization"**，可再分 **in-house manufacturing** 与 **contract manufacturing**（〔高〕26C Overview of Manufacturing Plants）。
- 设成工厂的方式：在 `Manage Inventory Organizations` 里给组织加 `Additional Usage = Manufacturing`，再进 `Manage Plant Parameters` 配参数（〔高〕26C/25A）。
- 工厂参数包括：**制造日历**、工作定义/工单/执行行为、计划参数。

### 1.3 对我们的含义

| Fusion | 本项目 | 差异 |
|---|---|---|
| Inventory Organization（制造/存储两型） | `location_type='warehouse'` + `org_id` | 我们把"工厂"和"仓库"都压成 warehouse，**没有类型区分**；生产域用 `work_order` 承载，没有"工厂"对象 |
| BU / Legal Entity | `org`（库存层面属性） | 我们不建法人/BU 轴；org 已是账务与数据域单位 |
| Plant Parameters / 制造日历 | `location.calendar_id`（仅 site 级） | 日历挂得太高，工厂级作业日历缺失 |

**建议（P1，低成本）**：不新建 `plant` 对象；给 `warehouse` 补 `warehouse_role(plant / storage / dc / store)`，让"工厂"成为仓库的一种角色，制造参数挂 `warehouse_profile`（P2）。这与 Fusion"工厂是库存组织的一种"一致，也避免双对象。

---

## 2. 物理轴：库存组织 → 子库存 → 货位

### 2.1 Fusion Inventory 的三层

```
Inventory Organization（库存组织）
   └── Subinventory（子库存，1:N）        ← 账的归属点（on-hand 按子库存）
          └── Locator（货位，1:N，可选）  ← 物理位（巷道/货架/层/箱）
```

事实：
- 一个库存组织含一个或多个**子库存**；子库存可**没有货位**，也可含多个货位（〔高〕Fusion 实施指南 "How They Fit Together"）。
- **货位控制（locator control）可在组织级或子库存级**；改为子库存级后，**只对新建子库存生效**（〔高〕24B Considerations for Inventory Organizations）。
- 子库存是"物理或逻辑的库内存储点"（〔中〕Oracle Inventory User's Guide 旧版口径）。

### 2.2 Fusion WMS Cloud 的物理轴（另一个产品）

- **Facility ⊃ Company**（设施是配置隔离单位，公司是业务可见性单位）；两者不是 1:1（〔高〕见 WMS 深入研究）。
- **Location Type 是行为角色**，不是树层级：`Active`（只存/拣件，无 LPN 追溯）、`Reserve`（散件/LPN/箱/托都行）、`Dock`、`Staging`、`QC`、`Pack and Hold`、`Yard`、`Consolidation`（〔高〕WMS Cloud Location Master）。
- **Zone 有三种用途**：`Allocation Zone`（补货来源/拣货规则）、`Pick Zone`（拣货规则）、`Task Zone`（任务区移动/位置标识）（〔高〕26C Active Locations）。
- 库位字段还有 `Area / Aisle / Bay / Level / Zone` 等物理编码（〔高〕Location Master）。

### 2.3 对我们的含义

| Fusion | 本项目 | 判断 |
|---|---|---|
| Inventory Organization | `location_type='warehouse'` + `org_id` | 可映射 |
| **Subinventory** | **无对应层** | **最大结构缺口**：我们 on-hand 直接按 location；Fusion 按 subinventory+locator |
| Locator | `bin` | 可映射 |
| Zone（Allocation/Pick/Task） | `zone`（仅结构）+ `location_class`（行为） | 我们拆成了结构+行为，方向正确，但缺"任务区" |
| Location Type（Active/Reserve/Dock/…） | `location_class.is_pickable/is_staging/hu_policy` | 语义覆盖，粒度略粗 |
| Facility | `site` 或 `warehouse` | 需明确取舍 |

**关于子库存的裁决**：
- **P1 不引入 `subinventory`**。理由：我们的库存键是 `(org, location, item, batch, status)`，再加一层会重写余额、预留、盘点、成本所有口径；收益主要是"线边仓/寄售/受限库存"。
- **替代方案**：用 `location_class` 的 `stocking_role`（`storage / line_side / consignment / quarantine`）+ `work_area` 成员表达"逻辑库存点"；报表按 `warehouse + stocking_role` 聚合，等价于"子库存视图"。
- **升级条件**：当出现"同一仓库内需要按子库存独立做计划/成本/权限"时，再引入 `subinventory`，并把 `location.subinventory_id` 作为必填归属。

---

## 3. 生产/人力轴：工厂 → 工作区 → 工作中心 → 资源

### 3.1 制造侧（Fusion Manufacturing）

```
Plant（= Inventory Organization）
   └── Work Area（工厂内的生产区域，1:N）
          └── Work Center（部门/产线/生产单元，1:N）
                 └── Resource（人/设备/工具，1:N）
                        └── Resource Instance（具体设备/人员实例，P2）
```

事实：
- **Work Area**：工厂内执行生产活动的**特定区域**；每个工作区由**一个或多个工作中心**组成（〔高〕26C Overview of Manufacturing / Using Manufacturing）。
- **Work Center**：由人/设备构成的**具体生产单元**，可代表**部门或生产线**；资源分配到工作中心，资源单位按**班次**分配（〔高〕26C Assign Resources / Allocate Resource Units to Shifts）。
- **Resource**：分配到工作中心的人、设备、工具；有资源费率、可用单位；制造日历挂在 plant，班次来自日历（〔高〕同上）。
- 工作中心可映射到**部门（Department）**（〔高〕26C Workforce Scheduling）。

### 3.2 WMS 侧（Workforce Management）

- **Work Area**：把员工在**设施内**执行的活动做**逻辑分组**；可配主管（仅信息性）；26B 起不再要求 Cost Center / Work Group（〔高〕WMS Cloud 26B Work Area）。
- 用途：`Daily VAS Track` 的 `Work Area` 必选，`Activity` 随工作区联动（〔高〕24B What's New）。
- **它不是库位维度**：不参与上架/拣货选址，只参与人力、工时、计件、VAS 活动归属。

### 3.3 对我们的含义

| Fusion | 本项目 | 差距 |
|---|---|---|
| Work Area（制造，plant 级） | `work_area`（warehouse 级，P1 设计） | **层级过窄**：只能表达仓内作业区，表达不了跨子库存的工厂区域 |
| Work Center | 无 | 缺"产能单元"：我们的 `work_order_operation` 只有 `work_center`？没有；`production_task.resource_id` 是 P2 草案 |
| Resource（人/设备/工具） | `equipment`（资产卡） | 设备可映射；**人力/工具/产能/费率/班次缺失** |
| Resource Instance | 无 | P2 |
| 班次资源单位 | 无（只有 `calendar`） | 缺"某班次可用 N 台设备/人"的产能事实 |
| WMS Work Area（活动分组） | `work_area` + `task_group.work_area_id` | 方向一致，但我们的 work_area 兼做空间，Fusion 明确只做活动分组 |

---

## 4. 三轴怎么咬合（关键矩阵）

| 关系 | Fusion 事实 | 含义 |
|---|---|---|
| Plant ↔ Inventory Org | 同一对象（工厂是库存组织的一种） | 工厂不是 location 节点 |
| Work Area ↔ Subinventory | **无直接绑定** | 工作区跨子库存；线边库存在 Fusion 用子库存 + 领料表达 |
| Work Center ↔ Locator | **无绑定** | 工作中心不是货位；工序在中心执行，物料从子库存领 |
| Work Area ↔ Location | **无绑定** | 工作区是区域/活动，不是库位集合 |
| Zone ↔ Work Area | WMS 的 Task Zone 近似"任务区" | 但 Task Zone 仍是库位属性，Work Area 是人力/活动分组 |

**结论：`work_area` 与 `location` 是两条正交的轴，不能合并，也不能用 `location.work_area_id`。** 我们此前的 N:M 设计（`work_area_locations`）方向正确，但**归属层级**需要重新审视。

---

## 5. 对 `work_area` 归属的直接结论

现状（实现规格 §4.6）：`work_area.warehouse_id` **必填**，成员是 location。

对照 Fusion：
- 制造 Work Area 属于 **plant**，跨子库存、跨产线；
- WMS Work Area 属于 **facility**，用于活动/人力，不绑库位。

**我们的 `warehouse_id` 必填只覆盖了"仓内作业区"，覆盖不了 Fusion 的两种主用法。**

三个选项：

| 选项 | 做法 | 评价 |
|---|---|---|
| A | 保持 warehouse 级，生产另建 `plant_work_area` | ❌ 两套对象、两套派工，重复 |
| B | **统一 `work_area`：`warehouse_id` 可空，增 `site_id` + `scope_level(site/warehouse)`；成员表可挂 location，P2 可挂 work_center** | ⛔ 已由 SAP 校准撤回（见文末） |
| C | work_area 只做活动分组，空间交给 zone | ❌ 制造 work area 兼具空间与产能，不够 |

**B 的落地口径（已被 SAP 校准撤回，仅留档）**：

| 字段 | 规则 |
|---|---|
| `site_id` | 必填（工厂/场地） |
| `warehouse_id` | 可空；`scope_level='warehouse'` 时必填 |
| `scope_level` | `site`（工厂级：线边、VAS、成品待发）/ `warehouse`（仓内作业区） |
| `area_type` | `pick / putaway / replenish / count / quarantine / line_side / vas / staging` |
| 成员 | `work_area_locations(work_area_id, location_id)`；P2 增 `work_area_work_centers` |
| 校验 | `scope_level='warehouse'` 时成员 location 必须同仓；`site` 级允许跨仓但必须同 site |

这样既保留"派工队列/拣货路径/盘点范围"的仓内用法，也能表达"工厂级线边/VAS 区"，且**仍然禁止 `location.work_area_id`**。

> **SAP 校准（2026-11-24，后出结论优先）**：SAP 的 Activity Area / PSA 始终属于**一个 Warehouse Number**，跨仓线边不是标准需求；生产产能由 **Work Center（plant 级）** 承载。因此**撤回选项 B**：`work_area.warehouse_id` 保持必填，线边/VAS 用 `area_type` 表达，产能另建 `work_center`。详见 [SAP 工厂内主数据研究 §8](file:///d:/filework/excel-to-diagram/docs/specs/research-sap-factory-masterdata-2026-11-24.md)。

---

## 6. 缺口与分期

| # | 缺口 | 期 | 建议 |
|---|---|---|---|
| F1 | `warehouse` 无角色（工厂/仓库/DC/门店） | P1 | 加 `warehouse_role`，工厂不再单独建对象 |
| F2 | `work_area` 只能挂仓库 | P1 | 选项 B：`site_id` + 可空 `warehouse_id` + `scope_level` |
| F3 | 无子库存层（线边/寄售/受限库存靠 location 模拟） | P1 观察 | `location_class.stocking_role` 过渡；需要独立核算/计划时再建 `subinventory` |
| F4 | 无工作中心/资源/产能/班次 | P2 | `work_center`、`resource(labor/equipment/tool)`、`resource_shift_capacity`；设备关联 `equipment` |
| F5 | 制造日历只到 site | P2 | 日历下放到 warehouse(plant) 级 |
| F6 | WMS 的工作区活动/工时 | P2 | `work_area_activity` + 工时记录，复用 `data_collection`/`task` |
| F7 | 需求：按子库存做计划/成本/权限 | 观察 | 触发条件成立才引入，不在 P1 预建 |

**不做**：不把 work_area 塞进 location 树；不以 zone 冒充 work_area；不在 P1 引入 subinventory。

---

## 7. 验收标准

| 编号 | 断言 |
|---|---|
| AF-01 | 工厂（`warehouse_role=plant`）下可建 `scope_level=site` 的 work_area，成员可跨同 site 的多个仓 |
| AF-02 | 仓内 work_area 成员 location 必须同仓，跨仓成员被拒 |
| AF-03 | 同一 bin 可同时属于"拣货区"和"盘点区"两个 work_area |
| AF-04 | work_area 成员变更不产生库存事务、不改已完成任务 |
| AF-05 | 线边库存可用 `stocking_role=line_side` + work_area 聚合出"线边仓视图"，无需新建子库存 |
| AF-06 | 工厂级 work_area 可直接作为 `task_group.work_area_id` 派工，不要求仓库上下文 |

---

## 8. 开放问题

| # | 问题 | 倾向 |
|---|---|---|
| Q1 | "工厂"要不要独立对象？ | 不要；warehouse + `warehouse_role=plant` |
| Q2 | work_area 是否允许挂 work_center？ | P2 允许；P1 只挂 location，避免空表 |
| Q3 | 子库存何时必须引入？ | 出现"同仓内独立计划/成本/权限"或"寄售库存独立核算"时 |
| Q4 | WMS 的 Work Area（活动分组）与制造 Work Area 是否同一对象？ | 同一对象 + `area_type`/`scope_level` 区分；不建两套 |
| Q5 | 工厂级 work_area 的派工归属组织？ | 取 `site` 的 `org_id`，成员仓跨 org 时需显式允许 |

---

## Sources

- [Overview of Manufacturing Plants (26C)](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumf/overview-of-manufacturing-plants.html)
- [Overview of Oracle Manufacturing (24C)](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24c/faumf/overview-of-oracle-manufacturing-cloud.html)
- [Using Manufacturing 24B (PDF)](https://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24b/faumf/using-manufacturing.pdf)
- [Assign Resources to a Work Center (25C)](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/25c/faumf/assign-resources-to-a-work-center.html)
- [How You Allocate Resource Units to Shifts (26C)](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/26c/faumf/how-you-allocate-resource-units-to-shifts.html)
- [Set Up a Manufacturing Plant (23D)](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/23d/faims/set-up-a-manufacturing-plant.html)
- [Inventory Organizations, Subinventories, and Locators: How They Fit Together](https://docs.oracle.com/cd/E25178_01/fusionapps.1111/e20385/F451682AN30585.htm)
- [Considerations for Inventory Organizations (24B)](http://docs.oracle.com/en/cloud/saas/supply-chain-and-manufacturing/24b/faicf/considerations-for-inventory-organization-prerequisites.html)
- [Guidelines for Using Inventory Organization (26B)](http://docs.oracle.com/en/cloud/saas/procurement/26b/oapro/guidelines-for-using-inventory-organization.html)
- [Understanding Enterprise Structures (PDF)](https://docs.oracle.com/cd/G31366_01/trans/G26721-01/understanding-enterprise-structures.pdf)
- [WMS Cloud Location Master](https://docs.oracle.com/en/cloud/saas/warehouse-management/23b/owmol/location-master.html)
- [WMS Cloud Active Locations (26C)](http://docs.oracle.com/en/cloud/saas/warehouse-management/26c/owmim/active-locations.html)
- [WMS Cloud Work Area (26B)](https://docs.oracle.com/en/cloud/saas/warehouse-management/26b/owmwf/work-area.html)
- [WMS 24B What's New — Daily VAS Track Work Area](http://docs.oracle.com/en/cloud/saas/readiness/logistics/24b/wms24b/24B-wms-wn-f32992.htm)
