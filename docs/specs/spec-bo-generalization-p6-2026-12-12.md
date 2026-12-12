# Spec：领域层通用化 P6 —— 表名/租户谓词收口 + 错误类归家 + 金额回写下沉 + 序号收敛

> 日期：2026-12-12｜前序：`spec-bo-generalization-p5-2026-12-12.md`（组织职能下沉 + 数值解析收尾）
> 状态：待批准（T0 已实测，见 §1；执行前不改行为）

## 0. 实现契约摘要（执行期只读本节）

| 批次 | 做什么 | 新增/改动 API | 出口条件 |
|---|---|---|---|
| **B0** | 4 个静态闸门（只读盘点，不迁代码；第 4 个只报警不阻断） | `platform_check` 新增 `table_name_copy` / `tenant_scope_copy` / `error_import` / `table_name_fallback` | 三 ERROR 闸门存量入基线，`table_name_fallback` 命中项逐条判定，`--all` 无新增 ERROR |
| **B1** | 17 处私有表名副本（13 `_table_name` + 4 `_table`）→ `MetadataResolver.table_name`；6 处「只包装守卫」的 `_tenant_scope*` → `apply_tenant_scope` / `tenant_condition` / `append_tenant_condition` 直调 | 新增 1 个 L0 原语 `append_tenant_condition`（仅把已存在的 4 行拼接逻辑下沉，见 §11.2）；其余复用既有 | 17/6 归零，闸门 allowlist 清空 |
| **B2** | `InventoryError` 生产代码 18 文件 / 20 条 import + `AssetLifecycleError` / `RevisionError` 各 2 条改从 `meta.core` 导入；P5 遗留 6 条 `numeric_guard` allowlist 的错误类**信封化** | 错误类支持 `code` / `details` 关键字（文案不变） | allowlist 6 条降到 ≤2，`error_import` allowlist 清空 |
| **B3** | 金额回写骨架下沉 `core/amount_writer.py`，采购/报价/供应商发票不再继承**销售**服务类 | `AmountWriter`（钩子驱动，零 SQL 依赖） | 3 个外域子类改继承 `core.amount_writer`；golden 用例逐位不变 |
| **B4** | 10 处行序号 helper 收敛为 `core/line_sequence.next_line_no`，**列名/父字段从 `document.line_sequence_field` / `line_parent_field` 声明读取**（24 个 schema 已声明） | 新函数 1 个（`object_type` + `parent_id`；仅 step/zero_pad 走可选声明） | 先出 10 行对照表（步长/返回/过滤），再迁移 |
| **B5** | 72 处自拼 `_load_order/_load_line/_load_header` | —— | **默认不做**，登记 P7（需先出 SQL 差异矩阵） |

硬约束（全批次）：数值 / 文案 / 规则码 / 错误码**逐位不变**；不碰在途域（`attendance_*` / `absence_*` / `payroll_*` / `piece_rate*` / `freight_order*` / `work_order*` / `fulfillment_*` / `purchase_order_fulfillment_service.py`）；测试唯一入口 `python d:\filework\test.py --file|--single`；每批 `git commit -- <paths>`。

## 1. 背景与问题（T0 实测事实）

P5 之后，领域层的「通用化缺口」不再是数值解析，而是**同一段骨架在 N 个服务里各写一份**。四类主干：

### B-1 表名解析私有副本 13 处（`MetadataResolver.table_name(entity, fallback)` 已是逐字等价实现）

| 文件:行 | 文件:行 |
|---|---|
| [handling_unit_service.py:87](file:///d:/filework/excel-to-diagram/meta/services/handling_unit_service.py#L87) | [purchase_order_guard_service.py:34](file:///d:/filework/excel-to-diagram/meta/services/purchase_order_guard_service.py#L34) |
| [hu_event_service.py:30](file:///d:/filework/excel-to-diagram/meta/services/hu_event_service.py#L30) | [receipt/common.py:17](file:///d:/filework/excel-to-diagram/meta/services/receipt/common.py#L17) |
| [internal_iso_pairing_service.py:51](file:///d:/filework/excel-to-diagram/meta/services/internal_iso_pairing_service.py#L51) | [requisition_po_conversion.py:28](file:///d:/filework/excel-to-diagram/meta/services/requisition_po_conversion.py#L28) |
| [project_task_guard.py:41](file:///d:/filework/excel-to-diagram/meta/services/project_task_guard.py#L41) | [serial_number_service.py:40](file:///d:/filework/excel-to-diagram/meta/services/serial_number_service.py#L40) |
| [purchase_order_fulfillment_service.py:50](file:///d:/filework/excel-to-diagram/meta/services/purchase_order_fulfillment_service.py#L50) ⚠️在途 | [shipment_service.py:51](file:///d:/filework/excel-to-diagram/meta/services/shipment_service.py#L51) |
| [transfer_order_guard_service.py:50](file:///d:/filework/excel-to-diagram/meta/services/transfer_order_guard_service.py#L50) | [vendor_payment_term_service.py:24](file:///d:/filework/excel-to-diagram/meta/services/vendor_payment_term_service.py#L24) |
| [vendor_invoice_match/helpers.py:90](file:///d:/filework/excel-to-diagram/meta/services/vendor_invoice_match/helpers.py#L90) | —— |

真源：[metadata_resolver.py:243-246](file:///d:/filework/excel-to-diagram/meta/core/metadata_resolver.py#L243)。`MetadataResolver.table_name(` 全树已被调用 153 处，说明「下沉入口」早已存在，13 处属**漏网副本**而非能力缺失。

### B-2 租户谓词私有副本 9 处

| 站点 | 形态 | 现实现 |
|---|---|---|
| [data_permission_service.py:51](file:///d:/filework/excel-to-diagram/meta/services/data_permission_service.py#L51) | `_tenant_scope(table, sql, params)` | 包 `apply_tenant_scope` |
| [engineering_change_service.py:313](file:///d:/filework/excel-to-diagram/meta/services/engineering_change_service.py#L313) | `_tenant_scope(...)` | 包 `apply_tenant_scope` |
| [org_service.py:66](file:///d:/filework/excel-to-diagram/meta/services/org_service.py#L66) | `_tenant_scope(table, prefix)` | 包 `tenant_condition` |
| [purchase_order_guard_service.py:96](file:///d:/filework/excel-to-diagram/meta/services/purchase_order_guard_service.py#L96) | `_tenant_scope(...)` | 包 `apply_tenant_scope` |
| [purchase_order_guard_service.py:1027](file:///d:/filework/excel-to-diagram/meta/services/purchase_order_guard_service.py#L1027) | **同文件第二份** | 包 `apply_tenant_scope` |
| [sales_order_guard_service.py:379](file:///d:/filework/excel-to-diagram/meta/services/sales_order_guard_service.py#L379) | `_tenant_scope(...)` | 包 `apply_tenant_scope` |
| [assignment_permission_grant_service.py:214](file:///d:/filework/excel-to-diagram/meta/services/assignment_permission_grant_service.py#L214) | `_tenant_scoped_exists` | 自拼 WHERE |
| [permission_service.py:38](file:///d:/filework/excel-to-diagram/meta/services/permission_service.py#L38) | `_tenant_scoped_insert_parts` | 自拼 INSERT 列 |
| [security_member_exception_service.py:176](file:///d:/filework/excel-to-diagram/meta/services/security_member_exception_service.py#L176) | `_tenant_scoped_exists` | 自拼 WHERE |

真源：[tenant_sql_guard.apply_tenant_scope:113](file:///d:/filework/excel-to-diagram/meta/core/tenant_sql_guard.py#L113)（228 处已用）、`tenant_condition`（支持 `column_prefix`）。前 6 处是 1 行转发（**直接调用即可，不需要在 `ServiceGuard` 上新增原语**）；后 3 处是「把租户列拼进 WHERE / INSERT 列」的变体，需逐点核对语义后再接 `tenant_condition`。

### B-3 金额回写骨架被 3 个外域继承（跨域继承销售服务）

[SalesOrderAmountService:144](file:///d:/filework/excel-to-diagram/meta/services/sales_order_amount_service.py#L144)（418 行）提供 `recompute_line / preview_line / preview_line_values / recompute_order / preview_order` 五个通用流程 + 9 个钩子（`_load_line / _load_order / _sum_lines / _currency_decimals / _document_category / _lookup_rate_percent / _lookup_tax_rounding / _write_line / _write_order`）。三类外域**全部重写了 9 个钩子**（即流程复用、SQL 各自一份）：

- [purchase_order_guard_service.py:93 `_PurchaseOrderAmountService`](file:///d:/filework/excel-to-diagram/meta/services/purchase_order_guard_service.py#L93)（采购域继承销售类）
- [sales_quotation_amount_service.py:22 `SalesQuotationAmountService`](file:///d:/filework/excel-to-diagram/meta/services/sales_quotation_amount_service.py#L22)
- [vendor_invoice_amount_service.py:56 `VendorInvoiceAmountService`](file:///d:/filework/excel-to-diagram/meta/services/vendor_invoice_amount_service.py#L56)（供应商发票域）

事实校核：`SalesOrderAmountError(ValueError)`（[L50](file:///d:/filework/excel-to-diagram/meta/services/sales_order_amount_service.py#L50)）**无 `code`/`details`**，全文件仅 1 处 raise（L205）；模块级 helper `_dec/_round/_round_tax/_as_float/_truthy`（L59-88）中 `_as_float` 被采购域直接 import。生产代码 import 该模块的共 **13 个文件**：采购 3（po_guard / po_guard_interceptor / purchase_contract_guard）、发票 2（vendor_invoice_amount_service / vendor_invoice_match.helpers）、报价 2（quotation_amount_service / quotation_guard_interceptor）、销售 6（return_actions / pricing / header_discount / guard_interceptor / expand / sales_contract_guard）。

### B-4 行序号 helper 分散（`_next_*` 定义 30 个，`NumberSequenceEngine` 仅 22 处接入）

11 处「行号/序号」helper（排除在途域后 **10** 处，返回类型已实测）：

| 站点 | SQL 目标 | 返回 |
|---|---|---|
| [attachment_service.py:185](file:///d:/filework/excel-to-diagram/meta/services/attachment_service.py#L185) `_next_seq(target_type, target_id)` | 附件表 | int |
| [customer_invoice_guard_interceptor.py:370](file:///d:/filework/excel-to-diagram/meta/services/customer_invoice_guard_interceptor.py#L370) `_next_line_no` | 发票行 | int |
| [inventory_adjustment_service.py:796](file:///d:/filework/excel-to-diagram/meta/services/inventory_adjustment_service.py#L796) `_next_line_no` | 调整单行 | int |
| [pickup_service.py:409](file:///d:/filework/excel-to-diagram/meta/services/pickup_service.py#L409) `_next_seq` | 提货行 | int |
| [rebate_contract_service.py:480](file:///d:/filework/excel-to-diagram/meta/services/rebate_contract_service.py#L480) `_next_seq(table, contract_id)` | 返利协议行 | int |
| [sales_order_expand_service.py:436](file:///d:/filework/excel-to-diagram/meta/services/sales_order_expand_service.py#L436) `_next_line_no` | 销售订单行 | int |
| [subcontract_service.py:1050](file:///d:/filework/excel-to-diagram/meta/services/subcontract_service.py#L1050) `_next_line_no` | 委外行 | **零填充 str** |
| [transfer_order_guard_service.py:734](file:///d:/filework/excel-to-diagram/meta/services/transfer_order_guard_service.py#L734) `_next_line_no` | 调拨行 | int |
| [variant_item_materialize_service.py:257](file:///d:/filework/excel-to-diagram/meta/services/variant_item_materialize_service.py#L257) `_next_sequence` | 变体行 | int |
| [vendor_invoice_guard_interceptor.py:303](file:///d:/filework/excel-to-diagram/meta/services/vendor_invoice_guard_interceptor.py#L303) `_next_line_no` | 发票行 | int |

排除：[fulfillment_order_line_service.py:600](file:///d:/filework/excel-to-diagram/meta/services/fulfillment_order_line_service.py#L600)（在途域）。

真源：[number_sequence_engine.py](file:///d:/filework/excel-to-diagram/meta/core/number_sequence_engine.py) 的 `allocate(config, date_values=...)`。**未知项**：10 处的步长（10 vs 1）、初值、过滤条件（是否 `status <> 'cancelled'`）尚未逐点实测 —— 这是 B4 的第一个交付物（对照表），**未填表不许迁移**。

### B-5 其他计量（作为「不做」的依据）

- `_load_order` 29 处 / `_load_line` 33 处 / `_load_header` 10 处 = 72 处自拼读行 SQL，但列集合差异大（见下）。
- `def _now` 25 处 + `datetime.now(` 169 处（`inline_time` 存量已入基线）。
- 自定义状态 helper 仅 3 处（状态机已声明化，**无需再动**）。
- P5 遗留 6 条 `numeric_guard` allowlist 的共同根因是**错误类不接收信封关键字**（`code`/`details`）。

## 2. 范围与非目标

### 在范围内

- B0 三个静态闸门 + 基线登记。
- B1 表名 17 处、租户谓词 6 处的**纯替换**。
- B2 `InventoryError` 导入路径归 L0；6 个错误类信封化（`CurrencyRateMissing` / `_QuantityLimitDeclaredError` / `PackageError` / `QualityError` / `ItemStructureConfigError` / `SalesConfigGuardError`）。
- B3 `core/amount_writer.AmountWriter` + 3 个外域子类改继承 + `SalesOrderAmountError` 迁 `core/amount_errors.py`（service 侧 re-export）。
- B4 行序号 10 处收敛（先对照表）。

### 非目标（明确不做）

1. **不合并 72 处读行器**（B5 → P7）：列集合、`status` 过滤、`invoice_id AS order_id` 别名差异必须逐点比对，收益低于风险。
2. **不统一单号（`_next_*` 的 12 处单据号）**：格式含前缀/周期/流水位数，属业务口径，需产品确认；B4 只做「行号」。
3. **不新增 `ServiceGuard._scoped / _table` 原语**：9 处租户副本里 6 处是 1 行转发，加 API 只会把副本搬进基类。
4. **不下沉**：状态枚举 / 单据类别、税码规则（税率生效期取数）、分摊基数、容差倍数、各域业务过滤条件、`sourcing_service._org_has_function`（含生效期窗口，P5 已判）、`purchase_order_guard_service` 的 `'purchasing'` 字面量（不在 12 个职能码内）。
5. **不碰 `core` 内既有 1 行包装**（`approval_flow._table_name`、`consistency_guard._resolve_table_name`）：它们已是 `get_table_name(...) or fallback`，闸门只扫 `meta/services`。

## 3. 单一事实源（本 spec 后）

| 能力 | 真源 | 消费方 |
|---|---|---|
| 表名（实体 → 物理表） | YAML `table_name`（462/462 BO 已声明）→ `MetadataResolver.table_name` | 全部 services / api |
| 租户谓词（追加/生成条件） | `tenant_sql_guard.apply_tenant_scope` / `tenant_condition` | 全部 raw SQL |
| 库存域错误类型 | `core/inventory_errors.InventoryError`（L0，已有） | 18 文件 / 20 条 import |
| 金额流程（行/抬头重算与预览） | `core/amount_writer.AmountWriter`（新） | SO / PO / 报价 / 供应商发票 / 销售合同 |
| 金额算术 | `core/amount_kernel.compute_line`（已有） | `compute_line_amounts` 适配层 |
| 金额错误 | `core/amount_errors.SalesOrderAmountError`（新，service re-export 兼容） | 采购/报价/发票拦截器 |
| 行序号 | `core/line_sequence.next_line_no`（新，列名读声明） | 10 处行号 helper |
| 行号字段 / 父字段 | `document.line_sequence_field` / `line_parent_field`（**已存在**，24 个 schema 声明） | `LineItems` / `document_lifecycle` / 新 `line_sequence` |
| 租户域归属 | `meta/schemas/*.yaml` 的 `tenancy:` → `tenant_tables_generated.py`（**已存在**，67 声明 + pre-commit/CI 防漂移） | `apply_tenant_scope` / `is_tenant_scoped` |
| 错误码 → HTTP | `core/error_mapping.KNOWN_HTTP_STATUS`（**已存在**，非 YAML；`errors` 闸门 ERROR 级） | 全部 `code=` 字面量 |
| 单据号 | `NumberSequenceEngine.allocate`（已有，本轮不扩） | 22 处已接入 |

## 4. 设计

### 4.1 B0：四个闸门（先盘点，后迁移）

新增机制（键名沿用 `*_copy` 命名法，与 `decimal_copy` / `value_copy` 一致）：

| 机制 | 判据（§11.1 收紧后为准） | 初始级别 | 收尾级别 |
|---|---|---|---|
| `table_name_copy` | `meta/services/**` 内函数**声明 ≥2 参数**且前两参原样透传，体为 `get_table_name(entity) or fallback` 或 `MetadataResolver.table_name(entity, fallback)` | ERROR + 内联 allowlist 17 条 | ERROR（allowlist 清空） |
| `tenant_scope_copy` | `meta/services/**` 内 `_tenant_scope` / `_tenant_scoped*`，体内**直接**调用 `apply_tenant_scope` / `tenant_condition` 且不含 SQL 执行调用 | ERROR + 内联 allowlist 6 条 | ERROR（allowlist 清空） |
| `error_import` | `from meta.services.<mod> import <Xxx>Error`，且导入方不是该模块，**且该错误类名为 `meta/core` 已定义的类**（L0 已归属） | ERROR + 内联 allowlist 24 条 | ERROR（allowlist 清空） |
| `table_name_fallback` | `MetadataResolver.table_name('<entity>', '<literal>')` 的 fallback 与 YAML 声明不一致（声明存在时） | WARN（不阻断，无 allowlist） | WARN（长期保留，作为「代码里的过期表名」哨兵） |

实现要点：

1. 复用现有 AST 采集器形态（`_collect_*` + `_issue(mechanism, level, bo, item, message, fix_hint)`），**不新增检查框架**。
2. 存量豁免用**内联 allowlist**（`*_ALLOWLIST` frozenset，key = `'<相对路径>:<符号名>'`，行号无关），不用 `platform_baseline.json`：理由见 §11.1「偏离 1」。同文件同名函数（PO guard 两份 `_tenant_scope`）共用一条 key，迁移时按「全部删除」验收。
3. CLI：`--table-name-copy` / `--tenant-scope-copy` / `--error-import` / `--table-name-fallback`，并纳入 `--all`；`--strict` 的 `_STATIC_MECHANISMS` 追加这四项。
4. `--write-baseline` 一次性生成后**人工核对条数**（13 / 9 / 20），条数不符即判采集器有误。
5. 单测（`tmp_path` 造树，不依赖真实仓库）：每机制 2 例（命中 / 不命中）+ 1 例「基线内降 WARN、基线外仍 ERROR」。

### 4.2 B1：零成本接线（17 + 6）

```python
# 17 处（13 个 `_table_name` + 4 个 `_table`）：删除模块级副本，引用点改
from meta.core.metadata_resolver import MetadataResolver
table = MetadataResolver.table_name('handling_unit', 'handling_units')
```

- 先 Grep `_table_name` 的**跨模块引用**（如 `from .common import _table_name`）。规则：同模块内引用 → 改 `MetadataResolver.table_name`；跨模块（mixin 借 `receipt/common._table_name`）→ 在 `receipt/common.py` 保留**一行委托**并标注 `# [P6] 委托 core.metadata_resolver`，其余不变，避免 14 个 mixin 同时改动。
- 6 处租户（闸门判定口径见 §4.1）：删私有方法、调用点改直调。**实测与初稿假设不同（§11.2）**：3 处是 `apply_tenant_scope(sql, params, table, data_source=...)`（data_permission / engineering_change / compliance_record）；`org_service` 1 处是 `tenant_condition(..., column_prefix='m.')`；另 3 处（`po_guard` 2 份 + `sales_order_guard` 1 份）原本是 `tenant_condition` + `' AND '` **末尾追加**，支持 `column_prefix`（join 别名）且**不处理** `ORDER BY / LIMIT` 尾部 —— 换成 `apply_tenant_scope` 会改变插入位置与语义，故把这段 4 行拼接逻辑下沉为 L0 原语 `append_tenant_condition(...)`（逐字保留原语义），6 处私有包装全部删除、80 个调用点改直调。原「后 3 处自拼 WHERE / INSERT 列变体」经 §11.1 判据收紧后不在闸门与 B1 范围，**移 P7**（需先补 `tenant_exists` / `tenant_insert_parts` 原语）。
- 语义保持点：`TENANT_ENFORCE_ENABLED=0` 原样返回、非租户表原样返回、SQL 已含 `tenant_id` 原样返回、谓词插在 `ORDER/GROUP/LIMIT` 之前 —— 全部由真源函数保证，迁移时**不得**在调用点再加判断。
- **但 B1 只解决「副本」，不解决「字面量」**：477 个 schema 里 462 个 BO **全部**声明了 `table_name`（缺失的 15 个都是 `_standard_actions` / `aspects` / `hierarchies` 之类的配置片段，无 BO），而 `MetadataResolver.table_name(entity, fallback)` 全树仍被调用 153 处 —— 即 **153 个 fallback 字面量是声明值的冗余副本**。删掉 13 处私有函数后，这 153 处仍在，属于「搬家成功、事实仍未收口」。
- 因此 B1 追加一个只读闸门 `table_name_fallback`（WARN）：调用点 fallback 与 YAML 声明**不一致**时报警（一致=冗余但不阻断；不一致=代码里藏了过期表名，如 [audit_derived_fields.py:104](file:///d:/filework/excel-to-diagram/meta/core/audit_derived_fields.py#L104) 仍把 `role → roles`（已退役表）留在 fallback 字典里）。真正的单参 `table_name(entity)` 与「声明缺失即 fail-fast」放 P7，需先清掉 153 处冗余。

### 4.3 B2：错误类归家 + 信封化

**B2-1 `InventoryError` 导入路径归 L0（纯机械，零行为变化）**

`core/inventory_errors.py` 已是唯一实现，`inventory_guard_service` 只做 re-export（[L23](file:///d:/filework/excel-to-diagram/meta/services/inventory_guard_service.py#L23)）。生产代码仍从 L4 导入的：**18 个文件 / 20 条 import 语句**（全部在 `meta/services`，`meta/api` 0 处）：

```
consignment_consumption_actions.py:26   consignment_consumption_service.py:30
customer_consignment_service.py:31     demand_trace_service.py:20
inventory_adjustment_service.py:31     inventory_aging_service.py:19
inventory_count_actions.py:22          inventory_count_service.py:43
inventory_issue_service.py:47          inventory_posting_service.py:26
inventory_reservation_service.py:42    stock_segment_service.py:24
subcontract_service.py:40（含 INV_NEGATIVE_STOCK）  wave_allocation_service.py:26
wave_template_service.py:19            receipt/inventory_posting_mixin.py:98（函数内）
shipment_service.py:651、:850（函数内两条）  transfer_order_service.py:537、:615（函数内两条）
```

改法：`from meta.core.inventory_errors import InventoryError`；同行的其他符号（`INV_NEGATIVE_STOCK` 等常量）**留在** `inventory_guard_service`，拆成两条 import。函数内延迟 import（`receipt/…`、`shipment`、`transfer_order`）照改，保持延迟位置不变。测试文件（`meta/tests/**`）**不改**（测试从 L4 导入无越层问题，且改动面大无收益），闸门范围因此只扫 `meta/services`（外加 `meta/api` 以防将来回潮）。

**B2-2 六个错误类信封化（P5 遗留根因）**

目标：`as_decimal_or_raise(value, error_cls=X, message=..., field_name=..., rule=..., code=..., details=...)` 可直接构造，从而删掉 P5 的 6 条 allowlist。

| 错误类 | 现状签名 | 改法 | 约束 |
|---|---|---|---|
| `CurrencyRateMissing(LookupError)`（[core/currency_convert.py](file:///d:/filework/excel-to-diagram/meta/core/currency_convert.py)） | 无 rule/code/details | 增可选关键字 `rule=''`, `code=''`, `details=None` | `LookupError` 继承链不变；`str()` 逐位不变 |
| `_QuantityLimitDeclaredError`（[core/rule_executor.py](file:///d:/filework/excel-to-diagram/meta/core/rule_executor.py)） | 无信封字段 | 同上（私有类，签名可扩） | `is_finite` 判定保留 |
| `PackageError(code, message)`（[assignment_package_service.py](file:///d:/filework/excel-to-diagram/meta/services/assignment_package_service.py)） | code 为**位置参数** | 保留位置参数顺序，追加 `*, rule='', details=None, field_name=''` | 现有 `PackageError('X', 'msg')` 调用点不动 |
| `QualityError(code, message, field)` | 位置参数 | 同上追加关键字 | `places` 舍入逻辑迁移到调用点前，不改错误类 |
| `ItemStructureConfigError(message, code, rule, field_name)` | 缺 `details` | 追加 `details=None` | 参数顺序不变 |
| `SalesConfigGuardError(message, field_name, rule)` | 缺 `code`/`details` | 追加可选 `code=''`, `details=None` | `rule` 缺省值不变 |

完成判据：`platform_check --numeric-guard --json` 的 allowlist 从 8 条降到 ≤2 条（保留 `allocation_service._to_decimal` 类型分派、`rebate_volume_service._dec` 的前缀契约 —— 二者不是信封问题）。

### 4.4 B3：`core/amount_writer.py`

```python
# meta/core/amount_errors.py —— 错误类随流程下沉（类名不变，避免 3 个拦截器改 import）
class SalesOrderAmountError(ValueError):
    def __init__(self, message, field_name='', rule='', *, code='', details=None): ...
    # 文案/字段/rule 缺省逐位不变；新增关键字只为信封兼容

# meta/core/amount_writer.py
class AmountWriter:
    """行金额重算 + 抬头汇总的骨架（零业务口径，零表名硬编码）。

    子类必须提供：line_loader / order_loader / line_writer / order_writer 四个钩子之一，
    或直接覆写下述 9 个 `_*` 方法（存量子类即此形态，迁移时逐字保留）。
    """
    def __init__(self, data_source): ...
    # 通用流程（自 sales_order_amount_service 原样搬移，逐字不动）
    recompute_line / preview_line / preview_line_values
    recompute_order / preview_order
    _line_amounts / _header_amounts / _net_unit_price
    # 钩子（基类给出「单表 + LineItems」默认实现，证据见下方差异表）
    _load_line / _load_order / _sum_lines / _write_line / _write_order
    _currency_decimals / _document_category / _lookup_rate_percent / _lookup_tax_rounding
```

`SalesOrderAmountService` 变为薄子类（声明销售默认钩子 + 保留公开方法名），`purchase_order_guard._PurchaseOrderAmountService`、`SalesQuotationAmountService`、`VendorInvoiceAmountService` 改继承 `core.amount_writer.AmountWriter`，**9 个钩子逐字保留**（不合并 SQL）。

为什么不合并 SQL（证据）：

| 域 | `_sum_lines` 过滤 | `_write_line` 列集合 | `_load_order` 特殊项 |
|---|---|---|---|
| 销售 | 无过滤（`LineItems`） | net/tax_base/tax_rate/tax/gross/discount + `updated_at` | 无 |
| 采购 | `status <> 'cancelled'` | **动态列**（按 values 拼 SET） | `_tenant_scope` 包一层 |
| 供应商发票 | 无过滤 | net/tax_rate/tax/gross（**无 tax_base / discount**） | `invoice_id AS order_id`、`invoice_date AS order_date`、`_resolve_tax_settings` 注 `tax_mode/tax_tolerance_abs` |
| 报价 | 待实测（B3 第一步） | 待实测 | 待实测 |

→ 结论：可下沉的是**流程 + 钩子契约 + `_as_float/_round/_round_tax/_dec/_truthy` 五个模块级 helper**（`_as_float` 现被采购域 import，属跨域借私有函数），不是 SQL。

**元数据驱动边界（本次审视新增）**：金额回写列集合**暂不由 YAML 派生**，理由是声明覆盖不足 —— 477 个 schema 中仅 **7 个**声明了 `snapshot_fields`，`sales_order.yaml` **未声明**（`net_amount` 的 `description` 只是自然语言「= qty × unit_price（服务层计算）」，不是可执行 derivation）。因此 P6 的 `AmountWriter` 接受列集合为钩子/类属性（代码事实），**不假装**从元数据读。P7 候选：给金额快照补 `snapshot_fields` 声明，再由 `AmountWriter` 读声明，代码侧只留公式。

语义保持点（golden 守门）：

1. `compute_line_amounts` 返回键（含 `tax_base_amount` 别名）与公式调用参数**逐字不变**（它保留在销售模块，仅改为从 `core.amount_writer` 导入 helper）。
2. 非法 `tax_code.rounding` 回落 half-up + WARNING 的日志**文案与触发条件不变**。
3. `_currency_decimals` 的 `0 <= decimals <= 8` 边界与「异常 → 默认精度 + WARNING」不变。
4. 子类**覆写入口**（`_load_line/_load_order/_write_*`）在测试里被注入替身（如 [test_master_data_contracts.py:293 `_InactiveItemAmountService`](file:///d:/filework/excel-to-diagram/meta/tests/service/master/test_master_data_contracts.py#L293)），迁移后这些覆写必须仍然生效（钩子必须是实例方法、不得改名）。

### 4.5 B4：行序号收敛（对照表先行）

```python
# meta/core/line_sequence.py
def next_line_no(data_source, object_type: str, *, parent_id,
                 step: Optional[int] = None, start: int = 1,
                 zero_pad: Optional[int] = None) -> Union[int, str]:
    """列名与父字段**从声明读取**（不传字面量）：
    profile = registry.get(object_type).document
    column      = profile.line_sequence_field   # 已声明 24 个 schema
    fk_column   = profile.line_parent_field
    step/zero_pad 缺省时读 profile.line_sequence（本轮新增可选声明）
    → SELECT MAX(<column>) ... WHERE <fk_column> = ? → +step
    空表返回 start；zero_pad > 0 返回零填充字符串（subcontract 口径）"""
```

为什么必须从声明读（T0 证据）：

1. `document.line_sequence_field` **已被消费**：[line_items.py:71](file:///d:/filework/excel-to-diagram/meta/core/line_items.py#L71) 用它拼 `ORDER BY`、[document_lifecycle.py:213](file:///d:/filework/excel-to-diagram/meta/core/document_lifecycle.py#L213)、`declaration_consumers` 登记了消费者、[lint_metamodel.py:803](file:///d:/filework/excel-to-diagram/meta/tools/lint_metamodel.py#L803) 校验声明完整性。再在调用点传 `column='line_no'` 就是**第二份事实**。
2. [sales_order_line.yaml:335](file:///d:/filework/excel-to-diagram/meta/schemas/sales_order_line.yaml#L335) 声明 `line_no` 为 **string / max_length 6**（注释：10/20/30 留插入空间）；而服务层 helper 返回 `int`（10 处里 9 处）。这个**类型错配**正是副本各自演化出来的，收敛时必须由声明决定落库类型。
3. 24 个 schema 已声明 `line_sequence_field`，覆盖本轮 10 处站点中的绝大多数；未声明者（若有）不迁移、登记 allowlist。

执行顺序（硬约束）：

1. **先填对照表**：10 处逐点记录 `object_type`、`line_sequence_field` 实际列名、`line_parent_field`、`step`、`start`、`zero_pad`、落库类型（int / str）、是否过滤 `status`、是否有并发重试。表未填满不许改代码。
2. 声明缺失或与实际不符（如某 BO 声明 `line_no` 但服务写 `line_seq`）→ **先修声明**（YAML 补 `table_name`/`line_sequence_field`），再迁移；这是本批唯一的「改元数据」动作。
3. `step` / `zero_pad` 的分歧**用 YAML 声明表达**（`document.line_sequence: {step: 20, zero_pad: 0}`），不在调用点传参；仅当某域口径无法声明化（如带业务过滤 `status <> 'cancelled'`）才保留原实现并登记 `LINE_SEQUENCE_ALLOWLIST`。
4. 单号（12 处单据号）**不在本轮**（格式前缀/周期/位数属产品口径，需产品确认后走 `number_sequence` BO 声明）。

风险点：`transfer_order_guard._next_line_no` 与 `purchase_order_guard._next_schedule_no` 可能被并发用例覆盖；迁移后必须跑 transfer / purchase / sales 三个目录的定向测试。

### 4.6 B5：读行器（默认不做）

72 处 `_load_order/_load_line/_load_header` 的差异（列集合、表名、别名、`status` 过滤、租户包装）与 B3 的钩子差异同类。**P6 只登记，不迁移**；P7 若做，前置交付物 = 「逐域 SQL 差异矩阵」（表 × 列 × 过滤条件），否则必出语义回退。

## 5. 验收

| 项 | 命令 / 断言 |
|---|---|
| 静态闸门 | `python -m meta.tools.platform_check --all --json` → 三新机制 `error_count: 0`（B0 后基线内降 WARN；B1/B2 收尾后基线清空且保持 ERROR） |
| 四闸门定向 | `python -m meta.tools.platform_check --table-name-copy --tenant-scope-copy --error-import --table-name-fallback --json`（`table_name_fallback` 命中项必须逐条判定：一致=冗余可留，不一致=过期表名要修） |
| 租户声明防漂移 | `python tools/gen_tenant_tables.py --check --tracked-only` → `OK tenant=… exempt=… shared=…`（B1 前后各跑一次） |
| 编译 | 全部改动文件 `python -m py_compile`（批量脚本一次跑完） |
| 平台闸门单测 | `python d:\filework\test.py --file meta/tests/service/test_platform_gates_all.py` |
| B1 回归 | `--file meta/tests/service/guard`、`--file meta/tests/service/receipt`、`--file meta/tests/service/shipment`、`--file meta/tests/service/vendor`、`--file meta/tests/service/inventory` |
| B2 回归 | `--file meta/tests/service/inventory`、`--file meta/tests/service/consignment`、`--file meta/tests/service/wms`、`--file meta/tests/unit` |
| B3 逐位不变 | `--file meta/tests/service/amount/test_amount_kernel_golden.py`、`--file meta/tests/unit/test_sales_order_pricing.py`、`--file meta/tests/service/vendor/test_vendor_invoice_amount.py`、`--file meta/tests/service/sales/test_sales_order_amount.py`、`--file meta/tests/service/purchase` |
| B4 回归 | `--file meta/tests/service/transfer`、`--file meta/tests/service/sales`、`--file meta/tests/service/subcontract`、`--file meta/tests/service/inventory` |
| 风格/租户守卫 | `--file meta/tests/service/test_service_style_guard.py`、`--file meta/tests/service/test_tenant_paths_all.py`、`--file meta/tests/test_layering_contract.py` |
| 基线判定 | 失败项先在 `git worktree add --detach D:\filework\_wt_baseline_p6 <HEAD>` 用**绝对路径**复现；只在基线相同的项才判「非本次引入」 |

注意：`--all` 有并发假失败，收尾必须再跑 `--failed` 串行确认（L1）。

## 6. 风险与对策

| 风险 | 对策 |
|---|---|
| 17 处表名副本有跨模块引用（mixin 借 common），直接删会断 14 个 mixin | B1 先 Grep `_table_name` 引用点；跨模块者保留一行委托并标 sunset |
| 「自拼 WHERE / INSERT 列」的租户变体（7 处）不在闸门内，长期无人拦 | 已登记 §11.1 / §9 P7（先补 `tenant_exists` / `tenant_insert_parts` 原语，再收口） |
| 内联 allowlist 的 key 不含行号，同文件同名函数（PO guard 两份 `_tenant_scope`）只登记一条 | key 用 `'<路径>:<函数名>'`，同文件同名即同为存量；B1 迁移时按「该文件该函数全部删除」验收 |
| 错误类追加关键字改变 `str()` / `args`，影响 `except` 与日志断言 | 只追加**关键字**参数，位置参数顺序与 `super().__init__(message)` 不变；逐类跑现有错误断言测试 |
| `SalesOrderAmountError` 下沉后 3 个拦截器 import 路径变化 | `sales_order_amount_service` 侧 `from meta.core.amount_errors import SalesOrderAmountError` re-export，拦截器 import 语句不动 |
| `AmountWriter` 基类默认钩子与「销售口径」耦合，被外域误用 | 基类默认钩子只保留「单表 + LineItems」形态，且 `line_entity`/`order_entity` 为**必填类属性**，未声明即 `NotImplementedError`（显式失败，不静默） |
| B4 步长/初值猜错 → 行号重号 | 对照表先行 + 每处迁移前后各跑一次该域行号断言；分歧项保留原实现并登记 allowlist |
| 并发 Agent 扫走改动 | 每批 `git commit -- <paths>`；提交后 `git show --stat` 核对 |
| 在途域文件被误改 | 提交前对批次文件清单做 `git status --short` 过滤；`purchase_order_fulfillment_service.py` / `fulfillment_*` 一律不列入 |

## 7. 提交拆分

1. `feat(tools): 新增 table_name_copy/tenant_scope_copy/error_import 三闸门（含基线）` — B0
2. `refactor(services): 表名解析与租户谓词收敛到单一实现` — B1（13 + 9）
3. `refactor(core): InventoryError 导入归 L0 + 六个错误类信封化` — B2
4. `refactor(core): 金额回写骨架下沉 amount_writer，外域改继承 core` — B3
5. `refactor(services): 行序号收敛 line_sequence（10 处）` — B4

每批独立可验证；不合并提交，便于逐批回滚。

## 8. 明确不做的清单（反向结论，防止过度抽象）

| 候选 | 判定 | 理由 |
|---|---|---|
| 状态枚举 / 单据类别（`document_category`） | 不下沉 | 已声明化，`type_definitions` 是数据真源 |
| 税码规则（`_lookup_rate_percent` 生效期窗口） | 不下沉 | 只在金额流程内被调用一次，抽出即多一层间接 |
| 分摊基数 / 容差倍数 | 不下沉 | 业务口径，各域不同档（P5 allowlist 已留痕） |
| `sourcing_service._org_has_function` | 不下沉 | 带生效期 + 私有缓存，另一能力（P5 已判） |
| `'purchasing'` 字面量（PO guard） | 不修 | 不在 12 个职能码内，改动会动采购校验口径 |
| 72 处读行器 | 不做（P7） | 差异未量化，先要矩阵 |
| 12 处单据号 | 不做 | 含周期/前缀/位数，属产品口径 |

## 9. 后续候选（P7）

1. 读行器收敛（需先出 SQL 差异矩阵）。
2. `inline_time` 扩判据（`datetime.now().isoformat()` / 无参 `strftime`，存量约 150 处）。
3. 单号统一走 `NumberSequenceEngine`（需产品确认格式契约）。
4. 状态机 YAML 驱动（`document_status` 补 `is_terminal / assert_transition`）。
5. `org_function` 建 BO 声明 + `function_type` 的 `enum_values`（P5 §8 第 5 项）。
6. 错误码闸门扩面：`collect_error_codes` 现只扫 `meta/services`，扩到 `meta/api` + `meta/core`（真源 `error_mapping.KNOWN_HTTP_STATUS` 已存在）。

## 10. 单一事实源 / 元模型复核（2026-12-12 二次审视）

对 P6 五个批次逐条问「这件事的真源在元数据里吗」，结论如下。

### 10.1 实测事实

| # | 事实 | 数值 / 证据 | 对 P6 的影响 |
|---|---|---|---|
| F1 | BO 表名声明**已全覆盖** | 477 个 schema 中 462 个声明 `table_name`；缺失的 15 个全是非 BO 片段（`_standard_actions` / `aspects` / `hierarchies` / `shared_properties` / `rule_center_view` / `_audit_materialization` …） | 13 处私有 `_table_name` 的 fallback 字面量**全是声明值的副本**；删副本后 153 处调用点仍留冗余 → 追加 WARN 闸门（§4.2） |
| F2 | 行号字段**已是元数据** | 24 个 schema 声明 `document.line_sequence_field`；[line_items.py:71](file:///d:/filework/excel-to-diagram/meta/core/line_items.py#L71) 已消费、`declaration_consumers` 已登记、[lint_metamodel.py:803](file:///d:/filework/excel-to-diagram/meta/tools/lint_metamodel.py#L803) 已校验 | B4 **不得**接受调用点传入的列名字面量 → 改为声明驱动（§4.5） |
| F3 | 行号落库类型与服务层返回**不一致** | [sales_order_line.yaml:334-339](file:///d:/filework/excel-to-diagram/meta/schemas/sales_order_line.yaml#L334) `line_no: string / max_length 6`（10/20/30 步长意图）；10 处 helper 中 9 处返回 `int` | 印证「副本各自演化」；B4 迁移必须按声明定类型，不能按现返回值定 |
| F4 | 租户域**已是元数据驱动，且已有防漂移闸门** | `meta/core/tenant_tables_generated.py` 由 [tools/gen_tenant_tables.py](file:///d:/filework/excel-to-diagram/tools/gen_tenant_tables.py) 从 `meta/schemas/*.yaml` 的 `tenancy:`（67 个声明）生成；pre-commit `--check --tracked-only` + CI `schema-check.yml --check` | B1 租户部分**不新增真源**，只删副本；验收必须加跑生成器 `--check` |
| F5 | 租户判定有**两套口径**（潜在 fail-open） | `apply_tenant_scope`：`table not in TENANT_SCOPED_TABLES` → 原样返回（未登记=不筛）；`is_tenant_scoped()`：**反向默认**（未登记=按租户表处理） | 生成器漂移时 raw SQL 会静默跳过租户过滤；当前由 F4 闸门兜住，故**只登记不改**（P7 统一为 `is_tenant_scoped` 口径） |
| F6 | 错误码真源在**代码**，不在 YAML | 477 个 schema 中 `errors:` 块 = **0**；真源 `core/error_mapping.KNOWN_HTTP_STATUS`，且 [platform_check.collect_error_codes:748](file:///d:/filework/excel-to-diagram/meta/tools/platform_check.py#L748) 已按 ERROR 要求 100% 登记 | B2-2 新增的 `code=` 字面量会被现成闸门立即校验 —— 属正向约束，无需新建机制 |
| F7 | 金额列**无结构化声明** | `snapshot_fields` 仅 7 个 schema；`sales_order.yaml` 未声明；`net_amount.description` 是自然语言 | B3 明确「不从 YAML 读列集合」，避免伪元数据驱动（§4.4） |
| F8 | 表名解析存在**4 层链**且自称 SSOT | [audit_derived_fields.py:95-116](file:///d:/filework/excel-to-diagram/meta/core/audit_derived_fields.py#L95)：`materialization_registry` → `MetadataResolver` → 硬编码 alias（`role → roles` **已退役表**）→ `object_type + 's'` 朴素复数，docstring 却写「SSOT」 | 不在 P6 范围（P7）；但 `table_name_fallback` 闸门会把它标出来 |

### 10.2 由此产生的 5 处 spec 修订（均已写入正文）

| 修订 | 位置 | 内容 |
|---|---|---|
| A1 | §4.2 | B1 追加 `table_name_fallback`（WARN）：兜住 153 处 fallback 与声明不一致的过期表名 |
| A2 | §4.5 | B4 由「传 `table`/`column`/`step`」改为「传 `object_type` + `parent_id`，列名从声明读」，`step`/`zero_pad` 分歧走新增可选声明 `document.line_sequence` |
| A3 | §4.4 | B3 显式声明**不从 YAML 读金额列**（声明覆盖不足），P7 再补 `snapshot_fields` |
| A4 | §4.1 / §0 | B0 由 3 闸门扩为 4 闸门 |
| A5 | §5 | 验收追加 `tools/gen_tenant_tables.py --check --tracked-only`（租户声明防漂移）与 `platform_check --table-name-fallback` |

### 10.3 复核结论

1. **P6 的定位需要从「消灭副本」升级为「副本收敛 + 声明校验」**：F1 说明如果只删 13 个私有函数，事实仍以 153 份字面量散落；闸门是唯一能防止「搬家式迁移」的手段。
2. **三处「伪元数据驱动」被挡在 P6 之外**：F2 的行号（必须读声明）、F6 的错误码（真源在代码，别去 YAML 找）、F7 的金额列（无声明可读）。这三条是本轮审视最有价值的产出——它们防止把「加个参数」当成「元数据驱动」。
3. **真正让事实源唯一的 4 件事留 P7**，都需要先清存量：单参 `table_name(entity)` + 声明缺失 fail-fast（先清 153 处）；金额 `snapshot_fields` 声明（先补 7 → 全部单据）；行号 `step/zero_pad` 声明（先出 10 行对照表）；`audit_derived_fields` 4 层解析链收敛（先删退役表 alias）。
4. **不改的判定**：F4 已是正确形态（生成器 + pre-commit + CI 三重防漂移），F5 的 fail-open 有闸门兜住 —— 两者都不进 P6，避免把「已验证的保障」重做一遍。

## 11. 实施记录（执行期回填）

### 11.1 B0（2026-12-12，四闸门落地）

实测条数（真实树，allowlist 生效后全为 0）：

| 机制 | 级别 | 存量条数 | 出口 |
|---|---|---|---|
| `table_name_copy` | ERROR | 17 | B1 迁移后清空 allowlist |
| `tenant_scope_copy` | ERROR | 6 | B1 迁移后清空 allowlist |
| `error_import` | ERROR | 24 | B2 迁移后清空 allowlist |
| `table_name_fallback` | WARN | 0（当前无漂移） | 无 allowlist，命中即报 |

**偏离 1：用内联 allowlist 而非 `platform_baseline.json`。**
原因：基线 JSON 是共享文件，多 Agent 并行时任一 `--write-baseline` 会整体重写、互相覆盖；且基线条目 key 含行号（`item` 含 `@L{line}`），一次行位移即失效。改用与
`NUMERIC_GUARD_ALLOWLIST` / `TOLERANCE_ALLOWLIST` 同风格的内联 `frozenset`，key 为 `'<相对路径>:<函数名>'`（行号无关）。
副作用：`--all` 维度的「只减不增」约束由代码评审保证，不再由 JSON diff 保证 —— 已在 §5 验收中要求「删条目必须同步删代码」。

**偏离 2：三个闸门的判据在首跑后收紧（首跑实测 1 / 10 / 271）。**

| 闸门 | 初版判据 | 首跑 | 问题 | 收紧后判据 |
|---|---|---|---|---|
| `table_name_copy` | 体为 `return get_table_name(e) or fb`（任意单参/零参包装） | 1（`service_coverage_service._table`） | 把「定点包装」`_table()` 也算副本，改造成本高收益低 | 要求**声明 ≥2 个参数**且前两个参数原样透传（`_table_name(entity, fallback)`）；同时接受形态 A 纯别名 `MetadataResolver.table_name(entity, fallback)` |
| `tenant_scope_copy` | 名字匹配 `_tenant_scope` / `_tenant_scoped*` | 10 | 把「守卫 + 查询执行合一」的包装（`_tenant_scoped_query`）与域内查询辅助也算副本 | 追加两条：体内**直接**调用 `apply_tenant_scope`/`tenant_condition`，且体内**不出现** SQL 执行调用（`execute/query/query_one/fetchall/...`） |
| `error_import` | 任意 `from meta.services.* import *Error` | 271 | 全树跨域借错误类（`AllocationError`/`AssetLifecycleError`/…）尚未下沉，非「导入路径漏改」 | 追加前置条件：该错误类名**必须在 `meta/core` 有定义**（L0 已归属），否则属 P7 不判定 |

收紧后的覆盖面对齐 §1 的实测清单：表名 17 处（13 处 `_table_name` + 4 处 `_table`）、租户 6 处（§1 B-2 前 6 项）、错误类 24 条（InventoryError 20 + AssetLifecycleError 2 + RevisionError 2）。

**新发现的 P7 事项（闸门刻意不覆盖，需先补 L0 原语）：**

| 形态 | 站点 | 缺口 |
|---|---|---|
| 自拼 WHERE | `assignment_permission_grant_service._tenant_scoped_exists`、`security_member_exception_service._tenant_scoped_exists` | `apply_tenant_scope` 只处理「已拼好的 sql」，缺少 `exists` 场景原语 |
| 自拼 INSERT 列 | `allocation_service` / `pricing_service` / `permission_service` 各一份 `_tenant_scoped_insert_parts`（逐字三副本） | L0 缺 `tenant_insert_parts(data_source, table)` |
| 多表片段 / 取值 | `org_membership_projection_service._tenant_scope_clauses` / `_tenant_scoped_values` | L0 缺「多表 × tenant_condition 组合」原语 |
| 守卫 + 查询合一 | `external_worker_account_service._tenant_scoped_query/_tenant_scoped_execute`、`print_repository._tenant_scoped_sql` | 属「守卫 + 执行」封装，收敛需先设计 `TenantScopedQuery` |

**验证**：`python -m meta.tools.platform_check --table-name-copy --tenant-scope-copy --error-import --table-name-fallback` → `问题: 0`；白名单自检脚本（临时，未入库）确认 `陈旧=0 未登记=0`；`--all` 全量 771 条与本次 4 闸门无关（4 闸门贡献 0）。

### 11.2 B1（2026-12-12，表名/租户副本收口）

**B1-a 表名 17 → 0**（`TABLE_NAME_COPY_ALLOWLIST` 仅剩在途域 1 条）

16 个文件：删 13 个 `_table_name` + 4 个 `_table`，引用点改 `MetadataResolver.table_name(...)`，顶层补 `from meta.core.metadata_resolver import MetadataResolver`。

按定义扫的脚本扫不到**消费方**的残留导入，实测补了 3 处（不改会在 conftest 导入期抛 `AttributeError: module ... has no attribute '_table_name'`，易误判为环境故障）：

| 文件 | 残留 | 处置 |
|---|---|---|
| `services/receipt_service.py` | `from meta.services.receipt.common import _table_name`（已无调用）+ `__all__` 陈旧条目 | 删 import 行与 `__all__` 条目 |
| `services/vendor_invoice_match/helpers.py` | `__all__` 仍列 `'_table_name'` | 删条目 |
| `services/internal_iso_guard_interceptor.py` | 从 `internal_iso_pairing_service` 借 `_table_name`，3 处调用 | 改 `MetadataResolver.table_name(...)` |

`services/purchase_order_fulfillment_service.py`（在途域）不动，allowlist 保留 1 条。

**B1-b 租户 6 → 0**

| 站点 | 原实现 | 改后 |
|---|---|---|
| `data_permission_service._tenant_scope` | 包 `apply_tenant_scope` | 直调 `apply_tenant_scope`（20 处） |
| `engineering_change_service._tenant_scope` | 包 `apply_tenant_scope` | 直调 `apply_tenant_scope`（20 处） |
| `compliance_record_service._tenant_scoped` | 包 `apply_tenant_scope`（转 tuple） | 唯一调用点内联 `apply_tenant_scope`（1 处） |
| `org_service._tenant_scope` | 包 `tenant_condition(column_prefix)` | 直调 `tenant_condition`（13 处） |
| `purchase_order_guard_service._tenant_scope` ×2 | `tenant_condition` + `' AND '` 末尾追加 | 直调新原语 `append_tenant_condition`（6 处） |
| `sales_order_guard_service._tenant_scope` | 同上（含 `prefix=`） | 直调 `append_tenant_condition`（20 处） |

新 L0 原语（`meta/core/tenant_sql_guard.py`，逐字搬运原 4 行）：

```python
def append_tenant_condition(sql, params=None, table=None, tenant_id=None,
                            data_source=None, column_prefix='') -> Tuple[str, list]:
    clause, extra = tenant_condition(table, data_source, tenant_id, column_prefix)
    current = list(params or [])
    if not clause:
        return sql, current
    return '{0} AND {1}'.format(sql, clause), current + extra
```

不能并入 `apply_tenant_scope` 的两条实测理由：① 需要 `column_prefix`（`sales_order_guard` 7 处 join 别名 `rl.`/`l.`，apply 只能输出裸 `tenant_id`）；② 插入位置不同 —— apply 把谓词插在 `ORDER BY/LIMIT` 之前并「SQL 已含 tenant_id 则跳过」，本形态是末尾追加；实测 2 处 `LIMIT 1` 站点换 apply 会改写 SQL 文本（结果等价但非逐字不变，违反硬约束）。

**验证**

- 四闸门 `问题: 0（ERROR 0）`；白名单自检 `陈旧=0 未登记=0`。
- `python tools/gen_tenant_tables.py --check --tracked-only` → `OK tenant=443 exempt=7 shared=4`。
- 定向测试（`test.py --file`）：platform_gates 87（P86/F1）、org 56、data_permission 40、engineering_change 51、sales_order_guard write/reference/line = 36/45/35、purchase_order 73、tenant_paths 17（P13/S4）、tenant_isolation 30、service_guard_base 18（P17/F1）、receipt_service 35、internal_iso 56 —— 其余全绿。
- 2 条失败均为**既存**、非本次引入：`test_inline_time_real_tree_is_clean`（`payroll_period_service.py now_str@L65`，在途 hcm-payroll 提交，本文件未在本次 diff）；`test_domain_guard_error_defaults`（`details` 期望 `None`、实际 `{}`，来自 `meta/core/bo_error.py` L39 `details or {}`，该文件未在本次 diff）。
- `meta.services` 全量 import 烟雾：621 模块 / 3 失败（`pii_export_service`、`pii_reveal_request_service`、`task_dependency_service`，均 `HookNotRegistered: state.rule_meta`，需 `meta.server` 启动期注册，与导入路径无关）。
- 项目无 `ruff.toml` / `pyproject.toml`，pre-commit 仅 `E9` 阻断 + `F821/F401` advisory，`I001` 未强制；仅补了 `batch_selection_policy_service.py` 缺失的空行。

### 11.3 B2（2026-12-12，错误类导入 + 数值解析）

**B2-1 错误类导入 24 → 0**（`ERROR_IMPORT_ALLOWLIST` 清空为 `frozenset()`）

25 个文件：新增一行 `from meta.core.<inventory_errors|asset_errors|revision_errors> import <XError>`，原服务模块 import 保留其余名字。

| 错误类 | 条数 | 原来源模块 → 现归属 |
|---|---|---|
| `InventoryError` | 20 | `inventory_guard_service` → `meta.core.inventory_errors` |
| `AssetLifecycleError` | 2 | `asset_lifecycle_service` → `meta.core.asset_errors` |
| `RevisionError` | 2 | `revision_service` → `meta.core.revision_errors` |

改写形态两类：① 顶层单名 import 直接替换来源模块；② 函数内延迟导入（`shipment_service` 2 处、`transfer_order_service` 2 处）同步改来源。`meta/api/` 侧 2 处（`inventory_aging_api`、`wms_task_confirm_api`）与 `api/bo/common.py` 一并改指 L0 —— 闸门范围含 `api`，否则 API 层仍从服务借错误类。

**B2-2 数值解析残留 8 → 2（6 站点消除）**

| 模块 | 原私有 helper | 改造要点 |
|---|---|---|
| `core/currency_convert.py` | `resolve_rate` 内联 try/Decimal | `CurrencyRateMissing` 增 `field_name/rule/code/details`；改 `as_decimal_or_raise(..., default=REQUIRE_VALUE)` |
| `core/rule_executor.py` | `_number` | `_QuantityLimitDeclaredError` 增信封关键字；blank→`Decimal(0)` 保留，其余走 `as_decimal_or_raise` |
| `services/assignment_package_service.py` | `_decimal` | 新增模块级适配函数 `_package_error` |
| `services/quality_decision.py` | `to_decimal` | `QualityError` 增 `rule`；新增适配函数 `_quality_error` |
| `services/item_structure_config_service.py` | `_coerce_scalar` 数值分支 | `ItemStructureConfigError` 增 `details`；直接作 `error_cls` |
| `services/sales_config_guard_service.py` | `_validate_typed_value` decimal 分支 | `SalesConfigGuardError` 增 `code/details`；`is_finite` 检查原样保留 |

**偏离 1：code-first 错误类不改位置参数顺序，改在模块内加 3 行适配函数。**
`PackageError(code, message, ...)` 与 `QualityError(code, message, ...)` 的 code 是首个位置参数，而 `as_decimal_or_raise` 约定 `message` 恒为第一个位置参数。若交换签名，全仓 100+ 调用点需同步改（且易漏），风险远大于收益。改为模块内 `_package_error` / `_quality_error` 两个纯适配函数（签名统一 `(message, *, field_name, rule, code, details)`），「信封化」意图达成，**文案 / 错误码 / rule 逐位不变**。

**偏离 2：`CurrencyRateMissing` 少带 4 个来源属性（唯一行为偏差）。**
`resolve_rate` 的「汇率值非法」分支原先把 `from_currency / to_currency / rate_date / rate_type` 挂到异常实例上；改走 `as_decimal_or_raise` 后这些属性消失（仅保留文案与类型）。已取证全仓无测试断言这 4 个属性（仅 `pytest.raises(CurrencyRateMissing)` 与 `supplier_compare_service` 的 `except`），故接受为本次唯一行为差异。

**验证**

- `--error-import` → `问题: 0（ERROR 0）`，且 allowlist 为空集（空集下 0 即证明无残留）。
- `--numeric-guard` → 在 allowlist 仅剩 2 条时 `问题: 0（ERROR 0）`，证明 6 条确已消除。
- 五闸门（`table_name_copy` / `tenant_scope_copy` / `error_import` / `table_name_fallback` / `numeric_guard`）全部 `问题: 0（ERROR 0）`。
- `py_compile` + `import meta.services.inventory_posting_service, ... transfer_order_service` → `IMPORT_OK`。
- 定向测试（`test.py --file`）：assignment 20/20、currency 76/76、quality 89/89、item_structure 84/84、item_structure_config 63/63、sales_config_guard 50/50 全绿；rule 域 337/338。
- **既存失败（非本次引入，经「checkout 自有文件 → 跑测试 → 重放迁移脚本」取基线逐一证明）**：`meta/tests/service/inventory` 4 条（`test_inventory_adjustment_service.py` 基线=当前=4F/13P）、`meta/tests/service/wms` 7 条（基线 77=P70/F7 与改后逐条一致）、`meta/tests/service/asset` 1 条（`uid_type_codes.yaml` 未登记 `equipment_installations`）、`meta/tests/service/rule` 1 条（`test_org_scope_candidates_are_derived` 硬编码 111 vs 119，他人新增 `fulfillment_orchestration.yaml` 在途）。
- `--all` 全量仍 772（ERROR 246），其中含他人 `work_order:*` 在途 ERROR —— P6 出口必须**逐闸门**判定，不看全量汇总。

### 11.4 B3（2026-12-12，金额回写骨架下沉）

提交 `a198a3ef`（12 文件 +469/-372）。

**结构**

| 文件 | 角色 |
|---|---|
| `meta/core/amount_errors.py`（新） | `SalesOrderAmountError`（类名 / 位置参数不变） |
| `meta/core/amount_writer.py`（新） | `AmountWriter` 5 个流程 + 算术 / 查询钩子 + 5 个 helper + `compute_line_amounts` |
| `services/sales_order_amount_service.py` | 变薄：只剩销售订单 5 个加载/写回钩子 + re-export |
| `services/purchase_order_guard_service.py` | `_PurchaseOrderAmountService(AmountWriter)`，`_as_float` 改从 core 取 |
| `services/sales_quotation_amount_service.py` | `SalesQuotationAmountService(AmountWriter)`，删除本地 `_as_float` 副本（与 core 逐字同体） |
| `services/vendor_invoice_amount_service.py` | `VendorInvoiceAmountService(AmountWriter)`，helper 改从 core 取 |

**钩子划分**：抽象 5 个（`_load_line` / `_load_order` / `_sum_lines` / `_write_line` / `_write_order`，未实现即 `NotImplementedError`）；默认实现 6 个（`_line_amounts` / `_header_amounts` / `_currency_decimals` / `_document_category` / `_lookup_rate_percent` / `_lookup_tax_rounding`，均为主数据单表查询或纯算术）。

**偏离 1：`compute_line_amounts` 物理位置下沉到 core，销售模块 re-export。**
spec §4.4 原写「保留在销售模块，仅改为从 `core.amount_writer` 导入 helper」；但 `AmountWriter._line_amounts` 必须调用它，而 `core` 反向 import `services` 会触发分层棘轮（`test_layer_direction_ratchet`）—— 故唯一实现随流程一起下沉，销售模块以 `from meta.core.amount_writer import compute_line_amounts` 保持公开路径不变（4 个其它模块的 import 语句未改）。返回键（含 `tax_base_amount` 别名）与公式参数逐字不变。

**偏离 2：未引入 `line_entity` / `order_entity` 类属性。**
风险表原设想用这两个属性阻止误用；实做改为 5 个 SQL 钩子直接抽象 —— fail-closed 效果由 `NotImplementedError` 保证，且属性在基类内无任何消费者（加即死代码）。

**连带改动：错误类下沉触发 `--error-import` 闸门。**
`SalesOrderAmountError` 一旦在 `meta.core` 有定义，任何 `from meta.services...` 导入即新违规 —— 故 6 个服务文件（3 个拦截器 + `vendor_invoice_match` 的 `helpers` / `policies` / `adjustments`）改从 `meta.core.amount_errors` 导入；测试文件与 `core/contracts/finance.py` 走 getattr，不受影响。

**验证**

- 五闸门（`table_name_copy` / `tenant_scope_copy` / `error_import` / `table_name_fallback` / `numeric_guard`）全部 `问题: 0（ERROR 0）`；`py_compile` 12 文件 OK。
- MRO 核对：`_PurchaseOrderAmountService` / `SalesQuotationAmountService` / `VendorInvoiceAmountService` 的基类均为 `meta.core.amount_writer.AmountWriter`。
- 定向测试（`test.py --file`）：`test_amount_kernel_golden.py` 53 passed、`test_sales_order_pricing.py` 4 passed、`test_vendor_invoice_amount.py` / `test_sales_order_amount.py` 全绿、`test_sales_quotation_pricing.py` 10 passed、`service/purchase` 54（P53/F1）。
- **既存失败**：`service/purchase` 的 `test_interceptor_policy_hit_marks_pending_and_creates_task` 断言 `'pc_approval' in ctx.extra`，实测键为 `deferred_approval_task`（`document_approval_gate.DEFERRED_APPROVAL_KEY`）—— 已用「`git diff --output` 存盘 → `git checkout --` 自有 10 文件 → 跑同文件 → `git apply` 还原」取基线，HEAD 同样 `54（P53/F1）`，非本次引入。
- `test_layering_contract.py` 33（P29/F2/S2）：两条失败为 `L3->L4 {work_order_fulfillment_actions.py -> receipt_service}` 与 `L4->L3 {fulfillment_action_registrations.py, fulfillment_completion_shadow_service.py -> work_order_completion}`，均在途域（P6 不碰）。B3 自身只减少跨域边（PO / 报价 / VI 不再 import 销售服务）。

### 11.5 B4 前置：行序号对照表（10 处实测，填表完成）

| # | 站点 | 表 | 表头 BO 声明 | `line_sequence_field` / `line_parent_field` | step | 返回类型 | 额外过滤 | 判定 |
|---|---|---|---|---|---|---|---|---|
| 1 | `attachment_service.py:185 _next_seq` | `attachment_links` | 无 BO 声明（附件关联表） | `seq` / 复合（`target_type`+`target_id`） | 10 | int | 追加租户谓词 | **不迁移**（无声明 + 复合父键）→ allowlist |
| 2 | `customer_invoice_guard_interceptor.py:370` | `customer_invoice_lines` | `customer_invoice`：**无 `document:` 段** | 实测 `line_no` / `invoice_id` | 1 | int | 无 | **先补声明**再迁移 |
| 3 | `inventory_adjustment_service.py:797` → `LineItems.next_sequence` | `inventory_adjustment_lines` | 已声明（`line_object`/`line_no`/`adjustment_id`） | `line_no` / `adjustment_id` | 1 | int | 无 | **已收口**，改为委托新原语 |
| 4 | `pickup_service.py:409 _next_seq` | `fulfillment_pickup_lines` | 已声明（`seq`） | `seq` / `fulfillment_pickup_id`（实测还带 `fulfillment_line_id`） | 1 | int | 复合父键 | **不迁移**（在途域 `fulfillment_*`） |
| 5 | `rebate_contract_service.py:480 _next_seq(table, …)` | 多表（行 / 组件） | `rebate_contract`：`document` 仅 `state_field` | 缺 | 1 | int | 表名由参数传入 | **不迁移**（一 helper 服务多表，单声明表达不了）→ allowlist |
| 6 | `sales_order_expand_service.py:436` | `sales_order_lines` | 已声明 | `line_no`（声明 **string**）/ `order_id` | 10 | int | `line_no NOT GLOB '*[^0-9]*'` | **迁移**（补 `line_sequence.step: 10`） |
| 7 | `subcontract_service.py:1051` | `purchase_order_lines` | 已声明 | `line_no`（string）/ `order_id` | 10 | **str** | 无 | **迁移**（调用点保留 `str()` 包装） |
| 8 | `transfer_order_guard_service.py:729` | `transfer_order_lines`（`_line_table()` 租户感知） | 已声明 | `line_no`（integer）/ `transfer_order_id` | 10 | int | `NOT GLOB` 数字过滤 | **迁移** |
| 9 | `variant_item_materialize_service.py:257` | `configurations` | 非行表 | —（`COUNT(DISTINCT variant_item_id)`） | 1 | int | 业务口径：按**不重复变式物料数** +1 | **不迁移**（非 MAX 语义）→ allowlist |
| 10 | `vendor_invoice_guard_interceptor.py:303` | `vendor_invoice_lines` | `vendor_invoice`：**无 `document:` 段** | 实测 `line_no` / `invoice_id` | 1 | int | 无 | **先补声明**再迁移 |

另有两处同名 helper 不在本轮：`fulfillment_order_line_service.py:600 _next_line_seq`（在途域，且父键是 `header_no` 字符串）；`quality_inspection_service.py:160 _next_no`（生成检验单**单号**，§4.5 第 4 条已排除单号）。

**实测与 §4.5 假设的 3 处修正**

1. **无零填充站点**：`subcontract._next_line_no` 只做 `str(current + 10)`，不补零 —— `zero_pad` 参数不引入（原设想为分包口径）。
2. **`start` 参数多余**：10 处一律为 `COALESCE(MAX(seq), 0) + step`，空表自然得 `step`（10 处里 1 / 10 两种步长），无需独立起始值。
3. **声明缺失面**：`customer_invoice` / `vendor_invoice` 两个表头 BO 没有 `document:` 段（行 BO 侧用 `parent_object` + `hierarchy.parent_field` 表达父键），B4 需按 §4.5 第 2 条**先补声明**（`line_object` / `line_parent_field` / `line_sequence_field`）。

**迁移口径（按上表）**：迁移 5 处（#2 #3 #6 #7 #8 #10 去重后为 6 个调用点）；不迁移 4 处登记 `LINE_SEQUENCE_ALLOWLIST`（#1 #4 #5 #9）。落库类型**不动**：`next_line_no` 返回 int，`purchase_order_lines.line_no`（string 列）由 SQLite TEXT 亲和性存成文本，与原 `str()` 结果一致；`#6` 的声明类型 string 与实测 int 的错配不在本批修（改返回 str 会动 `_next_line_no` 的调用点比较口径）。

### 11.6 B4 实施记录（2026-12-12，行序号收敛）

**文件清单（17 改动 + 1 新建）**

| 文件 | 角色 |
|---|---|
| `meta/core/line_sequence.py`（新） | 单一入口 `next_line_no(data_source, header_object_id, *, parent_id, step=None, numeric_only=False, tenant_id=None) -> int`；docstring 登记 #1 #4 #5 #9 四处「刻意不接管」站点 |
| `meta/core/line_items.py` | `next_sequence(parent_id, *, step=None, numeric_only=False)` 扩展（原签名兼容）；`__init__` 增 `self.sequence_step = self._declared_step(profile)`；新增静态 `_declared_step`（缺省/非法/≤0 → 1） |
| `meta/core/models.py` | `MetaDocumentProfile.line_sequence: Dict[str, Any]`（默认空） |
| `meta/core/yaml_loader.py` | `parse_document_profile` 解析并校验 `line_sequence`（非映射 / 未知键（只允许 `step`）/ 非整数 / `step < 1` 均报 `[S7]`） |
| `meta/core/declaration_schema.py` | `KNOWN_KEYS['document']` 增 `line_sequence`；新增合法 kind `'document.line_sequence': {step}` |
| `meta/core/declaration_consumers.py` | `CONSUMERS['document.line_sequence'] = (line_items.LineItems.__init__, line_sequence.next_line_no)` |
| `meta/schemas/sales_order.yaml` / `purchase_order.yaml` / `transfer_order.yaml` | 各增 `line_sequence: {step: 10}`（对齐原 `LINE_NO_STEP` / 字面 10） |
| `meta/schemas/customer_invoice.yaml` / `vendor_invoice.yaml` | 新增 `document:` 段 = `state_field: status` + 行三键（`line_object` / `line_parent_field` / `line_sequence_field`） |
| `meta/services/customer_invoice_guard_interceptor.py` / `vendor_invoice_guard_interceptor.py` | `_next_line_no` → `next_line_no(service.ds, <header_bo>, parent_id=...)`（步长 1，不传 step 走声明缺省） |
| `meta/services/sales_order_expand_service.py` / `subcontract_service.py` / `transfer_order_guard_service.py` | `_next_line_no` → `next_line_no(..., numeric_only=True)`；transfer 删除本地 `LINE_NO_STEP = 10` |
| `meta/tests/service/sales/test_sales_order_expand.py` | FakeDS 查询分流改按 `MAX(CAST(` + 别名 `max_seq` 匹配（断言值不变） |
| `meta/generated/state_field_matrix.yaml` | 生成器重生成（`version 3cdfd81dc701 → 6ae0469b90aa`，`coverage.total 37 → 40`，`customer_invoice.state_field '' → status`） |

`meta/services/inventory_adjustment_service.py`（#3）**零改动**：它本就调用 `LineItems.next_sequence`，随签名扩展自动获得声明步长。

**偏离 7 项**

1. **SQL 唯一实现留在 `LineItems.next_sequence`，`line_sequence.next_line_no` 只做薄转发**（构造 `LineItems` 后调用）。原因：core 若反向依赖 services 会触发分层棘轮；两份 SQL 违背「收口」本意。
2. **三种 SQL 形态合并为两种**：`MAX(<col>)`（文本 MAX，步长 1 域）与 `MAX(CAST(<col> AS INTEGER)) + <col> NOT GLOB '*[^0-9]*'`（`numeric_only=True`）。原 #7 subcontract 是「仅 CAST 无 GLOB」，并入后语义等价（全数字 ⇒ GLOB 过滤不掉任何行；混合/全非数字 ⇒ CAST 后为 0/NULL，MAX 结果与过滤后同值）。
3. **不引入 `zero_pad` / `start`**：§11.5 已实测无零填充站点、空表统一得 `step`。
4. **不新增静态闸门**：4 处不接管站点改由 §11.5 对照表 + 模块 docstring 承载，沿用 B0「allowlist 内联」口径（写死清单在代码里会与对照表双源）。
5. **`numeric_only` 由调用点显式传入**，不由声明推导：`document.line_sequence` 只声明 `step`，不为「列中是否有非数字历史值」增加声明维度。
6. **两个发票 BO 只补 4 键**，不声明 `posting_state`（该 BO 过账锁未声明化，补键会启用声明式过账锁，超出 B4 范围）；`line_object` 另带两条契约效果：行 BO 不再进 `menu_auto_generator`（需 seed 重生成后才体现）、`collab_policy._has_line_object` 允许行同步。
7. **#7 调用点保留 `str()` 包装**：`purchase_order_lines.line_no` 声明 string，落库类型不动。

**连带影响**

- `lint_metamodel --doc-flow` 对新增 `document:` 段强制 `state_field` —— 两个发票 BO 均已声明 `status`，`[doc-flow]` 39 schema 全过。
- `[field-policies]` 的 `state_field_matrix` 产物与 schema 一致性校验，须用 `gen_state_field_matrix.py` 重生成（本次已做）；重生成同时把他人 `freight_order` / `fulfillment_pickup` 在途 schema 派生行带入，属 HEAD 既有漂移。

**验证**

- 五闸门（`table_name_copy` / `tenant_scope_copy` / `error_import` / `table_name_fallback` / `numeric_guard`，`python -m meta.tools.platform_check`）全部 `问题: 0（ERROR 0）`。
- `lint_metamodel --all`：`[doc-flow]` 39 schema 0 violation、`[field-policies]` 0 violation；仅剩 `[numbering] freight_order.yaml 重复声明`（他人在途，HEAD 既有）。
- 定向测试（`test.py --file`）：`test_line_items.py` 全绿、`test_sales_order_expand.py` **28 passed**（迁移前 2 条红因替身匹配串失败，已修）、`meta/tests/declaration/` 648（P647/F1）、`service/transfer` 143（P133/F10）、`service/purchase` 206（P206/F1）、`service/sales` 剩 4 个文件 4 条失败。
- 提交期两个 pre-commit 闸门失败**与 B4 无关，均已取证为 HEAD 既有**：`schema-drift` 报 `vendor_invoice_lines.freight_match_key` 列缺失（`e8d166ad` 提交 YAML 未同步 `generated_schema.sql`，HEAD 侧 `git show` 双向核对确认）；`ui-view-config` 3 条均在 `payroll_export_profile.yaml`（在途 `payroll_*` 域）。故本次提交对这两项 `SKIP`，未改动他人 `generated_schema.sql`。
- **既存失败归因（基线法：`git diff --output` 存盘 → `git checkout --` 自有 17 文件 → 跑同目录 → `git apply` 还原，未用 `git stash`）**：
  - `service/inventory` 基线 = 改动后 = **18 failed / 203 passed，失败清单逐条一致**（`inventory_adjustment` known-4、`aging.custodian_party_id`、`atp`、`count`、`inv2.qty_reserved`、`reservation` DID NOT RAISE、`segment_posting` ×5、`transfer_bridge.accepted_amount`），全部指向他人 v541–v544 迁移与 `generated_schema.sql` 在途，与 B4 无关。
  - `service/sales`：`test_sales_order_header_discount.py` 7 条（`line['net_amount'] = p[0]` 上 NoneType）、`test_sales_order_defaults.py` / `test_sales_order_line_all.py` / `test_salesperson.py` 各自失败，基线相同。
  - `test_customer_invoice_guard.py` 的 `SRV-202612` vs `SRV-202611` 编号断言基线相同；反证：回退 `customer_invoice.yaml` 时该文件 2 条 line_no 用例转为 `LINE_OBJECT_UNDECLARED` 失败，证明声明确实生效。
  - `service/transfer` 9 条 `delivery_lines has no column named accepted_amount` + 1 条 org 匹配、`service/purchase` 1 条 `pc_approval` vs `deferred_approval_task`、`declaration/test_org_scope_declarations.py`（`ORG_SCOPE_UNDECLARED` 大面积），均与他人在途工作同源。