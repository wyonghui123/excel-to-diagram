# 跨法人内部购销 P2-0/P2-1 实施契约（数据层 + 纯策略函数）

> 版本 v1.0 · 2026-11-20 · 状态：**已实施（待提交审批）**
> 设计真源：[`../spec-intercompany-iso-so-po-2026-11-20.md`](../spec-intercompany-iso-so-po-2026-11-20.md) v1.4 §1.4 / §4 / §10
> 决策真源：[`../spec-internal-trade-ssot-2026-11-19.md`](../spec-internal-trade-ssot-2026-11-19.md) v1.5 D15-D17
>
> 本文件不新增设计决策，只把 §1.4 与 §4 落成可执行改动清单（文件、字段、函数、迁移、验证）。
> 2026-11-20 二次核查：设计 spec 已升 v1.4，时点载体改为系统参数、ISO 仅开放 `departure` / `arrival`；
> 本契约 §2–§4 已实施内容不受影响，后续阶段顺序见设计 spec §11。

---

## 1. 范围

| 纳入 | 不纳入 |
|---|---|
| P2-1 数据层：SO 配对字段、枚举值、AP 直发锚点字段 | P2-2 配对服务（创建 / 校验 / 价格复制） |
| P2-0 纯策略：所有权时点、直发判定、退货联动计划与数量/金额守卫 | P2-3 AR/AP 行守卫、P2-4 匹配重算 |
| 单测：纯函数 + schema 扫描（T8、T9-T12 可独立部分） | T1-T7（依赖配对服务，暂不伪造 pair 数据） |

交付后 `T8` 绿；`T9-T12` 中「时点解析 / 直发判定 / 退货方向与守卫」纯函数部分绿，服务层断言待 P2-2/P2-3。

---

## 2. 数据层改动（YAML 为结构真源）

### 2.1 `meta/schemas/sales_order.yaml`

在 `quote_id` 字段块之后新增（保持「来源类字段」聚在一起）：

```yaml
  - id: source_purchase_order_id
    name: 来源内部采购订单
    type: integer
    db_column: source_purchase_order_id
    nullable: true
    description: 跨法人内部购销的来源采购订单（可空；非空时全库唯一）
    semantics:
      meaning: 内部购销来源采购订单
      display: {type: association, target_type: purchase_order, display_field: order_no}
    ui: {widget: select, relation: purchase_order, multiple: false, editable: false}
```

`indexes:` 追加：

```yaml
  - fields: [source_purchase_order_id]
    unique: true
    type: partial
    condition: "source_purchase_order_id IS NOT NULL"
    name: uidx_sales_order_source_po
```

约束语义：头 1:1；未配对行（NULL）不入唯一键（沿用 `party_relation.yaml` 的 partial 写法）。

### 2.2 `meta/schemas/sales_order_line.yaml`

在 `order_id` 字段块之后新增：

```yaml
  - id: source_purchase_order_line_id
    name: 来源内部采购订单行
    type: integer
    db_column: source_purchase_order_line_id
    nullable: true
    description: 跨法人内部购销的来源采购订单行（可空；非空时全库唯一）
    semantics:
      meaning: 内部购销来源采购订单行
      display: {type: association, target_type: purchase_order_line, display_field: line_no}
    ui: {widget: select, relation: purchase_order_line, multiple: false, editable: false}
```

`indexes:` 追加（同 partial unique，名 `uidx_sales_order_line_source_po_line`）。

`price_source` 枚举追加 `internal_po`（label「内部采购订单」），并把 description 改为「价目表 / 手工录入 / 内部采购订单（只读复制）」。只读语义由 P2-2 服务守卫实现，本批仅落枚举。

### 2.3 `meta/schemas/vendor_invoice_line.yaml`

在 `receipt_line_id` 之后新增 `shipment_line_id`（integer, nullable）：
- `semantics.display.target_type` 与 `ui.relation` **必须与 `customer_invoice_line.shipment_line_id` 保持一致**（同一发货行对象，不另立命名）。
- description：「跨法人直发的发货行（shipment_based 下必填，其余模式可空）」。
- `indexes:` 追加 `idx_vendor_invoice_line_shipment`。

### 2.4 `meta/schemas/vendor_invoice.yaml`

`match_mode` 枚举追加 `shipment_based`（label「按发货匹配」），description 改为「po_based / gr_based / shipment_based」。

### 2.5 快照与版本文件

- 重新生成快照：`python -m meta.tools.sync_schema --generate`（会改 `meta/schemas/generated_schema.sql`）。
- **不动** `meta/schemas/.schema_version.json`：它记录「上次 DB 同步」而非 YAML 结构，`--generate` 不更新，手工改会造成误导。

---

## 3. 迁移 `meta/migrations/v317__internal_iso_pairing_fields.py`

现状：最大版本号为 `v316__platform_case_kernel.py`；`v300-v305` 存在历史重号，新文件从 `v317` 起。

### 3.1 新增列（幂等）

| 表 | 列 | 类型 |
|---|---|---|
| `sales_orders` | `source_purchase_order_id` | INTEGER |
| `sales_order_lines` | `source_purchase_order_line_id` | INTEGER |
| `vendor_invoice_lines` | `shipment_line_id` | INTEGER |

`PRAGMA table_info` 先查后加（同 `v302__sales_quotation_p2_fields.py`）。

### 3.2 部分唯一索引

```sql
CREATE UNIQUE INDEX IF NOT EXISTS uidx_sales_order_source_po
  ON sales_orders(<tenant_id?>, source_purchase_order_id)
  WHERE source_purchase_order_id IS NOT NULL;
```

`<tenant_id?>`：迁移内 `PRAGMA table_info` 检测 `tenant_id` 是否存在，存在则前置。原因：生成器对 tenant 表自动前置（对照快照 `uidx_sales_order_line_no ON sales_order_lines(tenant_id, order_id, line_no)`），手写索引必须与之一致，否则同一 PO 可被不同租户各配一次。行表索引同理。

### 3.3 放宽 CHECK（必须重建表）

`rebuild_table_with_checks()` 只会给「无 CHECK」的列追加约束，**不会更新已有 CHECK 的取值列表**（`meta/core/schema_generator.py` L342-346）。因此迁移内自带 `_rebuild_with_check(conn, table, column, values)`：

1. 从 `sqlite_master` 取 CREATE SQL；正则匹配 `CHECK ("?col"? IN (...))`。
2. 若目标值集 ⊆ 现有值集，跳过（幂等；新库基线已由 YAML 生成正确 CHECK）。
3. 否则把现有值 ∪ 目标值写回 CHECK，`CREATE TABLE <t>__v317 (...)` → 显式列清单 `INSERT ... SELECT` → `DROP` → `RENAME`。
4. 参照 `v295`：重建前补齐 ALTER 追加列（`_ensure_columns`）；重建前 DROP、重建后重建引用本表的索引与视图（参照 `rebuild_table_with_checks` 的 view 处理）。
5. `PRAGMA foreign_keys=OFF` 包裹，失败 `ROLLBACK`。

目标值：

| 表.列 | 取值 |
|---|---|
| `sales_order_lines.price_source` | `rate_table, manual, internal_po` |
| `vendor_invoices.match_mode` | `po_based, gr_based, shipment_based` |

### 3.4 顺序与 verify

顺序：加列 → 放宽 CHECK → 建索引。
`verify()`：三列存在、两个 CHECK 含新值、两个唯一索引存在。
`migrate(db_path, skip_backup=False)` 签名与 `migration_runner` 调用一致。

---

## 4. 纯策略模块 `meta/services/internal_trade_policy.py`

无 DB 依赖、无框架依赖，供后续 P2-2/P2-3 服务调用。

```python
TITLE_TRANSFER_POINTS = ('pickup', 'departure', 'arrival', 'acceptance')
DEFAULT_TITLE_TRANSFER_POINT = 'departure'

class InternalTradePolicyError(ValueError): ...
class ReturnQuantityError(InternalTradePolicyError): ...
class ReversalAmountError(InternalTradePolicyError): ...

def resolve_title_transfer_point(document_type_attributes=None) -> str
def ar_quantity_basis(title_transfer_point=None) -> str      # 'shipped' | 'received'
def is_drop_ship(to_party_id, buyer_party_id) -> bool
def assert_return_quantity(requested_qty, received_qty, returned_qty) -> None
def assert_reversal_amount(requested_amount, invoiced_amount, reversed_amount) -> None
def plan_return(kind, *, counterpart_doc_id=None, requested_qty=None,
                received_qty=None, returned_qty=None, requested_amount=None,
                invoiced_amount=None, reversed_amount=None) -> ReturnPlan
```

`ReturnPlan`（frozen dataclass）：`kind / initiator / legs / status / reason`
- `legs`：`(('ar', 'credit_memo'), ('ap', 'credit_memo'))`（实物退货）或 `(('ar', 'credit_memo'), ('ap', 'debit_memo'))`（价格调整）。
- `status='exception'` + `reason='counterpart_not_found'` 当 `counterpart_doc_id is None`；此时**不抛异常、不平账**，只标记（对应 D17 / spec §1.4-C）。

口径：
- 时点：属性键 `title_transfer_point`；缺省 `departure`；非法值抛 `InternalTradePolicyError`。
- AR 数量基准：`pickup/departure → shipped`，`arrival/acceptance → received`。
- 直发：`to_party_id is None → False`（默认买方收货）；`buyer_party_id is None → raise`（无法判定，拒绝静默归类）；否则 `int(to_party_id) != int(buyer_party_id)`。
- 数量守卫：`requested_qty <= 0` 或 `requested_qty > received_qty - returned_qty` 抛 `ReturnQuantityError`。
- 金额守卫：同式，`requested_amount > invoiced_amount - reversed_amount` 抛 `ReversalAmountError`。
- 比较用 `Decimal(str(x))`，避免浮点误差。

---

## 5. 测试

### 5.1 新增 `meta/tests/test_internal_iso_policy.py`（unit）

覆盖：默认时点、显式 `arrival`、非法时点、AR 基准映射、直发三态（不等/相等/None）、退货双方向计划、对手单缺失 → exception、数量守卫边界与越界、金额守卫边界与越界。

### 5.2 扩展 `meta/tests/test_internal_trade_ssot.py`（unit，T8）

新增断言：
- `sales_order` 含 `source_purchase_order_id`；
- `sales_order_line` 含 `source_purchase_order_line_id`，且 `price_source` 枚举含 `internal_po`；
- `vendor_invoice_line` 含 `shipment_line_id`；
- `vendor_invoice.match_mode` 枚举含 `shipment_based`；
- 原有「无 internal 标志 / 无 deliver_to_org_id」继续通过。

---

## 6. 验证命令（铁律 L1：统一入口）

```powershell
python -m meta.tools.sync_schema --generate
python -m meta.tools.sync_schema --check --against snapshot
python d:\filework\test.py --root d:\filework\excel-to-diagram --file meta/tests/test_schema_enum_consistency.py,meta/tests/test_internal_trade_ssot.py,meta/tests/test_internal_iso_policy.py,meta/tests/test_receipt_service.py
python d:\filework\test.py --root d:\filework\excel-to-diagram --single meta/tests/integration/test_schema_migration_drift.py
ruff check --select E9,F821,F401 meta/services/internal_trade_policy.py meta/migrations/v317__internal_iso_pairing_fields.py meta/tests/test_internal_iso_policy.py meta/tests/test_internal_trade_ssot.py
```

验收：`--check --against snapshot` 输出 OK；上述测试全绿；迁移漂移测试（基线 + 全量迁移）四类差异为空。

---

## 7. 风险与边界

| 风险 | 处置 |
|---|---|
| 手写索引漏 `tenant_id` | 3.2 的 `PRAGMA table_info` 检测，与生成器一致 |
| CHECK 未更新（重建表沿用旧值） | 3.3 自带 `_rebuild_with_check`，不依赖 `rebuild_table_with_checks` |
| 重号迁移 | 新文件固定 `v317`；不改历史文件 |
| 主工作树有他人未提交改动 | 本批**不 commit**，只改上述文件并汇报 |
| 无服务层却伪造 pair 数据 | 本批测试只用纯函数与静态 schema，不写 DB 配对夹具 |
