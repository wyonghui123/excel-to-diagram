# Spec: 统一交付 T14 — 签收差异处置 / 方向单 / backorder

> 版本: v1.0（2026-11-19）
> 上游: `docs/specs/spec-unified-delivery-2026-11-18.md` §34.4（口径优先级最高）/ §34.10 / §34.11 / §34.13
> 定位: T14 的唯一实现契约（决策完备，批准后直接执行，不再二次选择）
> 前置: T13a（`type_definitions` 交付配置列）、T13b（在途事务类型）

---

## 1. 目标

1. 新建 `delivery_dispositions` 子表（不新增业务对象、不新增 DMR 单据类型）；
2. 新建 `meta/services/delivery_disposition_service.py`：`propose / approve / execute / cancel / decide_backorder`；
3. `type_definitions` 扩 4 个交付容差/售后配置列并接入 `DeliveryTypeConfig`；
4. `execute` 落副作用：方向单（退货/换货）、报废标记、回写 `delivery_lines.rejection_disposition`；
5. 事件入 outbox：`delivery.disposition_decided` / `disposition_executed` / `return_created` / `return_completed` / `discrepancy_detected`（后者只提供 helper，不接线 legacy 服务）。

**非目标**（明确不做，防范围蔓延）：

- 不做处置 REST/BO Action 注册与前端（属 T18 看板批次）；
- 不接线 `receipt_service.post` / `shipment_service` 的 `confirm_received`（T15 部分冲销时统一接线）；
- 不为 `scrap` 真实调用 `InventoryAdjustmentService`（见决策 D5）；
- 不新增 `return_against_id` / `replacement_of_id` 列（见决策 D2/D3）；
- 不修改 `v294–v309` 已执行迁移。

## 2. 歧义裁定（上游 §34.4 字段名 ↔ 现有物理模型）

| # | 上游表述 | 裁定 |
|---|---|---|
| D1 | `tenant_id` | 保留列 `tenant_id INTEGER`（可空，与 v299 多租户兼容做法一致），不参与唯一键 |
| D2 | 方向单「头 `return_against_id` = 原交付」 | `deliveries` 无此列 → 用**现有列**表达：`source_doc_type='delivery'` + `source_doc_id=原交付 id` + `source_doc_no=原交付 delivery_no` + `reason_code=处置原因码`；不新增列 |
| D3 | `replace`「`replacement_of_id` 复用 `source_doc_id`」 | 同 D2：新正向交付单 `source_doc_type='delivery'` + `source_doc_id=原交付 id` |
| D4 | 「`executed` 之后不可取消」 | 服务层强制：`cancel` 对 `executed` 抛 `DLV_DISPOSITION_STATE` |
| D5 | `scrap` → `inventory_adjustment` | `execute` 接收可选 `scrap_poster` 回调；默认 `None` 时只置 `external_code='SCRAP'` 并标记执行完成（库存调整接线随 T15/T18，避免本任务引入 guard/过账上下文）。真实接线到 T15 时由调用方注入 |
| D6 | 「处置不写 `rejection_disposition`」 | `execute` 成功后由服务回写该列为 `action`（只读冗余），禁止服务外部直写 |
| D7 | 容差「只决定是否阻断收货」 | T14 只落配置列与 `DeliveryTypeConfig` 字段，不改 `receipt_service` 的过账判定（保持存量测试语义） |

## 3. 数据模型（v310）

### 3.1 `delivery_dispositions`

```sql
CREATE TABLE IF NOT EXISTS delivery_dispositions (
    created_by VARCHAR(200), updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER,
    delivery_id INTEGER NOT NULL,
    delivery_line_id INTEGER NOT NULL,
    qty REAL NOT NULL CHECK (qty > 0),
    reason_code VARCHAR(32) NOT NULL,
    action VARCHAR(32) NOT NULL CHECK (action IN (
        'accept','credit_only','return_credit','replace','repair','scrap','return_to_party')),
    external_code VARCHAR(32),
    status VARCHAR(16) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','approved','executed','cancelled')),
    return_delivery_id INTEGER,
    finance_ref VARCHAR(120),
    batch_key VARCHAR(64) NOT NULL DEFAULT '',
    decided_by VARCHAR(40), decided_at DATETIME,
    executed_by VARCHAR(40), executed_at DATETIME,
    note TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (delivery_id) REFERENCES deliveries(id) ON DELETE CASCADE,
    FOREIGN KEY (delivery_line_id) REFERENCES delivery_lines(id) ON DELETE CASCADE
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_disposition
    ON delivery_dispositions (delivery_line_id, reason_code, action, batch_key);
CREATE INDEX IF NOT EXISTS idx_delivery_disposition_delivery
    ON delivery_dispositions (delivery_id);
CREATE INDEX IF NOT EXISTS idx_delivery_disposition_status
    ON delivery_dispositions (status);
```

### 3.2 `type_definitions` 扩列（scope_bo='delivery'）

| 列 | 类型 | 回填默认 |
|---|---|---|
| `tolerance_qty` | REAL | `0` |
| `tolerance_pct` | REAL | `0` |
| `backorder_policy` | TEXT | `ask` |
| `claim_window_days` | INTEGER | `30` |

### 3.3 枚举登记（`enum_types` / `enum_values` 存在时）

- `disposition_action`：accept / credit_only / return_credit / replace / repair / scrap / return_to_party
- `reason_code`：SHORT / OVER / DAMAGE / QUALITY / WRONG_ITEM / LATE / DOC_MISMATCH / OTHER（**类型已存在则只补缺失值**）
- `backorder_policy`：create / close / ask

## 4. 文件级改动

### 4.1 `meta/migrations/v310__delivery_disposition.py`（新建）

- `migrate`：`BEGIN IMMEDIATE` → 建表/索引（`IF NOT EXISTS`）→ 加 4 列（先 `PRAGMA table_info`）→ 回填默认 → 枚举种子 → `commit`；
- `verify`：表存在、行数 = 0、唯一索引存在、4 列存在、交付类型配置列无 NULL（仅校验 `tolerance_qty/tolerance_pct/backorder_policy/claim_window_days` 均非空）；
- `rollback`：`DROP TABLE` + 删除本迁移新增枚举值（4 列保留，SQLite 删列风险）；
- 文件头注释注明「T14–T21 预占 v310–v314，本文件即 v310」。

### 4.2 `meta/schemas/delivery_disposition.yaml`（新建）+ 重新生成

- 字段声明与 3.1 一致；`parent_object: delivery`、`hierarchy.parent_field: delivery_id`、`import_export.auto_crud: false`、`ui_view_config.skip_auto_menu: true`、`deletion_policy.mode: cascade`；
- `indexes` 声明 `uq_delivery_disposition`（`unique: true`）与两个普通索引；
- 完成后执行 `python -m meta.tools.sync_schema --generate` 刷新 `meta/schemas/generated_schema.sql` 与 `.schema_version.json`（防 pre-commit schema-drift）。

### 4.3 `meta/core/delivery/lifecycle.py`（扩展）

- `DeliveryTypeConfig` 增字段：`tolerance_qty: float = 0.0`、`tolerance_pct: float = 0.0`、`backorder_policy: str = 'ask'`、`claim_window_days: int = 30`；
- 新常量 `BACKORDER_POLICIES = ('create', 'close', 'ask')`；
- `from_row`：解析四字段；`backorder_policy` 不在集合内 → `DLV_CONFIG_INVALID`；空值按 `ask`；
- 现有 L1–L9 lint 不变（本任务不新增 lint 规则）。

### 4.4 `meta/core/event_names.py`（扩展）

新增常量并加入 `ALL_EVENTS`：

```python
DELIVERY_DISCREPANCY_DETECTED = 'delivery.discrepancy_detected'
DELIVERY_DISPOSITION_DECIDED = 'delivery.disposition_decided'
DELIVERY_DISPOSITION_EXECUTED = 'delivery.disposition_executed'
DELIVERY_RETURN_CREATED = 'delivery.return_created'
DELIVERY_RETURN_COMPLETED = 'delivery.return_completed'
```

### 4.5 `meta/services/delivery_disposition_service.py`（新建）

模块常量与异常：

```python
DISPOSITION_ACTIONS = ('accept','credit_only','return_credit','replace','repair','scrap','return_to_party')
REASON_CODES = ('SHORT','OVER','DAMAGE','QUALITY','WRONG_ITEM','LATE','DOC_MISMATCH','OTHER')
STATUS_PENDING/APPROVED/EXECUTED/CANCELLED
class DeliveryDispositionError(Exception): code (DLV_*), field_name
```

`class DeliveryDispositionService:`（`__init__(self, ds)`；所有写操作走 `ds.transaction()` / `ds.execute`，事件同事务入 outbox）

| 方法 | 行为 | 校验/错误码 |
|---|---|---|
| `propose(delivery_id, line_id, items, actor=None)` | 逐项插入 `pending`；同唯一键已存在则复用该行（幂等） | 交付/行存在且从属；`qty>0`；`reason_code`/`action` 合法；`Σqty(行,原因,动作,批) ≤ rejected_qty` → `DLV_DISPOSITION_OVER_QTY` |
| `approve(disposition_id, actor=None)` | `pending→approved`，写 `decided_by/decided_at`，发 `delivery.disposition_decided` | 非 `pending` → `DLV_DISPOSITION_STATE`；`scrap` 必审（本方法即审批） |
| `execute(disposition_id, actor=None, scrap_poster=None)` | `approved→executed`：按 action 落副作用 + 回写 `rejection_disposition` + 发事件 | 已 `executed` → 返回 `{'idempotent': True, ...}`（重放不建第二张方向单）；非 `approved` → `DLV_DISPOSITION_STATE`；`scrap` 未审批被拒 |
| `cancel(disposition_id, actor=None)` | `pending/approved→cancelled` | `executed` → `DLV_DISPOSITION_STATE` |
| `decide_backorder(delivery_id, policy=None, actor=None)` | `create`：按行 `open_qty` 建后续交付单并返回；`close`：`planned_qty := arrived_qty`（inbound）/ `shipped_qty`（其余）使 `open_qty=0`；`ask`：返回 `{'pending_decision': True}` 不写 | `policy` 缺省读配置；非法 → `DLV_CONFIG_INVALID`；后续单已存在则复用（幂等） |

`execute` 副作用矩阵：

| action | 副作用 | 落库 |
|---|---|---|
| `accept` | 无库存/无方向单 | 仅状态与回写 |
| `credit_only` | 无库存事务（财务引用可空） | `finance_ref` 可由入参 `finance_ref` 写入 |
| `return_credit` | 建退货方向单：原单 `direction='inbound'` → `doc_type='purchase_return'`（`outbound`）；其余按相反方向 | 新 `deliveries` + `delivery_lines`（`planned_qty=qty`，`source_line_id` 写进 `remark` 前缀 `src_line:<id>`，因 `delivery_lines` 暂无该列）；回写 `return_delivery_id`；发 `delivery.return_created` |
| `return_to_party` | 同 `return_credit`，`reason_code` 保留 | 同上 |
| `replace` | 建换货正向单：`doc_type`/`direction` 同原单 | 新 `deliveries` + `delivery_lines`；回写 `return_delivery_id`（换货单号） |
| `repair` | 无方向单；`external_code='REFURB'` | 仅状态 |
| `scrap` | `scrap_poster` 非空则调用并以其返回值写 `finance_ref`；默认只写 `external_code='SCRAP'` | 仅状态 |

方向单/换货单头字段口径（固定）：

```
delivery_no = 'DSP-{disposition_id}-{seq}'
source_doc_type = 'delivery'
source_doc_id   = 原交付 id
source_doc_no   = 原交付 delivery_no
reason_code     = 处置 reason_code
status          = 'draft'
org_id / project_id 复制原交付
```

`decide_backorder(create)` 后续单：

```
delivery_no = 'BK-{delivery_id}-{line_no}'
doc_type / direction / org_id / project_id 复制原交付
source_doc_type='delivery' / source_doc_id=原交付 id
行 planned_qty = open_qty（≤0 的行跳过）
```

额外只读 helper：

```python
def open_qty(delivery, line) -> float     # inbound: planned-arrived；其余: planned-shipped
def returnable_qty(...)                   # 本任务不实现（T16）
def enqueue_discrepancy(ds, delivery_id, actor=None) -> int   # 只入 outbox，不接线 legacy
```

### 4.6 `meta/tests/test_delivery_disposition.py`（新建）

沿用 `test_delivery_transit.py` 的 `_DS` 假数据源风格（`query` 按 SQL 分派、`execute` 记录、`transaction()` 空上下文），断言 §34.4 八条：

1. 一行拆 6 `scrap` + 4 `return_credit`，守恒（`Σqty=10`，两次 propose 均成功）；
2. 重复 `execute` 只生成一张方向单（`idempotent=True`，方向单计数=1）；
3. `scrap` 未审批直接 `execute` 被拒（`DLV_DISPOSITION_STATE`）；
4. `scrap` 先 `approve` 再 `execute` 成功；
5. `credit_only` 无库存事务、无方向单（`execute` 前后 `deliveries` 行数不变）；
6. 处置越界（11 > 10）抛 `DLV_DISPOSITION_OVER_QTY`；
7. `backorder create` 生成 `open_qty=10` 后续单；`close` 后 `open_qty=0`；`ask` 返回 `pending_decision`；
8. 事务回滚后无事件、无处置行（`transaction()` 抛错时 outbox 与 `delivery_dispositions` 均无新增）。

另加：

9. `DeliveryTypeConfig.from_row` 读 4 新字段 + 非法 `backorder_policy` 抛 `DLV_CONFIG_INVALID`；
10. 五个新事件名通过 `validate_event_name`；
11. 迁移 `migrate → verify` 在临时副本库通过（`migrate` 连跑两次终态一致）。

### 4.7 `docs/specs/spec-delivery-t14-disposition-2026-11-19/tasks.md`（新建）

与本文 §5 任务表一致。

## 5. 事件 / 错误码 / 权限

- 事件：全部两段式；`enqueue_event(..., dedupe_key=build_dedupe_key(...))` 与业务写同事务；载荷字段按 §34.11（`schema_version` 放载荷）；
  - `delivery.disposition_decided` → `delivery_dispositions/{id}/approved`
  - `delivery.disposition_executed` → `delivery_dispositions/{id}/executed`
  - `delivery.return_created` → `deliveries/{return_id}/created`
  - `delivery.return_completed` → `deliveries/{return_id}/closed`（T14 只定义，方向单关闭在 T17 触发）
  - `delivery.discrepancy_detected` → `deliveries/{id}/detected/{doc_version}`
- 错误码（新增，登记进 enum 由 T14 迁移；不新建错误码表）：`DLV_DISPOSITION_OVER_QTY` / `DLV_DISPOSITION_STATE`（另复用 `DLV_CONFIG_INVALID`）；
- 权限：本任务不改 API 层，权限点 `delivery:dispose` / `delivery:approve_disposition` 由 T18 注册；服务层不做权限校验（避免引入未注册错误码），调用方负责。

## 6. 验证（批准后执行）

```powershell
# 1) 迁移（临时副本，连跑两次 + verify）
Copy-Item meta\architecture.db $env:TEMP\t14.db
python -m meta.core.migration_runner --db-path $env:TEMP\t14.db
python -m meta.core.migration_runner --db-path $env:TEMP\t14.db
# 2) schema 同步与漂移
python -m meta.tools.sync_schema --generate
python -m meta.tools.sync_schema --check --against meta\architecture.db
# 3) 新测试 + 回归（cwd = d:\filework\excel-to-diagram）
python d:\filework\test.py --single meta/tests/test_delivery_disposition.py
python d:\filework\test.py --single meta/tests/test_delivery_action_service.py
python d:\filework\test.py --single meta/tests/test_receipt_service.py
python d:\filework\test.py --single meta/tests/test_shipment_service.py
python d:\filework\test.py --single meta/tests/test_migrations_contracts.py
```

验收：① 新测试全绿；② 上述回归全绿；③ `sync_schema --check` 0 drift；④ 迁移连跑两次终态一致；⑤ outbox 事件可查、回滚后为 0 条。

## 7. 审批清单

- [ ] 认可 D1–D7 七条裁定（尤其 D5：`scrap` 暂不真实调用库存调整、D7：容差不改过账判定）
- [ ] 认可方向单/换货单用 `source_doc_*` 表达、不新增列
- [ ] 认可本任务不接 API/前端与 `confirm_received` 接线
