# -*- coding: utf-8 -*-
"""绩效评估指标取数适配器注册表（spec §11 / §19.1）。

契约:
  - 每个 provider 只负责取数，统一返回
    ``{value, as_of, quality_flag, source_doc_type, source_doc_id,
    source_doc_no, unit}``；
  - 只登记有真实数据源的 provider，缺数据的编码不注册（spec §19.7-1）；
  - 无数据返回 ``value=None`` + ``quality_flag='missing'``，禁止默认填充；
  - provider 编码按 ``对象类型.指标`` 命名，与 ``evaluation_indicators.provider_code`` 对齐。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from meta.core.rounding import round_amount

SUPPLIER = 'supplier'
CUSTOMER = 'customer'
ITEM = 'item'

ERROR_PROVIDER_NOT_FOUND = 'EVALUATION_PROVIDER_NOT_FOUND'
ERROR_SUBJECT_NOT_FOUND = 'EVALUATION_PROVIDER_SUBJECT_NOT_FOUND'
ERROR_CONTEXT_INVALID = 'EVALUATION_PROVIDER_CONTEXT_INVALID'


class ProviderError(ValueError):
    """取数适配器错误（携带稳定错误码）。"""

    def __init__(self, code: str, message: str,
                 field_name: Optional[str] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.field_name = field_name or ''


def _loads(value: Any, default: Any) -> Any:
    if value in (None, ''):
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


@dataclass
class MetricContext:
    """一次取数的上下文（评估对象 + 数据窗口）。"""

    object_type: str
    period_start: str
    period_end: str
    plan_id: Optional[int] = None
    supplier_relation_id: Optional[int] = None
    supplier_party_id: Optional[int] = None
    customer_relation_id: Optional[int] = None
    item_id: Optional[int] = None
    subject_snapshot: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_subject(cls, object_type: str, subject: Dict[str, Any],
                     period_start: str, period_end: str,
                     plan_id: Optional[int] = None) -> 'MetricContext':
        snapshot = _loads(subject.get('subject_snapshot'), {}) or {}
        return cls(
            object_type=object_type,
            period_start=period_start,
            period_end=period_end,
            plan_id=plan_id,
            supplier_relation_id=subject.get('supplier_relation_id'),
            supplier_party_id=snapshot.get('supplier_party_id'),
            customer_relation_id=subject.get('customer_relation_id'),
            item_id=subject.get('item_id'),
            subject_snapshot=snapshot,
        )


def _value(value: Any, ctx: MetricContext, unit: Optional[str] = None,
           quality_flag: str = 'ok', as_of: Optional[str] = None,
           source_doc_type: Optional[str] = None,
           source_doc_id: Any = None,
           source_doc_no: Any = None) -> Dict[str, Any]:
    return {
        'value': value,
        'as_of': _date_only(as_of) or ctx.period_end,
        'quality_flag': quality_flag,
        'source_doc_type': source_doc_type,
        'source_doc_id': source_doc_id,
        'source_doc_no': source_doc_no,
        'unit': unit,
    }


def _date_only(value: Any) -> Optional[str]:
    if value in (None, ''):
        return None
    return str(value)[:10]


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _round4(value: Any) -> float:
    """指标值统一舍入口径（ROUND_HALF_UP，存储 4 位，spec §19.4）。"""
    return float(round_amount(value, 4))


class MetricProvider:
    """指标取数适配器基类。"""

    code = ''
    object_type = ''
    unit: Optional[str] = None
    description = ''

    def fetch(self, ctx: MetricContext,
              params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        raise NotImplementedError

    def as_dict(self) -> Dict[str, Any]:
        return {
            'code': self.code,
            'object_type': self.object_type,
            'unit': self.unit,
            'description': self.description,
        }

    def _doc_no(self, table: str, column: str,
                doc_id: Any) -> Optional[str]:
        """按 id 回查来源单据号（聚合里的 MAX(单号) 与 MAX(id) 不保证同源）。"""
        if doc_id in (None, ''):
            return None
        rows = self.ds.query(
            'SELECT %s AS doc_no FROM %s WHERE id = ?' % (column, table),
            [doc_id])
        return rows[0]['doc_no'] if rows else None

    def _ensure_context(self, ctx: MetricContext) -> None:
        if ctx.object_type != self.object_type:
            raise ProviderError(
                ERROR_CONTEXT_INVALID,
                'provider %s 只支持 %s 对象' % (self.code, self.object_type),
                'object_type')
        if not ctx.period_start or not ctx.period_end:
            raise ProviderError(
                ERROR_CONTEXT_INVALID, '缺少评估数据窗口', 'period_start')


class _SupplierProvider(MetricProvider):
    object_type = SUPPLIER

    def resolve_party_id(self, ctx: MetricContext) -> int:
        if ctx.supplier_party_id not in (None, ''):
            return int(ctx.supplier_party_id)
        if ctx.supplier_relation_id in (None, ''):
            raise ProviderError(
                ERROR_CONTEXT_INVALID, '缺少供应商关系 id',
                'supplier_relation_id')
        rows = self.ds.query(
            'SELECT party2_id FROM party_relations WHERE id = ?',
            [ctx.supplier_relation_id])
        if not rows or rows[0].get('party2_id') in (None, ''):
            raise ProviderError(
                ERROR_SUBJECT_NOT_FOUND,
                '供应商关系 id=%s 不存在' % ctx.supplier_relation_id,
                'supplier_relation_id')
        return int(rows[0]['party2_id'])

    # 收货类 provider 共用的取数窗口
    _DELIVERY_SQL = (
        'SELECT '
        ' COALESCE(SUM(l.arrived_qty), 0) AS arrived_qty,'
        ' COALESCE(SUM(l.rejected_qty), 0) AS rejected_qty,'
        ' COALESCE(SUM(CASE WHEN date(d.planned_date) '
        '  <= date(s.promised_date) THEN l.arrived_qty ELSE 0 END), 0)'
        '  AS on_time_qty,'
        ' MAX(d.planned_date) AS last_date,'
        ' MAX(d.id) AS last_delivery_id '
        'FROM delivery_lines l '
        'JOIN deliveries d ON d.id = l.delivery_id '
        'JOIN purchase_order_schedules s ON s.id = l.schedule_id '
        "WHERE d.from_party_id = ? AND d.doc_type = 'purchase_delivery' "
        "  AND d.direction = 'inbound' AND d.status = 'posted' "
        '  AND date(d.planned_date) >= date(?) '
        '  AND date(d.planned_date) <= date(?)'
    )


class OnTimeDeliveryProvider(_SupplierProvider):
    code = 'supplier.otd'
    unit = '%'
    description = '按收货计划准时率（收货日期 <= 承诺日期）'

    def fetch(self, ctx: MetricContext,
              params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        self._ensure_context(ctx)
        party_id = self.resolve_party_id(ctx)
        rows = self.ds.query(
            self._DELIVERY_SQL,
            [party_id, ctx.period_start, ctx.period_end])
        row = dict(rows[0]) if rows else {}
        total = _num(row.get('arrived_qty'))
        if total <= 0:
            return _value(None, ctx, self.unit, 'missing')
        on_time = _num(row.get('on_time_qty'))
        return _value(
            _round4(on_time / total * 100.0), ctx, self.unit, 'ok',
            as_of=row.get('last_date'), source_doc_type='receipt',
            source_doc_id=row.get('last_delivery_id'),
            source_doc_no=self._doc_no(
                'deliveries', 'delivery_no', row.get('last_delivery_id')))


class QualityRejectRateProvider(_SupplierProvider):
    code = 'supplier.quality_reject_rate'
    unit = '%'
    description = '来料拒收率（拒收数量 / 收货数量，越低越好）'

    def fetch(self, ctx: MetricContext,
              params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        self._ensure_context(ctx)
        party_id = self.resolve_party_id(ctx)
        rows = self.ds.query(
            self._DELIVERY_SQL,
            [party_id, ctx.period_start, ctx.period_end])
        row = dict(rows[0]) if rows else {}
        arrived = _num(row.get('arrived_qty'))
        if arrived <= 0:
            return _value(None, ctx, self.unit, 'missing')
        rejected = _num(row.get('rejected_qty'))
        return _value(
            _round4(rejected / arrived * 100.0), ctx, self.unit, 'ok',
            as_of=row.get('last_date'), source_doc_type='receipt',
            source_doc_id=row.get('last_delivery_id'),
            source_doc_no=self._doc_no(
                'deliveries', 'delivery_no', row.get('last_delivery_id')))


class InvoiceExceptionRateProvider(_SupplierProvider):
    code = 'supplier.invoice_exception_rate'
    unit = '%'
    description = '发票匹配异常率（匹配异常发票 / 有效发票，越低越好）'

    def fetch(self, ctx: MetricContext,
              params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        self._ensure_context(ctx)
        party_id = self.resolve_party_id(ctx)
        rows = self.ds.query(
            'SELECT COUNT(*) AS total_count,'
            ' COALESCE(SUM(CASE WHEN match_status IS NULL '
            "  OR match_status <> 'matched' THEN 1 ELSE 0 END), 0)"
            '  AS exception_count,'
            ' MAX(invoice_date) AS last_date,'
            ' MAX(id) AS last_invoice_id '
            'FROM vendor_invoices '
            'WHERE supplier_party_id = ? '
            "  AND status NOT IN ('draft', 'cancelled', 'reversed') "
            '  AND date(invoice_date) >= date(?) '
            '  AND date(invoice_date) <= date(?)',
            [party_id, ctx.period_start, ctx.period_end])
        row = dict(rows[0]) if rows else {}
        total = _num(row.get('total_count'))
        if total <= 0:
            return _value(None, ctx, self.unit, 'missing')
        exceptions = _num(row.get('exception_count'))
        return _value(
            _round4(exceptions / total * 100.0), ctx, self.unit, 'ok',
            as_of=row.get('last_date'), source_doc_type='vendor_invoice',
            source_doc_id=row.get('last_invoice_id'),
            source_doc_no=self._doc_no(
                'vendor_invoices', 'invoice_no',
                row.get('last_invoice_id')))


class ItemSpendProvider(MetricProvider):
    code = 'item.spend'
    object_type = ITEM
    unit = None
    description = '评估窗口内物料采购净额（单币种时返回订单币种单位）'

    def fetch(self, ctx: MetricContext,
              params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        self._ensure_context(ctx)
        if ctx.item_id in (None, ''):
            raise ProviderError(
                ERROR_CONTEXT_INVALID, '缺少物料 id', 'item_id')
        rows = self.ds.query(
            'SELECT COUNT(*) AS line_count,'
            ' COALESCE(SUM(l.net_amount), 0) AS spend,'
            ' COUNT(DISTINCT o.currency_id) AS currency_count,'
            ' MAX(c.code) AS currency_code,'
            ' MAX(o.order_date) AS last_date,'
            ' MAX(o.id) AS last_order_id '
            'FROM purchase_order_lines l '
            'JOIN purchase_orders o ON o.id = l.order_id '
            'LEFT JOIN currencies c ON c.id = o.currency_id '
            'WHERE l.item_id = ? '
            "  AND o.status NOT IN ('draft', 'cancelled') "
            '  AND date(o.order_date) >= date(?) '
            '  AND date(o.order_date) <= date(?)',
            [ctx.item_id, ctx.period_start, ctx.period_end])
        row = dict(rows[0]) if rows else {}
        if _num(row.get('line_count')) <= 0:
            return _value(None, ctx, self.unit, 'missing')
        spend = _round4(row.get('spend'))
        unit = (row.get('currency_code')
                if _num(row.get('currency_count')) == 1 else None)
        return _value(
            spend, ctx, unit, 'ok',
            as_of=row.get('last_date'), source_doc_type='purchase_order',
            source_doc_id=row.get('last_order_id'),
            source_doc_no=self._doc_no(
                'purchase_orders', 'order_no', row.get('last_order_id')))


def _bind(provider_cls, data_source) -> MetricProvider:
    provider = provider_cls()
    provider.ds = data_source
    return provider


_PROVIDER_CLASSES = {
    OnTimeDeliveryProvider.code: OnTimeDeliveryProvider,
    QualityRejectRateProvider.code: QualityRejectRateProvider,
    InvoiceExceptionRateProvider.code: InvoiceExceptionRateProvider,
    ItemSpendProvider.code: ItemSpendProvider,
}


def list_providers(object_type: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    result = {}
    for code, cls in _PROVIDER_CLASSES.items():
        if object_type and cls.object_type != object_type:
            continue
        result[code] = cls().as_dict()
    return result


def get_provider(code: str, data_source) -> MetricProvider:
    provider_cls = _PROVIDER_CLASSES.get(code)
    if provider_cls is None:
        raise ProviderError(
            ERROR_PROVIDER_NOT_FOUND, '未注册的取数器: %s' % code,
            'provider_code')
    return _bind(provider_cls, data_source)


def fetch_metric(code: str, ctx: MetricContext, data_source,
                 params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return get_provider(code, data_source).fetch(ctx, params)


def fetch_for_indicator(indicator: Dict[str, Any], ctx: MetricContext,
                        data_source) -> Optional[Dict[str, Any]]:
    """按指标 ``provider_code`` 取数；人工指标返回 None。"""
    code = str(indicator.get('provider_code') or '').strip()
    if not code:
        return None
    params = _loads(indicator.get('source_params'), {}) or {}
    return fetch_metric(code, ctx, data_source, params)


def fetch_values(indicators: List[Dict[str, Any]], ctx: MetricContext,
                 data_source) -> Dict[Any, Dict[str, Any]]:
    """批量取数，返回 ``{indicator_id: metric_value}``；人工指标跳过。"""
    values: Dict[Any, Dict[str, Any]] = {}
    for indicator in indicators:
        metric = fetch_for_indicator(indicator, ctx, data_source)
        if metric is not None:
            values[indicator.get('id')] = metric
    return values