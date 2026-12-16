# -*- coding: utf-8 -*-
"""[MODULE] 销售发票服务 —— 排程/服务确认来源建单与期次行构造

[DESCRIPTION] 从 customer_invoice_service.py 抽离（P1-③ 拆分），供 CustomerInvoiceService 继承。
方法体为原样搬迁，逻辑零变更。
"""
import logging
from decimal import Decimal
from typing import Any, Dict, List

from meta.core.billing_readiness import evaluate, first, quantity_check
from meta.core.data_access import atomic as _atomic
from meta.core.feature_flags import is_enabled
from meta.core.tenant_sql_guard import tenant_condition
from meta.services.customer_invoice.constants import (
    ORDER_TABLE,
    ORDER_LINE_TABLE,
    ORDER_SCHEDULE_TABLE,
    BILLING_PLAN_TABLE,
    SOURCE_PLAN,
    SOURCE_SERVICE,
    BILLING_BASIS_PERCENT,
    DEFAULT_INVOICE_TYPE_CODE,
    DEFAULT_LINE_TYPE_CODE,
    SCHEDULE_BILLING_KIND,
    SCHEDULE_SERVICE_KIND,
    SERVICE_CONFIRMABLE_STATUSES,
    EPSILON,
    TRANSIT_AMOUNT_PLACES,
    PERCENT_TAIL_TOLERANCE
)
from meta.services.customer_invoice.common import (
    CustomerInvoiceError,
    _today,
    _to_decimal,
    _round,
    _round_float,
    _blank,
    _date_text,
)

logger = logging.getLogger('meta.services.customer_invoice_service')

#: [OMS T13] 开票计划新表读写切换开关
SPLIT_BILLING_FLAG = 'oms_split_billing'


def _apply_scope_clauses(sql, clauses):
    params = []
    for clause, extra in clauses:
        if clause:
            sql += ' AND ' + clause
            params += extra
    return sql, params


def _due_schedule_select(ds):
    s_clause, s_extra = tenant_condition(
        ORDER_SCHEDULE_TABLE, ds, column_prefix='s.')
    ol_clause, ol_extra = tenant_condition(
        ORDER_LINE_TABLE, ds, column_prefix='ol.')
    o_clause, o_extra = tenant_condition(
        ORDER_TABLE, ds, column_prefix='o.')
    select_sql = (
        "SELECT o.order_no, ol.line_no, s.id AS schedule_id, "
        "       s.schedule_no, s.promised_date, s.order_id, "
        "       s.line_id, s.promised_qty, "
        "       s.billing_percent AS billing_percent, "
        "       s.billing_fixed_amount AS billing_fixed_amount, "
        "       COALESCE(ol.net_amount, 0) AS net_amount, "
        "       ROUND(COALESCE(s.billing_fixed_amount, "
        "                   COALESCE(s.billing_percent, 0) / 100.0 "
        "                   * COALESCE(ol.net_amount, 0)), 4) AS period_amount, "
        "       COALESCE(s.billed_amount, 0) AS billed_amount, "
        "       ROUND(COALESCE(s.billing_fixed_amount, "
        "                   COALESCE(s.billing_percent, 0) / 100.0 "
        "                   * COALESCE(ol.net_amount, 0)) "
        "             - COALESCE(s.billed_amount, 0), 4) AS remaining_amount, "
        "       COALESCE(s.billing_status, 'none') AS billing_status, "
        "       s.status AS schedule_status, o.status AS order_status "
        "  FROM %s s "
        "  JOIN %s ol ON ol.id = s.line_id "
        "  JOIN %s o  ON o.id = ol.order_id "
        " WHERE s.schedule_kind = ? "
        "   AND s.status IN ('planned', 'confirmed') "
        "   AND COALESCE(s.billing_status, 'none') != 'full' "
        "   AND ol.billing_relevance = 'plan' "
        "   AND s.promised_date <= ? "
        "   AND o.status IN ('confirmed', 'closed')"
        % (ORDER_SCHEDULE_TABLE, ORDER_LINE_TABLE, ORDER_TABLE))
    count_sql = (
        'SELECT COUNT(*) AS total FROM %s s '
        '  JOIN %s ol ON ol.id = s.line_id '
        '  JOIN %s o  ON o.id = ol.order_id '
        " WHERE s.schedule_kind = ? "
        "   AND s.status IN ('planned', 'confirmed') "
        "   AND COALESCE(s.billing_status, 'none') != 'full' "
        "   AND ol.billing_relevance = 'plan' "
        '   AND s.promised_date <= ? '
        "   AND o.status IN ('confirmed', 'closed')"
        % (ORDER_SCHEDULE_TABLE, ORDER_LINE_TABLE, ORDER_TABLE))
    clauses = [(s_clause, s_extra), (ol_clause, ol_extra), (o_clause, o_extra)]
    return select_sql, count_sql, clauses


def _due_plan_select(ds):
    p_clause, p_extra = tenant_condition(
        BILLING_PLAN_TABLE, ds, column_prefix='p.')
    ol_clause, ol_extra = tenant_condition(
        ORDER_LINE_TABLE, ds, column_prefix='ol.')
    o_clause, o_extra = tenant_condition(
        ORDER_TABLE, ds, column_prefix='o.')
    select_sql = (
        "SELECT o.order_no, ol.line_no, p.id AS schedule_id, "
        "       p.plan_no AS schedule_no, p.due_date AS promised_date, "
        "       ol.order_id AS order_id, p.order_line_id AS line_id, "
        "       NULL AS promised_qty, "
        "       p.billing_percent AS billing_percent, "
        "       p.billing_fixed_amount AS billing_fixed_amount, "
        "       COALESCE(ol.net_amount, 0) AS net_amount, "
        "       ROUND(COALESCE(p.billing_fixed_amount, "
        "                   COALESCE(p.billing_percent, 0) / 100.0 "
        "                   * COALESCE(ol.net_amount, 0)), 4) AS period_amount, "
        "       COALESCE(p.billed_amount, 0) AS billed_amount, "
        "       ROUND(COALESCE(p.billing_fixed_amount, "
        "                   COALESCE(p.billing_percent, 0) / 100.0 "
        "                   * COALESCE(ol.net_amount, 0)) "
        "             - COALESCE(p.billed_amount, 0), 4) AS remaining_amount, "
        "       CASE p.billing_status WHEN 'billed' THEN 'full' "
        "            ELSE 'none' END AS billing_status, "
        "       CASE p.billing_status WHEN 'cancelled' THEN 'cancelled' "
        "            ELSE 'planned' END AS schedule_status, "
        "       o.status AS order_status "
        "  FROM %s p "
        "  JOIN %s ol ON ol.id = p.order_line_id "
        "  JOIN %s o  ON o.id = ol.order_id "
        " WHERE p.billing_status = 'planned' "
        "   AND ol.billing_relevance = 'plan' "
        "   AND p.due_date <= ? "
        "   AND o.status IN ('confirmed', 'closed')"
        % (BILLING_PLAN_TABLE, ORDER_LINE_TABLE, ORDER_TABLE))
    count_sql = (
        'SELECT COUNT(*) AS total FROM %s p '
        '  JOIN %s ol ON ol.id = p.order_line_id '
        '  JOIN %s o  ON o.id = ol.order_id '
        " WHERE p.billing_status = 'planned' "
        "   AND ol.billing_relevance = 'plan' "
        '   AND p.due_date <= ? '
        "   AND o.status IN ('confirmed', 'closed')"
        % (BILLING_PLAN_TABLE, ORDER_LINE_TABLE, ORDER_TABLE))
    clauses = [(p_clause, p_extra), (ol_clause, ol_extra), (o_clause, o_extra)]
    return select_sql, count_sql, clauses


class ScheduleSourceMixin:
    """排程/服务确认来源建单与期次行构造。"""

    def create_from_schedule(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """从开票计划期次生成草稿发票（一期可分次 / 多期合并一张）。"""
        payload = dict(payload or {})
        raw_lines = list(payload.get('lines') or [])
        schedule_ids = payload.get('schedule_ids') or []
        if not isinstance(schedule_ids, (list, tuple, set)):
            schedule_ids = [schedule_ids]
        if not schedule_ids and not _blank(payload.get('source_doc_id')):
            schedule_ids = [payload.get('source_doc_id')]

        sources = []
        if raw_lines:
            for item in raw_lines:
                item = dict(item or {})
                schedule_id = (item.get('schedule_id')
                               or item.get('source_line_id')
                               or item.get('source_doc_id'))
                sources.append((schedule_id, item.get('billing_percent')))
        else:
            sources.extend((schedule_id, None) for schedule_id in schedule_ids)

        normalized = []
        order_ids = set()
        # 同一期次可拆多行：按 schedule_id 累计，建单阶段就拦住超额草稿
        period_totals: Dict[str, Decimal] = {}
        period_sources: Dict[str, Any] = {}
        for schedule_id, percent in sources:
            schedule = self._require_billing_schedule(schedule_id)
            order_line = self._require_order_line(schedule.get('line_id'))
            order_ids.add(schedule.get('order_id'))
            self._assert_relevance(order_line, expected='plan')
            line = self._build_line_from_schedule(
                schedule, order_line, percent)
            key = str(schedule.get('id'))
            period_sources.setdefault(key, (schedule, order_line))
            period_totals[key] = period_totals.get(key, Decimal('0')) + \
                _to_decimal(line.get('net_amount'))
            normalized.append(line)

        for key, total in period_totals.items():
            schedule, order_line = period_sources[key]
            period_amount = self._schedule_period_amount(schedule, order_line)
            remaining = _round(period_amount - _to_decimal(
                schedule.get('billed_amount')), 4)
            reason = first(evaluate([quantity_check(
                'INVOICE_PLAN_EXCEEDED',
                '同一期次累计开票金额 %s 超过剩余金额 %s' % (
                    _round(total, 4), remaining),
                total, remaining, tolerance=EPSILON, field='schedule_id')]))
            if reason:
                raise CustomerInvoiceError(reason['message'],
                                           field_name=reason['field'],
                                           rule=reason['code'])

        if not normalized:
            raise CustomerInvoiceError(
                '没有可开票的开票计划期次', field_name='schedule_ids',
                rule='INVOICE_SOURCE_INVALID')
        if len(order_ids) != 1:
            raise CustomerInvoiceError(
                '一张发票只能来自同一销售订单的开票计划',
                field_name='schedule_ids', rule='INVOICE_PLAN_ORDER_MISMATCH')

        order = self._require_billable_order(next(iter(order_ids)))
        header_payload = dict(payload)
        for key in ('lines', 'schedule_ids', 'source_doc_id'):
            header_payload.pop(key, None)
        header_payload.update(self._header_snapshot_from_order(order))
        header_payload['document_type_id'] = (
            payload.get('document_type_id')
            or self._default_type_id(DEFAULT_INVOICE_TYPE_CODE, 'header'))
        header = self.prepare_header(header_payload)

        with _atomic(self.ds):
            invoice_id = self._insert_header(header)
            line_ids = self._insert_lines(invoice_id, normalized)
            totals = self._recalc_impl(invoice_id)
        logger.info('[customer_invoice] create_from_schedule id=%s no=%s '
                    'order=%s lines=%s', invoice_id, header['invoice_no'],
                    order.get('id'), len(line_ids))
        return {'id': invoice_id, 'invoice_no': header['invoice_no'],
                'status': header['status'], 'order_id': order.get('id'),
                'line_ids': line_ids, 'amounts': totals}

    def create_from_service_confirmation(self, payload: Dict[str, Any]
                                         ) -> Dict[str, Any]:
        """从已兑现服务期次生成草稿发票（服务确认 → 发票）。

        事实源：`sales_order_schedules` 中 schedule_kind='service' 且
        status='completed' 的期次；确认量取 promised_qty（可用
        `lines[].qty` 覆盖为本次分期确认量），单价取所属订单行 unit_price，
        行净额 = 确认量 × 单价；可开票上限 = 期次金额 − 已开票金额。
        """
        payload = dict(payload or {})
        raw_lines = list(payload.get('lines') or [])
        schedule_ids = payload.get('schedule_ids') or []
        if not isinstance(schedule_ids, (list, tuple, set)):
            schedule_ids = [schedule_ids]
        if not schedule_ids and not _blank(payload.get('source_doc_id')):
            schedule_ids = [payload.get('source_doc_id')]

        sources = []
        if raw_lines:
            for item in raw_lines:
                item = dict(item or {})
                schedule_id = (item.get('schedule_id')
                               or item.get('source_line_id')
                               or item.get('source_doc_id'))
                sources.append((schedule_id, item.get('qty')))
        else:
            sources.extend((schedule_id, None) for schedule_id in schedule_ids)

        normalized = []
        order_ids = set()
        # 同一期次可拆多行：按 schedule_id 累计，建单阶段就拦住超额草稿
        period_totals: Dict[str, Decimal] = {}
        period_sources: Dict[str, Any] = {}
        for schedule_id, qty in sources:
            schedule = self._require_service_schedule(schedule_id)
            order_line = self._require_order_line(schedule.get('line_id'))
            order_ids.add(schedule.get('order_id'))
            self._assert_relevance(order_line, expected='plan')
            line = self._build_line_from_service_schedule(
                schedule, order_line, qty)
            key = str(schedule.get('id'))
            period_sources.setdefault(key, (schedule, order_line))
            period_totals[key] = period_totals.get(key, Decimal('0')) + \
                _to_decimal(line.get('net_amount'))
            normalized.append(line)

        for key, total in period_totals.items():
            schedule, order_line = period_sources[key]
            period_amount = self._service_schedule_amount(schedule, order_line)
            remaining = _round(period_amount - _to_decimal(
                schedule.get('billed_amount')), 4)
            reason = first(evaluate([quantity_check(
                'INVOICE_SERVICE_EXCEEDED',
                '同一服务期次累计开票金额 %s 超过剩余金额 %s' % (
                    _round(total, 4), remaining),
                total, remaining, tolerance=EPSILON, field='schedule_id')]))
            if reason:
                raise CustomerInvoiceError(reason['message'],
                                           field_name=reason['field'],
                                           rule=reason['code'])

        if not normalized:
            raise CustomerInvoiceError(
                '没有可开票的服务确认期次', field_name='schedule_ids',
                rule='INVOICE_SOURCE_INVALID')
        if len(order_ids) != 1:
            raise CustomerInvoiceError(
                '一张发票只能来自同一销售订单的服务确认期次',
                field_name='schedule_ids',
                rule='INVOICE_SERVICE_ORDER_MISMATCH')

        order = self._require_billable_order(next(iter(order_ids)))
        header_payload = dict(payload)
        for key in ('lines', 'schedule_ids', 'source_doc_id'):
            header_payload.pop(key, None)
        header_payload.update(self._header_snapshot_from_order(order))
        header_payload['document_type_id'] = (
            payload.get('document_type_id')
            or self._default_type_id(DEFAULT_INVOICE_TYPE_CODE, 'header'))
        header = self.prepare_header(header_payload)

        with _atomic(self.ds):
            invoice_id = self._insert_header(header)
            line_ids = self._insert_lines(invoice_id, normalized)
            totals = self._recalc_impl(invoice_id)
        logger.info('[customer_invoice] create_from_service_confirmation '
                    'id=%s no=%s order=%s lines=%s', invoice_id,
                    header['invoice_no'], order.get('id'), len(line_ids))
        return {'id': invoice_id, 'invoice_no': header['invoice_no'],
                'status': header['status'], 'order_id': order.get('id'),
                'line_ids': line_ids, 'amounts': totals}

    # ------------------------------------------------------------ 到期清单

    def list_due_schedules(self, as_of: Any = None, order_id: Any = None,
                           page: int = 1, page_size: int = 50
                           ) -> Dict[str, Any]:
        """到期开票期次只读清单（不产生任何写操作）。"""
        as_of_text = _date_text(as_of) if not _blank(as_of) else _today()
        use_plan = is_enabled(SPLIT_BILLING_FLAG)
        if use_plan:
            base_select, base_count, clauses = _due_plan_select(self.ds)
            base_params: List[Any] = [as_of_text]
        else:
            base_select, base_count, clauses = _due_schedule_select(self.ds)
            base_params = [SCHEDULE_BILLING_KIND, as_of_text]
        select, scope_params = _apply_scope_clauses(base_select, clauses)
        count_sql, _ = _apply_scope_clauses(base_count, clauses)
        params: List[Any] = base_params + scope_params
        count_params: List[Any] = base_params + scope_params
        where = ''
        if not _blank(order_id):
            where = ' AND ol.order_id = ?'
            params.append(order_id)
            count_params.append(order_id)
        try:
            page = max(int(page or 1), 1)
        except (TypeError, ValueError):
            page = 1
        try:
            page_size = int(page_size or 50)
        except (TypeError, ValueError):
            page_size = 50
        page_size = min(max(page_size, 1), 500)
        offset = (page - 1) * page_size

        rows = self.ds.query(
            select + where
            + ' ORDER BY promised_date, order_no, schedule_no'
            + ' LIMIT ? OFFSET ?',
            params + [page_size, offset])
        count_rows = self.ds.query(count_sql + where, count_params)
        total = int((count_rows[0] if count_rows else {}).get('total') or 0)
        items = []
        for row in rows:
            item = dict(row)
            item['period_amount'] = _round_float(
                item.get('period_amount') or 0)
            item['billed_amount'] = _round_float(
                item.get('billed_amount') or 0)
            item['remaining_amount'] = _round_float(
                item.get('remaining_amount') or 0)
            items.append(item)
        return {'items': items, 'total': total, 'page': page,
                'page_size': page_size, 'as_of': as_of_text}

    @staticmethod
    def _schedule_period_amount(schedule: Dict[str, Any],
                                order_line: Dict[str, Any]) -> Decimal:
        """期次金额：固定金额优先，否则 ROUND(开票比例 / 100 × 订单行净额, 4)。"""
        fixed = schedule.get('billing_fixed_amount')
        if not _blank(fixed):
            return _round(_to_decimal(fixed), 4)
        base = _to_decimal(order_line.get('net_amount'))
        percent = _to_decimal(schedule.get('billing_percent'))
        return _round(base * percent / Decimal('100'), 4)

    def _require_service_schedule(self, schedule_id: Any) -> Dict[str, Any]:
        """服务期次校验：kind 必须是 service，且只有已兑现（completed）可开票。"""
        schedule = self._load_source_schedule(schedule_id)
        if not schedule:
            raise CustomerInvoiceError(
                '服务计划期次不存在（id=%s）' % schedule_id,
                field_name='schedule_id', rule='INVOICE_SOURCE_INVALID')
        if schedule.get('schedule_kind') != SCHEDULE_SERVICE_KIND:
            raise CustomerInvoiceError(
                '计划行不是服务计划（kind=%s）' % schedule.get('schedule_kind'),
                field_name='schedule_id', rule='INVOICE_SERVICE_STATE_INVALID')
        if schedule.get('status') not in SERVICE_CONFIRMABLE_STATUSES:
            raise CustomerInvoiceError(
                '服务计划期次状态 %s 未确认（需 completed）'
                % schedule.get('status'),
                field_name='schedule_id', rule='INVOICE_SERVICE_STATE_INVALID')
        return schedule

    @staticmethod
    def _service_schedule_amount(schedule: Dict[str, Any],
                                 order_line: Dict[str, Any]) -> Decimal:
        """服务期次金额 = ROUND(承诺量 × 订单行单价, 4)（服务按数量确认口径）。"""
        qty = _to_decimal(schedule.get('promised_qty'))
        unit_price = _to_decimal(order_line.get('unit_price'))
        return _round(qty * unit_price, 4)

    def _build_line_from_service_schedule(self, schedule: Dict[str, Any],
                                          order_line: Dict[str, Any],
                                          qty_override: Any = None
                                          ) -> Dict[str, Any]:
        """服务确认行快照：确认量 × 订单行单价；上限为期次剩余金额。"""
        unit_price = _to_decimal(order_line.get('unit_price'))
        period_amount = self._service_schedule_amount(schedule, order_line)
        billed = _to_decimal(schedule.get('billed_amount'))
        remaining = _round(period_amount - billed, 4)
        if remaining <= EPSILON:
            raise CustomerInvoiceError(
                '服务计划期次已开满（期金额 %s）' % period_amount,
                field_name='schedule_id', rule='INVOICE_SERVICE_EXCEEDED')
        if unit_price <= EPSILON:
            raise CustomerInvoiceError(
                '订单行单价为 0，无法按服务确认开票',
                field_name='unit_price', rule='INVOICE_SERVICE_QTY_INVALID')

        if _blank(qty_override):
            # 缺省确认量 = 期次承诺量，但不能超过剩余金额折算量
            qty = min(_to_decimal(schedule.get('promised_qty')),
                      _round(remaining / unit_price, 4))
        else:
            qty = _to_decimal(qty_override, 'qty')
        if qty <= 0:
            raise CustomerInvoiceError(
                '服务确认数量必须大于 0',
                field_name='qty', rule='INVOICE_SERVICE_QTY_INVALID')

        net = _round(qty * unit_price, 4)
        if net > remaining + EPSILON:
            raise CustomerInvoiceError(
                '服务确认金额 %s 超过期次剩余金额 %s' % (net, remaining),
                field_name='qty', rule='INVOICE_SERVICE_EXCEEDED')

        # 服务确认不重复分摊抬头折扣/附加费（订单行单价即含分摊后口径）
        return {
            'line_no': None,
            'line_type_id': self._default_type_id(DEFAULT_LINE_TYPE_CODE, 'line'),
            'source_doc_type': SOURCE_SERVICE,
            'source_doc_id': schedule.get('order_id'),
            'source_line_id': schedule.get('id'),
            'shipment_line_id': None,
            'schedule_id': schedule.get('id'),
            'order_line_id': None,
            'item_id': order_line.get('item_id'),
            'description': (order_line.get('description')
                            or '物料#%s' % order_line.get('item_id')),
            'uom_id': order_line.get('uom_id'),
            'qty': qty,
            'billing_basis': 'quantity',
            'unit_price': unit_price,
            'net_amount': net,
            'header_discount_amount': Decimal('0'),
            'header_surcharge_amount': Decimal('0'),
            'tax_code_id': order_line.get('tax_code_id'),
            'tax_rate_percent': order_line.get('tax_rate_percent'),
            'tax_amount': Decimal('0'),
            'gross_amount': Decimal('0'),
            'project_id': order_line.get('project_id'),
            'project_task_id': order_line.get('project_task_id'),
            'billing_percent': None,
            'billing_base_amount': period_amount,
            'price_source': 'order',
            # 服务确认不做改价，参考价留空 → price_diff_amount 恒 0
            'order_unit_price': None,
            'price_change_reason': None,
            'price_change_approved_by': None,
            'original_invoice_line_id': None,
        }

    def _build_line_from_schedule(self, schedule: Dict[str, Any],
                                  order_line: Dict[str, Any],
                                  percent_override: Any = None
                                  ) -> Dict[str, Any]:
        base = _to_decimal(order_line.get('net_amount'))
        period_amount = self._schedule_period_amount(schedule, order_line)
        billed = _to_decimal(schedule.get('billed_amount'))
        # 计划域金额（期金额 / 已开票）已是 4 位口径，这里只作差，不再二次量化
        remaining = period_amount - billed
        if remaining <= EPSILON:
            raise CustomerInvoiceError(
                '开票计划期次已开满（期金额 %s）' % period_amount,
                field_name='schedule_id', rule='INVOICE_PLAN_EXCEEDED')

        if _blank(percent_override):
            net = remaining
        else:
            percent = _to_decimal(percent_override, 'billing_percent')
            if percent <= 0 or percent > 100:
                raise CustomerInvoiceError(
                    '开票比例必须在 (0, 100] 区间',
                    field_name='billing_percent',
                    rule='INVOICE_PLAN_PERCENT_INVALID')
            remaining_percent = (remaining * Decimal('100') / base
                                 if base > 0 else Decimal('0'))
            if percent > remaining_percent + EPSILON:
                raise CustomerInvoiceError(
                    '开票比例 %s 超过期次剩余比例 %s' % (
                        percent, _round(remaining_percent, 4)),
                    field_name='billing_percent',
                    rule='INVOICE_PLAN_PERCENT_INVALID')
            # 中间金额保留全精度，落库边界由 _finalize_line 按币种精度舍入一次
            net = base * percent / Decimal('100')
            if abs(net - remaining) <= PERCENT_TAIL_TOLERANCE:
                net = remaining

        line_percent = (_round(net * Decimal('100') / base, 4)
                        if base > 0 else Decimal('0'))
        # spec FR-002 规则 5：期次行同步拆分订单行抬头折扣/附加费（Σ行 = 头）
        ratio = (net / base) if base > 0 else Decimal('0')
        line_discount = _round(
            _to_decimal(order_line.get('header_discount_amount')) * ratio,
            TRANSIT_AMOUNT_PLACES)
        line_surcharge = _round(
            _to_decimal(order_line.get('header_surcharge_amount')) * ratio,
            TRANSIT_AMOUNT_PLACES)
        return {
            'line_no': None,
            'line_type_id': self._default_type_id(DEFAULT_LINE_TYPE_CODE, 'line'),
            'source_doc_type': SOURCE_PLAN,
            'source_doc_id': schedule.get('order_id'),
            'source_line_id': schedule.get('id'),
            'shipment_line_id': None,
            'schedule_id': schedule.get('id'),
            'order_line_id': None,
            'item_id': order_line.get('item_id'),
            'description': (order_line.get('description')
                            or '物料#%s' % order_line.get('item_id')),
            'uom_id': order_line.get('uom_id'),
            'qty': Decimal('1'),
            'billing_basis': BILLING_BASIS_PERCENT,
            # 单价 = 净额 − 折扣 − 附加费，保证 1×unit_price + 分摊 = 净额 恒等
            'unit_price': net - line_discount - line_surcharge,
            'net_amount': net,
            'header_discount_amount': line_discount,
            'header_surcharge_amount': line_surcharge,
            'tax_code_id': order_line.get('tax_code_id'),
            'tax_rate_percent': order_line.get('tax_rate_percent'),
            'tax_amount': Decimal('0'),
            'gross_amount': Decimal('0'),
            'project_id': order_line.get('project_id'),
            'project_task_id': order_line.get('project_task_id'),
            'billing_percent': line_percent,
            'billing_base_amount': base,
            'price_source': 'order',
            # spec §5.3：plan 不做改价，参考价留空 → price_diff_amount 恒 0
            'order_unit_price': None,
            'price_change_reason': None,
            'price_change_approved_by': None,
            'original_invoice_line_id': None,
        }

    def _apply_schedule_billed(self, schedule_id: Any, delta: Decimal,
                               sign: int) -> None:
        """条件回写期次已开票金额并重算 billing_status（影响行数必须为 1）。

        期次金额按 kind 分派：billing → 比例/固定金额；service → 承诺量 × 单价。
        """
        loaded = self._load_source_schedule(schedule_id)
        is_service = (loaded or {}).get('schedule_kind') == SCHEDULE_SERVICE_KIND
        if is_service:
            schedule = self._require_service_schedule(schedule_id)
            order_line = self._require_order_line(schedule.get('line_id'))
            period_amount = self._service_schedule_amount(schedule, order_line)
            exceeded_rule = 'INVOICE_SERVICE_EXCEEDED'
        else:
            schedule = self._require_billing_schedule(schedule_id)
            order_line = self._require_order_line(schedule.get('line_id'))
            period_amount = self._schedule_period_amount(schedule, order_line)
            exceeded_rule = 'INVOICE_PLAN_EXCEEDED'
        value = self._db_value(_round(abs(delta), 4))
        period = self._db_value(period_amount)
        use_plan = (not is_service) and is_enabled(SPLIT_BILLING_FLAG)
        table = BILLING_PLAN_TABLE if use_plan else ORDER_SCHEDULE_TABLE
        scope, scope_params = ('', [])
        if use_plan:
            scope, scope_params = tenant_condition(table, self.ds)
        tenant_sql = (' AND %s' % scope) if scope else ''
        if sign > 0:
            cursor = self.ds.execute(
                'UPDATE %s SET billed_amount = ROUND(COALESCE(billed_amount, 0) + ?, 4) '
                'WHERE id = ? AND ROUND(COALESCE(billed_amount, 0) + ?, 4) <= ? + 0.0001%s'
                % (table, tenant_sql),
                [value, schedule_id, value, period] + scope_params)
            if int(getattr(cursor, 'rowcount', 0) or 0) != 1:
                raise CustomerInvoiceError(
                    '开票计划期次回写失败：累计开票金额将超过期金额 %s'
                    % period_amount,
                    field_name='schedule_id', rule=exceeded_rule)
        else:
            cursor = self.ds.execute(
                'UPDATE %s SET billed_amount = ROUND(COALESCE(billed_amount, 0) - ?, 4) '
                'WHERE id = ? AND ROUND(COALESCE(billed_amount, 0) - ?, 4) >= -0.0001%s'
                % (table, tenant_sql),
                [value, schedule_id, value] + scope_params)
            if int(getattr(cursor, 'rowcount', 0) or 0) != 1:
                raise CustomerInvoiceError(
                    '开票计划期次红冲回滚失败（id=%s）' % schedule_id,
                    field_name='schedule_id', rule=exceeded_rule)

        rows = self.ds.query(
            'SELECT billed_amount FROM %s WHERE id = ?%s'
            % (table, tenant_sql), [schedule_id] + scope_params)
        billed = _to_decimal((rows[0] if rows else {}).get('billed_amount'))
        if billed >= period_amount - EPSILON:
            status = 'billed' if use_plan else 'full'
        elif billed > EPSILON:
            status = 'planned' if use_plan else 'partial'
        else:
            status = 'planned' if use_plan else 'none'
        self.ds.execute(
            'UPDATE %s SET billing_status = ? WHERE id = ?%s'
            % (table, tenant_sql), [status, schedule_id] + scope_params)
