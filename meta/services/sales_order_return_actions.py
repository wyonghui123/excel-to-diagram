# -*- coding: utf-8 -*-
"""销售退货订单 BO Action：`sales_order.create_return`。

依据: docs/specs/spec-sales-return-order-2026-11-19.md §4（v1.0）

口径:
  · 载体复用既有 `sales_order`（抬头类型 RE / 行类型 RET），不新建 BO；
  · 价格复制原行（R-RET-11）：默认禁止改价，`price_override=true` 才采用入参价；
  · 行金额不在本模块手写：`sales_order_guard_interceptor.after_action` 会在
    `crud_create` 后按单据类别 `sign=-1` 统一重算（R3），抬头合计同步派生；
  · 行级折扣/附加费分摊额按本次退货量占原行比例复制并**翻转符号**
    （标准单折扣为负、附加费为正；退货行相反）；
  · 取号必须在事务之外（R-RC-8 同口径约束）；
  · R-RET-8 累计退货量由 `sales_order_line` 守卫兜底，本模块不重复累计算术。
"""

import hashlib
import logging
import re
import uuid
from contextlib import contextmanager
from datetime import date as _date
from decimal import Decimal
from typing import Any, Dict, List, Optional

from meta.core import idempotency as idem
from meta.core.task_idempotency import ensure_idempotency_table, run_idempotent
from meta.services.sales_order_amount_service import (
    DEFAULT_DECIMALS,
    compute_line_amounts,
)

logger = logging.getLogger(__name__)

RETURN_HEADER_CODE = 'RE'
RETURN_LINE_CODE = 'RET'
RETURN_CATEGORY = 'return'
#: 只有已确认 / 已关闭的原单可开退货（R-RET-5）
SOURCE_STATUSES = ('confirmed', 'closed')
#: 服务行判定唯一口径（S-RET-20，与 sales_order_guard W2-SVC / expand E6 一致）
SERVICE_ITEM = 'service'

#: 从原订单抬头复制的字段（客户 / 地址 / 组织 / 币种 / 条款）
_HEADER_COPY_FIELDS = (
    'project_id', 'customer_account_id', 'bill_to_account_id', 'payer_account_id',
    'ship_to_party_id', 'ship_to_address_id', 'bill_to_address_id',
    'ship_to_address_text', 'bill_to_address_text', 'contact_party_id',
    'contact_name_text', 'contact_phone_text', 'salesperson_id', 'territory_id',
    'org_id', 'sales_org_id', 'division_code', 'currency_id', 'exchange_rate',
    'exchange_rate_type', 'payment_term_id', 'incoterm_code', 'price_list_id',
    'pricing_procedure_id',
)

#: 从原行复制的字段（金额与折扣额单独处理）
_LINE_COPY_FIELDS = ('item_id', 'customer_item_code', 'description', 'uom_id',
                     'tax_code_id', 'tax_rate_percent')
from meta.core.action_kernel import (
    failure as _fail,
    inject_user_context,
    success as _ok,
)
from meta.core.tenant_sql_guard import tenant_condition
from meta.core.coercion import as_decimal
from meta.core.guard_support import is_empty as _blank

#: 退货动作涉及的租户表（常量的 ``_table`` 后缀供租户护栏识别统一作用域封装）。
TYPE_DEFINITIONS_TABLE = 'type_definitions'
SALES_ORDERS_TABLE = 'sales_orders'
SALES_ORDER_LINES_TABLE = 'sales_order_lines'
SALES_ORDER_SCHEDULES_TABLE = 'sales_order_schedules'
DELIVERIES_TABLE = 'deliveries'
DELIVERY_LINES_TABLE = 'delivery_lines'
INVENTORY_TRANSACTIONS_TABLE = 'inventory_transactions'

_SQL_TAIL_RE = re.compile(
    r'\b(ORDER\s+BY|GROUP\s+BY|LIMIT|OFFSET|HAVING)\b', re.IGNORECASE)
_SQL_WHERE_RE = re.compile(r'\bWHERE\b', re.IGNORECASE)


def _scope_sql(ds, sql: str, params: List[Any], table: str,
               alias: str = '') -> tuple:
    """给手写 SQL 追加租户谓词（``alias`` 用于 join 消歧）。"""
    cond, extra = tenant_condition(
        table, ds, column_prefix=(alias + '.') if alias else '')
    if not cond:
        return sql, list(params)
    match = _SQL_TAIL_RE.search(sql)
    if match:
        head, tail = sql[:match.start()].rstrip(), sql[match.start():]
    else:
        head, tail = sql.rstrip(), ''
    head += (' AND ' if _SQL_WHERE_RE.search(head) else ' WHERE ') + cond
    return (head + (' ' + tail if tail else '')), list(params) + list(extra)


def _query(ds, sql: str, params: List[Any], table: str, alias: str = ''):
    scoped_sql, scoped_params = _scope_sql(ds, sql, params, table, alias)
    return ds.query(scoped_sql, scoped_params)


def _execute(ds, sql: str, params: List[Any], table: str, alias: str = ''):
    scoped_sql, scoped_params = _scope_sql(ds, sql, params, table, alias)
    return ds.execute(scoped_sql, scoped_params)


def _dec(value: Any) -> Decimal:
    return as_decimal(value, Decimal('0'))


class _ActionAbort(Exception):
    """事务内失败：携带已构造的失败返回体，抛出以触发回滚。"""

    def __init__(self, result: Dict[str, Any]):
        super().__init__(result.get('message') or '')
        self.result = result


@contextmanager
def _transaction(ds):
    """数据源支持 transaction() 时进入，否则透传（测试替身）。"""
    txn = getattr(ds, 'transaction', None)
    if txn is None:
        yield
        return
    with txn():
        yield


def _get_data_source():
    """当期数据源（测试通过 monkeypatch 本函数注入替身）。"""
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _context_data_source(context=None):
    """从调用上下文解析显式 data_source（支持 dict 或对象）。"""
    if isinstance(context, dict):
        return context.get('data_source')
    return getattr(context, 'data_source', None)


@contextmanager
def _bind_data_source(ds):
    """把调用方数据源绑定到 BO 框架解析上下文（供 crud_create 落同一库）。"""
    from meta.core import datasource as _ds_mod
    token = _ds_mod._bound_app_data_source.set(ds)
    try:
        yield
    finally:
        _ds_mod._bound_app_data_source.reset(token)



def _resolve_type_id(ds, level: str, code: str) -> Optional[Any]:
    rows = _query(
        ds,
        "SELECT id FROM type_definitions WHERE scope_bo = 'sales_order' "
        'AND level = ? AND code = ?', [level, code], TYPE_DEFINITIONS_TABLE)
    return rows[0].get('id') if rows else None


def _load_source_order(ds, order_id: Any) -> Optional[Dict[str, Any]]:
    rows = _query(
        ds,
        'SELECT o.*, t.document_category AS document_category '
        'FROM sales_orders o '
        'LEFT JOIN type_definitions t ON t.id = o.document_type_id '
        'WHERE o.id = ?', [order_id], SALES_ORDERS_TABLE, alias='o')
    return rows[0] if rows else None


def _load_source_line(ds, line_id: Any) -> Optional[Dict[str, Any]]:
    rows = _query(
        ds,
        "SELECT l.*, COALESCE(i.item_type, '') AS item_type "
        'FROM sales_order_lines l LEFT JOIN items i ON i.id = l.item_id '
        'WHERE l.id = ?', [line_id], SALES_ORDER_LINES_TABLE, alias='l')
    return rows[0] if rows else None


def _load_order_line_types(ds, order_id: Any) -> List[Dict[str, Any]]:
    """原单全部可退行的物料类型（用于识破「纯服务单」，S-RET-23）。"""
    return _query(
        ds,
        "SELECT l.id AS line_id, COALESCE(i.item_type, '') AS item_type "
        'FROM sales_order_lines l LEFT JOIN items i ON i.id = l.item_id '
        "WHERE l.order_id = ? AND (l.status IS NULL OR l.status <> 'cancelled')",
        [order_id], SALES_ORDER_LINES_TABLE, alias='l')


def _resolve_plant_location(ds, source_line: Dict[str, Any]) -> Any:
    """发货点：原行优先，缺省回落到原行 delivery 计划行（D5）。"""
    plant = source_line.get('plant_location_id')
    if not _blank(plant):
        return plant
    rows = _query(
        ds,
        'SELECT plant_location_id FROM sales_order_schedules '
        "WHERE line_id = ? AND schedule_kind = 'delivery' "
        'AND plant_location_id IS NOT NULL ORDER BY id LIMIT 1',
        [source_line.get('id')], SALES_ORDER_SCHEDULES_TABLE)
    return rows[0].get('plant_location_id') if rows else None


def _proportional_share(amount: Any, qty: Decimal,
                        source_qty: Decimal) -> Decimal:
    """按本次退货量占比复制分摊额；原行数量缺失/为 0 时返回 0。"""
    if source_qty <= 0:
        return Decimal('0')
    return _dec(amount) * qty / source_qty


def build_return_line_data(source_line: Dict[str, Any], *,
                           qty: Any, return_reason: str,
                           unit_price: Any = None,
                           price_override: bool = False,
                           plant_location: Any = None,
                           line_no: str = '0001',
                           requested_date: Optional[str] = None
                           ) -> Dict[str, Any]:
    """构造退货行载荷（纯函数，供单测直接断言）。

    `unit_price` 仅在 `price_override=True` 时采用；否则复制原行单价（R-RET-11）。
    金额按单据类别 `sign=-1` 走 `compute_line_amounts`（与守卫拦截器同一内核）。
    """
    qty_dec = _dec(qty)
    source_qty = _dec(source_line.get('qty'))
    price = (_dec(unit_price) if price_override and unit_price is not None
             else _dec(source_line.get('unit_price')))

    # 标准单折扣额为负 / 附加费为正；退货行符号翻转（§4.4 符号约定）
    discount = -_proportional_share(
        source_line.get('header_discount_amount'), qty_dec, source_qty)
    surcharge = -_proportional_share(
        source_line.get('header_surcharge_amount'), qty_dec, source_qty)

    rate = source_line.get('tax_rate_percent')
    rate_dec = _dec(rate) if not _blank(rate) else None
    amounts = compute_line_amounts(
        qty=qty_dec, unit_price=price, tax_rate_percent=rate_dec,
        decimals=DEFAULT_DECIMALS, sign=Decimal('-1'),
        net_adjustment=discount + surcharge)

    data: Dict[str, Any] = {
        'line_no': line_no,
        'qty': float(qty_dec),
        'unit_price': float(price),
        'reference_line_id': source_line.get('id'),
        'return_reason': return_reason,
        'header_discount_amount': float(discount),
        'header_surcharge_amount': float(surcharge),
        'net_amount': float(amounts['net_amount']),
        'tax_base_amount': float(amounts['tax_base_amount']),
        'tax_amount': float(amounts['tax_amount']),
        'gross_amount': float(amounts['gross_amount']),
    }
    for field in _LINE_COPY_FIELDS:
        value = source_line.get(field)
        if not _blank(value):
            data[field] = value
    if not _blank(plant_location):
        data['plant_location_id'] = plant_location
    if not _blank(requested_date):
        data['requested_date'] = requested_date
    return data


def _derive_return_idem_key(order_id: Any, return_date: Any,
                            specs: List[Dict[str, Any]]) -> str:
    """内容指纹派生键：同源单 + 同日期 + 同行/数量/处置 → 同键。

    客户端未传 `Idempotency-Key` 时使用，保证重复点击不产生第二张退货单
    （spec-reversal-exception-hardening §4 P0-2）。
    """
    canonical = '|'.join(
        '%s:%s:%s' % (s.get('source_line_id') or s.get('line_id'),
                      s.get('qty'), s.get('disposition'))
        for s in sorted(specs,
                        key=lambda s: str(s.get('source_line_id')
                                          or s.get('line_id'))))
    digest = hashlib.sha1(canonical.encode('utf-8')).hexdigest()[:12]
    return idem.build_key('sales_return',
                          '%s.%s.%s' % (int(order_id),
                                        return_date or 'none', digest))


def create_sales_return_handler(params: Dict[str, Any],
                                context=None) -> Dict[str, Any]:
    """BO Action：`sales_order.create_return`（原销售订单 → 退货订单 + 计划行）。"""
    inject_user_context()
    params = dict(params or {})
    source_order_id = params.get('source_order_id') or params.get('order_id')
    if _blank(source_order_id):
        return _fail('缺少 source_order_id（原销售订单 id）', 'INVALID_ARGUMENT')

    specs: List[Dict[str, Any]] = list(params.get('lines') or [])
    if not specs:
        return _fail('缺少退货行 lines', 'INVALID_ARGUMENT')

    ctx_ds = _context_data_source(context)
    ds = ctx_ds if ctx_ds is not None else _get_data_source()
    source_order = _load_source_order(ds, source_order_id)
    if not source_order:
        return _fail('原销售订单不存在', 'RET_ORIGIN_NOT_FOUND')
    if str(source_order.get('status') or '') not in SOURCE_STATUSES:
        return _fail('原订单 %s 状态为 %s，只有 confirmed / closed 可开退货'
                     % (source_order_id, source_order.get('status')),
                     'RET_ORIGIN_STATUS_INVALID')
    if str(source_order.get('document_category') or '').strip().lower() \
            == RETURN_CATEGORY:
        return _fail('原订单本身是退货单，不能再开退货', 'RET_ORIGIN_IS_RETURN')

    # S-RET-23：纯服务订单没有实物可退，红字贷项即可（读不到行时 fail-open）
    line_types = _load_order_line_types(ds, source_order_id)
    if line_types and all(
            str(row.get('item_type') or '') == SERVICE_ITEM
            for row in line_types):
        return _fail('原订单全部为服务行，服务退货请走红字贷项'
                     '（customer_invoice.create_credit_from_invoice）',
                     'RET_NO_GOODS_LINE')

    header_type_id = params.get('document_type_id')
    if _blank(header_type_id):
        header_type_id = _resolve_type_id(
            ds, 'header', params.get('document_type_code') or RETURN_HEADER_CODE)
    line_type_id = params.get('line_type_id')
    if _blank(line_type_id):
        line_type_id = _resolve_type_id(
            ds, 'line', params.get('line_type_code') or RETURN_LINE_CODE)
    if _blank(header_type_id) or _blank(line_type_id):
        return _fail('缺少 RE / RET 单据类型种子', 'RETURN_TYPE_MISSING')

    default_reason = params.get('return_reason')
    price_override = bool(params.get('price_override'))
    return_date = params.get('return_date') or _date.today().isoformat()

    planned: List[Dict[str, Any]] = []
    for seq, spec in enumerate(specs, start=1):
        source_line_id = spec.get('source_line_id') or spec.get('line_id')
        if _blank(source_line_id):
            return _fail('第 %s 行缺少 source_line_id' % seq, 'INVALID_ARGUMENT')
        source_line = _load_source_line(ds, source_line_id)
        if not source_line:
            return _fail('原订单行 %s 不存在' % source_line_id, 'RET_LINE_NOT_FOUND')
        if str(source_line.get('order_id')) != str(source_order_id):
            return _fail('原订单行 %s 不属于订单 %s'
                         % (source_line_id, source_order_id),
                         'RET_LINE_NOT_IN_ORDER')

        # S-RET-22：服务行无实物可退，禁止进退货单（fail-closed，不静默跳过）
        if str(source_line.get('item_type') or '') == SERVICE_ITEM:
            return _fail('第 %s 行为服务行，服务退货请走红字贷项'
                         '（customer_invoice.create_credit_from_invoice）' % seq,
                         'RET_SERVICE_LINE')

        qty = _dec(spec.get('qty'))
        if qty <= 0:
            return _fail('第 %s 行退货数量必须大于 0' % seq, 'RET_QTY_INVALID')

        item_id = spec.get('item_id')
        if not _blank(item_id) and not _blank(source_line.get('item_id')) \
                and str(item_id) != str(source_line.get('item_id')):
            return _fail('第 %s 行物料与原订单行不一致' % seq, 'RET_ITEM_MISMATCH')

        reason = spec.get('return_reason') or default_reason
        if _blank(reason):
            return _fail('第 %s 行缺少退货原因' % seq, 'RV_REASON_REQUIRED')

        line_data = build_return_line_data(
            source_line,
            qty=qty,
            return_reason=str(reason),
            unit_price=spec.get('unit_price'),
            price_override=price_override,
            plant_location=_resolve_plant_location(ds, source_line),
            line_no='%04d' % seq,
            requested_date=return_date,
        )
        line_extras = params.get('line_extras')
        if isinstance(line_extras, dict):
            line_data.update({k: v for k, v in line_extras.items()
                              if v is not None})
        spec_extras = spec.get('extras')
        if isinstance(spec_extras, dict):
            line_data.update({k: v for k, v in spec_extras.items()
                              if v is not None})
        if price_override and not _blank(spec.get('unit_price')):
            logger.info('[sales_return] 行 %s 改价：原 %s → %s（price_override）',
                        source_line_id, source_line.get('unit_price'),
                        spec.get('unit_price'))
        planned.append({'source_line': source_line, 'data': line_data})

    from meta.core.bo_framework import bo_framework
    from meta.services.document_number_service import DocumentNumberService

    try:
        order_no = DocumentNumberService(ds).allocate_for(
            'sales_order', {'document_type_id': header_type_id,
                            'order_date': return_date})
    except Exception as exc:  # noqa: BLE001 - 编号引擎异常统一报取号失败
        logger.error('[sales_return] 取号失败: %s', exc)
        return _fail('退货订单取号失败: %s' % exc, 'RETURN_CREATE_FAILED')

    header_data = {field: source_order.get(field)
                   for field in _HEADER_COPY_FIELDS
                   if not _blank(source_order.get(field))}
    header_data.update({
        'order_no': order_no,
        'order_date': return_date,
        'document_type_id': header_type_id,
        'requested_date': return_date,
        'description': '销售退货：%s' % (source_order.get('order_no') or ''),
        # 抬头折扣/附加费快照不写退货值（D2）：只允许 0，行级分摊额另行翻转
        'header_discount_amount': 0,
        'header_surcharge_amount': 0,
    })
    header_extras = params.get('header_extras')
    if isinstance(header_extras, dict):
        header_data.update({k: v for k, v in header_extras.items()
                            if v is not None})

    idem_key = (params.get('_idempotency_key')
                or _derive_return_idem_key(source_order_id, return_date, specs))
    fingerprint = idem.fingerprint_payload({
        'order_id': source_order_id,
        'return_date': return_date,
        'lines': specs,
    })
    ensure_idempotency_table(ds)

    def _apply(_ds):
        with _transaction(_ds):
            order_result = bo_framework.execute(
                'sales_order', 'crud_create', header_data)
            if not order_result or not order_result.success:
                raise _ActionAbort(
                    _fail('创建退货订单失败: %s'
                          % getattr(order_result, 'message', '未知错误'),
                          'RETURN_CREATE_FAILED'))
            order_id = (order_result.data or {}).get('id')
            created: Dict[str, Any] = {'order_id': order_id,
                                       'order_no': order_no, 'lines': []}

            for seq, item in enumerate(planned, start=1):
                line_data = dict(item['data'], order_id=order_id,
                                 line_type_id=line_type_id)
                line_result = bo_framework.execute(
                    'sales_order_line', 'crud_create', line_data)
                if not line_result or not line_result.success:
                    raise _ActionAbort(
                        _fail('创建退货订单行失败: %s'
                              % getattr(line_result, 'message', '未知错误'),
                              'RETURN_CREATE_FAILED'))
                order_line_id = (line_result.data or {}).get('id')

                # S-RET-24：服务行不得获得 delivery 计划行（防御性断言）
                if str(item['source_line'].get('item_type') or '') == SERVICE_ITEM:
                    raise _ActionAbort(
                        _fail('服务行不能创建交货计划行', 'RET_SCHEDULE_SERVICE_LINE'))

                schedule_result = bo_framework.execute(
                    'sales_order_schedule', 'crud_create', {
                        'order_id': order_id,
                        'line_id': order_line_id,
                        'schedule_no': '%04d' % seq,
                        'schedule_kind': 'delivery',
                        'promised_date': return_date,
                        'promised_qty': line_data['qty'],
                        'status': 'confirmed',
                        'plant_location_id': line_data.get('plant_location_id'),
                    })
                if not schedule_result or not schedule_result.success:
                    raise _ActionAbort(
                        _fail('创建退货计划行失败: %s'
                              % getattr(schedule_result, 'message', '未知错误'),
                              'RETURN_CREATE_FAILED'))
                created['lines'].append({
                    'source_line_id': item['source_line'].get('id'),
                    'order_line_id': order_line_id,
                    'schedule_id': (schedule_result.data or {}).get('id'),
                    'qty': line_data['qty'],
                    'unit_price': line_data['unit_price'],
                })
        return _ok(created, '已生成退货订单 %s' % order_no)

    # 写入失败（_ActionAbort / 守卫异常）必须让 run_idempotent 整体回滚：
    # 幂等键不落库，客户端可用同键安全重试。
    try:
        with _bind_data_source(ds):
            outcome = run_idempotent(
                ds, idem_key,
                lambda _ds: {'fingerprint': fingerprint, 'payload': _apply(_ds)},
                scope=idem.SCOPE_HTTP)
    except _ActionAbort as exc:
        return exc.result
    except Exception as exc:  # noqa: BLE001 - 守卫 / 金额错误统一回滚
        logger.exception('[sales_return] 建单失败')
        return _fail('创建退货订单失败: %s' % exc, 'RETURN_CREATE_FAILED')

    stored = outcome.get('result') or {}
    if outcome.get('status') == 'duplicate':
        if stored.get('fingerprint') and stored['fingerprint'] != fingerprint:
            return _fail('幂等键已用于不同退货请求', idem.KEY_REUSED)
        payload = dict(stored.get('payload') or {})
        if isinstance(payload.get('data'), dict):
            payload['data']['already_applied'] = True
        return payload or _fail('退货创建失败', 'RET_CREATE_FAILED')
    return stored.get('payload') or _fail('退货创建失败', 'RET_CREATE_FAILED')


def returnable_lines_handler(params: Dict[str, Any],
                             context=None) -> Dict[str, Any]:
    """BO Action：`sales_order.returnable_lines`（只读，供退货建单弹窗选行）。

    返回每行「原数量 / 已退 / 可退」，口径与 R-RET-8 完全一致
    （排除已取消行与已取消单），前端不得自行做第二套累计。
    """
    inject_user_context()
    data = params or {}
    order_id = (data.get('source_order_id') or data.get('order_id')
                or data.get('source_doc_id'))
    if _blank(order_id):
        return _fail('缺少原销售订单 id', 'RETURN_SOURCE_MISSING')
    ds = _get_data_source()
    order = _load_source_order(ds, order_id)
    if not order:
        return _fail('原销售订单不存在', 'RETURN_SOURCE_NOT_FOUND')
    if str(order.get('document_category') or '').strip().lower() == RETURN_CATEGORY:
        return _fail('退货订单不能再次退货', 'RETURN_SOURCE_IS_RETURN')
    if str(order.get('status') or '') not in SOURCE_STATUSES:
        return _fail('仅已确认 / 已关闭的订单可退货', 'RETURN_SOURCE_STATUS_INVALID')

    rows = _query(
        ds,
        'SELECT l.id AS line_id, l.line_no, l.item_id, l.uom_id, l.description, '
        '       l.customer_item_code, l.qty, l.unit_price, l.tax_code_id, '
        '       l.tax_rate_percent, COALESCE(i.item_type, \'\') AS item_type, '
        '       COALESCE((SELECT SUM(rl.qty) FROM sales_order_lines rl '
        '                 JOIN sales_orders ro ON ro.id = rl.order_id '
        '                 WHERE rl.reference_line_id = l.id '
        "                   AND rl.status <> 'cancelled' "
        "                   AND ro.status <> 'cancelled'), 0) AS returned_qty "
        'FROM sales_order_lines l '
        'LEFT JOIN items i ON i.id = l.item_id '
        "WHERE l.order_id = ? AND (l.status IS NULL OR l.status <> 'cancelled') "
        'ORDER BY l.line_no', [order_id], SALES_ORDER_LINES_TABLE, alias='l')

    lines = []
    for row in rows:
        qty = _dec(row.get('qty'))
        returned = _dec(row.get('returned_qty'))
        available = qty - returned
        # S-RET-21：服务行无实物可退，可退量恒为 0（前端灰行 / 不可勾选）
        is_service = str(row.get('item_type') or '') == SERVICE_ITEM
        lines.append({
            'line_id': row.get('line_id'),
            'line_no': row.get('line_no'),
            'item_id': row.get('item_id'),
            'description': row.get('description'),
            'customer_item_code': row.get('customer_item_code'),
            'uom_id': row.get('uom_id'),
            'qty': float(qty),
            'returned_qty': float(returned),
            'returnable_qty': float(0 if is_service
                                    else (available if available > 0 else 0)),
            'is_service': is_service,
            'unit_price': float(_dec(row.get('unit_price'))),
            'tax_rate_percent': (None if _blank(row.get('tax_rate_percent'))
                                 else float(_dec(row.get('tax_rate_percent')))),
        })
    return _ok({'order_id': order.get('id'),
                'order_no': order.get('order_no'),
                'customer_id': order.get('customer_account_id'),
                'lines': lines}, '可退行 %d 条' % len(lines))


# ======================================================================
# T19 退货生命周期：receive / inspect / post_disposition / cancel
# ----------------------------------------------------------------------
# 依据: spec-oms-supply-chain-unified-architecture-2026-12-06.md §6.6.5 / §6.6.6
#
# 口径:
#   · 退货单 = sales_orders(document_category=return)，行 = sales_order_lines；
#   · 收货只写 delivery_lines.arrived_qty（doc_type='sales_return'），不动库存；
#   · 检验只写 delivery_lines.rejected_qty，accepted = arrived - rejected（派生，不落列）；
#   · 处置过账是库存唯一动作：每笔处置写 inventory_transactions，一律经
#     hook 'posting.ledger'（InventoryPostingService），禁止直接写余额；
#   · 同一条退货行可多笔、可分批处置，处置累计 ≤ qty_accepted；
#   · 只允许正向追加流水，更正靠反向过账（REVERSAL 行按原分录扣减累计）；
#   · 处置与流水类型的映射（T19 不新增迁移，复用既有移动类型）:
#       restock            → RETURN_IN（in, unrestricted）
#       scrap              → SCRAP（out, unrestricted）
#       repair             → STATUS_TRANSFER_OUT（out, unrestricted）
#                          + STATUS_TRANSFER_IN（in, blocked）
#       return_to_vendor   → RETURN_TO_VENDOR（out, unrestricted）
#       return_to_customer → STATUS_TRANSFER_OUT（out, unrestricted）
#                          + STATUS_TRANSFER_IN（in, unrestricted，净零）
#     累计口径只看每类处置的“计数腿”（见 _DISPOSITION_COUNT_TYPE），
#     并用 remark 前缀 return_disposition=<disp> 精确分组（不依赖类型反推）。
#   · 处置前货物须已在库（收货/交付单过账或回库已发生）；报废/退供应商等出库
#     腿由库存守卫做负库存校验，本模块不绕过。
# ======================================================================

RETURN_DOC_TYPE = 'sales_return'
RETURN_SOURCE_DOC_TYPE = 'sales_order_return'
#: 处置过账事件键前缀（单点构造，见 `_disposition_event_key`）
RETURN_DISPOSITION_EVENT = 'sales_order.return_disposition'
_RETURN_CATEGORIES = ('return',)
_RECEIVABLE_STATUSES = ('confirmed',)
_CANCELLABLE_STATUSES = ('draft', 'confirmed')

_DISPOSITION_PLANS = {
    'restock': (
        {'transaction_type': 'RETURN_IN', 'direction': 'in',
         'stock_status': 'unrestricted'},
    ),
    'scrap': (
        {'transaction_type': 'SCRAP', 'direction': 'out',
         'stock_status': 'unrestricted'},
    ),
    'repair': (
        {'transaction_type': 'STATUS_TRANSFER_OUT', 'direction': 'out',
         'stock_status': 'unrestricted'},
        {'transaction_type': 'STATUS_TRANSFER_IN', 'direction': 'in',
         'stock_status': 'blocked'},
    ),
    'return_to_vendor': (
        {'transaction_type': 'RETURN_TO_VENDOR', 'direction': 'out',
         'stock_status': 'unrestricted'},
    ),
    'return_to_customer': (
        {'transaction_type': 'STATUS_TRANSFER_OUT', 'direction': 'out',
         'stock_status': 'unrestricted'},
        {'transaction_type': 'STATUS_TRANSFER_IN', 'direction': 'in',
         'stock_status': 'unrestricted'},
    ),
}

#: 每类处置用于累计校验的“计数腿”（双分录处置只计一侧，避免重复计数）
_DISPOSITION_COUNT_TYPE = {
    'restock': 'RETURN_IN',
    'scrap': 'SCRAP',
    'repair': 'STATUS_TRANSFER_IN',
    'return_to_vendor': 'RETURN_TO_VENDOR',
    'return_to_customer': 'STATUS_TRANSFER_OUT',
}

_DISPOSITION_REMARK_PREFIX = 'return_disposition='


def _disposition_from_remark(remark: Any) -> Optional[str]:
    text = str(remark or '')
    if not text.startswith(_DISPOSITION_REMARK_PREFIX):
        return None
    return text[len(_DISPOSITION_REMARK_PREFIX):].split(';', 1)[0].strip() or None


def _require_return_order(ds, order_id: Any,
                          statuses=_RECEIVABLE_STATUSES
                          ) -> Dict[str, Any]:
    """加载并校验退货单；返回 (order, error_result)。"""
    order = _load_source_order(ds, order_id)
    if not order:
        return None, _fail('退货订单不存在', 'RET_ORIGIN_NOT_FOUND')
    category = str(order.get('document_category') or '').strip().lower()
    if category not in _RETURN_CATEGORIES:
        return None, _fail('订单 %s 不是退货单（document_category=%s）'
                           % (order_id, category or '空'),
                           'RET_NOT_RETURN_ORDER')
    status = str(order.get('status') or '')
    if statuses and status not in statuses:
        return None, _fail('退货单 %s 状态为 %s，当前动作只允许 %s'
                           % (order_id, status, '/'.join(statuses)),
                           'RET_ORDER_STATUS_INVALID')
    return order, None


def _load_return_line(ds, order_id: Any, line_id: Any
                      ) -> Optional[Dict[str, Any]]:
    rows = _query(
        ds,
        'SELECT id, order_id, line_no, item_id, uom_id, qty, qty_authorized, '
        'status, plant_location_id, inventory_disposition '
        'FROM sales_order_lines WHERE id = ? AND order_id = ?',
        [line_id, order_id], SALES_ORDER_LINES_TABLE)
    return rows[0] if rows else None


def _find_return_delivery(ds, order_id: Any,
                          delivery_id: Any = None) -> Optional[Dict[str, Any]]:
    sql = ('SELECT id, order_id, status FROM deliveries '
           'WHERE order_id = ? AND doc_type = ?')
    params: List[Any] = [order_id, RETURN_DOC_TYPE]
    if not _blank(delivery_id):
        sql += ' AND id = ?'
        params.append(delivery_id)
    sql += " AND COALESCE(status, '') <> 'cancelled' ORDER BY id DESC LIMIT 1"
    rows = _query(ds, sql, params, DELIVERIES_TABLE)
    return rows[0] if rows else None


def _find_delivery_line(ds, delivery_id: Any,
                        order_line_id: Any) -> Optional[Dict[str, Any]]:
    rows = _query(
        ds,
        'SELECT id, delivery_id, order_line_id, arrived_qty, rejected_qty '
        'FROM delivery_lines WHERE delivery_id = ? AND order_line_id = ? '
        'ORDER BY id', [delivery_id, order_line_id], DELIVERY_LINES_TABLE)
    return rows[0] if rows else None


def _line_quantities(ds, order_id: Any, line_id: Any) -> Dict[str, Decimal]:
    """行实收/拒收：只从退货交付行派生（收货仅写 arrived_qty）。"""
    rows = _query(
        ds,
        'SELECT COALESCE(SUM(dl.arrived_qty), 0) AS received, '
        'COALESCE(SUM(dl.rejected_qty), 0) AS rejected '
        'FROM delivery_lines dl '
        'JOIN deliveries d ON d.id = dl.delivery_id '
        "WHERE d.order_id = ? AND d.doc_type = ? "
        "AND COALESCE(d.status, '') <> 'cancelled' "
        'AND dl.order_line_id = ?', [order_id, RETURN_DOC_TYPE, line_id],
        DELIVERY_LINES_TABLE, alias='dl')
    row = rows[0] if rows else {}
    received = _dec(row.get('received'))
    rejected = _dec(row.get('rejected'))
    return {'received': received, 'rejected': rejected,
            'accepted': received - rejected}


def _posted_by_disposition(ds, line_id: Any) -> Dict[str, Decimal]:
    """退货行已处置量（按处置类型分组），反向过账按原分录扣减。

    段守卫禁止自有段携带 sales_order_line_id（G8），故分录取证落在
    `source_doc_type='sales_order_return'` + `source_line_id='<line_id>:<index>'`
    上；不再依赖 remark 文案（remark 仅用于还原处置类型）。
    """
    rows = _query(
        ds,
        'SELECT x.id AS id, x.qty AS qty, x.remark AS remark, '
        'x.reversal_of_transaction_id AS reversal_of, '
        't.code AS type_code '
        'FROM inventory_transactions x '
        'LEFT JOIN inventory_transaction_types t '
        'ON t.id = x.transaction_type_id '
        'WHERE x.source_doc_type = ? AND CAST(x.source_line_id AS TEXT) LIKE ?',
        [RETURN_SOURCE_DOC_TYPE, '%s:%%' % int(line_id)],
        INVENTORY_TRANSACTIONS_TABLE, alias='x')
    by_id = {row.get('id'): row for row in rows}
    consumed: Dict[str, Decimal] = {}
    for row in rows:
        reversal_of = row.get('reversal_of')
        if not _blank(reversal_of):
            origin = by_id.get(reversal_of)
            if not origin:
                continue
            disp = _disposition_from_remark(origin.get('remark'))
            if disp and origin.get('type_code') == _DISPOSITION_COUNT_TYPE.get(disp):
                consumed[disp] = consumed.get(disp, Decimal('0')) \
                    - _dec(origin.get('qty'))
            continue
        disp = _disposition_from_remark(row.get('remark'))
        if disp and row.get('type_code') == _DISPOSITION_COUNT_TYPE.get(disp):
            consumed[disp] = consumed.get(disp, Decimal('0')) + _dec(row.get('qty'))
    return consumed


def _posting_service(ds):
    """库存统一写入口（测试可 monkeypatch 本函数注入替身）。"""
    from meta.core.hook_registry import get_hook
    return get_hook('posting.ledger')(ds)


def _authorized_qty(line: Dict[str, Any]) -> Decimal:
    """授权量：优先 qty_authorized；未授权（NULL）时回退为订单行数量。

    create_return 目前不写 qty_authorized，HIS 退货单按“申请即授权”处理；
    一旦收货动作发生会把回退值写回 qty_authorized，后续口径稳定。
    """
    authorized = line.get('qty_authorized')
    if authorized is None:
        return _dec(line.get('qty'))
    return _dec(authorized)


def receive_return_handler(params: Dict[str, Any],
                           context=None) -> Dict[str, Any]:
    """BO Action：`sales_order.receive_return`（登记实收，不动库存）。"""
    inject_user_context()
    params = dict(params or {})
    order_id = params.get('order_id') or params.get('source_order_id')
    if _blank(order_id):
        return _fail('缺少 order_id（退货订单 id）', 'INVALID_ARGUMENT')
    specs: List[Dict[str, Any]] = list(params.get('lines') or [])
    if not specs:
        return _fail('缺少收货行 lines', 'INVALID_ARGUMENT')

    ds = _get_data_source()
    order, error = _require_return_order(ds, order_id)
    if error:
        return error
    if str(order.get('refund_mode') or '').strip().lower() == 'credit_only':
        return _fail('credit_only 退货没有实物回运，不能登记收货',
                     'RET_CREDIT_ONLY_NO_RECEIVE')

    delivery = _find_return_delivery(ds, order_id, params.get('delivery_id'))
    if not delivery:
        return _fail('未找到退货交付单（doc_type=sales_return），'
                     '请先创建退货交付单', 'RET_DELIVERY_NOT_FOUND')

    receipts: List[Dict[str, Any]] = []
    try:
        with _transaction(ds):
            for seq, spec in enumerate(specs, start=1):
                line_id = spec.get('line_id') or spec.get('order_line_id')
                if _blank(line_id):
                    raise _ActionAbort(
                        _fail('第 %s 行缺少 line_id' % seq, 'INVALID_ARGUMENT'))
                qty = _dec(spec.get('qty'))
                if qty <= 0:
                    raise _ActionAbort(
                        _fail('第 %s 行收货数量必须大于 0' % seq,
                              'RET_QTY_INVALID'))
                line = _load_return_line(ds, order_id, line_id)
                if not line:
                    raise _ActionAbort(
                        _fail('退货行 %s 不属于订单 %s' % (line_id, order_id),
                              'RET_LINE_NOT_FOUND'))
                if str(line.get('status') or '').lower() in ('cancelled',
                                                             'closed'):
                    raise _ActionAbort(
                        _fail('退货行 %s 已关闭/取消，不能再收货' % line_id,
                              'RET_LINE_CLOSED'))
                dl = _find_delivery_line(ds, delivery.get('id'), line_id)
                if not dl:
                    raise _ActionAbort(
                        _fail('退货交付单 %s 缺少订单行 %s 的交付行'
                              % (delivery.get('id'), line_id),
                              'RET_DELIVERY_LINE_NOT_FOUND'))

                authorized = _authorized_qty(line)
                arrived = _dec(dl.get('arrived_qty')) + qty
                if arrived > authorized:
                    raise _ActionAbort(
                        _fail('退货行 %s 实收累计 %s 超出授权 %s'
                              % (line_id, arrived, authorized),
                              'RET_RECEIVE_EXCEEDS_AUTHORIZED'))

                _execute(
                    ds,
                    'UPDATE delivery_lines SET arrived_qty = ? WHERE id = ?',
                    [float(arrived), dl.get('id')], DELIVERY_LINES_TABLE)
                if line.get('qty_authorized') is None:
                    _execute(
                        ds,
                        'UPDATE sales_order_lines SET qty_authorized = ? '
                        'WHERE id = ?', [float(authorized), line_id],
                        SALES_ORDER_LINES_TABLE)
                receipts.append({'line_id': line_id,
                                 'arrived_qty': float(arrived),
                                 'qty_authorized': float(authorized)})
    except _ActionAbort as exc:
        return exc.result

    return _ok({'order_id': order_id, 'delivery_id': delivery.get('id'),
                'lines': receipts},
               '登记收货 %d 行' % len(receipts))


def _apply_rejected(ds, delivery_id, order_line_id, desired: Decimal) -> Decimal:
    """把拒收量按交付行 FIFO 落库，返回实际写入量。"""
    rows = _query(
        ds,
        'SELECT id, arrived_qty, rejected_qty FROM delivery_lines '
        'WHERE delivery_id = ? AND order_line_id = ? ORDER BY id',
        [delivery_id, order_line_id], DELIVERY_LINES_TABLE)
    remaining = desired
    written = Decimal('0')
    for row in rows:
        arrived = _dec(row.get('arrived_qty'))
        assign = arrived if remaining > arrived else remaining
        if assign < 0:
            assign = Decimal('0')
        _execute(ds, 'UPDATE delivery_lines SET rejected_qty = ? WHERE id = ?',
                 [float(assign), row.get('id')], DELIVERY_LINES_TABLE)
        written += assign
        remaining -= assign
    return written


def inspect_return_handler(params: Dict[str, Any],
                           context=None) -> Dict[str, Any]:
    """BO Action：`sales_order.inspect_return`（登记检验拒收，accepted 派生）。"""
    inject_user_context()
    params = dict(params or {})
    order_id = params.get('order_id') or params.get('source_order_id')
    if _blank(order_id):
        return _fail('缺少 order_id（退货订单 id）', 'INVALID_ARGUMENT')
    specs: List[Dict[str, Any]] = list(params.get('lines') or [])
    if not specs:
        return _fail('缺少检验行 lines', 'INVALID_ARGUMENT')

    ds = _get_data_source()
    order, error = _require_return_order(ds, order_id)
    if error:
        return error
    delivery = _find_return_delivery(ds, order_id, params.get('delivery_id'))
    if not delivery:
        return _fail('未找到退货交付单，无法登记检验结果',
                     'RET_DELIVERY_NOT_FOUND')

    results: List[Dict[str, Any]] = []
    try:
        with _transaction(ds):
            for seq, spec in enumerate(specs, start=1):
                line_id = spec.get('line_id') or spec.get('order_line_id')
                if _blank(line_id):
                    raise _ActionAbort(
                        _fail('第 %s 行缺少 line_id' % seq, 'INVALID_ARGUMENT'))
                line = _load_return_line(ds, order_id, line_id)
                if not line:
                    raise _ActionAbort(
                        _fail('退货行 %s 不属于订单 %s' % (line_id, order_id),
                              'RET_LINE_NOT_FOUND'))
                if str(line.get('status') or '').lower() in ('cancelled',
                                                             'closed'):
                    raise _ActionAbort(
                        _fail('退货行 %s 已关闭/取消，不能检验' % line_id,
                              'RET_LINE_CLOSED'))
                quantities = _line_quantities(ds, order_id, line_id)
                received = quantities['received']
                if 'rejected_qty' in spec:
                    rejected = _dec(spec.get('rejected_qty'))
                elif 'accepted_qty' in spec:
                    rejected = received - _dec(spec.get('accepted_qty'))
                else:
                    raise _ActionAbort(
                        _fail('第 %s 行缺少 rejected_qty / accepted_qty' % seq,
                              'INVALID_ARGUMENT'))
                if rejected < 0 or rejected > received:
                    raise _ActionAbort(
                        _fail('退货行 %s 拒收量 %s 超出实收 %s'
                              % (line_id, rejected, received),
                              'RET_INSPECT_QTY_INVALID'))

                written = _apply_rejected(ds, delivery.get('id'), line_id,
                                          rejected)
                if written != rejected:
                    raise _ActionAbort(
                        _fail('退货行 %s 拒收量超出交付行可登记容量' % line_id,
                              'RET_INSPECT_QTY_INVALID'))
                accepted = received - rejected
                _execute(
                    ds,
                    "UPDATE sales_order_lines SET inventory_disposition = ? "
                    "WHERE id = ? AND (inventory_disposition IS NULL "
                    "OR inventory_disposition = '')",
                    ['pending' if accepted > 0 else 'none', line_id],
                    SALES_ORDER_LINES_TABLE)
                results.append({'line_id': line_id,
                                'received_qty': float(received),
                                'rejected_qty': float(rejected),
                                'accepted_qty': float(accepted)})
    except _ActionAbort as exc:
        return exc.result

    return _ok({'order_id': order_id, 'delivery_id': delivery.get('id'),
                'lines': results}, '登记检验 %d 行' % len(results))


def _disposition_event_key(order_id: Any) -> str:
    """处置事件键单点构造（缺省值），客户端可显式传 `event_key` 重放。"""
    return '%s:%s:%s' % (RETURN_DISPOSITION_EVENT, int(order_id),
                         uuid.uuid4().hex)


def post_disposition_handler(params: Dict[str, Any],
                             context=None) -> Dict[str, Any]:
    """BO Action：`sales_order.post_return_disposition`（按行三轴处置过账）。"""
    inject_user_context()
    params = dict(params or {})
    order_id = params.get('order_id') or params.get('source_order_id')
    if _blank(order_id):
        return _fail('缺少 order_id（退货订单 id）', 'INVALID_ARGUMENT')
    specs: List[Dict[str, Any]] = list(
        params.get('lines') or params.get('dispositions') or [])
    if not specs:
        return _fail('缺少处置行 lines', 'INVALID_ARGUMENT')

    ds = _get_data_source()
    order, error = _require_return_order(ds, order_id)
    if error:
        return error

    event_key = params.get('event_key') or _disposition_event_key(order_id)
    try:
        already = _query(
            ds,
            'SELECT id FROM inventory_transactions '
            'WHERE source_doc_type = ? AND source_event_key = ?',
            [RETURN_SOURCE_DOC_TYPE, event_key], INVENTORY_TRANSACTIONS_TABLE)
    except Exception:  # noqa: BLE001 - 精简夹具可能无库存流水表
        already = []
    if already:
        return _ok({'order_id': order_id, 'event_key': event_key,
                    'created': 0, 'existing': len(already),
                    'skipped': False},
                   '处置事件 %s 已过账（幂等重放）' % event_key)

    # 1) 汇总本次请求（同一行同一处置可分批/多笔，合计校验）
    requested: Dict[Any, Dict[str, Decimal]] = {}
    line_ctx: Dict[Any, Dict[str, Any]] = {}
    locations: Dict[Any, Any] = {}
    for seq, spec in enumerate(specs, start=1):
        line_id = spec.get('line_id') or spec.get('order_line_id')
        if _blank(line_id):
            return _fail('第 %s 行缺少 line_id' % seq, 'INVALID_ARGUMENT')
        disp = str(spec.get('disposition') or '').strip().lower()
        if disp not in _DISPOSITION_PLANS:
            return _fail('第 %s 行处置类型 %s 非法（允许：%s）'
                         % (seq, spec.get('disposition') or '空',
                            '/'.join(_DISPOSITION_PLANS)), 'RET_DISPOSITION_INVALID')
        qty = _dec(spec.get('qty'))
        if qty <= 0:
            return _fail('第 %s 行处置数量必须大于 0' % seq, 'RET_QTY_INVALID')
        line = line_ctx.get(line_id) or _load_return_line(ds, order_id, line_id)
        if not line:
            return _fail('退货行 %s 不属于订单 %s' % (line_id, order_id),
                         'RET_LINE_NOT_FOUND')
        if str(line.get('status') or '').lower() in ('cancelled', 'closed'):
            return _fail('退货行 %s 已关闭/取消，处置只读' % line_id,
                         'RET_LINE_CLOSED')
        line_ctx[line_id] = line
        bucket = requested.setdefault(line_id, {})
        bucket[disp] = bucket.get(disp, Decimal('0')) + qty
        if not _blank(spec.get('location_id')):
            locations[line_id] = spec.get('location_id')

    # 2) 累计校验：处置总量与分组量都不得超过 qty_accepted
    for line_id, bucket in requested.items():
        quantities = _line_quantities(ds, order_id, line_id)
        accepted = quantities['accepted']
        if accepted <= 0:
            return _fail('退货行 %s 可处置数量为 0（实收 %s，拒收 %s）'
                         % (line_id, quantities['received'],
                            quantities['rejected']),
                         'RET_DISPOSITION_NO_ACCEPTED')
        consumed = _posted_by_disposition(ds, line_id)
        new_total = sum(bucket.values(), Decimal('0'))
        old_total = sum(consumed.values(), Decimal('0'))
        if old_total + new_total > accepted:
            return _fail('退货行 %s 处置累计 %s 超出可处置 %s'
                         % (line_id, old_total + new_total, accepted),
                         'RET_DISPOSITION_EXCEEDED')
        for disp, qty in bucket.items():
            if consumed.get(disp, Decimal('0')) + qty > accepted:
                return _fail('退货行 %s 处置 %s 累计 %s 超出可处置 %s'
                             % (line_id, disp,
                                consumed.get(disp, Decimal('0')) + qty, accepted),
                             'RET_DISPOSITION_EXCEEDED')

    # 3) 生成库存分录并统一过账
    entries: List[Dict[str, Any]] = []
    allow_non_unrestricted = False
    index = 0
    for line_id, bucket in requested.items():
        line = line_ctx[line_id]
        location_id = locations.get(line_id) or line.get('plant_location_id') \
            or order.get('default_inventory_location_id')
        if _blank(location_id):
            return _fail('退货行 %s 缺少处置库位（plant_location_id）' % line_id,
                         'RET_LOCATION_REQUIRED')
        for disp, qty in bucket.items():
            for leg in _DISPOSITION_PLANS[disp]:
                index += 1
                # 段守卫禁止自有段携带 sales_order_line_id（G8），
                # 退货行溯源落在 remark + 唯一 source_line_id 上。
                remark = '%s%s;so_line=%s' % (
                    _DISPOSITION_REMARK_PREFIX, disp, line_id)
                entries.append({
                    'transaction_type': leg['transaction_type'],
                    'direction': leg['direction'],
                    'stock_status': leg['stock_status'],
                    'qty': float(qty),
                    'item_id': line.get('item_id'),
                    'uom_id': line.get('uom_id'),
                    'org_id': order.get('org_id'),
                    'location_id': location_id,
                    # 幂等键（source_event_key, source_line_id）要求分录级唯一
                    'source_line_id': '%s:%s' % (line_id, index),
                    'source_event_key': '%s:%s' % (event_key, index),
                    'remark': remark,
                })
                if leg['stock_status'] != 'unrestricted':
                    allow_non_unrestricted = True

    if not entries:  # 防御：处置计划为空（不应发生）
        return _fail('没有可过账的处置分录', 'RET_DISPOSITION_EMPTY')

    try:
        service = _posting_service(ds)
        with _transaction(ds):
            result = service.post_entries(
                entries,
                {'source_event_key': event_key,
                 'source_doc_type': RETURN_SOURCE_DOC_TYPE,
                 'source_doc_id': order_id,
                 'transaction_date': params.get('transaction_date')
                 or _date.today().isoformat(),
                 'remark': 'sales_order_return_disposition:%s' % order_id},
                allow_non_unrestricted=allow_non_unrestricted,
            )
    except Exception as exc:  # noqa: BLE001 - InventoryError 等统一转业务失败
        code = getattr(exc, 'rule', None) or getattr(exc, 'code', None) \
            or 'RET_DISPOSITION_POST_FAILED'
        return _fail(str(exc), str(code))

    return _ok({'order_id': order_id,
                'event_key': event_key,
                'created': result.get('created', 0),
                'existing': len(result.get('existing') or []),
                'skipped': bool(result.get('skipped'))},
               '处置过账 %d 条' % result.get('created', 0))


def _audit_cancel_return_line(ds, order_id: Any, line_id: Any, before: Any,
                              params: Dict[str, Any]) -> None:
    """撤销退货行留痕；审计写入失败入队（AUDIT_WRITE_FAILED 唯一补偿点）。"""
    from meta.core.action_executor import AuditLogger
    from meta.core.exception_queue import HuExceptionService

    disposition = params.get('disposition')
    audit = AuditLogger(ds)
    audit.set_user(user_id=params.get('user_id'),
                   user_name=params.get('user_name') or 'system')
    logged = audit.log(
        'sales_order_line', line_id, 'cancel_return_line',
        old_value={'status': before}, new_value={'status': 'closed'},
        extra_data={'order_id': order_id, 'disposition': disposition})
    if logged:
        return
    logger.error('[sales_return] 撤消退货行审计写入失败，已入队: line=%s',
                 line_id)
    HuExceptionService(ds).enqueue(
        stage='audit', error_code='AUDIT_WRITE_FAILED',
        doc_type='sales_order', doc_id=order_id, line_id=line_id,
        payload={'action': 'cancel_return_line', 'status_before': before,
                 'disposition': disposition})


def cancel_return_handler(params: Dict[str, Any],
                          context=None) -> Dict[str, Any]:
    """BO Action：`sales_order.cancel_return`（撤销退货行并释放授权占用）。"""
    inject_user_context()
    params = dict(params or {})
    order_id = params.get('order_id') or params.get('source_order_id')
    if _blank(order_id):
        return _fail('缺少 order_id（退货订单 id）', 'INVALID_ARGUMENT')

    ds = _get_data_source()
    order, error = _require_return_order(ds, order_id,
                                         statuses=_CANCELLABLE_STATUSES)
    if error:
        return error

    raw_ids = list(params.get('line_ids') or [])
    rows = _query(
        ds,
        'SELECT id, line_no, status, qty, qty_authorized '
        'FROM sales_order_lines WHERE order_id = ? '
        "AND COALESCE(status, '') NOT IN ('cancelled', 'closed') "
        'ORDER BY line_no', [order_id], SALES_ORDER_LINES_TABLE)
    if not rows:
        return _fail('退货单 %s 没有可取消的行' % order_id, 'RET_NO_OPEN_LINE')

    if raw_ids:
        wanted = {str(x) for x in raw_ids}
        rows = [row for row in rows if str(row.get('id')) in wanted]
        if not rows:
            return _fail('指定的退货行不存在或已关闭', 'RET_LINE_NOT_FOUND')

    released: List[Dict[str, Any]] = []
    try:
        with _transaction(ds):
            for row in rows:
                line_id = row.get('id')
                quantities = _line_quantities(ds, order_id, line_id)
                if quantities['received'] > 0:
                    raise _ActionAbort(
                        _fail('退货行 %s 已实收 %s，不能撤销；'
                              '请走全拒/退客户闭环'
                              % (line_id, quantities['received']),
                              'RET_LINE_RECEIVED'))
                consumed = _posted_by_disposition(ds, line_id)
                if any(qty > 0 for qty in consumed.values()):
                    raise _ActionAbort(
                        _fail('退货行 %s 已有处置流水，不能撤销' % line_id,
                              'RET_LINE_ALREADY_DISPOSED'))
                authorized = _authorized_qty(row)
                _execute(
                    ds,
                    "UPDATE sales_order_lines SET qty_authorized = 0, "
                    "status = 'closed' WHERE id = ?", [line_id],
                    SALES_ORDER_LINES_TABLE)
                released.append({'line_id': line_id,
                                 'released_qty': float(authorized),
                                 'status_before': row.get('status')})
    except _ActionAbort as exc:
        return exc.result

    # 审计在事务提交后执行：审计走平台库，不能与业务事务同提交，
    # 提前写会在后续行失败回滚时留下假记录。
    for item in released:
        _audit_cancel_return_line(ds, order_id, item['line_id'],
                                  item.get('status_before'), params)

    payload_lines = [{'line_id': item['line_id'],
                      'released_qty': item['released_qty']}
                     for item in released]
    return _ok({'order_id': order_id, 'released': payload_lines,
                'released_qty_total': float(sum(
                    _dec(item['released_qty']) for item in released))},
               '撤销退货行 %d 条' % len(released))
