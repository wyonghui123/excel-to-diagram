# 运输执行 C1–C6 实现规格（决定版 · SOT 复核后）

> 上游：`docs/specs/spec-wms-work-execution-impl-2026-11-23.md` §12（F1–F4 / R1–R5 / §12.5–12.6）、`docs/specs/tasks-wms-work-execution-2026-11-25.md` §5（C1–C6）。
> 本文件只做**决定**：对象字段、服务签名、校验矩阵、测试用例、验证命令。与上游冲突时以上游 SOT / AC 为准，本文件补足实现细节。
> 范围：自营物流（自有运力 + 外协），**不建** `freight_order` / `shipment_stop` / `wms_load` / `wms_unload`。

---

## 0. 决策摘要（SOT 复核后修订）

| # | 决策 | 理由 |
|---|---|---|
| D-1 | 只新增 1 张表 `transport_appointment`（`transport_appointments`） | 其余对象均已存在或在 P1 建好 |
| D-2 | 新增 2 个服务文件：`transport_appointment_service.py`、`transport_execution_service.py` | 预约状态机与月台执行分离；`transport_handover` 只有追加事实、无状态机（§12.5） |
| D-3 | 新增迁移 `v375__transport_appointment_enums.py`（仅枚举） | 沿用 v369/v370 模式；不建表（表由 `sync_schema --execute` 从 YAML 建） |
| D-4 | `record_handover()` 是**唯一**交接写入口，永不写 `tasks` / `inventory_transactions` / `inventory_balances` | AC-16 / AC-17 / SOT-E21 |
| D-5 | 装载（load）强校验：本单据 `wms_stage` 任务必须全部 `done` | §12.6-3 |
| D-6 | 外协 `load` 必须带 `seal_no`；自有运力不要求 | AC-19 |
| D-7 | F1 上架任务创建入口 `create_putaway_tasks()`：单据必须已有 `unload` 交接（且早于收货过账）+ 已过账收货事务；可配置弱化 | §12.2 顺序约束 |
| D-8 | 趟次 `create_transport_trip()` **只挂接既有任务**（写 `group_id/group_seq`），不新建任务、不写车辆/司机 | S1 / EX-05 / SOT-E20 |
| D-9 | 逆向 R1–R5 只登记映射 + `handover_type='return'`；R4 仅改 `handling_units.status`，0 数量事务 | §12.4 |
| D-10 | 差异码统一校验 `reason_codes.scope ∈ (transport, common)` 且 `is_active=1` | A10 / §12.6-4 |
| D-11 | 幂等键：`(doc_ref_type, doc_ref_id, handover_type, seq)` 唯一；**`seq` 为必填输入**，重试回传同一 `seq` | AC-20 / uq_transport_handovers_doc |
| D-12 | 对账 `reconcile_handovers()` 只做**本表内**一致性（类型计数 / `return` 无事务），不读不存在的 stop 表 | FO 未落地，避免假依赖 |
| D-13 | 预约表只存**计划门 + 计划时段 + 状态**；不存车辆/司机/车牌/承运商 | C1「门 + 时段」；实际值唯一权威 = `transport_handover`（SOT-E19/E28）；计划运力留在运输单据 |
| D-14 | `appointment_no` 由调用方提供并保证唯一 | 不新增第二套取号机制（`number_sequences` 是唯一编号源） |

---

## 1. SOT 复核矩阵（本规格的单一事实落点）

| 事实 | 唯一权威 | 本规格行为 | 禁止 |
|---|---|---|---|
| 预约状态 / 计划窗口 / 计划门 | `transport_appointments`（本表） | 只经 `TransportAppointmentService` 迁移 | 把到场/完成写回预约；在 handover 存预约状态 |
| 实际车牌 / 司机 / 封条 / 门 / 起止 | `transport_handovers.actual_*` | 只在 `record_handover()` 写 | 在预约或单据备注复制实际值 |
| 交接是否发生 | `transport_handovers`（追加事实） | 无状态机；`seq` 由调用方给定 | 给 handover 加 status 列 |
| 装车/卸车的库存后果 | 收货/发运动作产生的事务 | 交接路径 0 事务 | 在 handover 内调过账 |
| 上架任务创建前置 | `inventory_transactions` 收货事务 + unload 交接时间 | 服务只读校验 | 用任务状态/备注代替过账事实 |
| 停靠顺序 | `task_group(transport_trip)` + `task.group_seq` | 只挂接既有任务 | 新建任务/stop 表 |
| 异常见解分层 | 各层唯一落点（§12.3） | 预约层不写 `task_exceptions`；月台层不建任务 | 三层互相承载 |
| 差异原因码 | `reason_codes`（scope=transport/common） | 只校验，不在 handover 存码表快照 | 另立运输码表 |
| 逆向单据族 | 既有 `deliveries` / 退货类单据 | 不新建对象 | 新造 R1–R5 单据码 |

---

## 2. C1 `transport_appointment`（新表）

**文件**：`meta/schemas/transport_appointment.yaml`（新建）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | integer | 是 | PK |
| `appointment_no` | string(30) | 是 | 唯一；调用方提供（不新增取号服务） |
| `doc_ref_type` | string(50) | 是 | shipment / delivery / transfer_order |
| `doc_ref_id` | integer | 是 | 单据 ID |
| `handover_type` | string(20) | 是 | `value_help → handover_type`（load / unload / return） |
| `dock_resource_id` | integer | 否 | 计划月台门（`resource_kind='facility'`, `role='dock_door'`，弱引用） |
| `scheduled_start_at` | datetime | 是 | 计划开始（改窗留痕由 audit_aspect 记录） |
| `scheduled_end_at` | datetime | 否 | 计划结束 |
| `status` | string(20) | 是 | `value_help → appointment_status`；默认 `requested` |
| `checked_in_at` | datetime | 否 | 到场时间 |
| `completed_at` | datetime | 否 | 完成时间 |
| `cancelled_reason` | string(255) | 否 | 取消原因 |
| `org_id` | integer | 是 | 组织域（可见性/权限范围） |
| `note` | string(255) | 否 | 备注（无预约到场说明等） |
| `created_by` / `created_at` / `updated_by` / `updated_at` | — | — | audit_aspect |

- 唯一键：`appointment_no`
- 索引：`(doc_ref_type, doc_ref_id)`、`(dock_resource_id, scheduled_start_at)`、`(status, scheduled_start_at)`
- `aspects: [audit_aspect]`；`skip_generic_api: true`（只经服务写入）
- **不存**：实际车牌 / 封条 / 司机姓名 / 实际门 / 实际承运商（唯一权威 = `transport_handover.actual_*`，SOT-E19/E28）

**枚举迁移** `meta/migrations/v375__transport_appointment_enums.py`：

| enum_type_id | 值 |
|---|---|
| `appointment_status` | requested / confirmed / checked_in / completed / cancelled |

（`handover_type` 已在 v369 注册，不重复。）

**服务** `meta/services/transport_appointment_service.py`：

```python
class TransportAppointmentService:
    def create(self, payload, actor=None) -> dict
    def confirm(self, appointment_id, actor=None) -> dict
    def reschedule(self, appointment_id, scheduled_start_at, scheduled_end_at=None, actor=None) -> dict
    def change_dock(self, appointment_id, dock_resource_id, actor=None) -> dict
    def check_in(self, appointment_id, payload=None, actor=None) -> dict
    def complete(self, appointment_id, actor=None) -> dict
    def cancel(self, appointment_id, reason, actor=None) -> dict
    def get(self, appointment_id) -> dict
```

状态机（错误码 `APPOINTMENT_STATUS_INVALID`）：`requested → confirmed → checked_in → completed`；`requested / confirmed / checked_in → cancelled`。`reschedule` / `change_dock` 仅允许 `requested / confirmed`，通过 `updated_at` + `audit_aspect` 留痕。创建校验：`appointment_no` / `doc_ref_type` / `doc_ref_id` / `scheduled_start_at` 必填，`handover_type ∈ (load, unload, return)`，`scheduled_end_at ≥ scheduled_start_at`。

---

## 3. C2 F1 入库卸货（编排约束）

**服务**：`meta/services/transport_execution_service.py` → `TransportExecutionService`

```python
def create_putaway_tasks(self, doc_ref_type, doc_ref_id, lines,
                         receipt_ref=None, stow_after_receipt=True,
                         actor=None) -> dict
```

规则（错误码）：

1. `lines` 至少 1 行，每行必须有 `item_id / uom_id / qty / from_location_id / to_location_id`；否则 `PUTAWAY_LINE_INVALID`。
2. 必须存在 `transport_handovers(doc_ref_type, doc_ref_id, handover_type='unload')`；否则 `INBOUND_UNLOAD_REQUIRED`。
3. 必须存在已过账收货事务：`inventory_transactions t JOIN inventory_transaction_types ty ON ty.id=t.transaction_type_id`，条件 `t.source_doc_type = receipt_ref[0] AND t.source_doc_id = receipt_ref[1] AND ty.category='receipt'`；`receipt_ref` 默认取 `(doc_ref_type, doc_ref_id)`。缺 → `PUTAWAY_BEFORE_RECEIPT`。
4. 顺序：`unload.actual_start_at ≤ MIN(receipt.created_at)`；否则 `INBOUND_ORDER_INVALID`。
5. 第 3/4 条仅在 `stow_after_receipt=False` 时跳过；该开关只由控制参数 `wms_allow_putaway_before_receipt` 暴露（默认关闭），不开放给普通调用方。
6. 按 `origin_key = 'putaway:{doc_ref_type}:{doc_ref_id}:{line_key}'` 幂等建 `tasks(task_kind='wms_putaway', doc_ref_type, doc_ref_id, status='ready')` + `warehouse_tasks`；重复调用返回已有 task id。
7. 不写任何 `inventory_transactions`。

---

## 4. C3 F2 出库装车

**服务方法**：

```python
def record_handover(self, doc_ref_type, doc_ref_id, handover_type,
                    seq, payload=None, actor=None) -> dict
def assert_load_allowed(self, doc_ref_type, doc_ref_id) -> None
```

`assert_load_allowed` 规则：

- 取 `tasks WHERE doc_ref_type=? AND doc_ref_id=? AND task_kind='wms_stage'`；
- 无 stage 任务或存在 `status != 'done'` → `LOAD_STAGE_INCOMPLETE`（§12.6-3 强约束）。

`record_handover` 规则：

1. `handover_type ∈ (load, unload, return)`；否则 `HANDOVER_TYPE_INVALID`。
2. `seq` 必填且 ≥1；否则 `HANDOVER_SEQ_REQUIRED`。
3. `handover_type='load'` → 先执行 `assert_load_allowed()`。
4. `payload.carrier_ownership == 'external'` 且 `load` 且 `seal_no` 为空 → `LOAD_SEAL_REQUIRED`（AC-19）；自有运力通过。该字段是**调用方实时输入**（来自运输计划），不落本表。
5. `discrepancy_code` 非空 → 查 `reason_codes(scope IN ('transport','common') AND is_active=1)`；不命中 → `HANDOVER_DISCREPANCY_INVALID`（C6 / A10）。
6. 唯一键幂等：同 `(doc_ref_type, doc_ref_id, handover_type, seq)` 已存在 → **直接返回原行**（AC-20），不重复插入。
7. 写入 `transport_handovers`：`actual_start_at` 默认当前时间，`actual_end_at` 可选；`appointment_id` 可为空（AC-18 blind arrival，`payload.note` 记录）。
8. `handover_type='return'` 且 `payload.hu_id` 非空 → 仅当 HU 当前状态 ∈ (`shipped`, `in_transit`) 时置 `open`；其他状态不动；**不写数量事务、不改 HU 位置**（R4）。
9. 本方法保证不写 `tasks` / `inventory_transactions` / `inventory_balances` / `handling_unit_items`（AC-16 / AC-17）；POD 回传复用 `deliveries.pod_ref / pod_received_at`，不新增字段。

---

## 5. C4 F3 仓间调拨

**服务方法**：

```python
def create_transport_trip(self, group_no, stops, title=None, org_id=None,
                          actor=None) -> dict
def trip_stops(self, group_id) -> list
```

- `stops`：`[{'task_id': str, 'seq': int≥1}]`，只**挂接既有任务**；`seq` 唯一且 ≥1，否则 `TRIP_STOP_INVALID`。
- 每个 `task_id` 必须存在，且当前 `group_id IS NULL` 或等于本组（防止跨组抢任务），否则 `TRIP_TASK_INVALID`。
- 建 `task_groups(group_no, group_type='transport_trip', status='draft', org_id)`；**不写** `executor_resource_id`（S1）。
- 更新 `tasks SET group_id=?, group_seq=?`（不建任务、不改任务状态、不写 doc_ref）。
- `trip_stops` 按 `group_seq ASC` 返回停靠顺序（多停靠顺序正确）。
- 调拨发运/收货事务由既有调拨服务负责；`record_handover`（load/unload）前后 `inventory_transactions` 计数不变（AC-16 / C4）。

---

## 6. C5 F4 厂内配送 + 逆向 R1–R5

**常量 / 方法**：

```python
REVERSE_FLOWS = {
  # 只描述「交接类型 + 库存后果 + 落点」，不新造单据码
  'R1': {'handover': 'unload', 'inventory_effect': 'receipt',  'extra': 'inspection + task_exception(仓内差异)'},
  'R2': {'handover': 'load',   'inventory_effect': 'issue'},
  'R3': {'handover': 'load/unload', 'inventory_effect': 'reverse_pair'},
  'R4': {'handover': 'return', 'inventory_effect': 'none'},
  'R5': {'handover': 'unload', 'inventory_effect': 'receipt'},
}
def reverse_flow(self, code) -> dict
```

- F4：工单/领料需求 → 复用 `create_transport_trip()` 挂接多点任务 + 既有 `WorkExecutionService.confirm_task()`（`wms_move/wms_stage`）→ `ISSUE_TO_WO`。本册**不新增**投料过账引擎。
- 逆向不新建单据族（§12.4）：单据落点复用既有 `deliveries`（`document_category='return'`）与退货类单据；本服务只提供 `handover_type='return'` 与映射查询。
- R4：`record_handover(..., 'return', ..., {'hu_id': ...})` 只改 HU 状态，0 `inventory_transactions`（用例断言）。

---

## 7. C6 异常分层与差异码

- **分层判据**（§12.3）以断言方式落入服务：
  - 预约层（迟到/早到/门不可用/无预约）→ 只改 `transport_appointments.status` / 时间 / 门；**不得**写 `task_exceptions`。
  - 月台层（短装/多装/破损/封条异常）→ 只写 `transport_handovers.discrepancy_code` + 单据差异；**不得**建任务/写库存。
  - 仓内层 → `task_exceptions`（既有 B4）。
- `discrepancy_code` 校验见 §4-5（scope=transport/common）。
- 对账：

```python
def reconcile_handovers(self, doc_ref_type, doc_ref_id, expected=None) -> dict
```

返回 `{ 'ok': bool, 'issues': [ {'code', 'detail'} ] }`，检查：
  1. `expected={'load': n, 'unload': m, 'return': k}` 与实际计数差异（`HANDOVER_COUNT_MISMATCH`）；
  2. `return` 类型存在数量事务（`RETURN_HAS_INVENTORY_TX`，应 0 条）。
（不检查 seq 连续性：`seq` 是调用方给定的幂等键，允许跳号。）

---

## 8. 测试（新建 `meta/tests/service/test_transport_execution.py`）

夹具：`meta/tests/shared/transport_execution_fixtures.py`（新建，集中全部 DML，测试正文无裸 SQL）。

| 用例 | 断言 |
|---|---|
| `test_ac18_blind_arrival_handover_without_appointment` | `appointment_id=None` 可落库 |
| `test_c1_appointment_state_machine_and_reschedule_trace` | 状态迁移；reschedule 后窗口更新且 `updated_at` 变化 |
| `test_ac19_external_load_requires_seal_no` | 外协缺 `seal_no` → `LOAD_SEAL_REQUIRED`；自带 `seal_no` / 自有运力通过 |
| `test_ac20_handover_idempotent_by_doc_type_seq` | 同 `(doc,type,seq)` 两次 → 1 行、同 id |
| `test_ac16_ac17_handover_writes_no_task_no_inventory_and_keeps_hu_location` | `tasks` / `inventory_transactions` 计数不变；HU 位置不变 |
| `test_c2_putaway_requires_unload_and_receipt_posting` | 缺 unload → `INBOUND_UNLOAD_REQUIRED`；缺收货事务 → `PUTAWAY_BEFORE_RECEIPT`；补齐后建 `wms_putaway` 成功且重复调用幂等 |
| `test_c2_unload_must_precede_receipt_posting` | 收货事务早于 unload → `INBOUND_ORDER_INVALID` |
| `test_c3_load_rejected_when_stage_incomplete` | stage 任务非 `done` → `LOAD_STAGE_INCOMPLETE`；置 `done` 后通过 |
| `test_c4_transport_trip_multi_stop_sequence_and_no_resource` | 只挂接既有任务；`trip_stops` 按 `group_seq` 升序；组无 `executor_resource_id`；交接前后事务数不变 |
| `test_c5_reverse_r4_return_only_hu_status` | HU `shipped → open`；0 数量事务 |
| `test_c6_discrepancy_scope_and_reconcile` | 错 scope 被拒；正确 scope 通过；`reconcile_handovers` 期望内 `ok=True`，差异计数返回 issue |

测试建表统一用 `meta.tests.shared.schema_subset.create_tables(conn, [...])`（从 `generated_schema.sql` 派生），需要先生成快照（见 §9）。

---

## 9. 交付顺序与验证门禁

| 步骤 | 动作 | 验证 |
|---|---|---|
| 1 | `meta/schemas/transport_appointment.yaml` | `python -m meta.tools.sync_schema --check --against snapshot` 0 漂移（生成快照后） |
| 2 | `v375__transport_appointment_enums.py` | `python meta/migrations/v375__transport_appointment_enums.py --verify` PASS |
| 3 | `python -m meta.tools.sync_schema --generate` + `--execute`（仅新增表） | `.schema_version.json` / `generated_schema.sql` 由命令改写，**不手改** |
| 4 | 两个服务文件 | 语法/导入检查；测试全绿 |
| 5 | `python d:\filework\test.py --file meta/tests/service/test_transport_execution.py` | 11/11 通过 |
| 6 | 回归：`test_work_execution_service.py` / `test_non_move_execution.py` / `test_task_exception_case.py` / `test_task_group_service.py` / `test_wave_allocation_service.py` | 全绿 |
| 7 | `python -m meta.tools.schema_lint` | 0 违规 |
| 8 | 任务册 §5 C1–C6 勾选 + 证据 | 提交 `[pm-authorized]` |

**不做清单**（防止范围蔓延）：不建 `freight_order` / `shipment_stop` / `task_dependency`；不改 `deliveries` / `shipment` 视图；不实现收货/发运过账引擎（复用现有）；不实现 `transport_appointment` 的前端页面与菜单（A15 任务看板仍挂起）；不在测试路径开放 `stow_after_receipt=False`。
