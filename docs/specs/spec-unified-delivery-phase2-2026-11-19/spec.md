# Spec: 统一交付对象 —— 阶段二实施（M1 调拨发货单替换）

> 版本: v1.0（2026-11-19）
> 上游设计: `docs/specs/spec-unified-delivery-2026-11-18.md`（v0.2）
> 阶段一产物（已落地）: `meta/migrations/v294__delivery_unified_view.py`、`meta/migrations/v295__delivery_ledger_menu.py`、`meta/schemas/delivery_ledger.yaml`
> 定位: 把阶段二的"逐对象替换"拆成 3 个里程碑（M1 调拨 → M2 收货 → M3 发货），本 spec 对 M1 给出可直接执行的决策，M2/M3 给出锁定原则与任务骨架。

---

## 1. 目标与非目标

### 1.1 本里程碑（M1）目标

1. 建立统一交付物理模型 `deliveries` / `delivery_lines`（字段见上游 §4.2 / §4.3）。
2. 把 `transfer_shipments` / `transfer_shipment_lines` 由物理表降级为**只读兼容视图**（数据源 `deliveries`，`doc_type='internal_transfer'`）。
3. `TransferShipmentService` 的公开方法签名、返回键、错误码**完全不变**，内部读写改为 `deliveries` / `delivery_lines`。
4. 通用 CRUD 页面能力不回归：`transfer_shipment` / `transfer_shipment_line` 视图面通过 `write_anchor` 转发到写锚对象（旧字段名 → 新列名映射）。
5. 扩展 `type_definitions` 的交付类型配置字段（`milestone_flow` + 5 个开关）并种子 5 个交付类型，供 M2/M3 消费。

### 1.2 非目标（M1 不做）

- 不改收货（`receipts`）与出站发货（`shipments`）的读写路径（M2/M3）。
- 不改前端页面；不新增 REST 路由。
- 不实现 POD/ASN 的流程行为（仅预留字段与配置位）。
- 不做历史数据搬迁（三张旧表已确认 0 行）。

---

## 2. 关键决策（Decision Log）

| # | 决策 | 理由 |
|---|---|---|
| D1 | 旧表**降级为视图**而非保留双表 | 现有读查询（含 v294 台账视图、测试、通用列表）零改动；写入只有 `deliveries` 一处，满足"禁双写" |
| D2 | `transfer_shipment` 保持对象 id 与字段名不变，`object_type` 改为 `view` | 旧接口签名不变；读走兼容视图 |
| D3 | 视图面写用 `write_anchor` 转发，锚对象用 `is_view: true`（逻辑视图，不生成 DDL），字段 id 沿用旧名、`db_column` 指向新列 | 复用平台既有 F1 write_anchor 机制，避免新增 REST |
| D4 | `deliveries.doc_type` 存小写语义值（`internal_transfer` 等），`type_definitions` 种子 code 直接用同名字符串 | 与阶段一 v294 / delivery_ledger 口径一致，避免二次改名 |
| D5 | `deliveries.status` 沿用旧调拨三态 `draft/posted/cancelled`（M1 只做等价替换） | "旧接口签名不变"包含返回值；里程碑语义统一在 M2/M3 推进 |
| D6 | `delivery_lines.item_id/uom_id` 物理列允许 NULL，由服务层保证填值 | 兼容旧 UI 行 CRUD 载荷（旧行表无 item/uom），服务路径始终写入订单行物料 |
| D7 | `delivery_lines.delivery_id` 外键 `ON DELETE CASCADE` | 视图面无法级联；删除头时由 DB 保证行清理 |
| D8 | 迁移号 `v296`（v293/v294/v295 已占用） | 避免版本冲突 |

---

## 3. 变更清单（精确到文件）

### 3.1 新增：`meta/migrations/v296__delivery_unified_model.py`

结构沿用 v193：`MIGRATION_NAME`、`migrate(db_path, skip_backup=False)`、`verify(db_path)`、`rollback(db_path)`、`downgrade = rollback`、`__main__` 支持 `--verify` / `--rollback`。

执行顺序（全程幂等）：

1. **建表** `deliveries`
   - 列：`id, delivery_no VARCHAR(40) NOT NULL UNIQUE, doc_type VARCHAR(32) NOT NULL, direction VARCHAR(10) NOT NULL, order_id, order_no VARCHAR(40), from_party_id, from_location_id, to_party_id, to_location_id, to_address_text VARCHAR(200), carrier_name VARCHAR(80), tracking_no VARCHAR(80), waybill_no VARCHAR(40), asn_no VARCHAR(40), title_transfer_point VARCHAR(16) NOT NULL DEFAULT 'departure', planned_date DATE, shipped_at DATETIME, arrived_at DATETIME, posted_at DATETIME, posted_out_at DATETIME, posted_in_at DATETIME, pod_ref VARCHAR(200), pod_received_at DATETIME, status VARCHAR(20) NOT NULL DEFAULT 'draft', org_id, purchase_org_id, project_id, source_doc_type VARCHAR(32), source_doc_id, source_doc_no VARCHAR(40), reversal_of_id, reversed_at DATETIME, reversal_reason VARCHAR(200), reason_code VARCHAR(32), received_by VARCHAR(40), linked_delivery_id, remark TEXT, created_at DATETIME DEFAULT CURRENT_TIMESTAMP, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP`
   - CHECK：`direction IN ('outbound','inbound','internal')`；`status IN ('draft','released','shipped','arrived','posted','closed','reversed','cancelled')`
2. **建表** `delivery_lines`
   - 列：`id, delivery_id INTEGER NOT NULL, line_no INTEGER NOT NULL, schedule_id, order_line_id, item_id, uom_id, planned_qty REAL NOT NULL DEFAULT 0, shipped_qty REAL, arrived_qty REAL, posted_qty REAL, rejected_qty REAL, rejection_reason_code VARCHAR(32), rejection_disposition VARCHAR(32), lot_no VARCHAR(60), serial_no VARCHAR(60), hu_no VARCHAR(60), hu_type VARCHAR(32), putaway_location_id, reversal_of_line_id, status VARCHAR(20) NOT NULL DEFAULT 'draft', remark TEXT, created_at, updated_at`
   - 约束：`UNIQUE(delivery_id, line_no)`、`CHECK(planned_qty >= 0)`、`FOREIGN KEY(delivery_id) REFERENCES deliveries(id) ON DELETE CASCADE`
3. **索引**：`uq_delivery_no`、`idx_delivery_type_status(doc_type,status)`、`idx_delivery_order(order_id)`、`idx_delivery_planned_date(planned_date)`、`idx_delivery_line_delivery(delivery_id)`、`idx_delivery_line_order_line(order_line_id)`
4. **旧表降级**（安全阀：仅当 `sqlite_master.type='table'` 且 `count(*)=0` 才 DROP；非空则抛错中止）
   - `DROP TABLE transfer_shipment_lines` → `CREATE VIEW transfer_shipment_lines AS SELECT id, delivery_id AS transfer_shipment_id, line_no, order_line_id AS transfer_order_line_id, planned_qty AS qty, remark, created_at, updated_at FROM delivery_lines WHERE delivery_id IN (SELECT id FROM deliveries WHERE doc_type='internal_transfer')`
   - `DROP TABLE transfer_shipments` → `CREATE VIEW transfer_shipments AS SELECT id, delivery_no AS shipment_no, order_id AS transfer_order_id, COALESCE(shipped_at, planned_date) AS ship_date, carrier_name, waybill_no, status, remark, created_at, updated_at FROM deliveries WHERE doc_type='internal_transfer'`
5. **`type_definitions` 扩列**（`PRAGMA table_info` 判重后 `ALTER TABLE ADD COLUMN`）
   - `milestone_flow TEXT`、`asn_required INTEGER DEFAULT 0`、`pod_required INTEGER DEFAULT 0`、`rejection_enabled INTEGER DEFAULT 0`、`carrier_required INTEGER DEFAULT 0`、`putaway_required INTEGER DEFAULT 0`
6. **种子 5 个交付类型**（`scope_bo='delivery'`, `level='header'`，按 `(scope_bo, level, code)` 判重）

   | code | name | document_category | milestone_flow | asn | pod | reject | carrier | putaway |
   |---|---|---|---|---|---|---|---|---|
   | `sales_delivery` | 销售出库 | standard | `released→shipped→arrived` | 0 | 0 | 0 | 1 | 0 |
   | `purchase_delivery` | 采购入库 | standard | `arrived→posted` | 1 | 0 | 1 | 0 | 1 |
   | `internal_transfer` | 内部调拨 | standard | `shipped→arrived` | 0 | 0 | 0 | 0 | 0 |
   | `sales_return` | 销售退货 | return | `arrived→posted` | 0 | 0 | 1 | 0 | 1 |
   | `purchase_return` | 采购退货 | return | `released→shipped→posted` | 0 | 0 | 0 | 0 | 0 |

7. **刷新 `document_types` 视图**（`DROP VIEW IF EXISTS document_types` 后按 `document_type.yaml` 新定义重建，新增 6 列），避免 `CREATE VIEW IF NOT EXISTS` 无法更新列。

`verify()` 断言：两表存在且关键列齐全、6 个索引存在、`transfer_shipments`/`transfer_shipment_lines` 为 view、`deliveries` 行数 = 0、5 个类型齐全且 `milestone_flow` 正确、`document_types` 含新列。

`rollback()`：DROP 两个兼容视图 → 重建旧的 `transfer_shipments`/`transfer_shipment_lines` 空表（DDL 同 v193）→ DROP `delivery_lines`/`deliveries` → 删除 5 个 types 行（连同列保留，SQLite 无法删列，注释说明）。

### 3.2 修改：`meta/schemas/transfer_shipment.yaml`

- `object_type: view`；新增 `view_definition`（与 v296 视图 SQL 完全一致）；新增 `write_anchor: internal_transfer_delivery`。
- 删除 `indexes:`（视图不建索引）；`deletion_policy.cascade_delete` 删除（改由 DB 外键级联），`mode` 保持 `restrict`。
- 字段、`document`、`numbering`、`ui_view_config` 保持原样（读面契约不变）。

### 3.3 修改：`meta/schemas/transfer_shipment_line.yaml`

- `object_type: view` + 对应 `view_definition` + `write_anchor: internal_transfer_delivery_line`；删除 `indexes:`；其余字段不动。

### 3.4 新增：`meta/schemas/delivery.yaml` / `delivery_line.yaml`

- `id: delivery` / `id: delivery_line`，`table_name: deliveries` / `delivery_lines`，`object_type: entity`，`skip_auto_menu: true`。
- 字段按 §3.1 物理列一一对应（`creation_rank` 无关，按列序）。
- 作用：一是作为表的唯一 DDL 声明源，二是给写锚提供合法表名/列名基底；不暴露菜单、不挂写动作。

### 3.5 新增：`meta/schemas/internal_transfer_delivery.yaml` / `internal_transfer_delivery_line.yaml`

- `is_view: true`（逻辑视图，不生成 DDL），`table_name: deliveries` / `delivery_lines`，`skip_auto_menu: true`，`import_export.auto_crud: false`。
- 字段 id 沿用旧名，`db_column` 映射新列：
  - 头：`id`；`shipment_no → delivery_no`（default 无，required）；`transfer_order_id → order_id`；`ship_date → planned_date`；`carrier_name`；`waybill_no`；`status`（default `draft`）；`remark`；`doc_type`（default `internal_transfer`）；`direction`（default `internal`）；`created_at`；`updated_at`
  - 行：`id`；`transfer_shipment_id → delivery_id`；`line_no`；`transfer_order_line_id → order_line_id`；`qty → planned_qty`；`status`（default `draft`）；`remark`；`created_at`；`updated_at`
- 文件名排序需保证 `delivery*.yaml` 先于 `internal_transfer_delivery*.yaml` 被加载（loader 按路径排序；任务中有一条验证项）。

### 3.6 修改：`meta/services/transfer_shipment_service.py`

公开接口不变：`allocate_shipment_no(ship_date)`、`create(...)`、`post(id)`、`cancel(id)`；错误类 `TransferShipmentError` 与既有 rule 码不变。

内部改动：

- 常量：`HEADER_TABLE='deliveries'`、`LINE_TABLE='delivery_lines'`、`DOC_TYPE='internal_transfer'`、`DIRECTION='internal'`。
- `_HEADER_COLUMNS` / `_LINE_COLUMNS` 改为新列并保持 alias：查询时 `delivery_no AS shipment_no, order_id AS transfer_order_id, COALESCE(shipped_at, planned_date) AS ship_date`；行查询 `planned_qty AS qty`、`order_line_id AS transfer_order_line_id`。
- `create`：
  - 订单校验不变（released / 行归属 / open / 超发容差）。
  - INSERT `deliveries`：`delivery_no=number, doc_type, direction, order_id, order_no=order.transfer_order_no, from_location_id=order.from_location_id, to_location_id=order.to_location_id, planned_date=ship_date, status='draft', carrier_name, waybill_no, remark, created_at, updated_at`。
  - INSERT `delivery_lines`：`delivery_id, line_no, order_line_id, item_id, uom_id（取调拨行）, planned_qty, status='draft', created_at, updated_at`。
  - `_write_order_edges` 不变（target 为 `delivery_lines.id`，边规则 id 不变）。
- `post`：先 `order_service.ship(...)`；成功后
  `UPDATE deliveries SET status='posted', shipped_at=COALESCE(shipped_at, planned_date), posted_out_at=<now>, updated_at=<now> WHERE id=? AND doc_type=? AND status='draft'`；rowcount=0 抛 `TRS_STATE_INVALID`。
- `cancel`：`UPDATE deliveries SET status='cancelled' ... WHERE id=? AND doc_type=? AND status='draft'`；行 id 从 `delivery_lines WHERE delivery_id=?` 取，`release_target_edges` 不变。
- `_load_header` / `_load_lines` 查询带 `doc_type='internal_transfer'` 过滤，防止跨类型误读。

### 3.7 修改：`meta/tests/transfer_order_test_doubles.py`

- `transfer_shipments` / `transfer_shipment_lines` 两张旧表的 DDL 替换为：
  - 物理表 `deliveries` / `delivery_lines`（列同 §3.1，去掉 CHECK 可保留）；
  - 兼容视图 `transfer_shipments` / `transfer_shipment_lines`（SQL 同 v296）。
- 种子数据（`TRS_STD` 类型、`TRS` 序列）保留不变，`DocumentNumberService` 路径不受影响。

### 3.8 不改动

`meta/services/transfer_shipment_actions.py`、`bo_action_registrations.py`、v294 台账视图、`delivery_ledger.yaml`、前端。

---

## 4. 验收标准（Definition of Done）

1. 迁移可重复执行：连续跑两次 `v296.migrate` 均返回 True，`verify` PASS。
2. 视图口径：`SELECT count(*) FROM transfer_shipments` 与 `SELECT count(*) FROM deliveries WHERE doc_type='internal_transfer'` 相等；`transfer_shipment_lines` 同理。
3. 服务契约：以下用例全绿
   - `meta/tests/test_transfer_order_tbd.py`（含 `test_create_shipment_draft_with_trs_number`、`test_post_accumulates_to_order_and_marks_posted`、`test_post_failure_keeps_shipment_draft`、`test_cancel_shipment_only_draft`）
   - `meta/tests/test_doc_flow_transfer_doc_rules.py`
   - `meta/tests/test_yaml_loader.py`
   - `meta/tests/test_lifecycle_schema_contracts.py`
4. 禁双写：全仓 `grep -n "INSERT INTO transfer_shipments"` / `UPDATE transfer_shipments` 无命中（服务与迁移除外）。
5. 配置位：`type_definitions` 中 `scope_bo='delivery'` 的 5 行齐备，`document_types` 视图可查出 `milestone_flow`。

验证命令（遵守 L1，走统一入口）：

```
python d:\filework\test.py --single meta/tests/test_transfer_order_tbd.py
python d:\filework\test.py --single meta/tests/test_doc_flow_transfer_doc_rules.py
python d:\filework\test.py --single meta/tests/test_yaml_loader.py
python d:\filework\test.py --single meta/tests/test_lifecycle_schema_contracts.py
```

迁移落地（与 v294 同口径，在 `meta/architecture.db` 上执行后读库校验）：

```
python meta/migrations/v296__delivery_unified_model.py
python meta/migrations/v296__delivery_unified_model.py --verify
```

---

## 5. 风险与回退

| 风险 | 处置 |
|---|---|
| 旧表非空（其他会话写入） | 迁移前置安全阀：非空即中止，人工确认后再执行 |
| `write_anchor` 载荷字段名不匹配 | 锚对象字段 id 沿用旧名，`db_column` 映射新列；`_prepare_data` 按锚字段取参，未知字段自然忽略 |
| YAML 加载顺序导致锚对象先建错表 | 迁移在启动前已建好 `deliveries`；且 `CREATE TABLE IF NOT EXISTS` 幂等；任务含加载顺序验证 |
| `document_types` 视图列不更新 | 迁移显式 DROP + CREATE，不依赖 `IF NOT EXISTS` |
| M1 状态语义与 spec 里程碑不完全一致 | 仅 M1 沿用旧三态（D5）；M2/M3 再按 `milestone_flow` 展开，不影响本次验收 |

---

## 6. M2 / M3 锁定原则（本次不实施）

- **M2 收货（receipt）**：`receipts`/`receipt_lines` 同样降级为 `doc_type IN ('purchase_delivery','sales_return','internal_transfer')` 的兼容视图；`ReceiptService` 写 `deliveries`，过账时写 `posted_qty`；调拨收货由 `transfer_order_actions.receive` 改为建 `doc_type='internal_transfer'` 的交付单（`arrived`），不再新建草稿收货单类型分支。
- **M3 出站发货（shipment）**：`shipments` 兼容视图；`shipment_service` 的 `staged→shipped` 同步过账改为 `shipped` 节点 + `posted_out_at`；POD 作为 `arrived` 节点字段，不新增对象。
- 所有替换遵守同一模式：**物理表唯一（deliveries）→ 旧名兼容视图 → 服务内部改读写 → 旧 API 签名不变**。
