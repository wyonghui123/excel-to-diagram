# 批次-序列号-容器三元一致性加固 — Spec

| 项 | 内容 |
|---|---|
| 文档版本 | v1.0 |
| 状态 | 待用户确认（确认后进入 Phase A1） |
| 主题 | Batch / Serial Number / Handling Unit 三者的绑定校验、作业链路一致性与追溯闭环 |
| 关联代码 | `meta/services/handling_unit_service.py`、`meta/services/serial_number_service.py`、`meta/services/receipt/serial_mixin.py`、`meta/services/inventory_reservation_service.py`、`meta/services/stock_availability_service.py`、`meta/services/batch_selection_service.py` |
| 关联 Schema | `meta/schemas/batches.yaml`、`serial_number.yaml`、`handling_unit.yaml`、`handling_unit_item.yaml`、`inventory_balance.yaml`、`shipment_line.yaml`、`receipt_line.yaml` |
| 前置 | HU 单一事实源加固（v421/v423，`ENABLE_HU_SSOT_HARDENING=True`）已上线 |
| 本版范围 | Phase A（P0+P1 正确性）为必做；Phase B（预占/巡检/追溯 API）待确认后启动 |

---

## 1. 背景

### 1.1 三者现状

| 对象 | 定位 | 关键字段 | 与另外两者的关系 |
|---|---|---|---|
| Batch | 同质分组 | `status` / `quality_status` / `expiry_date` / `parent_batch_id` | SN 的 `batch_id` 指过来；HU 内容行 `batch_id` 指过来（N:N，允许一箱多批） |
| Serial | 单件 | `batch_id` / `usage_status` / `quality_status` / `current_location_id` | 挂在批次下；通过 `handling_unit_items.serial_id` 表达"当前在哪个箱"（无 `hu_id` 主档字段） |
| HU | 物流容器 | `status` / `location_id` / `parent_hu_id` / `root_hu_id` | 内容行承载物料、批次、序列；父子构成单父树 |

数量账 `inventory_balances` 的键为 (org, location, item, batch, stock_status)，**不含 serial / hu**，因此系统存在三套位置视图：余额、序列、容器。

### 1.2 已确认的断点（代码证据）

| # | 断点 | 证据 | 等级 |
|---|---|---|---|
| B1 | 发运只校验容器状态与序列 usage_status，不校验箱内实物与交货行 item/batch/qty | `ship_hu` 的 `line_ids` 仅用于写事件/link，见 [handling_unit_service.py#L1030-L1107](file:///d:/filework/excel-to-diagram/meta/services/handling_unit_service.py#L1030-L1107) | P0 |
| B2 | 装箱直接 `line.batch_id or serial.batch_id`，不校验批次归属，也不校验两者冲突 | [L586-L600](file:///d:/filework/excel-to-diagram/meta/services/handling_unit_service.py#L586-L600) | P0 |
| B3 | 批次未建档时静默返回 None，批次链断且无异常 | [_resolve_batch](file:///d:/filework/excel-to-diagram/meta/services/handling_unit_service.py#L1664-L1670) | P0 |
| B4 | 收货装箱内容不足时整行静默跳过，单据仍然过账 | [pack_receipt L1552-L1559](file:///d:/filework/excel-to-diagram/meta/services/handling_unit_service.py#L1552-L1559) | P0 |
| B5 | 装箱/封箱/发运全程不读批次 `quality_status` / `expiry_date` | `handling_unit_service.py` 全文无相关判断 | P1 |
| B6 | 发运预检只覆盖序列 `usage_status`，`quality_status=blocked` 仍可发运 | [L1051-L1062](file:///d:/filework/excel-to-diagram/meta/services/handling_unit_service.py#L1051-L1062) | P1 |
| B7 | 拆箱只写 HU 事件，序列侧无对应事件 | [unpack L607-L633](file:///d:/filework/excel-to-diagram/meta/services/handling_unit_service.py#L607-L633) | P1 |
| B8 | 容器已装箱但未发运的货仍计入可用余额，分配可能重复 | `stock_availability_service` / `inventory_reservation_service` 与 HU 无交互 | P1 |
| B9 | HU 移库不同步余额（非库存事务），箱位与账位可长期分叉 | [move L840-L879](file:///d:/filework/excel-to-diagram/meta/services/handling_unit_service.py#L840-L879) | P1 |
| B10 | 无"批次 → 序列 → 容器 → 单据"的统一双向追溯入口 | 需多表手工 join | P2 |

### 1.3 对标结论

头部产品（SAP EWM packaging specification、Oracle WMS LPN pack/split/consolidate、Manhattan lot/serial tracking、GS1 SSCC+AI10/21/17）的共性：

1. 装箱受"规格 + 单据行"双重约束，不是任意写入。
2. 容器与库存口径要么同源（库存位于 LPN 中），要么在装箱时明确占用/冻结。
3. 批次质量状态与效期是装箱、封箱、发运的硬门槛。
4. 追溯是双向一键查询，而非拼表。

本项目 HU 为"库存之上的物流层"是既定设计，本 Spec 不改变该定位；补齐的是**三者互校**与**追溯入口**。

---

## 2. 目标与非目标

### 2.1 目标

| 编号 | 目标 | 可度量结果 |
|---|---|---|
| G1 | 装箱时批次/序列绑定自洽 | 非法批次组合 100% 被拒或入队，无静默降级 |
| G2 | 发运箱内容与单据行对齐 | 错箱/错批/数量不符不可发运（或按参数显式放行并留痕） |
| G3 | 质量与效期成为硬门槛 | blocked 批次、过期批次、blocked 序列不可封箱与发运 |
| G4 | 拆箱可追溯 | 每次拆箱在 `hu_transactions.serial_id` 可查，不新增序列侧事件 |
| G5 | 装箱占用可见 | 不重复分配已装箱货（Phase B） |
| G6 | 双向追溯 | 输入批次号可一次拿到序列/容器/单据（Phase B） |

### 2.2 非目标

- 不把 `hu_id` 加入 `inventory_balances`，不改变余额记账口径。
- 不引入 packaging specification（装箱规格）主数据，不做混装能力清单校验（保留 H9「允许混批」，仅提供策略开关）。
- 不做无限层级嵌套，不生成/解析完整 GS1 标签（SSCC 生成与 AI 解析列为后续独立需求）。
- 不做按 LPN 盘点、不做容器载重/容积校验。
- 不对历史数据做自动修复；不一致只入异常队列。

---

## 3. 不变量（Invariants）

| 编号 | 不变量 | 实现层 |
|---|---|---|
| INV-1 | 内容行 `batch_id` 必须属于同一 org、同一 item | 服务层（FR-001） |
| INV-2 | 序列批次归属唯一 owner 是 `serial_numbers.batch_id`；内容行 `batch_id` 是派生投影，必须等于所属序列批次。序列批次为空属上游缺失，Phase A 只入队不回写 | 服务层（FR-001） |
| INV-3 | 同一 HU 内 (item, batch, serial) 组合唯一 | 既有部分唯一索引（v423） |
| INV-4 | 一个序列同一时刻只在一个 HU 内 | 既有部分唯一索引（v423） |
| INV-5 | 发运的整箱内容必须被单据行覆盖（数量差超出容差需显式放行） | 服务层（FR-003） |
| INV-6 | blocked 批次 / 过期批次 / blocked 序列不得进入 sealed 或 shipped | 服务层（FR-004） |
| INV-7 | 装箱量不得超过该单据行的有效预留量 | 服务层（FR-005，Phase B） |
| INV-8 | 容器移库不改变余额；余额变更只由库存事务驱动 | 文档 + 只读巡检（FR-006，Phase B） |

---

## 4. 需求

### FR-001 装箱批次绑定校验（P0）

**触发点**：`pack` / `pack_receipt` / `_clone_tree`（跨组织复制）/ `pack_work_order`（如存在）。

**规则**：

1. `batch_id` 非空时，读取 `batches`，校验 `org_id == hu.org_id`、`item_id == 内容行 item_id`，违反分别报 `HU_BATCH_ORG_MISMATCH` / `HU_BATCH_ITEM_MISMATCH`。
2. `serial_id` 非空时读取序列：
   - 序列 `batch_id` 非空且内容行 `batch_id` 非空且两者不等 → `HU_SERIAL_BATCH_MISMATCH`；
   - 序列 `batch_id` 非空、内容行 `batch_id` 为空 → 回填序列批次（保持现行为）；
   - 序列批次为空、内容行批次非空 → 入队 `SERIAL_BATCH_UNRESOLVED`，内容行按行批次写入，**不回写序列主档**（序列批次唯一 owner 是 `serial_numbers.batch_id`）。
3. 仅给 `lot_no` 的场景（收货）：`_resolve_batch` 查不到时按参数 `hu.pack.batch_missing_mode` 处理：
   - `block`（默认）：抛 `HU_BATCH_NOT_FOUND`，本行不装箱；
   - `warn`：批次留空，写 `hu_exceptions(BATCH_UNRESOLVED)`。
   - 不提供 `auto_create`：自动建档只能经 `batch_service`，HU 服务内禁止 INSERT `batches`。
4. 一箱内出现多个批次时，按 `(item_id, batch_id)` 元组判定，按 `hu.pack.mixed_batch_mode` 处理：`allow`（默认）/ `warn` / `block`（`HU_MIXED_BATCH_FORBIDDEN`）。

**验收**：

- Given 批次属于 org=1 的 item=A，When 向 org=2 的容器装箱，Then 抛 `HU_BATCH_ORG_MISMATCH` 且无内容行写入。
- Given 序列已绑定批次 X，When 内容行传批次 Y，Then 抛 `HU_SERIAL_BATCH_MISMATCH`。
- Given 收货行 lot_no 未建档，When mode=block，Then 抛 `HU_BATCH_NOT_FOUND`、整行不装箱且无事件；When mode=warn，Then 异常队列有 `BATCH_UNRESOLVED`、回执 `skipped_lines` 含该行。

### FR-002 装箱数量与单据行匹配（P0）

**触发点**：`pack_receipt`（收货）、`pack`（带单据上下文的拣选装箱）。

**规则**：

1. `pack` 增加可选参数 `line_context = {doc_type, doc_id, line_id, expected_qty, uom}`。
2. 两个数量口径分离，不得互相替代：
   - **分配量** = `document_hu_links.qty`（唯一 owner），按 `(doc_type, doc_id, line_id, direction)` 汇总；`qty IS NULL` 视为整行全量。超分配校验统一复用 `pack_line`（`HU_LINK_QTY_EXCEEDED`），不再另写求和。
   - **实装量** = `handling_unit_items.qty`（`content_type='material'`，序列行按 1 计）。
3. 实装量 + 本次装箱量 ≤ `expected_qty`；超出按 `hu.pack.over_pack_mode`（默认 `block`，`HU_PACK_QTY_EXCEEDED`）。
4. 实装量与分配量不等时，不再静默跳过：
   - `hu.pack.under_pack_mode = warn`（默认）→ 继续装箱，写 `hu_exceptions(CONTENT_INCOMPLETE)` + 差异快照；
   - `block` → 抛 `HU_PACK_CONTENT_INCOMPLETE`，由调用方决定整单失败。
5. `pack_receipt` 写 link 时 `qty` 必须等于实装量；沿用净收量时须在同一事务内校验两者相等，否则按第 4 条处理。
6. `pack_receipt` 的返回值补齐 `skipped_lines: [{line_id, reason}]`，供上层日志与 UI 提示。

**验收**：

- Given 行数量 10、实装 8，When 再装 3，Then 抛 `HU_PACK_QTY_EXCEEDED` 且事务回滚。
- Given 净收 10、实装序列 9，When mode=warn，Then 装箱成功但异常队列入队 `CONTENT_INCOMPLETE`，回执含 skipped_lines。
- Given 无序列物料命中 sealed 容器复用分支（`pack_receipt`），Then 同样执行 item/batch 校验，不得跳过。

### FR-003 发运内容与交货行匹配（P0）

**触发点**：`ship_hu`（整箱发运）、`ship_shipment`、`ship_transfer`。

**规则**：

1. `ship_hu` 接收行上下文（`item_id`, `batch_id` 或 `lot_no`, `qty`, `uom`）；`ship_shipment`/`ship_transfer` 从单据行自动构造并传入。
2. 汇总待发运容器子树内全部 `material` 行（递归取叶子，父子箱不重复计数）按 (item_id, batch_id) 分组数量，与行上下文比对：
   - item 不匹配或出现行外物料 → `HU_SHIP_CONTENT_MISMATCH`；
   - batch 不匹配 → `HU_SHIP_BATCH_MISMATCH`；
   - 行无批次基准（无 `batch_id` 且 `lot_no` 解析不到）→ 只比 item + 总量，跳过批次比对并 warn 一次；
   - 数量差 ≤ `resolve_qty_tolerance(line_qty)`（= max(`hu.ship.qty_tolerance`, 行量 × `qty_tolerance_pct%`)）→ 通过；超出按 `hu.ship.content_match_mode`（默认 `block`，`HU_SHIP_QTY_MISMATCH`）。
3. 同一容器出现在多行时，按行分别校验，校验通过后才写主事件与附加 `line_id` 事件（保持 P1-1 行为）。
4. `warn` 模式下不阻断，写 `hu_exceptions(SHIP_CONTENT_MISMATCH)` 并记录差异快照（行 vs 箱）。

**验收**：

- Given 交货行 item=A/batch=X/qty=10，When 箱内为 A/batch=Y/qty=10，Then 抛 `HU_SHIP_BATCH_MISMATCH`，容器仍 sealed。
- Given 箱内 qty=10、行 qty=12、容差 0，When mode=block，Then 拒绝；mode=warn 则发运成功且异常队列有记录。
- Given 箱内混有两个批次且均被行覆盖（拆行），Then 两行分别校验通过。

### FR-004 质量与效期门槛（P1）

**规则**（时机与默认动作）：

| 检查 | pack | seal | ship | 参数 |
|---|---|---|---|---|
| 批次 `quality_status=blocked` | warn | block | block | `hu.batch.quality_mode`（默认 `block`） |
| 批次 `expiry_date < 当前日期` | warn | warn | block | `hu.batch.expiry_mode`（默认 `warn`） |
| 批次 `status` 为终态（如 closed） | allow | warn | warn | `hu.batch.status_mode`（默认 `warn`） |
| 序列 `quality_status != unrestricted` | warn | block | block | `hu.serial.quality_mode`（默认 `block`） |

- `block` 对应错误码：`HU_BATCH_QUALITY_BLOCKED` / `HU_BATCH_EXPIRED` / `HU_SERIAL_QUALITY_BLOCKED`。
- `warn` 统一写 `hu_exceptions`（error_code 使用上表映射），同一容器同码幂等。
- 失效判断使用组织时区当日 00:00；`expiry_date` 为空视为不限效期。

**验收**：

- Given 批次 blocked，When 封箱，Then 抛 `HU_BATCH_QUALITY_BLOCKED`，状态仍 open。
- Given 批次已过期、mode=warn，When 封箱，Then 成功且异常队列有 `BATCH_EXPIRED`；发运时同条件仍被拒。
- Given 序列 blocked，When 整箱发运，Then 在预检阶段失败，无任何事件与状态变更。

### FR-005 装箱预占一致性（P1，Phase B）

**规则**：

1. 不新增预留来源：仅在单据行**已存在** active `inventory_reservations` 时校验；无预留时按 `hu.pack.reservation_mode`（默认 `warn`）。
2. 校验维度：(org, item, batch, location) 的 `qty_reserved` ≥ 本次装箱量，不足按 mode 处理（`HU_RESERVATION_INSUFFICIENT`）。
3. `hu.pack.reservation_consume = true`（默认 false）时，装箱成功后调用 `InventoryReservationService.fulfill_by_demand` 按行核销；为 false 时只校验不核销。
4. `stock_availability_service.available_on_hand` 增加只读口径说明：已装箱未发运量是否计入可用，由 `hu.pack.reservation_consume` 决定；不得静默改变现有 ATP 结果。

**验收**：

- Given 行预留 10、已装 8，When 再装 3 且 consume=true，Then 拒绝并提示预留不足。
- Given 无预留、mode=warn，Then 装箱成功且异常队列有 `RESERVATION_MISSING`。
- Given consume=false，When 装箱，Then 预留量不变。

### FR-006 移库语义与一致性巡检（P1，Phase B）

**规则**：

1. 明确并文档化：`move` 是物理位移，不产生库存事务，不改余额。
2. 新增只读 `check_hu_balance_consistency(org_id, location_id=None)`：仅取顶层 sealed 容器（`parent_hu_id IS NULL AND status='sealed'`），递归汇总其子树叶子 material，按 (item, batch, 顶层 HU 的 location) 与 `inventory_balances.qty_on_hand` 比对；`shipped` / `in_transit` / `void` 及在途库位不参与在库比对，返回差异列表（不修复）。
3. 接入 `service_manager doctor` 作为一项检查；差异项写 `hu_exceptions(BALANCE_HU_DRIFT)`（幂等、可重复运行）。
4. 不改变 `move` 的行为，不新增 `allow_balance_drift` 之类的开关。

**验收**：

- Given 箱内 10 件 A/batch X 在 L1，余额也在 L1=10，Then 差异为空。
- Given 直接改余额到 L2，Then 巡检返回差异且 doctor 可见；重复运行不产生重复异常。

### FR-007 拆箱归属留痕（P1）

**规则**：

1. 不新增序列侧事件、不扩展 `serial_transactions.txn_type` 枚举（现有枚举无 `unpack`，该表也没有 `hu_id` 列）。
2. 拆箱归属的唯一账本是 `hu_transactions`：现有 `unpack` 事件已携带 `serial_id` 与 `doc_type/doc_id/line_id`，一个事实只写一次。
3. 不改序列 `usage_status`（仍在库），不改 `current_location_id`（仍在该容器所在库位）。
4. `unseal` 不涉及内容变化，不写任何事件。
5. 需要"序列视角的装箱/拆箱历史"时，由 FR-008 以只读 UNION 视图提供，不做双写。

**验收**：

- Given 箱内有 2 个序列，When 拆箱，Then `hu_transactions` 有 2 条 `unpack` 且 `serial_id` 非空。
- Given 同一拆箱重放，Then `serial_transactions` 行数不变（无新增序列事件）。
- Given 反向查询某序列的容器历史，Then 可用 `hu_transactions.serial_id` 还原，无需新增表列。

### FR-008 三元追溯查询（P2，Phase B）

**规则**：

1. 在 `batch_service` 增加只读方法（或新建 `batch_trace_service`）：
   - `trace_batch(batch_id, direction='forward'|'backward')`
   - forward：批次 → 序列列表 → 当前/历史容器 → 关联单据（`document_serial_links` + `document_hu_links` + `hu_transactions`）
   - backward：单据/容器 → 序列 → 批次
2. 返回结构统一：`{batch, serials[], hus[], documents[], events[]}`，分页参数 `limit/offset`。
3. 只读，不写事件，不做权限之外的过滤。

**验收**：

- Given 批次 X 有 3 个序列、2 个容器、1 张发运单，Then forward 一次返回全部且反向结果一致。
- Given 序列已发运，Then 历史容器仍可从事件账还原。

### FR-009 异常队列与可观测（P0，贯穿）

**规则**：

1. 复用 `hu_exceptions`，队列侧 `error_code`：`BATCH_UNRESOLVED`、`SERIAL_BATCH_UNRESOLVED`、`CONTENT_INCOMPLETE`、`MIXED_BATCH`、`SHIP_CONTENT_MISMATCH`、`BATCH_QUALITY_BLOCKED`、`BATCH_EXPIRED`、`BATCH_TERMINAL`、`SERIAL_QUALITY_BLOCKED`、`RESERVATION_MISSING`、`RESERVATION_INSUFFICIENT`、`BALANCE_HU_DRIFT`；抛错码（`HU_*`）与队列码的映射以 §13.3.2 `ALIGNMENT_CODES` 为唯一注册表。
2. 所有 `warn` 路径统一走 `_enqueue_once`（现有幂等语义），payload 记录比对快照。
3. 新增只读计数接口 `count_exceptions(error_code=None, status='pending')`，供 doctor/运维查询。
4. 抛错路径不写异常队列（队列只记录"已放行但有问题"），但必须把 code + 上下文写入日志，供 UI 直接展示。

**验收**：

- Given 同一容器同一原因重复 warn，Then 异常队列只有 1 条 pending。
- Given 抛 `HU_SHIP_BATCH_MISMATCH`，Then 队列无新增，调用方收到明确错误码。

---

### FR-010 延后录序列（`at_ship` + `serial_pending`，P2）

> 落地 TBD-1：`at_pack` 为默认，`at_ship` 为可选模式，仅总开关开启时生效。

**规则**：

1. 参数 `hu.serial.capture_mode`：`at_pack`（默认）/ `at_ship`。
2. `at_ship` 下，序列管控物料（`items.serial_tracked=1`）允许在 `pack` 仅给 `item_id + qty (+batch_id)`：material 行 `serial_id` 置空、`serial_pending=1`，`qty` 记待补序列数；也仍允许逐件给 `serial_id`（`serial_pending=0`）。
3. 补齐入口 `assign_serials(hu_id, lines)`：为待补行绑定具体序列（校验：同组织、同物料、`in_stores`、未被其他容器占用、库位与容器一致）；按条拆成每条序列一行 `qty=1, serial_pending=0`，并扣减原待补行 qty；补不满保留剩余待补。
4. `ship_hu` 前置：子树内存在 `serial_pending=1` 的行 → 抛 `HU_SERIAL_PENDING`（block，无 warn），不写事件、不改状态。
5. `seal` 不阻断；`seal_check` 返回 `serial_pending` 计数供 UI 提示。
6. 非序列管控物料、`at_pack` 模式、总开关关闭时，行为与 Phase A 完全一致。

**数据**：不新增列；`serial_pending` 为派生态（序列管控物料的 material 行且 `serial_id` 为空、`qty>0`），读时计算，避免 schema 生成链改动。

**验收**：

- Given `at_ship` + 序列管控物料，When `pack` 只给 `item+qty=3`，Then 生成 1 行 `qty=3`、`serial_pending=1`、`serial_id` 为空。
- Given 存在待补行，When `ship_hu`，Then 抛 `HU_SERIAL_PENDING`，状态保持 `sealed`、事件数不变。
- Given `assign_serials` 补 3 个序列，Then 3 行 `qty=1`、`serial_pending=0`，`ship_hu` 放行且发运序列数为 3。
- Given `at_pack`（默认）或总开关关闭，Then 行为与 Phase A 一致（回归用例保持绿）。

---

### FR-011 跨组织调拨序列重建与互链（P2）

> 落地 TBD-3：不复制 `serial_id`，按同 `serial_no` 在目标组织重建，并写源/目标互链。

**规则**：

1. 跨组织调拨（`ship_transfer` 且 `from_org_id <> to_org_id`）在目标组织收货完成时，若源容器子树含序列：
   - 目标组织按 `(item_id, 同 batch_no)` 解析/建档批次；
   - 按 `serial_no` 在目标组织 `create_or_get` 序列，`usage_status='in_stores'`、`current_location_id=目标库位`；
   - 目标序列写 `parent_serial_id = 源序列 id`、`relation_type='transfer'`（新增枚举值），形成源→目标指向。
2. 源序列保持 `shipped` / `in_transit`，不复制主键、不改源组织。
3. 目标容器 `handling_unit_items.serial_id` 指向重建后的目标序列（逐件映射）。
4. `create_or_get` 幂等：目标组织已存在同 `serial_no` 时复用，不重复建档、不重复互链。
5. 同组织调拨不重建、不写互链（沿用原序列）。

**数据**：`serial_numbers.relation_type` 枚举新增 `transfer`（列已存在，不改表结构）。

**验收**：

- Given ORG1→ORG2 调拨 1 个 HU 含 2 个序列，When 目标收货完成，Then ORG2 存在 2 个同 `serial_no` 新序列，`parent_serial_id` 指向 ORG1 序列，`relation_type='transfer'`。
- Given 目标已存在同 `serial_no`（重复收货），Then 复用目标序列，不新增行、不重复互链。
- Given 同组织调拨，Then 不新建序列、不写互链。

---

### FR-012 MRSL 接入批次选择（P2）

> 落地 TBD-5 第②层：MRSL 在分配/批次选择阶段生效，默认 warn、可按物料切 block。

**规则**：

1. 批次选择候选过滤增加最小剩余保质期（MRSL）判断：阈值取参数 `hu.batch.min_remaining_shelf_life_days`（0 = 关闭），可由物料级 `batch_selection_policy.rule_json.shelf_life_days` 覆盖。
2. 剩余保质期 = `batches.expiry_date - 今日`（天）；`expiry_date` 为空视为不参与，保持原行为。
3. `warn`（默认）：不排除批次，写日志并入队 `BATCH_MRSL_SHORT`（`hu_id` 为空）；可按物料切 `block`：从候选中剔除不足批次。
4. 仅总开关开启时生效；不影响无 `expiry_date` 批次与现有选批结果。

**验收**：

- Given 阈值 30 天、批次剩余 10 天且 `warn`，Then 批次仍入选且入队 1 条 `BATCH_MRSL_SHORT`。
- Given `block`，Then 该批次从候选剔除。
- Given 阈值 0 或批次无 `expiry_date`，Then 不过滤、不入队。

---

## 5. 数据与迁移

| 项 | 内容 |
|---|---|
| 新增表 | 无 |
| 新增列 | 无（Phase A / Phase B 均不新增列；FR-010 的 `serial_pending` 为派生态，不落库） |
| 索引 | 确认 `handling_unit_items(batch_id)`、`serial_numbers(batch_id)` 存在；缺失则由新迁移补普通索引 |
| 迁移 | Phase A `v42x__batch_serial_hu_alignment.py`：只补索引 + 建异常码常量，不回填业务数据；FR-010 无列变更；FR-011 仅新增 `relation_type` 枚举值 `transfer`，不改表结构 |
| 历史数据 | 上线前运行一次 `check_hu_balance_consistency` 与 `_resolve_batch` 体检（dry-run），差异入队，不阻断 |

---

## 6. 参数与开关

| 参数 | 默认 | 说明 |
|---|---|---|
| `ENABLE_BATCH_SERIAL_HU_ALIGNMENT` | `False` → 验收后 `True` | 总开关；关闭时全部保持现行为 |
| `hu.pack.batch_missing_mode` | `block` | 批次未建档：block / warn（无 auto_create） |
| `hu.pack.mixed_batch_mode` | `allow` | 混批：allow / warn / block |
| `hu.pack.over_pack_mode` | `block` | 超装：block / warn |
| `hu.pack.under_pack_mode` | `warn` | 收货内容不足：warn / block |
| `hu.pack.reservation_mode` | `warn` | 无预留时：off / warn / block |
| `hu.pack.reservation_consume` | `false` | 装箱是否核销预留 |
| `hu.ship.content_match_mode` | `block` | 发运内容匹配：block / warn |
| `hu.ship.qty_tolerance` | `0` | 发运数量容差的绝对下限（基本单位） |
| `hu.ship.qty_tolerance_pct` | `0` | 发运数量容差百分比（SAP 式超发/欠发容差），与绝对值取大 |
| `hu.batch.min_remaining_shelf_life_days` | `0` | 最小剩余保质期（天），0=关闭；建议在分配阶段生效 |
| `hu.serial.capture_mode` | `at_pack` | 序列录入时机：at_pack / at_ship（Phase B） |
| `hu.batch.quality_mode` | `block` | 批次质量门槛（seal/ship） |
| `hu.batch.expiry_mode` | `warn` | 批次效期门槛；ship 阶段仍按 block |
| `hu.batch.status_mode` | `warn` | 批次终态 |
| `hu.serial.quality_mode` | `block` | 序列质量门槛（seal/ship） |
| `hu.gate.replay_bypass` | `true` | 红冲后重过账的系统重放：门槛降为 warn 且不入队（由调用方显式传 `replay=True`） |

参数读取走既有 `parameter_reader`；未配置时使用上表默认值。总开关关闭时，除错误码常量外不改变任何行为。

---

## 7. 兼容性与灰度

1. 关闭总开关 → 现行为不变（回归基线：HU 核心 56 例 + HU/单据 362 例）。
2. 开启后先 `warn` 跑一周异常队列，确认误报率，再逐项切 `block`；切换顺序：FR-001 → FR-003 → FR-004 → FR-002。
3. 对外 HTTP 契约不变；仅内部服务签名新增可选参数，旧调用不受影响。
4. 跨组织调拨的内容复制仍按 `batch_no` 解析目标组织批次；解析不到按 FR-001 的 `batch_missing_mode` 处理。序列不复制主键，但按"同 `serial_no` 在目标组织重建 + 源/目标序列互链"处理；互链复用 `serial_numbers.parent_serial_id` + `relation_type`，不新增列（见 §10 TBD-3）。

---

## 8. 测试计划

| 文件 | 内容 |
|---|---|
| `meta/tests/service/test_hu_batch_alignment.py`（新增） | FR-001 / FR-002：批次归属、序列批次冲突、未建档三种模式、超装/缺装 |
| `meta/tests/service/test_hu_receipt_alignment.py`（新增） | FR-002 收货侧：link.qty 双口径、`skipped_lines`、sealed 复用、重复过账幂等、`pack_line` 分配量 |
| `meta/tests/service/test_hu_ship_content.py`（新增） | FR-003：item/batch/qty 匹配、容差、多行同箱、warn 模式留痕 |
| `meta/tests/service/test_hu_quality_gate.py`（新增） | FR-004：blocked/过期/序列质量在 pack/seal/ship 三阶段的行为 |
| `meta/tests/service/test_hu_unpack_trace.py`（新增） | FR-007：拆箱只写 `hu_transactions.serial_id`，不双写序列事件 |
| `meta/tests/service/test_hu_service.py`（回归） | 现有主流程回归，确保默认参数下不误伤 |
| `meta/tests/service/test_serial_ship_gate.py`（回归） | 序列发运门槛不受容器侧 gate 影响 |

执行：`python d:\filework\test.py --file meta/tests/service/test_hu_batch_alignment.py`，其余同法；全部完成后跑 `python d:\filework\test.py --all` 再 `--failed` 复核。

用例矩阵要求：每个 mode（off/warn/block）至少 1 例；每个错误码至少 1 例正向触发、1 例边界不触发。

---

## 9. 分阶段实施

| 阶段 | 内容 | 退出条件 |
|---|---|---|
| A1 | FR-001 + FR-009（批次校验、异常队列、参数骨架） | 新增用例全绿，默认参数下现有套件无回归 |
| A2 | FR-002 + FR-003（装箱数量、发运内容匹配） | 收货/发运链路用例全绿，warn 模式可观测 |
| A3 | FR-004 + FR-007（质量效期门槛、拆箱归属留痕） | 三阶段门槛用例全绿，拆箱可回溯且序列事件行数不变 |
| A4 | 灰度切 block + 全量回归 | 异常队列误报清零，`--all` + `--failed` 通过 |
| B | FR-005 / FR-006 / FR-008（预占、巡检、追溯 API） | 已实现并提交（FR-006 doctor 接线待 `service_manager.py` 落地） |
| B2 | FR-010 / FR-011 / FR-012（at_ship、跨组织重建、MRSL） | 验收细节见 §4；逐项实现 + 用例全绿 |

---

## 10. TBD（需业务确认）

| # | 问题 | 头部做法 | 建议结论 |
|---|---|---|---|
| TBD-1 | 装箱是否允许"先装数量、发运时再录序列" | Oracle WMS 明确"序列不预装"：LPN 只装数量（可带批次/版本），序列在装箱完成时录入；Manhattan Pack Station 则在装箱环节逐件确认 | 保留 `at_pack` 为默认；`at_ship` 作为可选模式（Phase B）。`at_ship` 下允许 `serial_id` 为空的数量行，行标 `serial_pending`，发运前必须补齐，否则 `HU_SERIAL_PENDING` 阻断 |
| TBD-2 | 装箱是否核销发运行预留 | Oracle：拣货确认把预留转为暂存区"已分配预留"，发运确认才真正扣减；D365：WMS 物料在工作创建时预留；通用 WMS 预留持续到拣货完成 | **不在装箱核销**。`reservation_consume` 默认 false；装箱只校验"预留量 ≥ 装箱量"，核销统一放在发运/过账。若后续要支持暂存态，新增预留状态 `staged`，不改发运语义 |
| TBD-3 | 跨组织调拨是否要求在目标组织重建序列 | Oracle 序列唯一性可配为"组织内唯一/跨组织唯一"；组织内唯一时同一 `serial_no` 可在不同组织并存，跨组织调拨按目标组织序列控制重建 | 保持不复制 `serial_id`，但**按同 `serial_no` 在目标组织重建序列**（沿用同批次号），并写源/目标序列互链：复用 `serial_numbers.parent_serial_id` + `relation_type`（已有字段），不新增列、不改 `document_serial_links`。这样既符合组织内唯一，又不丢物理单件身份 |
| TBD-4 | 发运数量容差是否按 UOM 换算 | SAP 库存与容差均以基本计量单位为准，超发/欠发容差按物料主数据百分比配置 | 统一换算到基本单位后比较；容差 = max(绝对值 `qty_tolerance`, 行数量 × `qty_tolerance_pct%`)。UOM 换算失败直接 `HU_UOM_CONVERSION_MISSING`，不做近似 |
| TBD-5 | 过期批次 warn/block 分界与临期预警 | SAP EWM 在物料主数据维护"最小剩余保质期（MRSL）"，出库拣选只建议剩余保质期达标的批次；批次过期由批次状态直接阻断 | 两层：①硬过期（`expiry_date < 今日`）封箱 warn、发运 block；②MRSL（天/百分比）在**分配/批次选择**阶段生效，默认 warn、可按物料切 block。建议把 MRSL 接入 `batch_selection_policy_service`，而不是只在发运口拦截 |

上述结论落地为 Phase B 的三项新增：FR-010（延后录序列 `at_ship` + `serial_pending`）、FR-011（跨组织按同 `serial_no` 重建并互链）、FR-012（MRSL 接入批次选择）。Phase A 的 FR-001~004/007/009 不受影响。验收细节已补写至 §4（FR-010 / FR-011 / FR-012）。

---

## 11. 影响文件清单

| 文件 | 改动 |
|---|---|
| `meta/services/handling_unit_service.py` | `pack` / `pack_receipt` / `ship_hu` / `unpack` 增加校验；新增 `_validate_batch_binding`、`_validate_line_match`、`_check_quality_gate` |
| `meta/services/serial_number_service.py` | 不扩展拆箱事件类型；`change_status` 供 HU 调用时的错误码映射；Phase B 增 `change_batch`（复用 `batch_from_id/batch_to_id`） |
| `meta/services/inventory_reservation_service.py` | Phase B：供装箱校验/核销的只读与核销入口 |
| `meta/services/stock_availability_service.py` | Phase B：可用量口径注释与参数联动 |
| `meta/core/feature_flags.py` | 新增总开关 |
| `meta/core/parameter_reader.py` 调用方 | 新增参数键与默认值 |
| `meta/migrations/v42x__batch_serial_hu_alignment.py` | 补索引（如缺） |
| `meta/services/doctor` 相关 | Phase B：余额-容器一致性检查项 |
| `meta/tests/service/` | 5 个新文件 + 2 个回归文件 |

---

## 12. 现状证据索引

- 装箱批次合并：[handling_unit_service.py#L586-L600](file:///d:/filework/excel-to-diagram/meta/services/handling_unit_service.py#L586-L600)
- 批次解析：[handling_unit_service.py#L1664-L1670](file:///d:/filework/excel-to-diagram/meta/services/handling_unit_service.py#L1664-L1670)
- 收货装箱跳过：[handling_unit_service.py#L1552-L1559](file:///d:/filework/excel-to-diagram/meta/services/handling_unit_service.py#L1552-L1559)
- 发运预检：[handling_unit_service.py#L1017-L1062](file:///d:/filework/excel-to-diagram/meta/services/handling_unit_service.py#L1017-L1062)
- 整箱发运事件/链接：[handling_unit_service.py#L1073-L1107](file:///d:/filework/excel-to-diagram/meta/services/handling_unit_service.py#L1073-L1107)
- 移库与序列同步：[handling_unit_service.py#L840-L879](file:///d:/filework/excel-to-diagram/meta/services/handling_unit_service.py#L840-L879)
- 拆箱：[handling_unit_service.py#L607-L633](file:///d:/filework/excel-to-diagram/meta/services/handling_unit_service.py#L607-L633)
- 余额键与预留投影：`meta/schemas/inventory_balance.yaml`（唯一键含 batch_id、stock_status；`qty_reserved` 为预留投影）
- 单据行批次/序列/容器字段：`meta/schemas/receipt_line.yaml`、`shipment_line.yaml`

---

## 13. 实现方案与任务分解

> 本章是施工口径。**与 §4 正文冲突时以本章为准**（正文待随 T0 同步）。
> 依据：§3 不变量 + SSOT 审视结论（事实归属、写入口、数量口径、错误码命名空间）。

### 13.1 实现原则

| # | 原则 | 落地约束 |
|---|---|---|
| P1 | 先校验后写 | 所有 gate 在写 `handling_unit_items` / `hu_transactions` / `document_hu_links` 之前完成；失败零副作用 |
| P2 | 唯一写入口 | 分配量只经 `pack_line`→`link_hu`；实装量只经 `pack`/`unpack`；序列批次只经 `SerialNumberService`；批次建档只经 `batch_service` |
| P3 | 数量口径分离 | `document_hu_links.qty` = 分配量（可空 = 整行全量）；`handling_unit_items.qty` = 实装量。两者不等只入队，是否 block 由 `under_pack_mode` 决定 |
| P4 | 事件账边界 | 事件账只裁身份与生命周期；`hu_transactions` 无 qty，不承担数量重建 |
| P5 | 开关零侵入 | 新增逻辑全部包在 `_alignment_enabled()` 分支内；关闭时与现行为逐字节一致 |
| P6 | 幂等 | 事件走既有 `event_key`；warn 走 `HuExceptionService` 幂等入队；重复过账不新增行 |

### 13.2 任务清单

| 任务 | 内容 | 主要落点 | 依赖 | 验收 |
|---|---|---|---|---|
| T0 | SSOT 修正落盘：INV-2 改为“serial.batch_id 唯一 owner”、删 FR-001 的 `auto_create`、FR-002 改用实装量口径、FR-007 改为“不双写”、§5 保持无新增列 | 本 spec §3/§4/§5/§10 | — | 正文无“新增列/新增枚举”与“双写序列事件”表述 |
| T1 | 开关与参数骨架 | `meta/core/feature_flags.py`；`handling_unit_service.py` 新增 `_alignment_enabled()`、`_param(key, default)` | T0 | 开关关闭时全量套件绿；参数缺省取 §6 默认值 |
| T2 | 错误码注册表与映射 | `handling_unit_service.py` 顶部 `ALIGNMENT_CODES` + `_queue_code()` | T1 | 每个抛错码有唯一队列码映射；FR-009 表与代码一致 |
| T3 | 批次绑定校验 `_validate_batch_binding(hu, line, resolved_serial)` | 新增私有方法 | T1,T2 | 4 个抛错码各 1 例：org / item / serial-batch / not_found |
| T4 | 批次解析模式 `_resolve_batch` 改造 | 现有 `_resolve_batch`，删除 auto_create 分支 | T2,T3 | block 抛错、warn 入队、查不到不再静默 |
| T5 | `pack` 接入 T3/T4 + 混批检测 | 现有 `pack` 循环，按 `(item_id, batch_id)` 元组判混批 | T3,T4 | 非法组合无内容行写入；混批 allow/warn/block 三态 |
| T6 | `pack_receipt` 改造：`skipped_lines` + sealed 复用分支纳入校验 | 现有 `pack_receipt` | T5 | 序列数不符返回 skipped_lines；sealed 分支同样校验 item/batch |
| T7 | 分配量校验统一到 `pack_line` | 现有 `pack_line`；`pack` 通过 `line_context` 调用 | T6 | 超分配只由 `pack_line` 抛 `HU_LINK_QTY_EXCEEDED`，无第二套求和 |
| T8 | 发运内容匹配 `_validate_ship_content` | 新增私有方法 + `ship_hu` 预检段 | T2,T7 | item/batch/qty 三类失败；多行同箱分别校验；warn 留快照 |
| T9 | 质量效期门槛 `_check_quality_gate(hu_ids, stage, replay)` | 新增私有方法；`pack`/`seal`/`ship_hu` 三处调用 | T2 | 三阶段矩阵用例；block 失败后状态与事件均不变 |
| T10 | 异常队列与计数 | 复用 `HuExceptionService`；新增 `count_exceptions` | T2 | 同码重复 warn 只 1 条 pending；抛错不入队 |
| T11 | 测试补齐 | §8 的 5 新 + 2 回归 | 随各任务 | 每 mode 至少 1 例；每错误码正向 + 边界各 1 例 |
| T12 | 灰度与回退开关顺序 | 参数计划表；无需代码 | T5,T8,T9 | warn 跑通后按 FR-001→003→004→002 切 block |

### 13.3 关键实现细节

**13.3.1 开关与参数（T1）**

```python
def _alignment_enabled() -> bool:
    from meta.core.feature_flags import is_enabled
    return is_enabled('ENABLE_BATCH_SERIAL_HU_ALIGNMENT')

def _param(self, code: str, org_id=None):
    # 与 SerialNumberService._param 同构（serial_number_service.py#L405-L408）：
    # read_parameter(ds, code, typed_default(code), dims={'org_id': org_id})
    from meta.services.asset_rule_params import read_parameter, typed_default
    return read_parameter(self.ds, code, typed_default(code),
                          dims={'org_id': org_id})
```

参数默认值挂在 `typed_default` 的单一真源里，不在 HU 服务内再写一份默认表。

**13.3.2 错误码命名空间（T2）**

抛错与入队分开登记，映射在同一张表，避免两套码各写一份：

```python
ALIGNMENT_CODES = {
    # raise_code: (queue_code, stage, param)
    'HU_BATCH_ORG_MISMATCH':      (None,                     'pack', 'hu.pack.batch_missing_mode'),
    'HU_BATCH_ITEM_MISMATCH':     (None,                     'pack', 'hu.pack.batch_missing_mode'),
    'HU_SERIAL_BATCH_MISMATCH':   (None,                     'pack', None),
    'SERIAL_BATCH_UNRESOLVED':    ('SERIAL_BATCH_UNRESOLVED', 'pack', None),  # 仅入队，无抛错
    'HU_BATCH_NOT_FOUND':         ('BATCH_UNRESOLVED',        'pack', 'hu.pack.batch_missing_mode'),
    'HU_MIXED_BATCH_FORBIDDEN':   ('MIXED_BATCH',             'pack', 'hu.pack.mixed_batch_mode'),
    'HU_PACK_CONTENT_INCOMPLETE': ('CONTENT_INCOMPLETE',      'pack', 'hu.pack.under_pack_mode'),
    'HU_PACK_QTY_EXCEEDED':       (None,                      'pack', None),
    'HU_SHIP_CONTENT_MISMATCH':   ('SHIP_CONTENT_MISMATCH',   'ship', 'hu.ship.content_match_mode'),
    'HU_SHIP_BATCH_MISMATCH':     ('SHIP_CONTENT_MISMATCH',   'ship', 'hu.ship.content_match_mode'),
    'HU_SHIP_QTY_MISMATCH':       ('SHIP_CONTENT_MISMATCH',   'ship', 'hu.ship.content_match_mode'),
    'HU_BATCH_QUALITY_BLOCKED':   ('BATCH_QUALITY_BLOCKED',   'seal', 'hu.batch.quality_mode'),
    'HU_BATCH_EXPIRED':           ('BATCH_EXPIRED',           'ship', 'hu.batch.expiry_mode'),
    'HU_BATCH_TERMINAL':          ('BATCH_TERMINAL',          'seal', 'hu.batch.status_mode'),
    'HU_SERIAL_QUALITY_BLOCKED':  ('SERIAL_QUALITY_BLOCKED',  'seal', 'hu.serial.quality_mode'),
    'HU_UOM_CONVERSION_MISSING':  (None,                      'ship', None),
}
```

约定：`mode=block` → 抛 raise_code；`mode=warn` → 入队 queue_code。queue_code 为 `None` 的码只能抛错（无 warn 语义）。

**13.3.3 批次归属唯一化（T3，对应 INV-2 修正）**

```python
def _validate_batch_binding(self, hu, line, serial=None):
    batch_id = line.get('batch_id')
    if serial is not None and batch_id and serial.get('batch_id') \
            and int(serial['batch_id']) != int(batch_id):
        raise ... 'HU_SERIAL_BATCH_MISMATCH'
    if serial is not None and _blank(serial.get('batch_id')) and batch_id:
        # Phase A 不回写序列主档：批次 owner 仍是 serial_numbers.batch_id，
        # 序列侧为空属上游缺失，入队 + 以行批次写 items（不改序列）。
        self._enqueue_once('SERIAL_BATCH_UNRESOLVED', hu['id'],
                           {'serial_id': serial['id'], 'line_batch_id': batch_id})
    effective = (serial or {}).get('batch_id') or batch_id
    if effective:
        batch = self._require_row(_batch_table(), effective, '批次', 'HU_BATCH_NOT_FOUND')
        if int(batch['org_id']) != int(hu['org_id']): raise ... 'HU_BATCH_ORG_MISMATCH'
        if int(batch['item_id']) != int(line_item_id): raise ... 'HU_BATCH_ITEM_MISMATCH'
    return effective
```

回写序列批次留到 Phase B：新增 `SerialNumberService.change_batch()`，写一条 `serial_transactions`（`txn_type='status_change'`，带 `batch_from_id`/`batch_to_id`——现有 schema 已支持这两个字段）。Phase A 不得在 HU 服务内直接 UPDATE `serial_numbers`。

**13.3.4 `_resolve_batch` 新模式（T4）**

- `block`：抛 `HU_BATCH_NOT_FOUND`，本行不装箱（不写 items、不写 link）。
- `warn`：返回 `None`，`_enqueue_once('BATCH_UNRESOLVED', hu_id, payload)`。
- `auto_create`：**删除**。需要自动建档时由调用方在收货前调用 `batch_service.ensure_batch()`。

**13.3.5 分配量与实装量（T7，对应 FR-002 口径改写）**

- 分配量：`pack_line` 内既有 `SUM(qty)` + `qty IS NULL` 语义，保持不变；超分配错误码不变。
- 实装量：`SUM(handling_unit_items.qty)`（`content_type='material'`，`serial_id` 行按 1 计）。
- 差异：`abs(real - allocated) > 1e-9` → `CONTENT_INCOMPLETE`（warn 入队）或抛 `HU_PACK_CONTENT_INCOMPLETE`（block）。
- `pack_receipt` 写 link 时，`qty` 必须写**实装量**而非 `line_qty`；若沿用净收量，必须在同一事务内校验两者相等，否则入队。

**13.3.6 子树内容聚合（T8）**

复用现有 `ITEM_TABLE` 与 `content_type='hu'` 行，一条递归 CTE 取叶子，避免 `_descendant_ids` 的 N+1：

```sql
WITH RECURSIVE tree(id) AS (
  SELECT ?
  UNION ALL
  SELECT i.child_hu_id FROM handling_unit_items i
  JOIN tree t ON i.hu_id = t.id
  WHERE i.content_type = 'hu' AND i.child_hu_id IS NOT NULL
)
SELECT i.item_id, i.batch_id, SUM(i.qty) AS qty
FROM handling_unit_items i JOIN tree t ON i.hu_id = t.id
WHERE i.content_type = 'material'
GROUP BY i.item_id, i.batch_id
```

比对规则：
- 行有批次基准 → 按 `(item, batch)` 精确比对；行无批次基准 → 只比 item + 总量，批次维度跳过并 warn 一次（映射 `SHIP_CONTENT_MISMATCH`）。
- 容差：`resolve_qty_tolerance(line_qty) = max(qty_tolerance, line_qty * qty_tolerance_pct / 100)`，唯一实现，绝对与百分比不各算一套。
- UOM 不一致先换算到基本单位；无换算关系抛 `HU_UOM_CONVERSION_MISSING`。

**13.3.7 质量门槛（T9）**

- 批量取数：一次 `WHERE id IN (...)` 查 `batches` / `serial_numbers`，禁止逐行查询。
- 阶段矩阵严格按 §4 FR-004 表；`pack` 阶段只 warn 入队，`seal` / `ship` 才 block。
- 重放旁路：调用方在红冲后重过账时显式传 `replay=True`（不自动推断），此时 gate 降为 warn 且不入队。
- 失败顺序：`ship_hu` 必须在写主事件与 `document_hu_links` 之前完成全部 gate（现状是先写事件，需前移）。

**13.3.8 事务与失败语义**

- `pack` / `pack_receipt` / `ship_hu` 内：校验 → 写 items → 写事件 → 写 link，任一失败整体回滚（沿用调用方 `ds.transaction()`）。
- `unpack` 不新增序列事件（T0 结论）；若后续确有需要，走只读 UNION 视图。
- warn 入队放在事务内、主写入之后，保证“已放行且留痕”。

### 13.4 提交切分（3 个可独立合并的改动）

| 合并单元 | 任务 | 合并条件 |
|---|---|---|
| PR-1 装箱侧 | T1/T2/T3/T4/T5 | 默认开关关闭；`test_hu_batch_alignment.py` 绿；现有 HU 套件无回归 |
| PR-2 收货与分配量 | T6/T7 | `skipped_lines` 契约稳定；link.qty 口径修正有迁移说明（§13.6） |
| PR-3 发运与门槛 | T8/T9/T10 | `test_hu_ship_content.py` / `test_hu_quality_gate.py` 绿；warn 模式可观测 |
| PR-4 灰度 | T12 | 异常队列误报清零后按序切 block（参数计划见 §13.7） |

### 13.5 验证命令

```powershell
python d:\filework\test.py --file meta/tests/service/test_hu_batch_alignment.py
python d:\filework\test.py --file meta/tests/service/test_hu_ship_content.py
python d:\filework\test.py --file meta/tests/service/test_hu_quality_gate.py
python d:\filework\test.py --file meta/tests/service/test_hu_service.py
python d:\filework\test.py --all
python d:\filework\test.py --failed
```

### 13.6 数据口径与迁移说明（PR-2 合并条件）

**两个数量口径，互不替代**：

| 口径 | 载体 | 唯一写入口 | 语义 |
|---|---|---|---|
| 分配量 | `document_hu_links.qty` | `pack_line` → `link_hu` | 单据行在该容器内的分配数量；`NULL` = 整行全量 |
| 实装量 | `handling_unit_items.qty`（`content_type='material'`，序列行按 1 计） | `pack` / `pack_receipt` | 箱内实际装入数量 |

**口径切换（受 `ENABLE_BATCH_SERIAL_HU_ALIGNMENT` 控制）**：

- 关闭：`pack_receipt` 写 `link.qty = 净收量`（现状），不校验与实装量差异。
- 开启：`pack_receipt` 写 `link.qty = 实装量`；两者不等按 `hu.pack.under_pack_mode`（默认 `warn`）入队 `CONTENT_INCOMPLETE`，`block` 时抛 `HU_PACK_CONTENT_INCOMPLETE`。
- 超分配校验统一由 `pack_line` 承担（`HU_LINK_QTY_EXCEEDED`），按 `(doc_type, doc_id, line_id, direction)` 汇总，不再另写求和。

**迁移结论**：

1. 无 DDL、无数据回填：`document_hu_links.qty` 列与唯一约束均不变（含 `qty IS NULL` 语义）。
2. 历史 `link.qty`（净收量口径）保持原值、不重算；只有开关开启后新写入的 link 使用实装量口径。
3. 同一单据禁止中途切换开关：灰度以「单据处理完成」为边界，避免同单内两种口径混用。
4. 幂等：重复过账沿用 `_write_link` 覆盖写（同 `(doc_type, line_id, hu_id, direction)` 唯一），不产生第二条 link。
5. 回滚：关闭总开关即恢复净收量口径的新写入；已按实装量写入的历史 link 不自动回退（实装量不低于真实装箱量，偏保守）。若需统一口径，用下方 SQL 找差异后人工修正或重开单据。

**核对 SQL（仅覆盖「一箱一行」；拆行场景需 Phase B 追溯 API）**：

```sql
SELECT l.id, l.doc_type, l.doc_id, l.line_id, l.hu_id, l.qty AS alloc_qty,
       COALESCE((SELECT SUM(CASE WHEN i.serial_id IS NOT NULL THEN 1 ELSE i.qty END)
                   FROM handling_unit_items i
                  WHERE i.hu_id = l.hu_id AND i.content_type = 'material'), 0) AS packed_qty
  FROM document_hu_links l
 WHERE l.direction = 'in'
   AND l.qty IS NOT NULL
   AND ABS(l.qty - COALESCE((SELECT SUM(CASE WHEN i.serial_id IS NOT NULL THEN 1 ELSE i.qty END)
                               FROM handling_unit_items i
                              WHERE i.hu_id = l.hu_id AND i.content_type = 'material'), 0)) > 0.0001
 ORDER BY l.id;
```

### 13.7 灰度参数计划表（T12）

前提：总开关默认 `False`；每个阶段先以 `warn` 观察，对应异常码 pending 数清零且人工复核误报率为 0 后，再按序切 `block`。每阶段建议观察 ≥1 个完整业务周期（或 ≥50 张单据）。参数行修改即时生效；`feature_flags` 有缓存，切换开关需 `clear_cache()` 或重启后端。

| 阶段 | 收紧项 | 参数取值 | 观测指标（放行/阻断门槛） | 回退 |
|---|---|---|---|---|
| S0 影子 | 开关打开，全部模式 `warn` | `ENABLE_BATCH_SERIAL_HU_ALIGNMENT=True`；`hu.gate.replay_bypass=True` | `hu_exceptions` 新增码分布与误报复核；同时按 §13.6 SQL 核对 link.qty 口径 | 关闭总开关 |
| S1 装箱绑定（FR-001） | 批次缺失阻断 | `hu.pack.batch_missing_mode=block`（`hu.pack.mixed_batch_mode` 保持 `allow`） | 队列 `BATCH_UNRESOLVED` 误报为 0；绑定类抛错（org/item/序列批次冲突）单据复核无假阳性 | 改回 `warn` |
| S2 发运内容（FR-003） | 内容/批次/数量阻断 | `hu.ship.content_match_mode=block`；容差先 `hu.ship.qty_tolerance=0`，若有历史尾差临时 `hu.ship.qty_tolerance_pct=0.5` | `SHIP_CONTENT_MISMATCH`（含 item/batch/qty 三类）误报为 0；sealed 容器正常放行率不变 | 改回 `warn` |
| S3 质量门槛（FR-004） | 批次/序列质量阻断 | `hu.batch.quality_mode=block`、`hu.serial.quality_mode=block`（默认已 block）；`hu.batch.expiry_mode`/`hu.batch.status_mode` 保持 `warn` | `BATCH_QUALITY_BLOCKED` / `SERIAL_QUALITY_BLOCKED` 误报为 0；封箱失败率无异常抬升 | 改回 `warn` |
| S4 收货数量（FR-002） | 实装量不足阻断 | `hu.pack.under_pack_mode` 由 `warn` 视 `skipped_lines` 稳定性再切 `block` | `CONTENT_INCOMPLETE` 误报为 0；`skipped_lines` 与人工清点一致 | 改回 `warn` |

顺序理由：绑定错误是脏数据入口（先切断），发运内容校验业务价值最高，质量门槛需先确认历史批次数据误报，收货数量涉及过账主链路、影响面最大放最后。S0 已包含 link.qty 实装量口径切换，因此 S0 必须低量放行并按 §13.6 核对。

### 13.8 明确不做

- 不新增表、不新增列、不扩展 `serial_transactions.txn_type` 枚举。
- 不在 HU 服务内 INSERT `batches`。
- 不给 `document_serial_links` 加 `source_serial_id`（跨组织族谱用 `serial_numbers.parent_serial_id`）。
- 不让 `move` 写余额，不新增 `allow_balance_drift`。