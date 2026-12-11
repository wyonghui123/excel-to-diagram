# 逆向与异常补偿加固：实施规格（P0-P2）

> 依据：2026-12-11 逆向/异常现状调研（`spec-reversal-platform-2026-11-06`、`spec-sales-return-order-2026-11-19` 已定决策之上）+ Oracle Fusion 基准。
> 本规格只做「补偿一次性 + 失败可见 + 留痕 + 期间边界」，不引入会计总账、不做审批流改造。
> 事实核验日期：2026-12-11；下文所有行号均为当日 HEAD。

## 0. 实现契约摘要（实现期只读本节）

| # | 交付物 | 落点 | 行为契约 |
|---|---|---|---|
| P0-1 | 红冲单唯一约束 | `meta/schemas/customer_invoice.yaml`、`receipt.yaml` + 迁移 `v502` | 对齐仓库既有口径 [`vendor_invoice.yaml#L1204-L1208`](file:///d:/filework/excel-to-diagram/meta/schemas/vendor_invoice.yaml#L1204)：`(tenant_id, reversal_of_*)` **partial unique**（`... IS NOT NULL`）；遇历史重复只登记 `REVERSAL_DUPLICATE_BACKLOG`，不自动删并；红字单缺原单引用 → `REVERSAL_SOURCE_REQUIRED` |
| P0-2 | 退货建单幂等 | `meta/schemas/sales_order.yaml` + [`create_sales_return_handler`](file:///d:/filework/excel-to-diagram/meta/services/sales_order_return_actions.py#L265) + 迁移 `v503` | 新增 `idempotency_key`（沿用 [`consignment_consumption.yaml#L195`](file:///d:/filework/excel-to-diagram/meta/schemas/consignment_consumption.yaml#L195) 命名）；partial unique `(tenant_id, idempotency_key)`（写法同 [`sales_order.yaml#L1976-L1980`](file:///d:/filework/excel-to-diagram/meta/schemas/sales_order.yaml#L1976)）；重复提交返回首单 `already_applied=True` |
| P0-3 | 撤消退货行：精确阻断 + 留痕 | [`cancel_return_handler`](file:///d:/filework/excel-to-diagram/meta/services/sales_order_return_actions.py#L1050) | 保留现有两条阻断（实收 `RET_LINE_RECEIVED`、已处置 `RET_LINE_ALREADY_DISPOSED`）；处置判定由 `remark LIKE` 改为 `source_doc_type='sales_order_return'` + `source_event_key` 精确匹配；撤销逐行写审计 `sales_order_return_line/cancel` |
| P1-1 | 重算失败可见 | `attendance_exception_appeal_service.approve_appeal` / `attendance_makeup_service.approve` | `recalculated = (failed == 0)`；`failed > 0` 时入 `hu_exceptions`（`ATTENDANCE_RECALC_FAILED`） |
| P1-2 | 审批留痕 | 申诉/补签/加班四个服务 | 状态迁移各写一条 `AuditLogger.log`，`action=submit/approve/reject/cancel/confirm/reverse` |
| P2-1 | 恢复丢失的采购发票过账守卫（R-VI-55/56/57） | `meta/services/vendor_invoice_match/lifecycle.py`（submit/post/reverse）+ `base.py` | 恢复 `_validate_posting_window` / `_validate_supplier_active` / 发票号必填；参数已由 `v275` 播种（`vi_period_open_months_back=2`、`vi_posting_date_forward_days=0`、`vi_require_supplier_invoice_no=1`）；规则码 `VI_SUPPLIER_NO_REQUIRED` / `VI_PERIOD_CLOSED` / `VI_POSTING_DATE_INVALID` / `VI_SUPPLIER_INACTIVE` 与既有测试逐条同名；既有测试 6 红 → 全绿。**无新迁移、不建 `accounting_period`** |
| P2-2 | 异常队列有界重试 | `hu_exception_service` + 迁移 `v504` + `HuExceptionRetryWorker` | `status: open/retrying/resolved/gave_up`，重试上限 3，超限 `gave_up` 待人工 |
| P2-3 | （可选）红冲对账巡检 | `fulfillment_reconcile` 只读检查项 | 红字单缺引用 / 一单多红字；只报告不写库 |
| G | 守卫测试 | `meta/tests/**` | 见 §6；只减不增与静态扫描型，进 `test.py --all` |

不变量（全阶段必须成立）：

1. 任何红冲/撤销入口重复调用不得产生第二张红字单或第二条库存分录（DB 约束兜底）。
2. 补偿失败不得以 `recalculated=True` / 空异常返回；失败必须可查询（错误码 / 队列行 / 审计行至少一种）。
3. 已关账或过账窗口外的日期不新增过账/红冲事实。
4. 不新增按单据类型写分支（`meta/tools/lint_metamodel.py:41-42` R20/R21 继续通过）。
5. 新增的错误码/规则码必须与已有测试断言同名，不得另起别名（避免「测试断言 A、代码抛 B」）。

## 1. 背景与问题（均已在 HEAD 复核）

| 现状 | 证据 |
|---|---|
| 发票红冲索引存在但**非唯一、且不含 `tenant_id`** | [`customer_invoice.yaml#L1079-L1080`](file:///d:/filework/excel-to-diagram/meta/schemas/customer_invoice.yaml#L1079)；生成物 `idx_customer_invoice_reversal_of ON customer_invoices(reversal_of_invoice_id)` |
| 采购发票已有正确口径（可复用） | [`vendor_invoice.yaml#L1204-L1208`](file:///d:/filework/excel-to-diagram/meta/schemas/vendor_invoice.yaml#L1204)：`uq_vendor_invoice_reversal (tenant_id, reversal_of_invoice_id) WHERE ... IS NOT NULL` |
| 收货红冲无任何索引 | `receipt.yaml` 未声明 `indexes:` 段，仅字段级 `unique: true` 两处（`:169`、`:181`）；`reversal_of_receipt_id` 定义在 `:666`，且「`document_category='red'` 时必填」只写在 `:671` 的 `description` 里，无校验实现 |
| 销售退货建单无幂等键 | [`create_sales_return_handler`](file:///d:/filework/excel-to-diagram/meta/services/sales_order_return_actions.py#L265)；退货单即 `sales_orders` 上 `document_category='return'`（[`sales_order.yaml#L2126-L2128`](file:///d:/filework/excel-to-diagram/meta/schemas/sales_order.yaml#L2126)），无独立退货 schema |
| 撤消退货行**已有**两条阻断，但无审计、判定靠 remark 模糊匹配 | `:1087`（已实收）、`:1093-L1097`（已处置）；`_posted_by_disposition`（`:662`）用 `remark LIKE '%...;so_line=<id>'` 全表扫描 |
| 重算失败被报成功 | [`attendance_exception_appeal_service.py#L215-L224`](file:///d:/filework/excel-to-diagram/meta/services/attendance_exception_appeal_service.py#L215) |
| 审批无审计 | 申诉/补签/加班服务内无 audit 调用（仅日结果 emit） |
| 采购发票过账守卫**文档标「已实施」、HEAD 代码却不存在**（丢失/回归） | [`spec-vendor-invoice-object-model-2026-11-11.md:2269-L2271`](file:///d:/filework/excel-to-diagram/docs/specs/spec-vendor-invoice-object-model-2026-11-11.md#L2269) 标注 2026-11-15 W12 已实施；`git log -S_validate_posting_window` 仅命中 `2d0bb675`；HEAD `meta/services/**` 无 `_validate_posting_window` / `_validate_supplier_active` / `VI_SUPPLIER_NO_REQUIRED`；`v275` 参数迁移与 `meta/tests/services/test_vendor_invoice_posting_policy.py`（6 红 5 绿，绿的恰是宽松分支）仍在 |
| 期间语义已有域内先例，但无统一入口 | `APPEAL_PERIOD_CLOSED`（`attendance_exception_appeal_service.py:101`）、`PAYROLL_PERIOD_CLOSED`（`attendance_daily_result_calculator.py:131`）、`CONSIGN_PERIOD_CLOSED`（`consignment_settlement_service.py:39`） |
| 异常队列无消费者/无上限/无 dedupe | `hu_exceptions` 建于 [`v421`](file:///d:/filework/excel-to-diagram/meta/migrations/v421__hu_ssot_hardening.py#L31)，有 `retry_count`/`last_error`/`status`，索引仅 code_status/hu_id/hu_txn_id |
| 错误码枚举无逆向/退货/期间项 | [`error_codes.py#L12`](file:///d:/filework/excel-to-diagram/meta/core/error_codes.py#L12) 为 `class ErrorCode(str, Enum)`；`REVERSAL_*` / `RETURN_*` / `VI_PERIOD_CLOSED` 均不存在 |

## 2. 目标与非目标

**目标**：把「补偿一次性、失败可见、留痕、期间边界」四件事变成可执行约束，并配守卫测试。

**非目标（本轮不做）**：
- 会计总账/红字分录（`accounting_event`）—— 独立议题，`v236` 已明示暂缓；
- 全平台 `accounting_period` 对象（建表 + 开关 + 6 处接线）—— 降为 P2-4，见 §7；
- 审批流引擎与审批超时升级（Fusion 现有调研文档亦未覆盖）；
- 退货业务语义重构（退货继续走正向新事实，不进 `ReversalOrchestrator`，见 `spec-reversal-platform` §2.2）；
- `task_exception` 的 P2 自动开案/SLA（另立规格）。

## 3. Fusion 基准（采纳/拒绝）

来源：`docs/specs/research-fusion-*`、`research-oracle-fusion-vs-workday-hcm-*`、`research-crm-fusion-*`（章节号见括注）。**Fusion 侧 AR 关账期细节、冲销原因码必填、审批超时升级在现有文档中未覆盖，不得作为对齐依据。**

| Fusion 做法 | 出处 | 我方裁决 |
|---|---|---|
| 不原地 reverse，只 Void / Credit Memo / Adjustment；改价走 Credit and Rebill | [`billing-deep-dive`](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-billing-deep-dive-2026-11-09.md#L12) L12-L18、§2.2 | 保持现状（红字单 + 退货正向）；撤消退货行原地改状态属反例 → P0-3 补精确阻断与审计 |
| 幂等键 = `hash(source_type\|source_doc_type\|source_doc_id\|source_line_id\|serial_no)`，唯一索引由 DB 保证，重复候选「合并或拒绝，不静默通过」 | [`asset-handoff`](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-asset-handoff-2026-11-22.md#L272) §7.3、L183 | **采纳** → P0-1 / P0-2（P0-2 缺省键由源单+行+日期派生，见 §4） |
| 期间关闭不可逆：一旦关闭，本期不能再补事务 | [`asset-management`](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-asset-management-2026-11-22.md#L21) §1 第 10 条 | **部分采纳** → P2-1 先落「过账日期窗口」；对象化期间锁推迟 P2-4 |
| 状态与审批状态是两套字段；Hold 挂起期间不生成交易 | [`contracts`](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-contracts-2026-12-03.md#L152) L152、L318 | **采纳** → P2-2：队列状态独立于业务状态 |
| 重试必须有边界：Oracle resubmit ≤10、F&O/Workday 3 次、SAP/Azure 走 DLQ；无 exactly-once | [`integration`](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-integration-2026-11-15.md#L382) 要点 5/12、结论 2、对照表 L371 | **采纳** → P2-2：3 次 + `gave_up` 死信态 |
| 跨系统一致性 = 暂存 + 幂等 + 对账三件套 | [`wms-deep-dive`](file:///d:/filework/excel-to-diagram/docs/specs/research-fusion-wms-deep-dive-2026-11-23.md#L265) §9 结论 1 | **采纳** → P2-3 沿用 `fulfillment_reconcile` 模式 |
| 实时错误给调用方错误码、批量错误落接口行人工 resubmit | integration §失败模型 | 与 `ErrorCode` + `hu_exceptions` 方向一致，补状态与去重即可 |
| 主数据有效性前置校验（供应商/客户停用则拒单） | contracts §主数据 | **采纳** → P2-1 一并落地 `VI_SUPPLIER_INACTIVE`（既有红测试断言） |

## 4. 详细设计

### P0-1 红冲单唯一约束

**schema 改动**（直接复制 `vendor_invoice` 既有口径，不新造写法）

```yaml
# customer_invoice.yaml：替换 L1079 的非唯一索引
- fields: [tenant_id, reversal_of_invoice_id]
  unique: true
  type: partial
  condition: "reversal_of_invoice_id IS NOT NULL"
  name: uq_customer_invoice_reversal_of

# receipt.yaml：新增 indexes 段（当前无）
indexes:
  - fields: [tenant_id, reversal_of_receipt_id]
    unique: true
    type: partial
    condition: "reversal_of_receipt_id IS NOT NULL"
    name: uq_receipt_reversal_of
```

**迁移 `v502__reversal_unique_indexes.py`**
- `_do_upgrade`：先 `SELECT tenant_id, reversal_of_invoice_id, COUNT(*) ... GROUP BY 1,2 HAVING COUNT(*)>1`（receipt 同构）；
  - 无重复 → `CREATE UNIQUE INDEX IF NOT EXISTS`；
  - 有重复 → **不建索引**，打印重复明细（id 列表）并写 `hu_exceptions(error_code='REVERSAL_DUPLICATE_BACKLOG', status='open')`，迁移继续成功（显式告警，不静默）；
- `_do_downgrade`：`DROP INDEX IF EXISTS`；
- `verify`：`PRAGMA index_list(<table>)` 中存在且 `unique=1`。

**服务层**：DB 抛 `sqlite3.IntegrityError` 时由 [`reversal_orchestrator`](file:///d:/filework/excel-to-diagram/meta/core/reversal_orchestrator.py) 的 `to_domain_error` 兜底映射为规则码 `REVERSAL_ALREADY_APPLIED`（HTTP 409）；`receipt/cancel_reverse_mixin._post_reversal`、`customer_invoice/lifecycle_mixin.reverse` 只在未走编排器时各自补一层，不重复实现。
- `error_codes.py` 新增 `REVERSAL_ALREADY_APPLIED`（仅边界映射用；服务内继续用规则码字符串，符合现有 `_fail(..., code)` 风格）。
- 补「红字单必须指向原单」：`document_category='red'` 且 `reversal_of_receipt_id IS NULL` → 规则码 `REVERSAL_SOURCE_REQUIRED`（`receipt.yaml:671` 目前只有描述、无约束）；发票侧 `reversal_of_invoice_id` 同构。

### P0-2 退货建单幂等

**schema**：`meta/schemas/sales_order.yaml` 新增字段（退货单与正向单同表）：

```yaml
- id: idempotency_key
  name: 幂等键
  type: string
  db_column: idempotency_key
  required: false
  max_length: 120
  description: 建单幂等键（仅退货建单写入；重复提交返回既有单）
```

索引（追加到 `sales_order.yaml` 既有 `indexes:`，与 `uidx_sales_order_source_no` 同构）：

```yaml
- fields: [tenant_id, idempotency_key]
  unique: true
  type: partial
  condition: "idempotency_key IS NOT NULL"
  name: uidx_sales_order_idem
```

**服务**（`create_sales_return_handler`）：
- 入参 `idempotency_key: str | None`；
- 缺省时**服务端派生**（不信任客户端 uuid）：`sha1(f"{tenant_id}|{source_order_id}|{return_date}|" + canonical_lines)`，`canonical_lines` = 按 `source_line_id` 排序的 `(source_line_id, qty, price_override)` 三元组串；超 120 字符取前 120；
- 建单前 `SELECT id FROM sales_orders WHERE tenant_id=? AND idempotency_key=?`：命中 → 返回首单 `{order_id, already_applied: True, created: 0}`；
- 并发竞态：捕获 `IntegrityError` → 回查并以同样结构返回首单；
- `already_applied=True` 时**不得**再生成计划行/占用授权。
- 验收：同参数并发两次 → 1 张 RE 单、`sales_order_lines` 行数不变、库存零变化。

### P0-3 撤消退货行：精确阻断 + 留痕

`cancel_return_handler`（`:1050`）：

1. 现有阻断**保留不动**：`_line_quantities().received > 0` → `RET_LINE_RECEIVED`；`_posted_by_disposition()` 任一处置量 > 0 → `RET_LINE_ALREADY_DISPOSED`。
2. **精确化**：`_posted_by_disposition` 的取证从
   `WHERE x.remark LIKE '%return_disposition=%;so_line=<id>'`（全表扫描、依赖文案）
   改为
   `WHERE x.source_doc_type = 'sales_order_return' AND x.source_event_key LIKE 'sales_order.return_disposition:<order_id>:%'` 再按 `remark` 归组（`RETURN_SOURCE_DOC_TYPE` 常量在 `:538`，event_key 形态在 `:918-L919`、分录键 `:1015`）；无匹配时 fail-open 到旧 remark 判定一版，避免历史数据漏判（是否下线旧路径登记到 §7）。
3. 撤销成功逐行写审计：
   `AuditLogger.log(object_type='sales_order_return_line', object_id=line_id, action='cancel', old_value={'status':..., 'qty_authorized':...}, new_value={'status':'closed','qty_authorized':0})`。
4. 审计写失败**不回滚业务**：`try/except` → `hu_exceptions(error_code='AUDIT_WRITE_FAILED')`（沿用 `audit_retry_worker` 口径）。
5. 不补 `doc_flow` 边（该链路无编排边，登记在 §7 风险）。

### P1-1 重算失败可见（同前）

`approve_appeal` / `approve_makeup`：

```python
recalc = recalculate_range(conn, tenant_id, employee_id, work_date, work_date)
failed = list(recalc.get('failed') or [])
if failed:
    enqueue_hu_exception(conn, tenant_id, error_code='ATTENDANCE_RECALC_FAILED',
                         severity='medium', payload={'dates': failed, 'appeal_id': appeal_id})
return {..., 'recalculated': not failed,
        'recalc': {'processed': recalc.get('processed'), 'failed': failed}}
```

- 审批本身已提交（HTTP 200 不变），失败以 `recalculated=False` + 队列行暴露；
- 日结果计算器保持「只收集」，不改其抛错语义；
- 守卫用例构造 `failed=['2026-12-01']`，断言 `recalculated is False` 且存在 `hu_exceptions` 行。

### P1-2 审批留痕（同前）

- 统一用 [`AuditLogger`](file:///d:/filework/excel-to-diagram/meta/core/action_executor.py#L232)，`audit_ds` 走 `resolve_audit_data_source`；
- 覆盖：`attendance_exception_appeal`（submit/approve/reject/cancel）、`attendance_makeup_request`（同上）、`overtime_record`（confirm/reverse）；
- `old_value/new_value` 只放状态与关键数量（不落个人信息）；
- 审计失败入队不阻塞业务（同 P0-3 第 4 条）。

### P2-1 恢复采购发票过账守卫（R-VI-55/56/57）

**性质：恢复，不是新增。** 规则 R-VI-55/56/57 在 [`spec-vendor-invoice-object-model-2026-11-11.md:2269-L2271`](file:///d:/filework/excel-to-diagram/docs/specs/spec-vendor-invoice-object-model-2026-11-11.md#L2269) 已登记「2026-11-15 W12 已实施」，`_validate_posting_window` 曾随 `2d0bb675` 落地，但 HEAD 代码中已消失；测试与参数迁移仍在。

**缺失清单（HEAD 实证）**：`_validate_posting_window`、`_validate_supplier_active`、`VI_SUPPLIER_NO_REQUIRED` 在 `meta/services/**` 全部无命中；`meta/tests/services/test_vendor_invoice_posting_policy.py` 6 红 5 绿（绿的恰是「放宽/放行」分支）。

**既有测试断言（必须逐条同名，不得另起别名）**：

| 用例 | 期望规则码 | 当前结果 |
|---|---|---|
| `test_submit_requires_supplier_invoice_no` | `VI_SUPPLIER_NO_REQUIRED` | DID NOT RAISE |
| `test_post_requires_supplier_invoice_no` | `VI_SUPPLIER_NO_REQUIRED` | DID NOT RAISE |
| `test_post_rejects_invoice_date_before_window` | `VI_PERIOD_CLOSED` | DID NOT RAISE |
| `test_post_rejects_future_posting_date` | `VI_POSTING_DATE_INVALID` | DID NOT RAISE |
| `test_reverse_red_date_outside_window_rejected` | `VI_POSTING_DATE_INVALID` | 抛 `REVERSAL_FAILED` |
| `test_post_rejects_inactive_supplier` | `VI_SUPPLIER_INACTIVE` | DID NOT RAISE |

**恢复口径（按原规格，不重新设计）**：
1. `_validate_posting_window(posting_date, org_id, document_type)`：窗口 = `[当前月 − vi_period_open_months_back, 系统日 + vi_posting_date_forward_days]`，下界 → `VI_PERIOD_CLOSED`、上界 → `VI_POSTING_DATE_INVALID`；参数维度 org + document_type，缺省回落全局值（`v275` 已播种：`2` / `0`）。
2. `post` 校验 `posting_date`（缺省取 `invoice_date`）；`reverse` 校验红字日期，**且必须在进编排器之前**（否则被包成 `REVERSAL_FAILED`，即当前失败形态）。
3. `submit`/`post` 校验供应商发票号：空号 → `VI_SUPPLIER_NO_REQUIRED`；`vi_require_supplier_invoice_no=0` 时跳过；红字/调整派生单（`reversal_of_invoice_id` / `adjustment_of_invoice_id` 非空）豁免。
4. `_validate_supplier_active`：`supplier_account_id → vendor_accounts.relation_id → party_relations.status`，非 `active` → `VI_SUPPLIER_INACTIVE`；查询异常 fail-open（原规格明确）。
5. 红线：新增规则码必须与上表完全一致；参数名沿用 `v275`，不新造控制参数；**不需要新迁移**。
6. 收集范围：该目录为 `meta/tests/services/`，当前 `--all` 未报红，实施第一步先确认 `test.py --all` 的收集范围；若不收集，只在本规格登记原因，不改 `test.py` 逻辑。
7. 其它域（收货/发运/库存调整）**不在本轮接线**；通用 `assert_posting_date_allowed` 抽取消，推迟 P2-4。

### P2-2 异常队列有界重试

**迁移 `v504__hu_exceptions_dedupe_and_retry.py`**：
- `ALTER TABLE hu_exceptions ADD COLUMN dedupe_key TEXT`（`resolved_by` 已存在，不重复加）；
- 唯一索引 `uq_hu_exceptions_dedupe (tenant_id, dedupe_key)`（`dedupe_key` 可空，NULL 不冲突）；
- `status` 收敛为 `open/retrying/resolved/gave_up`，存量 `pending` → `open`。

**`HuExceptionRetryWorker`**（仿 `audit_retry_worker.py`）：
- 60s 周期；取 `status IN ('open','retrying') AND retry_count < 3`，调注册的 handler；
- 成功 → `resolved`；失败 → `retry_count+1`，`==3` 置 `gave_up` 并写 `last_error`；
- `enqueue()` 用 `INSERT ... ON CONFLICT(tenant_id, dedupe_key) DO UPDATE SET retry_count=retry_count`，替代「先查后插」；
- 生命周期与 audit worker 一致在 `meta/api/wiring.py` 注册；`HU_EXCEPTION_WORKER=off` 可关。

### P2-3（可选）红冲对账巡检

在 `fulfillment_reconcile` 检查项加 2 条只读检查：红字单缺 `reversal_of_*` 引用或引用行状态非 `posted`；`reversal_of_*` 指向的单据存在两张以上红字单。只输出报告，不写库。

## 5. 迁移与兼容

| 迁移 | 内容 | 幂等 | 回滚 |
|---|---|---|---|
| `v502` | 红冲唯一索引（2 表）+ 重复数据登记 | `IF NOT EXISTS`；重复只登记不改数 | `DROP INDEX` |
| `v503` | `sales_orders.idempotency_key` + partial unique | `ADD COLUMN` 前查 `PRAGMA table_info` | `DROP INDEX`（列保留） |
| `v504` | `hu_exceptions.dedupe_key` + 唯一索引 + 状态收敛 | `IF NOT EXISTS`；`UPDATE ... WHERE status='pending'` | 删索引/保留列 |

编号依据：HEAD 现有最大迁移为 `v501__hcm_menu_structure.py`（`v500` 为 HCM 申诉权限），故顺延 `v502-v504`。**schema 变更后由既有生成器输出 `generated_schema.sql` / `.schema_version.json`，不手改**（该文件可能被并发会话占用，冲突时以生成器输出为准）。P2-1 为代码恢复，**不需要新迁移**（`v275` 已播种参数）。

## 6. 验收与守卫测试

| 用例 | 文件（新建/既有） | 断言 |
|---|---|---|
| 红冲索引存在且唯一 | 新建 `meta/tests/architecture/test_reversal_idempotency_guard.py` | 全量 schema 中 `reversal_of_*` 字段所在表必须有 `(tenant_id, reversal_of_*)` unique 索引；`ReversalOrchestrator` 不新增按类型分支 |
| 重复红冲被拒 | 新建 `meta/tests/service/test_reversal_duplicate_index.py` | 第二次直插/服务调用 → `REVERSAL_ALREADY_APPLIED`，红字单数量不变；`document_category='red'` 且无原单引用 → `REVERSAL_SOURCE_REQUIRED` |
| 退货重复提交 | 新建 `meta/tests/service/test_sales_return_idempotency.py` | 同参数两次 → 1 张单、`already_applied=True`、计划行不变 |
| 撤销精确阻断 + 审计 | 新建 `meta/tests/service/test_sales_return_cancel_audit.py` | 有库存事实 → `RET_LINE_ALREADY_DISPOSED`；无 → 状态 closed + 1 条 `sales_order_return_line/cancel` audit |
| 重算失败可见 | 新建 `meta/tests/service/test_attendance_recalc_failure.py` | `recalculated is False` + `hu_exceptions` 行存在 + 审批状态仍 APPROVED |
| 审批留痕 | 新建 `meta/tests/service/test_attendance_approval_audit.py` | 四动作各 1 条 audit 行，`action`/`old_value` 正确 |
| 过账窗口/供应商启用 | 既有 `meta/tests/services/test_vendor_invoice_posting_policy.py` | 6 红 → 全绿（规则码逐条同名） |
| 队列有界重试 | 新建 `meta/tests/service/test_hu_exception_worker.py` | 3 次失败 → `gave_up`；同 dedupe_key 并发只 1 行 |

回归门：`python d:\filework\test.py --file <上述文件>` 全绿 + `python d:\filework\test.py --all` 后 `--failed` 确认；`ruff --select E9,F`。

## 7. 风险与已接受的不一致

- **唯一索引可能挡住历史脏数据**：迁移遇重复只登记不建索引 → 该环境下 P0-1 不生效，需运维修数后重跑（显式告警，不静默通过）。
- **P2-1 只覆盖采购发票**：其它域的过账日期窗口仍为空；`assert_posting_date_allowed` 抽取消，接线留 P2-4。
- **P2-1 是恢复丢失实现，需先比对原提交**：`git show 2d0bb675` 取回 `_validate_posting_window` / `_validate_supplier_active` 原实现与调用点，避免重新设计出与既有测试不同名的规则码；恢复前确认无人正在改写 `vendor_invoice_match`（当前 `git status` 干净）。
- **P2-1 测试目录收集未确认**：`meta/tests/services/` 当前不在 `--all` 红名单内，实施前需确认；若确实未收集，登记原因并在收紧收集范围后一次性转绿。
- **撤消退货行不补 `doc_flow` 边**：该链路本无编排边，本轮只补精确阻断 + 审计；彻底一致需等退货处置统一进编排（非目标）。
- **`_posted_by_disposition` 新旧判定并存一版**：精确键路径上线后先保留 remark 兜底一版，下一轮删除（避免历史数据漏判）。
- **审计写失败只入队**：与 `audit_retry_worker` 现状一致，`gave_up` 后需人工。
- **P2-4（后续）**：全平台 `accounting_period` 对象 + `ACCOUNTING_PERIOD_ENFORCE` 开关 + 6 处接线；本轮只留通用校验函数。

## 8. 实施顺序

1. P0-1（`v502` + 守卫/重复用例）
2. P0-2（schema + `v503` + 幂等用例）
3. P0-3（纯服务改造 + 审计用例）
4. P1-1 → P1-2（同一提交，两个服务 + 用例）
5. P2-1（按 `2d0bb675` 恢复 R-VI-55/56/57，先转绿既有 6 红；无迁移）
6. P2-2（`v504` + worker + 用例）；P2-3 可选
7. 守卫用例与 `lint_metamodel` 回归；`docs/specs/INDEX.md` 由 hook 生成，不手改