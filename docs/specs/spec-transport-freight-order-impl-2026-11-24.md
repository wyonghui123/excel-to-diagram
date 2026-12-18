# 运输计划产物实现规格：`transport_freight_unit` / `transport_freight_order` / `stop` / `line`（P2）

> **2026-12-18 命名校准（MD-T2）**：本规格计划产物改用 `transport_freight_*` 前缀，与既有结算单
> `freight_orders` / `freight_order_lines` 区分；下表为改名对照，正文对象/表名已按新名替换。
>
> | 旧计划名 | 新名（生效） |
> |---|---|
> | `freight_units` / BO `freight_unit` | `transport_freight_units` / BO `transport_freight_unit` |
> | `freight_orders`（计划） / BO `freight_order` | `transport_freight_orders` / BO `transport_freight_order` |
> | `freight_order_stops` / BO `freight_order_stop` | `transport_freight_order_stops` / BO `transport_freight_order_stop` |
> | `freight_order_lines`（计划） / BO `freight_order_line` | `transport_freight_order_lines` / BO `transport_freight_order_line` |
>
> 引用字段 `freight_order_stop_id` 同步记为 `transport_freight_order_stop_id`；结算单 `freight_orders` 不变。

> 范围：把头部产品校准后的「计划单元 + 运输单据 + 停靠 + 分配」落成元数据 schema。
> 不含：路线优化、招标流程 UI、结算、场院管理、分段运输（P3）。
> 关系设计：见 [运输 P1 spec 附录 A](file:///d:/filework/excel-to-diagram/docs/specs/spec-transport-foundation-p1-2026-11-24.md#L466)。
> 厂商校准：见 [TMS 头部研究 §5](file:///d:/filework/excel-to-diagram/docs/specs/research-tms-leaders-p1-2026-11-24.md#L166)。
> 前置约束：`python -m meta.tools.sync_schema --generate` 后必须 `--check` 0 漂移；新增表后必须重跑 `python tools/gen_tenant_tables.py`。

---

## 0. 三个前提

1. **计划单元独立**：`transport_freight_unit` 是「可计划需求」，`transport_freight_order_line` 是「分配」。禁止把需求行直接挂到 FO 行。
2. **状态不复制**：FU 的可计划状态由分配量读时聚合，**不落 `status` 列**；FO 状态只经动作迁移。
3. **不写库存**：FO/FU/stop/line 均不产生 `inventory_transaction` / `hu_transaction`；库存后果仍由需求单据的收货/发运动作承担。

---

## 1. 对象与分期

| 对象 | 表名 | 职责 | 租户 | 分期 |
|---|---|---|---|---|
| `transport_freight_unit` | `transport_freight_units` | 可计划需求单元；可拆、可挂 HU | tenant | P2 |
| `transport_freight_order` | `transport_freight_orders` | 运输单据头（承运商/运力/状态） | tenant | P2 |
| `transport_freight_order_stop` | `transport_freight_order_stops` | 停靠点与三套时间 | tenant（随 FO） | P2 |
| `transport_freight_order_line` | `transport_freight_order_lines` | FU 到 FO 的分配行 | tenant（随 FO） | P2 |

> `stop` / `line` 不设 `org_id`，组织归属由 FO 派生；`transport_freight_unit` 设 `org_id`（计划池需要按组织过滤）。

---

## 2. 元数据契约

### 2.1 `transport_freight_unit.yaml`

| 字段 | 类型 | 必填 | 约束/说明 |
|---|---|---|---|
| `id` | integer | 是 | PK |
| `unit_no` | string(30) | 是 | unique，`^FU[0-9A-Z]+$` |
| `demand_ref_type` | string(50) | 是 | enum：delivery_line / shipment_line / transfer_order_line |
| `demand_ref_id` | integer | 是 | 多态弱引用，**不建 FK**，由守卫校验存在性 |
| `demand_ref_no` | string(50) | 否 | 需求行号快照，仅展示 |
| `org_id` | integer | 是 | `value_help → org` |
| `item_id` | integer | 是 | `value_help → item` |
| `qty` | number | 是 | > 0 |
| `uom_id` | integer | 是 | `value_help → uom` |
| `hu_id` | integer | 否 | `value_help → handling_unit`；为空表示散货 |
| `gross_weight` | number | 否 | 计划快照；semantics.snapshot = true |
| `gross_volume` | number | 否 | 计划快照 |
| `splittable` | boolean | 是 | 默认 true |
| `parent_unit_id` | integer | 否 | 自引用（拆分来源） |
| `is_cancelled` | boolean | 是 | 默认 false；取消的计划单元不参与计划池 |
| `created_at` / `updated_at` | datetime | — | audit_aspect |

- **不落**：`status`、`allocated_qty`（均派生）。
- 索引：`(unit_no)` unique、`(demand_ref_type, demand_ref_id)`、`(org_id, is_cancelled)`、`(hu_id)`、`(item_id)`。
- 关系：`parent_unit_id → transport_freight_units.id`（N:1，自引用）。
- 删除策略：`restrict`，被 `transport_freight_order_lines` 引用时禁止删除。
- 守卫：`transport_freight_unit_demand_ref_exists`（按 type 查对应行表）。

### 2.2 `transport_freight_order.yaml`

| 字段 | 类型 | 必填 | 约束/说明 |
|---|---|---|---|
| `id` | integer | 是 | PK |
| `order_no` | string(30) | 是 | unique，`^FO[0-9A-Z]+$` |
| `org_id` | integer | 是 | 运输组织 |
| `status` | string(20) | 是 | enum 见下 |
| `carrier_party_id` | integer | 是 | `value_help → party`（承运商角色候选集） |
| `mode_id` | integer | 否 | `value_help → transport_mode` |
| `vehicle_resource_id` | integer | 否 | `resource_kind='vehicle'` |
| `driver_resource_id` | integer | 否 | `resource_kind='person'` + `role='driver'` |
| `rate_table_id` | integer | 否 | 协议头，仅审计 |
| `currency_id` | integer | 否 | 币种 |
| `tender_status` | string(20) | 否 | not_invited / invited / responded / awarded / declined；自有运力为空 |
| `note` | string(255) | 否 | 备注 |

- `status` 枚举：draft / planned / tendered / accepted / assigned / dispatched / in_transit / completed / cancelled。
- **不落**：`planned_departure_at`（由 stop 聚合）、`total_amount`（结算域）。
- 索引：`(order_no)` unique、`(org_id, status)`、`(carrier_party_id)`、`(vehicle_resource_id)`、`(tender_status)`。
- 关系：carrier / mode / vehicle / driver / rate_table / currency 均 N:1。
- 删除策略：`restrict`，存在 stop/line 时禁止删除。
- 守卫：`transport_freight_order_carrier_active`、`transport_freight_order_own_fleet_resources`、`transport_freight_order_tender_axis`。

### 2.3 `transport_freight_order_stop.yaml`

| 字段 | 类型 | 必填 | 约束/说明 |
|---|---|---|---|
| `id` | integer | 是 | PK |
| `transport_freight_order_id` | integer | 是 | FK，restrict |
| `seq` | integer | 是 | ≥ 1；`(transport_freight_order_id, seq)` unique |
| `stop_type` | string(20) | 是 | pickup / delivery / both |
| `location_id` | integer | 是 | `value_help → location`，`status=active` |
| `party_id` | integer | 否 | 供应商/客户 |
| `dock_resource_id` | integer | 否 | `resource_kind='facility'` + `role='dock_door'` |
| `planned_arrival_at` / `planned_departure_at` | datetime | 否 | 计划值；外协中标后冻结 |
| `estimated_arrival_at` / `estimated_departure_at` | datetime | 否 | 预计值，可更新 |
| `actual_arrival_at` / `actual_departure_at` | datetime | 否 | **投影**，不独立编辑 |
| `actual_source` | string(20) | 否 | wms_handover / transport_event / manual |
| `note` | string(255) | 否 | 备注 |

- 索引：`(transport_freight_order_id, seq)` unique、`(location_id)`、`(dock_resource_id)`、`(planned_arrival_at)`。
- 守卫：`transport_freight_order_stop_location_active`、`transport_freight_order_stop_dock_role`、`transport_freight_order_stop_seq_positive`。

### 2.4 `transport_freight_order_line.yaml`

| 字段 | 类型 | 必填 | 约束/说明 |
|---|---|---|---|
| `id` | integer | 是 | PK |
| `transport_freight_order_id` | integer | 是 | FK，restrict |
| `line_no` | integer | 是 | `(transport_freight_order_id, line_no)` unique |
| `transport_freight_unit_id` | integer | 是 | FK，restrict |
| `qty` | number | 是 | 分配量，> 0 |
| `pickup_stop_id` | integer | 是 | 必须属于同一 FO |
| `delivery_stop_id` | integer | 是 | 必须属于同一 FO |
| `rate_record_id` | integer | 否 | 命中价目 |

- 索引：`(transport_freight_order_id, line_no)` unique、`(transport_freight_unit_id)`、`(pickup_stop_id)`、`(delivery_stop_id)`。
- 守卫：`transport_freight_order_line_allocation_le_unit`、`transport_freight_order_line_stop_order`、`transport_freight_order_line_stop_same_order`。

---

## 3. 单一事实矩阵（含本轮审视修正）

| # | 事实 | 唯一权威 | 投影/派生 | 禁止 |
|---|---|---|---|---|
| F1 | 需求身份与数量 | `transport_freight_unit(demand_ref, qty)` | 需求行剩余量 = 行量 − FU 合计 | FO 行直接挂需求行 |
| F2 | 计划分配量 | `transport_freight_order_line.qty` | FU 已分配 = Σ 有效 FO 行；计划态读时判定 | `transport_freight_unit.allocated_qty` / `status` 列 |
| F3 | 停靠顺序 | `transport_freight_order_stop.seq` | — | 行上存 seq |
| F4 | 计划时间 | `stop.planned_*` | — | 写回需求单据 |
| F5 | 实际时间 | 仓库停靠=`transport_handover`；非仓库=`transport_event` | `stop.actual_*`（按 `actual_source`） | 手改仓库停靠 actual |
| F6 | 承运商 | `transport_freight_order.carrier_party_id` | — | 双写需求单据 `carrier_name` |
| F7 | 车辆/司机 | FO 头 | — | stop 上重复存 |
| F8 | 门 | `stop.dock_resource_id` | 作业区由 location 派生 | 落「源区/目标区」列 |
| F9 | 重量/体积 | `transport_freight_unit` 计划快照 | 结算取 HU | FO 行复制 |
| F10 | 运输状态 | `transport_freight_order.status` | FU 计划态由分配量派生 | FU 落 `status` |
| F11 | 库存事实 | `inventory_transaction`（需求单据动作） | 余额投影 | FO 任何动作写账 |
| F12 | 需求单据状态 | 需求单据自身 | — | FO 回写单据状态 |

### 本轮审视的 3 处修正

1. **删除 `transport_freight_unit.status`**。原附录把它当落库字段，但 `unplanned/partially_planned/planned` 完全由分配量派生，`in_transit/completed` 由 FO 状态派生；落列必然漂移。改为 `is_cancelled` + 读时聚合。
2. **FO-08 改写**。原「配完置 planned」是写状态；改为「Σ `line.qty` ≤ `unit.qty`，计划态读时判定」。
3. **`stop.actual_*` 明确为投影**。仅保留 `actual_source` 区分权威来源；仓库停靠不得手工改写。

---

## 4. 状态机与动作

### 4.1 `transport_freight_order`

```
draft → planned → tendered → accepted → assigned → dispatched → in_transit → completed
   └──────────────┴──────────┴───────────┴────────────┴────────────→ cancelled
```

| 动作 | from | to | 说明 |
|---|---|---|---|
| `plan` | draft | planned | 生成 stops/lines 后 |
| `tender` | planned | tendered | 外协发起（`tender_status='invited'`） |
| `award` | tendered | accepted | 中标（`tender_status='awarded'`） |
| `assign` | planned/accepted | assigned | 自有：绑车+司机 |
| `dispatch` | assigned/accepted | dispatched | 发布给 WMS（只读 ETA） |
| `start` | dispatched | in_transit | 首停靠出发 |
| `complete` | in_transit | completed | 末停靠完成 |
| `cancel` | 任意非终态 | cancelled | 释放分配，FU 回到计划池 |

### 4.2 `transport_freight_unit`（无状态字段）

| 派生值 | 规则 |
|---|---|
| `unplanned` | 无有效分配行 |
| `partially_planned` | 0 < Σ `line.qty` < `unit.qty` |
| `planned` | Σ `line.qty` = `unit.qty` |
| 可用量 | `unit.qty − Σ 有效 line.qty`（`is_cancelled=false` 且 FO 非 cancelled） |

---

## 5. 元数据驱动规范审视清单

| # | 规范 | 本方案落法 | 结论 |
|---|---|---|---|
| 1 | 全部表由 YAML 声明，禁止手写 DDL | 4 个 schema 文件 | 通过 |
| 2 | 生成后 0 漂移 | `sync_schema --generate` → `--check` | 待执行 |
| 3 | 租户分类 | 4 表默认 tenant；stop/line 随 FO | 待 `gen_tenant_tables` 重生成 |
| 4 | 业务编码 | `unit_no` / `order_no` 均 pattern+unique | 通过 |
| 5 | 枚举受控 | status/tender_status/stop_type/actual_source/demand_ref_type 用 `enum_values` | 通过 |
| 6 | 同域真外键 + relations | FO↔stop/line、line↔FU、line↔stop | 通过 |
| 7 | 跨域引用用 value_help | party/resource/location/rate_record/org/item/uom | 通过 |
| 8 | 多态引用 | `demand_ref_type/id` 弱引用 + 守卫 | 通过（无 DB FK，需巡检） |
| 9 | 删除保护 | FO/FU `restrict` | 通过 |
| 10 | 审计 | 4 表 `aspects: [audit_aspect]` | 通过 |
| 11 | 动作单一真源 | FO `transitions` + `rules` | 通过 |
| 12 | 子表内嵌 | FO → stops/lines `associations` | 通过 |
| 13 | 权限 | `transport_freight_order:create/update/delete` 等 | 通过 |
| 14 | 导入导出 | FO 头可导入；stop/line 关闭 | 通过 |
| 15 | 测试入口 | `python d:\filework\test.py --single meta/tests/test_transport_freight_order.py` | 待执行 |

---

## 6. 实现步骤

1. **写 4 个 schema**：`meta/schemas/transport_freight_unit.yaml`、`transport_freight_order.yaml`、`transport_freight_order_stop.yaml`、`transport_freight_order_line.yaml`。
2. **生成 DDL**：`python -m meta.tools.sync_schema --generate`。
3. **租户分类**：`python tools/gen_tenant_tables.py`。
4. **零漂移校验**：`python -m meta.tools.sync_schema --check`。
5. **守卫注册**：在 `meta/core/guard_registry.py` 注册 §2 的 6 个守卫；字段级枚举不写守卫。
6. **测试**：新增 `meta/tests/test_transport_freight_order.py`。
7. **回归**：`python d:\filework\test.py --failed` 串行确认。

> 不在共享 dev 库执行 `--apply`；只产出迁移脚本，按发布流程走。

---

## 7. 测试计划

| 用例 | 断言 |
|---|---|
| 契约 | 4 表存在；FU 无 `status`/`allocated_qty` 列；stop 有 `actual_source` |
| 分配上限 | Σ `line.qty` > `unit.qty` 被拒 |
| 派生计划态 | 0 / 部分 / 全额 三种聚合结果正确 |
| 停靠顺序 | `pickup.seq >= delivery.seq` 被拒 |
| 跨 FO 停靠 | 引用其他 FO 的 stop 被拒 |
| 自有运力 | 内部承运缺 vehicle/driver 被拒；外协允许为空 |
| 计划时间冻结 | 中标后改 `planned_arrival_at` 被拒 |
| 不写库存 | FO 全动作后 `inventory_transaction` 计数为 0 |
| 多态需求 | 不存在的 `demand_ref` 被拒 |
| 禁止重复建模 | 不存在 `load` / `vehicle` / `driver` / `shipment_stop` 表 |

---

## 8. 风险与待决

| # | 风险/待决 | 处置 |
|---|---|---|
| R1 | 多态 `demand_ref` 无 DB 外键，可能悬空 | 守卫 + 定时巡检；需求行删除走 restrict 或先清 FU |
| R2 | `stop.actual_*` 投影可能与 handover 短暂不一致 | 以 handover 为准；提供对账脚本，不做双向写 |
| R3 | 中标后改计划时间 | 走 `cancel + 重计划` 或改约，不改历史 FO |
| R4 | `load` 层缺失（多 FO 同车） | P3 引入，不预先建表 |
| R5 | 多段多承运商 | P3 `transport_freight_order_segment` |
| R6 | `party_internal` 视图口径 | 与 P1 既有单一事实一致，不自建判定 |

---

## 9. 补遗：外部引用、tender 与计划/实际边界（2026-11-24）

> 作业层对应项见 [作业层 impl §13](file:///d:/filework/excel-to-diagram/docs/specs/spec-wms-work-execution-impl-2026-11-23.md#L657)。

### 9.1 补充任务

| ID | 任务 | 期 | 说明 |
|---|---|---|---|
| C7 | 外部引用 | P2 | FO / stop / handover 增 `external_system` + `external_ref_type` + `external_ref`，并加唯一约束 |
| C8 | tender 模式 | P2 / P3 | P2 单承运商预指定 + `tender_status`；P3 建 `transport_freight_order_tender` 支持多报价 |
| C9 | 投影对账 | P2 | 定时核对 `stop.actual_*` 与 `transport_handover` / 运输事件 |
| C10 | 移动端交接 | P2 | 扫码定位 FO/stop、拍照、签名；离线队列带 `client_token` |

四段业务键映射：

| TM 键 | 本平台落点 |
|---|---|
| ERP_SOURCE_HDR_REF | `transport_freight_unit.demand_ref_no` |
| SHIPMENT_REF | `transport_freight_order.external_ref`（type = shipment） |
| LINE_REF | `transport_freight_order_line.external_ref` |
| SYSTEM_REF | `transport_handover.external_ref` |

### 9.2 单一事实冲突与裁定

| # | 冲突 | 裁定 |
|---|---|---|
| S1 | `task_group.executor_resource_id` 与 `transport_freight_order.vehicle_resource_id` | FO 是运输计划权威；`transport_trip` 组不另存 |
| S2 | FO 与 handover 的车辆/司机同名 | FO = 计划；handover 字段改 `actual_*` |
| S3 | 门出现在 appointment / stop / handover | 预约 = 占用、stop = 计划、handover = 实际；互不双写 |
| S4 | appointment 窗口与 `stop.planned_*` | appointment 是承诺窗；确认时单向同步到 stop，之后改动走改约 |
| S5 | handover 承运商与 FO 承运商 | 允许不一致；不一致必须记 `discrepancy_code='carrier_changed'` |

### 9.3 Phase 0 追加冻结

1. 外部引用：一表一方案，四段键映射固定
2. tender：P2 单承运商，不做多报价
3. 计划/实际：FO = 计划，handover = 实际（`actual_*`）
4. 门：三层各存各的，禁止互写
5. 不做 `load` 层

### 9.4 对 §2 守卫的修订

- `transport_freight_order_carrier_active` 改为「计划承运商必须存在且启用；实际承运商在 handover 上可不同」。
- 新增 `transport_freight_order_external_ref_unique`：`external_system + external_ref_type + external_ref` 唯一。
- 新增 `transport_handover_carrier_variance`：`actual_carrier_party_id` 与 FO 不一致时 `discrepancy_code` 必填。
