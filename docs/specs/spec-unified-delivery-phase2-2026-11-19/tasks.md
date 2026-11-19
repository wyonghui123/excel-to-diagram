# Tasks: 统一交付阶段二（M1 调拨发货单替换）

> 依据: `docs/specs/spec-unified-delivery-phase2-2026-11-19/spec.md`
> 执行铁律: 测试只走 `python d:\filework\test.py`（L1）；禁止双写；每阶段结束跑受影响测试。

## T1 迁移 v296（建模 + 旧表降级 + 配置位）

- [x] 1.1 新建 `meta/migrations/v296__delivery_unified_model.py`
  - `deliveries` / `delivery_lines` 建表（含 CHECK、UNIQUE、FK ON DELETE CASCADE）
  - 6 个索引
  - 安全阀：旧表存在且非空 → 抛错；空 → DROP TABLE 并建 `transfer_shipments` / `transfer_shipment_lines` 兼容视图
  - `type_definitions` 扩 6 列（判重 ALTER）
  - 种子 5 个 `scope_bo='delivery'` 类型（含 `milestone_flow` 与 5 个开关）
  - `DROP VIEW document_types` + 按新定义重建
  - `migrate` / `verify` / `rollback` / `downgrade`
- [x] 1.2 在 `meta/architecture.db` 执行 `python meta/migrations/v296__delivery_unified_model.py`
- [x] 1.3 `--verify` 通过；读库确认：两表、6 索引、两视图、5 类型、`document_types` 新列

验收：迁移连续执行两次均成功；`deliveries` 行数 0；两视图可 SELECT。

## T2 Schema YAML 改造

- [x] 2.1 `meta/schemas/delivery.yaml` / `delivery_line.yaml`（entity，物理表声明源，`skip_auto_menu: true`）
- [x] 2.2 `meta/schemas/internal_transfer_delivery.yaml` / `internal_transfer_delivery_line.yaml`（`is_view: true`，旧字段名 → 新列 `db_column`，默认值 `doc_type/direction/status`）
- [x] 2.3 `meta/schemas/transfer_shipment.yaml`：改 `object_type: view` + `view_definition` + `write_anchor: internal_transfer_delivery`；删 `indexes` 与 `cascade_delete`
- [x] 2.4 `meta/schemas/transfer_shipment_line.yaml`：同步改 `object_type: view` + `view_definition` + `write_anchor: internal_transfer_delivery_line`；删 `indexes`
- [x] 2.5 `meta/schemas/document_type.yaml`：视图定义与字段补 6 个配置列；`code` 的 `max_length` 放宽到 32、pattern 允许小写（种子 code 为小写语义值）

验收：`python d:\filework\test.py --single meta/tests/test_yaml_loader.py` 全绿；确认 loader 对 YAML 按文件名排序加载（`delivery*` 先于 `internal_transfer_delivery*`）。

## T3 服务替换（写入入口唯一）

- [x] 3.1 `TransferShipmentService` 常量与列清单改为 `deliveries` / `delivery_lines`（SQL alias 保持旧输出列名）
- [x] 3.2 `create`：头写 `deliveries`（doc_type/direction/order_no/from/to location/planned_date），行写 `delivery_lines`（order_line_id、item_id/uom_id 取调拨行、planned_qty）
- [x] 3.3 `post`：ship 成功后 `status='posted', shipped_at, posted_out_at`，条件 `doc_type='internal_transfer' AND status='draft'`
- [x] 3.4 `cancel`：置 `cancelled`，`release_target_edges` 用 `delivery_lines.id`
- [x] 3.5 `_load_header` / `_load_lines` 增加 `doc_type` 过滤

验收：`transfer_shipment_actions.py` 零改动；服务返回键不变。

## T4 测试基线同步

- [x] 4.1 `meta/tests/transfer_order_test_doubles.py`：旧两表 DDL 换为 `deliveries`/`delivery_lines` + 两张兼容视图
- [x] 4.2 检查 `test_transfer_order_tbd.py` 中直接查 `transfer_shipments` 的断言（视图已兼容，预期无需改）
- [x] 4.3 检查 `test_doc_flow_transfer_doc_rules.py` 查 `transfer_shipment_lines`（视图已兼容）

验收命令：

```
python d:\filework\test.py --single meta/tests/test_transfer_order_tbd.py
python d:\filework\test.py --single meta/tests/test_doc_flow_transfer_doc_rules.py
```

## T5 回归与取证

- [x] 5.1 `python d:\filework\test.py --single meta/tests/test_lifecycle_schema_contracts.py`
- [x] 5.2 `python d:\filework\test.py --single meta/tests/test_yaml_loader.py`
- [x] 5.3 全仓检索确认无 `INSERT INTO transfer_shipments` / `UPDATE transfer_shipments` 写入
- [x] 5.4 汇总：迁移 verify 输出、测试通过数、视图条数一致性

## T6 M2/M3（已实施）

- [x] 6.1 M2：v297 — receipts / receipt_lines 降级为兼容视图；deliveries 扩列（document_type_id / inventory_org_id / return_to），delivery_lines 扩列（order_id / project_task_id / source_line_id）；ReceiptService 直写 deliveries / delivery_lines；receipt 视图过滤 `internal_transfer + arrival`
- [x] 6.2 M3：v298 — shipments / shipment_lines 降级为兼容视图 + 6 个 INSTEAD OF 写穿透触发器；状态映射 `staged ⇄ released + staged_at`、`delivered ⇄ arrived`；ShipmentService 写视图经触发器落 deliveries / delivery_lines（lastrowid=0 时按业务键回查）
- [x] 6.3 POD 落地：`signature_ref → pod_ref`；签收（status=delivered）时写 `pod_received_at`；`shipment_delivery` 写锚显式映射 `pod_received_at`

## 依赖与顺序

T1 → T2 → T3 → T4 → T5；T6 待 M1 验收通过后再开。
