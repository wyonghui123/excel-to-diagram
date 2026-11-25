# 作业层统一对象模型：多场景覆盖评估（综合定稿 v2）

> **v2 修订（2026-11-24）**：① 采纳 B′——有 HU 的移库只写 HU 位置事件，无 HU 散货才写 MOVE 对；② 纳入资产作业（安装/转移/核查/处置/维护），资产不写库存事务。
>
> 上游文档（均已交叉链接）：
> ① [WMS 域模型综合设计](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-domain-model-synthesis-2026-11-23.md)
> ② [主数据与基础数据深化](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-masterdata-foundation-2026-11-23.md) / [实现规格](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-masterdata-foundation-impl-2026-11-23.md)
> ③ [仓内作业对象模型（拣货任务）](file:///d:/filework/excel-to-diagram/docs/specs/research-wms-task-object-model-2026-11-23.md)
> ④ [线边仓 / 生产存储一体 / VAS](file:///d:/filework/excel-to-diagram/docs/specs/research-wms-lineside-vas-2026-11-23.md) · [Fusion 制造校准](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-lineside-manufacturing-2026-11-23.md)
> 实现规格：[作业层实现规格](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-work-execution-impl-2026-11-23.md)（字段/事务/校验/验收，**以此为准**）
> 头部校准：[生产 / 服务 / 包装 / 质检执行模型研究](file:///d:/filework/excel-to-diagram/docs/specs/research-work-execution-leaders-2026-11-23.md)
> HU 移库：[HU Move 研究与设计](file:///d:/filework/excel-to-diagram/docs/specs/research-hu-move-2026-11-23.md) · [HU 作为库存载体](file:///d:/filework/excel-to-diagram/docs/specs/research-hu-as-stock-carrier-2026-11-24.md)
> 资产作业：[资产相关作业研究与设计](file:///d:/filework/excel-to-diagram/docs/specs/research-asset-operations-2026-11-24.md) · [Fusion/SAP 缺口对照](file:///d:/filework/excel-to-diagram/docs/specs/research-asset-gaps-fusion-sap-2026-11-24.md)
> 盘点/预留维度：[HU 与散货共存决策](file:///d:/filework/excel-to-diagram/docs/specs/research-hu-count-reservation-policy-2026-11-24.md)
>
> 本文回答一个问题：**同一套作业层，能否同时承载物料移动、生产、组装、VAS、Pack、上门服务、检测采集、盘点、验收？**
> 所有对象与字段均以仓库现有 schema 为准；未核实的关联不写成外键。

---

## 0. 结论

**能。作业层只需要"一个引擎 + 一个分组 + 一个异常 + 按需的类型化扩展"，不需要为每个场景各造一套任务。**

| 判定 | 数量 | 场景 |
|---|---|---|
| ✅ 现模型可承载 | 12 | 物料移动、收货上架、拣货发运、补货、盘点、组装/组套、VAS、Pack、调拨、验收、资产安装/投运、资产维护 |
| 🟡 需补字段/枚举/动作 | 7 | 生产报工、Pack 规格、上门执行、检测任务化、资产转移、资产核查、资产处置 |
| 🔴 需补对象 | 0 | 无阻塞性缺对象（资产盘点/处置单为 P2 业务单据，不阻塞骨架） |
| ⛔ 明确不做 | 4 | WIP 实体、Quant、独立验收单/上门单、资产进库存余额 |

**关键理由**：平台已有 `work_order`（含 production/vas/service/repair/install/maintenance）、`work_order_operation`（表注释已统一"生产工序 / 上门服务步骤"）、`inspection` + `inspection_characteristic` + `measurement_record`、`handling_unit`、`inventory_count`。作业层缺的只是**执行实例**（`task`）与**物理事实**（`warehouse_task`）的连接，不是业务域本身。

---

## 1. 五层架构

```
L1 来源单据        采购/销售交付/调拨/工单/服务请求/盘点/领用
        ↓ 需求
L2 计划与定义      工艺路线/BOM、上架与分配策略、补货策略、库位分类
        ↓ 生成
L3 执行             task_group（派工包） → task（执行） → 类型化扩展
        ↓ 确认
L4 库存/资产事实   数量账（事务）→ 余额（投影）/ 预留 / 锁
                   位置账（HU 位置 / 设备安装）
        ↓ 结果
L5 结果与验收       报工累计、检验结果、POD、投运验收、盘点差异、资产核查
```

| 层 | 谁写状态 | 不得越界 |
|---|---|---|
| L1 单据 | 单据自身动作 | 不得直接改余额，不得写任务进度 |
| L2 定义 | 主数据维护 | 不参与执行，不持有单据字段 |
| L3 执行 | `task` / `task_group` | 不写单据状态；核心事实不进 `inputs/meta` JSON |
| L4 事实 | 追加式事务 / HU 位置 / 安装记录 | 数量账不得 UPDATE/DELETE；资产位置变化不得写库存事务 |
| L5 结果 | 被作用单据 | 不由任务复制一份"结论副本" |

---

## 2. 对象清单（作业层核心 10 + 复用 12）

### 2.1 新建（10）

| 对象 | 层 | 职责 | 主键/唯一键 | 分期 |
|---|---|---|---|---|
| `warehouse_task` | L3 | `task` 的 1:1 扩展：源/目标位、物料、数量、HU、批次、波次行、预留 | `task_id` | P1 |
| `task_group` | L3 | 泛化派工包：任意任务集合（warehouse_order / pick_batch / count_batch / production_dispatch / vas_batch / service_dispatch） | `group_no` | P1 |
| `task_exception` | L3 | 短拣/破损/错料/空位/数量不符/HU 不符 | 自增 + `(task_id, seq)` | P1 |
| `wave` / `wave_line` | L2/L3 | 需求分批与分配入口；只产任务，不动账 | `wave_no` / `(wave_id, line_no)` | P1 |
| `work_area` / `work_area_location` | L2 | 作业区（派工/策略范围），与库位 N:M | `area_code` / 复合 | P1 |
| `location_class` | L2 | 库位行为分类（可存/可拣/可收/混放/容量） | `class_code` | P0 |
| `strategy_sequence` / `strategy_sequence_line` | L2 | 有序搜索序列 + 兜底 | `sequence_code` / `(seq_id, step_no)` | P1 |
| `putaway_rule` | L2 | 上架规则（按物料/类别/ABC → 目标 class/area） | 自增 | P1 |
| `replenishment_policy` | L2 | 补货触发（min_max / kanban / two_bin）与批量 | 自增 | P1 |
| `lock_code` / `inventory_lock` | L4 | 锁码与库存锁（多对多） | `lock_code` / 自增 | P1 |
| `task_kind_profile` | L2 | 任务类型配置：是否挂 `warehouse_task`、事务模式、允许来源、`stock_mode` | `kind_code` | P1 |

> `production_task`（1:1 扩展，含 `operation_id / qty_good / qty_scrapped / resource_id`）为 **P2 待建**。
> `asset_task`（1:1 扩展，含 `equipment_id / from-to 位置与保管人 / asset_action`）为 **P2 待建**；P1 用 `work_order` + `doc_ref` 编排资产作业。

### 2.2 复用（13，不重建）

| 对象 | 在作业层中的角色 |
|---|---|
| `task` | 唯一执行引擎：状态机、优先级、认领、超时、重试、审计 |
| `work_order` | 生产/服务/VAS/维修/安装/保养的业务单据 |
| `work_order_operation` | 工序/上门步骤（含 `count_point`、`qty_confirmed`、`status`） |
| `work_order_component` | 用料需求与实际领退 |
| `work_definition` | 工艺路线 + 用料 + 产出（含联/副/废） |
| `service_request` | 服务请求（requester/provider、need_date、状态机） |
| `inspection` / `inspection_line` / `inspection_characteristic` / `measurement_record` | 检验与检测采集 |
| `equipment_installation` | 安装/投运验收（`commission_result` 唯一落点）；资产位置账 |
| `equipment` / `equipment_bom_line` / `work_order_equipment` | 资产卡、实际装配、工单覆盖设备（**不进库存余额**） |
| `delivery` / `delivery_line` | 发运、POD、签收差异 |
| `handling_unit` + item/transaction/link | 容器与内容 |
| `inventory_transaction` / `inventory_balance` / `inventory_reservation` | 数量真相、投影、分配；余额 `hu_id` 区分 HU 库存与散货 |
| `inventory_count` / `inventory_count_line` | 盘点与差异 |

---

## 3. 关系图

```mermaid
erDiagram
    work_order ||--o{ work_order_operation : "工序/上门步骤"
    work_order ||--o{ work_order_component : "用料"
    work_definition ||--o{ work_order : "工艺路线"
    work_order_operation ||--o{ task : "doc_ref 弱引用"
    task ||--o| warehouse_task : "1:1 物理扩展"
    task ||--o| production_task : "1:1 P2"
    task_group ||--o{ task : "group_id"
    task_kind_profile ||--o{ task : "kind_code"
    task }o--o| equipment : "asset_task P2"
    equipment ||--o{ equipment_installation : "位置/保管历史"
    equipment }o--o| handling_unit : "可周转包装 P2"
    task ||--o{ task_exception : "异常"
    task_exception }o--o| case : "升级开案（0..1）"
    case ||--o{ case_line : "受影响行"
    case ||--o{ case_action : "处置/纠正/预防"
    wave ||--o{ wave_line : "波次行"
    delivery ||--o{ delivery_line : "交付行"
    delivery_line ||--o{ wave_line : "需求投影"
    wave_line ||--o{ task : "经预留"
    inventory_reservation ||--o| task : "分配结果"
    warehouse_task }o--|| location : "源位/目标位"
    warehouse_task }o--o| handling_unit : "搬箱"
    handling_unit ||--o{ handling_unit_item : "内容"
    inventory_transaction }o--|| location : "发生库位"
    inventory_balance }o--|| location : "投影维度"
    inventory_balance }o--o| handling_unit : "hu_id（B′）"
    inventory_lock }o--|| lock_code : "锁码"
    inspection ||--o{ inspection_line : "检验行"
    inspection_line ||--o{ measurement_record : "实测值"
    inspection_characteristic ||--o{ measurement_record : "规格特性"
    inspection }o--o| delivery : "source_doc"
    inspection }o--o| work_order : "source_doc"
    equipment_installation }o--o| work_order : "安装工单"
    service_request ||--o{ work_order : "服务转工单（弱引用）"
```

> 图中 `||--o{` 仅表达基数；`doc_ref`、`source_doc_*`、服务请求→工单均为**弱引用**（无数据库外键），以现有字段实际能力为准。

---

## 4. 任务谱系：`task_kind` 只表达"动作"

| 类别 | task_kind | 物理事实 | 事务 |
|---|---|---|---|
| 移动 | `wms_pick` / `wms_putaway` / `wms_replenish` / `wms_move` / `wms_stage` | `warehouse_task` | 有 HU：HU 位置事件；散货：`MOVE_OUT + MOVE_IN` |
| 处理 | `wms_pack` | HU 拆分/合并 | 无数量事务（除非改包装出账） |
| 处理 | `production_operation` | `work_order_operation` | `ISSUE_TO_WO / RCV_WO` |
| 处理 | `vas_operation` | VAS 工单工序 | 按 `inventory_effect` 决定 |
| 处理 | `service_visit` | 服务工单步骤 | 备件 `ISSUE_TO_WO` |
| 资产 | `asset_install` / `asset_transfer` / `asset_verify` / `asset_dispose` / `asset_loan` / `asset_return` | 资产卡 + 安装记录（P2 `asset_task`） | **无库存事务**（备件领用除外） |
| 校验 | `wms_inspection` | 检验单 | `STS_OUT/STS_IN`（若改状态） |
| 校验 | `acceptance` | 被验收单据 | 无 |
| 校验 | `wms_count` | 盘点单行 | 差异才 `ADJ_IN/ADJ_OUT` |
| 采集 | `data_collection` | `measurement_record` | 无 |

**四条判定规则**

1. `task_kind` 描述动作（拣/上/移/盘/检/装/转/处置），不描述单据类型（销售/采购/工单）。
2. `doc_ref_type/id` 指向业务来源；任务不复制来源单据的关键字段。
3. 只有"核心物理/数量事实"才建 1:1 类型化扩展；其余放 `inputs` 即为过渡态，必须迁移。
4. 移动类的账务形态：**跨库位一律写数量对**（有 HU 时按 HU 内容逐 物料×批次 展开，另加 1 条 `hu_transactions(move)`）；只有同库位拆并（`split / consolidate`）才只写 HU 事件。依据：`inventory_balances` 唯一键无 `hu_id`，纯 HU 事件无法迁移余额（2026-11-25 修正）。

---

## 5. 多场景覆盖矩阵

| # | 场景 | 来源单据 | 计划/定义 | 执行 | 物理事实 | 结果/验收 | 判定 |
|---|---|---|---|---|---|---|---|
| 1 | 物料移动 | 手工/移库 | `location_class` | `wms_move` | `warehouse_task` +（HU 位置事件 / MOVE 对） | 库位变化 | ✅ P1 |
| 2 | 收货上架 | `receipt` | `putaway_rule` | `wms_putaway` | `RCV_PO` +（HU 位置事件 / MOVE 对） | 余额入账 | ✅ P0/P1 |
| 3 | 拣货发运 | `delivery_line` | `wave` / 策略序列 | `wms_pick` + `wms_pack` + `wms_stage` | 预留 → 位置事件/MOVE → `ISSUE_TO_SHIP` | POD | ✅ P1 |
| 4 | 补货 | 缺口/策略 | `replenishment_policy` | `wms_replenish` | 位置事件 / MOVE 对 | 拣货面可用量 | ✅ P1 |
| 5 | 盘点 | 计划/循环 | `count_template`（P1） | `wms_count` | 差异 `ADJ_IN/OUT` | `inventory_count_line` | ✅ P1 |
| 6 | 生产 | `work_order(production)` | `work_definition` + BOM | `production_operation` | `ISSUE_TO_WO` + `RCV_WO` | `operation.qty_confirmed` | 🟡 报工缺 good/scrap（P2） |
| 7 | 组装/组套/拆套 | `work_order(vas/production)` | BOM + `inventory_effect` | `vas_operation` | `ISSUE_TO_WO` + `RCV_WO` | HU 重新封装 | ✅ P1（补 `inventory_effect`） |
| 8 | VAS | `work_order(order_type=vas)` | 服务步骤 | `vas_operation` | 按 `inventory_effect`：none/repack/consume | 属性/包装/质量 | ✅ P1 |
| 9 | Pack | `delivery_line` | HU + 包装物料（`packaging_item_id` 指向 `items`） | `wms_pack` | HU 层级变化 | 包裹清单 | 🟡 无包装规格/BOM（P2：`pack_spec`） |
| 10 | 服务作业 | `service_request` | `work_order(service/repair/install/maintenance)` | `service_visit` | 备件 `ISSUE_TO_WO` | 服务完成/客户确认 | 🟡 执行任务化 P2 |
| 11 | 上门服务 | `service_request` | 同上；多次上门 = 多张工单 | `service_visit` + `task_group(service_dispatch)` | 同上 | 每次上门独立记录 | 🟡 P2 |
| 12 | 检测采集 | `inspection(source_doc_type)` | `inspection_plan` + `inspection_characteristic` | `wms_inspection` / `data_collection` | `STS_*`（如改状态） | `measurement_record` | 🟡 任务化 P2，数据模型已具备 |
| 13 | 验收 | delivery / 安装 / 服务 | — | `acceptance`（P2） | 无 | `delivery.pod_*` / `commission_result` / 检验结论 | ✅ 结果落点已存在 |
| 14 | 调拨 | `transfer_order` | — | `wms_pick` + 在途 + 收货 | 两段事务 | 两端余额 | ✅ 现有 |
| 15 | 退货/返工 | 退货 delivery / `work_order(repair)` | `inventory_effect` | `wms_pick` / `service_visit` | `RCV_*` / `ISSUE_TO_WO` | 逆向红字 | ✅ 基本；返工链接 P2 |
| 16 | 资产安装/投运 | `work_order(install)` | `work_order_equipment` | `asset_install`（P1 用工序） | `equipment_installation` | `commission_result` | ✅ P1 |
| 17 | 资产转移 | 手工/工单 | `location_class.is_operational` | `asset_transfer` | 安装记录（关旧开新） | 位置/保管人变化 | 🟡 P1 补动作 |
| 18 | 资产核查 | 计划 | `asset_verification`（P2） | `asset_verify` | 无库存事务 | 盘到/盘亏/位置不符 | 🟡 P2 |
| 19 | 资产处置 | 审批 | `asset_disposal`（P2） | `asset_dispose` | 无库存事务 | 财务链接/损益 | 🟡 P2 |
| 20 | 资产维护 | 维护计划 | `maintenance_plan`（P2） | `asset_maintain` / 工单 | 备件 `ISSUE_TO_WO` | 维护历史 | 🟡 P2 |

**结论**：20 个场景无"需要新业务域"的缺口；7 个 🟡 全部是**字段/枚举/动作/任务化**级别，不影响骨架成立。

---

## 6. 上下游关系（按单据链）

### 6.1 采购 → 库存

```
purchase_order → receipt → inspection(receiving) → putaway(task) → inventory_transaction(RCV_PO) + 位置事件/MOVE
                                 ↓ 不合格
                          inventory_lock / 退货
```

- 检验与上架可并行/串行，由 `inspection` 的 `source_doc_type=receipt` 关联。
- 上架任务引用收货行，不复制数量；数量以事务为准。

### 6.2 销售 → 交付 → 发运

```
sales_order_line → delivery_line → wave_line → inventory_reservation → task(wms_pick)
                → wms_pack → wms_stage → ISSUE_TO_SHIP → delivery.pod_*
```

- 需求-供给钉住走 `demand_trace_links`；执行消耗走 `doc_flow_edges`。
- `delivery` 不存 `work_order_id`；跨单据关系走图。

### 6.3 生产 / 组装 / VAS

```
work_order(production/vas) → work_order_component → 领料 ISSUE_TO_WO
                           → work_order_operation → production/vas_operation
                           → 完工 RCV_WO → handling_unit / inventory_balance
```

- 线边仓 = 普通库位 + `is_line_side`；倒冲 = 自动生成 `ISSUE_TO_WO`，不建第二套账。
- 组套/拆套用 `inventory_effect ∈ {none, repack, consume_produce}` 区分，禁止一律走 `RCV_WO`。

### 6.4 服务 → 上门

```
service_request → work_order(service/repair/install/maintenance)
                → work_order_operation（上门步骤）
                → task(service_visit) → 备件 ISSUE_TO_WO
                → 验收（客户确认 / equipment_installation.commission_result）
```

- 多次上门 = 多张工单；不建 `service_visit` 对象。
- `work_order_operations` 表注释已明确"生产工序 / 上门服务步骤统一命名"。

### 6.5 盘点 / 调拨

```
inventory_count → inventory_count_line → wms_count → 差异 ADJ_IN/ADJ_OUT
transfer_order → 发出事务 → 在途 → 接收事务（跨组织，不走 MOVE）
```

### 6.6 资产作业

```
work_order(install/maintenance) → work_order_equipment → task(asset_install/asset_maintain)
        → equipment_installation（位置/保管历史）
        → equipment.lifecycle_status / location_id（投影）

asset_verification → 差异 → asset_transfer / asset_disposal
asset_disposal → 审批 → 财务链接 → RETIRED/SCRAPPED
```

- 资产位置变化**不写库存事务**；备件领用才写 `ISSUE_TO_WO`。
- 资产盘点不复用 `inventory_count`；差异不改库存余额。
- 可周转包装/工装同时是 HU 与资产时，用 `equipment.hu_id` 关联（P2）。

---

## 7. 十条统一规则（SOT）

1. **一个执行引擎**：所有作业都是 `task`；类型化扩展只在必要时建。
2. **任务不持有单据状态**：`delivery.status`、`work_order.status` 由各自动作写。
3. **单据不持有任务进度**：进度读时聚合，不落 `completed_count`。
4. **移动分两种账**：有 HU 的移库只写 HU 位置事件；无 HU 散货才写 `MOVE_OUT + MOVE_IN`（同组织、同量、同状态、同段）；跨边界用专用事务。
5. **结果落在被作用对象**：报工落工序、检验落检验单、POD 落交付、验收落安装记录。
6. **分组不是单据**：`task_group` 只做分配/排序/进度，不产生事务。
7. **关系走图**：需求-供给、单据-单据用 `demand_trace_links` / `doc_flow_edges`，不新增外键。
8. **核心事实不进 JSON**：`inputs/meta` 只能是过渡态，P1 必须类型化。
9. **资产不写库存事务**：安装/转移/核查/处置都不动数量账；只有领用转资产与退库两处相交。
10. **异常不是案例**：`task_exception` 只记执行偏差；只有命中升级条件才建 `case`，案头不写账、由 `case_action` 执行器过账（见 [异常与 Case 研究](file:///d:/filework/excel-to-diagram/docs/specs/research-task-exception-case-2026-11-24.md)）。

---

## 8. 覆盖度评估：能不能满足？

| 能力 | 判定 | 依据 |
|---|---|---|
| 多场景服务作业 | ✅ | `service_request` + `work_order` + `work_order_operation` 已统一 |
| 物料移动 | ✅ | `warehouse_task` + MOVE 对（P1） |
| 生产 | 🟡 | 计划/BOM/领料/完工齐备；报工缺 `qty_good/qty_scrapped`（P2） |
| 组装 / 组套 | ✅ | `order_type=vas/production` + BOM + `inventory_effect`（P1 补字段） |
| VAS | ✅ | 三类 `inventory_effect` 可与生产共用 |
| Pack | 🟡 | HU + 包装物料可用；无包装规格/BOM（P2 可选） |
| 上门服务 | 🟡 | 业务对象齐备；执行任务化与派工 P2 |
| 检测采集 | 🟡 | `inspection_characteristic` + `measurement_record` 已具备；任务化 P2 |
| 盘点 | ✅ | 盘点单/行 + 任务 + 差异调整 |
| 验收 | ✅ | POD / 投运验收 / 检验结论均有唯一落点 |
| 资产安装/投运/维护 | ✅ | `equipment` + `equipment_installation` + 工单设备 |
| 资产转移 | 🟡 | 补 `equipment.transfer` 动作（P1） |
| 资产核查/处置 | 🟡 | `asset_verification` / `asset_disposal`（P2） |
| 资产进库存 | ⛔ | 明确不做；资产位置不写库存事务 |

**一句话**：作业层骨架**满足**；7 个 🟡 是"把已有能力接进任务引擎"的工作量，不是模型缺陷。

---

## 9. 分期与验收

| 期 | 内容 | 验收标准 |
|---|---|---|
| P0 | `task` 跑通"波次→任务→确认→移动"；`location_class`；B′ 余额 `hu_id` + 部分唯一索引 | 一张收货单可完成上架；移托盘不产生 MOVE 对；重复确认不重复记账 |
| P1 | `warehouse_task` / `task_exception` / `task_group` / `wave` / `work_area` / `putaway_rule` / `replenishment_policy` / `wms_pack` / `inventory_effect` / `task_kind_profile` / 资产保管人与 `equipment.transfer` | 每条 `wave_line` 恰有一个 pick 任务；发运后余额只减一次；VAS 三类效果各有断言；资产转移不产生库存事务 |
| P2 | `production_task`（报工）、`service_visit`、`acceptance`、`data_collection`、`service_dispatch`、Pack 规格、`asset_task` / `asset_verification` / `asset_disposal` / `maintenance_plan`、`transport_handover`（月台装卸，非任务） | 工序累计可重算；上门多次记录可追溯；检测值可回链检验行；资产盘点差异不改库存 |

**P2 的七个 🟡 不建议提前**：它们都会改动生产/服务/资产执行语义，应与 MES、服务域、资产域同批设计，避免在 WMS 项目内顺手改坏既有域。

---

## 10. 开放问题

1. `production_task` 的 `qty_good/qty_scrapped` 是否直接加到 `work_order_operation`（更省一张表，但历史明细不可重算）。
2. ~~Pack 是否需要"包装规格/BOM"主数据，还是只靠 `packaging_item_id` + HU 层级~~ **已定**：需要 `pack_spec` + `pack_spec_line`（层级×数量），归主数据册 P2；包装物料复用 `items`，自动选箱归 P3。见 [研究 §2.2](file:///d:/filework/excel-to-diagram/docs/specs/research-work-execution-followups-2026-11-25.md)。
3. `service_request → work_order` 的现有弱引用字段是否需要显式化（避免依赖 `source_case_id` 的隐式语义）。
4. `data_collection` 是独立任务类型，还是 `wms_inspection` 的子动作。
5. `task_group.group_type` 是否需要 `delivery_fulfillment`（当前由 `wave` 承担，暂不增设）。
6. ~~有 HU 与无 HU 共存时，盘点/预留是否统一按 HU 维度~~ **已定**：跟随库存键——有 HU 盘/分配到 HU，无 HU 盘/分配到库位；需求级预留不绑 HU，分配/硬预留才绑。见 [决策](file:///d:/filework/excel-to-diagram/docs/specs/research-hu-count-reservation-policy-2026-11-24.md)。
7. ~~散货虚拟 HU 是否最终引入~~ **已定**：不引入；改为 `location_class.hu_policy`（optional/required/forbidden），虚拟 HU 仅限迁移占位。见同文 §3。
8. 资产转移跨组织是改 `equipment.org_id` 还是新建资产卡；与 `asset_financial_link` 的同步时点。
9. 资产盘点范围是否按 `location_class.is_operational` 过滤。
