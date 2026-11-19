# 实施任务：销售退货收货复用 receipt（v304）

> 规格真源：`docs/specs/spec-sales-return-receipt-2026-11-18.md`（v1.1）
> 状态：待批准后执行
> 约定：只改下列文件；不新增 BO；不改 `document_category` 枚举；不实现红字收敛。

---

## [x] T1. 迁移 v304

**文件**：`meta/migrations/v304__sales_return_receipt.py`（新建）

常量与内容：

| 项 | 值 |
|---|---|
| `TYPE` | `('RCV_SALES_RETURN', '销售退货收货', 'receipt', 'header', 'standard', '销售退货收货单类型（来源 sales_return，方向由 reverse_policy 声明）')` |
| `SEQ` | `('SRR', '销售退货收货编号', 'SRR-{DATE:yyyymm}-{SEQ:6}', 'receipt_date', 1, 'error', '销售退货收货取号，按月复位')` |
| `PARAM` | `('sales_return_receipt_mode', '销售退货收货模式', 'string', 'shipment', 'shipment=发运确认即入库（现状）；receipt=仓库收货单入库')` |
| 列 | `sales_order_lines.return_reason TEXT NULL` |

实现要求（照 `v186` / `v303` 模板）：

- `migrate(db_path, skip_backup=False) -> bool`：先查后插；`type_definitions` 插入后把 `number_sequence_id` 绑定到 `SRR`；`control_parameter_defs` 已存在时只更新 `default_value` 不强改运行值；`ALTER TABLE sales_order_lines ADD COLUMN return_reason TEXT` 前查 `PRAGMA table_info`。
- `verify(db_path)` 断言 5 项：类型存在且 `document_category='standard'`；序列 `SRR` 存在；参数存在且默认值 `shipment`；`return_reason` 列存在；`receipt` 来源枚举文件 `meta/schemas/receipt.yaml` 仍含 `sales_return`。
- 回滚：参数默认值改回 `shipment`；无单据引用时删类型与序列；`return_reason` 只 `UPDATE ... SET return_reason=NULL`，不删列。
- 不修改 `shipment_line_to_return_in_txn` 规则状态。

---

## [x] T2. 契约种子与解析器

**文件**：`meta/seeds/reverse_policy.yaml`（新建）、`meta/services/reverse_policy_service.py`（新建）

YAML 三个实例（`return_order` / `return_delivery` 仅登记 `enabled: false`）：

```yaml
contracts:
  - id: return_receipt
    mode: return
    role: return_receipt
    bo: receipt
    line_bo: receipt_line
    source_doc_type: sales_return
    direction: inbound
    txn_type: RETURN_IN
    reference: {required: true, header_field: source_doc_id, line_field: source_line_id}
    limit: {source: shipment_line.qty}
    posting: independent
    numbering: own
    idempotency: repeatable
    edge: {kind: normal, rule: receipt_line_to_inventory_txn}
    single_source: true
    consistency: [item_id, uom_id]
    projections: {exclude: [recompute_purchase_fulfillment, recompute_schedule_returned]}
    reason: {field: sales_order_line.return_reason, required_when: "document_category=return"}
    enabled: true
```

服务 API：

```python
load_reverse_policies() -> list[dict]          # 模块级缓存
resolve_reverse_contract(bo: str, source_doc_type: str) -> Optional[dict]
lint_reverse_policies(policies=None) -> list[str]
reset_reverse_policy_cache() -> None
```

- 路径：`Path(__file__).resolve().parents[1] / 'seeds' / 'reverse_policy.yaml'`。
- `resolve` 只返回 `enabled=True` 且 `line_bo == bo` 且 `source_doc_type == source` 的实例。
- lint 规则：`mode ∈ {return, reversal}`；`mode='return'` 时 `direction` / `posting` / `numbering` / `idempotency` / `edge.kind` 必填；`direction ∈ {inbound, outbound, reverse}`；`limit.source ∈ {reference_line.qty, posted_qty, invoiced_qty, received_qty, shipment_line.qty}`；`posting ∈ {independent, compensating}`；`enabled` 实例必须有 `source_doc_type`、`txn_type`、`edge.rule`；未知顶层键报错。

---

## [x] T3. 建单 / 行校验（R-RV-0 ~ 14）

**文件**：`meta/services/receipt_service.py`

1. 常量：`SOURCE_SALES_RETURN = 'sales_return'`；`REVERSE_MODE_PARAM = 'sales_return_receipt_mode'`；`REVERSE_LINE_MODE`。
2. `prepare_header`（L184）：在 `SOURCE_UNORDERED` 分支后、`SOURCE_SUPPORTED` 校验前插入：

```python
contract = resolve_reverse_contract('receipt_line', source_type)
if contract:
    return self.prepare_reverse_header(header, contract)
```

3. 新方法 `prepare_reverse_header(header, contract)`：
   - R-RV-0：`_sales_return_receipt_mode() != 'receipt'` → `ReceiptError(..., rule='RV_MODE_DISABLED')`；参数读取走 `ControlParameterResolver(self.ds).resolve(REVERSE_MODE_PARAM, {})`，异常回落 `'shipment'`。
   - `receipt_date` 必填（沿用 `RC_DATE_REQUIRED`）。
   - R-RV-1：`doc_type['document_category'] == 'standard'`，否则 `rule='RV_CATEGORY_INVALID'`。
   - R-RV-2：`_load_reverse_shipment(header['source_doc_id'])`；不存在 / `document_category != 'return'` / `status != 'posted'` → `rule='RV_SHIPMENT_INVALID'`。
   - R-RV-4：`_load_sales_order(shipment['order_id'])`，`received_from_party_id = order['ship_to_party_id']`（调用了传入值且不一致 → 拒绝）；`supplier_party_id = None`。
   - 默认值：`org_id` / `inventory_org_id` = `order['org_id']`；`deliver_to_location_id` = `shipment['ship_from_location_id']`；`source_doc_no` 快照 = `shipment['delivery_no']`。
   - 取号：`allocate_receipt_no(doc_type['id'], receipt_date)`。
   - 返回 `(header, order, doc_type)`。

4. `validate_new_line`（L1581）/ `update_line`（L1615）：在 `SOURCE_UNORDERED` 分支前插入：

```python
contract = resolve_reverse_contract('receipt_line', header.get('source_doc_type') or '')
if contract:
    return self._normalized_reverse_payload(
        self._validate_reverse_line(payload, header, doc_type, contract))
```

5. 新方法 `_validate_reverse_line(line, header, doc_type, contract, for_post=False)`：
   - R-RV-6：同一收货单内来源唯一（由抬头 `source_doc_type` 单值天然保证，行不新增来源字段；此处校验行未携带 `schedule_id` / 其它来源残留）。
   - `source_line_id` 必填；`_load_shipment_line(source_line_id)` 必须属于该 shipment。
   - R-RV-3：`item_id` / `uom_id` 与发运行一致（`consistency`）。
   - R-RV-8：发运行有 `lot_no` / `serial_no` 时，收货行必须一致（为空则自动继承；不一致拒绝，`rule='RV_LOT_MISMATCH'`）。
   - 数量：`qty_received > 0`；`0 <= qty_rejected <= qty_received`；`qty_rejected > 0` 时原因与处置必填（沿用 R-RC-3/4）。
   - R-RV-5：`_reverse_received_qty(source_line_id, exclude_line_id=line['id']) + qty_received <= shipment_line.qty`（`limit.source`）。
   - T7：`_has_return_in_txn(source_line_id)` 为真 → `rule='RV_ALREADY_POSTED'`。
   - 返回 `{'line': line, 'shipment_line': source_line, 'net': Decimal}`。

6. 新方法 `_normalized_reverse_payload(checked)`：`schedule_id=None`；`source_line_id` = 发运行 id；`order_id` = `shipment.order_id`；`order_line_id` = 发运行 `order_line_id`；其余数量 / 拒收 / 批次 / 序列原样。

7. 新读取方法：`_load_reverse_shipment`（`shipments` + `type_definitions.document_category`）、`_load_shipment_line`、`_load_sales_order`（`sales_orders`）、`_reverse_received_qty`（`receipt_lines` join `receipts`，`status IN ('draft','posted')`）、`_has_return_in_txn`（`inventory_transactions` 按 `source_doc_type='receipt'` + `source_line_id` 定位 `RETURN_IN`；同时兼容旧路径 `source_event_key LIKE 'shipment:%:return'` 的 `shipment_line` 事务）。

---

## [x] T4. 过账装配与发运分流

**文件**：`meta/services/receipt_service.py`、`meta/services/shipment_service.py`

1. `receipt_service.post`（L543）：在 `SOURCE_UNORDERED` 分支后插入：

```python
contract = resolve_reverse_contract('receipt_line', header.get('source_doc_type') or '')
if contract:
    return self._post_reverse_receipt(header, contract, actual_arrival_date)
```

2. 新方法 `_post_reverse_receipt`：
   - 状态必须 `draft`；无行拒绝；`doc_type.document_category == 'standard'`。
   - 逐行 `_validate_reverse_line(..., for_post=True)`。
   - `txns = self._post_receipt_inventory(header, checked, contract['txn_type'])`（方向固定 `in`）。
   - `self._write_receipt_inbound_edges(checked, txns, rule_id=contract['edge']['rule'])`。
   - 状态置 `posted`；**不**调用 `recompute_purchase_fulfillment` / `recompute_schedule_returned` / `_write_allocations` / `_apply_schedule_receipt`。
   - 返回 `{'id', 'status': 'posted', 'idempotent': False, 'order_ids': []}`。

3. `shipment_service`：
   - 新增 `_sales_return_receipt_mode()`：`ControlParameterResolver(self.ds).resolve('sales_return_receipt_mode', {})`，异常回落 `'shipment'`。
   - `confirm_ship`（L264-L269）：

```python
if is_return and self._sales_return_receipt_mode() == 'receipt':
    issue_txns, inventory_mode = {}, 'deferred'
else:
    issue_txns, inventory_mode = self._post_issue_inventory(header, lines, now, is_return=is_return)
    self._write_issue_edges(header, lines, now, issue_txns, is_return=is_return)
```

   - R-RV-13：`is_return` 且 `sales_order_lines` 存在 `return_reason` 列时，按 `order_id` 查所有未取消行；任一 `return_reason` 为空 → `ShipmentError(..., field_name='return_reason', rule='RV_REASON_REQUIRED')`。列不存在时跳过（旧库兼容）。

---

## [x] T5. Schema 声明

**文件**：`meta/schemas/sales_order_line.yaml`、`meta/schemas/generated_schema.sql`

- `sales_order_line.yaml` 在 `reference_line_id` 后新增：

```yaml
  - id: return_reason
    name: 退货原因
    type: string
    db_column: return_reason
    nullable: true
    max_length: 200
    description: 退货行原因（document_category=return 时必填，收货单头 reason_code 不覆盖）
    semantics:
      meaning: 退货原因
    ui:
      widget: input
```

- 执行 `python -m meta.tools.sync_schema --generate`（在 worktree 根），确认 `generated_schema.sql` 新增列。

---

## [x] T6. 测试与验证

**文件**：`meta/tests/test_sales_return_receipt.py`（新建）

覆盖 spec §8 T1-T13，至少实现：

1. `test_reverse_contract_lint_and_resolve`：lint 无错误；`resolve('receipt_line','sales_return')` 命中且 `enabled`；`resolve('receipt_line','purchase_order') is None`。
2. `test_reverse_receipt_post_writes_return_in`（T1）：建 shipment(return, posted) + 销售订单 → 收货单过账 → 库存事务类型 `RETURN_IN`、`source_doc_type='receipt'`、边规则 `receipt_line_to_inventory_txn`。
3. `test_reverse_receipt_over_receive`（T2）：超发运量 → `RV` 规则拒绝。
4. `test_reverse_receipt_mode_disabled`（T6）：参数 `shipment` → `RV_MODE_DISABLED`。
5. `test_shipment_return_deferred_in_receipt_mode`（T8）：参数 `receipt` → 发运确认无库存事务、无边、状态 `shipped`。
6. `test_return_reason_required_on_ship_confirm`（T11）：订单行原因为空 → `RV_REASON_REQUIRED`。
7. `test_reverse_receipt_already_posted_shipment_line`（T7）：已存在 `RETURN_IN` → `RV_ALREADY_POSTED`。

验证命令（铁律 L1，禁 pytest）：

```
python d:\filework\test.py --root d:\filework\w12w14-worktree --file meta/tests/test_sales_return_receipt.py
python d:\filework\test.py --root d:\filework\w12w14-worktree --file meta/tests/test_shipment_return_doc_flow.py
python d:\filework\test.py --root d:\filework\w12w14-worktree --file meta/tests/test_receipt_service.py
```

现有 `test_shipment_return_doc_flow.py` 的退货夹具需补 `sales_order_lines.return_reason` 值（否则 R-RV-13 会拦截）。

---

## 审批点

执行前需确认：① 本期只实现 `mode=return` 装配，`mode=reversal` 仅登记；② R-RV-13 对存量退货订单生效（空原因的发运确认会被拒）；③ 不改 `document_category` 枚举，前端按 `source_doc_type` 映射显示名。
