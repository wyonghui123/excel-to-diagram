# Spec：领域层通用化 P7 —— 单一事实源收尾（租户原语 / 读行器矩阵 / 声明覆盖率）

> 日期：2026-12-12｜前序：`spec-bo-generalization-p6-2026-12-12.md`（B0–B4 已落地，B5 登记至此）
> 状态：待批准（T0 已实测，见 §1；执行前不改行为）
> 硬约束（沿用 P5/P6）：数值 / 文案 / 规则码 / 错误码**逐位不变**；不碰在途域（`attendance_*` / `absence_*` / `payroll_*` / `piece_rate*` / `freight_order*` / `work_order*` / `fulfillment_*` / `purchase_order_fulfillment_service.py`）；测试唯一入口 `python d:\filework\test.py --file|--single`（禁 pytest，L1）；只 `git add` 自有文件并 `git commit -- <paths>`；不新建 .md（spec 除外）；多人并发禁 `git stash`（L7）。

## 0. 实现契约摘要（执行期只读本节）

| 批次 | 做什么 | 新增/改动 API | 出口条件 |
|---|---|---|---|
| **B0** | 只读盘点：72 处读行器「表 × 列 × 过滤 × 别名」差异矩阵；16 处租户变体分类（exists / insert / 多表 / 守卫+执行） | —— | 矩阵填满并写入本 spec §3.1；**矩阵未填满不许改 B2/B3 代码** |
| **B1** | L0 租户原语补齐：`tenant_exists` / `tenant_insert_parts` / `tenant_values_parts` | `meta/core/tenant_sql_guard.py` 增 2–3 个纯函数（无 SQL 执行、无表名解析） | 5 处私有副本归零（2 `_tenant_scoped_exists` + 3 `_tenant_scoped_insert_parts`） |
| **B2** | 租户判定单口径：`apply_tenant_scope` 内部改调 `is_tenant_scoped`（fail-safe 反向默认），去掉「未登记=不筛」的 fail-open 分支 | 无新 API；`tenant_sql_guard.apply_tenant_scope` 判定源改为 `tenancy.is_tenant_scoped` | 226 处调用点行为不变（REGISTRY 覆盖表集合不变）；新增闸门 `tenant_scope_dual` = 0 |
| **B3** | 读行器收敛：只合并矩阵里**列/过滤/别名逐字相同**的簇（预计 sales / purchase 各 1 簇），差异项保留并登记 | `meta/core/line_reader.py`（薄封装，按声明读行；不接管 SQL 拼接） | 合并簇数 ≥2 且定向测试全绿；差异簇登记 `READER_DIVERGENCE_ALLOWLIST` |
| **B4** | `table_name(entity)` 单参 + 声明缺失 fail-fast：删除冗余 fallback 字面量（实测 247 处；函数内 108 处删除、模块级导入期缓存 138 处保留） | `MetadataResolver.table_name(entity, fallback=None)`；`fallback=None` 且未声明 → 抛 `MetadataError` | 运行期（函数内）站点 fallback 全删；导入期常量按文件登记 allowlist；闸门 `table_name_fallback` 升级 ERROR |
| **B5** | 闸门扩面 + 解析链收口：错误码扫描从 `meta/services` 扩到 `meta/api` + `meta/core`（实测新增 152 个未登记码，存量入基线）；`audit_derived_fields` 删退役 / 冗余 alias 与朴素复数兜底 | `platform_check.collect_error_codes` 扫三目录（`ERROR_CODE_DIRS`）；`audit_derived_fields` 解析链收敛为 `materialization_registry → MetadataResolver → 非 BO 别名 → MetadataError` | 三目录错误码 ERROR 0（152 条存量基线豁免）；alias 字典只剩 1 项非 BO 片段（`user_group → orgs`） |

**明确不做（登记 P8）**：`inline_time` 扩判据（实测 252 处 / 100 文件）、单号统一走 `NumberSequenceEngine`（需产品确认格式契约）、状态机 YAML 驱动、`org_function` 建 BO、`TenantScopedQuery`（守卫+执行合一的统一封装）、金额 `snapshot_fields` 读声明（声明覆盖率 7/39 单据，先由 P7-B0 矩阵旁证再定）。

## 1. 背景与 P7 的定位

P6 已把「同一段骨架各写一份」的四类主干（表名副本 / 租户谓词副本 / 错误类导入 / 金额回写 / 行序号）收口。剩下的缺口不是「副本」，而是**真源分散**：判定口径两套、读行 SQL 72 份无量化差异、`table_name` 仍强制传 fallback（等于每个调用点各存一份表名）、闸门只覆盖三分之一代码面。

P6 §10.3 的四条结论即 P7 的范围来源：「真正让事实源唯一的 4 件事留 P7，都需要先清存量」。

### 1.1 T0 实测（2026-12-12，真实树）

| # | 事实 | 实测值 | 证据 |
|---|---|---|---|
| T1 | 读行器 helper 定义 | **80 处 / 44 文件**（去测试 5、`core/amount_writer` 2、`scripts` 1 → 生产 **72**，与 P6 §1 B-5 一致） | `def _load_(order\|line\|header)\w*\(` |
| T2 | 租户私有 helper 定义 | **21 处**（生产 15 + core 3 + 测试替身 3）；形态 6 类：`exists` ×2 / `insert_parts` ×3 / 多表片段 ×2 / 守卫+执行 ×7 / 列值拼装 ×1 | §1.2 表 |
| T3 | `MetadataResolver.table_name(` 调用点 | **270 处 / 59 文件**（含测试与闸门自检 8 处） | P6-B1 把 17 处副本替换为 resolver 调用后上升，非新增冗余 |
| T4 | 租户判定两套口径 | `TENANT_SCOPED_TABLES = (LEGACY ∪ SCHEMA) − PLATFORM − EXEMPT − VIEWS`（[tenancy.py:274](file:///d:/filework/excel-to-diagram/meta/core/tenancy.py#L274)）；`is_tenant_scoped` **反向默认**（未登记=True）；`apply_tenant_scope` 用 **`table not in TENANT_SCOPED_TABLES` 即原样返回**（未登记=不筛） | 生成器漂移时 raw SQL 静默跨租户 |
| T5 | 错误码闸门覆盖面 | `collect_error_codes` 只扫 `meta/services`（[platform_check.py:783](file:///d:/filework/excel-to-diagram/meta/tools/platform_check.py#L783)） | `meta/api` / `meta/core` 的错误码无人拦 |
| T6 | 金额声明覆盖 | `snapshot_fields` 仅 **7 个 schema**（inventory_adjustment / inventory_count / purchase_order / receipt / sales_quotation / shipment / transfer_shipment） | 39 个事实单据里 7 → P8 |
| T7 | 表名 fallback 现状 | `table_name_fallback` WARN 闸门 **0 命中**（无「字面量 ≠ 声明」），即 270 处 fallback **全是声明值的副本** | P6-B0 实跑 |

### 1.2 租户变体 16 处（P7-B1 的迁移清单）

| 形态 | 站点 | 缺口 |
|---|---|---|
| 自拼 `exists` WHERE | [assignment_permission_grant_service.py:214](file:///d:/filework/excel-to-diagram/meta/services/assignment_permission_grant_service.py#L214)、[security_member_exception_service.py:176](file:///d:/filework/excel-to-diagram/meta/services/security_member_exception_service.py#L176) | 缺 `tenant_exists(...)` |
| 自拼 INSERT 列（逐字三副本） | [allocation_service.py:37](file:///d:/filework/excel-to-diagram/meta/services/allocation_service.py#L37)、[pricing_service.py:54](file:///d:/filework/excel-to-diagram/meta/services/pricing_service.py#L54)、[permission_service.py:38](file:///d:/filework/excel-to-diagram/meta/services/permission_service.py#L38) | 缺 `tenant_insert_parts(...)` |
| 多表片段 / 取值 | [org_membership_projection_service.py:133,141](file:///d:/filework/excel-to-diagram/meta/services/org_membership_projection_service.py#L133)、[workflow_engine.py:59,72](file:///d:/filework/excel-to-diagram/meta/core/workflow_engine.py#L59) | 缺「多表 × tenant_condition 组合」；`workflow_engine` 在 core，已可直用 `tenant_condition` → 本批先归 core 侧 |
| 守卫 + 执行合一 | [external_worker_account_service.py:76,87](file:///d:/filework/excel-to-diagram/meta/services/external_worker_account_service.py#L76)、[print_repository.py:76](file:///d:/filework/excel-to-diagram/meta/services/print_repository.py#L76)、[compliance_record_service.py:86,91,99](file:///d:/filework/excel-to-diagram/meta/services/compliance_record_service.py#L86)、[user_api.py:43](file:///d:/filework/excel-to-diagram/meta/api/user_api.py#L43)、[master_data_merge.py:826](file:///d:/filework/excel-to-diagram/meta/core/master_data_merge.py#L826)、[control_parameter_service.py:74](file:///d:/filework/excel-to-diagram/meta/core/control_parameter_service.py#L74) | 需 `TenantScopedQuery` 设计 → **P8**，本批只登记 |
| 列/值拼装 | [workflow_engine.py:59,72](file:///d:/filework/excel-to-diagram/meta/core/workflow_engine.py#L59) | 可并入 `tenant_insert_parts` 的 values 变体（B1） |

## 2. 范围与非目标

### 在范围内

- B0 只读矩阵（读行器 72 + 租户 16 分类）。
- B1 `tenant_exists` / `tenant_insert_parts`（+ values 变体）下沉 `core/tenant_sql_guard.py`，迁移 5 处 + core 侧 2 处。
- B2 租户判定口径统一（`apply_tenant_scope` 改用 `is_tenant_scoped`）+ 只读闸门 `tenant_scope_dual`。
- B3 读行器**同构簇**合并（`core/line_reader.py` 薄封装），异构簇登记。
- B4 `table_name(entity)` 单参 + 未声明 fail-fast（分批删 fallback 字面量）。
- B5 错误码闸门扩面 + `audit_derived_fields` 解析链收敛。

### 非目标

1. **不做 `inline_time` 扩判据**：实测 252 处 / 100 文件，且大量是「业务日 vs 系统时」混用，需先出时区口径文档 → P8。
2. **不做单号统一**：12 处单据号含周期/前缀/位数，属产品口径，改动即动单据编号。
3. **不做状态机 YAML 驱动**：`document_status` 补 `is_terminal/assert_transition` 会改动作可用性判定。
4. **不做 `TenantScopedQuery`**：守卫+执行合一涉及 7 个站点、3 类 `ds/conn` 入口签名，先设计再实施。
5. **不读金额声明**（`snapshot_fields`）：覆盖率 7/39 时读声明会造成「部分单据读、部分硬编码」的更差形态。
6. **不动 `table_name` 的 153→270 处之外新逻辑**：B4 只删「冗余 fallback」，不改解析顺序。

## 3. 批次设计

### 3.1 B0 只读矩阵（前置交付物）

**读行器矩阵**（72 行，列：文件:行 / 函数 / 表 / 列集合 / 过滤 / 别名 / 租户包装 / 返回形态）：

按「列集合 + 过滤 + 别名」三键做等价类划分，落成本 spec §3.1.1（执行期回填）。判据：

| 簇 | 判定 | 处置 |
|---|---|---|
| **同构** | 三键逐字相同（表名可有差异 → 参数化） | B3 合并到 `line_reader.load_lines(...)` |
| **近同构** | 仅 `status` 过滤或列顺序不同 | 显式参数化（`status_filter=`），不猜缺省 |
| **异构** | 列集合不同 / 有派生列 / `invoice_id AS order_id` 类别名 | 保留，登记 `READER_DIVERGENCE_ALLOWLIST` |

**租户变体分类**：§1.2 已给出，B0 只需为 `exists` / `insert_parts` 写「逐字对照」证明三副本相同（差异非零则各自保留）。

#### 3.1.1 读行器矩阵（72 处，2026-12-12 实测回填）

判据按「列集合 + 过滤 + 别名」三键，簇代码：**A**=同构·读行（B3 合并）/ **B**=近同构·读行（仅 `ORDER BY` 尾差，参数化）/ **C**=异构·读行（allowlist）/ **D**=声明驱动已收敛（`LineItems`，不改）/ **E**=单行读取·列集各异（allowlist）/ **F**=联查或派生列（allowlist）。`_scoped_query`/`_query_scoped`/`_query`/`_rows`/`_one` 均为「守卫+执行」私有包装（§1.2 第 4 类，P8 `TenantScopedQuery`）。

| # | 站点 | 函数 | 表 | 列集合 | 过滤 | 别名 | 访问层 | 簇 |
|---|---|---|---|---|---|---|---|---|
| 1 | `meta/services/amount_recalc_service.py:84` | `_load_header` | `HEADER_TABLE[object_type]` | id, status | id=? | - | ds.query | E |
| 2 | `meta/services/case_service.py:259` | `_load_line` | `case_line`（声明） | * | id=? | - | LineItems | D |
| 3 | `meta/services/consignment_consumption_service.py:125` | `_load_header` | `consignment_consumptions` | * | id=? / consumption_no=? | - | _scoped_query | E |
| 4 | `meta/services/consignment_consumption_service.py:141` | `_load_lines` | `consignment_consumption_lines` | * | consignment_id=? | - | _scoped_query | **A** |
| 5 | `meta/services/consignment_settlement_service.py:105` | `_load_header` | `consignment_settlements` | * | id=? / settlement_no=? | - | _scoped_query | E |
| 6 | `meta/services/consignment_settlement_service.py:121` | `_load_lines` | `consignment_settlement_lines` | * | settlement_id=? | - | _scoped_query | **A** |
| 7 | `meta/services/customer_consignment_service.py:134` | `_load_header` | `HEADER_TABLE` | * | id=? / consumption_no=? | - | _scoped_query | E |
| 8 | `meta/services/customer_consignment_service.py:151` | `_load_lines` | `LINE_TABLE` | * | consumption_id=? | - | _scoped_query | **A** |
| 9 | `meta/services/customer_invoice/lookup_mixin.py:166` | `_load_order` | `ORDER_TABLE` | * | id=? | - | ds.query | E |
| 10 | `meta/services/customer_invoice/lookup_mixin.py:181` | `_load_order_line` | `ORDER_LINE_TABLE` | * | id=? | - | ds.query | E |
| 11 | `meta/services/delivery_action_service.py:98` | `_load_lines` | `delivery_lines` | * | delivery_id=?（无 ORDER BY） | - | ds.query + try→[] | C |
| 12 | `meta/services/delivery_discrepancy_confirm.py:60` | `_load_lines` | `delivery_line` | * | delivery_id=?（ORDER line_no, id） | - | MetaRepository | **B** |
| 13 | `meta/services/engineering_change_service.py:388` | `_load_lines` | `LINE_TABLE` | * | change_id=? | - | apply_tenant_scope | **A** |
| 14 | `meta/services/fulfillment_orchestration_service.py:1117` | `_load_order` | `ORDERS_TABLE` | id, fulfillment_no, order_id, site_id, fulfillment_type, status, workflow_run_id | id=? | - | ds.query | E |
| 15 | `meta/services/fulfillment_orchestration_service.py:1129` | `_load_lines` | `LINES_TABLE l JOIN ITEMS_TABLE i` | l.id, l.fulfillment_line_no, l.item_id, i.item_type | l.fulfillment_order_id=? | `i.item_type AS item_type` | ds.query | C |
| 16 | `meta/services/grir_accrual_service.py:127` | `_load_header` | `RUN_TABLE` | * | id=? | - | _scoped_query | E |
| 17 | `meta/services/grir_accrual_service.py:136` | `_load_lines` | `LINE_TABLE` | * | run_id=? | - | _scoped_query | **A** |
| 18 | `meta/services/inventory_adjustment_service.py:511` | `_load_lines` | `inventory_adjustment_line` | * | adjustment_id=? | - | LineItems | D |
| 19 | `meta/services/inventory_count_service.py:882` | `_load_header` | `CNT_TABLE` | * | id=?（缺行抛 INV_COUNT_NOT_FOUND） | - | ds.query | E |
| 20 | `meta/services/purchase_contract_guard_service.py:1016` | `_load_order_currency` | `ORDER_TABLE o JOIN ORDER_LINE_TABLE l` | o.currency_id | l.id=? | `AS currency_id` | ds.query + try | F |
| 21 | `meta/services/purchase_contract_guard_service.py:1118` | `_load_order` | `ORDER_TABLE` | id, order_no, status, supplier_party_id, purchase_org_id, purchase_legal_entity_id, currency_id, order_date, requested_date | id=? | - | ds.query + try | E |
| 22 | `meta/services/purchase_contract_guard_service.py:1136` | `_load_order_line` | `ORDER_LINE_TABLE` | id, order_id, contract_line_id, qty, uom_id, status, net_amount | id=? | - | ds.query + try | E |
| 23 | `meta/services/purchase_contract_price_action.py:56` | `_load_line` | `purchase_contract_line` | id, contract_id, item_id, contract_qty, uom_id, unit_price, price_source, rate_table_id | id=? | `contract_id→order_id`、`contract_qty→qty`、`deliver_to_location_id=None` | LineItems | D |
| 24 | `meta/services/purchase_contract_price_action.py:69` | `_load_order` | `purchase_contracts` | id, contract_no, status, contract_date×2, currency_id, supplier_party_id, purchase_org_id, document_type_id, NULL | id=? | `contract_no AS order_no`、`contract_date AS order_date/price_date`、`NULL AS deliver_to_location_id` | ds.query | F |
| 25 | `meta/services/purchase_order_fulfillment_service.py:190` | `_load_order` | `_order_table()` | id, status, fulfillment_status | id=? | - | ds.query | E |
| 26 | `meta/services/purchase_order_guard_service.py:92` | `_load_line` | `purchase_order_line` | id, order_id, qty, unit_price, tax_code_id, tax_recoverable, header_discount_amount, header_surcharge_amount | id=? | - | LineItems | D |
| 27 | `meta/services/purchase_order_guard_service.py:99` | `_load_order` | `purchase_orders` | id, document_type_id, order_date, currency_id | id=? | - | append_tenant_condition | E |
| 28 | `meta/services/purchase_order_guard_service.py:1012` | `_load_order` | `purchase_orders` | id, order_no, status, document_type_id, purchase_org_id, purchase_legal_entity_id, supplier_party_id, currency_id, exchange_rate, exchange_rate_type, exchange_rate_date, approval_status, project_id | id=? | - | _query_scoped | E |
| 29 | `meta/services/purchase_order_guard_service.py:1024` | `_load_line` | `purchase_order_line` | id, order_id, line_type_id, item_id, uom_id, qty, unit_price, net_amount, tax_code_id, tax_rate_percent, tax_recoverable, parent_line_id, pricing_mode | id=? | - | LineItems | D |
| 30 | `meta/services/purchase_pricing_service.py:544` | `_load_line` | `purchase_order_lines` | id, order_id, item_id, qty, uom_id, unit_price, price_source, deliver_to_location_id | id=? | - | _query | E |
| 31 | `meta/services/purchase_pricing_service.py:551` | `_load_order` | `purchase_orders` | id, order_no, status, order_date, price_date, currency_id, supplier_party_id, purchase_org_id, document_type_id, deliver_to_location_id | id=? | - | _query | E |
| 32 | `meta/services/receipt/lookup_mixin.py:38` | `_load_order` | `_order_table()` | id, order_no, document_type_id, org_id, purchase_org_id, purchase_legal_entity_id, supplier_party_id, origin_purchase_order_id, origin_delivery_id, return_reason, project_id, deliver_to_location_id | id=? | - | ds.query | E |
| 33 | `meta/services/receipt/lookup_mixin.py:49` | `_load_order_line` | `_order_line_table()` | id, order_id, item_id, uom_id | id=? | - | ds.query | E |
| 34 | `meta/services/receipt/lookup_mixin.py:169` | `_load_lines` | `receipt_line` | `_LINE_COLUMNS`（19 列） | receipt_id=? + status 后过滤 | - | LineItems | D |
| 35 | `meta/services/sales_contract_guard_service.py:706` | `_load_order_currency` | `ORDER_TABLE o JOIN ORDER_LINE_TABLE l` | o.currency_id | l.id=? | `AS currency_id` | ds.query + try | F |
| 36 | `meta/services/sales_contract_guard_service.py:849` | `_load_order_line` | `ORDER_LINE_TABLE` | id, order_id, contract_line_id, qty, uom_id, status, net_amount | id=? | - | ds.query + try | E |
| 37 | `meta/services/sales_contract_guard_service.py:887` | `_load_order_header` | `ORDER_TABLE` | id, document_type_id, order_date, currency_id | id=? | - | ds.query + try | E |
| 38 | `meta/services/sales_order_amount_service.py:65` | `_load_line` | `sales_order_line` | id, order_id, qty, unit_price, tax_code_id, discount_percent, header_discount_amount, header_surcharge_amount | id=? | - | LineItems | D |
| 39 | `meta/services/sales_order_amount_service.py:72` | `_load_order` | `sales_orders` | id, document_type_id, order_date, currency_id | id=? | - | ds.query | E |
| 40 | `meta/services/sales_order_expand_service.py:418` | `_load_order` | `ORDER_TABLE` | id, order_no, document_type_id, order_date, status, currency_id | id=? | - | ds.query | E |
| 41 | `meta/services/sales_order_expand_service.py:424` | `_load_line` | `sales_order_line` | id, order_id, line_no, line_type_id, item_id, qty, uom_id, unit_price, tax_code_id, requested_date, plant_location_id, status, parent_line_id, component_no, configuration_id, pricing_mode | id=? | - | LineItems | D |
| 42 | `meta/services/sales_order_fulfillment_service.py:571` | `_load_order` | `ORDER_TABLE` | id, fulfillment_status | id=? | - | ds.query | E |
| 43 | `meta/services/sales_order_guard_service.py:1315` | `_load_order` | `sales_orders` | id, order_no, document_type_id, order_date, status, sales_org_id, org_id, currency_id, exchange_rate, customer_account_id, project_id | id=? | - | append_tenant_condition + try | E |
| 44 | `meta/services/sales_order_guard_service.py:1465` | `_load_line` | `sales_order_line` | id, order_id, line_no, line_type_id, item_id, qty, uom_id, tax_code_id, customer_item_code, description, reference_line_id, parent_line_id, component_no, configuration_id, pricing_mode | id=? | - | LineItems + try | D |
| 45 | `meta/services/sales_order_guard_service.py:2237` | `_load_line_schedule_context` | `sales_order_lines l LEFT JOIN type_definitions t` | l.id, l.order_id, l.qty, l.uom_id, l.plant_location_id, l.net_amount, t.delivery_relevant | l.id=? | `COALESCE AS net_amount/delivery_relevant` | append_tenant_condition（`l.`） | F |
| 46 | `meta/services/sales_order_header_discount_service.py:499` | `_load_order` | `sales_orders` | id, document_type_id, order_date, currency_id, header_discount_percent, header_surcharge_percent | id=? | - | ds.query | E |
| 47 | `meta/services/sales_order_pricing_service.py:314` | `_load_line` | `sales_order_line` | id, order_id, line_no, item_id, qty, unit_price, price_source, price_trace, status | id=? | - | LineItems | D |
| 48 | `meta/services/sales_order_pricing_service.py:320` | `_load_order` | `sales_orders` | id, status, document_type_id, order_date, price_date, currency_id, sales_org_id, customer_account_id, pricing_status, header_discount_percent, header_surcharge_percent, exchange_rate, exchange_rate_type, exchange_rate_date | id=? | - | ds.query | E |
| 49 | `meta/services/sales_order_refund_service.py:243` | `_load_lines` | `sales_order_lines l` | l.* | l.order_id=? + `l.id IN` 可选 | - | tenant_condition（`l.`） | C |
| 50 | `meta/services/sales_order_return_actions.py:169` | `_load_order_line_types` | `sales_order_lines l JOIN items i` | l.id, i.item_type | l.order_id=? AND (status IS NULL OR <>'cancelled') | `l.id AS line_id`、`COALESCE AS item_type` | _query（alias l） | F |
| 51 | `meta/services/sales_quotation_amount_service.py:20` | `_load_line` | `sales_quotation_line` | id, quote_id, qty, unit_price, tax_code_id, discount_percent | id=? | `quote_id→order_id` | LineItems | D |
| 52 | `meta/services/sales_quotation_amount_service.py:30` | `_load_order` | `QUOTE_TABLE` | id, document_type_id, quote_date, currency_id | id=? | `quote_date AS order_date` | ds.query | E |
| 53 | `meta/services/sales_quotation_conversion_service.py:136` | `_load_lines` | `sales_quotation_line` | * | quote_id=? | - | LineItems | D |
| 54 | `meta/services/sales_quotation_pricing_service.py:136` | `_load_line` | `sales_quotation_line` | id, quote_id, line_no, item_id, qty, unit_price, price_source, line_type_id, configuration_id, discount_percent, status | id=? | `quote_id→order_id` | LineItems | D |
| 55 | `meta/services/sales_quotation_pricing_service.py:146` | `_load_order` | `QUOTE_TABLE` | id, status, document_type_id, quote_date, price_date, currency_id, sales_org_id, customer_account_id, price_list_id, pricing_procedure_id, exchange_rate, exchange_rate_type, exchange_rate_date | id=? | `quote_date AS order_date` | ds.query | E |
| 56 | `meta/services/shipment_service.py:1884` | `_load_order` | `_order_table()` | id, order_no, org_id, order_date, status, ship_to_party_id, ship_to_address_text | id=? | - | ds.query | E |
| 57 | `meta/services/shipment_service.py:1903` | `_load_order_line` | `_order_line_table()` | * | id=? | - | ds.query | E |
| 58 | `meta/services/shipment_service.py:1924` | `_load_lines` | `shipment_line` | * | delivery_id=? | - | LineItems | D |
| 59 | `meta/services/transfer_order_guard_service.py:709` | `_load_header` | `_header_table()` | id, transfer_order_no, document_type_id, transfer_date, status, approval_status, fulfillment_status, from_org_id, to_org_id, legal_entity_id, from_location_id, to_location_id, reversal_of_transfer_id | id=? | - | _query | E |
| 60 | `meta/services/transfer_order_guard_service.py:721` | `_load_lines` | `_line_table()` | id, transfer_order_id, line_no, line_type_id, item_id, uom_id, qty, qty_shipped, qty_received, status | transfer_order_id=?（ORDER line_no, id） | - | _query | C |
| 61 | `meta/services/transfer_order_guard_service.py:735` | `_load_line` | `_line_table()` | 同 #60 | id=? | - | _query | E |
| 62 | `meta/services/transfer_order_service.py:1111` | `_load_header` | `HEADER_TABLE` | `_HEADER_COLUMNS`（19 列） | id=? | - | ds.query | E |
| 63 | `meta/services/transfer_shipment_service.py:385` | `_load_header` | `HEADER_TABLE` | `_HEADER_COLUMNS`（7 项） | id=? AND doc_type=? | 4 类别名（shipment_no/transfer_order_id/ship_date 等） | ds.query | F |
| 64 | `meta/services/transfer_shipment_service.py:400` | `_load_lines` | `LINE_TABLE` | `_LINE_COLUMNS`（5 项） | delivery_id=?（ORDER line_no, id） | 3 类别名（transfer_shipment_id/transfer_order_line_id/qty） | ds.query | C |
| 65 | `meta/services/transfer_shipment_service.py:418` | `_load_order_lines` | `TOL_TABLE` | id, transfer_order_id, item_id, uom_id, qty, qty_shipped, status | transfer_order_id=?（返回 dict 索引） | - | ds.query | C |
| 66 | `meta/services/vendor_invoice_amount_service.py:125` | `_load_line` | `vendor_invoice_lines` | id, invoice_id, qty, unit_price, price_includes_tax, tax_code_id, tax_rate_percent, tax_amount | id=? | `invoice_id AS order_id` | ds.query | E |
| 67 | `meta/services/vendor_invoice_amount_service.py:132` | `_load_order` | `vendor_invoices` | id, org_id, document_type_id, invoice_date, currency_id, supplier_gross_amount | id=? | `invoice_date AS order_date`（另派生 tax_mode/tax_tolerance_abs） | ds.query | F |
| 68 | `meta/services/vendor_invoice_charge_allocation_service.py:345` | `_load_header` | `HEADER_TABLE` | id, invoice_no, status, currency_id, org_id, document_type_id, net_amount, rounding_diff | id=? | - | apply_tenant_scope | E |
| 69 | `meta/services/vendor_invoice_charge_allocation_service.py:353` | `_load_lines` | `LINE_TABLE` | id, line_no, line_type_id, net_amount, qty, match_status, allocated_charge_amount | invoice_id=?（ORDER line_no, id） | - | apply_tenant_scope | C |
| 70 | `meta/services/vendor_invoice_match/base.py:96` | `_load_lines` | `_line_table()` | * | invoice_id=?（ORDER line_no, id） | - | _rows（租户） | **B** |
| 71 | `meta/services/vendor_invoice_match/base.py:102` | `_load_line` | `_line_table()` | * | id=? | - | _one（租户） | E |
| 72 | `meta/services/wave_allocation_service.py:474` | `_load_lines` | `wave_lines` | * | wave_id=?（ORDER line_no, id） | - | ds.query | **B** |

**簇统计**：A=5（#4/6/8/13/17）｜B=3（#12/70/72）｜C=8（#11/15/49/50/60/64/65/69）｜D=14（LineItems 已收敛）｜E=35（单行列集各异）｜F=7（联查/派生）。核对：5+3+8+14+35+7=72。

**B3 合并判定**：只有 A 簇三键逐字相同（列集合 `*`、过滤「单父键 = ?」、无别名），表名与父键名均由 `document.line_object` / `line_parent_field` 声明给出（已核对 5 个 YAML 均声明）。B 簇仅 `ORDER BY` 尾差（`line_no` vs `line_no, id`），按「近同构」参数化 `order_by=`，与 A 簇分开提交。C 簇差异为「显式列 / 类别名 / JOIN / `IN` 过滤 / 无排序」，登记 `READER_DIVERGENCE_ALLOWLIST`。原 spec §3.4 预期的「sales 1 簇 + purchase 1 簇」与实际不符：sales / purchase 的读行器全部落在 D 簇（已走 `LineItems`）或 C/F 簇（显式列或 JOIN），**无一可合并**；实际可合并的同构簇集中在 consignment / engineering_change / grir 三域。

#### 3.1.2 租户副本逐字对照（B1 依据）

| 副本 | 站点 | 逐字对照结果 | 处置 |
|---|---|---|---|
| `exists` ×2 | `assignment_permission_grant_service.py:214`、`security_member_exception_service.py:176` | **完全相同**（`tenant_condition(table, self.ds, tenant_id)` → `SELECT 1 FROM {table} WHERE id = ?` + 条件，`fetchone() is not None`） | 合并为 `tenant_exists` |
| `insert_parts` ×2 | `allocation_service.py:37`、`pricing_service.py:54` | **完全相同**（`has_tenant_column` → `(', tenant_id', [current_tenant_id()])`，2 元组） | 合并为 `tenant_insert_parts` |
| `insert_parts` ×1 | `permission_service.py:38` | 形状不同：返回 **3 元组** `(', tenant_id', ', ?', [tid])`（列 + 占位 + 值） | 拆为 `tenant_insert_parts` + `tenant_values_parts` 组合，行为不变 |
| 守卫+执行 ×2 | `workflow_engine.py:59,72`（core） | `_tenant_scoped_columns` / `_tenant_scoped_values` 带 `try/except` 吞错（探针失败保持原列集） | **本批不改**：该文件当前被并行会话占用（见 §8-B0 记录），改调原语会与其未提交改动混合；登记 B5 之后单独批次 |

### 3.2 B1 租户原语（L0）

```python
def tenant_exists(data_source, table, *, row_id, id_column='id', tenant_id=None) -> bool
def tenant_insert_parts(data_source, table, *, tenant_id=None) -> tuple[str, list]  # (列片段, 参数)
def tenant_values_parts(data_source, table, *, tenant_id=None) -> tuple[str, list]  # VALUES 占位符片段
```

- 复用 `has_tenant_column` 探针 + `tenant_condition`，**不新增缓存**（沿用 `has_tenant_column` 的 per-ds 缓存）。
- `tenant_insert_parts` 三副本逐字相同才合并；若 `permission_service` 版本带 `created_at` 之类差异 → 保留差异并只合并租户列部分。
- 出口：5 处私有副本删除，`tenant_scope_copy` 闸门（P6-B1 已有）**仍为 0**；core 侧 `workflow_engine._tenant_scoped_columns/_values` 改调原语。

### 3.3 B2 租户判定单口径

- `apply_tenant_scope` 的 fail-open 分支（`table not in TENANT_SCOPED_TABLES → return sql`）改为 `is_tenant_scoped(table)` + `has_tenant_column` 双判据：
  - `is_tenant_scoped=False` → 原样返回（平台/共享表，语义不变）
  - `is_tenant_scoped=True` 但表上无 `tenant_id` → **原样返回**（保持现行为，255 视图/历史表依赖此行为）→ 因此「判据统一」只影响**生成器漂移**场景：旧分支会把已声明 `tenancy:` 但未进 `TENANT_SCOPED_TABLES` 的表当共享表放行，新分支会要求 `has_tenant_column` 后再决定。
- 新增闸门 `tenant_scope_dual`（ERROR）：要求 `apply_tenant_scope` 的判定源与 `is_tenant_scoped` 一致（AST 检查：`tenant_sql_guard` 内不得再出现 `not in TENANT_SCOPED_TABLES` 的 fail-open 分支）。
- 出口：`tools/gen_tenant_tables.py --check --tracked-only` 通过；226 处调用点定向测试全绿。

### 3.4 B3 读行器收敛

- 新增 `meta/core/line_reader.py`：
  ```python
  def load_lines(data_source, object_type, parent_id, *, columns=None, parent_field=None,
                 status_field=None, status_values=None, order_by=None, tenant_id=None) -> list
  ```
  列集合只接受**声明列**（`document.line_parent_field` / 字段 `db_column`），不接字面量 SQL。
- 仅合并 §3.1 的「同构」簇；「近同构」逐步参数化但**每簇单独提交**。
- 出口：至少 2 簇合并（sales / purchase 各 1），`service/sales` + `service/purchase` + `service/transfer` 定向测试全绿；异构簇数写入 allowlist（只减不增）。

### 3.5 B4 `table_name` 单参 + fail-fast

- 签名：`table_name(entity, fallback=None)`；`fallback` 为 `None` 且 `get_table_name` 返回 `None` → 抛 `MetadataError`（含 entity 名）。
- 分批（按「entity 能否静态解析」三类，逐批提交）：
  1. **可解析**（entity 在 registry 且声明 `table_name`）：删 fallback 字面量，改单参。
  2. **动态 entity**（`table` 由变量传入，如报表/导出）：保留双参，登记 allowlist。
  3. **非 BO 片段**（`_standard_actions` 等 15 个未声明表名的片段）：保留双参，登记 allowlist。
- 闸门 `table_name_fallback` 升级：**声明存在 + 传了字面量 fallback = ERROR**（当前 WARN 只报「不一致」）。
- 出口：270 处里可解析批全删；闸门 `table_name_fallback` = 0 ERROR；`meta/tests/architecture/` 全绿。

### 3.6 B5 闸门扩面 + 解析链收口

- `collect_error_codes`：扫描根从 `meta/services` 扩到 `meta/services` + `meta/api` + `meta/core`（排除 `tests`），先跑存量入基线（预计非 0），再「只减不增」。
- `audit_derived_fields` 4 层链：删硬编码 alias（`role → roles` 已退役表），改为 `materialization_registry → MetadataResolver → fail`；朴素复数兜底删除。
- 出口：`platform_check --all` 错误码项基线登记后 = 0 新增；`audit_derived_fields` 定向测试全绿。

## 4. 风险与回退

| 风险 | 触发条件 | 回退/缓解 |
|---|---|---|
| R1 B4 误删真在用 fallback | 某 entity 只在运行时注册（插件/动态 BO） | 命中 `MetadataError` 即暴露；每批只删一个域并跑该域定向测试；保留 allowlist 逃生口 |
| R2 B2 判据统一改变跨租户可见性 | `SCHEMA_TENANT_TABLES` 与 `TENANT_SCOPED_TABLES` 漂移 | 先跑 `gen_tenant_tables.py --check`；`has_tenant_column` 双判据保证「无列即不筛」；基线法（回退自有文件）取证 |
| R3 B3 合并引入列缺失 | 簇内列集合「看似相同」实则有 `_extra` | 矩阵三键逐字比对；每簇单独提交 + 该域全量测试 |
| R4 B1 `insert_parts` 三副本有隐藏差异 | 某副本带 `created_by` | 先做逐字 diff；有差异则只合并租户列部分 |
| R5 在途域冲突 | `fulfillment_*` / `work_order_*` 同时在改 | 字面排除；`git status` 逐文件核对 pathspec |

## 5. 验收

1. 静态闸门：`python -m meta.tools.platform_check --all`（含新增 `tenant_scope_dual`）无新增 ERROR；`table_name_fallback` = 0。
2. 生成器：`python tools/gen_tenant_tables.py --check --tracked-only` 通过。
3. 元模型 lint：`python meta\tools\lint_metamodel.py --all` 无新增（既有 `[numbering] freight_order` 他人项除外）。
4. 定向测试（`test.py --file`）：`service/purchase`、`service/sales`、`service/transfer`、`service/inventory`、`service/tenant`、`architecture/`。
5. 基线法：任何「改动后新增失败」必须用 `git diff --output` → `git checkout --`（仅自有文件）→ 跑同目录 → `git apply` 还原取证，禁用 `git stash`。
6. 每批独立提交：`git commit -- <自有 paths> [spec/INDEX]`。

## 6. 开放问题（需批准时确认）

| # | 问题 | 默认建议 |
|---|---|---|
| Q1 | B3 是否允许新增 `core/line_reader.py`（P6 曾判「B5 默认不做」） | 允许，但只合并同构簇；不做全量迁移 |
| Q2 | B4 是否接受「270 处大批量机械改动」 | 接受，但按域分批（sales → purchase → inventory → 其余），每批可独立回滚 |
| Q3 | B2 是否维持「无 `tenant_id` 列即不筛」 | 维持（视图/历史表依赖）；只改判定源，不改兜底 |
| Q4 | B5 错误码扩面后存量非 0 是否入基线 | 入基线（只减不增），不要求一次清零 |

## 7. 后续候选（P8）

1. `inline_time` 扩判据（252 处 / 100 文件，需先定「业务日 vs 系统时」口径）。
2. 单号统一走 `NumberSequenceEngine`（产品确认格式契约）。
3. 状态机 YAML 驱动（`document_status` 补 `is_terminal / assert_transition`）。
4. `org_function` 建 BO 声明 + `function_type.enum_values`（P5 §8 第 5 项）。
5. `TenantScopedQuery`（守卫 + 执行合一，7 站点）。
6. 金额 `snapshot_fields` 读声明（先补齐 7 → 39 单据）。
7. `audit_derived_fields` 之外的「朴素复数表名」兜底清理（P6 §10.1 F8 残留）。

## 8. 实施记录

### 8.1 B0（2026-12-12，只读）

- 读行器矩阵 72 行回填 §3.1.1；租户副本逐字对照回填 §3.1.2。
- 与计划的两处偏差：① sales / purchase **没有**可合并的同构簇（全部落在 D/C/F 簇），实际同构簇在 consignment / engineering_change / grir 三域；② `workflow_engine` 的 `_tenant_scoped_columns/_values` 本批不迁移（该文件被并行会话的未提交改动占用，改调原语会与其改动混在同一 pathspec 里）。
- 并行状态：`git status` 显示 26 个在途域 / 他人文件（`fulfillment_*`、`work_order_*`、`task_*`、`meta/schemas/*`、`tests/performance/baselines/*` 等），本批一律不触碰；B0 未改任何代码。

### 8.2 B1（租户原语，L0）

- 新增 `meta/core/tenant_sql_guard.py` 三个纯函数：`tenant_exists` / `tenant_insert_parts` / `tenant_values_parts`（复用 `tenant_condition` 与 `has_tenant_column` 的 per-ds 缓存，不新增缓存、不执行 SQL、不看 `TENANT_ENFORCE_ENABLED`，与写路径「只写不筛」语义一致）。
- 迁移 5 处私有副本，全部删除：
  - `assignment_permission_grant_service._tenant_scoped_exists`（1 调用点）
  - `security_member_exception_service._tenant_scoped_exists`（2 调用点）
  - `allocation_service._tenant_scoped_insert_parts`（1 调用点，`allocation_results`）
  - `pricing_service._tenant_scoped_insert_parts`（2 调用点，`calc_results` / `calc_details`）
  - `permission_service._tenant_scoped_insert_parts`（1 调用点，3 元组拆为「列 + 占位」两原语组合，`tid` 只解析一次，取值语义不变）
- 未迁移：`workflow_engine._tenant_scoped_columns/_values`（原因见 §8.1 偏差②），计入 B4/B5 之后的独立批次。
- 验证：
  - `python -m meta.tools.platform_check --tenant-scope-copy --table-name-copy --table-name-fallback --strict` → 「问题 0（ERROR 0）」
  - 定向测试：`assignment` / `security` / `allocation`×3 / `pricing` / `permission` 7 文件 **217 passed**
  - `service/platform/test_platform_gates_all.py` + `service/tenant/test_tenant_core_all.py` + `test_tenant_isolation.py` → 174 用例 4 失败，**均与本批无关**：`payroll_period_service` inline_time、`benefit_eligibility_service` decimal_copy、`benefit_rate_service` numeric_guard（三者由并行会话 `0f2fc0de` / `efdc0648` 的 HCM 提交引入）、`tenancy.EXEMPT_TABLES` 多出 `supplier_form_*` 两张 schema 生成表（同批 schema 漂移）。本批 6 个文件均不在失败项文件集内。

### 8.3 B2（租户判定单口径）

- 判定源切换（`meta/core/tenant_sql_guard.py`）：
  - import 由 `TENANT_SCOPED_TABLES` 改为 `is_tenant_scoped`（反向默认：未登记表=参与隔离）。
  - `apply_tenant_scope` 前置守卫：`if not sql or not table or table not in TENANT_SCOPED_TABLES: return sql, params` → `... or not is_tenant_scoped(table): return ...`（去掉「未登记=不筛」fail-open）。
  - `tenant_condition` 守卫同改：`if not table or table not in TENANT_SCOPED_TABLES: return '', []` → `... or not is_tenant_scoped(table): ...`。
  - 两处 docstring 同步改述（判定源指向 `tenancy`）。
- 切换前取证（临时脚本，未入仓）：
  - `apply_tenant_scope` 调用点 **259 处**，其中 257 处显式传 `data_source`，2 处不传；「表名与 YAML 声明漂移的字面量」= **0**，故判定源切换不引入新的跨租户/少筛路径。
  - `TENANT_SCOPED_TABLES ∩ (PLATFORM ∪ EXEMPT ∪ SCHEMA_SHARED) = ∅`；「旧判定 True 但新判定 False」的表 = **0** → 不存在表因切换而丢失过滤。
- 新增闸门 `tenant_scope_dual`（`meta/tools/platform_check.py`）：
  - 注册：`MECHANISMS` / `_STATIC_MECHANISMS` / `collect()` 分发 / `--tenant-scope-dual` / `--strict` help。
  - 常量：`TENANT_DUAL_GUARD_REL`（`core/tenant_sql_guard.py`）、`TENANT_DUAL_FORBIDDEN`（`TENANT_SCOPED_TABLES`）、`TENANT_DUAL_FUNCS`（`apply_tenant_scope` / `tenant_condition`）、`TENANT_DUAL_REQUIRED_CALLS`（`is_tenant_scoped`）。
  - 判据：守卫模块内出现 `TENANT_SCOPED_TABLES`（`Name` 或 `Attribute`）即 ERROR；两个守卫函数必须各调用一次 `is_tenant_scoped`，函数缺失也算 ERROR。
- 连带测试改动 1 处：`meta/tests/service/document/test_document_service_all.py::test_external_number_uniqueness_is_tenant_scoped` 删除 `monkeypatch.setattr(guard, 'TENANT_SCOPED_TABLES', ...)`（该符号已不在守卫模块；未登记表 `is_tenant_scoped=True` 默认即参与隔离，断言语义不变）。
- 残留登记（不在本批范围，留独立批次）：`engineering_change_service.py:326`、`data_permission_service.py:56` 仍以 `table in TENANT_SCOPED_TABLES` 直判（用于 INSERT 列 / 谓词拼装）。改判会让「未登记但已有 `tenant_id` 列」的表新增写入列，属行为变化，违反 B2「行为不变」约束；闸门当前只覆盖守卫模块，不覆盖服务层直判。
- 验证：
  - `python -m meta.tools.platform_check --tenant-scope-dual --json` → 0 问题。
  - 负向探针：把守卫副本的 `is_tenant_scoped(table)` 改回 `table in TENANT_SCOPED_TABLES` → 4 条命中（2 处常量引用 + 2 个函数），闸门可捕获回潮。
  - `--tenant-scope-copy --tenant-scope-dual --table-name-copy --table-name-fallback --strict` → 0 问题（ERROR 0）。
  - 全量 `--strict` → 783 问题 / 269 ERROR，机制分布 `table_const` / `raw_sql` / `taxonomy` / `actions` / `errors` / `raw_write` / `numeric_guard` / `transitions` / `inline_time` / `decimal_copy`；**本批 2 个改动文件 0 命中**（ERROR 全部落在在途域他人文件与基线漂移）。
  - 定向 5 文件：**239 用例 P=230 / F=5 / E=0 / S=4**，5 条失败全部外部归因 —— 前 4 条同 §8.2（HCM 在途提交 + `supplier_form_*` schema 漂移），第 5 条 `test_engine_uses_derived_policy_when_no_matrix`（单跑亦失败）依赖 `document_profile_service.get_profile` → `meta/core/app_builder.py` 正被并行会话改动（未提交），与本批 3 个改动文件无依赖关系；待其收尾后复跑。

### 8.4 B3（读行器收敛）

- 新增 `meta/core/line_reader.py`，实际签名（较 §3.4 设计收敛）：
  ```python
  def load_lines(data_source, header_object_id, parent_id, *, columns='*',
                 order_by=None, parent_field=None, tenant_id=None) -> list
  ```
  内部委托 `LineItems.load`：表名 / 父键 / 序号列 / 租户谓词全部来自 BO 声明与 `MetaRepository`，本模块不拼 SQL。
- 已合并 **2 簇 / 6 处**（SQL 逐字不变）：
  - **A 簇 5 处**（`SELECT * … WHERE <parent> = ? ORDER BY line_no`）：
    `consignment_consumption_service._load_lines`、`consignment_settlement_service._load_lines`、
    `customer_consignment_service._load_lines`、`engineering_change_service._load_lines`、
    `grir_accrual_service._load_lines` → 各改为一调 `load_lines(..., order_by='line_no')`。
  - **B 簇 1 处**（`ORDER BY line_no, id`，恰为 `LineItems` 缺省排序）：
    `vendor_invoice_match/base.py:_load_lines` → `load_lines(self.ds, 'vendor_invoice', _int(invoice_id))`；
    保留原 `try/except → []` 的容错语义（异常时不抛给调用方）。
- `READER_DIVERGENCE_ALLOWLIST`（登记不合并项与理由）：
  - `wave_allocation_service.py:474`（`wave_line`）、`delivery_discrepancy_confirm.py:60`（`delivery_line`）：
    表头 YAML 未声明 `document:`（`wave.yaml` / `delivery.yaml` 均无 `line_object`），`LineItems` 构造即抛
    `LINE_OBJECT_UNDECLARED`；补声明属元数据改动（会改变派生能力），不在 B3「行为不变」范围 →
    留待「声明覆盖率」批次，届时直接改调 `load_lines` 并删本条。
  - C 簇 8 处（列集不同 / 联查 / 别名，含 `delivery_action_service` 无序、`fulfillment_orchestration_service` 联查别名）、
    E 簇 35 处（单行读取，列集各异）、F 簇 7 处（联查 / 派生列）：保留。
  - D 簇 14 处（已直接使用 `LineItems`）：已是收敛形态。
- 偏差记录：§3.4 设计的 `status_field` / `status_values` 参数未落地（本次 6 处站点均无状态过滤，不预留无调用方参数）；首个需要状态过滤的 B/C 簇站点迁移时再加。
- 残留：`grir_accrual_service.LINE_TABLE` 因 `_load_lines` 收敛后已无引用，随 B4 的 fallback 清理一并删除，避免二次改动。
- 验证：定向 10 文件 **155 用例全绿**（consignment 4 + customer_consignment 4 + grir 1 + engineering_change 1）；
  发票匹配 / 波次 / 发货差异 6 文件 **118 用例全绿**。合计 **273 用例 P=273 / F=0**。

### 8.5 B4（table_name 单参 + fail-fast）

- `MetadataResolver.table_name` 实际签名：
  ```python
  class MetadataError(Exception):  # 新增于 metadata_resolver.py，仅带消息，不占用错误码
      ...

  @classmethod
  def table_name(cls, entity_name: str, fallback: Optional[str] = None) -> str:
      resolved = cls.get_table_name(entity_name)
      if resolved:
          return resolved
      if fallback:
          return fallback
      raise MetadataError(...)
  ```
- 调用面取证（AST 全量 `meta/**.py`，先 `register_from_directory(get_yaml_schema_dir())` 再取声明）：
  合计 **262 处**，其中 `fallback_literal` 250 / `entity_dynamic` 11 / `fallback_dynamic` 1；
  **冗余（字面量 == 声明值）247 处 / 53 文件**。
- 实际删除 **108 处 / 16 文件**（均为函数/方法内，运行期求值）：
  `batch_selection_policy_service`、`batch_trace_service`、`document_extraction/draft_service`、
  `handling_unit_service`、`hu_event_service`、`internal_iso_guard_interceptor`、
  `internal_iso_pairing_service`、`project_task_guard`、`purchase_order_guard_service`、
  `receipt/common`、`requisition_po_conversion`、`serial_number_service`、`shipment_service`、
  `transfer_order_guard_service`、`vendor_invoice_match/helpers`、`vendor_payment_term_service`。
  改写方式：AST 取 `args[0].end → args[1].end` 的字符区间直接删除，SQL / 数值 / 文案逐字不变。
- 偏差记录（相对 §3.5 的「可解析批全删」）：**模块级 / 类体常量 138 处保留双参**
  （37 文件登记 `TABLE_NAME_FALLBACK_MODULE_ALLOWLIST`）。理由：实测 `import meta.server`
  结束后 `registry._objects` 仍为 0（YAML 注册发生在 `create_app` 期），模块级常量在导入期求值，
  删掉兜底会把「启动期缓存」变成导入即 `MetadataError`，服务无法启动。该 138 处属导入期只读缓存，
  不构成运行期第二真源；函数内站点已全部单参。
- 保留的非冗余 3 处：`receipt/common.py:63` 的 `org_function -> org_functions`（非 BO 片段，
  登记 `TABLE_NAME_FALLBACK_ALLOWLIST`）、`meta/tests/core/test_core_utilities.py` 内 2 处
  fallback 行为断言（测试目录不在闸门扫描面）。
- 死常量清理：删除 `grir_accrual_service.LINE_TABLE`（B3 `_load_lines` 收敛后无引用，
  不在 `platform_baseline.json` 内，无需基线变更）。
- 闸门 `table_name_fallback` 升级为 **ERROR**：
  - 声明存在 + 字面量 ≠ 声明 → ERROR（漂移，与层级无关）；
  - 声明存在 + 字面量 == 声明 + 函数内 → ERROR（纯冗余副本，改单参）；
  - 声明存在 + 字面量 == 声明 + 模块级/类体 → 按文件登记，未登记 = WARN；
  - 未声明（非 BO 片段）→ 登记 allowlist，未登记 = WARN。
  - 同时修复闸门自身的**静默失效**：此前未加载 YAML，`get_table_name` 恒为 `None` → 全部站点
    被跳过（长期 0 命中）；现在闸门先 `register_from_directory` 再扫，声明源与运行期一致。
- 验证：
  - `--table-name-fallback` → 0 问题（ERROR 0 / WARN 0）。
  - 负向探针（临时模块，验证后已删除）：1 处模块级冗余（WARN）+ 1 处函数内冗余（ERROR）
    + 2 处字面量漂移（ERROR），exit 1 —— 闸门可捕获回潮。
  - `table_name` 行为探针 4 条：声明单参 / 声明双参 / 未声明双参 / 未声明单参（`MetadataError`）全过。
  - 定向 25 文件：**598 用例 P=593 / F=3 / S=1**，3 条失败全部外部归因：
    ① `test_mrsl_warn_keeps_near_expiry_and_enqueues` —— 并行提交 `a1ce8fee`（裸写改 `ds.insert`）
    后测试替身 `MemDS` 无 `insert`（`Failed to write audit log: 'MemDS' object has no attribute 'insert'`）；
    ② `test_a6_purchase_ownership_is_carried_by_demand_allocation` —— `no such column: net_amount`（schema 漂移）；
    ③ `test_create_hook_fills_supplier_default_only_when_blank` —— 分层重构后 `_apply_create_defaults`
    的实际实现位于 `meta/api/bo/common.py`，测试仍 patch `bo_api._get_data_source`，补丁不生效；
    探针证明解析链本身正常（`resolve_vendor_payment_term` 返回 `payment_term_id`，`_account_table()`
    返回 `vendor_accounts`），与本批删除的无参兜底无关。
  - 架构测试 14 文件：**71 用例 P=65 / F=6 / S=1**，6 条失败全在在途域或 HEAD 既有：
    `piece_rate_service`（裸建 task / 裸写 status）、`attendance_shift_swap_service`、
    `fulfillment_orchestration_service`、`pii_backfill_service`、`pii_export_service`、
    `automation_task_service`+`equipment_downtime_service`（number_sequences 直连）、
    `shipment_service` 裸写 status 计数 12 > 豁免 10 —— 已用探针核对 **HEAD 版本同为 12**，
    属「存量豁免未随提交更新」，非本批引入。
  - 全量 `--strict` → 788 问题 / 274 ERROR（较 B3 收尾 783/269 多 5 条 ERROR）。本批 19 个改动文件
    逐条核对：`[table_name_fallback]` 命中 0；`shipment_service.FULFILLMENT_LINK_TABLE` 的
    `table_const` ERROR 在 HEAD 已存在同名常量（本批未触碰该常量）；其余增量落在并行会话
    在途文件与 schema 漂移。

### 8.6 B5（闸门扩面 + 解析链收口）

- **错误码闸门扩面**：`collect_error_codes` 扫描根由 `meta/services` 改为
  `ERROR_CODE_DIRS = ('services', 'api', 'core')`（相对 `meta/`）。
  - 取证：扩面后新增未登记错误码 **152 个**（services/api/core 三目录合计），
    其中含在途域错误码（`ATTENDANCE_*` / `ABSENCE_*` / `LABOR_TYPE_INVALID`）、
    非 HTTP 码（`startup_*` 启动自检、`E001/E010/E030` DB 管理台）与成功信封 `OK`。
    这些码登记 `KNOWN_HTTP_STATUS` 会改动响应状态码（现回落 500），违反「数值 / 文案逐位不变」，
    故按 Q4「存量入基线、只减不增」统一走基线。
  - 基线：只向 `meta/config/platform_baseline.json` **追加** 152 条
    `errors|<platform>|<code>` 键（521 → 673 条，diff 仅 +152 行，无删除 / 改写既有条目）。
  - 空串过滤：`error_mapping.missing_codes` 跳过空串（`code=""` 是 DTO 占位 / 成功信封），
    避免把 `errors|<platform>|` 空键写进基线。
  - 验证：`--errors` → 152 问题 / **ERROR 0**（全部降级为「存量，基线豁免」WARN）。
    扩面前 services 域已有 10 条未登记码而 `errors|` 基线条目为 0，即该闸门此前实为红的。
- **解析链收口**：`audit_derived_fields._object_type_to_table_name` 的 4 层链
  （`materialization_registry` → 硬编码字典 → `MetadataResolver` → 朴素复数 `object_type + 's'`）
  收敛为 `materialization_registry → MetadataResolver → _OBJECT_TYPE_ALIASES → MetadataError`。
  - 删除硬编码项：`role`（`materialization_registry` 已覆盖 `role → roles`，探针确认）、
    `enum_type` / `enum_value` / `user`（YAML 已声明）、`**get_table_map()`
    （6 个层级表全部由 YAML `table_name` 覆盖，探针确认无缺口）。
  - 保留 1 项非 BO 片段：`user_group → orgs`（v072 已更名为 `org`，但审计装饰器仍在写
    `user_group`，YAML 无同名 BO，`MetadataResolver` 无法解析）。
  - 删除朴素复数兜底：477 个已注册 BO 中仅 2 个未声明表名
    （`hierarchies` / `dimension_object_mapping`，均 `persistent: false` 无物理表；
    后者已由 `materialization_registry` 覆盖），此前会拼出 `hierarchiess` 这类错误表名后查空表。
  - 行为探针：`enum_type` / `enum_value` / `user` / `org` / `role` / `user_group` /
    `service_module` 全部解析成功；`greeting` / `hierarchies` 抛 `MetadataError`。
- 测试：
  - `test_platform_gates_all.py` 两条 `table_name_fallback` 断言仍停在 B4 之前的级别
    （漂移 = WARN、函数内匹配 = 静默），B4 升级后已红；本批按 B4 语义改写为 3 条：
    漂移 ERROR / 函数内冗余 ERROR / 模块级常量登记后静默 —— **补齐 B4 遗漏的断言更新**。
  - `test_audit_platform_routing.py`：`greeting` 是测试替身对象类型（未建模 BO），
    为让用例继续只验证读路径路由，在 fixture 内钉住 `_object_type_to_table_name`；
    另新增 1 条 fail-fast 用例（未知 object_type 抛 `MetadataError`）。
  - 定向 5 文件：**126 用例 P=123 / F=3 / S=0**，3 条失败全为外部在途域
    （`payroll_period_service` 内联时间、`benefit_eligibility_service` / `benefit_rate_service`
    的 decimal / 数值解析副本），相关文件均由并行会话提交（HEAD 已存在），与本批改动无关。
- 全量 `--strict` → 930 问题 / 264 ERROR（问题数上升来自并行会话在途文件；
  ERROR 较 B4 收尾 274 降 10）。本批机制自检：`[errors]` ERROR 0、`[table_name_fallback]` 0。