# -*- coding: utf-8 -*-
"""[MODULE] 销售发票服务 —— 金额精度/税额/红字行/借项与挂账行

[DESCRIPTION] 从 customer_invoice_service.py 抽离（P1-③ 拆分），供 CustomerInvoiceService 继承。
方法体为原样搬迁，逻辑零变更。
"""
import logging
from decimal import Decimal
from typing import Any, Dict, List, Optional

from meta.core.amount_kernel import compute_line
from meta.core.currency_convert import resolve_currency_meta
from meta.core.rounding import is_valid_rounding_mode, normalize_decimals, round_amount
from meta.services.customer_invoice.constants import (
    SOURCE_MANUAL,
    DEFAULT_LINE_TYPE_CODE,
    EPSILON,
    DEFAULT_DECIMALS,
    TRANSIT_AMOUNT_PLACES
)
from meta.services.customer_invoice.common import (
    CustomerInvoiceError,
    _to_decimal,
    _round,
    _blank
)

logger = logging.getLogger('meta.services.customer_invoice_service')


class InvoiceAmountMixin:
    """金额精度/税额/红字行/借项与挂账行。"""

    def _currency_decimals(self, currency_id: Any) -> int:
        """读币种精度（唯一真源 currencies.decimal_places），异常回退 2 位。

        [WP4/FR-016] 统一走租户作用域 helper `resolve_currency_meta`（返回
        id/code/decimal_places），不再直写无租户谓词的 raw SQL。
        """
        if _blank(currency_id):
            return DEFAULT_DECIMALS
        try:
            meta = resolve_currency_meta(self.ds, currency_id)
        except Exception as exc:  # 表缺失/连接异常不得阻断开票
            logger.warning('[customer_invoice] 读取币种精度失败 currency=%s: %s',
                           currency_id, exc)
            return DEFAULT_DECIMALS
        if not meta:
            return DEFAULT_DECIMALS
        return normalize_decimals(meta.get('decimal_places'))

    def _tax_rounding_mode(self, tax_code_id: Any) -> str:
        """税码舍入方向（唯一真源 tax_codes.rounding → 字典 rounding_mode）。

        与订单金额服务同口径（spec D-06）：缺失 / 非法配置回落 'round'
        （half-up），不阻断开票。同一服务实例内按 tax_code 缓存，避免逐行查库。
        """
        if _blank(tax_code_id):
            return 'round'
        cache = self.__dict__.setdefault('_tax_rounding_cache', {})
        key = str(tax_code_id)
        if key in cache:
            return cache[key]
        mode = 'round'
        try:
            rows = self.ds.query(
                'SELECT rounding FROM tax_codes WHERE id = ?', [tax_code_id])
        except Exception as exc:  # 表缺失/连接异常不得阻断开票
            logger.warning('[customer_invoice] 读取税码舍入方向失败 tax_code=%s: %s',
                           tax_code_id, exc)
            rows = []
        if rows:
            raw = rows[0].get('rounding')
            if is_valid_rounding_mode(raw):
                mode = str(raw).strip().lower()
        cache[key] = mode
        return mode

    @staticmethod
    def _source_net(line: Dict[str, Any]) -> Optional[Decimal]:
        """来源净额快照：订单 / 价目表取价行以已落净额为准。

        判定口径 = price_source ∈ {order, pricing} + 净额快照非零 + 非按金额开票。
        改价行（price_source=manual）与手工行必须由 qty × unit_price 重建，
        否则覆盖后的单价会被来源净额快照掩盖。
        """
        if str(line.get('price_source') or '') not in ('order', 'pricing'):
            return None
        if str(line.get('billing_basis') or '') == 'amount':
            return None
        snapshot = _to_decimal(line.get('net_amount'))
        if abs(snapshot) <= EPSILON:
            return None
        return snapshot

    @staticmethod
    def _rebuild_net(line: Dict[str, Any]) -> Decimal:
        """按行算术重建净额（qty × unit_price + 抬头分摊），用于舍入差对账。"""
        qty = _to_decimal(line.get('qty'))
        unit_price = _to_decimal(line.get('unit_price'))
        return (qty * unit_price
                + _to_decimal(line.get('header_discount_amount'))
                + _to_decimal(line.get('header_surcharge_amount')))

    def _finalize_line(self, line: Dict[str, Any], validate: bool = True,
                       decimals: Optional[int] = None) -> Dict[str, Any]:
        """行金额定稿：来源净额优先，统一按币种精度舍入。

        来源净额优先的原因：订单行 net_amount 已含抬头折扣/附加费分摊，
        用 qty × unit_price 重建会把分摊额与部分开票比例抹平（P0 金额错误）。
        """
        decimals = normalize_decimals(
            DEFAULT_DECIMALS if decimals is None else decimals)
        qty = _to_decimal(line.get('qty'))
        unit_price = _to_decimal(line.get('unit_price'))
        rate = _to_decimal(line.get('tax_rate_percent'))
        net = self._source_net(line)
        if net is None:
            net = self._rebuild_net(line)
        net = round_amount(net, decimals)
        if validate:
            line = self._apply_line_type_rules(line, net)
        values = compute_line(
            Decimal('1'), net, tax_rate=rate, decimals=decimals,
            rounding='round',
            tax_rounding=self._tax_rounding_mode(line.get('tax_code_id')))
        line['qty'] = qty
        line['unit_price'] = unit_price
        line['net_amount'] = values['net_amount']
        line['tax_amount'] = values['tax_amount']
        line['gross_amount'] = values['gross_amount']
        base_price = line.get('order_unit_price')
        if base_price is None:
            line['price_diff_amount'] = Decimal('0')
        else:
            line['price_diff_amount'] = round_amount(
                (unit_price - _to_decimal(base_price)) * qty, decimals)
        return line

    def _order_line_basis(self, order_line: Dict[str, Any],
                          qty: Any) -> Dict[str, Decimal]:
        """订单行 → 本次开票行的净额基数（按数量比例拆抬头分摊）。

        全额开票直接取订单行快照；部分开票按 `本次数量 / 订单数量` 比例拆分，
        保证多张发票的分摊额合计不重复也不遗漏。
        """
        qty_decimal = _to_decimal(qty)
        order_qty = _to_decimal(order_line.get('qty'))
        ratio = Decimal('1')
        if order_qty > EPSILON and qty_decimal < order_qty - EPSILON:
            ratio = qty_decimal / order_qty
        # 过渡精度 10 位，落库前由 _finalize_line 按币种精度归一
        return {
            'net_amount': _round(
                _to_decimal(order_line.get('net_amount')) * ratio,
                TRANSIT_AMOUNT_PLACES),
            'header_discount_amount': _round(
                _to_decimal(order_line.get('header_discount_amount')) * ratio,
                TRANSIT_AMOUNT_PLACES),
            'header_surcharge_amount': _round(
                _to_decimal(order_line.get('header_surcharge_amount')) * ratio,
                TRANSIT_AMOUNT_PLACES),
        }

    def _normalize_credit_requests(self,
                                   payload: Dict[str, Any],
                                   lines: List[Dict[str, Any]]
                                   ) -> List[tuple]:
        """归一贷项行请求：`lines` / `line_ids` / 缺省全量 → (行, qty, amount)。"""
        by_id = {int(line['id']): line for line in lines}
        raw = payload.get('lines')
        if raw:
            requests = list(raw)
        elif payload.get('line_ids'):
            requests = [{'invoice_line_id': item}
                        for item in payload['line_ids']]
        else:
            requests = [{'invoice_line_id': line['id']} for line in lines]
        if not requests:
            raise CustomerInvoiceError(
                '贷项至少需要一行', field_name='lines',
                rule='INVOICE_SOURCE_INVALID')

        normalized = []
        for item in requests:
            item = dict(item or {})
            line_id = item.get('invoice_line_id')
            if _blank(line_id):
                line_id = item.get('line_id')
            line = by_id.get(int(line_id or 0))
            if line is None:
                raise CustomerInvoiceError(
                    '贷项行不属于原发票', field_name='invoice_line_id',
                    rule='INVOICE_SOURCE_MISMATCH')
            qty = item.get('qty')
            amount = item.get('amount')
            if not _blank(qty) and not _blank(amount):
                raise CustomerInvoiceError(
                    '贷项行数量与金额只能二选一', field_name='qty',
                    rule='INVOICE_CREDIT_AMOUNT_INVALID')
            normalized.append((
                line,
                None if _blank(qty) else _to_decimal(qty, 'qty'),
                None if _blank(amount) else _to_decimal(amount, 'amount')))
        return normalized

    def _assert_credit_quota(self, line: Dict[str, Any], qty: Any,
                             amount: Any,
                             credited: Dict[str, Dict[str, Decimal]]
                             ) -> tuple:
        """行级累计可贷额度校验（R-INV-20）；返回最终 (qty, amount)。"""
        used = credited.get(str(line['id'])) or {}
        remaining_qty = _round(
            abs(_to_decimal(line.get('qty')))
            - _to_decimal(used.get('qty', Decimal('0'))), 4)
        remaining_amount = _round(
            abs(_to_decimal(line.get('net_amount')))
            - _to_decimal(used.get('net', Decimal('0'))), 4)

        if qty is None and amount is None:
            if remaining_qty > EPSILON:
                return remaining_qty, None
            if remaining_amount > EPSILON:
                return None, remaining_amount
            raise CustomerInvoiceError(
                '原发票行可贷额度已用尽（数量 %s / 金额 %s）'
                % (remaining_qty, remaining_amount),
                field_name='invoice_line_id',
                rule='INVOICE_CREDIT_EXCEEDED')

        if qty is not None:
            if qty <= 0:
                raise CustomerInvoiceError(
                    '贷项数量必须大于 0', field_name='qty',
                    rule='INVOICE_CREDIT_AMOUNT_INVALID')
            if qty > remaining_qty + EPSILON:
                raise CustomerInvoiceError(
                    '贷项数量超过原行可贷额度（剩余 %s / 本次 %s）'
                    % (remaining_qty, qty), field_name='qty',
                    rule='INVOICE_CREDIT_EXCEEDED')
            return qty, None

        if amount <= 0:
            raise CustomerInvoiceError(
                '贷项金额必须大于 0', field_name='amount',
                rule='INVOICE_CREDIT_AMOUNT_INVALID')
        if amount > remaining_amount + EPSILON:
            raise CustomerInvoiceError(
                '贷项金额超过原行可贷额度（剩余 %s / 本次 %s）'
                % (remaining_amount, amount), field_name='amount',
                rule='INVOICE_CREDIT_EXCEEDED')
        return None, amount

    def _negate_line(self, line: Dict[str, Any], line_no: int,
                     *, qty: Any = None, amount: Any = None,
                     direction: int = -1) -> Dict[str, Any]:
        """原发票行 → 逆向行；符号由单据 direction 决定（<0 为负数）。

        支持按数量 / 金额部分冲销（R-INV-24）。
        """
        sign = -1 if int(direction or 1) < 0 else 1
        orig_qty = _to_decimal(line.get('qty'))
        orig_net = _to_decimal(line.get('net_amount'))
        orig_tax = _to_decimal(line.get('tax_amount'))
        orig_diff = _to_decimal(line.get('price_diff_amount'))
        unit_price = _to_decimal(line.get('unit_price'))
        percent = line.get('billing_percent')
        base_amount = line.get('billing_base_amount')
        full = qty is None and amount is None

        if full:
            credit_qty = abs(orig_qty)
            credit_net = abs(orig_net)
            credit_tax = abs(orig_tax)
            credit_diff = abs(orig_diff)
            credit_gross = abs(_to_decimal(line.get('gross_amount')))
        else:
            if qty is not None:
                credit_qty = _round(qty, 4)
                credit_net = _round(
                    credit_qty * abs(unit_price), TRANSIT_AMOUNT_PLACES)
                if abs(orig_net) > EPSILON and abs(orig_qty) > EPSILON:
                    # 原行净额已含抬头折扣/附加费分摊，按数量比例冲销更贴近来源事实
                    credit_net = _round(
                        abs(orig_net) * credit_qty / abs(orig_qty),
                        TRANSIT_AMOUNT_PLACES)
            else:
                credit_net = _round(amount, TRANSIT_AMOUNT_PLACES)
                ratio = (credit_net / abs(orig_net)
                         if abs(orig_net) > EPSILON else Decimal('0'))
                credit_qty = (_round(abs(orig_qty) * ratio, 4)
                              if abs(orig_qty) > EPSILON else Decimal('0'))
            ratio = (credit_net / abs(orig_net)
                     if abs(orig_net) > EPSILON else Decimal('0'))
            # R-INV-24：税额按原行 tax/net 比例换算（过渡精度，落库前按币种精度归一）
            credit_tax = _round(abs(orig_tax) * ratio, TRANSIT_AMOUNT_PLACES)
            credit_diff = _round(abs(orig_diff) * ratio, TRANSIT_AMOUNT_PLACES)
            credit_gross = _round(credit_net + credit_tax, TRANSIT_AMOUNT_PLACES)
            # 单价保持原行基准价（净额快照已按比例拆分），
            # 使 qty × unit_price + 分摊 = 贷项净额 的恒等式继续成立
            if not _blank(percent) and abs(orig_net) > EPSILON:
                percent = _round(abs(_to_decimal(percent)) * ratio, 4)
            if not _blank(base_amount) and abs(orig_net) > EPSILON:
                base_amount = _round(abs(_to_decimal(base_amount)) * ratio, 4)

        # 抬头分摊按冲销比例同步冲回（全额 = 1），保证红字行净额构成可追溯
        alloc_ratio = Decimal('1') if full else ratio
        line_discount = _round(
            _to_decimal(line.get('header_discount_amount')) * alloc_ratio,
            TRANSIT_AMOUNT_PLACES)
        line_surcharge = _round(
            _to_decimal(line.get('header_surcharge_amount')) * alloc_ratio,
            TRANSIT_AMOUNT_PLACES)

        row = {
            'line_no': line_no,
            'line_type_id': line.get('line_type_id'),
            'source_doc_type': line.get('source_doc_type'),
            'source_doc_id': line.get('source_doc_id'),
            'source_line_id': line.get('source_line_id'),
            'shipment_line_id': line.get('shipment_line_id'),
            'schedule_id': line.get('schedule_id'),
            'order_line_id': line.get('order_line_id'),
            'item_id': line.get('item_id'),
            'description': line.get('description'),
            'uom_id': line.get('uom_id'),
            'qty': sign * credit_qty,
            'billing_basis': line.get('billing_basis') or 'quantity',
            'unit_price': unit_price,
            'net_amount': sign * credit_net,
            'tax_code_id': line.get('tax_code_id'),
            'tax_rate_percent': _to_decimal(line.get('tax_rate_percent')),
            'tax_amount': sign * credit_tax,
            'gross_amount': sign * credit_gross,
            'project_id': line.get('project_id'),
            'project_task_id': line.get('project_task_id'),
            'billing_percent': percent,
            'billing_base_amount': base_amount,
            'price_source': line.get('price_source') or 'order',
            'order_unit_price': line.get('order_unit_price'),
            'price_change_reason': line.get('price_change_reason'),
            'price_change_approved_by': line.get('price_change_approved_by'),
            'price_diff_amount': sign * credit_diff,
            'header_discount_amount': sign * line_discount,
            'header_surcharge_amount': sign * line_surcharge,
            'calc_result_id': line.get('calc_result_id'),
            'source_rate_record_id': line.get('source_rate_record_id'),
            'price_trace': line.get('price_trace'),
            'price_override_reason_code': line.get('price_override_reason_code'),
            'original_invoice_line_id': line.get('id'),
        }
        return row

    def _build_on_account_line(self, item: Dict[str, Any],
                               line_no: int) -> Dict[str, Any]:
        """on-account 贷项行：行键全空、负数净额（R-INV-21）。"""
        item = dict(item or {})
        for key in ('original_invoice_line_id', 'shipment_line_id',
                    'schedule_id', 'order_line_id', 'source_line_id',
                    'source_doc_id'):
            if not _blank(item.get(key)):
                raise CustomerInvoiceError(
                    'on-account 贷项行不得引用来源单据（%s）' % key,
                    field_name=key, rule='INVOICE_ON_ACCOUNT_LINE_INVALID')

        qty = _to_decimal(item.get('qty') or 1, 'qty')
        uom_id = item.get('uom_id')
        if _blank(uom_id):
            raise CustomerInvoiceError(
                'on-account 贷项行必须填写计量单位', field_name='uom_id',
                rule='INVOICE_ON_ACCOUNT_LINE_INVALID')
        tax_code_id = item.get('tax_code_id')
        if _blank(tax_code_id):
            raise CustomerInvoiceError(
                'on-account 贷项行必须填写税码', field_name='tax_code_id',
                rule='INVOICE_ON_ACCOUNT_LINE_INVALID')
        unit_price = item.get('unit_price')
        if _blank(unit_price):
            net = _to_decimal(item.get('net_amount'), 'net_amount')
            unit_price = net / qty if qty else Decimal('0')
        unit_price = _to_decimal(unit_price, 'unit_price')
        # 中间金额保留过渡精度，落库边界由 _finalize_line 按币种精度舍入
        net = _round(qty * unit_price, TRANSIT_AMOUNT_PLACES)
        if net >= -EPSILON:
            raise CustomerInvoiceError(
                'on-account 贷项行金额必须为负', field_name='net_amount',
                rule='INVOICE_ON_ACCOUNT_LINE_INVALID')

        rate = _to_decimal(item.get('tax_rate_percent') or 0,
                           'tax_rate_percent')
        tax = _round(net * rate / Decimal('100'), TRANSIT_AMOUNT_PLACES)
        type_id, _ = self._resolve_line_type(item.get('line_type_id'))
        return {
            'line_no': line_no,
            'line_type_id': type_id,
            'source_doc_type': SOURCE_MANUAL,
            'source_doc_id': None,
            'source_line_id': None,
            'shipment_line_id': None,
            'schedule_id': None,
            'order_line_id': None,
            'item_id': item.get('item_id'),
            'description': (item.get('description') or 'On-account 贷项'),
            'uom_id': uom_id,
            'qty': qty,
            'billing_basis': 'amount',
            'unit_price': unit_price,
            'net_amount': net,
            'tax_code_id': item.get('tax_code_id'),
            'tax_rate_percent': rate,
            'tax_amount': tax,
            'gross_amount': _round(net + tax, TRANSIT_AMOUNT_PLACES),
            'project_id': item.get('project_id'),
            'project_task_id': None,
            'billing_percent': None,
            'billing_base_amount': None,
            'price_source': 'manual',
            'order_unit_price': None,
            'price_change_reason': item.get('price_change_reason'),
            'price_change_approved_by': None,
            'price_diff_amount': Decimal('0'),
            'original_invoice_line_id': None,
        }

    def _build_debit_line(self, item: Dict[str, Any], line_no: int,
                          header: Dict[str, Any]) -> Dict[str, Any]:
        """借项行：正数金额 + 可选订单行只读引用（不校验/不消耗开票额度）。"""
        item = dict(item or {})
        if _blank(item.get('description')):
            raise CustomerInvoiceError(
                '借项行必须填写描述', field_name='description',
                rule='INVOICE_DEBIT_LINE_SOURCE_INVALID')
        if _blank(item.get('uom_id')):
            raise CustomerInvoiceError(
                '借项行必须填写计量单位', field_name='uom_id',
                rule='INVOICE_DEBIT_LINE_SOURCE_INVALID')
        if _blank(item.get('tax_code_id')):
            raise CustomerInvoiceError(
                '借项行必须填写税码', field_name='tax_code_id',
                rule='INVOICE_DEBIT_LINE_SOURCE_INVALID')

        order_line_id = None
        if not _blank(item.get('order_line_id')):
            order_line = self._load_order_line(item['order_line_id'])
            order = (self._load_order(order_line.get('order_id'))
                     if order_line else None)
            if (order is None
                    or str(order.get('customer_account_id'))
                    != str(header.get('customer_account_id'))
                    or str(order.get('currency_id'))
                    != str(header.get('currency_id'))):
                raise CustomerInvoiceError(
                    '借项引用的订单行不存在或与客户 / 币种不一致',
                    field_name='order_line_id',
                    rule='INVOICE_DEBIT_LINE_SOURCE_INVALID')
            order_line_id = order_line['id']

        qty = _to_decimal(item.get('qty') if not _blank(item.get('qty')) else 1)
        if qty <= 0:
            raise CustomerInvoiceError('借项行数量必须大于 0', field_name='qty',
                                       rule='INVOICE_QTY_EXCEEDED')
        unit_price = item.get('unit_price')
        if _blank(unit_price):
            unit_price = _to_decimal(item.get('net_amount')) / qty
        # 入参兼容 `tax_rate`（0.13 小数口径）与 `tax_rate_percent`（13）
        rate = item.get('tax_rate_percent')
        if _blank(rate):
            rate = _to_decimal(item.get('tax_rate') or 0)
            if rate <= 1:
                rate = rate * Decimal('100')
        else:
            rate = _to_decimal(rate)

        line = {
            'line_no': line_no,
            'line_type_id': self._default_type_id(DEFAULT_LINE_TYPE_CODE,
                                                  'line'),
            'source_doc_type': SOURCE_MANUAL,
            'source_doc_id': None,
            'source_line_id': None,
            'shipment_line_id': None,
            'schedule_id': None,
            'order_line_id': order_line_id,
            'item_id': item.get('item_id'),
            'description': item.get('description'),
            'uom_id': item.get('uom_id'),
            'qty': qty,
            'billing_basis': 'amount',
            'unit_price': _to_decimal(unit_price),
            'net_amount': Decimal('0'),
            'tax_code_id': item.get('tax_code_id'),
            'tax_rate_percent': rate,
            'tax_amount': Decimal('0'),
            'gross_amount': Decimal('0'),
            'project_id': item.get('project_id') or header.get('project_id'),
            'project_task_id': None,
            'billing_percent': None,
            'billing_base_amount': None,
            'price_source': 'manual',
            'order_unit_price': None,
            'price_change_reason': item.get('price_change_reason'),
            'price_change_approved_by': None,
            'price_diff_amount': Decimal('0'),
            'original_invoice_line_id': None,
        }
        line = self._finalize_line(
            line, validate=True,
            decimals=self._currency_decimals(header.get('currency_id')))
        if _to_decimal(line['net_amount']) <= 0:
            raise CustomerInvoiceError(
                '借项行金额必须为正', field_name='net_amount',
                rule='INVOICE_LINE_AMOUNT_INVALID')
        return line
