# 内部购销 SO-PO 配对 — 实现方案（P2-2 ~ P2-4）

> 版本 v0.1 · 2026-11-20 · 状态：**待实施**
> 设计真源：[`spec-intercompany-iso-so-po-2026-11-20.md`](../spec-intercompany-iso-so-po-2026-11-20.md) v1.7
> 决策真源：[`spec-internal-trade-ssot-2026-11-19.md`](../spec-internal-trade-ssot-2026-11-19.md) v1.8
> 原则：单一事实源 + 平台能力复用 + 元数据模型驱动；不新建并行对象、不新建框架。

---

## 0. 实现契约摘要

1. **数据只从 YAML 来**：新增字段 / 枚举 / 索引只改 `meta/schemas/*.yaml`，再生成 `generated_schema.sql` 与手写迁移；服务层不写 DDL、不硬编码列名。
2. **动作只从注册表来**：派 SO 走 `bo_action_registry`，不新增路由、不写 `server.py` 分支。
3. **守卫只在拦截器里**：价格只读、pair 锚点、同法人拦截统一放拦截器 + guard service，不散落在 handler。
4. **状态只重算不手写**：匹配状态复用 `vendor_invoice_match_service.match()`；履约状态复用 `sales_order_fulfillment_service`。
5. **价格只复制一次**：PO 行是唯一 owner；SO 行复制时写 `price_source='internal_po'` + `price_trace`，之后只读。
6. **不新增交易对象**：只用现有 `purchase_order` / `sales_order` / `delivery` / `receipt` / `customer_invoice` / `vendor_invoice`。

---

## 1. 单一事实映射

| 事实 | 唯一 owner | 实现方式 | 禁止 |
|---|---|---|---|
| 内部/外部 | `party_relation.internal_mark` | 查询派生，不落单据 | 单据加 `is_internal` |
| 配对关系 | `sales_order.source_purchase_order_id` | 部分唯一索引 | PO 侧加反向字段 |
| 转移价 | `purchase_order_line.unit_price` | SO 行复制 + `price_trace` | SO 行可改价 |
| 交付数量 | `delivery_line` | AR 锚发货行 | 复制到 SO 行冗余 |
| 收货数量 | `receipt_line` | AP 锚收货行 | 复制到 PO 行冗余 |
| AR 金额 | `customer_invoice_line` | 数量 × PO 行价 | 手工改金额 |
| AP 金额 | `vendor_invoice_line` | 数量 × PO 行价 | 手工改金额 |
| 匹配状态 | `match()` 重算 | 派生字段 `match_status` | 手工维护状态 |
| 时点 | 系统参数 + `delivery.title_transfer_point` | 建履约单时落值 | 每单可改、加新字段 |
| 单据类型 | `type_definitions` | 数据配置 | 用类型判定「是否内部」 |

---

## 2. 平台能力复用清单

| 能力 | 平台位置 | 本方案用法 |
|---|---|---|
| 模型定义 | `meta/schemas/*.yaml` | 只加字段 / 枚举 / 索引 |
| Schema 生成 | `meta/tools/sync_schema.py` | 生成 `generated_schema.sql`；`--check --against snapshot` 校验零差异 |
| 迁移 | `meta/migrations/vNNN__*.py` | 加列 → 重建 CHECK → 建索引；与生成 SQL 对齐 |
| 动作注册 | `meta/services/bo_action_registrations.py` → `meta/core/bo_action_registry.py` | 注册 `purchase_order.create_internal_so` |
| 拦截器 | `meta/core/interceptors/sales_order_guard_interceptor.py`（`before_action` / `after_action`） | 价格只读、pair 锚点、同法人守卫 |
| 事务 | `vendor_invoice_match_service.py` L774 `BEGIN IMMEDIATE` 模式 | 派 SO、匹配重算 |
| 审计 | `audit_aspect` + `audit_interceptor` | 不新建审计表；动作写审计沿用现有通道 |
| 取价 | `sales_order_pricing_service.py` | 只读校验，不让价服重算 internal_po 行 |
| 履约状态 | `sales_order_fulfillment_service.py` / `purchase_order_fulfillment_service.py` | 传播后重算 |
| 匹配 | `vendor_invoice_match_service.match()` | P2-4 全量重算 |
| 编号 | `numbering`（`no_field` / `date_field` / `type_table`） | `INTERNAL_PO` / `INTERNAL_SO` 按类型取号 |
| 权限 | `org_scope` / `permission_sets` / action `permission_required` | 跨法人派单单独授权 |
| 测试 | `python d:\filework\test.py --root d:\filework\excel-to-diagram --file <paths>` | 唯一入口，禁 pytest |

---

## 3. 模块设计

### 3.1 新增文件

| 文件 | 职责 | 不做什么 |
|---|---|---|
| `meta/services/internal_iso_pairing_service.py` | 派 SO、价格复制、唯一性、同法人守卫、变更传播 | 不写 SQL DDL、不直接写发票 |
| `meta/services/internal_iso_actions.py` | Action handler：`create_internal_so` | 不承载业务规则，规则下沉到 service |
| `meta/core/interceptors/internal_iso_guard_interceptor.py` | 价格只读、pair 锚点、直发链路守卫 | 不重算金额、不写单据 |
| `meta/services/internal_iso_match_service.py` | 薄封装 `match()` + 在途/短收/超开清单 | 不复制匹配算法 |

### 3.2 修改文件

| 文件 | 改动 |
|---|---|
| `meta/services/bo_action_registrations.py` | 注册 `purchase_order.create_internal_so` |
| `meta/services/vendor_invoice_match_service.py` | `_resolve_match_mode` 放行 `shipment_based`；`_match_line` 增加发货行分支 |
| `meta/services/internal_trade_policy.py` | 补 `resolve_title_transfer_point` / `is_drop_ship` / `plan_return_legs` 的服务层适配（纯函数已在） |
| `meta/services/sales_order_guard_service.py` | 追加 `SO_INTERNAL_PRICE_READONLY` / `SO_INTERNAL_PAIR_LOCKED` / `PAIR_SAME_LEGAL_ENTITY` 错误码 |
| 单据类型数据 | `INTERNAL_PO` / `INTERNAL_SO` 种子 + 编号配置 + 系统参数 `iso_title_transfer_point` |

---

## 4. 关键流程

### 4.1 派 SO（P2-2）

```
Action: purchase_order.create_internal_so(po_id)
  → preconditions: PO 状态 confirmed、类型 INTERNAL_PO、无既有 SO
  → BEGIN IMMEDIATE
  → 校验：同租户、双方 LE 不同、币种一致
  → 建 SO 头：source_purchase_order_id = po_id
  → 逐行建 SO 行：qty / uom / unit_price / tax_code_id 复制
                  price_source='internal_po'
                  price_trace={po_id, po_line_id, po_unit_price, snapshot_at}
                  source_purchase_order_line_id = po_line_id
  → COMMIT
  → after_action: 履约状态重算
```

幂等：唯一索引冲突时返回既有 SO（`idempotent=True`），不抛 500。

### 4.2 价格只读（P2-2）

- 拦截器在 `sales_order_line` 的 `crud_update` / 行编辑动作前判断：
  - `price_source='internal_po'` 且 `unit_price` 有变化 → `SO_INTERNAL_PRICE_READONLY`
- 不新增字段；不改 `sales_order_pricing_service` 的取价算法，仅阻止写回。

### 4.3 pair 锚点（P2-3）

```
parse_pair(invoice_line) → pair | None
  AR: order_line_id → sales_order_line → source_purchase_order_line → pair
  AP: order_line_id / schedule_id → purchase_order_line → source_so_line? → pair
  直发 AP: shipment_line_id → delivery_line → SO line → pair
```

- 解析函数只此一份，放 `internal_iso_pairing_service.py`；失败返回 `None`，调用方进 exception，不阻断。
- 拦截器校验：锚点所属 pair 必须与发票头/行预期 pair 一致，否则 `PAIR_ANCHOR_MISMATCH`。

### 4.4 `shipment_based` 匹配（P2-3）

- `_resolve_match_mode`：内部 pair 且无收货事实时允许 `shipment_based`。
- `_match_line` 新分支：数量取 `vendor_invoice_line.qty` 与 `shipment_line.qty` 比较；守卫发货行 → SO 行 → pair。
- 不修改现有 `gr_based` / `po_based` 分支。

### 4.5 匹配重算（P2-4）

- `internal_iso_match_service.recompute(po_id)` = 读取 pair 相关单据 → 调用 `match()` → 汇总三类清单。
- 清单只读派生，不建表：在途 = 发货 − 收货；短收 = 已完结且收货 < 发货；超开 = 开票 > 履约。

---

## 5. 错误码

| 错误码 | 触发 | 层 |
|---|---|---|
| `PAIR_SAME_LEGAL_ENTITY` | 派 SO 时双方同一法人 | service |
| `SO_INTERNAL_PRICE_READONLY` | 改 internal_po 行价 | interceptor |
| `SO_INTERNAL_PAIR_LOCKED` | SO 单方取消 / 加行 | interceptor |
| `PAIR_ANCHOR_MISMATCH` | 发票行锚点跨 pair | interceptor |
| `PAIR_NOT_FOUND` | 解析失败（进 exception，不抛） | service |

---

## 6. 测试策略

- 纯函数：`test_internal_iso_policy.py`（已存在，继续扩展）。
- 服务层：新建 `test_internal_iso_pairing.py` / `test_internal_iso_match.py` / `test_internal_iso_fulfillment.py`，复用 `meta/tests/conftest.py` 的共享 app fixture。
- Schema：`test_internal_trade_ssot.py` 扩展扫描（无 `is_internal`、新字段存在）。
- 迁移：沿用 `test_migration_*` 漂移测试，保证 `generated_schema.sql` 与迁移零差异。
- 命令：`python d:\filework\test.py --root d:\filework\excel-to-diagram --file <逗号分隔路径>`。

---

## 7. 分期

| 阶段 | 范围 | 出口 |
|---|---|---|
| P2-2 | 动作注册 + 配对服务 + 价格只读 + 变更传播 | T1–T4、T16、T18 |
| P2-3 | `shipment_based` + pair 解析 + 锚点守卫 + arrival | T6、T7、T9–T11、T17 |
| P2-4 | 重算 + 三类清单 | T5、T19 |
| P2-0 尾 | 退货成对编排 | T12 |
| P2.5 | 链式直发桥接 | T13–T15 |

门户另立 [`spec-supplier-portal-2026-11-20.md`](../spec-supplier-portal-2026-11-20.md)，不混入本计划。
