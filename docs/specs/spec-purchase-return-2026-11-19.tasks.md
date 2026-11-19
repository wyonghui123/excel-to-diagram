# 采购退货 Step 2 任务清单（契约启用 + 旧路径退役）

依据: [spec-purchase-return-2026-11-19.md](./spec-purchase-return-2026-11-19.md) §6.2 / §10.2
状态: 已完成（2026-11-19）

## 决策

1. **写路径只走 `resolve_reverse_contract`**：不新增
   `if source_doc_type == 'purchase_order'` / `if document_category == 'return'` 分支。
   「契约已登记但 `enabled=false`」由解析器区分「未登记」，服务层抛
   `RV_CONTRACT_DISABLED`。
2. **计划行允许挂载**：采购退货行可同时带 `source_line_id`（蓝字到货行）与
   `schedule_id`（退货 PO 计划行）；`schedule_id` 必须属于本单来源退货 PO。
   这样 R-RV-22 的 `recompute_schedule_returned` 与红冲恢复才有效。
3. **旧 VENDOR_RETURN 执行路径退役**：删除 `post` / `_validate_line` 的
   `is_return` 分支、`_assert_return_limit`、`RETURN_TXN_TYPE` /
   `RETURN_EDGE_RULE` 常量；**红字冲销（red）逻辑保留**。
   单据类型种子 `VENDOR_RETURN` 保留（`document_category='return'` 是
   `purchase_return` 的判别来源）。
4. **`origin_receipt_id → origin_delivery_id`**：已实施。v305 迁移重命名旧列
   （两列并存时先把旧值搬到新列再删除旧列），schema / 代码 / 测试同步。

## 任务

### [x] T1 契约启用
- 文件: `meta/seeds/reverse_policy.yaml`
- 变更: `purchase_return.enabled: false → true`；更新文件头与实例上方的注释
  （改为「统一交付 Step 2 已启用」）。
- 文件: `docs/specs/spec-purchase-return-2026-11-19.md`
- 变更: §6.2 过渡态注明 Step 2 已启用；§10.2 第 3 项状态改为已接入、
  第 4 项注明暂缓原因。
- 验收: `resolve_reverse_contract('delivery_line', 'purchase_return')` 返回实例；
  `lint_reverse_policies()` 为空。

### [x] T2 解析器区分「禁用」
- 文件: `meta/services/reverse_policy_service.py`
- 变更: `resolve_reverse_contract(bo, source_doc_type, enabled_only=True)`；
  `enabled_only=False` 时忽略 `enabled` 过滤（其余匹配规则不变）。
- 兼容: 现有调用不传第三参，行为不变。

### [x] T3 建单/过账守卫
- 文件: `meta/services/receipt_service.py`
- `prepare_header`：先取 `delivery_doc_type = self._delivery_doc_type(header)`，
  解析启用契约；无启用契约但存在同键禁用契约时抛
  `ReceiptError('该单据类型对应的逆向契约未启用', field_name='document_type_id',
  rule='RV_CONTRACT_DISABLED')`。
- 新增私有 `_reverse_contract_disabled(source_type, doc_type)`（内部用
  `enabled_only=False`）。
- `post`：契约分支之外增加同一守卫（兼容历史草稿）；删除
  `is_return = category == DOC_CATEGORY_RETURN` 及全部退货分支
  （`_assert_return_limit` / `_precheck_receipt_return_serials` /
  `RETURN_TXN_TYPE` / `RETURN_EDGE_RULE` / `recompute_schedule_returned` 调用）。
  标准路径保持 `RCV_PO` + `INBOUND_EDGE_RULE`。
- `_validate_line`：删除 `is_return` 参数及 `RC_RETURN_REJECTED_NOT_ALLOWED` 分支。
- 删除 `_assert_return_limit`；删除常量 `RETURN_TXN_TYPE` / `RETURN_EDGE_RULE`。
- 保留 `recompute_schedule_returned`（契约投影仍调用）。

### [x] T4 逆向行允许计划行
- 文件: `meta/services/receipt_service.py`
- `_validate_reverse_delivery_line`：
  - 删除无条件拒绝 `schedule_id` 的分支；
  - 若行带 `schedule_id`：`_load_schedule` 必须存在、`schedule.order_id` 必须
    等于 `header.source_doc_id`，否则 `RC_SCHEDULE_INVALID`；
  - 写入 `line['order_id'] = schedule.order_id`、
    `line['order_line_id'] = schedule.line_id`（缺省时）。
- `_normalized_reverse_delivery_payload`：`schedule_id` / `order_id` /
  `order_line_id` 透传行值，不再固定 `None`。
- 验收: 退货过账后 `purchase_order_schedules.returned_qty` = 本单净退货量；
  红冲后回到 0。

### [x] T5 Action 契约分支
- 文件: `meta/services/receipt_actions.py` `create_vendor_return_handler`
- 变更: 契约分支行 payload 增加 `schedule_id`（来自 `created['lines']`），
  与 `source_line_id` 同时传；删除不可达的 `/` 旧分支与
  `_write_schedule_edges` 调用。

### [x] T6 测试改写
- 文件: `meta/tests/test_purchase_return.py`（改为契约语义）
  - 原到货用 `deliveries` + `delivery_lines`（蓝字 inbound posted）；
  - 退货单头 `document_type_id=VENDOR_RETURN`、`source_doc_id=退货 PO`；
  - 行 `{source_line_id, schedule_id, qty_received}`；
  - 覆盖：出库过账（`RETURN_TO_VENDOR` / out / `delivery_line_to_return_out_txn`）、
    类别不一致 `RC_CATEGORY_MISMATCH`、拒收 `RC_RETURN_REJECTED_NOT_ALLOWED`、
    超量 `RV_RETURN_OVER_LIMIT`、`returned_qty` 投影、红冲恢复、原 PO 不重开、
    审批类别、序列号出库事件与红冲、规则字段存在性。
- 文件: `meta/tests/test_purchase_return_write_path.py`
  - 默认用真实种子（删除各用例的 `_enable_contract`）；
  - 保留 1 个 `monkeypatch` 用例：把 `purchase_return` 置 false，
    断言建单被拒 `RV_CONTRACT_DISABLED`；
  - 新增/保留计划行透传与 `returned_qty` 断言。

### [x] T8 退货锚点改名（原暂缓项）
- 文件: `meta/schemas/purchase_order.yaml`、`meta/schemas/generated_schema.sql`
- 变更: `origin_receipt_id` → `origin_delivery_id`，关联目标 `delivery`。
- 文件: `meta/migrations/v305__purchase_return_origin_delivery.py`
- 变更: 幂等 `migrate / verify / rollback`；旧列 RENAME，双列并存时合并后
  `DROP COLUMN`，列缺失时补列。
- 文件: `meta/services/receipt_actions.py`、`meta/services/receipt_service.py`
- 变更: 建退货单写 `origin_delivery_id`；`_load_order` 读新列。
- 测试: 新增 `meta/tests/migrations/test_v305_purchase_return_origin_delivery.py`；
  替身与采购退货用例同步改名。

### [x] T7 回归
命令统一为
`python d:\filework\test.py --root d:\filework\w12w14-worktree --file meta/tests/<file>.py`
至少覆盖：
`test_purchase_return.py`、`test_purchase_return_write_path.py`、
`test_purchase_return_contract.py`、`test_sales_return_receipt.py`、
`test_receipt_service.py`、`test_shipment_return_doc_flow.py`、
`test_schema_single_source.py`。
全绿后 worktree 内提交（不触碰 `d:\filework\excel-to-diagram`）。

## 完成标准
- `purchase_return` 契约 `enabled=true` 且 lint 通过；
- 建单 / 过账 / 红冲全部由契约字段驱动，服务层无采购退货实例分支；
- 旧 `RETURN_TO_VENDOR` 硬编码路径、`_assert_return_limit` 已删除；
- 上列 7 组测试全绿；
- `origin_receipt_id` 改名已由 v305 完成，schema / 代码 / 测试同步。
