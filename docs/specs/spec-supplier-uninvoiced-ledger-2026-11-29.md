# 待开票台账（Supplier Uninvoiced Ledger）实施方案 v2 — 单一事实审视版

- 日期：2026-11-29
- 状态：M0、M1、M2、M2.5、M3、M4 已实现（M0 `f8c639fd` / M1 见 §7.3 / M2 见 §7.4 / M2.5 见 §7.5 / M3 见 §7.6 / M4 见 §7.7，2026-11-30）；M5 已细化待实现（§13.8）
- 变更（v2 → v2.1，2026-11-29）：新增 §12 头部产品对标与细化（P0 = M2.5 / P1 并入 M3 / P2 不排期），补 F14–F15 单一事实、验收 6–7、`OQ-9`/`OQ-10` 及建议默认值；不改任何已实现契约
- 变更（v2.1 → v2.2，2026-11-29）：新增 §13 单一事实审视（修正 4 处重复 owner）、§14 元数据模型驱动审视（`as_of`/分桶/`dicts` 对齐 `inventory_aging` 先例，M3 先声明后迁移）；M2.5 定为零迁移
- 变更（v2.2 → v2.3，2026-11-30）：PM 采纳 §12.4 全部建议默认值，`OQ-6` / `OQ-9` / `OQ-10` / `OQ-11` 关闭；M3 启动，按 §13.4 落地（2 处迁移，不新增容差 owner / 不建队列表 / 不新增状态）
- 变更（v2.3 → v2.4，2026-11-30）：M4 口径细化（§13.7）——`V-2` B5 确定不纳入、`V-7` 不计提、`V-10` B3 改发货日、B3 开票动作打通；新增 `V-11`（B3 基数仍是计划量）；不改已实现契约
- 变更（v2.4 → v2.5，2026-11-30）：M4 实施完成（§7.7）——视图迁移落地为 `v412`（v409 被占用顺延）、`SOURCE_SPECS` / `line_source_policy.invoice` 增 `shipment_line`、前端开票白名单放开；测试 16 passed + 回归 41 passed
- 变更（v2.5 → v2.6，2026-11-30）：M5 口径确定（§13.8）——`V-8` 科目留空不建映射表、`V-9` 沿用视图币种/汇率兜底；新增 `grir_accrual_run/_line` 两表、`ap_accrual_debit` 原语、次期红冲创建器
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
| F15 | 容差上下界（M3 复用）| `VendorInvoiceMatchService._allowed_bounds()`（L918）+ `resolve_param()`（L746），均为既有 | 匹配、台账例外提示 | 新写 `evaluate_tolerance()`；在动作里内联阈值比较 |
| F16 | 台账 KPI `metrics` | `SupplierUninvoicedService.metrics()`（M2.5）| 页面 KPI 卡、导出 | 前端自行统计；与 `totals` 相互推导 |

**审视结论**：F1–F3、F7、F10–F13 集中在 D1（含 M5 预留的计价/时点/金额），F4–F5 集中在 D3，F6 集中在服务，F14–F16 集中在 M2.5 服务（§12/§13）；F15 无新增实现，只复用既有容差 owner。全表无「同一事实两个 owner」。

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
故 M0–M2 排除 B5；`V-2` 已于 2026-11-30 确认**不纳入**（§13.7），B5 不排期。

### 2.5 暂估兼容列（M5 预留，本期出列不建业务）

| 列 | B1 `po` | B2 `receipt` | B3 `shipment` | B4 `consignment` |
|---|---|---|---|---|
| `valuation_price` | `purchase_order_lines.unit_price` | 同 B1（`receipt_lines` 无价格列，经 `order_line_id` 取）| 同 B1（M4 复核：不新增取价来源）| `consignment_consumption_lines.unit_price` |
| `price_source` | `po` | `po` | `po` | 消耗行自带 `price_source` |
| `currency_code` / `exchange_rate` | PO 头 `currency_id` / `exchange_rate` | 同 B1 | 同 B1 | 寄售结算或 PO 头（取不到按本位币，`V-9`）|
| `posting_date` | NULL | `receipts.receipt_date` | `date(COALESCE(shipped_at, planned_date))`（M4 / V-10）| `consignment_consumptions.consumption_date` |
| `accrual_eligible` | 0 | 1 | 0（V-7 已决）| 1 |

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
| 日期口径（补 V-10） | 过滤取 `date(COALESCE(posting_date, promised_date))`：B2 用收货日、B4 用消耗日、B1 用承诺日；**B3 由 M4 补为发货日**（`date(COALESCE(shipped_at, planned_date))`，§13.7），`promised_date` 仍 NULL |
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
| B3 发货行 | `line_source_policy.invoice` 暂无 `shipment_line`，M2 返回 `anchor_unsupported`；**M4 已细化打通**（`SOURCE_SPECS` + `line_source_policy.invoice` 增来源，§13.7），前端提示改为「按发运量开票（计划量口径）」 |
| 前端 | `src/views/Purchase/SupplierUninvoicedLedger.vue`：行内「开票」→ 预填对话框（`dry_run` 取可开票量/单价/金额/提示，可改数量·单价·日期·供应商发票号），保存草稿后刷新列表；`src/services/supplierUninvoicedService.js` 补动作端点说明（调用走 `useBoAction`）|
| 新增测试 | 12 passed：`dry_run` 预填 / 建单头行金额与状态 / 订单计划锚点 / 草稿不占量→过账后下降 / 超量 / `qty=0` / 手工单价 `price_source=manual` / 缺单价 / 发货行不支持 / 未知锚点 / 注册元数据 / handler 信封 |
| 回归 | 79 passed：`test_supplier_uninvoiced_service`、`test_supplier_uninvoiced_api`、`test_supplier_uninvoiced_view`、`test_supplier_uninvoiced_ledger_menu`、`test_vendor_invoice_match`、`test_vendor_invoice_match_gaps` |
| 夹具 | `meta/tests/factories/_vendor_invoice_helpers.py` 的 `purchase_order_lines` 增 `description / tax_code_id`，`seed_purchase_order` 增同名可选参数（默认 None，向后兼容）|

### 7.5 实施记录（M2.5，2026-11-29，零迁移）

| 项 | 结果 |
|---|---|
| 账龄 owner（F14） | `classify_aging(row, as_of, edges)` 模块级唯一实现；锚点 `posting_date` 优先、回落 `promised_date`、皆空 `UNASSIGNED`；SQL 不新增日期条件 |
| 边界 / 标签 | `AGING_EDGES=(30,60,90)`、`AGING_UNASSIGNED='UNASSIGNED'`；`_aging_bucket_for()` 出 `0-30 / 31-60 / 61-90 / 90+`；`_aging_labels(edges)` 派生标签（唯一文案来源），`aging_edges` 仅诊断覆盖并做「正整数 + 严格递增」校验 |
| `as_of` 口径 | 默认等于 `date_to`；显式传入时格式非法或早于 `date_to` 报 `SUPPLIER_UNINVOICED_AS_OF_INVALID`；**不进入 WHERE**，只用于账龄与 KPI 基准 |
| KPI owner（F16） | `SupplierUninvoicedService.metrics(rows)`（静态）= 激活/桶过滤后、分页前全量；按 `(supplier_account_id, currency_code)` 分组；字段 `open_line_count / open_qty / open_amount / amount_missing_count / accrual_open_amount（仅 accrual_eligible==1）/ draft_row_count（draft_qty>0）/ aged_90_plus_count / aged_90_plus_amount` |
| 响应契约 | `list` 新增 `as_of / generated_at / aging_edges / metrics`，行新增 `aging_bucket`；API 补 `as_of / aging / aging_edges` 入参与 `dicts={bucket, aging}`；参数错误 400 + code，聚合异常 500 + `ERR_LEDGER_QUERY` |
| 标签下沉 | `BUCKET_LABELS` 移入服务并随 `dicts.bucket` 下发；页面删除本地 `BUCKET_LABELS`，桶/账龄标签统一读 `dicts`，`UNASSIGNED` 显示 `—` |
| 前端 | 筛选区新增只读「账龄基准日」+ `aging` 多选；表格新增「账龄」列（`90+` danger）；新增 KPI 卡（供应商 × 币种并列，缺估价告警）；草稿生成后持瞬时引用 `lastDraft`，右上「提交草稿」调既有 `vendor_invoice.submit`（不新增查询接口） |
| 新增测试 | 9 passed：`meta/tests/service/test_supplier_uninvoiced_metrics.py`（`as_of` 默认/非法、30-31-60-61-90-91 边界、无日期 `UNASSIGNED`、`posting_date` 优先、`aging` 过滤在 classify 后、非法账龄、`metrics` 供应商×币种分组、分页前全量、计提金额与缺价、`draft_row_count`、`totals` 组数不变、`aging_edges` 覆盖与校验） |
| 回归 | 26 passed：`test_supplier_uninvoiced_metrics` 9 + `test_supplier_uninvoiced_api` 7（新增 2：`as_of`/`metrics`/`dicts` 回显、非法 `as_of`/`aging_edges` 400）+ `test_supplier_uninvoiced_service` 10 |
| 验收 6 取证 | `test_as_of_defaults_to_date_to`：默认 `as_of == date_to` 且行集不变；`test_aging_bucket_boundaries_default_edges`：7 个锚点分别落入 `0-30/31-60/61-90/90+`，行数之和 = 总数；`test_metrics_draft_rows_and_totals_groups_unchanged`：`totals` 仍 2 组（`po/ordered_unreceived`、`receipt/uninvoiced_receipt`），不因账龄/KPI 增加 |
| 验收 7 取证 | `test_metrics_grouped_by_supplier_and_currency`：`page_size=1` 时 `metrics` 仍按全量 4 行分 3 组（8001/CNY、8002/CNY、8001/USD），不跨供应商/币种合并；`test_metrics_accrual_amount_and_missing_price`：`open_amount=160`、`accrual_open_amount=60`、`amount_missing_count=1` 与逐行手算一致 |
| 零迁移确认 | 无新迁移 / 无 YAML 变更 / 无新动作 / 无新权限码；`as_of` 只透传原串由服务解析 |

### 7.6 实施记录（M3，2026-11-30，按 §13.4）

| 项 | 结果 |
|---|---|
| 迁移（2 处，非新增表） | `meta/migrations/v408__vendor_invoice_exception_disposition.py`：`vendor_accounts.invoice_price_tolerance_override REAL`、`vendor_accounts.invoice_qty_tolerance_override REAL`、`vendor_invoices.exception_owner_id INTEGER`、`vendor_invoices.exception_disposition VARCHAR(30)`（带 4 值 CHECK）；枚举 `vendor_invoice_exception_disposition`（`return_to_supplier / price_adjust / partial_accept / hold`），枚举表缺失时跳过 seed；`migrate / verify / rollback` 幂等，rollback 走 `ALTER TABLE DROP COLUMN` |
| F15 容差 owner（不新增） | 仍只有 `VendorInvoiceMatchService._allowed_bounds()` + `resolve_param()`；M3 仅在其最前面加**供应商覆盖层**：`SUPPLIER_TOLERANCE_OVERRIDE_COLUMNS` 只映射 `vi_price_tolerance → invoice_price_tolerance_override`、`vi_qty_tolerance_receipt|order → invoice_qty_tolerance_override`，其他容差码忽略供应商覆盖 |
| 覆盖读取 | 新增 `_supplier_tolerance_override()`：列未建返回 `None`（老库兼容）、`NULL`/空串回退组织参数链、否则作为最优先值；`resolve_param()` 签名字面量保持向后兼容（新增 `supplier_account_id=None` 关键字） |
| 透传路径 | `_match_line` 的 `dims` 增 `supplier_account_id`，使 3 个 `_allowed_bounds` 站点（价格 / qty 收货 / qty 订单）自动吃到覆盖；`vi_freight_tolerance_abs`、`vi_amount_tolerance_abs` 两处直接 `resolve_param` 调用补 `supplier_account_id=header['supplier_account_id']` |
| OQ-6 处置必填 | `override_match()` 改为先算 `pending` 再校验（避免部分写入）；`price_` / `qty_` 前缀的例外行缺 `exception_owner_id` 抛 `VI_EXCEPTION_DISPOSITION_REQUIRED`，处置码不在 4 值内抛 `VI_EXCEPTION_DISPOSITION_INVALID`；`no_receipt` 等非超差放行不要求 |
| OQ-9 默认 0% | 未设供应商覆盖且组织参数未配置时容差仍为 0，不放行（无兜底放宽） |
| OQ-10 `hold` 默认 | `hold` 为 4 个处置码之一；`price_adjust` 需第二人确认属流程约束，M3 **不建审批引擎**，只落 `exception_disposition` 事实 |
| OQ-11 `percent/absolute` | 沿用既有 `tolerance_basis` / `tolerance_direction` 二选一语义，不新增第三套口径 |
| 唯一写入点 | 头表 `exception_owner_id` / `exception_disposition` 只在 `override_match()` 动态拼接写入（列存在才写）；`vendor_invoice_actions.override_match_handler` 仅读取入参并透传 |
| YAML | `vendor_account.yaml` 增 2 个 decimal 字段（空 = 继承组织参数，`placeholder: 继承组织参数`）；`vendor_invoice.yaml` 增 2 字段（`exception_owner_id` association→user、`exception_disposition` string + 4 枚举），并在 `override_match` 的 `ui.input_fields` / `action_runtime.input_schema` 声明；`generated_schema.sql` 由 `sync_schema --generate` 重生成（diff 仅新增 4 列） |
| 前端例外筛选 | 发票列表 `match_status=exception` 已 `filterable` 且已在列表 `filters` 声明，**本期无需新增**；平台无 quick-filter / views 机制，例外清单即「列表筛选 + 台账例外提示」 |
| 新增测试 | 13 passed：`meta/tests/service/test_vendor_invoice_exception_disposition.py` 9（价格覆盖优先 / 空覆盖回退 / qty 覆盖对两码生效 / 非覆盖码忽略 / 15% 覆盖消除 11 vs 10 价格例外 / 缺 owner 或缺 disposition 抛错且无部分写入 / 成功写两列 / 非法处置码 / `no_receipt` 不要求处置）+ `meta/tests/migrations/test_vendor_invoice_exception_disposition_migration.py` 4（加列+枚举+幂等 / CHECK 拒绝非法值 / 无枚举表仍加列且 verify True / rollback）|
| 回归 | `test_vendor_invoice_match`、`test_vendor_invoice_match_gaps`、`test_vendor_invoice_amount`、`test_vendor_invoice_charge_line`、`test_supplier_uninvoiced_actions` 全绿 |
| 门禁 | `declaration_gate` exit 0；`schema_lint` LINT-1–7 全绿；`migration_registry --check` 仅其他会话对象未登记，`vendor_*` 无 FAIL |
| 边界确认（§13.4） | 不新增容差 owner、不建例外队列表、不新增 `frozen` 状态、例外率归发票侧报表不进台账；台账 `open_qty` / `metrics` 契约不变 |

### 7.7 实施记录（M4，2026-11-30，按 §13.7）

| 项 | 结果 |
|---|---|
| 迁移（1 处，非新增表） | `meta/migrations/v412__supplier_uninvoiced_view_shipment_date.py`（由 v405 复制改造）：`LEDGER_DDL` 模板化，仅 B3 分支 `posting_date` 由 `NULL` 改为 `date(COALESCE(d.shipped_at, d.planned_date))`，其余列 / 分支 / 负余量视图 / `ORDER` 与 v405 一致；`migrate` 先 DROP 再重建，幂等；`verify()` 断言视图存在 + 必备列齐全 + `sqlite_master` DDL 含 `COALESCE(d.shipped_at, d.planned_date)` + B3 有日期时 `posting_date` 非空 + B3 `accrual_eligible<>0` 行数为 0；`rollback` 用 `LEGACY_LEDGER_DDL` 重建回 `NULL` 版本（不再重建 v272 负数视图，该视图读本视图，无需同步）。编号留痕：v409 预留 CAP-25 `period_close_status`、v410 已落 `activity_log`（其他会话）、v411 为 CAP-26 条件号 ⇒ 顺延 v412 |
| 开票动作 | `meta/services/supplier_uninvoiced_actions.py` 的 `SOURCE_SPECS` 增 `shipment_line`；守卫由同一表驱动走既有 `_assert_shipment_status`（发运行+交货单需 `shipped/delivered`），不复用 `ANCHOR_SPECS` 的另一套口径 |
| YAML | `meta/schemas/vendor_invoice.yaml` 的 `line_source_policy.invoice` 增 `shipment_line`；该键不进入生成 DDL，`sync_schema --generate` 仅时间戳差异（已还原 `generated_schema.sql`，不进提交） |
| 前端 | `src/views/Purchase/SupplierUninvoicedLedger.vue`：`INVOICE_SUPPORTED_SOURCES` 增 `'shipment_line'`，`invoiceHint()` 发货行提示改为「按发运量开票（计划量）」 |
| 测试夹具 | `meta/tests/factories/_vendor_invoice_helpers.py`：新增 `DELIVERY_ID` / `SHIPMENT_LINE_ID` 常量与 `seed_shipment_line()`（`deliveries` 桩表补 `planned_date` / `shipped_at` 两列）；`make_env` 的 `vendor_invoices` HEADER_DDL 镜像 v317 把 `match_mode` CHECK 放宽到含 `shipment_based`（生产库已由 v317 放宽，夹具此前停留在 v252 基线） |
| 新增测试 | 16 passed：`meta/tests/migrations/test_supplier_uninvoiced_view_v412.py` 3（`shipped_at` 优先取日 / 空则回退 `planned_date` / 幂等+verify+rollback 后 `posting_date` 回 NULL）+ `meta/tests/service/test_supplier_uninvoiced_actions.py`（原 `test_shipment_anchor_unsupported_in_m2` 拆为「发货锚点生成 `shipment_based` 草稿」（dry_run 预填 + 实际建单挂 `shipment_line_id`、`receipt_line_id` 为空、草稿不占量 OQ-8）与「未知对象锚点仍 unsupported」；handler 反向用例改用 `unknown_object`） |
| 回归 | `test_supplier_uninvoiced_service` / `test_supplier_uninvoiced_metrics` / `test_supplier_uninvoiced_api` / `test_vendor_invoice_match_gaps` 共 41 passed |
| 门禁 | `declaration_gate` exit 0（0 错误 / 0 未登记消费者）；`schema_lint` LINT-1–7 全绿；`sync_schema --generate` 仅时间戳；`migration_registry --check` 仅其他会话对象未登记，`vendor_*` 无 FAIL |
| 边界确认（§13.7） | B5 委外仍不纳入（`anchor_unsupported`）；B3 `accrual_eligible=0` 不变，不进 `accrual_open_amount`；B3 基数仍为 `shipment_lines.qty = planned_qty`（`V-11`，不新增 `shipped_qty`）；`promised_date` 保持 NULL，不引入第二套日期规则；不新增状态 / 动作 id / 权限码 / 容差 owner |

### 7.8 实施记录（M5，2026-11-30，按 §13.8）

| 项 | 结果 |
|---|---|
| 迁移 | `meta/migrations/v413__grir_accrual_run.py`：`grir_accrual_runs`（`tenant_id`）+ `grir_accrual_lines`（子表，无 `tenant_id`）；`UNIQUE(period_code, org_id, currency_code)` 建唯一索引 `uidx_grir_accrual_run_period`（表级约束不便于 `rollback` 幂等，统一用索引）；4 个普通索引；权限 `grir_accrual:read|generate|post|reverse` 授 admin；菜单 `grir-accrual`（`object_list`，父 `procurement`，`sort_order=91`）；`rollback` 物理删两表（先 lines）+ 菜单 `is_active=0` + 清 `menu_permissions` / 授权行；两表已登记进 `tenant_tables_generated.py`，菜单已登记进 `init_menu_permissions.py` 的 `MIGRATION_OWNED_MENUS` |
| YAML | `grir_accrual_run.yaml`：`document`（`business_date_field=as_of`、`state_field=status`、`posting_state=posted`、`line_object=grir_accrual_line`）+ `states` + `transitions`（post / reverse）+ `doc_effect.posting.primitives [ap_accrual, ap_accrual_debit]` + `doc_effect.reversal`（`from_states [posted]`、`to_state reversed`、`idempotent_states [reversed]`、`create_document.primitive grir_accrual_reversal_run`）+ `action_runtime` 三 handler；`grir_accrual_line.yaml` 为子表字段声明（`ui_view_config skip_auto_menu`）。系统写入字段（`run_no` / `status` / `posted_at` / 快照列 / `created_*`）用 `ui.readonly: true` 而非 `editable: false`：LINT-1 要求只读字段走 `readonly_always` 或 `import_visible=false + ui.readonly=true`，且 `readonly_always` 会让 `MetaRepository` 更新跳过该列（状态 / `posted_at` 会被丢弃），故取 `ui.readonly` 三件套的轻量分支 |
| 原语 / 红冲 | `posting_primitives.py` 新增 `ap_accrual_debit`（`direction='debit'`、取 `abs`、0 跳过、`transaction_type='AP_ACCRUAL'`）；`reversal_primitives.py` 新增 `DOC_CREATORS['grir_accrual_reversal_run']` → `GrirAccrualService(ds).create_reversal_run(doc_id, reason=...)`（懒导入，避免循环依赖） |
| 服务口径 | `generate`：视图取 `accrual_eligible=1 AND posting_date IS NOT NULL AND posting_date <= as_of` + `tenant_id=org_id` + `COALESCE(currency_code,'CNY')`；`as_of` 缺省期末；同期间唯一预检 `GRIR_RUN_EXISTS`；`valuation_price IS NULL` 跳过并计数 `skipped_price_missing`（V-9）；负余量照收（R-GRIR-01）；事务内 `MetaRepository` 写头行 + 行快照。`post`：`build_entries` 生成两条原语分录，**平衡口径 = 贷方 Σ正额、借方 Σ正额 + Σ|负额|**（`ap_accrual` 跳过非正、`ap_accrual_debit` 取绝对值）；不平衡 `GRIR_POSTING_IMBALANCE`；分录不落表（V-8）；`apply_state` 写 `posted_at`；已过账重复调用返回 `replay=True`。`reverse`：`reversal_orchestrator.execute` 建次期负数批次（`period_code`=下月、`as_of`=次期首日、建头即 `posted`、行 `amount=-原值`、`posting_date`=次期首日、`reversed_by_line_id`=原行 id），原批次置 `reversed`；已红冲重复调用幂等 `replay=True`；次期已有批次 `GRIR_REVERSAL_PERIOD_EXISTS`。`reconciliation` 只 `SUM(open_amount)` 聚合视图，不复算余量 |
| 错误翻译 | 编排器把创建器异常包裹为 `ReversalError(code='REVERSAL_FAILED', rule=<业务规则码>)`；`reverse` 捕获后经 `reversal_orchestrator.to_domain_error(...)` 还原为 `GrirAccrualError`（`rule` 保留 `GRIR_REVERSAL_PERIOD_EXISTS` 等创建器业务码，`failed_rule` 兜底 `GRIR_REVERSE_FAILED`），与 `cancel_reverse_mixin` 惯例一致 |
| 分页口径 | `list_runs` 的 `LIMIT/OFFSET` 用整形字面量而非占位符：`apply_tenant_scope` 把 `tenant_id` 参数追加到 `params` **末尾**，若分页仍用 `?` 会导致参数与占位符错位（租户值被当作 LIMIT、OFFSET 变 1），实测命中「COUNT 有值但 rows 为空」 |
| API / 注册 | `meta/api/grir_accrual_api.py`：`GET /api/v2/grir-accrual/runs`、`/runs/<id>`（含 lines）、`/reconciliation`，均 `@require_permission('grir_accrual:read')`；`app_builder.py` 与 `server.py` 双注册 |
| 新增测试 | 36 passed：`meta/tests/migrations/test_grir_accrual_run_v413.py` 4（建表 + 唯一索引 `IntegrityError`、权限/菜单/授权 + 幂等、无父菜单挂顶层、rollback 副作用与 `verify=False`）+ `meta/tests/service/test_grir_accrual_service.py` 16（generate 快照 / 缺价跳过 / 负余量 / 重复期间 / 无有效行 / 入参校验；post 平衡与 `replay` / 负额仅借方 / 不平衡 / 缺失批次；reverse 次期负数批次 / 幂等 / 草稿与缺失拒绝 / 次期已存在批次；reconciliation 与视图一致；list_runs 过滤）+ `test_posting_primitives.py` 补 `ap_accrual_debit` 用例 |
| 门禁 | `schema_lint` LINT-1–7 全绿；`sync_schema --check --against snapshot` exit 0；`gen_tenant_tables.py --check` exit 0；`declaration_gate` exit 0；`migration_registry --register --object grir_accrual_run` 已登记，`--check` 仅余其他会话对象（`container_type` / `inventory_*` / `wave` 等 11 条）未登记；`platform_check --all` 对 `grir_*` 无 ERROR/WARN（失败项均为其他会话对象，如 `inventory_lock` transitions） |
| 边界确认（§13.8） | 只取 `accrual_eligible=1`（B1/B3 为 0，B5 不纳入）；不新增科目映射表（V-8，`accrual_account_id` 写 NULL）；不二次判定币种/汇率（V-9）；不新增总账表与自动重分类；前端走 `MetaListPage` 自动渲染，无新增静态路由 |

### 7.9 台账 CSV 导出（2026-11-30，已提交，测试待补）

| 项 | 结果 |
|---|---|
| 后端 | `GET /api/v1/supplier_uninvoiced/export`：复用 `/list` 的筛选（抽出 `_list_kwargs`），分页循环取数（`MAX_PAGE_SIZE`，上限 `EXPORT_MAX_ROWS=50000`），UTF-8 BOM CSV，18 列中文表头，`Content-Disposition: attachment; filename="supplier_uninvoiced_YYYYMMDD.csv"`；`@require_permission('supplier_uninvoiced:read')`；`SupplierUninvoicedError` 走 `_ledger_error`，其他异常 `ERR_LEDGER_QUERY` |
| 前端 | `supplierUninvoicedService.exportSupplierUninvoicedLines(params)`（`responseType: 'blob'`）；台账页「导出 CSV」按钮（`:disabled="!searched"`、`:loading="exporting"`），`queryParams()` 与 `search()` 共用，`downloadBlob` 落盘 |
| 测试 | `meta/tests/api/test_supplier_uninvoiced_api.py` 新增 3 例：权限缺失 403、BOM + 表头 + 行内容、未知桶 400 `SUPPLIER_UNINVOICED_BUCKET_INVALID` |
| 提交 | 随 `b207d53a`（`[pm-authorized]` 归集在途改动）入库 |
| 补测完成 | 2026-12-01 依赖模块 `meta/services/automation_task_actions.py` 落地后，`python d:\filework\test.py --file meta/tests/api/test_supplier_uninvoiced_api.py` **10 例全绿**（含 `/export` 3 例：BOM+表头、行数=表体、权限），本项关闭 |

### 7.10 台账页分析口径接入与租户/组织口径修正（M3 + M4-T0，2026-12-01）

| 项 | 结果 |
|---|---|
| 缺陷（M4-T0） | 基视图 v405 把 `po.org_id` 投影为 `tenant_id`；OLAP 引擎按登录用户真实租户注入 `f.tenant_id = ?`（`TENANT_ENFORCE_ENABLED` 默认开）；前端又把所选 `org_id` 下推到同一列 → 用户租户 ≠ 所选组织时 KPI/合计静默为空，`/list`（按 `org_id` 过滤）正常。M3-T3 对账必须显式 `tenant_id=ORG_ID(10)` 才非空即为直接证据 |
| 修复（v417） | `meta/migrations/v417__supplier_uninvoiced_open_line_tenant_org.py`：分析视图 `v_supplier_uninvoiced_open_line` 改为 `l.tenant_id AS org_id`（基视图 `tenant_id` 即组织语义），`tenant_id` = `COALESCE(po_s.tenant_id, rl.tenant_id, sl.tenant_id, csl.tenant_id)`；按 `source_object + source_line_id` LEFT JOIN `purchase_order_schedules` / `receipt_lines` / `shipment_lines` / `consignment_settlement_lines` 四个源锚点表。基视图 v405/v412 不变（`/list`、`/export`、`grir_accrual_service` 仍按 `tenant_id = org_id` 消费） |
| YAML | `supplier_uninvoiced_open_line.yaml`：`view_definition` 与 v417 `VIEW_SQL` 逐字一致；`analytical_model.dimensions.org_id.field` 由 `f.tenant_id` 改 `f.org_id`（`filter_ops: [eq, in]` 不变）；`fields.tenant_id` 说明改为「源单据真实租户（隔离列；组织请用 org_id）」 |
| 服务 / API | `/list`、`/export`、`metrics()`、`totals` 均不改；`stats_api` 仍从 `g.current_user` 取真实租户注入，前端仍只下推 `org_id` —— 列语义修正后两者不再互相覆盖 |
| 前端 | `SupplierUninvoicedLedger.vue` 未改：`analyticsFilters()` 只发 `org_id`；KPI 维度 `supplier_account_id × currency_code`，合计维度 `basis × bucket × currency_code` |
| 测试 | `test_supplier_uninvoiced_metrics.py`：`TENANT_ID=1`，`_olap_rows` 默认真实租户；新增 `test_olap_scopes_by_real_tenant_not_org`（tenant=1/org=10 与 tenant=2/org=20 各 1 行，交叉 tenant=1/org=20 为空）。`test_supplier_uninvoiced_open_line_view.py` 切至 v417：33 列含 `org_id`、YAML↔v417、`org_id` 与 `tenant_id` 分离断言、回滚恢复 v416 定义（视图仍在、32 列、无 `org_id`） |
| 夹具 | `_vendor_invoice_helpers.py` 四个手写桩表（`purchase_order_schedules` / `receipt_lines` / `shipment_lines` / `consignment_settlement_lines`）补 `tenant_id INTEGER NOT NULL DEFAULT 1`；生产侧 `receipt_lines` / `shipment_lines` 为视图（源自 `delivery_lines`）已暴露 `tenant_id` |
| 门禁 | `test.py --file` 三文件全绿（迁移 9 例 + metrics 15 例 + API 10 例）；`sync_schema --check --against snapshot` exit 0；`gen_tenant_tables --check` exit 0（视图仍在租户域）；`schema_lint` LINT-1–7 全绿；`declaration_gate` / `migration_registry` 失败项均为其他会话对象，与本变更无关 |
| 提交 | `8245e53e` |

---

## 8. 测试与验收

| 层级 | 文件 | 覆盖 |
|---|---|---|
| 视图 | `meta/tests/migrations/test_supplier_uninvoiced_view.py` | B1–B4 基数；红冲后 consumed 回落；`concession` 不减基数；`open_qty` 可负；多 `source_item` 不放大行数；§2.5 兼容列（`accrual_eligible` 四分支、`posting_date` 非空规则、`open_amount` 符号随 `open_qty`）|
| 服务 | `meta/tests/service/test_supplier_uninvoiced_service.py` | 三桶判定；激活 basis；`totals` 无跨组合计；`R-UNINV-08` 漂移检出 |
| 回归 | 既有 `test_vendor_invoice_match_*.py` / `test_consignment_settlement_match.py` / `test_subcontract_settlement_invoice.py` | `_open_qty` 改读视图后**全部绿**（关键证据）|
| 模式 | `meta/tests/service/test_match_mode_resolution.py` | 快照 > 供应商 > 参数 > 默认；批量版与单个版一致 |
| API | `meta/tests/api/test_supplier_uninvoiced_api.py` | 必填筛选缺失报错；分页；权限码 |
| 动作 | `meta/tests/service/test_supplier_uninvoiced_actions.py` | `dry_run` 预填；锚点建草稿；超量/缺价拒绝；草稿不占量、过账后下降；发货行 M4 起支持（§13.7）|

**验收 5 条**

1. 四模式部分开票 / 超开 / 红冲下，台账 `open_qty` 与改造前 `_open_qty()` 的数值逐一相等（用改造前的实现跑基线快照对比）。
2. 台账「开票」→ 过账后该行 `open_qty` 立即下降对应数量；`draft` 状态不下降。
3. 已收货未开票行可标记为暂估计提依据；未收货行（`ordered_unreceived`）不出现计提标识。
4. 服务供应商设 `invoice_match_mode` 后，台账默认只显示该模式锚点，切「诊断模式」可见全部。
5. `SUM(open_amount) WHERE accrual_eligible=1` 按 (supplier, currency) 可算且与逐行手算一致（本期只验视图侧可算性，不建计提批次）。
6. `as_of` 与账龄：给定 `as_of=T`，行集与 `date_to=T` 完全一致（同一 `COALESCE(posting_date, promised_date)` 口径，不引入第二套日期规则）；响应回显 `as_of` / `generated_at`；`aging_bucket` 四桶行数之和 = 行总数，且 `totals` 组数不随账龄增加。
7. `metrics`：`open_line_count` / `open_qty` / `open_amount` / `accrual_open_amount` / `draft_row_count` / `aged_90_plus_count` 与逐行手算一致；按 `(supplier_account_id, currency_code)` 分组，不得跨供应商或跨币种合并（`stp_rate` 不在本期，见 §13.1 A4）。
8. M4：B3 行在任意 `date_from/date_to` 区间内按**发货日**出现/消失，`aging_bucket` 以发货日为锚点（`shipped_at` 空时回退 `planned_date`）。
9. M4：B3 行「开票」→ 草稿头 `match_mode=shipment_based`、行挂 `shipment_line_id`；过账前该行 `open_qty` 不变。
10. M4：B3 行不进入 `accrual_open_amount`（`accrual_eligible=0`）；委外锚点仍返回 `anchor_unsupported`（B5 不纳入）。

运行：`python d:\filework\test.py --single <path>`（禁用 pytest）。

---

## 9. 分期

| 期 | 内容 | 出口条件 |
|---|---|---|
| **M0** | 迁移 1–3 + 视图 + `_open_qty` 改读 + 回归全绿 + EXPLAIN 取证 | 验收 1 通过 |
| **M1** | 解析链 + 台账服务 + 定制取数 + 页面/菜单 + 三桶 | 验收 2、3 通过 |
| **M2** | `generate_invoice` 动作 + 预填 | 验收 2 闭环 |
| **M2.5（P0 细化）** | `as_of` 基准日 + 账龄四桶（F14）+ `metrics` 指标卡 + 草稿「提交」入口（复用 `vendor_invoice.submit`）| 验收 6、7 通过；无新迁移、无新动作 |
| **M3（挂起）** | 容差供应商级覆盖（复用 `resolve_param` / `_allowed_bounds`，F15）+ `exception_owner_id` / `exception_disposition` 两列 + 例外队列（既有列表过滤器）+ 例外率（发票侧报表）| 需 `OQ-6`/`OQ-9`/`OQ-10` 结论（§12.4）；不新增状态、不建队列表、不新增容差判定函数（§13.1）|
| **M4（已细化，待实现）** | B5 排除确证 + B3 日期口径 + 发货行开票打通（§13.7）| 验收 8–10 |
| **M5（已细化，待实现）** | GR/IR 期间暂估：`grir_accrual_run/_line` + 期末截止 + 次期红冲（§11 / 落地口径 §13.8）| 验收 5；`V-7`/`V-8`/`V-9` 已有结论 |

---

## 10. 待决

| 编号 | 问题 | 阻塞 |
|---|---|---|
| `OQ-6` | ~~例外是否必须指派责任人~~ **已决（2026-11-30）**：必须指派，空值不允许保存处置 | 已关闭 |
| `OQ-7` | ~~是否永远不做「对账确认」~~ **已决（2026-11-30）**：不做可写对账单 / 确认单；客户需要时只补只读对账查询页 + 导出（§12.9）| 已关闭 |
| `OQ-8` | ~~业务是否接受「草稿不占可开票量」~~ **已决（2026-11-30）**：业务确认接受；草稿不写 `ap_match` 消耗边，过账后才占量（已由 M2 测试取证） | 已关闭 |
| `V-1` | ~~`receipts.supplier_party_id → vendor_accounts.id` 的关联路径（经 `party_relations`）~~ **已决（2026-11-30）**：保持单一关联键，不新增映射表；补孤儿行计数告警（§12.9）| 已关闭 |
| `V-2` | 委外实际校验语义（R-OS-17）| **已决（2026-11-30）：B5 不纳入**，§13.7 |
| `V-5` | ~~BO 是否要求 `view_definition`~~ **已决（M1）**：视图仅由 migration 创建，不注册 BO `view_definition`，取数服务直接读视图 | 已关闭 |
| `V-6` | ~~改造前 `_open_qty` 基线快照的生成方式~~ **已决（2026-11-30）**：以 M5 首期 `posted` 批次为基线（期末冻结快照），验收 1 用「视图合计 = 批次合计」取证（§12.9）| 已关闭 |
| `V-7` | `shipment_based` 是否有买方入库事实（决定 `accrual_eligible`）| **已决（2026-11-30）：无入库事实，`accrual_eligible=0`**，§13.7 |
| `V-8` | ~~GR/IR 清账科目映射 owner~~ **已决（2026-11-30）：平台无总账/科目表，`accrual_account_id` 留 NULL，不新增映射表**；勾稽按 §11.6 视图口径 | 已关闭 |
| `V-9` | ~~取不到币种/汇率时的兜底~~ **已决（2026-11-30）：沿用视图兜底（无币种=本位币，无汇率=1）；`valuation_price` 空的行跳过并计 `skipped_price_missing`** | 已关闭 |
| `V-10` | B1/B3 无 `posting_date` 时的日期口径（M1 取 `COALESCE(posting_date, promised_date)`，B3 两列皆空 ⇒ 区间查询不出现）| **已决（2026-11-30）：B3 `posting_date`=发货日（`shipped_at`，空则 `planned_date`）**，§13.7 |
| `V-11` | ~~`shipment_based` 基数是 `planned_qty`（计划量）而非实发量~~ **已决（2026-11-30）**：维持计划量基数；需要精确实发量时再新增 `shipped_qty`（P2 单列一期）（§12.9）| 已关闭 |
| `OQ-9` | ~~容差默认值~~ **已决（2026-11-30）**：默认 0%（不放行），按供应商单独放开 | 已关闭 |
| `OQ-10` | ~~超差默认处置~~ **已决（2026-11-30）**：默认 `hold`；`price_adjust` 需第二人确认（流程约束，M3 不建审批引擎）| 已关闭 |
| `OQ-11` | ~~是否需要「金额 + 百分比同时生效」~~ **已决（2026-11-30）**：不做双基准，沿用 `percent / absolute` 二选一 | 已关闭 |

> §12.4 建议默认值已于 2026-11-30 由 PM 全部采纳；`OQ-6` / `OQ-8` / `OQ-9` / `OQ-10` / `OQ-11` 关闭，M3 启动（落地口径见 §13.4）。
> §12.9 头部产品复核于 2026-11-30 关闭 `OQ-7` / `V-1` / `V-6` / `V-11`。**本 Spec 待决项已全部关闭。**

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
| P0-3 | 台账侧 KPI | `metrics`（按 `(supplier_account_id, currency_code)` 分组，不跨供应商 / 币种合并）：`open_line_count`、`open_qty`、`open_amount`（附 `amount_missing_count`）、`accrual_open_amount`（仅 `accrual_eligible=1`）、`draft_row_count`（`draft_qty>0` 行数）、`aged_90_plus_count/amount`；唯一 owner `SupplierUninvoicedService.metrics()`（F16）；前端只渲染 | 不做 `stp_rate`（无事实源，见 §13.1 A4）、不做趋势图 / 跨期间对比 |
| P0-4 | 草稿「提交」入口 | 仅对**本次刚生成的草稿**持有瞬时引用（取 `generate_invoice` 响应的 `invoice_id`），提供「提交」→ 既有 `vendor_invoice.submit`；历史草稿行只显示 `draft_qty` 并提示到采购发票列表处理 | 不新增「查草稿单据」接口（草稿单据引用不是台账事实）；不新增动作、不批量过账 |

约束继承：`metrics` 不得跨供应商 / 跨币种合并；`aging_bucket` 不进 `totals` 分组键；`metrics` 与 `totals` 是两个口径（前者按供应商×币种，后者按口径×桶×币种），禁止相互推导。修正理由见 §13.1。

### 12.3 P1（并入 M3，与例外队列同批；设计已按 §13.1 修正）

| # | 项 | 契约（修正版） |
|---|---|---|
| P1-1 | 容差下沉供应商级 | **不新增判定函数**：在 `resolve_param()`（L746）前插「供应商覆盖」层，上下界仍由既有 `_allowed_bounds()`（L918）计算；覆盖值落 `vendor_accounts` 两列 |
| P1-2 | 金额 / 百分比基准 | **不做「双基准同时生效」**：沿用既有参数元数据 `tolerance_basis`（percent / absolute 二选一）与 `tolerance_direction`；若业务确需同时生效，属新规则，单列 `OQ-11`，不在 M3 |
| P1-3 | 超差处置 | **不新增 `frozen` 状态**：`match_status='exception'` + 过账前置 `match_status ∈ {matched, overridden}`（`vendor_invoice.yaml` L1029）已表达「不可过账」|
| P1-4 | 例外队列与处置码 | **不建队列表**：队列 = 既有发票列表筛选 `match_status='exception'`（字段已 filterable）；只补两列 `exception_owner_id` / `exception_disposition`，写入点唯一在 `override_match` 动作内 |
| P1-5 | 例外率 | **归发票侧报表**，不归台账：台账只出行数类指标（P0-3），不展示率 |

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

> 2026-11-30：`V-2` / `V-7` 已按上表采纳（§10 状态已更新，M4 落地口径见 §13.7）；`V-10` 不在本表（M4 复核项），结论为「B3 用发货日」；新增 `V-11`（B3 基数=计划量，见 §13.7）。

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
- 账龄区间可配置化（先固定四桶）。
- 多期间趋势与看板（先做单期 `metrics`）。

### 12.9 头部产品复核结论（2026-11-30，关闭 `OQ-7` / `V-1` / `V-6` / `V-11`）

> 依据：`docs/research/head-products-supplier-reconciliation-2026-11-29.md` §8.2/§9、
> `head-products-uninvoiced-multi-source-2026-11-29.md` §4、`head-products-supplier-reconciliation-multi-vendor-2026-11-29.md` §3。

| 编号 | 头部产品事实 | 结论 |
|---|---|---|
| `OQ-7` 对账确认 | Oracle Fusion / SAP 均**无对账单对象**，对账 = 应计余额 + 未开票报表 + 匹配暂挂；仅金蝶有「对账单 → 应付单 → 发票」两跳（多一跳即多一处可改数） | **不做可写对账单 / 确认单**；客户需要金蝶式体验时只补**只读**对账查询页 + 导出（§8.2 P1），不引入确认状态与审批流 |
| `V-1` 供应商关联 | Fusion 收敛到 Supplier Site 单一键，行上不留并行路径 | **保持 `receipts.supplier_party_id → vendor_accounts.id` 单一关联键**，不新增映射表；补「孤儿行」完整性校验（关联不到 `vendor_accounts` 的行计数告警） |
| `V-6` 基线快照 | SAP MR11 / Fusion 期末应计都以**期末冻结**为基线，无独立「切换基线快照」机制 | **以 M5 首期 `posted` 批次为基线**（`grir_accrual_runs` 即期末冻结快照）；验收 1 以「视图合计 = 批次合计」取证，不再新增快照机制 |
| `V-11` 发货行基数 | SAP 调度协议虽有发货量，但**开票锚点始终是 GR（收货）**，发运量只是上界 | **维持 `planned_qty` 基数**（V-11 原结论）；需要精确实发量时再新增 `shipment_lines.shipped_qty`，单列 P2 一期 |

**下一步建议（不排期，按投入产出排序）**

1. `R-UNINV-08` 模式漂移检测：同一 PO 计划行的 `billing` 池与 `ap_match` 池不得同时有消耗，**仅告警不拦截**（多源头研究 §4.2 甲路线，成本一条完整性查询，防重复计数）。
2. 只读对账查询页：三段式（待开票 / 差异与红冲 / 导出），纯聚合查询 + 前端，不新增对象（§8.2 P1）。

---

## 13. 实现方案细化（单一事实规范审视版，2026-11-29）

> 本章是 M2.5 / M3 的落地口径。**与 §12 冲突时以本章为准**（§12 已同步修正）。

### 13.1 审视发现：4 处重复 owner（已改设计）

| # | 原设计 | 审视结论 | 修正 |
|---|---|---|---|
| A1 | 新增 `resolve_tolerance()` / `evaluate_tolerance()` 判容差 | 容差已有唯一 owner：`_allowed_bounds()`（`vendor_invoice_match_service.py` L918）+ `resolve_param()`（L746）+ 平台 `ControlParameterResolver`；参数码 `vi_price_tolerance` / `vi_qty_tolerance_receipt` / `vi_qty_tolerance_order` / `vi_rounding_tolerance_abs`；`basis`(percent/absolute)、`direction`(upper/lower/both) 已是参数元数据 | 不新增判定函数；只给 `resolve_param()` 加「供应商覆盖」前置层（F15 改为「复用既有 owner」）|
| A2 | 新建例外队列表 + 新 `exception_flag` | 已有 `match_status='exception'` + `match_exception_reason`（20+ 码）+ `vendor_invoice.override_match`（放行原因必填）| 队列 = 查询条件（列表过滤器），不建表；只补 2 列数据载体 |
| A3 | 新增 `status='frozen'` | 状态枚举 5 值，新增会牵动状态机 / 过账前置 / 前端可见性 3 处；而「不可过账」已由 `match_status ∈ {matched, overridden}`（YAML L1029）表达 | 不新增状态 |
| A4 | KPI 出 `stp_rate` | **无事实源**：现有字段只有 `match_status` / `match_pricing_mode`，没有「是否人工改动」审计；用「是否例外」近似会与原定义背离 | P0 不出 `stp_rate`；先出台账侧行数 / 金额类 KPI（F16），`stp_rate` 待 M3 有审计字段后另立 |

### 13.2 增量后的单一事实边界

- 不变：F1–F3 只在视图；F4–F5 只在 `_resolve_match_mode(s)`；F6 只在 `classify_bucket()`。
- 新增：F14 `classify_aging()`、F16 `metrics()`（均在 `SupplierUninvoicedService`）。
- M3 **不新增事实 owner**，只新增 2 列数据载体 + 复用 F15。

### 13.3 M2.5 落地清单（无迁移、无新动作）

**Step 1｜`meta/services/supplier_uninvoiced_service.py`**

- 常量：`AGING_EDGES = (30, 60, 90)`、`AGING_UNASSIGNED = 'UNASSIGNED'`、`ERR_AS_OF_INVALID`（命名照 `InventoryAgingService.BUCKETS` / `BUCKET_LABEL_UNASSIGNED`，见 §14.1；**不新建控制参数**）。
- `classify_aging(row, as_of) -> str`（F14 唯一 owner）：
  - `anchor = row['posting_date'] or row['promised_date']`；两列皆空 → `AGING_UNASSIGNED`；
  - `days = max(0, (as_of - anchor).days)`；按 `AGING_EDGES` 切桶（`<=30 / <=60 / <=90 / else`，分界含端点，测试须钉死 30/31、60/61、90/91）；
  - 标签由 `_aging_labels(edges)` 派生并随响应 `dicts.aging` 下发，前端不硬编码。
- `list(..., as_of=None, aging=None)`：
  - `as_of` 缺省 = `date_to`；`as_of < date_to` → `ERR_AS_OF_INVALID`（避免「区间含未来行、账龄为负」的口径歧义）；
  - 过滤仍只用 `date_from/date_to`，`as_of` **不参与** SQL 过滤（不产生第二套日期口径）；
  - `aging` 过滤在 `classify_aging()` 之后执行，与 `bucket` 同层（SQL 不分桶，保持 F6 精神）；
  - 返回值新增 `as_of`、`generated_at`、`metrics`。
- `metrics(rows)`（F16 唯一 owner，纯函数）：
  - 入参 = `enriched`（激活 / 桶过滤后、**分页前**的全量），按 `(supplier_account_id, currency_code)` 分组；
  - 字段：`open_line_count`、`open_qty`、`open_amount`、`amount_missing_count`、`accrual_open_amount`（仅 `accrual_eligible==1`）、`draft_row_count`（`draft_qty>0`）、`aged_90_plus_count`、`aged_90_plus_amount`；
  - 不提供跨供应商 / 跨币种合计；不进入分页。

**Step 2｜`meta/api/supplier_uninvoiced_api.py`**

- 入参：`as_of`（原始字符串，交给服务解析 —— 与 `inventory_aging_api` 同构）、`aging`（逗号分隔，`_arg_list`）、`aging_edges`（可选，正整数逗号分隔，服务内 `_normalize_edges` 校验）。
- 响应：`ok({... 'as_of', 'generated_at', 'metrics', 'dicts': {'bucket': ..., 'aging': ...}})`；`metrics` 作为列表响应的 summary 块（**不单开端点**）。
- 错误：参数错误 → 400 + `code` + `details`；聚合异常 → 500 + `ERR_LEDGER_QUERY` + `details=str(error)`（照 `inventory_aging_api` 两级处理）。

**Step 3｜前端**

- `src/services/supplierUninvoicedService.js`：JSDoc 补 `as_of` / `aging` / `metrics`，**不新增函数**（保持单一取数入口）。
- `src/views/Purchase/SupplierUninvoicedLedger.vue`：
  - `filters.asOf`（默认 `dateRange[1]`，随 `dateRange` 变更同步，只读展示）、`filters.aging`（多选）；
  - 「账龄」列：`el-tag` + `dicts.aging` 标签；`UNASSIGNED` 显示 `—` 且 `row-muted`；
  - 枚举标签单一来源：页面移除本地 `BUCKET_LABELS` 常量，改读 `dicts.bucket`（服务派生），避免前后端两份枚举（§14.2 M3）；`BUCKET_ORDER` 保留为渲染顺序。
  - KPI 区：行数 / 未开票金额（**按币种并列渲染，不加总**）/ 可计提金额 / 90+ 金额；`amount_missing_count>0` 时出 `el-tag` 提醒；
  - 草稿提交：`lastDraft` ref（`{invoice_id, invoice_no}`），`submitInvoice()` 成功后赋值；卡片右上「提交草稿 #id」→ `callAction('vendor_invoice.submit', { id })`；成功后清空并刷新；
  - **禁止**：前端算账面天数、金额合计、任何比率。

**Step 4｜文档与测试**

- Spec §7.5 实施记录 + 验收 6/7 的取证命令。
- 新增 `meta/tests/service/test_supplier_uninvoiced_metrics.py`（8 例）：
  1. `test_as_of_defaults_to_date_to`（响应回显且行集与不传一致）
  2. `test_as_of_before_date_to_rejected`（`ERR_AS_OF_INVALID`）
  3. `test_aging_bucket_boundaries`（0/30/31/60/61/90/91 天）
  4. `test_aging_bucket_unknown_when_no_dates`
  5. `test_aging_filter_applied_after_classify`
  6. `test_metrics_grouped_by_supplier_and_currency`
  7. `test_metrics_accrual_amount_only_accrual_eligible`
  8. `test_totals_groups_unchanged_by_aging`

### 13.4 M3 落地清单（复用既有 owner，2 处迁移）

1. **迁移**：`vendor_accounts` + `invoice_price_tolerance_override`、`invoice_qty_tolerance_override`（DECIMAL NULL）；`vendor_invoice_headers` + `exception_owner_id`（INT NULL）、`exception_disposition`（TEXT NULL，枚举 `return_to_supplier / price_adjust / partial_accept / hold`）。
2. **容差**：`resolve_param()` 增可选 `supplier_account_id`，供应商有覆盖值时优先返回，否则原四维链不变；`_allowed_bounds()` 透传；4 个调用点传 `header['supplier_account_id']`。
3. **放行校验**：`override_match` 动作前置——超差（命中 `match_exception_reason` 前缀 `price_*` / `qty_*`）且未填 `exception_owner_id` / `exception_disposition` 时拒绝；写入点只在此动作。
4. **例外队列**：不发新接口，发票列表加 `match_status=exception` 快捷筛选（字段已 filterable，索引 `idx_vendor_invoice_supplier_status` 可覆盖）。
5. **例外率**：归采购发票报表；台账不出现率值。

### 13.5 风险与回归

| 风险 | 影响面 | 对策 |
|---|---|---|
| `resolve_param` 插入供应商层 | 价格 / 数量 / 费用 / 税额 / 舍入全部容差判定 | 供应商为空 ⇒ 原路径逐字节不变；全量跑 `test_vendor_invoice_*`，并以 `test_vendor_invoice_posting_policy.py` 现有 6 个失败为基线比对 |
| `as_of < date_to` 拒绝 | 前端默认值需与 `dateRange` 同步 | `dateRange` change 时同步 `asOf`；`asOf` 只读展示 |
| 账龄分桶跨币种 | 金额不可加总 | `metrics` 按币种分组，不含跨币种合计 |
| M3 必填校验影响存量 | 已 `overridden` 的历史单据 | 只对「本次放行且超差」校验，存量不回填、不追溯 |

### 13.6 验收映射

| 验收 | 覆盖步骤 |
|---|---|
| 验收 6（`as_of` / 账龄 / `totals` 键不变） | Step 1 + 测试 1–5、8 |
| 验收 7（`metrics` 口径与分组） | Step 1 + 测试 6–7 |
| 验收 2/3（既有台账回归） | M1 既有测试全绿，`totals` / `mode_summary` 字段不变 |

---

### 13.7 M4 落地口径（2026-11-30 细化：B5 排除 + `shipment_based` 打通）

**结论表（已按现有代码核对）**

| 待决 | M4 口径 | 依据 |
|---|---|---|
| `V-2` 委外 B5 | **不纳入**台账 / 暂估，不排期 | 委外收货行不进 `receipt_lines`，`_open_qty()` 的 gr_based 分支对委外锚点恒 0，属一次性校验语义（R-OS-17），不是余量模型；并入视图会**改变匹配 / 写边行为**（§2.4）|
| `V-7` 计提 | `accrual_eligible=0` 不变（v405 已实现）| `shipment_lines` 是 `delivery_lines` 的只读视图，买方无 GR 过账；`metrics.accrual_open_amount` 已按 `accrual_eligible==1` 统计，B3 自动排除（F12/F16）|
| `V-10` 日期 | B3 `posting_date = date(COALESCE(shipped_at, planned_date))` | B3 唯一可用的会计事实是「已发货」；现状 `posting_date` / `promised_date` 皆空 ⇒ **日期过滤必填时 B3 行完全不可见**，属缺口。`promised_date` 保持 NULL，不引入第二套日期规则 |
| B3 基数 | 沿用 `shipment_lines.qty = planned_qty` | `delivery_lines` 只有 `planned_qty` / `billed_qty`，无实发量；新增 `shipped_qty` 牵动发运写侧，单列（`V-11`）|
| B3 取价 | PO 行单价 `purchase_order_lines.unit_price`，取不到置 NULL；`price_source='po'` | 与 F10「与匹配同源」一致；不新增取价来源、不兜底 |
| B3 欠票桶 | 仍落 `uninvoiced_receipt`（欠票性质），**是否计提只看 `accrual_eligible`** | §2.5 口径 2：`accrual_eligible` 不能由 `bucket` 推导；页面文案区分「欠票」与「可计提」|

**落地步骤（1 处迁移 + 1 处 YAML + 2 处服务）**

1. 迁移 `meta/migrations/v412__supplier_uninvoiced_view_shipment_date.py`：`DROP VIEW IF EXISTS v_supplier_uninvoiced_line` 后重建，B3 分支仅把 `posting_date` 从 `NULL` 改为 `date(COALESCE(d.shipped_at, d.planned_date))`，其余列与 `ORDER` 保持 v405 原样。视图 SQL **在 v412 内完整复制**（不 import v405，避免老库重放顺序耦合）；`verify()` 断言 B3 `posting_date` 非空且 `accrual_eligible=0`；rollback 重建回 `NULL` 版本。（编号留痕：原定 `v409`，落实现时发现 v409 已被批次 F 的 CAP-25 `period_close_status` 预留、v410 已落 `activity_log`、v411 为 CAP-26 条件号，故顺延为 **v412**。）
2. `supplier_uninvoiced_actions.py`：`SOURCE_SPECS` 增 `shipment_line`（`ANCHOR_SPECS` 已含该 spec）；状态守卫走既有 `_assert_shipment_status`，要求发运行与交货单均已 `shipped/delivered`。
3. `vendor_invoice.yaml`：`line_source_policy.invoice` 增 `shipment_line`，否则内核插入行时按来源白名单拒绝。
4. 前端：台账行「开票」按钮对 `source_object='shipment_line'` 放开；行提示由「发货行待 V-7」改为「按发运量开票（计划量口径）」。
5. 测试：
   - 视图迁移：B3 `posting_date` 取 `shipped_at`、为空回退 `planned_date`；`accrual_eligible=0`；区间过滤可达。
   - 动作：原 `test_shipment_anchor_unsupported_in_m2` 改为 `test_shipment_anchor_supported_in_m4`（草稿行落 `shipment_line_id`、头 `match_mode='shipment_based'`）。
   - 反向：委外锚点仍 `SUPPLIER_UNINVOICED_ANCHOR_UNSUPPORTED`（B5 排除证据）。
6. 门禁：`declaration_gate` / `schema_lint` / `sync_schema --check` / `migration_registry --check`（`vendor_*` 无 FAIL）。

**不做**：不新增 `delivery_lines.shipped_qty`、不改 B3 基数算法、不新增状态 / 动作 id / 权限码 / 容差 owner、不把日期口径拆成第二套、不做 B5 与 GR/IR 计提（M5）。

**验收**：见 §8 验收 8–10。

---

### 13.8 M5 落地口径（2026-11-30 细化：GR/IR 期间暂估）

**决策（PM 已确认）**

| 待决 | M5 口径 | 理由 |
|---|---|---|
| `V-8` 科目 | `grir_accrual_lines.accrual_account_id` 列保留、写 NULL；**不新增**科目映射表 | 平台无总账 / 科目表，`AP_ACCRUAL` 分录也无科目字段；勾稽唯一口径 = §11.6 视图 `SUM(open_amount)`。等总账模块落地再回填，避免本期引入无消费方的映射表 |
| `V-9` 币种/汇率 | 沿用视图兜底：无币种=`CNY`、无汇率=1（v405 已 `COALESCE`）；`valuation_price IS NULL` 的行跳过并累计 `skipped_price_missing` | 不在 M5 二次判定，避免与 F10 取价出现第二套口径 |
| 计提范围 | 只取 `accrual_eligible=1`（B2 收货 / B4 寄售）；B1/B3 为 0（`V-7` 已决）；B5 不纳入（`V-2`）| §11.3 |

**交付清单（两表 + 三动作 + 一原语 + 一红冲创建器）**

1. **迁移** `meta/migrations/v413__grir_accrual_run.py`（migrate / verify / rollback 三函数，文件名排序自动执行，无需注册表）：
   - `grir_accrual_runs`：`id` PK / `run_no` UNIQUE / `period_code`（`YYYY-MM`）/ `org_id` / `currency_code` / `as_of` DATE / `status`（`draft|posted|reversed`，默认 `draft`）/ `posted_at` / `created_at` / `updated_at` / `created_by` / `updated_by` / `tenant_id`；**UNIQUE(period_code, org_id, currency_code)**（§11.5）。
   - `grir_accrual_lines`：`id` PK / `run_id` / `line_no` / `source_object` / `source_line_id` / `supplier_account_id` / `item_id` / `uom_id` / `qty_snapshot` / `price_snapshot` / `amount_snapshot` / `posting_date` / `accrual_account_id`（NULL）/ `reversed_by_line_id` / `created_at` / `updated_at`；索引 `(run_id)`、`(reversed_by_line_id)`。
   - 菜单 `grir-accrual`（`/purchase/grir-accrual`，`page_type=object_list`，`primary_object_type=grir_accrual_run`，父菜单 `procurement`）+ 权限 `grir_accrual:read|generate|post|reverse`；菜单必须登记进 `meta/scripts/init_menu_permissions.py` 的 `MIGRATION_OWNED_MENUS`。
   - `verify()`：两表存在、唯一约束/索引存在、菜单与权限行存在；`rollback()`：DROP 两表（先 lines）+ 菜单 `is_active=0` + 删 `menu_permissions` / 授权行。
2. **YAML**（元数据驱动，先声明后迁移）：
   - `meta/schemas/grir_accrual_run.yaml`：头字段 + `status` 枚举 + `relations` + `ui_view_config`（list：`run_no/period_code/org_id/currency_code/status/as_of/posted_at`）+ `action_runtime` 三动作（`generate` / `post` / `reverse`，handler `meta.services.grir_accrual_actions:<fn>`）+ `doc_effect.posting`（`primitives: [ap_accrual, ap_accrual_debit]`）+ `doc_effect.reversal`（`from_states: [posted]`、`to_state: reversed`、`create_document.primitive: grir_accrual_reversal_run`、`order: declared`）+ `transitions`。
   - `meta/schemas/grir_accrual_line.yaml`：子表字段 + 到 `grir_accrual_run` 的 reference 关系。
   - 同步：`python -m meta.tools.sync_schema --generate`、`python tools/gen_tenant_tables.py`。
3. **原语**：
   - `meta/core/posting_primitives.py` 新增 `ap_accrual_debit`（`direction='debit'`、金额取绝对值、0 跳过）；`ap_accrual` 行为不变（正额 credit）。
   - `meta/core/reversal_primitives.py` 新增 `DOC_CREATORS['grir_accrual_reversal_run']` → `GrirAccrualService(ds).create_reversal_run(doc_id, reason=...)`。
4. **服务** `meta/services/grir_accrual_service.py`：
   - `generate(org_id, period_code, currency_code, as_of=None)`：校验期间格式；`as_of` 默认期末；唯一性预检（`GRIR_RUN_EXISTS`）；从视图取 `accrual_eligible=1 AND posting_date IS NOT NULL AND posting_date <= as_of` 且 `tenant_id=org_id` / `currency_code` 匹配；`valuation_price` 空的行跳过并计数；**负余量照收**（`amount_snapshot<0`）；全部写快照（`R-GRIR-01`）。
   - `post(run_id)`：`draft→posted`；`build_entries` 生成分录（`ap_accrual` + `ap_accrual_debit`），断言 `Σentry.amount == Σamount_snapshot`；**平台无总账表，分录不落第二张表**（V-8），结果随动作返回供对接；写 `posted_at`。
   - `reverse(run_id, reason)`：`reversal_orchestrator.execute(schema_id='grir_accrual_run', ...)`；创建器建**次期**批次（`period_code` = 下月、`as_of` = 次期首日、`status='posted'`、行金额取负、`reversed_by_line_id` 指向原行），原批次置 `reversed`。
   - 读接口：`get_run` / `list_runs` / `reconciliation()`（§11.6 视图聚合，不自行复算）。
5. **API** `meta/api/grir_accrual_api.py`：`GET /api/v2/grir-accrual/runs`、`GET /runs/<id>`（含 lines）、`GET /reconciliation`；在 `meta/core/app_builder.py`（import + register_blueprint，约 L606/L708）与 `meta/server.py`（约 L1367）各加一行。
6. **前端**：走 `MetaListPage` 自动渲染（菜单 `object_list` + YAML `ui_view_config`），动作按钮调 `POST /api/v2/action/grir_accrual_run.<action>`；不新增静态路由。
7. **测试**：
   - `meta/tests/migrations/test_grir_accrual_run.py`：迁移幂等 / verify / rollback / 期间唯一约束 / 菜单权限。
   - `meta/tests/service/test_grir_accrual_service.py`：快照含负额、NULL 价跳过、`posting_date IS NULL` 不入批、`R-GRIR-01`（生成后改源数据快照不变）、post 分录方向、重复期间被拦、`reconciliation` 与视图一致、红冲生成次期负额批次。
   - `meta/tests/service/test_posting_primitives.py` 补 `ap_accrual_debit` 用例。
8. **门禁**：`sync_schema --check --against snapshot`、`gen_tenant_tables.py --check`、`declaration_gate`、`schema_lint`、`migration_registry --check/--register`、`platform_check`。

**不做**：MR11 式自动重分类（§12.6）、总账/科目映射表、供应商门户、B5 纳入、B3 计提、逐行修改已过账批次。

**验收**：§8 验收 5（视图 `SUM(open_amount)` 与批次 `SUM(amount_snapshot)` 对账）。

---

## 14. 元数据模型驱动审视（M2.5 修正，2026-11-29）

> 本章按平台「元数据 / Schema 驱动 + 门禁」规范复核 §13；**冲突以本章为准**，§13.3 已同步修正。

### 14.1 平台既有先例（必须对齐，禁止另起体系）

| 关注点 | 既有实现 | 本方案对齐方式 |
|---|---|---|
| `as_of` | `meta/api/inventory_aging_api.py` L10：定位为「SQL 视图表达不了的运行时参数」，API 只透传原始字符串 | 同构：API 不 parse，服务唯一解析 |
| 分桶 | `InventoryAgingService.BUCKETS = (30, 60, 90, 180)` + `_normalize_edges()` + `_bucket_for()` + `BUCKET_LABEL_UNASSIGNED`，**不是控制参数** | 同构：`AGING_EDGES = (30, 60, 90)` + 同名 helper；不扩 `control_parameter_value` 维度 |
| 汇总块 | `_summarize()` 随 `report` 响应返回，不单开端点 | `metrics` 作为 list 响应 summary 块 |
| 只读 API 形态 | 复用权限码；`_arg_*` 校验抛域错误；400（参数）/ 500（聚合）两级 | 同构；权限继续复用 `supplier_uninvoiced:read` |
| 字段声明 | [vendor_account.yaml](file:///d:/filework/excel-to-diagram/meta/schemas/vendor_account.yaml#L342-L382) 的 `invoice_match_mode`：`db_column / nullable / enum_values / value_help / semantics / ui` | M3 四个新列照此格式声明 |
| 枚举下拉 | `value_help.enum_type_id` + 迁移 seed `enum_types / enum_values`（v406 `vendor_invoice_match_mode`）| `exception_disposition` 同法，不在前端硬编码选项 |
| 参数 seed | `v253__vendor_invoice_type_seed.py` 元组 `(code, name, domain, value_type, default, direction, basis, description)` | 本方案**不新增参数**（见 M2）|
| 门禁 | `sync_schema --check --against snapshot`、`declaration_gate`、`message_catalog --check` | M3 必跑（§14.5）|

### 14.2 审视发现（6 条，已修正）

- **M1｜`as_of` 解析归属**：不在 API 层 parse，交给服务唯一解析，否则出现两处日期校验。
- **M2｜账龄分桶不建控制参数**：平台先例是「类常量 + 可选 edges 覆盖 + 归一化校验」；建参数会扩 `control_parameter_value` 维度（违反既有禁令），且需参数发布审计。
- **M3｜枚举标签单一来源**：账龄标签由服务从 edges 派生并随 `dicts` 下发；页面现有 `BUCKET_LABELS` 一并改为读 `dicts.bucket`，消除前后端两份枚举。
- **M4｜一处视图迁移**：B3 日期口径需 `v412` 重建视图（§13.7，编号由 v409 顺延）；不注册 View BO、不新增权限码，仅 `vendor_invoice.yaml` 的 `line_source_policy.invoice` 增 `shipment_line` ⇒ 必须跑 `declaration_gate` + `sync_schema --check`。
- **M5｜M3 先声明后迁移**：YAML → `sync_schema --generate` → `--check` 绿 → 迁移 → `declaration_gate` → `message_catalog --check`；顺序颠倒会被 pre-commit 拦。
- **M6｜M3 不改动作注册表**：放行校验写进既有 `override_match` 处理器内部，不新增 action id、不改 `bo_action_registrations`。

### 14.3 M2.5 最终文件清单（元数据视角）

| 文件 | 动作 | 触门禁 |
|---|---|---|
| `meta/services/supplier_uninvoiced_service.py` | +`AGING_EDGES` / `classify_aging` / `_aging_labels` / `_normalize_edges` / `metrics`；`list()` 增参 | 否 |
| `meta/api/supplier_uninvoiced_api.py` | +`as_of` / `aging` / `aging_edges` / `dicts`；+500 兜底 | 否 |
| `src/services/supplierUninvoicedService.js` | 仅 JSDoc | 否 |
| `src/views/Purchase/SupplierUninvoicedLedger.vue` | +账龄列 / KPI 卡 / 草稿提交；移除本地桶标签 | 否 |
| `meta/tests/service/test_supplier_uninvoiced_metrics.py` | 新增 9 例（§13.3 八例 + `aging_edges` 覆盖）| 否 |
| `docs/specs/spec-supplier-uninvoiced-ledger-2026-11-29.md` | §7.5 实施记录 | 否 |

无 YAML、无迁移、无 enum seed、无动作注册变更 ⇒ M2.5 一次提交即可，不触发任何元数据门禁。

### 14.4 M3 元数据落地顺序（不可调换）

1. `meta/schemas/vendor_account.yaml`：`invoice_price_tolerance_override` / `invoice_qty_tolerance_override`（`type: decimal`、`nullable: true`、`semantics.meaning` 写明「空 = 继承组织参数」）。
2. `meta/schemas/vendor_invoice.yaml`：`exception_owner_id`（引用型，按既有引用字段格式）、`exception_disposition`（`enum_values` + `value_help.enum_type_id`）。
3. `python -m meta.tools.sync_schema --generate` → `python -m meta.tools.sync_schema --check --against snapshot`。
4. 迁移 `v408__...`：四列 `ALTER TABLE` + seed `enum_types / enum_values`（`vendor_invoice_exception_disposition`）；菜单与权限不变。
5. `python -m meta.tools.declaration_gate` + `python -m meta.core.message_catalog --check`。
6. 回归：`test_vendor_invoice_*` 全量（含既有 6 个失败基线）、`test_supplier_uninvoiced_*`。

### 14.5 门禁与验收命令

| 目的 | 命令 |
|---|---|
| Schema 生成 | `python -m meta.tools.sync_schema --generate` |
| Schema 漂移 | `python -m meta.tools.sync_schema --check --against snapshot` |
| 声明门禁 | `python -m meta.tools.declaration_gate` |
| 文案目录 | `python -m meta.core.message_catalog --check` |
| 测试 | `python d:\filework\test.py --single <path>` |

> M2.5 只需最后一行；M3 全表必跑；M4 需 `sync_schema --generate/--check` + `declaration_gate` + 迁移测试（§13.7）。
