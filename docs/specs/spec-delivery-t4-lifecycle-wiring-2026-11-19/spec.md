# T4 三服务接入交付生命周期派生（spec）

> 依据：`docs/specs/spec-unified-delivery-2026-11-18.md` §12 / §14 T4
> 前置：T3 `meta/core/delivery/lifecycle.py`（derived 派生 + 迁移校验）已提交（210dfd9a）
> 目标：`shipment_service` / `receipt_service` / `transfer_shipment_service` 改为
> 「写里程碑时间戳 → `derive_status` 派生状态 → 条件 UPDATE」，业务分支不再比较旧状态字符串。

## 1. 事实源与派生

- 物理表：`deliveries`（CHECK 仅允许 draft/released/shipped/arrived/posted/closed/reversed/cancelled）。
- 旧状态 `staged` / `delivered` **只存在于兼容视图映射**：
  - `shipments`：`released + staged_at` → `staged`；`arrived` → `delivered`（v302 已有）。
  - `receipts`：`internal_transfer + arrival` 的 `arrived` → `posted`（本任务补）。
  - `transfer_shipments`：`internal_transfer + departure` 的 `shipped` → `posted`（本任务补）。
- 类型配置来自 `type_definitions`（`document_type_id`，缺失时按 `deliveries.doc_type = code`），
  经 `DeliveryTypeConfig.from_row` 解析 `milestone_flow`。

## 2. 共用写入口（`meta/core/delivery/lifecycle.py` 追加）

```python
delivery_facts(ds, delivery_id) -> Optional[dict]      # 物理 deliveries 行（含时间戳/方向/单类型）
load_type_config(ds, document_type_id=None, doc_type=None) -> DeliveryTypeConfig
advance_milestone(ds, delivery_id, fields, *, cfg=None, lines=None,
                  allowed_from=None) -> str
```

`advance_milestone` 契约（§12.4）：
1. 读物理事实；`allowed_from` 非空且当前物理 `status` 不在其中 → `DLV_STATE_INVALID`；
2. `merged = facts ∪ fields`，`new_status = derive_status(merged, cfg, lines)`；
3. 单条条件 UPDATE：`SET <fields>, status=new_status, updated_at=now WHERE id=? AND status=facts.status`；
4. `rowcount=0`（视图/并发）→ 回查目标时间戳：已达成返回派生值（幂等），否则 `DLV_STATE_INVALID`。

## 3. 服务改造

### 3.1 shipment_service
| 动作 | 时间戳 | 允许来源（物理状态） |
|---|---|---|
| `release` | `released_at=now` | `draft` |
| `stage` | `staged_at=now` | `released` |
| `ship_confirm` | `shipped_at=actual_ship_date` | `released`（要求 `staged_at` 非空） |
| `receive` | `arrived_at`、`pod_ref`、`pod_received_at` | `shipped` |
| `cancel` | `cancelled_at=now` | `draft/released`（要求 `staged_at` 为空） |
| `reverse` | 由 `reversal_orchestrator` 写 `reversed_at` | `shipped/arrived` |

幂等：`shipped_at` / `arrived_at` / `reversed_at` 已存在时按旧语义返回 `idempotent`。
行级状态（`shipment_lines.status`）保持旧值（shipped/delivered/cancelled），不在 T4 收敛。
返回体 `status` 改为回查 `shipments` 视图（旧字符串只从视图来）。

### 3.2 receipt_service
- `_mark_header_posted`：写 `arrived_at`（缺省 `planned_date`）、`posted_at`，
  按 `direction` 写 `posted_in_at` / `posted_out_at`，状态经 `derive_status` 派生。
- `post` / `cancel` / `reverse` 的准入判断改读物理时间戳（`posted_at` / `cancelled_at`），
  删除 `header['status']` 旧值分支；行级 `posted` 保持不变。

### 3.3 transfer_shipment_service
- `post`：写 `shipped_at=COALESCE(shipped_at, planned_date)` + `posted_out_at=now`，
  派生（internal flow `shipped→arrived`）为 `shipped`；返回体状态回查 `transfer_shipments` 视图。
- `cancel`：写 `cancelled_at=now`，派生 `cancelled`。

## 4. 迁移 `v305__delivery_compat_view_lifecycle.py`

- 重建 `shipments` / `receipts` / `transfer_shipments` 视图：
  保留原列序，末尾追加 `direction, released_at, staged_at, shipped_at, arrived_at,
  posted_at, posted_out_at, posted_in_at, closed_at, cancelled_at, pod_received_at, asn_no, doc_type`；
- `receipts` 追加 CASE：`internal_transfer + arrival + arrived → posted`；
- `transfer_shipments` 追加 CASE：`internal_transfer + departure + shipped → posted`；
- 原样重建 `shipments` 视图上的 6 个 INSTEAD OF 触发器（复用 v302 模板）；
- 幂等：已是目标定义则 SKIP；verify 检查视图列与触发器存在。

## 5. 验收

- `test_delivery_lifecycle`、`test_shipment_service`、`test_shipment_return_doc_flow`、
  `test_shipment_issue_doc_flow`、`test_shipment_reverse`、`test_shipment_single_fact`、
  `test_receipt_service`、`test_receipt_schema`、`test_transfer_order_receipt_bridge`、
  `test_transfer_order_tbd`、`test_inventory_transfer_bridge` 全绿；
- 三个服务内不再出现 `'staged'` / `'delivered'` 作为状态分支（仅视图映射与行级状态除外）；
- `python scripts/sync_schema.py --check --against db` 无漂移。
