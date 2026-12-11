# 逆向与异常补偿加固：实施规格（P0-P2）

> 依据：2026-12-11 逆向/异常现状调研（`spec-reversal-platform-2026-11-06`、`spec-sales-return-order-2026-11-19` 已定决策之上）+ Oracle Fusion 基准。
> 本规格只做「补偿一次性 + 失败可见 + 留痕 + 期间边界」，不引入会计总账、不做审批流改造。
> 事实核验日期：2026-12-11；下文所有行号均为当日 HEAD。

## 0. 实现契约摘要（实现期只读本节）

> v2 修订（2026-12-11 审视后收敛）：迁移 3 → **1**（仅 `v505`）、新增业务字段 0、新增测试 7 → **6**。
> 编号占用：`v502` 已由 `a8e33b61` 提交；`v503`/`v504` 已被并发会话在途文件（`auto_menu_duplicate_cleanup`）占用 → 本规格顺延 `v505`；原规划的幂等键列、`dedupe_key` 列迁移取消。

| 项 | 最终口径 | 单一事实源 |
|---|---|---|
| 红冲唯一性 | `customer_invoices` / `deliveries`（receipt 视图的物理表）各 1 个 partial unique 索引；YAML 只写 `[reversal_of_*_id]`，`tenant_id` 由生成器前导补齐 | `meta/schemas/*.yaml` + `schema_generator.generate_create_index` |
| 退货建单幂等 | 复用 `task_idempotency`（`scope='http'`）；客户端 `Idempotency-Key` 优先，缺省按源单+日期+行指纹派生；**不建表、不加列** | `meta/core/idempotency.py` + `meta/core/task_idempotency.py` |
| 退货行阻断 | 库存流水按 `source_doc_type` + `source_line_id` 前缀判定，不再依赖 `remark` 文案 | `meta/services/sales_order_return_actions.py` |
| 重算失败/审计留痕 | 复用 `HuExceptionService.enqueue`（不新增函数）；`AuditLogger.log` 返回 False 时入队 | `hu_exception_service.py`、`action_executor.py:232` |
| 队列重试 | 新增 `gave_up` 终态（TEXT 无 CHECK，无 DDL）+ `HuExceptionRetryWorker`（上限 3 次） | `meta/services/hu_exception_retry_worker.py` |
| 采购发票守卫 | 逐字恢复 `2d0bb675` 的 3 个方法，参数走既有 `resolve_param` | `meta/services/vendor_invoice_match/validation.py`、`policies.py:41` |

硬约束：

1. **迁移只有 `v505`**（DDL：2 个唯一索引 + `hu_exceptions` 2 列）；不再新增迁移文件。
2. **不新增业务字段、不新增 `ErrorCode` 枚举**；规则码沿用字符串（`VI_PERIOD_CLOSED`、`IDEMPOTENCY_KEY_REUSED` 等）。
3. **不新建第二张去重表**（`idempotency.py` docstring 已定）；异常去重沿用 `enqueue` 现有维度 + 新增 `doc_type`/`doc_id` 列。
4. **不新增 `object_type`**：审计用真实存在的 `sales_order_line`，禁止造 `sales_order_return_line`。
5. 不触碰并发会话在途文件：`docs/specs/decision-hcm-fulfillment-boundary-2026-12-10.md`、`roadmap-hcm-2026-12-10.md`、`meta/tests/performance/baselines/*.json`、`meta/schemas/generated_schema.sql`（如需重生成，以生成器输出为准）。

## 1. 背景与问题（均已在 HEAD 复核）

1. **红冲可重复**：`customer_invoice.yaml:1079-1080` 的 `idx_customer_invoice_reversal_of` 非唯一；`receipt` 是 `deliveries` 的只读视图、无索引承载，物理列 `deliveries.reversal_of_id` 无唯一约束（`delivery.yaml` 仅声明 `uq_delivery_no`）。正确先例是 `vendor_invoice.yaml:1204-1208`（`partial + unique + condition`）。
2. **退货建单无幂等**：`sales_order.yaml:2486` 声明 `idempotent: false`；HTTP 动作唯一执行入口是 `POST /api/bo-action/<action_id>`（`meta/api/bo_action_api.py:197-223`），该层**不读请求头**；`action_runtime.idempotent` 全仓 147 处声明、**零执行期消费者**（`bo_action_registry.py:256` 仅输出 OpenAPI）；`idempotency.read_client_key/check_client_key` 生产零调用。
3. **撤消退货行只靠文案**：`_posted_by_disposition`（`sales_order_return_actions.py:655-700`）以 `remark LIKE 'return_disposition=%;so_line=<id>%'` 判定「已过账处置」，依赖 remark 格式；`_DISPOSITION_REMARK_PREFIX` 在 `:579`。
4. **重算失败静默**：`attendance_approval_service.py:668` → `approve_appeal` 重算失败无留痕；`HuExceptionService` 在该域零调用。
5. **审批零审计**：`attendance_approval_service.py` 全文 `audit` 零命中。
6. **采购发票守卫丢失**：`2d0bb675` 的实现写在单文件 `vendor_invoice_match_service.py`，拆包为 `vendor_invoice_match/` 时未迁移（现门面仅 8 行 re-export）；`test_vendor_invoice_posting_policy.py` 6 红 5 绿，`_validate_posting_window` 等在生产代码中不存在。
7. **队列只有进口**：`hu_exceptions`（v421）无消费者，`HuExceptionService.retry` 无调度、无终态，失败会永久 `pending`。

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

**YAML（唯一真源）**

```yaml
# meta/schemas/customer_invoice.yaml:1079-1080（替换旧非唯一索引）
- name: uq_customer_invoice_reversal_of
  fields: [reversal_of_invoice_id]
  unique: true
  type: partial
  condition: "reversal_of_invoice_id IS NOT NULL"
```

```yaml
# meta/schemas/delivery.yaml:696 indexes 段
# 注：receipt 是 deliveries 的只读视图（object_type: view），视图不承载索引；
# 其 reversal_of_receipt_id 的真实物理列即本列（实测 2026-12-11）
- fields: [reversal_of_id]
  type: partial
  unique: true
  condition: "reversal_of_id IS NOT NULL"
  name: uq_delivery_reversal_of
```

**生成口径**：`schema_generator.generate_create_index`（`:750-845`）对 `resolve_tenancy(...)=='tenant'` 的**唯一**索引自动前导 `tenant_id`（`:821-824`），实际 DDL 为：

```sql
CREATE UNIQUE INDEX IF NOT EXISTS uq_customer_invoice_reversal_of
  ON customer_invoices(tenant_id, reversal_of_invoice_id)
  WHERE reversal_of_invoice_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_reversal_of
  ON deliveries(tenant_id, reversal_of_id)
  WHERE reversal_of_id IS NOT NULL;
```

**`v505` 第一段（`meta/migrations/v505__reversal_unique_and_hu_exception_doc.py`）**

```python
def upgrade(conn):
    # ① 旧名索引与新唯一索引并存会留下两条索引，先删
    conn.execute('DROP INDEX IF EXISTS idx_customer_invoice_reversal_of')
    # ② 重复数据闸门：fail-loud，列出前 5 组（tenant_id + 值）
    for table, col in (('customer_invoices', 'reversal_of_invoice_id'),
                       ('deliveries', 'reversal_of_id')):
        dups = conn.execute(
            'SELECT tenant_id, {0}, COUNT(*) AS c FROM {1} '
            'WHERE {0} IS NOT NULL GROUP BY tenant_id, {0} '
            'HAVING c > 1 LIMIT 5'.format(col, table)).fetchall()
        if dups:
            raise RuntimeError('红冲重复数据未清理: {0} {1}'.format(table, dups))
    conn.execute(DDL_CUSTOMER_INVOICE)   # 与上方 SQL 逐字一致
    conn.execute(DDL_DELIVERY)
    _ensure_hu_exception_doc_columns(conn)  # 见 P1-1 与 §5
```

**验收（测试 #1 同时守三处同源）**：`PRAGMA index_list('customer_invoices')` 中目标索引 `unique=1`；`PRAGMA index_info(...)` 列序为 `tenant_id, reversal_of_invoice_id`；迁移内 DDL 字符串与 `generate_create_index(meta_obj)` 输出一致（对象从 schema 测试既有 registry 夹具取）。

### P0-2 退货建单幂等

**(a) HTTP 入口注入客户端键**：`meta/api/bo_action_api.py`，`params` 组装完成（`:197-211`）之后、`bo_action_registry.call`（`:223`）之前：

```python
from meta.core import idempotency as idem
if isinstance(params, dict) and idem.is_client_idempotency_enabled():
    try:
        client_key = idem.read_client_key(request.headers)
    except idem.IdempotencyKeyError as exc:
        return jsonify({'success': False, 'code': 'IDEMPOTENCY_KEY_INVALID',
                        'message': str(exc)}), 400
    if client_key:
        params['_idempotency_key'] = client_key
```

**(b) handler 内联（M1 的「显式包」分支，唯一消费者）**：`sales_order_return_actions.py` 新增 import `hashlib`、`from meta.core import idempotency as idem`、`from meta.core.task_idempotency import ensure_idempotency_table, run_idempotent`，并新增：

```python
def _derive_return_idem_key(order_id, return_date, specs):
    """内容指纹派生键：同源单 + 同日期 + 同行/数量/处置 → 同键。"""
    canonical = '|'.join(
        '%s:%s:%s' % (s.get('source_line_id'), s.get('qty'), s.get('disposition'))
        for s in sorted(specs, key=lambda s: str(s.get('source_line_id'))))
    digest = hashlib.sha1(canonical.encode('utf-8')).hexdigest()[:12]
    return idem.build_key('sales_return',
                          '%s.%s.%s' % (int(order_id), return_date or 'none', digest))
```

`create_sales_return_handler`（`:265`）重构：校验与取号保持在事务外（R-RC-8 不变），把 `with _transaction(ds):` 起的写入段整体移入闭包：

```python
client_key = (params or {}).get('_idempotency_key')
idem_key = client_key or _derive_return_idem_key(order_id, return_date, specs)
fingerprint = idem.fingerprint_payload(
    {'order_id': order_id, 'return_date': return_date, 'lines': specs})
ensure_idempotency_table(ds)

def _apply(_ds):
    with _transaction(_ds):          # 嵌套 → 加入 run_idempotent 的外层事务
        ...原有写入段，原样...
        return _ok(created, '退货订单已创建')

outcome = run_idempotent(
    ds, idem_key, lambda _ds: {'fingerprint': fingerprint, 'payload': _apply(_ds)},
    scope=idem.SCOPE_HTTP)
stored = outcome.get('result') or {}
if outcome.get('status') == 'duplicate':
    if stored.get('fingerprint') and stored['fingerprint'] != fingerprint:
        return _fail('幂等键已用于不同退货请求', idem.KEY_REUSED)
    payload = dict(stored.get('payload') or {})
    if isinstance(payload.get('data'), dict):
        payload['data']['already_applied'] = True
    return payload
return stored.get('payload') or _fail('退货创建失败', 'RET_CREATE_FAILED')
```

**语义**：

- 同 `Idempotency-Key` 重放 → 返回首次 `order_id/order_no/lines` + `already_applied=True`；
- 同键不同行/日期/数量 → `IDEMPOTENCY_KEY_REUSED`（与平台 409 词表同名）；
- 无客户端键 → 内容指纹派生键，重复点击不产生第二张退货单；
- 写入失败（`_ActionAbort` 或任何异常）→ `run_idempotent` 回滚，幂等键不落库，可安全重试；
- 事务：`DataSource.transaction()` 嵌套会加入外层（`datasource.py:383-399`），不会提前提交。

**(c) 声明**：`sales_order.yaml:2486` 的 `idempotent: false` → `true`（与行为对齐）。该字段当前无执行期消费者，见 §7 R1；真正保证在上面的 handler。

### P0-3 撤消退货行：精确阻断 + 留痕

**① 过滤谓词**：`_posted_by_disposition(ds, line_id)`（`:655`）只替换 WHERE：

```python
'WHERE x.source_doc_type = ? AND x.source_line_id LIKE ?'
[RETURN_SOURCE_DOC_TYPE, '%s:%%' % _int(line_id)]
```

- 原 disposition 解析、红冲子查询、返回结构**不动**；
- 依据：处置分录写入 `source_line_id='<line_id>:<index>'`（`:1014`）；红冲分录复制 `source_line_id`（`inventory_posting_service.py:295`），因此红冲仍被计入。

**② 事件键单点构造（M4）**：

```python
RETURN_DISPOSITION_EVENT = 'sales_order.return_disposition'

def _disposition_event_key(order_id):
    return '%s:%s:%s' % (RETURN_DISPOSITION_EVENT, int(order_id), uuid.uuid4().hex)
```

`:918-919` 改为 `event_key = params.get('event_key') or _disposition_event_key(order_id)`；删除散落字面量；`:1015` 保持 `'%s:%s' % (event_key, index)`。

**③ 审计（`object_type='sales_order_line'`）**：

```python
logger = AuditLogger(ds)
logger.set_user(user_id=params.get('user_id'),
                user_name=params.get('user_name') or 'system')
logged = logger.log('sales_order_line', line_id, 'cancel_return_line',
                    old_value={'status': before}, new_value={'status': 'cancelled'},
                    extra_data={'order_id': order_id, 'disposition': disposition,
                                'event_key': event_key})
if not logged:
    HuExceptionService(ds).enqueue(
        stage='audit', error_code='AUDIT_WRITE_FAILED',
        doc_type='sales_order', doc_id=order_id, line_id=line_id,
        payload={'action': 'cancel_return_line', 'disposition': disposition,
                 'event_key': event_key})
```

`AuditLogger.log` 失败只返回 False（内部不写 `AUDIT_WRITE_FAILED` 行），入队是唯一留痕点。

### P1-1 重算失败可见（复用 enqueue）

调用点：`approve_appeal`（`attendance_exception_appeal_service.py`，由 `attendance_approval_service.py:668` 调用）与 makeup 审批 handler。重算循环改为收集失败日期，不吞异常也不中断：

```python
failed = []
for day in dates:
    try:
        _recalc_one(ds, tenant_id, employee_id, day)
    except Exception as exc:  # noqa: BLE001 - 单日失败不中断，统一入队
        logger.warning('[attendance] 重算失败 %s: %s', day, exc)
        failed.append(day)
if failed:
    HuExceptionService(ds).enqueue(
        stage='attendance_recalc', error_code='ATTENDANCE_RECALC_FAILED',
        org_id=tenant_id, doc_type=doc_type, doc_id=doc_id,
        payload={'dates': failed}, severity='medium')
```

- `doc_type/doc_id`：appeal → `('attendance_exception_appeal', appeal_id)`；makeup → `('attendance_makeup_request', request_id)`。
- **去重缺口（本轮必须闭环）**：`enqueue` 现按 `(error_code, stage, hu_id, hu_txn_id)` 去重，HU 场景外 `doc_id` 只在 payload 里 → 不同单据会被合并成 1 行。`v505` 给 `hu_exceptions` 增列 `doc_type TEXT`/`doc_id INTEGER`，`enqueue` 去重 WHERE 增加 `COALESCE(doc_type,'')` 与 `COALESCE(doc_id,-1)`（同单据重复失败才合并）。
- 调用方若持有历史 `sqlite3.Connection`：用 `HuExceptionService.from_any(obj)`（有 `insert`/`query` 直接用；否则内部最小适配器），生产路径一律传 `DataSource`。

### P1-2 审批留痕

```python
logger = AuditLogger(ds)
logger.set_user(user_id=params.get('user_id'),
                user_name=params.get('user_name') or 'system')
if not logger.log('attendance_exception_appeal', appeal_id, 'approve',
                  old_value={'status': 'pending'}, new_value={'status': 'approved'},
                  extra_data={'dates': dates, 'recalc_failed': failed}):
    HuExceptionService(ds).enqueue(
        stage='audit', error_code='AUDIT_WRITE_FAILED',
        doc_type='attendance_exception_appeal', doc_id=appeal_id,
        payload={'action': 'approve'})
```

makeup 同构（`object_type='attendance_makeup_request'`，`action='approve'`）。有失败日期时**仍记审计**（`extra_data.recalc_failed`），是否阻断由 P1-1 队列决定。

### P2-1 恢复采购发票过账守卫（R-VI-55/56/57）

**常量与工具**（`meta/services/vendor_invoice_match/helpers.py`，逐字来自 `2d0bb675`）：

```python
DEFAULT_PERIOD_OPEN_MONTHS_BACK = 2
DEFAULT_POSTING_DATE_FORWARD_DAYS = 0

def _month_start_back(months):
    today = date.today()
    total = today.year * 12 + (today.month - 1) - max(int(months), 0)
    return '{0:04d}-{1:02d}-01'.format(total // 12, total % 12 + 1)

def _date_plus_days(days):
    return (date.today() + timedelta(days=max(int(days), 0))).strftime('%Y-%m-%d')
```

需补 `from datetime import date, timedelta`（若 helpers 未导入）。

**三个方法**放 `validation.py`（`ValidationMixin`），方法名/签名与 `2d0bb675` **完全一致**（红测试按名断言）：

- `_validate_supplier_invoice_no(self, header) -> None`
- `_validate_posting_window(self, date_value, header) -> None`
- `_validate_supplier_active(self, header) -> None`

函数体逐字照抄；`resolve_param` 已存在（`policies.py:41-64`，底层 `parameter_reader.read_parameter`），`_s/_int` 用 `helpers.py` 现有实现。

**接线 4 处**：

1. `lifecycle.py:84` submit：`_validate_return_credit_limit` 之后 → `self._validate_supplier_invoice_no(header)`。
2. `lifecycle.py:114-119` post 的 `precheck`：`_validate_exchange_rate` 之后依次 `_validate_supplier_invoice_no` → `_validate_posting_window(header.get('posting_date') or header.get('invoice_date'), header)` → `_validate_supplier_active`。
3. `adjustments.py:199` reverse：`VI_REVERSAL_DATE_INVALID` 判定之后 → `self._validate_posting_window(red_date, header)`。
4. 不新增参数、不加迁移（`v275` 已播种 3 个参数）；禁止按 `document_type` 写分支（R20/R21 lint）。

**验收**：`test_vendor_invoice_posting_policy.py` 6 红全绿，断言不放宽。

### P2-2 异常队列有界重试

**① `HuExceptionService` 增量**（`hu_exception_service.py`）：

- `enqueue` 落 `doc_type`/`doc_id` 两列（同时保留 payload 内同名字段，兼容历史行）；
- 去重 WHERE 增加 `COALESCE(doc_type,'') = COALESCE(?,'')`、`COALESCE(doc_id,-1) = COALESCE(?,-1)`；
- 新增 `give_up(exception_id, last_error=None) -> bool`：`status='gave_up'`、`resolved_at=now`、`resolved_by='retry-exhausted'`、`updated_at=now`；
- `retry` 语义保持（先置 `retrying` + `retry_count+1`，handler 失败仅记 `last_error`）；
- 新增 `from_any(obj)`（兼容 `sqlite3.Connection` 调用方）。

**② 新 worker** `meta/services/hu_exception_retry_worker.py`（对齐 `audit_retry_worker.py` 结构）：

```python
MAX_ATTEMPTS = 3
HANDLERS = {}                       # error_code -> handler(row)
def register_handler(error_code, handler): ...   # dict 写操作加锁

class HuExceptionRetryWorker:
    def start(self); def stop(self); def get_stats(self)

    def _scan_and_retry(self):
        rows = self._ds.query(
            'SELECT * FROM hu_exceptions WHERE status IN (?, ?) '
            'AND retry_count < ? ORDER BY id ASC LIMIT ?',
            ['pending', 'retrying', MAX_ATTEMPTS, self._batch_size])
        for row in rows:
            handler = HANDLERS.get(row['error_code'])
            if handler is None:                    # 未注册 → 不消耗重试次数
                self._stats['skipped'] += 1
                continue
            result = HuExceptionService(self._ds).retry(row['id'], handler)
            if result.get('ok'):
                self._stats['resolved'] += 1
            elif int(row['retry_count']) + 1 >= MAX_ATTEMPTS:
                HuExceptionService(self._ds).give_up(row['id'], result.get('error'))
                self._stats['gave_up'] += 1
            else:
                self._stats['failed'] += 1
```

- 开关：`HU_EXCEPTION_RETRY_ENABLED` 默认 `1`；`HU_EXCEPTION_RETRY_INTERVAL_SEC` 默认 60；`AUDIT_WRITE_FAILED` 不注册（由 `audit_retry_worker` 消费，避免双消费）。
- 启动接线：`app_builder.py:619-628` 审计 worker 之后同款 try/except；`server.py:702-711` 同步；`meta/tests/conftest.py:995` 增加 stop 清理。

**③ 状态机**：`pending → retrying → resolved | gave_up`；`PENDING_STATUSES` 保持 `('pending','retrying')`，`gave_up` 为 TEXT 新值（无 CHECK、无 DDL）。

### P2-3（可选）红冲对账巡检

保留：复用 `fulfillment_reconcile` 模式，仅 1 个只读 provider + 1 个测试；不加表、不加迁移。本轮若时间不足可跳过，不阻塞 P0/P1。

## 5. 迁移与兼容

| 编号 | 文件 | 内容 | 说明 |
|---|---|---|---|
| `v505` | `meta/migrations/v505__reversal_unique_and_hu_exception_doc.py` | ① 删旧索引 `idx_customer_invoice_reversal_of`；② 重复数据闸门（有重复即 raise，列出 `tenant_id` + 值）；③ 建 2 个 partial unique 索引；④ `hu_exceptions` 补 `doc_type`/`doc_id`（`PRAGMA table_info` 守卫、可空） | 唯一迁移 |

- `v502` 已提交；`v503`/`v504` 为并发会话在途文件（`auto_menu_duplicate_cleanup`），**不得复用**；本规格使用 `v505`。
- 兼容：新列可空；历史 `hu_exceptions` 行 `doc_type/doc_id` 为 NULL，去重按 `COALESCE` 退化为旧维度；`generated_schema.sql` 由生成器重生成，不手改。

## 6. 验收与守卫测试

| # | 文件 | 断言 |
|---|---|---|
| 1 | `meta/tests/services/test_reversal_unique_indexes.py` | YAML→DDL：`generate_create_index` 输出含 `(tenant_id, reversal_of_*_id)` + `WHERE ... IS NOT NULL`；插入第二条同源红冲 → `IntegrityError`；迁移 DDL 与生成器输出逐字一致 |
| 2 | `meta/tests/services/test_sales_order_return_idempotency.py` | 同参数两次（同 `Idempotency-Key`）→ 同一 `order_id` + `already_applied=True`；同键不同行 → `IDEMPOTENCY_KEY_REUSED`；无客户端键的重复点击 → 仍只有 1 张退货单；写入失败后键不落库（可重试） |
| 3 | `meta/tests/services/test_return_disposition_guard.py` | 已过账 `scrap/return_supplier` 行 → 撤销被拒；未过账行可撤销；撤销成功写 `audit_logs`（`object_type='sales_order_line'`） |
| 4 | `meta/tests/services/test_vendor_invoice_posting_policy.py`（已存在） | 6 红转绿：`VI_SUPPLIER_NO_REQUIRED` / `VI_PERIOD_CLOSED` / `VI_POSTING_DATE_INVALID`（含红冲日期越界）/ `VI_SUPPLIER_INACTIVE` |
| 5 | `meta/tests/services/test_hu_exception_retry_worker.py` | 总是失败的 handler → 3 次后 `gave_up`；成功 handler → `resolved`；未注册 handler → 不消耗重试次数 |
| 6 | `meta/tests/services/test_attendance_recalc_exception.py` | 重算失败 → 1 条 `ATTENDANCE_RECALC_FAILED`；不同单据 2 条不合并；审批成功写审计 |

运行：逐文件 `python d:\filework\test.py --file meta/tests/services/<name>.py`，最后 `--all` → `--failed` 复核（禁止 pytest）。

## 7. 风险与已接受的不一致

- **R1 元数据声明缺口**：`action_runtime.idempotent` 全仓 147 处声明、零执行期消费者。本轮 P0-2 采用「handler 显式包 `run_idempotent`」并把 `create_sales_return` 翻为 `true`；声明仍只是契约文档。后续二选一（另立任务）：补通用消费者，或从元模型下线该字段。
- **R2 迁移 fail-loud**：`v505` 遇重复红冲直接失败（列前 5 组）。不做「自动保留一条」——冲销重复是账务事实，必须人工裁决。
- **R3 恢复口径**：P2-1 逐字对照 `2d0bb675`，不顺手重构；若当前 `resolve_param` 与提交版语义有差，以当前控制参数先例为准并在提交说明里记录差异。
- **R4 队列消费者**：worker 默认启动但 handler 注册表初始为空 → 仅统计、不改状态；未注册错误码保持 `pending` 供人工处置，不虚增重试次数。
- **R5 多库**：`run_idempotent` 要求去重表与业务同库；BO 动作走应用库，故 handler 内调用 `ensure_idempotency_table(ds)`，不复用平台库的 `task_idempotency`。
- **R6 并发文件**：见 §0 第 5 条；提交前 `git status` 核对，只 add 本规格涉及文件。

## 8. 实施顺序

1. `v505` + 两个 YAML 索引 + 测试 #1（先锁数据唯一性）。
2. P0-2（API 注入 + handler 幂等 + `sales_order.yaml:2486` 翻转）+ 测试 #2。
3. P0-3（精确阻断 + 事件键构造函数 + 审计入队）+ 测试 #3。
4. P2-1（恢复 3 个守卫 + 4 处接线）→ 测试 #4 转绿。
5. P1-1/P1-2（attendance 域入队 + 审计）+ 测试 #6。
6. P2-2（`give_up` + worker + 启动接线）+ 测试 #5。
7. 全量 `--all` → `--failed`；`git status` 核对无并发文件后提交（主工作树需 `[pm-authorized]`）。