# 序列号域实现规格（Serial Number Domain Spec）

- 日期: 2026-12-01
- 状态: **范围已确认（2026-12-01）· 待批准进入实施**（批准后按 §7 里程碑实施）
- 载体: 方案 A（新建序列号域 spec；v202 三表 / P6a 作业链路作为已实现基线引用，不重写）
- 已采纳决策（2026-12-01 用户确认）: **D1=block（零号发运直接阻断）/ D2=issued 默认禁发 / D3=空库位放行+trace / D4=批次不一致阻断 / D5=退货校验 warn / D6=冲销缺 txn 报错**
- 范围裁定（2026-12-01 用户确认）: **M2（拣货-发运锁号）本轮不做，移入 backlog；M6（策略分层 + 单件效期）升为 P1，本轮启用严格效期校验**
- 上游依据:
  - `meta/migrations/v202__serial_number_model.py`（三表 + items 三开关，已实现）
  - `docs/specs/p6-serial-number-model/spec.md`（状态机 D4/D5/D7/D11/D13）
  - `docs/specs/spec-batch-domain-2026-12-01.md`（批次 SSOT，已实现，commit `daf2b287`）
  - 头部产品调研：SAP EWM 三档序列化 / Oracle WMS required serial & serial entry at pick / D365 capture point & packing slip reversal / GS1 EPCIS（见 §11）
- 迁移号: **M1=`v418`（参数种子）/ M5=`v419`（`serial_transactions` 唯一索引）/ M6=`v420`（items 策略列 + `serial_numbers.expiry_date`）**。以 `meta/migrations` 实际最大号 `v417` 为准；v300/v301 已被占用，不得复用。M0/M3/M4 不新增表结构。

---

## 1. 背景与目标

### 1.1 背景

序列号三表（`serial_numbers` / `serial_transactions` / `document_serial_links`）与 7 态状态机已落地，作业层入口（收货、任务确认、调拨、发运、生产报工、盘点/调整）均能录号。但与批次域收敛后的标准对照，以及与本轮头部产品调研对照，存在四类断层：

1. **冲销断层**：发运写 `ship` 事件时 `inventory_transaction_id=None`，冲销按 txn id 反查得到 0 行，序列号停留在 `shipped`。
2. **门禁断层**：发运只在 `require_on_issue=1` 时校验齐号；`in_stores`/`issued` 均可发运；不校验库位与批次。头部产品（Oracle：号不齐不能进 staging；D365：号多于数量不能过账）是硬门禁。
3. **退货断层**：销售退货显式跳过序列号；`shipped` 状态不能经 `return_serial` 退回；无"按原发运序列校验"（Oracle RMA Validate Lots/Serials、D365 POS 序列校验）。
4. **入口断层**：建号有 4 个入口（`create_serial` / 收货 mixin / 生产 `_ensure_serial` / 发运 `_create_issue_serials`），批次解析有第 4 套自写 SQL（`_resolve_batch_id`），并发幂等靠"先查后插"。

### 1.2 目标

| # | 目标 | 验收口径 |
|---|---|---|
| G1 | **作业闭环**：任一笔序列事件都能被冲销回滚到事件前状态 | 发运冲销后序列回到 `in_stores` 且库位恢复；收货红冲后回到 `defined` |
| G2 | **发运可信**：发运的号必须真实在库、属于本库位/本批次、且数量对得上 | 违规发运在库存过账**之前**被拒绝（fail-fast） |
| G3 | **退货可追**：退货序列必须能对回原发运单据 | 销售退货按原发运序列校验，命中/未命中均有 trace |
| G4 | **单一写入口**：建号与批次解析各只有一个入口 | 生产/收货/发运不再直插 `serial_numbers` 或自写批次 SQL |
| G5 | **策略可配**：序列化强度可按作业类型分层（对齐 SAP 三档 / D365 采集点） | 同一物料可配"收货不采、拣货采"而不改代码 |

### 1.3 非目标（本轮不做）

- 拣货-发运锁号（原 M2：任务确认即钉号、跨任务占用校验）→ backlog（用户裁定本轮不做，见 §10 Q4）。
- EPCIS / UDI 事件模型（bizStep、disposition、readPoint、AggregationEvent）→ backlog。
- 多级嵌套序列（托盘→箱→件）与序列号-HU 成员级聚合 → backlog。
- 序列号自动发号规则（前缀 + 号段 + 校验位）→ backlog（M6 只预留字段位置，不实现规则引擎）。
- 序列号成本核算、序列级质量状态枚举扩展。
- 修改 `serial_numbers` 唯一键 `(item_id, org_id, serial_no)` 与跨组织同号策略（D2 保持不变）。

---

## 2. 需求类型总览

| 类型 | 编号 | 数量 | 说明 |
|---|---|---|---|
| 功能需求 | FR-01 ~ FR-09 | 9 | 冲销锚点、发运门禁、状态收敛、退货、红冲、批次统一、写入口、策略分层、单件效期 |
| 非功能需求 | NFR-01 ~ NFR-05 | 5 | 向后兼容、幂等、可观测、可测试、性能 |
| 接口需求 | IF-01 ~ IF-04 | 4 | 服务签名、错误码、参数键、YAML 面 |
| 技术需求 | TR-01 ~ TR-05 | 5 | 文件级改动、迁移、测试矩阵、发布顺序、回滚 |

---

## 3. As-Is 与差距（含 SSOT 审视）

### 3.1 事实核对

**P0-1 发运冲销失效**
`ship_confirm()` 先过账拿到 `issue_txns`（[shipment_service.py](file:///d:/filework/excel-to-diagram/meta/services/shipment_service.py#L545-L581)），随后调用 `_register_shipment_serials(lines, delivery_id)` 时**未传事务 id**（[shipment_service.py](file:///d:/filework/excel-to-diagram/meta/services/shipment_service.py#L399-L405)）；`_register_shipment_line` 写 `ship` 事件时硬编码 `inventory_transaction_id=None`（[serial_number_service.py](file:///d:/filework/excel-to-diagram/meta/services/serial_number_service.py#L676-L685)）。`shipment.yaml` 的 `serial` 面依赖 `{inventory_standard.source_txn_ids}` 调用 `serial_reverse_by_txn`（[shipment.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/shipment.yaml#L640-L690)），反查条件为 `inventory_transaction_id`（[serial_number_service.py](file:///d:/filework/excel-to-diagram/meta/services/serial_number_service.py#L749-L753)）⇒ 冲销 0 行，序列停在 `shipped`。

**P0-2 发运门禁缺失**
`precheck` 只在 `require_on_issue=1` 时校验数量（[serial_number_service.py](file:///d:/filework/excel-to-diagram/meta/services/serial_number_service.py#L339-L368)）。`serial_tracked=1, require_on_issue=0` 的物料可零号发运。发运登记只校验组织（[serial_number_service.py](file:///d:/filework/excel-to-diagram/meta/services/serial_number_service.py#L651-L668)），不校验 `current_location_id` 与 `batch_id`。

**P1-1 状态过宽**
`OUTBOUND_ALLOWED = (in_stores, issued)`（[serial_number_service.py](file:///d:/filework/excel-to-diagram/meta/services/serial_number_service.py#L131)）同时用于发运与采购退货。`issued`（已领用到生产/工单）的单位可再次发运。

**P1-2 退货链断裂**
`ship_confirm()`（实现体 `_ship_confirm_impl`）在 `is_return` 时跳过 HU 与序列号（[shipment_service.py](file:///d:/filework/excel-to-diagram/meta/services/shipment_service.py#L398-L405)）；`return_serial` 仅接受 `issued/returned`（[serial_number_service.py](file:///d:/filework/excel-to-diagram/meta/services/serial_number_service.py#L918-L930)），`shipped` 不可退；`serial_number.yaml` 无 `shipped → returned` 边。

**P1-3 收货红冲无序列反向**
`receipt.yaml` 红冲只有 `serial_completion`（生产完工），无收货序列反向（[receipt.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/receipt.yaml#L790-L805)）。

**P1-4 第四套批次解析**
`_resolve_batch_id` 自写 SQL，不判 `batch_tracked`、不抛 `BATCH_REQUIRED/BATCH_NOT_FOUND`（[serial_number_service.py](file:///d:/filework/excel-to-diagram/meta/services/serial_number_service.py#L2046-L2053)）。

**P2-1 建号入口分散**
`create_serial` 先查后插（[serial_number_service.py](file:///d:/filework/excel-to-diagram/meta/services/serial_number_service.py#L216-L232)），唯一索引冲突未映射 `SERIAL_DUPLICATE`；生产 `_ensure_serial` 直插（[production_reporting_service.py](file:///d:/filework/excel-to-diagram/meta/services/production_reporting_service.py#L725-L776)）。

**P2-2 事件账无唯一键**
`serial_transactions` 无唯一约束，幂等依赖"先查后插"，并发下可重复。

**P2-3 策略维度单一**
只有 item 级 `serial_tracked / require_on_receipt / require_on_issue`（[v202](file:///d:/filework/excel-to-diagram/meta/migrations/v202__serial_number_model.py#L57-L169)），无法表达 SAP 的"单据层 / 仓库号层 / 库存管理层"与 D365 的"None / Picking / Packing"。

**P2-4 状态 / 库位写入绕过服务**
`handling_unit_service` 容器反冲直接 `UPDATE serial_numbers SET usage_status/current_location_id` 并手写 `adjust` 事件（[handling_unit_service.py](file:///d:/filework/excel-to-diagram/meta/services/handling_unit_service.py#L1119-L1133)），跳过状态白名单与事件幂等校验。全仓 `usage_status =` 的 `UPDATE` 共 20 余处，`current_location_id` 写入分布在 5 个文件 44 处。

**P2-5 冲销原语吞异常**
`serial_reverse_by_txn` 对单条失败 `except Exception` 记 `errors` 后继续（[reversal_primitives.py](file:///d:/filework/excel-to-diagram/meta/core/reversal_primitives.py#L132-L143)），与 `inventory_issue_reverse_serials`（不捕获、直接抛）语义不一致；即使 M0 修好锚点，缺锚点仍会"静默成功"。

**P2-6 序列化判定散落**
`serial_tracked / require_on_receipt / require_on_issue` 在 `meta/services` 下 7 个文件共 61 处直读，没有单一判定函数，各入口（收货 / 发运 / 领用 / 任务 / HU）判断条件互不一致。

**P2-7 序列号规范化缺失**
`serial_no` 的 `str(...).strip()` 内联 6 处（[serial_number_service.py](file:///d:/filework/excel-to-diagram/meta/services/serial_number_service.py#L192) 等），无全角空格处理、无大小写策略；同一号不同写法会各自建档。

**P2-8 投影无重建 / 对账入口**
`serial_numbers.usage_status` 只能由前进事件推动，没有任何"按 `serial_transactions` 重放"的修复入口，冲销误差一旦产生不可自愈。

### 3.2 单一事实源（SSOT）审视

| # | 事实 / 语义 | 现状（多源） | 冲突 / 风险 | 单一事实源（判定规则） | 唯一写入点 | 收敛动作 |
|---|---|---|---|---|---|---|
| S1 | 序列事件 ↔ 库存事务关联 | `serial_transactions.inventory_transaction_id` + 冲销按单据反查 | 发运事件为 NULL ⇒ 冲销 0 行 | `inventory_transaction_id` 是锚点；`(source_event_key, source_line_id)` 仅在缺失时补锚一次 | 发运 / 收货登记 | M0（GAP-01） |
| S2 | 序列当前状态 | `serial_numbers.usage_status`（投影）+ 20 余处 `UPDATE`（含 HU 服务直写） | 绕过白名单；投影漂移无修复入口 | 事件账是真相；投影只能由服务回写，且可由事件重建 | `SerialNumberService` | M5（GAP-13/16） |
| S3 | 单据行 ↔ 序列关系 | `shipment_lines.serial_no`（单值快捷）+ `document_serial_links` | 单值与子表可互相矛盾 | `document_serial_links` 是关系真相；`serial_no` 只是 qty=1 的输入别名 | 录号 API | 现状合规，补一致性断言 |
| S4 | 批次解析 | 4 套实现（`_resolve_batch_id` 等） | 同 lot_no 不同结果；缺批静默 | `BatchWriteService.resolve(item_id, org_id, lot_no)` | 建批 / 解析 | M1（GAP-07） |
| S5 | 建号 | `create_serial` / 收货 mixin / 生产 `_ensure_serial` / 发运 `_create_issue_serials` | 字段与错误码不一致 | `SerialNumberService.create_or_get()` | 生产 / 收货 / 发运 | M5（GAP-08） |
| S6 | 序列化判定 | items 三布尔在 7 个文件 61 处直读 | 采集时点无法表达；各入口判断互相矛盾 | `is_serial_required(item, doc_type, direction)`；新字段为真相，旧布尔为派生别名 | 主数据 | M6（GAP-09/14） |
| S7 | 退货序列 | 仅按状态 `shipped` 推断 | 无原单校验，接受任意号 | 原发运 `document_serial_links` + `ship` 事件 | 退货登记 | M3（GAP-05） |
| S8 | 冲销失败语义 | 两原语同源 `reverse_serial_event`，但 `serial_reverse_by_txn` 吞异常 | 缺锚点静默跳过，P0-1 修完仍"成功" | 单一 fail-fast：收集失败 id 后抛 `SERIAL_REVERSE_TXN_MISSING` | 逆向编排 | M0（GAP-12） |
| S9 | 序列号规范化 | 6 处内联 `str(...).strip()`，无大小写规则 | 前后空格 / 全角空格导致重复建档 | `normalize_serial_no()`：trim + 全角转半角 + 保持大小写敏感 | 建档 / 录号 | M5（GAP-15） |
| S10 | 序列库位 | `current_location_id` 在 5 个文件 44 处写入 | 与 `inventory_balances` 无对账口径 | 由最近 `MOVE_IN` 事件派生；按 `(item, location, batch)` 与库存余额对账 | `SerialNumberService.move_serial()` | M5（GAP-13） |
| S11 | 效期 | 批次 `expiry_date`（已有）+ 序列 `expiry_date`（新增） | 两处效期可能不一致 | 序列效期优先；为空时只读回退批次效期，不回写；两者皆空不校验 | 建号 / 收货登记 | M6（D8） |
| S12 | 出库可用状态 | `OUTBOUND_ALLOWED=(in_stores, issued)` 同时服务发运与领用 | 已领用号可再次发运 | 按用途拆 `SHIP_ALLOWED` / `ISSUE_ALLOWED` | 发运 / 领用 | M1（GAP-04） |

**SSOT 结论**：

- `serial_numbers` 保持"当前态投影"，`serial_transactions` 保持"事件真相"，不新增第四张表；投影必须可由事件重建（M5 提供 `rebuild_projection`）。
- 发运登记必须落 `inventory_transaction_id`；冲销不再依赖"按单据扫全部事件"，且缺锚点必须显式失败（禁止吞异常）。
- `document_serial_links` 是"单据行 ↔ 序列号"唯一关系表；单据上的 `serial_no` 仅为 qty=1 输入别名，不参与对账。退货复用 `doc_type='shipment'` 的既有 out 边，不新建表。
- 任何 `serial_numbers` 写操作只允许两个入口：`SerialNumberService`（含 HU 委托）与迁移脚本；其他服务禁止直接 `UPDATE`。
- 批次解析删除第四套实现，统一 `BatchWriteService`；序列化判定删除 61 处直读，统一 `is_serial_required()`（与批次域收敛口径一致）。

### 3.3 差距清单

| ID | 差距 | 对应 FR | 级别 |
|---|---|---|---|
| GAP-01 | 发运事件缺 `inventory_transaction_id`，冲销 0 行 | FR-01 | P0 |
| GAP-02 | 发运无齐号硬门禁 | FR-02 | P0 |
| GAP-03 | 发运不校验库位 / 批次 | FR-02 | P0 |
| GAP-04 | `issued` 可发运 | FR-03 | P1 |
| GAP-05 | 销售退货跳过序列号，`shipped` 不可退 | FR-04 | P1 |
| GAP-06 | 收货红冲无序列反向 | FR-05 | P1 |
| GAP-07 | 第四套批次解析 | FR-06 | P1 |
| GAP-08 | 建号入口 4 处 + 并发幂等 | FR-07 | P2 |
| GAP-09 | 无采集时点/强制层级 | FR-08 | P1（M6 升 P1） |
| GAP-10 | 无单件效期（仅批次效期） | FR-09 | P1（M6 升 P1） |
| GAP-11 | 拣货不锁号（跨单可重复占用同一序列号） | FR-03 | backlog（本轮不做） |
| GAP-12 | 冲销原语吞异常，缺锚点静默成功 | FR-01 | P0 |
| GAP-13 | HU 服务直写 `usage_status / current_location_id`，绕过状态白名单 | FR-07 | P1（M5） |
| GAP-14 | 序列化判定散落 7 文件 61 处 | FR-08 | P1（M6） |
| GAP-15 | 序列号无统一规范化（空白 / 全角 / 大小写） | FR-07 | P2（M5） |
| GAP-16 | 投影无重建 / 对账入口，冲销误差不可修复 | FR-07 | P2（M5） |

---

## 4. 目标模型

### 4.1 状态机扩展（最小改动）

现有 7 态与流转保持不变，仅补两条边（YAML `meta/schemas/serial_number.yaml`，rules 仍全 `enabled:false`，由服务白名单推进）：

| 边 | 场景 | 说明 |
|---|---|---|
| `shipped → returned` | 销售退货入库 | 原 `issued → returned` 保留（生产退料） |
| `shipped → in_stores` | 退货免检直入（参数开启） | 默认关闭，走 `returned` 再质检 |

`scrapped` 仍为终态。

### 4.2 出库可用状态分层

```python
OUTBOUND_ALLOWED = (STATUS_IN_STORES, STATUS_ISSUED)   # 保留：内部领用/退料判定
SHIP_ALLOWED     = (STATUS_IN_STORES,)                  # 新增：发运/采购退货出库
```

- 发运、采购退货一律用 `SHIP_ALLOWED`。
- 参数 `serial_allow_issued_outbound`（控制参数，默认 `0`）为 `1` 时，`issued` 并入 `SHIP_ALLOWED`，并写 trace `SERIAL_ISSUED_OUTBOUND_ALLOWED`。

### 4.3 发运门禁（在库存过账之前执行）

`precheck_shipment` 逐行执行，任一条不通过即抛错，**不产生库存事务**：

| # | 规则 | 错误码 | 默认行为 |
|---|---|---|---|
| R1 | 号数量 = `qty`（`serial_tracked=1` 且非"仅发货建档"） | `SERIAL_ISSUE_COUNT_MISMATCH` | 阻断 |
| R2 | `serial_tracked=1` 且 0 个号 | `SERIAL_BLANK_ISSUE` | **默认阻断**（`serial_blank_issue_mode=block`）；可降级 `warn`（放行 + trace）/ `allow`（不校验） |
| R3 | 序列 `current_location_id` = 抬头 `ship_from_location_id` | `SERIAL_LOCATION_MISMATCH` | 空库位（历史数据）放行 + trace；`serial_strict_location=1` 时阻断 |
| R4 | 行解析出 `batch_id` 时，序列 `batch_id` 必须一致 | `SERIAL_BATCH_MISMATCH` | 阻断 |
| R5 | 状态 ∈ `SHIP_ALLOWED` | `SERIAL_NOT_AVAILABLE` | 阻断 |
| R6 | 单件效期 `expiry_date < 当前日期`（M6 启用） | `SERIAL_EXPIRED` | `serial_strict_expiry=1` 阻断；`0` 放行 + trace `SERIAL_EXPIRED_WARN` |

"仅发货建档"（`require_on_issue=1` 且 `require_on_receipt=0` 且无任何 link）继续按数量自动建号（对齐 Oracle *Serial Generation at Sales Order Issue*），不受 R1/R2 约束。

### 4.4 冲销语义

- **写时绑定**：发运/收货在写序列事件时，必须写入对应 `inventory_transactions.id`。
- **读时兜底**：调用方未传 txn id 时，按 `(source_event_key, source_line_id)` 查一次（复用 `_find_inv_tx`）。
- **缺 id 不静默**：事件存在但 `inventory_transaction_id IS NULL` ⇒ 抛 `SERIAL_REVERSE_TXN_MISSING`（不再返回 0 行）。YAML 面保持 `on_missing: skip`，用于"该单据本就没有序列事件"的正常场景。
- **回滚口径**：冲销写反向事件，`usage_to = usage_from`，恢复 `current_location_id / batch_id`；不删除 `document_serial_links`（D13）。

### 4.5 退货模型

| 项 | 规则 |
|---|---|
| 入口 | 销售退货交货单 `ship_confirm()` 的 `is_return` 分支（不再跳过序列号） |
| 校验 | 序列必须在**原发运**的 `document_serial_links`（`doc_type='shipment'`，方向 out）中存在；或存在该序列的 `ship` 事件且 `doc_id = 原交货单` |
| 强度 | `serial_return_validate_mode`：`warn`（默认，命中失败写 trace + 告警）/ `block` |
| 事件 | 写 `return` 事件（`doc_type='shipment'`，`doc_id=退货单`），`usage_to='returned'`；`inventory_transaction_id` 绑定退货入库事务 |
| 后续 | 质检放行 `returned → in_stores`（沿用现有服务） |

### 4.6 策略分层 + 单件效期（M6，P1，本轮启用）

| 字段 | 取值 | 默认 | 语义 |
|---|---|---|---|
| `items.serial_capture_point` | `receipt` / `pick` / `pack` / `ship` | 由现有开关派生：`require_on_receipt=1 → receipt`，否则 `ship` | 首次采集时点（对齐 D365 Capture serial number） |
| `items.serial_enforcement_level` | `document` / `warehouse` / `inventory` | `inventory` | 强制层级（对齐 SAP EWM 三档） |
| `serial_numbers.expiry_date` | date / NULL | NULL | 单件效期；`serial_strict_expiry=1` 时过期序列禁止出库（对齐 Business Central *Strict Expiration Posting*） |

- `document`：只在单据行记录，仓内任务不校验（收货后如同非序列化）。
- `warehouse`：进出库校验，仓内任务不校验。
- `inventory`：每次任务/移库/重新包装都校验（现状行为）。
- 效期校验落在发运门禁 R6（§4.3）。**D8 取值优先级**：`serial_numbers.expiry_date` → 为空时只读回退 `batches.expiry_date` → 仍为空则不校验；回退值不写回序列行（避免双写）。批次效期本身仍由批次域唯一维护。

---

## 5. 接口与错误码

### 5.1 服务签名变更

```python
# 发运登记：新增 txns（line_id -> inventory_transaction_id）
SerialNumberService.register_shipment(shipment_id, txns: dict | None = None) -> dict

# 发运前置：新增门禁（内部读取参数，签名不变）
SerialNumberService.precheck_shipment(shipment_id) -> None

# 建号：统一入口（M5）
SerialNumberService.create_or_get(payload: dict) -> dict   # 幂等，冲突返回既有行

# 退货登记（M3）
SerialNumberService.register_sales_return(delivery_id, txns: dict | None = None) -> dict
```

### 5.2 错误码

| 错误码 | 触发 | 里程碑 |
|---|---|---|
| `SERIAL_ISSUE_COUNT_MISMATCH` | 号数 ≠ 数量 | 已有 |
| `SERIAL_BLANK_ISSUE` | 零号发运 | M1 |
| `SERIAL_LOCATION_MISMATCH` | 库位不一致 | M1 |
| `SERIAL_BATCH_MISMATCH` | 批次不一致 | M1 |
| `SERIAL_NOT_AVAILABLE` | 状态不可出库 | 已有（口径收紧） |
| `SERIAL_REVERSE_TXN_MISSING` | 事件缺事务锚点 | M0 |
| `SERIAL_RETURN_MISMATCH` | 退货号非原发运 | M3 |
| `SERIAL_EXPIRED` | 单件效期已过期（严格模式） | M6 |
| `SERIAL_DUPLICATE` | 唯一索引冲突 | 已有（M5 补齐映射） |

### 5.3 控制参数

| 参数键 | 取值 | 默认 | 里程碑 |
|---|---|---|---|
| `serial_blank_issue_mode` | `allow` / `warn` / `block` | `block` | M1 |
| `serial_strict_location` | `0` / `1` | `0` | M1 |
| `serial_allow_issued_outbound` | `0` / `1` | `0` | M1 |
| `serial_return_validate_mode` | `warn` / `block` | `warn` | M3 |
| `serial_strict_expiry` | `0` / `1` | `0` | M6 |

---

## 6. YAML 面变更

| 文件 | 变更 | 里程碑 |
|---|---|---|
| `meta/schemas/shipment.yaml` | `serial` 面不变（仍用 `inventory_standard.source_txn_ids`） | 无 |
| `meta/schemas/receipt.yaml` | 红冲 `doc_effect.faces` 新增 `serial` 面：`serial_reverse_by_txn`，`txn_ids` 取收货过账面的 `source_txn_ids`，`enabled_when: direction == 'standard'`（按实际方向字段名） | M4 |
| `meta/schemas/serial_number.yaml` | `states`/`rules` 增加 `shipped → returned`、`shipped → in_stores`（`enabled:false`，仅声明） | M3 |

---

## 7. 里程碑

> 顺序按"正确性 → 业务闭环 → 模型补维度"。M0/M1 完成即消除 P0；M2（拣货-发运锁号）经用户裁定移出本轮（§10 Q4），M6 升为 P1。
> 测试唯一入口：`python d:\filework\test.py --file <path>`（禁 pytest）。

### M0 发运冲销闭环（P0）

**范围**
1. `shipment_service.ship_confirm()`（实现体 `_ship_confirm_impl` L363-405）：把 `issue_txns` 传入 `_register_shipment_serials(lines, delivery_id, issue_txns)`；在途模式（`_post_transit_ship`）同样传。
2. `ShipmentService._register_shipment_serials` / `SerialNumberService.register_shipment` / `_register_shipment_line` 增加 `txns` 透传；为 `None` 时按 `('shipment:%s:ship' % id, line_id)` 调 `_find_inv_tx` 兜底。
3. `_insert_txn` 写入真实 `inventory_transaction_id`。
4. `reverse_serial_event`：查到事件但 txn id 为 NULL ⇒ 抛 `SERIAL_REVERSE_TXN_MISSING`。
5. `serial_reverse_by_txn` 保持按 txn 循环、不改签名；移除 `except Exception` 吞没，改为收集失败 id 后统一抛 `SERIAL_REVERSE_TXN_MISSING`（GAP-12，与 D6 一致）。

**验收**
- 发运 → 冲销后：序列 `usage_status` 回到 `in_stores`，`current_location_id` 恢复，新增一条反向事件。
- 未传 `txns` 的直调路径（测试/脚本）仍能按 event_key 兜底成功。
- 非序列化物料发运，冲销 face `on_missing: skip` 行为不变。
- 缺锚点冲销：接口返回错误码而非 200；批量中单条失败不被静默吞掉。

**测试**
- 扩充 `meta/tests/service/test_shipment_reverse.py`：现有用例加序列断言（当前只建表不断言）。
- 新增 `meta/tests/service/test_serial_ship_inv_tx_link.py`：正常发运绑定、直调兜底、在途发运绑定、幂等重入不重复写事件、缺锚点报错、批量单条失败不被吞（6 例）。

### M1 发运门禁与状态收敛（P0）

**范围**
1. `SHIP_ALLOWED` 常量 + 参数 `serial_allow_issued_outbound`；`_register_shipment_line`、`_precheck_line`、采购退货路径改用。
2. `precheck_shipment` 实现 R1–R5（§4.3）；库位/批次校验放在 **precheck**（库存过账之前），与 `_validate_serial_tracking` 调用点一致。
3. 批次解析删除 `_resolve_batch_id`，改调 `BatchWriteService.resolve(item_id, org_id, lot_no)`；缺批按批次域错误码透传。
4. 新增 3 个控制参数（`serial_blank_issue_mode` / `serial_strict_location` / `serial_allow_issued_outbound`，§5.3），走现有 `read_parameter`（示例 [production_reporting_service.py#L931](file:///d:/filework/excel-to-diagram/meta/services/production_reporting_service.py#L931)）。
5. 迁移 `v418` 种子 4 个参数默认值（含 C3 的 `serial_return_validate_mode`）；当前 `meta/` 下无任何 `serial_*` 参数种子。

**验收**
- 号不齐、错库位、错批次、`issued` 状态，均在 `ship_confirm()` 过账前抛错，`inventory_transactions` 无新增行。
- 默认（`serial_blank_issue_mode=block`）零号发运在过账前被阻断；降级 `warn` 时发运成功且 trace 含 `SERIAL_BLANK_ISSUE`；`allow` 不校验。
- 批次物料缺 lot_no 时返回 `BATCH_REQUIRED`（不再是静默 `None`）。

**测试**
- 新增 `meta/tests/service/test_serial_shipment_gate.py`：R1–R5 各 1 例 + 零号 block/warn 两态 + 批次缺省（8 例）。
- 回归 `test_shipment_service.py`、`test_shipment_guard.py`、`test_serial_transfer_posting.py`。

### ~~M2 拣货-发运锁号~~（本轮不做 → backlog）

用户裁定移出本轮范围：不实施、不新增控制参数、不新增测试文件。保留设计草案供 backlog 引用：

- 任务确认（`work_execution_service._write_serial_moves`）在出库类任务写 `document_serial_links(doc_type='warehouse_task', doc_id=task_id, direction='out')`。
- 任务撤销/冲销删除该 link（与任务状态迁移同事务）；发运成功后清理本单任务锁。
- `precheck_shipment` 对被他单锁定的序列抛 `SERIAL_NOT_AVAILABLE`。

启动条件：出现实际"同一号被两张单据同时占用"的串号投诉时再立项。

### M3 退货闭环（P1）

**范围**
1. `serial_number.yaml` 增加 `shipped → returned`、`shipped → in_stores`（`enabled:false`）。
2. `return_serial` 接受 `shipped`，写 `return` 事件并绑定入库 txn。
3. `shipment_service.ship()` 的 `is_return` 分支：不再跳过序列号，调用 `register_sales_return(delivery_id, issue_txns)`。
4. 退货校验：序列必须存在于原发运链接或原发运 `ship` 事件；`serial_return_validate_mode` 控制 warn/block，写 trace `SERIAL_RETURN_MISMATCH`。
5. `receipt` 模式退货（`sales_return_receipt_mode='receipt'`）在收货侧调用同一校验函数，避免双实现。

**验收**
- 发运 → 退货：序列 `shipped → returned`，事件含原发运单据 id；质检放行后回 `in_stores`。
- 退一个未发运的号：warn 下入库成功并留痕；block 下拒绝。

**测试**
- 新增 `meta/tests/service/test_serial_return_flow.py`（5 例：正常退货、跨单号 warn、跨单号 block、receipt 模式、质检放行）。
- 回归 `test_shipment_service.py`（退货用例）、`test_receipt_bridge.py`。

### M4 收货红冲序列反向 + 批次解析统一（P1）

**范围**
1. `receipt.yaml` 红冲 `faces` 增加 `serial` 面（`serial_reverse_by_txn`），`txn_ids` 指向同层库存反冲面产出的 `source_txn_ids`。
2. `reverse_serial_event` 对 `receive` 事件：`usage_to='defined'`，清空 `current_location_id / batch_id`，保留 link 与事件（D13）。
3. 收货红冲时若序列已被后续单据占用（状态非 `in_stores`），阻断并报 `SERIAL_NOT_AVAILABLE`（不静默回滚）。

**验收**
- 收货 → 红冲：序列回到 `defined`，库位为空，事件账新增反向行。
- 已被发运的序列参与收货红冲：整单拒绝，无部分回滚。

**测试**
- 新增 `meta/tests/service/test_receipt_reversal_serial.py`（4 例）。
- 回归 `test_receipt_reversal.py`（11 例）。

### M5 统一写入口 + 并发幂等（P1/P2）

**范围**
1. 迁移 `v419`：`serial_transactions` 增加唯一索引 `uq_serial_txn_anchor(serial_id, txn_type, doc_type, doc_id, line_id)`（`doc_id`、`line_id` 非空时生效；迁移前先去重，重复行保留最早一条并写备注）。
2. `create_serial` 捕获 `sqlite3.IntegrityError` → `SERIAL_DUPLICATE`；新增 `create_or_get`。
3. 生产报工 `_ensure_serial` 改为调用 `create_or_get`；收货 mixin 建号同样收敛。
4. `_insert_txn` 冲突时按"已存在"返回，不抛裸异常。
5. `handling_unit_service` 容器反冲改调 `SerialNumberService.restore_to_stores()`，删除手写 `UPDATE serial_numbers` + 手写 `adjust` 事件（GAP-13）。
6. 新增 `normalize_serial_no()`，在建档 / 录号 / 退货入口统一调用（GAP-15）。
7. 新增 `rebuild_projection(serial_id=None)` 与 `verify_projection(doc_type, doc_id)`：按事件重放投影，只读校验不写事件（GAP-16）。

**验收**
- 并发两次同号建档：一次成功，一次返回既有行或 `SERIAL_DUPLICATE`（按调用入口）。
- 重复调用发运登记：事件不重复。
- HU 容器反冲后：事件账末态 = 投影，无绕过白名单的状态跳变。
- 人为篡改投影后 `verify_projection` 能定位；`rebuild_projection` 修复后一致。

**测试**
- 新增 `meta/tests/service/test_serial_write_ssot.py`（8 例：建档幂等、并发唯一、HU 委托、规范化、重建、对账、缺锚点、回滚）。
- 回归生产报工序列用例、`test_serial_tracking_posting.py`。

### M6 策略分层 + 单件效期（P1，本轮启用）

**范围**
1. 迁移 `v420`：`items.serial_capture_point`、`items.serial_enforcement_level`、`serial_numbers.expiry_date`；按现有开关回填默认值（`require_on_receipt=1 → receipt`，否则 `ship`；层级统一 `inventory`）。
2. 各入口按 `capture_point` 决定是否强制录号；按 `enforcement_level` 决定仓内任务是否校验。
3. 效期：`precheck` 中 `expiry_date < 当前日期` 且 `serial_strict_expiry=1` 时阻断（对齐 Business Central *Strict Expiration Posting*）；序列效期为空时按 §4.6 D8 只读回退批次效期。
4. 三个旧布尔保留为兼容别名，由新字段派生为只读属性，不再直接读取。
5. 新增 `is_serial_required(item, doc_type, direction)` 作为唯一序列化判定（S6），替换 7 个文件 61 处直读（GAP-14）。

**验收**
- 配置 `capture_point=pick` 的物料：收货不要求录号，拣货确认必须录号。
- 配置 `enforcement_level=document` 的物料：仓内移库不校验序列号。
- 过期序列在严格模式下不可发运；序列效期为空时按批次效期判定，两者皆空放行。
- 新字段与旧布尔混用期：`is_serial_required()` 结果与旧布尔派生值一致。

**测试**
- 扩充 `test_serial_number_migration.py`（回填断言）。
- 新增 `meta/tests/service/test_serial_capture_policy.py`（8 例：capture=receipt/pick 各 1、enforcement=document 1、过期阻断/未过期放行 2、序列效期空回退批次 1、`serial_strict_expiry=0` 放行 1、新旧字段判定一致 1）。

### 7.7 实现任务清单（T-xx，按提交批次）

> 每个批次（C1–C5）独立可提交、可回滚，对应里程碑 M0→M1→M3/M4→M5→M6。迁移号以实际最大号 `v417` 为基准：`v418`（M1 参数种子）、`v419`（M5 唯一索引）、`v420`（M6 列）。

**契约便签（先定签名，再写实现）**

| 项 | 签名 / 值 |
|---|---|
| `ShipmentService._register_shipment_serials` | `(self, lines: List[Dict], delivery_id: Any, txns: Optional[Dict[int, int]] = None) -> None` |
| `SerialNumberService.register_shipment` | `(self, shipment_id: Any, txns: Optional[Dict[int, int]] = None) -> Dict[str, Any]` |
| `SerialNumberService._register_shipment_line` | `(self, header, line, org_id, location_id, inv_tx_id: Optional[Any] = None) -> int` |
| `SerialNumberService.precheck_shipment` | `(self, shipment_id: Any) -> None`（内部收集后一次抛出，调用方不变） |
| `SerialNumberService.register_sales_return` | `(self, delivery_id: Any, txns: Optional[Dict[int, int]] = None, lines: Optional[List[Dict]] = None) -> Dict[str, Any]` |
| `SerialNumberService.is_serial_required` | `(self, item: Dict, doc_type: str, direction: str) -> bool` |
| `normalize_serial_no` | `(value: Any) -> str`（trim + 全角空格转半角；大小写敏感，见 Q7） |
| `rebuild_projection` / `verify_projection` | `(self, serial_id=None) -> int` / `(self, doc_type: str, doc_id: Any) -> List[Dict]` |
| `SerialNumberService._apply_status` | `(self, serial_id, usage_status: str, location_id: Optional[Any] = None, batch_id: Optional[Any] = None) -> None` |
| 参数读取 | `read_parameter(ds, code, typed_default(...), dims={'org_id': org_id})` |
| 状态常量 | `SHIP_ALLOWED=(in_stores,)`；`ISSUE_ALLOWED=(in_stores, issued)`；`serial_allow_issued_outbound=1` 时 `SHIP_ALLOWED += (issued,)` |

**C1 / M0 发运冲销闭环（P0，无迁移）**

| ID | 文件 / 位置 | 改动 | 依赖 |
|---|---|---|---|
| T-01 | [shipment_service.py](file:///d:/filework/excel-to-diagram/meta/services/shipment_service.py#L363-L405) `_ship_confirm_impl` | L363 的 `issue_txns` 作为第 3 参传入 `_register_shipment_serials`；在途分支同样传 | — |
| T-02 | 同文件 L1301-1320 | 签名加 `txns=None`，原样下传 `register_shipment` | T-01 |
| T-03 | [serial_number_service.py](file:///d:/filework/excel-to-diagram/meta/services/serial_number_service.py#L574-L691) `register_shipment` / `_register_shipment_line` | 透传 `txns`；`line_id` 无值时用 `_find_inv_tx('shipment:%s:ship' % shipment_id, line_id)` 兜底；L676-685 写入真实 id | T-02 |
| T-04 | 同文件 `reverse_serial_event` L749-753 | 事件存在但 `inventory_transaction_id` 为 NULL ⇒ `SERIAL_REVERSE_TXN_MISSING` | — |
| T-05 | [reversal_primitives.py](file:///d:/filework/excel-to-diagram/meta/core/reversal_primitives.py#L132-L143) `serial_reverse_by_txn` | 删除 `except Exception` 吞没，收集失败 id 后统一抛错（GAP-12） | T-04 |
| T-06 | 测试 | 新建 `test_serial_ship_inv_tx_link.py`（6 例）；`test_shipment_reverse.py` +3 序列断言 | T-01..05 |

**C2 / M1 发运门禁（P0，迁移 v418）**

| ID | 文件 / 位置 | 改动 | 依赖 |
|---|---|---|---|
| T-07 | serial_number_service.py 新增 `_param()` | 包装 `read_parameter`，dims=`{'org_id': org_id}`，默认值见 §5.3 | T-06 |
| T-08 | `meta/migrations/v418__serial_control_params_seed.py` | 种子 4 参数（block/0/0/warn），幂等 `[SKIP]` | T-07 |
| T-09 | serial_number_service.py `_precheck_line` L339-368 | 实现 R1–R4，错误累计；`precheck_shipment` 保持 `-> None` | T-07 |
| T-10 | 同文件 L131 | `OUTBOUND_ALLOWED` 拆 `SHIP_ALLOWED` / `ISSUE_ALLOWED` | T-07 |
| T-11 | 同文件 `_register_shipment_line` L651-668 | 状态校验改 `SHIP_ALLOWED`（参数可放行 `issued`） | T-10 |
| T-12 | 同文件 `_resolve_batch_id` L2046-2053 | 删除，改 `BatchWriteService.resolve(item_id, org_id, lot_no)` | T-09 |
| T-13 | 测试 | `test_serial_shipment_gate.py`（8 例）+ `test_serial_control_param_seed.py`（2 例） | T-08..12 |

**C3 / M3+M4 退货与收货红冲（P1，无迁移）**

| ID | 文件 / 位置 | 改动 | 依赖 |
|---|---|---|---|
| T-14 | [serial_number.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/serial_number.yaml#L665-L748) rules | 加 `shipped→returned`、`shipped→in_stores` 两条 `state_transition`（`enabled:false`） | — |
| T-15 | serial_number_service.py `return_serial` L888-891 | 接受 `shipped`；写 `return` 事件并绑定入库 txn | T-14 |
| T-16 | 同文件新增 `register_sales_return` | 复用 `_register_shipment_line` 的编号写入，校验原发运 link | T-15 |
| T-17 | shipment_service.py L398-405 | `is_return` 分支改为调用 `register_sales_return(delivery_id, issue_txns)`，不再跳过 | T-16 |
| T-18 | 同文件/服务 | 新增 `serial_return_validate_mode`（warn）校验：号不在原发运 ⇒ warn/block | T-16 |
| T-19 | [receipt.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/receipt.yaml#L765-L830) faces | 加 `serial` 面：`primitive: serial_reverse_by_txn`、`txn_ids: "{inventory.source_txn_ids}"`、`on_missing: skip`；`enabled_when` 排除 work_order（沿用 serial_completion） | T-05 |
| T-20 | serial_number_service.py `reverse_serial_event` | 补 `receive` 分支：`usage_to='defined'`，清库位/批次；非 `in_stores` 阻断 | T-19 |
| T-21 | 测试 | `test_serial_return_flow.py`（5 例）、`test_receipt_reversal_serial.py`（4 例） | T-17..20 |

**C4 / M5 统一写入口（P1/P2，迁移 v419）**

| ID | 文件 / 位置 | 改动 | 依赖 |
|---|---|---|---|
| T-22 | `meta/migrations/v419__serial_txn_unique_anchor.py` | 先去重再建 `uq_serial_txn_anchor`；保留最早行 | T-06 |
| T-23 | serial_number_service.py `create_serial` L187-188 | 新增 `create_or_get`（IntegrityError → `SERIAL_DUPLICATE`） | T-22 |
| T-24 | production_reporting_service.py `_ensure_serial` L761-783；receipt/serial_mixin.py `_resolve_serial_id` L19 | 改调 `create_or_get` | T-23 |
| T-25 | handling_unit_service.py `_restore_shipped_tree` L1098-1133 | 改调新增的 `SerialNumberService.restore_to_stores()`，删除手写 UPDATE + 手写 `adjust` 事件 | T-26 |
| T-26 | serial_number_service.py 新增 `_apply_status` | 统一状态/库位写入；新增代码必须走它（存量 20 余处分批替换） | — |
| T-27 | 同文件新增 `normalize_serial_no` | 建档 / 录号 / 退货 3 个入口调用（GAP-15） | — |
| T-28 | 同文件新增 `rebuild_projection` / `verify_projection` | 事件重放只读校验 + 修复（GAP-16） | T-26 |
| T-29 | 测试 | `test_serial_write_ssot.py`（8 例：幂等、并发、HU 委托、规范化、重建、对账、缺锚点、回滚） | T-22..28 |

**C5 / M6 策略分层 + 效期（P1，迁移 v420）**

| ID | 文件 / 位置 | 改动 | 依赖 |
|---|---|---|---|
| T-30 | `meta/migrations/v420__serial_capture_policy.py` | 加 3 列 + 按旧开关回填（§7 M6） | T-29 |
| T-31 | [items.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/items.yaml#L671-L711) | 声明 `serial_capture_point` / `serial_enforcement_level`，旧三布尔标注派生 | T-30 |
| T-32 | serial_number_service.py 新增 `is_serial_required` | 唯一判定；替换 5 个主入口（收货 mixin 3、发运 5、生产 5、任务 3、领用 2）的直读，剩余杂项同批清理 | T-31 |
| T-33 | 同文件 `_precheck_line` | 加 R6 效期校验 + D8 批次回退（只读，不写回） | T-32 |
| T-34 | 测试 | `test_serial_capture_policy.py`（8 例）+ 迁移回填断言（3 例） | T-30..33 |

**批次 DoD**

| 批次 | 完成定义 |
|---|---|
| C1 | 发运登记落真实 `inventory_transaction_id`；缺锚点冲销返回错误码；`test_shipment_reverse.py` + 新文件全绿 |
| C2 | 零号发运默认阻断；库位/批次/状态四类拒绝均发生在过账前；参数种子可重复执行 |
| C3 | 退货交货写 `returned` + `return` 事件；收货红冲后序列回 `defined`、可重新收货 |
| C4 | 并发建档仅 1 行；HU 反冲后投影 = 事件末态；篡改投影可被 `verify_projection` 捕获 |
| 跨批 | 任一 `serial_numbers` 直写 `UPDATE` 不得出现在 C4 之后新增代码中（grep 校验） |
| C5 | 迁移回填正确；`is_serial_required` 与旧布尔派生一致；过期序列严格模式下不可发运 |

**顺序约束（不可并行）**

1. T-04 → T-05 必须在前（否则测试观察不到静默失败）。
2. T-07 → T-08 必须先于 T-09/T-11 的灰度验证（无种子则参数读取回落默认值，测试会掩盖）。
3. T-12 依赖批次域 `BatchWriteService.resolve` 已在 main（已存在）。
4. T-26 只要求**新增代码**走 `_apply_status`；存量替换放 C4 尾部，避免大 diff 与回归面失控。
5. T-32 先接入 5 个主入口，剩余直读在同批收尾；不得跨批遗留新旧混判。

---

## 8. 测试矩阵

| 文件 | 类型 | 新增/修改 | 覆盖 |
|---|---|---|---|
| `meta/tests/service/test_shipment_reverse.py` | 集成 | +3 断言 | M0 |
| `meta/tests/service/test_serial_ship_inv_tx_link.py` | 新增 | 6 | M0 |
| `meta/tests/service/test_serial_shipment_gate.py` | 新增 | 8 | M1 |
| `meta/tests/service/test_serial_control_param_seed.py` | 新增 | 2 | M1 |
| `meta/tests/service/test_serial_return_flow.py` | 新增 | 5 | M3 |
| `meta/tests/service/test_receipt_reversal_serial.py` | 新增 | 4 | M4 |
| `meta/tests/service/test_serial_write_ssot.py` | 新增 | 8 | M5 |
| `meta/tests/service/test_serial_number_migration.py` | 修改 | +3 | M6 |
| `meta/tests/service/test_serial_capture_policy.py` | 新增 | 8 | M6 |

回归基线（0 失败）：`test_shipment_service.py`、`test_shipment_guard.py`、`test_receipt_bridge.py`、`test_receipt_reversal.py`、`test_serial_tracking_posting.py`、`test_serial_transfer_posting.py`、`test_serial_adjustment_count_posting.py`、`test_work_order_production.py`、`test_batch_eligibility_ssot.py`。

---

## 9. 发布顺序与回滚

| 顺序 | 里程碑 | 风险 | 回滚 |
|---|---|---|---|
| 1 | M0 | 低（只补锚点，无行为收紧） | 回滚代码即可；已写入的 txn id 无需清理 |
| 2 | M1 | 中（新增门禁） | 参数置 `serial_blank_issue_mode=warn` + 关 `serial_strict_location` 即可软化；代码回滚保留参数 |
| 3 | M3 / M4 | 中（退货/红冲链路） | 参数 `serial_return_validate_mode=warn`；红冲面 `on_missing: skip` |
| 4 | M5 / M6 | 中（迁移 + 新校验） | SQLite 无自动回滚，迁移前备份 DB；`v419` 索引可 `DROP INDEX` 前向修复；`v420` 列可置 `serial_strict_expiry=0` 回退；`v418` 仅插参数行，可删行回退 |

**发布约束**：M0 与 M1 可合并提交；`v418`/`v419`/`v420` 三个迁移必须分别独立提交，且提交前跑全量 `test.py --all` + `--failed` 确认。

---

## 10. 风险与开放问题

| # | 问题 | 影响 | 建议 |
|---|---|---|---|
| Q1 | 零号发运默认强度 | 存量脏数据可能立刻暴露 | **已定：默认 `block`**（用户 2026-12-01 确认）；保留 `warn` / `allow` 作为降级口 |
| Q2 | 退货是否允许"退一个从未发运的号" | 保修/换新场景可能需要 | 默认 `warn`，`block` 由租户开启 |
| Q3 | `issued` 禁发是否会打断现有流程 | 若存在"先领用后退回销售"的临时流程会受影响 | 提供 `serial_allow_issued_outbound` 逃生口 |
| Q4 | 锁号（M2）是否值得做 | 现状的重复占用只在发运时暴露 | **已定：本轮不做**，移入 backlog；出现实际串号投诉再立项 |
| Q5 | 单件效期是否对本项目必要 | 依赖目标行业 | **已定：升 P1 本轮启用**；`serial_strict_expiry` 默认 `0`，按租户开启 |
| Q6 | EPCIS/UDI 是否纳入路线图 | 出口合规客户会问 | 留 backlog，不在本 spec 承诺 |
| Q7 | 序列号规范化是否忽略大小写 | 客户扫码头可能大小写不一，`ABC123` / `abc123` 会各建一档 | 默认保持大小写敏感（仅 trim + 全角转半角）；若客户确认可加 `serial_case_insensitive=1` 走唯一索引归一列 |

---

## 11. 附录：头部产品对照（调研结论）

| 能力 | SAP EWM | Oracle WMS/Inventory | D365 SCM | 我们（目标） |
|---|---|---|---|---|
| 强制层级 | 单据 / 仓库号 / 库存管理三档 | 序列化控制 + 生成时点按业务类型 | Capture = None/Picking/Packing | M6 两字段 |
| 发运前齐号 | 库存管理层每次任务必录 | 号不齐不能进 staging | 号多于数量不能过账 | M1 R1/R2 |
| 拣货锁号 | 库存层强制关联 | required serial / 预留钉号 | 拣货采集即绑定 | backlog（本轮不做） |
| 冲销 | 过账冲销回滚序列 | temp 表 + 事务锚点 | 整行冲销，反向号免重录 | M0 + M4 |
| 退货校验 | 退货交货可带序列 | RMA Validate Lots/Serials | POS 序列校验（告警） | M3（warn/block） |
| 单件效期 | 批次效期为主 | 批次效期为主 | BC item tracking line 到期日 + 严格过账 | M6（P1，本轮） |
| 谱系/聚合 | 设备/IBASE | 组件谱系 | Tracked Components 正反追溯 | backlog（EPCIS） |

来源：
- [SAP EWM 三档序列化强制（SERKEM）](https://www.serkem.de/sap-ewm-lagernummernunabhaengige-serialnummernprofile-definieren/)
- [Oracle WMS：按指定序列号分配与拣货](https://docs.oracle.com/en/cloud/saas/warehouse-management/26c/owmol/allocate-and-pick-specific-serial-numbers-on-an-order.html)
- [Oracle Shipping：拣货确认与序列号录入](https://docs.oracle.com/cd/E18727_01/doc.121/e13431/T414830T414840.htm)
- [Oracle 25D：RMA 收货批/序列须与原发运一致](http://docs.oracle.com/en/cloud/saas/readiness/scm/25d/inv25d/25D-inventory-wn-f39925.htm)
- [Dynamics 365：序列号采集点](https://learn.microsoft.com/en-us/dynamics365/supply-chain/warehousing/serial-number-capturing)
- [Dynamics 365：序列化物料销售与包装单更正](https://learn.microsoft.com/en-us/dynamics365/supply-chain/sales-marketing/register-serial-numbers-sales-process)
- [Business Central：单件到期日与严格过账](https://learn.microsoft.com/ar-sa/Dynamics365/business-central/inventory-how-setup-item-tracking)
- [GS1 EPCIS 实施指南](https://www.gs1.org/zh/standards/epcis-and-cbv-implementation-guideline/121)