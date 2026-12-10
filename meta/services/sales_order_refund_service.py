# -*- coding: utf-8 -*-
"""T18 退款 L1 契约：退款请求 API + 结果事件 + 三方对账（spec v39 §6.6.9）。

口径（唯一真源在 L1 支付域）:
  · OMS 侧 `refund_status` 一律**读时派生**，不新增列、不建退款事件账本；
  · 事实来源只有两份：L1 贷项（credit_note / credit_line）与退款执行
    （refund_execution），通过 `source_document_type='sales_order_line'` +
    `source_document_id=<退货行 id>` 关联；
  · OMS 禁写支付状态 / 退款金额；L1 禁回写退货行金额；
  · 请求金额 ≤ 授权量 × 授权时单价快照（`qty_authorized * unit_price`）；
  · `replacement_action=replace` 或 `credit_action=no_credit` ⇒ 不发退款请求；
  · 结果事件 credit.posted / refund.succeeded / refund.failed 幂等消费，
    只用于失效读缓存；
  · 三方日对账：退货行应退 = L1 已过账贷项 = L1 成功退款（容差 0.01），
    差异进 ops 告警视图（system_alert_log），不落业务表。

L1 集成通过 hook `refund.l1_port` 注入端口实现；测试 monkeypatch
`get_refund_port` 注入假实现。
"""

import logging
import time
from datetime import date as _date
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional

from meta.core.tenant_context import current_tenant_id

logger = logging.getLogger(__name__)

# ── 行级 / 抬头退款状态 ──
STATUS_NONE = 'none'
STATUS_PENDING = 'pending'
STATUS_PARTIAL = 'partial'
STATUS_REFUNDED = 'refunded'
STATUS_REJECTED = 'rejected'
REFUND_STATUSES = (
    STATUS_NONE, STATUS_PENDING, STATUS_PARTIAL, STATUS_REFUNDED, STATUS_REJECTED,
)

#: 退货 / 换货单都属于可退款单据类别（换货走 replace 时不发退款）
RETURN_CATEGORIES = ('return', 'exchange')

CREDIT_STATUS_DRAFT = 'draft'
CREDIT_STATUS_POSTED = 'posted'
CREDIT_STATUS_VOID = 'void'
REFUND_STATUS_SUCCEEDED = 'succeeded'
REFUND_STATUS_FAILED = 'failed'
REFUND_STATUS_PROCESSING = ('requested', 'processing')

#: 金额容差（spec §6.6.9：0.01 / 币种）
TOLERANCE = Decimal('0.01')
CACHE_TTL_SECONDS = 60
CONSUMER_APP = 'sales_order_refund'
RETRY_GRACE_DAYS = 3
HOOK_NAME = 'refund.l1_port'

EVENT_CREDIT_POSTED = 'credit.posted'
EVENT_REFUND_SUCCEEDED = 'refund.succeeded'
EVENT_REFUND_FAILED = 'refund.failed'
REFUND_EVENT_TYPES = (
    EVENT_CREDIT_POSTED, EVENT_REFUND_SUCCEEDED, EVENT_REFUND_FAILED,
)

# ── 60s 只读缓存：(tenant_id, order_id) -> (expires_at, payload) ──
_CACHE: Dict[Any, Any] = {}


def _dec(value: Any) -> Decimal:
    if value is None or value == '':
        return Decimal('0')
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal('0')


def _ok(data: Any, message: str) -> Dict[str, Any]:
    return {'success': True, 'data': data, 'message': message}


def _fail(message: str, code: str) -> Dict[str, Any]:
    return {'success': False, 'data': None, 'message': message, 'code': code}


def _tenant() -> int:
    try:
        return int(current_tenant_id())
    except Exception:  # noqa: BLE001 - 无请求上下文时回落平台租户
        return 1


def _get_data_source():
    """当期数据源（测试通过 monkeypatch 本函数注入替身）。"""
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def get_refund_port():
    """解析 L1 退款端口（生产由 L1 集成注册 hook；测试注入替身）。"""
    try:
        from meta.core.hook_registry import get_hook
        return get_hook(HOOK_NAME)
    except Exception:  # noqa: BLE001 - 未接入 L1 时降级
        return None


# ─────────────────────────────────────────────────────────────────────────────
# 纯函数：行级 / 抬头状态派生
# ─────────────────────────────────────────────────────────────────────────────

def derive_line_status(*, expected: Any, credited: Any, refunded: Any,
                       has_draft: bool = False, has_execution: bool = False,
                       failed_final: bool = False,
                       refund_required: bool = True) -> str:
    """按 §6.6.9 行级映射派生单个退货行的退款状态。

    expected  应退金额（授权量折算）
    credited  已过账贷项金额
    refunded  成功退款金额
    refund_required  False 时（credit_only）贷项过账即视为完成
    failed_final  L1 标记整笔失败且不可重试
    """
    expected = _dec(expected)
    credited = _dec(credited)
    refunded = _dec(refunded)

    if expected <= TOLERANCE:
        return STATUS_NONE
    if failed_final and refunded < credited - TOLERANCE:
        return STATUS_REJECTED
    if credited <= TOLERANCE and not has_draft and not has_execution:
        return STATUS_NONE
    if not refund_required:
        return STATUS_REFUNDED if credited >= expected - TOLERANCE else STATUS_PENDING
    if credited <= TOLERANCE:
        return STATUS_PENDING
    if refunded >= credited - TOLERANCE:
        return STATUS_REFUNDED
    if refunded > TOLERANCE:
        return STATUS_PARTIAL
    return STATUS_PENDING


def derive_refund_status(line_statuses: Iterable[str]) -> str:
    """抬头聚合：全 none→none；全 refunded→refunded；全 rejected→rejected；
    任一 partial→partial；其余→pending（§6.6.9）。"""
    statuses = list(line_statuses)
    if not statuses:
        return STATUS_NONE
    unique = set(statuses)
    if unique == {STATUS_NONE}:
        return STATUS_NONE
    if unique == {STATUS_REFUNDED}:
        return STATUS_REFUNDED
    if unique == {STATUS_REJECTED}:
        return STATUS_REJECTED
    if STATUS_PARTIAL in unique:
        return STATUS_PARTIAL
    return STATUS_PENDING


def _expected_amount(line: Dict[str, Any]) -> Decimal:
    """应退金额 = |行金额| × (授权量 / 行数量)；授权量为空表示全量授权。"""
    gross = abs(_dec(line.get('gross_amount')))
    qty = _dec(line.get('qty'))
    authorized = line.get('qty_authorized')
    if authorized is None:
        return gross
    authorized = _dec(authorized)
    if authorized <= 0:
        return Decimal('0')
    if qty > 0 and authorized < qty:
        return (gross * authorized / qty).quantize(Decimal('0.01'))
    return gross


# ─────────────────────────────────────────────────────────────────────────────
# 缓存
# ─────────────────────────────────────────────────────────────────────────────

def _cache_key(tenant_id: Any, order_id: Any):
    return (int(tenant_id or 0), int(order_id))


def _cache_get(key):
    item = _CACHE.get(key)
    if not item:
        return None
    expires_at, payload = item
    if time.time() >= expires_at:
        _CACHE.pop(key, None)
        return None
    return payload


def _cache_put(key, payload, ttl: int = CACHE_TTL_SECONDS) -> None:
    _CACHE[key] = (time.time() + ttl, payload)


def invalidate_refund_cache(return_order_id: Any = None,
                            tenant_id: Any = None) -> None:
    """结果事件 / 新退款请求后失效缓存；未给订单号则全量清空。"""
    if return_order_id in (None, '', 0):
        _CACHE.clear()
        return
    for key in list(_CACHE):
        if key[1] == int(return_order_id):
            if tenant_id in (None, '') or key[0] == int(tenant_id):
                _CACHE.pop(key, None)


def reset_cache() -> None:
    """测试入口：清空读缓存。"""
    _CACHE.clear()


# ─────────────────────────────────────────────────────────────────────────────
# 数据读取
# ─────────────────────────────────────────────────────────────────────────────

def tenant_condition(table: str, ds, tenant_id: Any,
                   prefix: str = '') -> tuple:
    try:
        from meta.core.tenant_sql_guard import tenant_condition
        return tenant_condition(table, ds, tenant_id, prefix)
    except Exception:  # noqa: BLE001 - 未治理的测试库
        return '', []


def _load_return_order(ds, order_id: Any, tenant_id: Any) -> Optional[Dict]:
    cond, params = tenant_condition('sales_orders', ds, tenant_id, 'o.')
    where = ' AND ' + cond if cond else ''
    rows = ds.query(
        'SELECT o.*, t.document_category AS document_category '
        'FROM sales_orders o '
        'LEFT JOIN type_definitions t ON t.id = o.document_type_id '
        'WHERE o.id = ?' + where, [order_id] + params)
    if not rows:
        return None
    order = rows[0]
    category = (order.get('document_category') or '').lower()
    if category not in RETURN_CATEGORIES:
        return None
    return order


def _load_lines(ds, order_id: Any, tenant_id: Any,
                line_ids: Optional[List] = None) -> List[Dict]:
    cond, params = tenant_condition('sales_order_lines', ds, tenant_id, 'l.')
    sql = ('SELECT l.* FROM sales_order_lines l WHERE l.order_id = ?'
           + (' AND ' + cond if cond else ''))
    args = [order_id] + params
    if line_ids:
        marks = ','.join('?' for _ in line_ids)
        sql += ' AND l.id IN (%s)' % marks
        args.extend(line_ids)
    sql += ' ORDER BY l.id'
    return ds.query(sql, args)


def _refund_required(order: Dict) -> bool:
    """是否需要现金退款腿（credit_only 只过账贷项）。"""
    return (order.get('refund_mode') or '').lower() != 'credit_only'


def _line_waived(line: Dict) -> bool:
    """换货（replace）/ 不产生贷项的行不参与退款与对账。"""
    return ((line.get('replacement_action') or 'none') == 'replace'
            or (line.get('credit_action') or 'credit') == 'no_credit')


# ─────────────────────────────────────────────────────────────────────────────
# 事实汇总（L1 port 返回结构）
# ─────────────────────────────────────────────────────────────────────────────

def _get_facts(port, tenant_id: Any,
               line_ids: Optional[List] = None) -> Dict[str, Any]:
    empty = {'credit_notes': [], 'credit_lines': [], 'refund_executions': []}
    if port is None:
        return empty
    getter = getattr(port, 'get_facts', None) or getattr(port, 'get_refund_facts', None)
    if getter is None:
        return empty
    try:
        facts = getter(tenant_id, return_line_ids=line_ids)
    except TypeError:
        facts = getter(tenant_id)
    except Exception as exc:  # noqa: BLE001 - L1 不可用时降级为空事实
        logger.warning('[Refund] 读取 L1 事实失败: %s', exc)
        return empty
    if not isinstance(facts, dict):
        return empty
    return {
        'credit_notes': facts.get('credit_notes') or [],
        'credit_lines': facts.get('credit_lines') or [],
        'refund_executions': facts.get('refund_executions') or [],
    }


def _line_fact_summary(facts: Dict[str, Any], line_id: Any) -> Dict[str, Any]:
    notes = {str(n.get('id')): n for n in facts.get('credit_notes') or []}
    lines = [c for c in facts.get('credit_lines') or []
             if str(c.get('source_document_type') or '') == 'sales_order_line'
             and str(c.get('source_document_id')) == str(line_id)]
    line_ids = {str(c.get('id')) for c in lines}

    credited = Decimal('0')
    has_draft = False
    for cl in lines:
        note = notes.get(str(cl.get('credit_note_id')))
        status = (note or {}).get('status') or cl.get('status')
        if status == CREDIT_STATUS_POSTED:
            credited += abs(_dec(cl.get('amount')))
        elif status == CREDIT_STATUS_DRAFT:
            has_draft = True

    execs = [e for e in facts.get('refund_executions') or []
             if str(e.get('credit_line_id')) in line_ids]
    refunded = sum(
        (abs(_dec(e.get('amount'))) for e in execs
         if e.get('status') == REFUND_STATUS_SUCCEEDED), Decimal('0'))
    has_execution = bool(execs)
    failed_final = any(
        e.get('status') == REFUND_STATUS_FAILED and not e.get('retryable', True)
        for e in execs
    ) and not any(e.get('status') in REFUND_STATUS_PROCESSING for e in execs)

    return {
        'credited': credited,
        'refunded': refunded,
        'has_draft': has_draft,
        'has_execution': has_execution,
        'failed_final': failed_final,
        'has_credit': bool(lines),
    }


# ─────────────────────────────────────────────────────────────────────────────
# 请求 API
# ─────────────────────────────────────────────────────────────────────────────

def request_refund_handler(params: Optional[Dict] = None,
                           context: Optional[Dict] = None) -> Dict[str, Any]:
    """退款请求 API：授权额度校验后转发 L1 支付域。

    幂等键 = tenant + return_order_id + return_line_id + refund_seq。
    本函数**不写任何支付状态**，事实由 L1 贷项 / 退款执行产生。
    """
    params = dict(params or {})
    ds = (context or {}).get('data_source') or _get_data_source()
    tenant_id = int(params.get('tenant_id') or _tenant())

    try:
        order_id = int(params.get('return_order_id') or params.get('order_id'))
        line_id = int(params.get('return_line_id') or params.get('line_id'))
    except (TypeError, ValueError):
        return _fail('return_order_id / return_line_id 必填', 'INVALID_PARAM')

    amount = _dec(params.get('amount'))
    if amount <= 0:
        return _fail('退款金额必须大于 0', 'INVALID_AMOUNT')

    order = _load_return_order(ds, order_id, tenant_id)
    if order is None:
        return _fail('退货单不存在或不是退货/换货单据', 'RETURN_ORDER_NOT_FOUND')
    if (order.get('refund_mode') or '').lower() == 'credit_only':
        return _fail('credit_only 退货单只过账贷项，不发起现金退款',
                     'REFUND_CREDIT_ONLY')

    lines = _load_lines(ds, order_id, tenant_id, [line_id])
    if not lines:
        return _fail('退货行不存在或不属于该退货单', 'RETURN_LINE_NOT_FOUND')
    line = lines[0]

    if str(line.get('status') or '').lower() == 'cancelled':
        return _fail('退货行已取消，不能发起退款', 'RETURN_LINE_CANCELLED')
    if _line_waived(line):
        return _fail('该行换货 / 不产生贷项，不发起退款', 'REFUND_NOT_REQUIRED')

    authorized_qty = line.get('qty_authorized')
    authorized_qty = _dec(line.get('qty') if authorized_qty is None else authorized_qty)
    if authorized_qty <= TOLERANCE:
        return _fail('退货行无有效授权量', 'NO_AUTHORIZED_QTY')

    unit_price = abs(_dec(line.get('unit_price')))
    authorized_amount = (authorized_qty * unit_price).quantize(Decimal('0.01'))
    if amount > authorized_amount + TOLERANCE:
        return _fail(
            '退款金额 %.2f 超出授权额度 %.2f' % (amount, authorized_amount),
            'REFUND_EXCEEDS_AUTHORIZED')

    port = get_refund_port()
    if port is None:
        return _fail('L1 退款端口未接入', 'REFUND_PORT_UNAVAILABLE')

    try:
        refund_seq = int(params.get('refund_seq') or 1)
    except (TypeError, ValueError):
        return _fail('refund_seq 必须为整数', 'INVALID_PARAM')

    payload = {
        'tenant_id': tenant_id,
        'return_order_id': order_id,
        'return_line_id': line_id,
        'amount': str(amount.quantize(Decimal('0.01'))),
        'currency': params.get('currency') or order.get('currency_code'),
        'refund_seq': refund_seq,
        'idempotency_key': '%s:%s:%s:%s' % (tenant_id, order_id, line_id,
                                            refund_seq),
        'authorized_qty': str(authorized_qty),
        'authorized_unit_price': str(unit_price),
        'authorized_amount': str(authorized_amount),
    }

    try:
        result = port.request_refund(payload)
    except Exception as exc:  # noqa: BLE001 - 端口异常转失败返回体
        logger.exception('[Refund] 退款请求下发失败')
        return _fail('退款请求下发失败: %s' % exc, 'REFUND_PORT_ERROR')

    if not isinstance(result, dict) or result.get('success') is False:
        message = (result or {}).get('message') if isinstance(result, dict) else ''
        code = (result or {}).get('code') if isinstance(result, dict) else ''
        return _fail(message or 'L1 拒绝退款请求', code or 'REFUND_REJECTED')

    invalidate_refund_cache(order_id, tenant_id)
    return _ok({
        'return_order_id': order_id,
        'return_line_id': line_id,
        'refund_seq': refund_seq,
        'idempotency_key': payload['idempotency_key'],
        'request': payload,
        'l1_result': result.get('data', result),
    }, '退款请求已受理')


# ─────────────────────────────────────────────────────────────────────────────
# 读时投影
# ─────────────────────────────────────────────────────────────────────────────

def _build_status_payload(ds, tenant_id: Any, order: Dict,
                          lines: List[Dict], port) -> Dict[str, Any]:
    facts = _get_facts(port, tenant_id, [l.get('id') for l in lines])
    refund_required = _refund_required(order)
    line_payloads = []
    for line in lines:
        summary = _line_fact_summary(facts, line.get('id'))
        expected = (Decimal('0') if _line_waived(line)
                    else _expected_amount(line))
        status = derive_line_status(
            expected=expected,
            credited=summary['credited'],
            refunded=summary['refunded'],
            has_draft=summary['has_draft'],
            has_execution=summary['has_execution'],
            failed_final=summary['failed_final'],
            refund_required=refund_required,
        )
        line_payloads.append({
            'line_id': line.get('id'),
            'line_no': line.get('line_no'),
            'refund_status': status,
            'expected_amount': '%.2f' % expected,
            'credited_amount': '%.2f' % summary['credited'],
            'refunded_amount': '%.2f' % summary['refunded'],
        })
    return {
        'order_id': order.get('id'),
        'refund_mode': order.get('refund_mode'),
        'refund_status': derive_refund_status(
            [p['refund_status'] for p in line_payloads]),
        'lines': line_payloads,
    }


def refund_status_handler(params: Optional[Dict] = None,
                          context: Optional[Dict] = None) -> Dict[str, Any]:
    """只读投影：按 L1 事实派生行级 / 抬头 refund_status（60s 缓存）。"""
    params = dict(params or {})
    ds = (context or {}).get('data_source') or _get_data_source()
    tenant_id = int(params.get('tenant_id') or _tenant())
    try:
        order_id = int(params.get('order_id') or params.get('return_order_id'))
    except (TypeError, ValueError):
        return _fail('order_id 必填', 'INVALID_PARAM')

    line_ids = params.get('line_ids')
    if line_ids:
        line_ids = [int(x) for x in line_ids]

    key = _cache_key(tenant_id, order_id)
    if not line_ids:
        cached = _cache_get(key)
        if cached is not None:
            return _ok(cached, '退款状态（缓存）')

    order = _load_return_order(ds, order_id, tenant_id)
    if order is None:
        return _fail('退货单不存在或不是退货/换货单据', 'RETURN_ORDER_NOT_FOUND')

    lines = _load_lines(ds, order_id, tenant_id, line_ids)
    payload = _build_status_payload(ds, tenant_id, order, lines,
                                    get_refund_port())
    if not line_ids:
        _cache_put(key, payload)
    return _ok(payload, '退款状态')


# ─────────────────────────────────────────────────────────────────────────────
# 结果事件
# ─────────────────────────────────────────────────────────────────────────────

def _event_idempotency_key(event_type: str, payload: Dict) -> str:
    ref = (payload.get('external_ref') or payload.get('credit_id')
           or payload.get('credit_line_id') or payload.get('event_id')
           or payload.get('id'))
    if ref in (None, ''):
        raise ValueError('%s 事件缺少 external_ref / credit_id' % event_type)
    return '%s:%s' % (event_type, ref)


def handle_refund_event(event_type: str, payload: Optional[Dict] = None,
                        ds=None, tenant_id: Any = None) -> Dict[str, Any]:
    """消费 L1 结果事件：幂等去重 + 失效读缓存（不改任何业务表）。"""
    payload = dict(payload or {})
    if event_type not in REFUND_EVENT_TYPES:
        return _fail('未知退款事件: %s' % event_type, 'UNKNOWN_EVENT')
    try:
        key = _event_idempotency_key(event_type, payload)
    except ValueError as exc:
        return _fail(str(exc), 'INVALID_EVENT')

    ds = ds or _get_data_source()
    from meta.core.event_consumer import consume_event, ensure_consumed_table
    ensure_consumed_table(ds)
    result = consume_event(
        ds, CONSUMER_APP, event_type, key, payload,
        lambda _ds, _payload: 'ok')

    invalidate_refund_cache(
        payload.get('return_order_id') or payload.get('order_id'),
        tenant_id or payload.get('tenant_id'))
    return _ok({
        'event_type': event_type,
        'idempotency_key': key,
        'consume_status': result.get('status'),
    }, '退款事件已消费')


# ─────────────────────────────────────────────────────────────────────────────
# 三方日对账
# ─────────────────────────────────────────────────────────────────────────────

def _report_alert(diff: Dict[str, Any]) -> None:
    message = (
        '退款三方对账差异 kind=%(kind)s line=%(return_line_id)s '
        'order=%(return_order_id)s expected=%(expected)s '
        'credited=%(credited)s refunded=%(refunded)s' % diff)
    try:
        from meta.core.alert_service import report_alert
        report_alert('sales_refund_reconcile_diff',
                     endpoint='sales_refund_reconcile',
                     object_type='sales_order', message=message)
    except Exception as exc:  # noqa: BLE001 - 告警失败不阻断对账
        logger.warning('[Refund] 对账告警写入失败: %s', exc)


def _discover_tenants(ds) -> List[Any]:
    try:
        rows = ds.query(
            'SELECT DISTINCT tenant_id FROM sales_orders '
            'WHERE tenant_id IS NOT NULL')
        tenants = [r.get('tenant_id') for r in rows if r.get('tenant_id')]
        if tenants:
            return tenants
    except Exception:  # noqa: BLE001 - 老库 / 测试库无租户列
        pass
    return [_tenant()]


def _reconcile_tenant(ds, tenant_id: Any, as_of: _date, grace_days: int,
                      report_sink=None) -> Dict[str, Any]:
    cutoff = (as_of - timedelta(days=grace_days)).isoformat()
    cond, params = tenant_condition('sales_order_lines', ds, tenant_id, 'l.')
    sql = (
        'SELECT l.id, l.order_id, l.qty, l.qty_authorized, l.gross_amount, '
        'l.created_at, l.replacement_action, l.credit_action, o.refund_mode '
        'FROM sales_order_lines l '
        'JOIN sales_orders o ON o.id = l.order_id '
        'JOIN type_definitions t ON t.id = o.document_type_id '
        "WHERE t.document_category IN ('return', 'exchange') "
        "AND COALESCE(l.status, '') <> 'cancelled' "
        'AND date(l.created_at) <= date(?)'
        + (' AND ' + cond if cond else ''))
    lines = ds.query(sql, [cutoff] + params)

    port = get_refund_port()
    if port is not None and hasattr(port, 'sync_pending'):
        try:  # T+1 未回调必须同步查询（端口可选能力）
            port.sync_pending(tenant_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning('[Refund] sync_pending 失败 tenant=%s: %s',
                           tenant_id, exc)

    facts = _get_facts(port, tenant_id)
    sink = report_sink or _report_alert
    diffs = []
    for line in lines:
        if _line_waived(line):
            continue
        expected = _expected_amount(line)
        if expected <= TOLERANCE:
            continue
        summary = _line_fact_summary(facts, line.get('id'))
        credited = summary['credited']
        refunded = summary['refunded']
        refund_required = _refund_required(
            {'refund_mode': line.get('refund_mode')})

        kinds = []
        if not summary['has_credit']:
            kinds.append('credit_missing')
        elif abs(credited - expected) > TOLERANCE:
            kinds.append('credit_mismatch')
        if (refund_required and credited > TOLERANCE
                and abs(refunded - credited) > TOLERANCE):
            kinds.append('refund_mismatch')

        for kind in kinds:
            diff = {
                'tenant_id': tenant_id,
                'kind': kind,
                'return_order_id': line.get('order_id'),
                'return_line_id': line.get('id'),
                'expected': '%.2f' % expected,
                'credited': '%.2f' % credited,
                'refunded': '%.2f' % refunded,
            }
            diffs.append(diff)
            sink(diff)

    return {'tenant_id': tenant_id, 'checked_lines': len(lines), 'diffs': diffs}


def reconcile_refunds(ds=None, tenant_id: Any = None,
                      as_of: Optional[_date] = None,
                      grace_days: int = RETRY_GRACE_DAYS,
                      report_sink=None) -> Dict[str, Any]:
    """日任务：退货行应退 = L1 已过账贷项 = L1 成功退款（±0.01 / 币种）。

    仅收敛超过 T+3 的退货行（`grace_days`），差异逐条进 ops 告警，
    业务表零写入。
    """
    ds = ds or _get_data_source()
    as_of = as_of or _date.today()
    tenants = [tenant_id] if tenant_id is not None else _discover_tenants(ds)

    reports = []
    diffs = []
    checked = 0
    for tid in tenants:
        report = _reconcile_tenant(ds, tid, as_of, grace_days, report_sink)
        reports.append({'tenant_id': tid,
                        'checked_lines': report['checked_lines'],
                        'diff_count': len(report['diffs'])})
        checked += report['checked_lines']
        diffs.extend(report['diffs'])

    return _ok({
        'as_of': as_of.isoformat(),
        'grace_days': grace_days,
        'tenants': reports,
        'checked_lines': checked,
        'diff_count': len(diffs),
        'diffs': diffs,
    }, '退款对账完成' if not diffs else '退款对账发现差异')