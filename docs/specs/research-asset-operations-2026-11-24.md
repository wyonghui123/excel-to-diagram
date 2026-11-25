# 资产相关作业研究与设计

> 范围：设备/固定资产在"取得 → 在库 → 安装 → 使用 → 维护 → 转移 → 核查 → 退役/处置"过程中的作业对象，以及它们与 WMS 任务、库存、HU 的边界。
> 依据：仓库现有 `equipment` / `equipment_installation` / `equipment_bom_line` / `work_order_equipment` / `asset_financial_link` schema；头部产品官方文档〔官〕。
> 结论：资产作业可复用统一 task 引擎，但**资产移动不等于库存移动**，两者只在"领用转资产/退库"处相交。

---

## 0. 结论

| 判断 | 说明 |
|---|---|
| 资产是否已有对象 | **有**：`equipment` 就是资产主数据（含 TOOL/IT/VEHICLE/METER 等类别） |
| 位置是否已建模 | **有**：`equipment_installation` 是安装/位置账，`equipment.location_id` 是投影 |
| 是否可复用 task | 可以；P1 用 `work_order` + `doc_ref` 编排，P2 再加 `asset_task` |
| 是否走库存事务 | **否**（除领用转资产/退库）；资产位置变化只写安装记录 |
| 最大缺口 | 责任人/保管人、资产盘点、资产转移动作、校准/检验挂设备、处置收益 |
| 是否新建资产域 | **不需要**；补动作与少量字段即可 |

---

## 1. 现有资产对象（事实）

| 对象 | 关键事实 |
|---|---|
| `equipment` | `equipment_no` 唯一；`asset_class`（PRODUCTION/FACILITY/VEHICLE/TOOL/IT/METER）；`lifecycle_status`（DRAFT/IN_STOCK/INSTALLED/IN_SERVICE/RETIRED/SCRAPPED）；`operational_status`（RUNNING/IDLE/DOWN/MAINTENANCE）；`location_id` 是安装投影；`parent_equipment_id`；`item_id/serial_number_id`；`source_type`（RECEIPT/INVENTORY_ISSUE/MANUAL）；资本化字段；质保/退役字段 |
| `equipment_installation` | 使用期：`equipment_id`、`location_id`、`installed_at/dismantled_at`、`installed_by/dismantled_by`、`reason_code`、`work_order_id`、`source_type`（MANUAL/TRANSFER/PURCHASE/REPAIR）、`commissioned_at/result/note` |
| `equipment_bom_line` | 实际装配：父设备、组件物料、数量、序列号、生效/失效、差异原因、状态 |
| `work_order_equipment` | 工单覆盖设备（主设备唯一，工序默认继承） |
| `asset_financial_link` | 与外部固定资产系统映射（SAP-FI/EAM），可同步位置/退役 |
| `inspection_plan` | **只覆盖 item/supplier**，没有 equipment 维度（缺口） |

**关键口径**：`equipment.location_id` 只能由安装服务回写，设备表单不得直接编辑；退役前必须无有效安装、无未关闭工单/case。

---

## 2. 资产作业全景（10 类）

| # | 作业 | 现有承载 | 缺口 |
|---|---|---|---|
| A1 | 取得/建卡 | 收货建卡、库存领用转资产、手工建卡 | 无 |
| A2 | 在库 | `lifecycle_status=IN_STOCK` + 库位 | 在库位置与库存位是否共用需明确 |
| A3 | 安装/拆卸 | `equipment.install/dismantle` + 安装记录 | 无 |
| A4 | 投运/验收 | `equipment.commission` + `commission_result` | 无 |
| A5 | 使用/运行 | `operational_status`、`resource_id` | 责任人/班次未建模 |
| A6 | 转移 | 安装到新位置（关闭旧使用期） | 无独立 `transfer` 动作；跨组织未定义 |
| A7 | 维护/维修 | `work_order`(maintenance/repair) + `work_order_equipment` + 备件领用 | 维护计划/周期未在资产侧闭环 |
| A8 | 校准/检验 | 无 | 检验计划不挂 equipment |
| A9 | 盘点/核查 | 无 | 无资产盘点对象 |
| A10 | 退役/报废/处置 | `equipment.retire(scrapped)` | 处置收益/残值/审批链未建模 |
| A11 | 出租/借用/归还 | 无 | 无保管人/借出状态 |
| A12 | 子资产/组件更换 | `equipment_bom_line` | 更换动作与工单联动未闭环 |

---

## 3. 与库存 / WMS 的边界

| 事件 | 库存账 | 资产账 | 说明 |
|---|---|---|---|
| 采购收货为资产 | `RCV_PO`（入库存） | 建 `equipment`（IN_STOCK） | 可配置"直转资产"不经过库存 |
| 库存领用转资产 | `ISSUE_TO_*`（出库存） | 同事务建卡（已实现） | 这是两者唯一强耦合点 |
| 资产安装/拆卸 | **无** | `equipment_installation` | 位置变化不是库存移动 |
| 资产转移 | **无** | 安装记录（TRANSFER） | 不产生 MOVE 对 |
| 资产维护领备件 | `ISSUE_TO_WO` | 工单设备历史 | 备件是库存，设备是对象 |
| 资产退库 | `RCV_*`（回库存） | 资产卡退役/转库存 | 需明确是否恢复库存 |
| 资产报废 | **无** | `RETIRED/SCRAPPED` | 不产生库存事务 |

**硬边界**：资产位置变化**不得**写 `inventory_transactions`；否则会出现"设备移动一次、库存数量变一次"的假账。

---

## 4. 映射到统一 task 引擎

### 4.1 P1：用 work_order + doc_ref，不建 asset_task

| 作业 | 编排 |
|---|---|
| 安装/投运 | `work_order(order_type=install)` + `work_order_equipment` + 工序，任务 `doc_ref` 指向工单/工序 |
| 维护/维修 | `work_order(order_type=maintenance/repair)` + 备件领用 |
| 验收 | `acceptance` 任务，结论写 `equipment_installation.commission_result` |

任务只负责"谁在何时做"，资产状态由 `asset_lifecycle_service` 转移。

### 4.2 P2：`asset_task`（1:1 扩展）

| 字段 | 说明 |
|---|---|
| `equipment_id` | 资产 |
| `from_location_id` / `to_location_id` | 安装位置（可空） |
| `from_custodian_id` / `to_custodian_id` | 保管人（需人员对象） |
| `condition_before` / `condition_after` | 外观/运行状态 |
| `asset_action` | install / dismantle / transfer / verify / loan / return / dispose |
| `verification_result` | 盘到/盘亏/位置不符/状态不符 |
| `disposal_ref` | 处置单/审批单 |

### 4.3 task_kind 建议

| kind | 期 | 说明 |
|---|---|---|
| `asset_install` / `asset_dismantle` | P1 | 可先不建，用工单工序 |
| `asset_transfer` | P2 | 换位置/换保管人 |
| `asset_verify` | P2 | 资产盘点 |
| `asset_maintain` | P2 | 维护作业（与工单工序并存时只做派工） |
| `asset_loan` / `asset_return` | P2 | 借出/归还 |
| `asset_dispose` | P2 | 退役/报废/处置 |

**边界**：`asset_*` 任务不要求 `warehouse_task`，不产生 MOVE；只有备件领用才走库存。

---

## 5. 资产位置模型

```
组织 org
  └─ 功能位置/安装位置（location，serials_allowed=true）
        └─ equipment（location_id 投影）
              └─ 子设备（parent_equipment_id / equipment_bom_line）
```

- 资产位置 = **安装位置**，不是库存位；一个位置可挂多台设备（`serials_allowed` 控制）。
- `equipment_installation` 是位置历史账；`equipment.location_id` 只是当前投影。
- 在库资产（IN_STOCK）的位置可以是仓库/库位，但**不进入库存余额**。
- 资产转移 = 关闭旧使用期 + 开新使用期；不写库存事务。

---

## 6. 资产盘点（缺口重点）

现有 `inventory_count` 是**数量盘点**，不能直接盘资产卡。建议：

| 方案 | 做法 | 评价 |
|---|---|---|
| 复用 inventory_count | 加 `count_scope=asset`，行挂 equipment | 会把数量盘点与资产核查混在一起，不推荐 |
| 独立 `asset_verification` | 按位置/保管人/资产类别生成核查任务 | 推荐（P2） |
| 用 task + 结果 | `asset_verify` 任务 + `verification_result` | 最轻，推荐先做 |

核查差异处理：盘亏 → 资产状态/责任人调整；位置不符 → 生成转移；状态不符 → 生成维护/报废申请。**不直接改库存**。

---

## 7. 维护、校准与工具

| 场景 | 建议 |
|---|---|
| 维护 | `work_order(order_type=maintenance)` + `work_order_equipment`；备件 `ISSUE_TO_WO` |
| 校准/检验 | 给 `inspection_plan` 增 `object_type`（item/equipment）+ `equipment_id`，或建 `equipment_inspection_plan`；结论写 `measurement_record` |
| 工装/工具 | `asset_class=TOOL`；借出/归还用 `asset_loan/asset_return`，保管人必填 |
| 可周转包装 | 同时是 HU 与资产：建议 `equipment.hu_id`（可空唯一）或独立 link 表，P2 |
| 备件 | 仍是库存物料；维护工单消耗，不建"备件资产" |

---

## 8. 头部产品对照

| 能力 | SAP PM/EAM | Oracle Assets/Maintenance | D365 Asset Management |
|---|---|---|---|
| 资产主数据 | Equipment（单台，序列号） | Asset（财务）+ 维护资产 | Asset（可分层） |
| 位置 | Functional Location | 资产位置/组织 | Functional Location |
| 维护工单 | Maintenance Order | Maintenance Work Order | Maintenance Request → Work Order |
| 备件 | Maintenance BOM，带默认存储位 | 工单用料/领料 | 工单备件/领料 |
| 转移 | 成本中心/工厂/功能位置变更 | Asset Transfer（含跨账簿） | 功能位置/资产转移 |
| 退役 | 退役/报废 | Retire（Incomplete/Exceptions/Ready to Post） | 资产处置 |
| 盘点 | 资产盘点/核查 | 资产实物核查 | 资产核查 |

**共性**：资产位置是"功能位置"，维护是"工单"，备件才是库存；三者从不混账。这与我们的现有模型一致。

---

## 9. 缺口清单

> Fusion / SAP 对这些缺口的机制对照与落地方案，见 [资产作业缺口：Fusion 与 SAP 深化对照](file:///d:/filework/excel-to-diagram/docs/specs/research-asset-gaps-fusion-sap-2026-11-24.md)。

| 编号 | 缺口 | 影响 | 优先级 |
|---|---|---|---|
| G-A1 | 无保管人/责任人字段 | 借出、盘亏、责任追溯做不了 | P1 |
| G-A2 | 无资产转移动作 | 只能"拆卸再安装"，语义丢失 | P1 |
| G-A3 | 无资产盘点 | 账实核对只能靠库存盘点 | P2 |
| G-A4 | 检验计划不挂设备 | 校准/点检无法闭环 | P2 |
| G-A5 | 处置无收益/审批 | 报废只有状态，没有处置单 | P2 |
| G-A6 | 跨组织转移未定义 | 资产随组织变更无法处理 | P2 |
| G-A7 | HU 与资产无链接 | 可周转包装双身份 | P2 |
| G-A8 | 维护计划/周期未在资产侧闭环 | 预防性维护靠人工 | P2 |

---

## 10. 分期建议

| 期 | 内容 |
|---|---|
| P1 | 补 `custodian`（人员/岗位）；`equipment.transfer` 动作（关旧开新，TRANSFER）；任务用 work_order + doc_ref |
| P2 | `asset_task` + `asset_verify`；检验计划挂设备；处置单；跨组织转移；HU-资产链接 |

**验收**：

- 资产安装/转移不产生任何 `inventory_transactions`；
- 领用转资产仍保持"库存出 + 建卡"同事务；
- 资产盘点差异不改库存余额；
- 退役前置校验（无有效安装、无未关闭工单）不可绕过。

---

## 11. 开放问题

1. 保管人用 `party` 还是员工/岗位对象；是否需要"班组保管"。
2. 在库资产的 `location_id` 是否必须指向 `serials_allowed=true` 的库位。
3. 资产转移跨组织时，是改 `equipment.org_id` 还是新建资产卡（涉及资本化与财务映射）。
4. 可周转包装的 HU 与资产主从关系：`equipment.hu_id` 还是 link 表。
5. 资产盘点是否复用 `task_group`（按区域/责任人打包）。
