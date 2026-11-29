# 待开票台账（Supplier Uninvoiced Ledger）实施方案 v2 — 单一事实审视版

- 日期：2026-11-29
- 状态：M0、M1、M2 已实现（M0 `f8c639fd` / M1 见 §7.3 / M2 见 §7.4，2026-11-29）；M2.5（P0 细化，§12.2）已规划未实现；M3–M5 待做
- 变更（v2 → v2.1，2026-11-29）：新增 §12 头部产品对标与细化（P0 = M2.5 / P1 并入 M3 / P2 不排期），补 F14–F15 单一事实、验收 6–7、`OQ-9`/`OQ-10` 及建议默认值；不改任何已实现契约
- 变更（v1 → v2）：
  1. 匹配模式下沉：新增 `vendor_accounts.invoice_match_mode`（供应商级默认），解析链收敛到唯一入口。
  2. 台账改「三桶」：暂估只认收货事实，订单口径只做催票提醒。
  3. 可开票余量改为**视图为唯一算术真源**，`_open_qty()` 改为读视图（v1 的「视图 + parity 测试」降级为过渡方案）。
- 依据：Part 1 / Part 2 / Part 3 研究；`spec-vendor-invoice-object-model-2026-11-11.md` §22.8 G-5；
  `meta/migrations/v272__vendor_invoice_payable_views.py`

---

## 0. 实现契约摘要

**目标**：按锚点给出「还差多少没开票」，并区分「可计提（已收货）」与「仅催票（未收货）」。

**四个交付物**

| # | 内容 | 位置 |
|---|---|---|
| D1 | 视图 `v_supplier_uninvoiced_line`（**唯一算术真源**） | `meta/migrations/v405__supplier_uninvoiced_view.py` |
| D2 | `_open_qty()` 改读视图，保留锚点路由与状态守卫 | `meta/services/vendor_invoice_match_service.py` |
| D3 | 供应商级模式字段 + 解析链唯一入口 | `v406__vendor_account_invoice_match_mode.py` + `vendor_account.yaml` + 同服务 |
| D4 | 台账取数服务 + 开票动作 + 页面/菜单 | `meta/services/supplier_uninvoiced_service.py` 等 |

**三条硬约束**

1. 余量算术（基数 / 已开票量 / 余量）**只在 D1 出现一次**；Python 不再计算，只读取。
2. 匹配模式**只在 `_resolve_match_mode` 解析一次**；供应商字段与参数表都只是它的输入。
3. 桶语义（可计提 / 仅催票 / 超开）**只在 `classify_bucket()` 出现一次**；SQL 不做 CASE 分桶。

**非目标**：对账单确认、容差多级审批流（例外队列与处置码在 M3，见 §12.3）、ERS、付款冻结联动、委外（B5）纳入台账、GR/IR 期间暂估（M5）。

> 头部产品对标与细化（P0 / P1 / P2）见 §12；各待决项建议默认值见 §12.4。

**向前兼容**：M5 暂估所需的计价 / 时点 / 适用性列在 §2.5 一次性预留进视图；M5 只做「期间快照 + 次期冲回」，不新增余量算术。

---

## 1. 单一事实清单

| # | 事实 | 唯一 owner | 消费方 | 明确禁止 |
|---|---|---|---|---|
| F1 | 可开票基数 `base_qty` | 视图 `v_supplier_uninvoiced_line` | `_open_qty()`、台账、导出 | Python/前端重算；任何 SQL 第二处 |
| F2 | 已开票量 `consumed_qty` | `v_doc_flow_consumed_qty`（既有） | 视图 | 直接读 `doc_flow_edges` 自算 |
| F3 | 可开票余量 `open_qty` | 视图（`base − consumed`，可负） | `_open_qty()`、台账 | `_open_qty()` 保留旧公式 |
| F4 | 匹配模式 | `_resolve_match_mode()` | 建单、匹配、台账激活标记 | SQL 复制 specificity；前端判断 |
| F5 | 供应商默认模式 | `vendor_accounts.invoice_match_mode` | F4 | 在发票头/客户档案冗余 |
| F6 | 桶语义 | `classify_bucket()` | 台账分区、导出 | SQL `CASE` 分桶 |
| F7 | 负余量告警 | 视图 `open_qty < 0` | 台账、`v_vendor_invoice_negative_open` | v272 旧公式（本次退役）|
| F8 | 供应商 ↔ 账户映射 | 视图内一次性 join（`vendor_accounts` / `party_relations`）| 各分支共用 | 每个分支各写一份 join |
| F9 | 草稿在途量 `draft_qty` | 视图（`vendor_invoice_lines` 聚合）| 台账 | 前端自行统计 |
| F10 | 计价单价 `valuation_price` / `price_source` | 视图（PO 行单价 / 寄售消耗行单价）| 台账、M5 暂估 | 暂估引擎自算单价；与 `_resolve_match_pricing_mode` 不一致的取价 |
| F11 | 会计时点 `posting_date` | 视图（收货日 / 消耗日）| 台账期间过滤、M5 期末截止 | M5 用 `created_at` 近似 |
| F12 | 暂估适用性 `accrual_eligible` | 视图 | M5 计提范围 | 按 `basis` 在 M5 再推断一次 |
| F13 | 暂估金额 `open_amount` | 视图（`open_qty × valuation_price`）| M5 计提 | M5 再乘一次单价 |
| F14 | 账龄分桶 `aging_bucket` | `classify_aging(row, as_of)`（M2.5 新增）| 台账行、KPI | SQL `CASE` 分桶；前端自算天数 |
| F15 | 容差判定（预留，M3）| `evaluate_tolerance()`（M3 落 owner）| 例外队列、`metrics.exception_rate` | 在动作里内联阈值比较；两处各写一份 |

**审视结论**：F1–F3、F7、F10–F13 集中在 D1（含 M5 预留的计价/时点/金额），F4–F5 集中在 D3，F6 集中在服务，F14–F15 集中在 M2.5/M3 服务（§12）。全表无「同一事实两个 owner」。

---

## 2. D1：视图 `v_supplier_uninvoiced_line`

### 2.1 粒度与字段

一行 = 一个可开票锚点。部分开票多次仍一行，`consumed_qty` 累加。

| 列 | 含义 | 说明 |
|---|---|---|
| `id` | `source_object || ':' || source_line_id` | 主键 |
| `source_object` | `purchase_order_schedule` / `receipt_line` / `shipment_line` / `consignment_settlement_line` | 4 类（B5 见 §2.4）|
| `source_line_id` / `source_doc_id` / `source_doc_no` | 锚点行 / 单据 / 单号 | |
| `match_mode` | 该锚点对应模式 | 常量 |
| `basis` | `po` / `receipt` / `shipment` / `consignment` | 前端激活依据 |
| `pool` | `billing` / `ap_match` | |
| `supplier_account_id` / `supplier_party_id` | 供应商 | 见 F8（视图内一次 join）|
| `item_id` / `uom_id` / `order_id` / `order_line_id` / `schedule_id` | 维度 | |
| `base_qty` | 可开票基数 | B1–B4 公式 |
| `consumed_qty` | 已开票量（含红字） | F2 |
| `open_qty` | `base_qty − consumed_qty`（**可负**） | F3 |
| `draft_qty` | 草稿/已提交在途 | 不减 open |
| `valuation_price` | 计价单价（单据币种）| 见 §2.5；不可得时 NULL |
| `price_source` | `po` / `consumption` | 与 `_resolve_match_pricing_mode` 对齐 |
| `currency_code` | 单据币种 | PO 头 `currency_id` → `currencies`；取不到按本位币 |
| `exchange_rate` | 记账汇率 | PO 头 `exchange_rate`，空按 1 |
| `posting_date` | 会计时点 | B2 收货日 / B4 消耗日；B1、B3 为 NULL |
| `accrual_eligible` | 是否 GR/IR 计提对象 | 0/1，见 §2.5 |
| `open_amount` | `open_qty × valuation_price`（可负）| `valuation_price` 为空时为 NULL |
| `anchor_status` / `promised_date` / `tenant_id` | 筛选维度 | |

### 2.2 四个分支

| 分支 | `source_object` | `basis` / `pool` | `base_qty` |
|---|---|---|---|
| B1 | `purchase_order_schedule` | `po` / `billing` | `MAX(promised_qty − COALESCE(returned_qty,0), 0)` |
| B2 | `receipt_line` | `receipt` / `ap_match` | `MAX(qty_received − IF(rejection_disposition IN ('return_to_supplier','scrap'), qty_rejected, 0), 0)` |
| B3 | `shipment_line` | `shipment` / `ap_match` | `MAX(qty, 0)` |
| B4 | `consignment_settlement_line` | `consignment` / `ap_match` | 消耗行 `qty`（经 `consumption_line_id` join）|

- B2 处置常量必须与 `NON_INVOICEABLE_DISPOSITIONS`（L281）一致；`concession` / `rework` 的拒收量仍可开票。
- B4 映射与 `_consignment_consumption_line()`（L586-595）同口径。

### 2.3 consumed 写法（性能与正确性）

**不用**全局 CTE（会把 `doc_flow_edges` 全表聚合），用**关联子查询**：

```sql
COALESCE((SELECT SUM(c.consumed_qty)
            FROM v_doc_flow_consumed_qty c
           WHERE c.source_bo = 'receipt_line'
             AND c.source_id = CAST(l.id AS TEXT)
             AND c.pool = 'ap_match'), 0) AS consumed_qty
```

理由：单锚点 lookup 时 `WHERE source_bo/source_id/pool` 走 `idx_doc_flow_source`；
列表时按行求值，行为与既有 `_consumed_qty()`（L602-609）完全一致。
（直接 `LEFT JOIN v_doc_flow_consumed_qty` 而不聚合会在多 `source_item` 时**行放大**，
v272 即有此隐患，本次以子查询固化。）

### 2.4 B5（委外收货行）为何不纳入

`_subcontract_delivery_line()`（L548-567）：委外收货行不进 `receipt_lines`，发票行把
`delivery_lines.id` 存进 `receipt_line_id`；而 `_open_qty()` 的 gr_based 分支只查
`receipt_lines`，对委外锚点**恒返回 0**，说明委外走一次性校验（R-OS-17），不是余量模型。

⇒ 若把 B5 并入视图，`_open_qty()` 会从 0 变成非零，**改变匹配/写边行为**。
故 M0–M2 排除 B5；待 `V-2`（委外实际校验语义）确认后单列一期。

### 2.5 暂估兼容列（M5 预留，本期出列不建业务）

| 列 | B1 `po` | B2 `receipt` | B3 `shipment` | B4 `consignment` |
|---|---|---|---|---|
| `valuation_price` | `purchase_order_lines.unit_price` | 同 B1（`receipt_lines` 无价格列，经 `order_line_id` 取）| 同 B1（待 M4 复核）| `consignment_consumption_lines.unit_price` |
| `price_source` | `po` | `po` | `po` | 消耗行自带 `price_source` |
| `currency_code` / `exchange_rate` | PO 头 `currency_id` / `exchange_rate` | 同 B1 | 同 B1 | 寄售结算或 PO 头（取不到按本位币，`V-9`）|
| `posting_date` | NULL | `receipts.receipt_date` | NULL（待 `V-7`）| `consignment_consumptions.consumption_date` |
| `accrual_eligible` | 0 | 1 | 0（待 `V-7`）| 1 |

口径 3 条：

1. **取价必须与匹配同源**：`_resolve_match_pricing_mode`（L786-805）返回 `receipt_price` / `manual` 时，`receipt_lines` 无价格列（已核对 YAML），故 `valuation_price` 置 NULL，**不得**改用别的价兜底；M5 遇 NULL 跳过并报 `VI_PRICE_MISSING`。
2. **`accrual_eligible` 不能由 `bucket` 推导**：B1 与 B3 都无买方收货过账事实，但 B3 仍落在「已发出未开票」里；若用 `basis != 'po'` 判计提，会把 B3 误判为可计提，生成无成本侧的暂估（账实不平）。
3. **金额同样只在视图算一次**：`open_amount = open_qty × valuation_price`（F13）；M5 的期间快照只落 `qty_snapshot` / `amount_snapshot`，不做第二次乘法。

---

## 3. D2：`_open_qty()` 改造

```python
def _open_qty(self, schedule_id=None, mode=MODE_PO_BASED,
              receipt_line_id=None, shipment_line_id=None,
              settlement_line_id=None) -> float:
    """可开票余量读取入口（G-5）。

    算术唯一实现在视图 v_supplier_uninvoiced_line；本方法只做
    ① 源单状态守卫（R-VI-38） ② 锚点 → (source_object, id) 路由 ③ 读视图。
    """
```

实现要点：

1. **状态守卫保持原顺序**：先 `_assert_source_status` / `_assert_shipment_status`，
   再读视图；守卫抛错行为不变（B1 的 PO 必须 `confirmed`，B2 的收货单必须 `posted`）。
2. **路由表**：`schedule_id → ('purchase_order_schedule', id)`、
   `receipt_line_id → ('receipt_line', id)`、`shipment_line_id → ('shipment_line', id)`、
   `settlement_line_id → ('consignment_settlement_line', id)`。
3. **结果**：`SELECT open_qty FROM v_supplier_uninvoiced_line WHERE source_object=? AND source_line_id=?`；
   无行返回 `0.0`（与现状一致：锚点不存在 / 不可开票 ⇒ 0）。
4. **签名字面量不变**，`_open_qty_for()`（L684-688）、`_anchor_targets()`（L690-698）**不改**。
5. **docstring 必须更新**：原「唯一实现」表述改为「唯一算术在视图，本方法只读」，
   否则后来者会据旧注释再写一份。

**风险与对策**

| 风险 | 对策 |
|---|---|
| 视图未建（迁移未跑）| 迁移列在部署清单最前；缺失时抛明确错误（`VI_LEDGER_VIEW_MISSING`），不静默回退旧公式 |
| 行为漂移 | 以既有 `meta/tests/service/test_vendor_invoice_match_*.py`、`test_consignment_settlement_match.py`、`test_subcontract_settlement_invoice.py` 全绿作为回归证据 |
| 单锚点查询性能 | 关联子查询 + `idx_doc_flow_source`；M0 用 `EXPLAIN QUERY PLAN` 取证 |

---

## 4. D3：匹配模式（供应商级）

### 4.1 新字段

- `vendor_accounts.invoice_match_mode`：TEXT，可空，枚举
  `po_based / gr_based / shipment_based / consignment_based`，空 = 继承参数。
- YAML：`meta/schemas/vendor_account.yaml` 加字段 + `ui.widget: select`；
  `semantics.meaning: 默认发票匹配模式`；缺失时前端显示「继承组织参数」。

### 4.2 解析链（唯一入口，改 `_resolve_match_mode` L742-758）

```
1 发票头 match_mode 快照（已存在）
2 supplier_account_id → vendor_accounts.invoice_match_mode
3 control_parameter_defs: vi_match_mode（org × 单据类型 × 行类型 × 物料组）
4 def.default_value → po_based
```

实现：在第 2 步插一个 `_supplier_match_mode(supplier_account_id)` 查询；
**不改** `DIMENSION_FIELDS` / `rule_scenarios.py`（那会牵动发布审计键闭合校验）。

批量版（台账用）：`_resolve_match_modes(supplier_ids: list) -> dict`，
一次 `IN` 查询 + 一次参数解析，供一页几十个供应商复用，避免 N+1。

---

## 5. D4：台账取数服务与三桶

### 5.1 桶（唯一 owner：`classify_bucket()`）

| `bucket` | 判据 | 是否计提 | 建议编号 |
|---|---|---|---|
| `uninvoiced_receipt` | `basis != 'po'` 且 `open_qty > 0` | **是**（暂估依据）| — |
| `invoiced_unreceived` | `open_qty < 0` | 冲减暂估 | — |
| `ordered_unreceived` | `basis == 'po'` 且 `open_qty > 0` | **否**，仅催票 | `R-UNINV-09` |

`R-UNINV-09`：`ordered_unreceived` 桶在页面与导出中必须携带「不计提应付」标识，
禁止被任何报表当作暂估金额汇总。

`bucket`（催票分区）与 `accrual_eligible`（计提资格）是**两个正交判据**：前者决定页面分区，后者决定 M5 计提范围。汇总暂估金额只能用后者，禁止复用前者。

### 5.2 取数服务 `SupplierUninvoicedService`

`meta/services/supplier_uninvoiced_service.py`：

```
list(filters, page) -> {rows, totals, mode_summary}
  filters: supplier_account_id(必填) | supplier_party_id, date_from/date_to(必填),
           basis[], bucket[], item_id, min_open_qty/max_open_qty, keyword
  rows: 视图直接分页（open_qty 可在 SQL 过滤/排序 —— 因为 F3 已在视图）
  后处理两步（都在本服务，不复制到前端）：
    ① _resolve_match_modes(supplier_ids) → 标记 is_active_basis
       （激活 = row.basis == 该供应商解析出的 mode 的 basis 映射；非激活行默认不展示，
         仅「诊断模式」开关时返回，用于排查历史混用）
    ② classify_bucket(row) → bucket
  totals: 按 (basis, bucket) 分组小计；**不提供跨组合计**（接口层面不返回总和字段）
```

**为什么不纯 view BO**：激活标记依赖 F4（Python 解析），SQL 复制 specificity 即违反 F4。
平台支持 `MetaListPage + customFetcher`（见 `.trae/rules/scenarios/5-development/meta-ui-view-config.md`），
故列表走定制取数端点 `GET /api/supplier_uninvoiced/list`，权限码 `supplier_uninvoiced:read`。

> P0 细化（`as_of` 基准日 / `aging_bucket` 四桶 / `metrics` 指标卡）**尚未实现**，契约见 §12.2。
> `aging_bucket` 只做行级维度与 KPI 分组，**不进** `totals` 分组键（仍为 `basis × bucket × currency_code`）。

### 5.3 模式漂移检测（`R-UNINV-08`，仅告警）

同一 PO 计划行（或收货行）在 `billing` 与 `ap_match` 两个池**同时有消耗** ⇒ 模式被切换过。
检测 SQL 只读 `v_doc_flow_consumed_qty`，输出到台账「诊断」分区；不拦截任何写入。
owner = `SupplierUninvoicedService.detect_mode_drift()`（唯一）。

---

## 6. 开票动作

`meta/services/supplier_uninvoiced_actions.py`：注册 `supplier_uninvoiced.generate_invoice`。

| 项 | 契约 |
|---|---|
| 入参 | `source_object`、`source_line_id`、`qty?`、`unit_price?`、`invoice_date?`、`dry_run?` |
| 余量校验 | 调 `_open_qty_for()`（即 D2 视图读取），`0 < qty ≤ invoiceable_qty`；**不读前端传的余量** |
| 建单 | 委派既有创建路径 + `VendorInvoiceAmountService` 计价；**禁止**本动作内写 INSERT |
| 锚点落列 | 按 `line_source_policy.invoice`（`vendor_invoice.yaml` L1129-1136）落对应锚点字段 |
| 幂等 | **不回写锚点、不落已开票标记**；重复保护依赖 `uq_vendor_invoice_no` + `R-VI-14` |
| 草稿 | 创建为 `draft`，不写 `ap_match` 边 ⇒ 台账 `open_qty` 不变，仅 `draft_qty` 增加（页面文案必须写明）|
| `dry_run` | 只算余量与金额，不落库 |

---

## 7. 迁移与部署顺序

| 步 | 内容 | 幂等 |
|---|---|---|
| 1 | `v405__supplier_uninvoiced_view.py`：建 `v_supplier_uninvoiced_line`（B1–B4 + §2.5 兼容列）| `DROP VIEW IF EXISTS` + CREATE |
| 2 | 同迁移：`v_vendor_invoice_negative_open` 改指向
`SELECT ... FROM v_supplier_uninvoiced_line WHERE open_qty < -0.000001`（退役 v272 重复公式）| 同上 |
| 3 | `v406__vendor_account_invoice_match_mode.py`：加 `invoice_match_mode` 列（可空）+ 注册枚举 `vendor_invoice_match_mode` | `PRAGMA table_info` 判断 |
| 4 | `vendor_account.yaml` 字段 + `vendor_invoice` 服务解析链 | — |
| 5 | 菜单 `supplier-uninvoiced-ledger`：`v407__supplier_uninvoiced_ledger_menu.py`（权限码 + custom_page 菜单 + admin 授权）+ 登记 `init_menu_permissions.py` 的 `MIGRATION_OWNED_MENUS` | 查库确认，不信脚本输出 |

顺序要求：**1 必须先于服务上线**（D2 依赖视图）；3 必须先于 4（服务读列）。

### 7.1 M0 施工清单（每步独立验证，不信 exit 0）

| # | 文件 | 动作 | 验证 |
|---|---|---|---|
| 1 | `meta/migrations/v405__supplier_uninvoiced_view.py`（新建）| `DROP VIEW IF EXISTS` + `CREATE VIEW v_supplier_uninvoiced_line`（B1–B4 + §2.5 列）| `SELECT COUNT(*), SUM(base_qty), SUM(open_qty)` 与分分支手算值比对 |
| 2 | 同迁移 | `v_vendor_invoice_negative_open` 改指向 `open_qty < -0.000001` | 新旧视图行数/金额比对；差异行逐条解释（v272 基数未区分处置）|
| 3 | `meta/migrations/v406__vendor_account_invoice_match_mode.py`（新建）| `ALTER TABLE vendor_accounts ADD COLUMN invoice_match_mode VARCHAR(20)` + 幂等注册枚举 `vendor_invoice_match_mode` | `PRAGMA table_info(vendor_accounts)` 看到列；`enum_values` 有 4 值 |
| 4 | `meta/schemas/vendor_account.yaml` | 加字段（四模式 enum，可空=继承）| 跑 `test.py --single meta/tests/service/test_match_mode_resolution.py` |
| 5 | `vendor_invoice_match_service.py` | `_resolve_match_mode` 插入供应商层；新增 `_resolve_match_modes(supplier_ids)` 批量版 | 四层链单测；批量与单个结果逐一一致 |
| 6 | 同文件 | `_open_qty` 改读视图（签名、状态守卫顺序不变）| 既有 match / consignment / subcontract 测试全绿 |
| 7 | — | `EXPLAIN QUERY PLAN` 取证 | 单锚点 lookup 走 `idx_doc_flow_source`，无全表聚合 |

**M0 完成定义**：1–7 全过 + 验收 1 取证（改造前 `_open_qty` 基线快照 vs 视图数值逐一相等）。

### 7.2 实施记录（M0，2026-11-29，commit `f8c639fd`）

| 项 | 结果 |
|---|---|
| 迁移号 | 目录扫描最大 v404 ⇒ 本次实际为 `v405` / `v406`（原计划占位 `v3xx` 已按实际更新）|
| §2.5 预留列 | F10–F13（`valuation_price` / `price_source` / `posting_date` / `accrual_eligible` / `open_amount`）已随视图一次性出列 |
| v406 附带 | 加列之外幂等注册枚举 `vendor_invoice_match_mode`（4 值）；`vendor_account.yaml` 补 `value_help.source` 以满足 Schema Lint LINT-2 |
| 新增测试 | 24 passed：视图 11 + v406 列/枚举 3 + 模式解析 10 |
| 回归 | 既有 10 个相关测试文件全绿（match 34 / gaps 15 / consignment match 9 / adjustment / subcontract 7 / consignment consumption 12 / receipt reversal 11 / schedule 13 / reversal platform 9 / guard 20）|
| 性能 | `EXPLAIN QUERY PLAN`：consumed 子查询走 `idx_doc_flow_source`（`source_bo=?`）+ 自动部分覆盖索引；四分支均主键 `rowid` lookup，无全表聚合 |
| Schema | `sync_schema --check` drift 0；Lint LINT-1–7 全绿 |
| 验收 1 取证方式 | **如实标注**：未单独留存「改造前 `_open_qty` 基线快照」，本次以「既有 match / consignment / subcontract 测试在改造后全绿」作为回归等价证据（等价性来自回归，而非快照逐一比对）；如需严格快照比对，另开一项补做 |

**已知留项（不影响 M0 验收）**：`vendor_invoice_match_service.py` 顶部 `POOL_AP_MATCH, POOL_BILLING` 导入在 `_open_qty` 改读视图后已无内部使用；`qty_invoiceable()` 全仓无调用方。两者记为可选清理，不在 M0 改动范围。

### 7.3 实施记录（M1，2026-11-29）

| 项 | 结果 |
|---|---|
| 取数服务 | `meta/services/supplier_uninvoiced_service.py`：SQL 只下推可下推条件（org / 供应商 / 日期 / basis / 金额 / 关键词），行级 `classify_bucket()` 后过滤 + 切片分页；`totals` 按 `(basis, bucket, currency_code)` 分组，**不提供跨组合计** |
| 定制 API | `meta/api/supplier_uninvoiced_api.py`：`GET /api/supplier_uninvoiced/list`、`GET /api/supplier_uninvoiced/mode-drift`；`require_permission('supplier_uninvoiced:read')`；响应 `{items,total,page,page_size,totals,mode_summary}` |
| 双注册 | `meta/core/app_builder.py` 与 `meta/server.py:create_app` **同址** `register_blueprint`（生产入口是显式注册，缺 server.py 会 404） |
| 日期口径（补 V-10） | 过滤取 `date(COALESCE(posting_date, promised_date))`：B2 用收货日、B4 用消耗日、B1 用承诺日；**B3（发货行）两列皆空 ⇒ 带日期过滤时不出现**（M1 取舍，B3 语义待 M4 / V-2 复核）|
| 激活口径 | 行不复制 specificity：无供应商锚点的行以哨兵 `0` 走 `_resolve_match_modes` 取组织默认；非激活 basis 行默认剔除，`include_inactive=1` 仅诊断可见（`is_active_basis` 标记）|
| 菜单/权限 | `v407__supplier_uninvoiced_ledger_menu.py`：权限码 `supplier_uninvoiced:read` + custom_page 菜单 `supplier-uninvoiced-ledger`（`/purchase/supplier-uninvoiced-ledger`）+ admin 授权 + `menu_permissions` 同步；菜单为 migration-owned，已登记 `MIGRATION_OWNED_MENUS` |
| 前端 | `src/services/supplierUninvoicedService.js`；`src/views/Purchase/SupplierUninvoicedLedger.vue`（三桶分区 + 组合合计 + 缺估价提示 + 负余量「不计提应付」+ 诊断开关）；静态路由登记 `src/router/modules/business.js` 与 `dynamicRoutes.js` 两个 Set（eslint 0 error）|
| 新增测试 | 19 passed：服务 10（三桶/激活/过滤/分页/视图缺失/漂移）+ API 5（403/200/400×2/drift）+ v407 迁移 4（幂等/父菜单兜底/缺表不静默/回滚）|
| 回归 | `test_report_view_config`、`test_menu_visibility_h2_h3`、`test_integration_metadata_consistency` 全部通过（覆盖菜单白名单与可见性）|
| 既有失败（与本变更无关） | `meta/tests/service/test_inventory_aging.py` 的 v224 回填用例报 `no such column: custodian_party_id`：`meta/services/inventory_aging_service.py` 有**其他会话未提交改动**（KEY_COLUMNS 新增该列），而测试夹具 `meta/tests/inventory_test_doubles.py` 的 SCHEMA 未同步；不在 M1 改动范围 |

**M1 遗留说明**：`V-5` 结论 —— 视图由 migration 创建，不注册 BO `view_definition`，取数服务直接读视图；`R-UNINV-09`（已开票未收货不计提应付）在页面组标题与「计提」列双标识。

### 7.4 实施记录（M2，2026-11-29）

| 项 | 结果 |
|---|---|
| 动作注册 | `meta/services/supplier_uninvoiced_actions.py` 注册 `supplier_uninvoiced.generate_invoice`，由 `bo_action_registrations.register_all_bo_actions()` 接入；`supplier_uninvoiced` 非 BO，动作走通用 `POST /api/v2/action/<action_id>`，不走 `/bo/<type>/...` |
| 权限 | 复用既有 `vendor_invoice:create`（不新增迁移、不改已应用 v407） |
| 参数 / 校验 | `source_object, source_line_id, qty?, unit_price?, invoice_date?, supplier_invoice_no?, dry_run?`；`qty` 默认视图 `open_qty`，校验 `0 < qty ≤ open_qty`（`_open_qty_for` 状态守卫 + 读视图，本动作不重算余量）；`unit_price` 默认 `valuation_price`，为空报 `price_required` |
| 金额 | 统一 `VendorInvoiceAmountService.preview_line_values`，返回 `net_amount / tax_amount / gross_amount / tax_rate_percent`；不复制计价逻辑 |
| 建单 | 委派既有 `VendorInvoiceMatchService._insert_header/_insert_lines`（`negate=False, match_status=unmatched, link_original=False`）；头部 `status=draft`、`match_pricing_mode=manual`、`match_mode=视图值`；锚点落列按 `line_source_policy.invoice` |
| 幂等 / OQ-8 | 不写回源单；草稿不落消耗边 ⇒ `open_qty` 不变，过账写 `ap_match` 消耗边后才下降（测试取证） |
| B3 发货行 | `line_source_policy.invoice` 暂无 `shipment_line`，本动作返回 `anchor_unsupported`（暂不支持），待 `V-7` / M4 复核；前端该行显示「发货行待 V-7」 |
| 前端 | `src/views/Purchase/SupplierUninvoicedLedger.vue`：行内「开票」→ 预填对话框（`dry_run` 取可开票量/单价/金额/提示，可改数量·单价·日期·供应商发票号），保存草稿后刷新列表；`src/services/supplierUninvoicedService.js` 补动作端点说明（调用走 `useBoAction`）|
| 新增测试 | 12 passed：`dry_run` 预填 / 建单头行金额与状态 / 订单计划锚点 / 草稿不占量→过账后下降 / 超量 / `qty=0` / 手工单价 `price_source=manual` / 缺单价 / 发货行不支持 / 未知锚点 / 注册元数据 / handler 信封 |
| 回归 | 79 passed：`test_supplier_uninvoiced_service`、`test_supplier_uninvoiced_api`、`test_supplier_uninvoiced_view`、`test_supplier_uninvoiced_ledger_menu`、`test_vendor_invoice_match`、`test_vendor_invoice_match_gaps` |
| 夹具 | `meta/tests/factories/_vendor_invoice_helpers.py` 的 `purchase_order_lines` 增 `description / tax_code_id`，`seed_purchase_order` 增同名可选参数（默认 None，向后兼容）|

---

## 8. 测试与验收

| 层级 | 文件 | 覆盖 |
|---|---|---|
| 视图 | `meta/tests/migrations/test_supplier_uninvoiced_view.py` | B1–B4 基数；红冲后 consumed 回落；`concession` 不减基数；`open_qty` 可负；多 `source_item` 不放大行数；§2.5 兼容列（`accrual_eligible` 四分支、`posting_date` 非空规则、`open_amount` 符号随 `open_qty`）|
| 服务 | `meta/tests/service/test_supplier_uninvoiced_service.py` | 三桶判定；激活 basis；`totals` 无跨组合计；`R-UNINV-08` 漂移检出 |
| 回归 | 既有 `test_vendor_invoice_match_*.py` / `test_consignment_settlement_match.py` / `test_subcontract_settlement_invoice.py` | `_open_qty` 改读视图后**全部绿**（关键证据）|
| 模式 | `meta/tests/service/test_match_mode_resolution.py` | 快照 > 供应商 > 参数 > 默认；批量版与单个版一致 |
| API | `meta/tests/api/test_supplier_uninvoiced_api.py` | 必填筛选缺失报错；分页；权限码 |
| 动作 | `meta/tests/service/test_supplier_uninvoiced_actions.py` | `dry_run` 预填；锚点建草稿；超量/缺价拒绝；草稿不占量、过账后下降；发货行暂不支持 |

**验收 5 条**

1. 四模式部分开票 / 超开 / 红冲下，台账 `open_qty` 与改造前 `_open_qty()` 的数值逐一相等（用改造前的实现跑基线快照对比）。
2. 台账「开票」→ 过账后该行 `open_qty` 立即下降对应数量；`draft` 状态不下降。
3. 已收货未开票行可标记为暂估计提依据；未收货行（`ordered_unreceived`）不出现计提标识。
4. 服务供应商设 `invoice_match_mode` 后，台账默认只显示该模式锚点，切「诊断模式」可见全部。
5. `SUM(open_amount) WHERE accrual_eligible=1` 按 (supplier, currency) 可算且与逐行手算一致（本期只验视图侧可算性，不建计提批次）。
6. `as_of` 与账龄：给定 `as_of=T`，行集与 `date_to=T` 完全一致（同一 `COALESCE(posting_date, promised_date)` 口径，不引入第二套日期规则）；响应回显 `as_of` / `generated_at`；`aging_bucket` 四桶行数之和 = 行总数，且 `totals` 组数不随账龄增加。
7. `metrics`：`stp_rate` / `exception_rate` / `avg_aging_days` / `draft_count` 与逐行手算一致；不得跨供应商合并返回。

运行：`python d:\filework\test.py --single <path>`（禁用 pytest）。

---

## 9. 分期

| 期 | 内容 | 出口条件 |
|---|---|---|
| **M0** | 迁移 1–3 + 视图 + `_open_qty` 改读 + 回归全绿 + EXPLAIN 取证 | 验收 1 通过 |
| **M1** | 解析链 + 台账服务 + 定制取数 + 页面/菜单 + 三桶 | 验收 2、3 通过 |
| **M2** | `generate_invoice` 动作 + 预填 | 验收 2 闭环 |
| **M2.5（P0 细化）** | `as_of` 基准日 + 账龄四桶（F14）+ `metrics` 指标卡 + 草稿「提交」入口（复用 `vendor_invoice.submit`）| 验收 6、7 通过；无新迁移、无新动作 |
| **M3（挂起）** | 例外归属 / 处置（`exception_owner`、`exception_disposition`）+ 容差（供应商级、金额/百分比双基准，F15）+ 超差「冻结 + 例外队列」+ 例外页 / 例外率指标 | 需 `OQ-6`/`OQ-9`/`OQ-10` 结论（§12.4 已给建议默认值），且必须同批交付 |
| **M4（挂起）** | B5 委外 + `shipment_based` 语义复核 | 需 `V-2` 结论 |
| **M5（后置）** | GR/IR 期间暂估：`grir_accrual_run/_line` + 期末截止 + 次期红冲（§11）| 验收 5；`V-7`、`V-8` 有结论 |

---

## 10. 待决

| 编号 | 问题 | 阻塞 |
|---|---|---|
| `OQ-6` | 例外是否必须指派责任人 | M3 |
| `OQ-7` | 是否永远不做「对账确认」| 若要做需新 BO，成本量级不同 |
| `OQ-8` | 业务是否接受「草稿不占可开票量」| M2 文案 |
| `V-1` | `receipts.supplier_party_id → vendor_accounts.id` 的关联路径（经 `party_relations`）| B2/B3 供应商列 |
| `V-2` | 委外实际校验语义（R-OS-17）| M4 |
| `V-5` | ~~BO 是否要求 `view_definition`~~ **已决（M1）**：视图仅由 migration 创建，不注册 BO `view_definition`，取数服务直接读视图 | 已关闭 |
| `V-6` | 改造前 `_open_qty` 基线快照的生成方式 | 验收 1 |
| `V-7` | `shipment_based` 是否有买方入库事实（决定 `accrual_eligible`）| M5 / M4 |
| `V-8` | GR/IR 清账科目映射 owner（`AP_ACCRUAL` 分录目前无科目字段）| M5 |
| `V-9` | 取不到币种/汇率时的兜底（B4 寄售、无汇率表行）| M5 |
| `V-10` | B1/B3 无 `posting_date` 时的日期口径（M1 取 `COALESCE(posting_date, promised_date)`，B3 两列皆空 ⇒ 区间查询不出现）| M4 复核 |
| `OQ-9` | 容差默认值（金额 / 百分比）| M3 |
| `OQ-10` | 超差默认处置（冻结、价格调整、部分接受、挂起）| M3 |

> 各待决项的建议默认值与依据见 §12.4（本轮已给出，待 PM 确认后关闭）。

---

## 11. GR/IR 暂估（M5，契约预留）

**定位**：暂估是视图的**期间快照**，不是第二套余量算术。唯一数据源 = `v_supplier_uninvoiced_line WHERE accrual_eligible = 1`。

### 11.1 新增 BO（M5 交付，本期不建表）

`grir_accrual_run`（期间批次）：`id` / `period_code`（如 `2026-11`）/ `org_id` / `currency_code` / `as_of` / `status`（`draft|posted|reversed`）/ `posted_at`

`grir_accrual_line`（计提明细）：`id` / `run_id` / `source_object` / `source_line_id` / `supplier_account_id` / `item_id` / `uom_id` / `qty_snapshot` / `price_snapshot` / `amount_snapshot` / `posting_date` / `accrual_account_id` / `reversed_by_line_id`

### 11.2 `R-GRIR-01` 快照不可重算

计提行落库时必须固化 `qty_snapshot` / `price_snapshot` / `amount_snapshot`；次期冲回只按快照红字，**禁止**回读视图重算。

反例（必须写进测试）：收货行 `rejection_disposition` 由 `concession` 改 `return_to_supplier`，或 PO 计划行 `returned_qty` 增加，都会让 `base_qty` 在期间后下降；重算会使冲回 ≠ 计提，GR/IR 留残值。

### 11.3 计提范围

| basis | `accrual_eligible` | 理由 |
|---|---|---|
| `po` | 0 | 无收货事实 |
| `receipt` | 1 | 收货已过账 |
| `consignment` | 1 | 消耗时所有权转移 |
| `shipment` | 0（待 `V-7`）| 跨法人直发，买方无 GR 过账 |

### 11.4 负余量（先开票后收货）

`open_qty < 0` 的行同样进计提批次，金额为负（GR/IR 借方），不得过滤。

现状缺口：`posting_primitives.ap_accrual`（`meta/core/posting_primitives.py`）只产 `credit` 方向且 `amount <= 0` 直接跳过 ⇒ M5 需扩为 `ap_accrual` + `ap_accrual_reversal`（或加 `direction` 参数），**不得**在业务层绕过原语自行造分录。

### 11.5 期间与冲回

- 计提批次按 `posting_date` 截止取数；`posting_date IS NULL` 的行不入批次。
- `status='posted'` 后只允许整批反向（复用 `ReversalOrchestrator` + YAML `doc_effect` 声明），不允许逐行改数。
- 次期首日整批红冲；同期间重复计提由 `(period_code, org_id, currency_code)` 唯一约束硬拦。

### 11.6 勾稽验收（M5 唯一口径）

`SELECT supplier_account_id, currency_code, SUM(open_amount) FROM v_supplier_uninvoiced_line WHERE accrual_eligible = 1 GROUP BY 1,2`
= GR/IR 清账科目余额。台账与报表均不得自行复算该金额。

---

## 12. 头部产品对标与细化建议（2026-11-29）

### 12.1 对标结论

| 产品 | 相关能力 | 与本方案的关系 |
|---|---|---|
| SAP S/4HANA | GR/IR 清账科目 + MR11（期末把 GR/IR 余额重分类为暂估）| 本方案只做「期间快照 + 次期红冲」，不做 MR11 式自动重分类（§12.6）|
| Oracle Fusion Payables | 行级 `Receipt Quantity Invoiced`（收货已开票量）；容差挂在供应商站点（Supplier Site），金额与百分比双基准 | F1–F3 的行级余量与 Oracle **同构**；差距在「容差下沉供应商」，不在算术 |
| Coupa | 供应商自助门户一键 PO → 发票，由供应商侧发起 | 我们是采购方台账；供应商侧入口列为 P2 |
| 用友 | 「暂估应付单 → 财务应付单」两段式 | 与 M5「先快照暂估、票到转正式应付」一致 |
| 金蝶 | 「应付未开票明细表」（按供应商 / 期间列未开票金额）| 与 M1 的列表 + `totals` 同构；差距在账龄维度 |
| Ardent Partners 基准 | 平均 STP 38.3%，平均例外率 19.9%，最佳 11.8%，仅 4% 组织实现全自动例外处理 | 用于定 KPI 与「例外保持人工队列」的取舍 |

**三条差距**（按投入产出排序）：

1. **容差维度** —— Oracle 已把容差放到供应商站点且双基准；我们目前完全没有（P1）。
2. **例外队列与处置码** —— 行业仅 4% 全自动 ⇒ 不做全自动，做「冻结 + 人审队列」（P1）。
3. **供应商侧入口** —— Coupa 式自助开票（P2，不排期）。

行级可开票量（F1–F3）不再是差距，无需重构。

### 12.2 P0（无依赖，可立即做 = M2.5）

| # | 项 | 契约 | 明确不做 |
|---|---|---|---|
| P0-1 | `as_of` 基准日 | 新增查询参数 `as_of`（默认当天）：① 作为账龄与 KPI 的计算基准；② 作为 `date_to` 上界，**沿用** `COALESCE(posting_date, promised_date)`（不引入第二套日期口径，与 V-10 一致）；③ 响应回显 `as_of` / `generated_at` | 不做历史版本存储（视图非时态表）|
| P0-2 | 账龄四桶 | 行级 `aging_bucket ∈ {0-30, 31-60, 61-90, 90+}`，`days = as_of − COALESCE(posting_date, promised_date)`；唯一 owner `classify_aging(row, as_of)`（F14）。锚点日为空（B3）归 `unknown` 桶并在页面标注 | 不做可配置区间（先固定四桶）|
| P0-3 | KPI 指标卡 | `metrics`：`stp_rate`（本期间无需人工改动的发票行 / 全部发票行）、`exception_rate`（例外行 / 可开票行）、`avg_aging_days`、`draft_count`；公式写进服务 docstring，前端只渲染 | 不做趋势图 / 跨期间对比 |
| P0-4 | 草稿「提交」入口 | 台账草稿态行显示「待提交」，点击复用既有 `vendor_invoice.submit` / `vendor_invoice.post`（`meta/services/vendor_invoice_actions.py`）| 不新增动作、不在台账内批量过账 |

约束继承：`metrics` 不得跨供应商合并；`aging_bucket` 不进 `totals` 分组键；`stp_rate` 的分子口径必须与 `vendor_invoice` 审计字段对齐，不得用「是否例外」近似。

### 12.3 P1（并入 M3，与例外队列同批）

| # | 项 | 契约 |
|---|---|---|
| P1-1 | 容差下沉供应商级 | `vendor_accounts.invoice_tolerance_amount` / `invoice_tolerance_percent`（可空 = 继承组织参数）；owner `resolve_tolerance(supplier_account_id)`，链：供应商 → 组织参数 → 0 |
| P1-2 | 金额 / 百分比双基准 | 双基准**都超**才判超差：`exceed = (abs(diff) > amount_tol) AND (abs(diff)/ref > pct_tol)`；owner `evaluate_tolerance()`（F15），不在动作内联比较 |
| P1-3 | 超差处置：冻结 + 例外队列 | 超差**不拒绝建单**：发票置 `draft` 且落例外队列（`exception_flag=1`），合法行不受阻塞；队列清空前禁止过账 |
| P1-4 | 处置码 | `exception_owner`（责任人，OQ-6 建议必填）+ `exception_disposition ∈ {return_to_supplier, price_adjust, partial_accept, hold}`；处置动作唯一 owner |
| P1-5 | 例外率指标 | `metrics.exception_rate` = 例外队列行 / 可开票行，与 P0-3 同一 owner，不另起一套统计 |

### 12.4 待决项建议默认值

| 编号 | 建议默认值 | 依据 |
|---|---|---|
| `OQ-6` | 例外**必须**指派责任人（空值不允许保存处置）| 无 owner 的队列无人清；行业仅 4% 全自动，例外本质是人审 |
| `OQ-9` | 容差默认 **0%（不放行）**，按供应商单独放开 | 保守起步，与 Oracle「容差默认不放行」一致 |
| `OQ-10` | 超差默认 `hold`（挂起）；`price_adjust` 需第二人确认 | 与 P1-3「冻结」策略一致，避免静默改价 |
| `V-2` | 委外（B5）**不纳入**台账与暂估 | `_open_qty` 对委外锚点恒 0，是校验语义而非余量模型（§2.4）|
| `V-7` | `shipment_based` **不计提**（`accrual_eligible=0`）| 买方无 GR 过账事实；若日后证明有入库，须新迁移改视图，不靠参数 |
| `V-8` | GR/IR 科目字段补在 `grir_accrual_run`，沿用 `AP_ACCRUAL` 原语 | 禁止按原语在业务层自造分录（§11.4）|
| `V-9` | 取不到币种 / 汇率 ⇒ 按本位币、汇率 1，行上打 `currency_fallback=1` | 宁可标脏，不可丢行 |

### 12.5 边界声明（必须进 Spec 与页面文案）

- 台账**只回答「还差多少票」**；成本、价差、税额差异交匹配与总账，台账不复算。
- 台账不做对账确认（`OQ-7` 维持「不做」）、不做多级审批流、不做全自动例外处置。
- 台账不承接 GR/IR 科目余额；余额唯一 owner 是 M5 计提批次（§11.6）。

### 12.6 暂估口径二选一（本次决策）

| 方案 | 说明 | 结论 |
|---|---|---|
| 次月红冲 | 期末按 `accrual_eligible=1` 快照计提，次期首日整批红冲 | **选用**（§11.5 已落地）|
| GR/IR 清账 | 票到后按 GR/IR 明细逐笔核销（SAP MR11 式）| **不选用**：需逐笔 GR/IR 明细台账 + 自动重分类，量级远超本期 |

同一 `(org_id, currency_code)` 同一期间**只允许一种口径**；混用会造成重复计提。

### 12.7 行业基准与目标

| 指标 | 行业平均 | 头部最佳 | 本方案目标（M3 后）|
|---|---|---|---|
| STP（直通处理率）| 38.3% | — | 先度量，不设硬目标 |
| 例外率 | 19.9% | 11.8% | ≤ 15% |
| 全自动例外处置 | 4% 组织 | — | 不做（保持人工队列）|

### 12.8 P2（不排期）

- 供应商自助门户（Coupa 式 PO → 发票），需外部账号体系与对账确认，与 `OQ-7` 冲突，先不做。
- 账龄区间 / 容差区间可配置化（先固定四桶与双基准）。
- 多期间趋势与看板（先做单期 `metrics`）。
