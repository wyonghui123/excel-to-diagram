# 销售退货订单任务清单（spec v1.0）

> 对应：`docs/specs/spec-sales-return-order-2026-11-19.md` v1.0
> 范围：`d:\filework\w12w14-worktree`，不触碰主工作树。

## T1 新建 `sales_order.create_return` 建单模块

- [x] 新建 `meta/services/sales_order_return_actions.py`
  - [x] `create_sales_return_handler(params, ctx=None)`：事务外取号 `SO_RET` → 事务内建头/行/计划行 → `recompute_order`
  - [x] `_load_source_order`：原单存在、`status ∈ {confirmed, closed}`、类别 `!= return`（R-RET-4/5）
  - [x] `_resolve_type_id`：`RE` / `RET`，缺失 `RETURN_TYPE_MISSING`
  - [x] `_build_return_line`：复制 item/uom/tax；分摊额按 qty 比例翻转符号；净额/税额走 `compute_line_amounts(sign=-1)`
  - [x] 退货原因：行级必填，`params.return_reason` 作缺省（D7）
  - [x] `price_override=false` 时忽略入参 `unit_price`；`true` 时记审计 WARNING
  - [x] R-RET-8 累计量交给守卫，不重算（D6）
- [x] 计划行：`schedule_kind='delivery'`、`status='confirmed'`、`promised_qty=qty`、`plant_location_id` 复制（D5）

## T2 注册 action

- [x] `meta/services/bo_action_registrations.py` 注册 `sales_order.create_return`，`permission_required='sales_order:create'`（D1）
- [x] 不新增权限行、不加迁移

## T3 启用 `return_delivery` 契约

- [x] `meta/seeds/reverse_policy.yaml`：补 `doc_type: sales_return` / `source_doc_type: sales_return_order` / `txn_type: RETURN_IN`，`enabled: true`
- [x] `return_order` 保持 `enabled: false`，补注释「订单段无库存事务，需 `posting: none` 语义」
- [x] 文件头注释同步为「装配 return_receipt + return_delivery」

## T4 `shipment_service` 契约驱动

- [x] 新增 `_return_delivery_contract()`：`resolve_reverse_contract('shipment_line', 'sales_return')`
- [x] `_is_return_shipment()`：类别一致性保留；退货类别但契约未启用 → `RV_CONTRACT_DISABLED`
- [x] 过账 txn_type / direction / edge.rule 取契约字段，常量仅兜底
- [x] 不新增 `document_category` 实例分支

## T5 测试

- [x] 新建 `meta/tests/test_sales_return_order.py`（假 ds + monkeypatch `bo_framework.execute`）
  - [x] 价格复制与 `price_override` 语义
  - [x] 折扣正 / 附加费负、净额/税额/含税额
  - [x] 计划行字段完整
  - [x] 退货原因缺失拒绝、原单类型 return 拒绝、物料不一致拒绝
- [x] `meta/tests/test_shipment_return_doc_flow.py` 补契约关闭用例
- [x] `meta/tests/test_purchase_return_contract.py` 补 `return_delivery` lint / resolve 断言

## T6 回归并提交

- [x] `python d:\filework\test.py --root d:\filework\w12w14-worktree --file meta/tests/test_sales_return_order.py`
- [x] `python d:\filework\test.py --root d:\filework\w12w14-worktree --file meta/tests/test_shipment_return_doc_flow.py`
- [x] `python d:\filework\test.py --root d:\filework\w12w14-worktree --file meta/tests/test_purchase_return_contract.py`
- [x] `python d:\filework\test.py --root d:\filework\w12w14-worktree --file meta/tests/test_sales_return_receipt.py`
- [x] `python d:\filework\test.py --root d:\filework\w12w14-worktree --file meta/tests/test_sales_order_guard.py`
- [x] `python d:\filework\test.py --root d:\filework\w12w14-worktree --file meta/tests/test_sales_order_header_discount.py`
- [x] worktree 内提交，`git log --oneline -1` 验证
