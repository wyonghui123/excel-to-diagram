# -*- coding: utf-8 -*-
"""[MODULE] 销售发票服务 —— 期次生成/计费回写/血缘边与会计事件

[DESCRIPTION] 从 customer_invoice_service.py 抽离（P1-③ 拆分），供 CustomerInvoiceService 继承。
方法体为原样搬迁，逻辑零变更。
"""
import logging
from decimal import Decimal
from typing import Any, Dict, List

from meta.core.feature_flags import is_enabled
from meta.core.qty_counter import QtyCounterError, increment
from meta.core.rounding import normalize_decimals, round_amount
from meta.core.schedule_generator import plan_periods
from meta.core.tenant_sql_guard import tenant_condition
from meta.services.customer_invoice.constants import (
    SHIPMENT_LINE_TABLE,
    ORDER_TABLE,
    ORDER_LINE_TABLE,
    ORDER_SCHEDULE_TABLE,
    BILLING_PLAN_TABLE,
    SOURCE_SERVICE,
    SOURCE_RETURN_SHIPMENT,
    SOURCE_CONSIGNMENT_CONSUMPTION,
    DOC_FLOW_RULE_ID,
    PLAN_DOC_FLOW_RULE_ID,
    SERVICE_DOC_FLOW_RULE_ID,
    CONSIGNMENT_DOC_FLOW_RULE_ID,
    SCHEDULE_BILLING_KIND,
    SCHEDULE_SERVICE_KIND,
    CREDIT_DOC_FLOW_RULE_ID,
    RETURN_DOC_FLOW_RULE_ID,
    EPSILON,
    DEFAULT_DECIMALS
)
from meta.services.customer_invoice.common import (
    CustomerInvoiceError,
    _now,
    _to_decimal,
    _round,
    _round_float,
    _blank,
    _date_text
)

#: [OMS T13] 开票计划新表读写切换开关
SPLIT_BILLING_FLAG = 'oms_split_billing'

logger = logging.getLogger('meta.services.customer_invoice_service')


class InvoiceBillingMixin:
    """期次生成/计费回写/血缘边与会计事件。"""

    def _generate_schedules(self, header: Dict[str, Any],
                            gross: Decimal) -> List[Dict[str, Any]]:
        """按付款条件生成期次：尾差归最后一期，Σ=gross（R-INV-21/26）。"""
        payment_term_id = header.get('payment_term_id')
        term = None
        term_lines = []
        if not _blank(payment_term_id):
            term = self._load_payment_term(payment_term_id)
            if term is not None:
                term_lines = self._load_payment_term_lines(payment_term_id)
        if not term or not term_lines:
            periods = [{
                'ratio': Decimal('100'),
                'due_date': _date_text(header['invoice_date']),
                'payment_term_line_id': None,
            }]
        else:
            periods = self._build_periods(term, term_lines,
                                          header['invoice_date'])

        invoice_date_text = _date_text(header['invoice_date'])
        for period in periods:
            if period['due_date'] < invoice_date_text:
                raise CustomerInvoiceError(
                    '期次到期日 %s 早于发票日期 %s'
                    % (period['due_date'], invoice_date_text),
                    field_name='payment_term_id',
                    rule='INVOICE_TERM_INVALID')

        decimals = self._currency_decimals(header.get('currency_id'))
        amounts = self._allocate_amounts(gross, periods, decimals)
        total = sum((item['amount'] for item in amounts), Decimal('0'))
        if abs(total - gross) > EPSILON:
            raise CustomerInvoiceError(
                '期次金额合计 %s 不等于发票价税合计 %s' % (total, gross),
                field_name='gross_amount', rule='INVOICE_AMOUNT_MISMATCH')

        now = _now()
        rows = []
        for index, item in enumerate(amounts):
            row = {
                'invoice_id': header['id'],
                'schedule_no': index + 1,
                'payment_term_line_id': item['payment_term_line_id'],
                'ratio_percent': _round_float(item['ratio'], 4),
                'due_date': item['due_date'],
                # 期次金额按币种精度落库（spec D-07），非固定 4 位
                'amount': float(round_amount(item['amount'], decimals)),
                'amount_applied': 0,
                'status': 'open',
                'created_at': now,
                'updated_at': now,
            }
            row['id'] = self._insert_schedule(row)
            rows.append(row)
        return rows

    def _build_periods(self, term: Dict[str, Any], term_lines: List[Dict[str, Any]],
                       invoice_date: Any) -> List[Dict[str, Any]]:
        from meta.services.payment_term_guard_service import PaymentTermGuardError
        from meta.services.payment_term_schedule_service import (
            compute_due_date, resolve_base_date)
        try:
            base = resolve_base_date(term, invoice_date)
            periods = []
            for line in sorted(term_lines, key=lambda r: int(r.get('seq') or 0)):
                periods.append({
                    'ratio': _to_decimal(line.get('percentage')),
                    'due_date': compute_due_date(base, line).strftime('%Y-%m-%d'),
                    'payment_term_line_id': line.get('id'),
                })
        except PaymentTermGuardError as error:
            raise CustomerInvoiceError(
                str(error), field_name='payment_term_id',
                rule='INVOICE_TERM_INVALID') from error
        return periods

    def _allocate_amounts(self, gross: Decimal,
                          periods: List[Dict[str, Any]],
                          decimals: int = DEFAULT_DECIMALS
                          ) -> List[Dict[str, Any]]:
        """前 N-1 期按比例舍入到**币种精度**，最后一期吸收尾差；非正期次顺延合并。

        算法唯一实现 = `core.schedule_generator.plan_periods`（CAP-02），
        本方法只负责把期次元数据按 `index` 回挂。
        """
        plan = plan_periods(
            gross, [period['ratio'] for period in periods],
            decimals=decimals, skip_non_positive=True)
        return [dict(periods[item['index']], amount=item['amount'],
                     ratio=item['ratio']) for item in plan]

    # ================================================================ 回写

    def _apply_billed(self, lines: List[Dict[str, Any]], sign: int) -> None:
        """条件回写 billed_qty / billed_amount；任一失败整单回滚（R-INV-16）。

        Wave B：plan 行不写订单行 billed_qty，按 schedule_id 聚合净额后
        条件回写期次 billed_amount（累计不得超过期金额）。
        """
        plan_deltas: Dict[str, Decimal] = {}
        # 数量条件回写统一走 CAP-28 内核：单条 UPDATE + rowcount 判定，禁止先查后写

        for line in lines:
            qty = _to_decimal(line.get('qty'))
            net = _to_decimal(line.get('net_amount'))
            schedule_id = line.get('schedule_id')
            if not _blank(schedule_id):
                key = str(schedule_id)
                plan_deltas[key] = (plan_deltas.get(key, Decimal('0'))
                                    + abs(_round(net, 4)))
                continue
            signed_qty = abs(qty) if sign > 0 else -abs(qty)
            signed_net = abs(net) if sign > 0 else -abs(net)
            shipment_line_id = line.get('shipment_line_id')
            order_line_id = line.get('order_line_id')
            if not _blank(shipment_line_id):
                try:
                    increment(
                        self.ds, table=SHIPMENT_LINE_TABLE, row_id=shipment_line_id,
                        column='billed_qty', delta=signed_qty,
                        limit_expr='qty', decimals=4,
                        rule='INVOICE_QTY_EXCEEDED')
                except QtyCounterError as error:
                    raise CustomerInvoiceError(
                        '发货行已开票数量将超过发货数量',
                        field_name='qty', rule='INVOICE_QTY_EXCEEDED') from error
            if not _blank(order_line_id):
                try:
                    increment(
                        self.ds, table=ORDER_LINE_TABLE, row_id=order_line_id,
                        column='billed_qty', delta=signed_qty,
                        extra={'billed_amount': signed_net},
                        limit_expr='qty', decimals=4,
                        rule='INVOICE_QTY_EXCEEDED')
                except QtyCounterError as error:
                    raise CustomerInvoiceError(
                        '订单行已开票数量将超过订单数量',
                        field_name='qty', rule='INVOICE_QTY_EXCEEDED') from error

        for schedule_id, delta in plan_deltas.items():
            self._apply_schedule_billed(schedule_id, delta, sign)

    def recompute_order_billing(self, order_id: Any) -> Dict[str, Any]:
        if _blank(order_id):
            return {}
        line_clause, line_extra = tenant_condition(ORDER_LINE_TABLE, self.ds)
        order_clause, order_extra = tenant_condition(ORDER_TABLE, self.ds)
        line_sql = (
            "SELECT id, qty, COALESCE(billed_qty, 0) AS billed_qty, "
            "COALESCE(billing_relevance, 'delivery') AS billing_relevance "
            'FROM %s WHERE order_id = ?' % ORDER_LINE_TABLE)
        line_params = [order_id]
        if line_clause:
            line_sql += ' AND ' + line_clause
            line_params += line_extra
        rows = self.ds.query(line_sql, line_params)
        statuses = []
        for row in rows:
            if row.get('billing_relevance') == 'plan':
                statuses.append(self._plan_line_billing_status(row['id']))
                continue
            qty = _to_decimal(row.get('qty'))
            billed = _to_decimal(row.get('billed_qty'))
            if qty > 0 and billed >= qty - EPSILON:
                status = 'full'
            elif billed > EPSILON:
                status = 'partial'
            else:
                status = 'none'
            statuses.append(status)

        if statuses and all(item == 'full' for item in statuses):
            order_status = 'full'
        elif any(item != 'none' for item in statuses):
            order_status = 'partial'
        else:
            order_status = 'none'
        update_sql = (
            'UPDATE %s SET billing_status = ?, billing_derived_at = ? '
            'WHERE id = ?' % ORDER_TABLE)
        update_params = [order_status, _now(), order_id]
        if order_clause:
            update_sql += ' AND ' + order_clause
            update_params += order_extra
        self.ds.execute(update_sql, update_params)
        return {'order_id': int(order_id), 'billing_status': order_status}

    def _plan_line_billing_status(self, order_line_id: Any) -> str:
        """plan 行状态由 billing / service 期次聚合：全部 full 才 full。

        [OMS T13] flag on：service 期次仍读旧表，billing 期次读新表
        `sales_order_billing_plans`（billing_status='billed' → full）。
        """
        if is_enabled(SPLIT_BILLING_FLAG):
            service_rows = self.ds.query(
                "SELECT COALESCE(billed_amount, 0) AS billed_amount, "
                "COALESCE(billing_status, 'none') AS billing_status "
                'FROM %s WHERE line_id = ? AND schedule_kind = ? '
                "AND COALESCE(status, '') != 'cancelled'"
                % ORDER_SCHEDULE_TABLE,
                [order_line_id, SCHEDULE_SERVICE_KIND])
            sql = (
                "SELECT COALESCE(billed_amount, 0) AS billed_amount, "
                "CASE billing_status WHEN 'billed' THEN 'full' "
                "ELSE 'none' END AS billing_status "
                'FROM %s WHERE order_line_id = ? '
                "AND COALESCE(billing_status, '') != 'cancelled'"
                % BILLING_PLAN_TABLE)
            scope, extra = tenant_condition(BILLING_PLAN_TABLE, self.ds)
            if scope:
                sql += ' AND ' + scope
            plan_rows = self.ds.query(sql, [order_line_id] + list(extra))
            rows = list(service_rows) + list(plan_rows)
        else:
            rows = self.ds.query(
                "SELECT COALESCE(billed_amount, 0) AS billed_amount, "
                "COALESCE(billing_status, 'none') AS billing_status "
                'FROM %s WHERE line_id = ? AND schedule_kind IN (?, ?) '
                "AND COALESCE(status, '') != 'cancelled'"
                % ORDER_SCHEDULE_TABLE,
                [order_line_id, SCHEDULE_BILLING_KIND, SCHEDULE_SERVICE_KIND])
        if not rows:
            return 'none'
        if all((row.get('billing_status') or 'none') == 'full' for row in rows):
            return 'full'
        if any(_to_decimal(row.get('billed_amount')) > EPSILON for row in rows):
            return 'partial'
        return 'none'

    def _recompute_orders_for_lines(self, lines: List[Dict[str, Any]]) -> None:
        order_ids = set()
        for line in lines:
            schedule_id = line.get('schedule_id')
            if not _blank(schedule_id):
                schedule = self._load_source_schedule(schedule_id)
                if schedule and not _blank(schedule.get('order_id')):
                    order_ids.add(schedule['order_id'])
                continue
            order_line_id = line.get('order_line_id')
            if _blank(order_line_id):
                continue
            order_line = self._load_order_line(order_line_id)
            if order_line and not _blank(order_line.get('order_id')):
                order_ids.add(order_line['order_id'])
        for order_id in order_ids:
            self.recompute_order_billing(order_id)

    def _write_doc_flow_edges(self, header: Dict[str, Any],
                              lines: List[Dict[str, Any]]) -> None:
        from meta.core.doc_flow_attach import attach_edge
        for line in lines:
            original_line_id = line.get('original_invoice_line_id')
            if not _blank(original_line_id):
                # B7：贷项 / 红字行按原发票行写反向引用边（数量 / 金额取正）
                attach_edge(
                    self.ds, self.platform_ds, CREDIT_DOC_FLOW_RULE_ID,
                    original_line_id, line['id'],
                    abs(float(_to_decimal(line.get('qty')))),
                    target_item=str(line['id']),
                    unit=str(line.get('uom_id') or ''),
                    amount=abs(float(_to_decimal(line.get('net_amount')))),
                    derived_by='customer_invoice_service')
                # Wave C C3：退货发货行 → 贷项行（与上面原票反向边并存）
                if (str(line.get('source_doc_type') or '') == SOURCE_RETURN_SHIPMENT
                        and not _blank(line.get('source_line_id'))):
                    attach_edge(
                        self.ds, self.platform_ds, RETURN_DOC_FLOW_RULE_ID,
                        line.get('source_line_id'), line['id'],
                        abs(float(_to_decimal(line.get('qty')))),
                        target_item=str(line['id']),
                        unit=str(line.get('uom_id') or ''),
                        amount=abs(float(_to_decimal(line.get('net_amount')))),
                        derived_by='customer_invoice_service')
                continue
            schedule_id = line.get('schedule_id')
            if not _blank(schedule_id):
                # Wave B / TBD-11 A：期次 → 发票行（billing 按比例、service 按确认量）
                is_service = (str(line.get('source_doc_type') or '')
                              == SOURCE_SERVICE)
                attach_edge(
                    self.ds, self.platform_ds,
                    SERVICE_DOC_FLOW_RULE_ID if is_service
                    else PLAN_DOC_FLOW_RULE_ID,
                    schedule_id, line['id'],
                    float(_to_decimal(line.get('qty'))),
                    target_item=str(line['id']),
                    unit=str(line.get('uom_id') or ''),
                    amount=float(_to_decimal(line.get('net_amount'))),
                    derived_by='customer_invoice_service')
                continue
            shipment_line_id = line.get('shipment_line_id')
            if _blank(shipment_line_id):
                # 批次 B：客户寄售消耗行 → 发票行（数量 / 金额取正）
                if (str(line.get('source_doc_type') or '')
                        == SOURCE_CONSIGNMENT_CONSUMPTION
                        and not _blank(line.get('source_line_id'))):
                    attach_edge(
                        self.ds, self.platform_ds,
                        CONSIGNMENT_DOC_FLOW_RULE_ID,
                        line.get('source_line_id'), line['id'],
                        abs(float(_to_decimal(line.get('qty')))),
                        target_item=str(line['id']),
                        unit=str(line.get('uom_id') or ''),
                        amount=abs(float(_to_decimal(
                            line.get('net_amount')))),
                        derived_by='customer_invoice_service')
                continue
            attach_edge(
                self.ds, self.platform_ds, DOC_FLOW_RULE_ID,
                shipment_line_id, line['id'],
                float(_to_decimal(line.get('qty'))),
                target_item=str(line['id']),
                unit=str(line.get('uom_id') or ''),
                amount=float(_to_decimal(line.get('net_amount'))),
                derived_by='customer_invoice_service')

    def _emit_accounting_event_hook(self, header: Dict[str, Any]) -> None:
        """D6 未定稿：只留出口，不建表、不发消息。"""
        logger.debug('[customer_invoice] accounting event hook (no-op) id=%s',
                     header.get('id'))
