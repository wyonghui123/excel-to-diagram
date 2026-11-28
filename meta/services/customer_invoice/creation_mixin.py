# -*- coding: utf-8 -*-
"""[MODULE] 销售发票服务 —— 发货/手工/借项/红字/挂账建单入口

[DESCRIPTION] 从 customer_invoice_service.py 抽离（P1-③ 拆分），供 CustomerInvoiceService 继承。
方法体为原样搬迁，逻辑零变更。
"""
import logging
from decimal import Decimal
from typing import Any, Dict

from meta.services.customer_invoice.constants import (
    STATUS_DRAFT,
    STATUS_POSTED,
    DOCUMENT_CATEGORY_INVOICE,
    DOCUMENT_CATEGORY_CREDIT_MEMO,
    DOCUMENT_CATEGORY_DEBIT_MEMO,
    SHIPMENT_BILLABLE_STATUSES,
    RED_INVOICE_TYPE_CODE,
    DEFAULT_INVOICE_TYPE_CODE,
    EPSILON
)
from meta.services.customer_invoice.common import (
    CustomerInvoiceError,
    _today,
    _to_decimal,
    _blank,
    _date_text,
    _atomic
)

logger = logging.getLogger('meta.services.customer_invoice_service')


class InvoiceCreationMixin:
    """发货/手工/借项/红字/挂账建单入口。"""

    def create_from_shipment(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """从发货单生成草稿发票（一发货单可多次部分开票）。"""
        payload = dict(payload or {})
        shipment_id = payload.get('shipment_id')
        shipment = self._require_shipment(shipment_id)
        # R-INV-19：退货发货单禁止正向开票，只能走退货贷项
        if self._shipment_document_category(shipment) == 'return':
            raise CustomerInvoiceError(
                '退货发货单不能正向开票，请使用 create_credit_from_return_shipment',
                field_name='shipment_id',
                rule='INVOICE_RETURN_SHIPMENT_NOT_BILLABLE')
        if shipment.get('status') not in SHIPMENT_BILLABLE_STATUSES:
            raise CustomerInvoiceError(
                '仅已发运 / 已签收的发货单可开票（当前状态：%s）'
                % shipment.get('status'), field_name='shipment_id',
                rule='INVOICE_SHIPMENT_STATE_INVALID')

        order = self._require_order(shipment.get('order_id'))
        arrival_basis = self._uses_arrival_basis(order)
        shipment_lines = self._load_shipment_lines(shipment['id'])
        by_id = {int(line['id']): line for line in shipment_lines}

        requested = payload.get('lines')
        if requested is None:
            if arrival_basis:
                # arrival：AR 以「已过账收货量」为准，行锚 SO 行，不锚发运行
                requested = []
                for line in shipment_lines:
                    so_line_id = line.get('order_line_id')
                    qty = self._received_qty_available(so_line_id)
                    if qty > 0:
                        requested.append({'order_line_id': so_line_id, 'qty': qty})
            else:
                requested = [
                    {'shipment_line_id': line['id'],
                     'qty': self._available_shipment_qty(line)}
                    for line in shipment_lines
                    if self._available_shipment_qty(line) > 0
                ]
        normalized = []
        for item in requested:
            item = dict(item or {})
            if arrival_basis:
                so_line_id = item.get('order_line_id') or item.get('source_line_id')
                order_line = self._require_order_line(so_line_id)
                if str(order_line.get('order_id')) != str(order.get('id')):
                    raise CustomerInvoiceError(
                        '订单行不属于该发货单的销售订单', field_name='order_line_id',
                        rule='INVOICE_SOURCE_MISMATCH')
                qty = item.get('qty')
                if _blank(qty):
                    qty = self._received_qty_available(so_line_id)
                if qty > 0:
                    normalized.append(self._build_line_from_order_line(order_line, qty))
                continue
            shipment_line_id = item.get('shipment_line_id')
            shipment_line = by_id.get(int(shipment_line_id or 0))
            if shipment_line is None:
                raise CustomerInvoiceError(
                    '发货行不存在或不属于该发货单', field_name='shipment_line_id',
                    rule='INVOICE_SOURCE_MISMATCH')
            qty = item.get('qty')
            if _blank(qty):
                qty = self._available_shipment_qty(shipment_line)
            normalized.append(self._build_line_from_shipment_line(
                shipment_line, qty))

        if not normalized:
            raise CustomerInvoiceError('没有可开票的发货行',
                                       field_name='lines',
                                       rule='INVOICE_SOURCE_INVALID')

        header_payload = dict(payload)
        header_payload['shipment_id'] = shipment['id']
        header_payload.update(self._header_snapshot_from_order(order))
        header_payload['document_type_id'] = (
            payload.get('document_type_id')
            or self._default_type_id(DEFAULT_INVOICE_TYPE_CODE, 'header'))
        header = self.prepare_header(header_payload)

        with _atomic(self.ds):
            invoice_id = self._insert_header(header)
            line_ids = self._insert_lines(invoice_id, normalized)
            totals = self._recalc_impl(invoice_id)
        logger.info('[customer_invoice] create_from_shipment id=%s no=%s '
                    'shipment=%s lines=%s', invoice_id, header['invoice_no'],
                    shipment['id'], len(line_ids))
        return {'id': invoice_id, 'invoice_no': header['invoice_no'],
                'status': header['status'], 'shipment_id': shipment['id'],
                'line_ids': line_ids, 'amounts': totals}

    def create_manual(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """手工建单：订单行挑量 / 手工金额行；计划行 fail-closed。"""
        payload = dict(payload or {})
        raw_lines = list(payload.get('lines') or [])
        if not raw_lines:
            raise CustomerInvoiceError('发票至少需要一行', field_name='lines',
                                       rule='INVOICE_SOURCE_INVALID')

        header = self.prepare_header(payload)
        normalized = []
        for item in raw_lines:
            normalized.append(self.validate_line_write(
                item, invoice=header, allow_plan=False))

        with _atomic(self.ds):
            invoice_id = self._insert_header(header)
            line_ids = self._insert_lines(invoice_id, normalized)
            totals = self._recalc_impl(invoice_id)
        logger.info('[customer_invoice] create_manual id=%s no=%s lines=%s',
                    invoice_id, header['invoice_no'], len(line_ids))
        return {'id': invoice_id, 'invoice_no': header['invoice_no'],
                'status': header['status'], 'line_ids': line_ids,
                'amounts': totals}

    def create_debit_memo(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """D2：手工借项通知单草稿（正数金额，订单行只读引用，不进逆向链）。

        类型由平台元数据解析：`scope_bo=customer_invoice, level=header,
        document_role=debit_memo, is_default=1`；缺失 → `INVOICE_TYPE_UNKNOWN`。
        `source_invoice_id` 仅作留痕引用，不改变原发票状态。
        """
        payload = dict(payload or {})
        raw_lines = list(payload.get('lines') or [])
        if not raw_lines:
            raise CustomerInvoiceError(
                '借项通知单至少需要一行', field_name='lines',
                rule='INVOICE_DEBIT_LINE_SOURCE_INVALID')

        header_payload = dict(payload)
        header_payload['customer_account_id'] = (
            payload.get('customer_account_id') or payload.get('customer_id'))
        header_payload.pop('lines', None)
        header_payload['document_type_id'] = self._default_type_by_role(
            DOCUMENT_CATEGORY_DEBIT_MEMO)
        header_payload['reversal_of_invoice_id'] = payload.get(
            'source_invoice_id')
        header_payload['reversal_reason'] = payload.get('reason') or '借项通知单'
        header = self.prepare_header(header_payload)
        meta = self._resolve_document_meta(header['document_type_id'])
        if (meta['document_role'] != DOCUMENT_CATEGORY_DEBIT_MEMO
                or int(meta['direction']) != 1):
            raise CustomerInvoiceError(
                '借项通知单的单据类型必须是 debit_memo / direction=+1',
                field_name='document_type_id', rule='INVOICE_TYPE_UNKNOWN')

        normalized = [self._build_debit_line(item, index, header)
                      for index, item in enumerate(raw_lines, start=1)]
        with _atomic(self.ds):
            invoice_id = self._insert_header(header)
            line_ids = self._insert_lines(invoice_id, normalized)
            totals = self._recalc_impl(invoice_id)
        logger.info('[customer_invoice] create_debit_memo id=%s no=%s lines=%s',
                    invoice_id, header['invoice_no'], len(line_ids))
        return {'id': invoice_id, 'invoice_no': header['invoice_no'],
                'status': header['status'], 'line_ids': line_ids,
                'amounts': totals}

    def create_credit_from_invoice(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """B5 / C4：按已过账原发票生成独立贷项草稿（支持部分数量 / 金额、多次贷项）。

        与 `reverse` 的区别：只生成贷项草稿，不改原单状态、不生成期次、
        不回写 billed；后续 submit/post 走正常状态机（过账时按负方向扣减）。

        `lines` 元素形如 `{invoice_line_id, qty}` 或 `{invoice_line_id, amount}`；
        二者同给 → `INVOICE_CREDIT_AMOUNT_INVALID`，都缺 → 取该行剩余可贷额度。
        行级累计额度只统计已过账贷项（R-INV-20）。
        """
        payload = dict(payload or {})
        source_id = payload.get('source_invoice_id') or payload.get('invoice_id')
        if _blank(source_id):
            raise CustomerInvoiceError(
                '缺少原发票', field_name='source_invoice_id',
                rule='INVOICE_SOURCE_INVALID')
        source = self._require_header(source_id)
        source_role = self._resolve_document_meta(
            source.get('document_type_id')).get('document_role')
        # AC-5.2：贷项来源仅允许正向发票 / 借项单；贷项不得再开贷项
        if source_role not in (DOCUMENT_CATEGORY_INVOICE,
                               DOCUMENT_CATEGORY_DEBIT_MEMO):
            raise CustomerInvoiceError(
                '单据角色 %s 不能作为贷项来源（仅 invoice / debit_memo）'
                % source_role, field_name='source_invoice_id',
                rule='INVOICE_CREDIT_SOURCE_ROLE_INVALID')
        if source.get('status') != STATUS_POSTED:
            raise CustomerInvoiceError(
                '仅已过账发票可创建贷项', field_name='source_invoice_id',
                rule='INVOICE_STATE_INVALID')
        self._assert_no_active_allocation(source['id'])

        credit_date = _date_text(payload.get('invoice_date') or _today())
        source_posting = _date_text(source.get('posting_date')
                                    or source['invoice_date'])
        if credit_date < source_posting:
            raise CustomerInvoiceError(
                '贷项日期不能早于原过账日期 %s' % source_posting,
                field_name='invoice_date',
                rule='INVOICE_POSTING_DATE_INVALID')

        lines = self._load_invoice_lines(source['id'])
        if not lines:
            raise CustomerInvoiceError(
                '原发票没有行，无法创建贷项', field_name='lines',
                rule='INVOICE_SOURCE_INVALID')
        requests = self._normalize_credit_requests(payload, lines)
        credited = self._credited_totals_by_line(
            [line['id'] for line, _, _ in requests])
        credit_type_id = self._default_type_id(RED_INVOICE_TYPE_CODE, 'header')
        credit_direction = self._resolve_document_meta(
            credit_type_id)['direction']
        credit_lines = []
        for index, (line, qty, amount) in enumerate(requests, start=1):
            qty, amount = self._assert_credit_quota(
                line, qty, amount, credited)
            credit_lines.append(self._negate_line(
                line, index, qty=qty, amount=amount,
                direction=credit_direction))

        credit_no = self._allocate_number(credit_date, credit_type_id)

        header = dict(source)
        for key in ('id', 'created_at', 'updated_at', 'created_by',
                    'updated_by', 'invoice_no', 'status', 'posting_date'):
            header.pop(key, None)
        header.update({
            'invoice_no': credit_no,
            'document_type_id': credit_type_id,
            'invoice_date': credit_date,
            'reversal_of_invoice_id': source['id'],
            'reversal_reason': payload.get('reason') or '独立贷项',
            'remark': payload.get('remark'),
            'status': STATUS_DRAFT,
        })
        header = self.prepare_header(header, for_reversal=True)

        with _atomic(self.ds):
            credit_id = self._insert_header(header)
            line_ids = self._insert_lines(credit_id, credit_lines)
            totals = self._recalc_impl(credit_id)
        logger.info('[customer_invoice] credit from invoice=%s -> id=%s no=%s',
                    source['id'], credit_id, header['invoice_no'])
        return {'id': credit_id, 'invoice_no': header['invoice_no'],
                'status': STATUS_DRAFT, 'source_invoice_id': source['id'],
                'line_ids': line_ids, 'amounts': totals}

    def create_credit_from_return_shipment(self,
                                           payload: Dict[str, Any]
                                           ) -> Dict[str, Any]:
        """C3：退货发货单 → 贷项通知单草稿（spec §6.3）。

        退货发货行 → 退货订单行 `reference_line_id` 原订单行 → 已过账正数
        发票行按 FIFO 分配数量 → 负数贷项行；找不到原票行拒绝（R-INV-22）。
        """
        payload = dict(payload or {})
        shipment = self._require_return_shipment(
            payload.get('return_shipment_id')
            or payload.get('shipment_id')
            or payload.get('source_doc_id'))
        return_lines = self._load_return_lines(
            shipment, payload.get('return_line_ids'))
        self._assert_return_lines_not_credited(return_lines)

        origins = []  # [(退货发货行, 原订单行, 数量)]
        requested = {}
        for return_line in return_lines:
            qty = _to_decimal(return_line.get('qty'))
            if qty <= 0:
                raise CustomerInvoiceError(
                    '退货行数量必须大于 0', field_name='return_line_ids',
                    rule='INVOICE_CREDIT_AMOUNT_INVALID')
            order_line = self._load_order_line(return_line.get('order_line_id'))
            if order_line is None or _blank(order_line.get('reference_line_id')):
                raise CustomerInvoiceError(
                    '退货行未引用原销售订单行', field_name='return_line_ids',
                    rule='INVOICE_RETURN_ORIGIN_MISSING')
            original = self._load_order_line(order_line.get('reference_line_id'))
            if original is None:
                raise CustomerInvoiceError(
                    '退货行引用的原订单行不存在',
                    field_name='return_line_ids',
                    rule='INVOICE_RETURN_ORIGIN_MISSING')
            origins.append((return_line, original, qty))
            requested[original['id']] = (
                requested.get(original['id'], Decimal('0')) + qty)

        # R-INV-22：先确认能追溯到已过账原票行，再校验累计退货量
        candidates = self._creditable_candidates(
            list(requested.keys()), payload)
        for original_id, qty in requested.items():
            if not candidates['lines'].get(str(original_id)):
                raise CustomerInvoiceError(
                    '退货行找不到已过账的原发票行',
                    field_name='return_line_ids',
                    rule='INVOICE_RETURN_ORIGIN_MISSING')
            invoiced = self._invoiced_qty_for_order_line(original_id)
            returned = self._returned_qty_for_order_line(original_id)
            if returned + qty > invoiced + EPSILON:
                raise CustomerInvoiceError(
                    '退货数量累计超过原行已开票数量（已退 %s / 已开 %s / 本次 %s）'
                    % (returned, invoiced, qty),
                    field_name='return_line_ids',
                    rule='INVOICE_CREDIT_EXCEEDED')

        source_header = self._require_header(candidates['source_invoice_id'])
        credit_date = _date_text(payload.get('invoice_date') or _today())
        source_posting = _date_text(source_header.get('posting_date')
                                    or source_header['invoice_date'])
        if credit_date < source_posting:
            raise CustomerInvoiceError(
                '贷项日期不能早于原过账日期 %s' % source_posting,
                field_name='invoice_date', rule='INVOICE_POSTING_DATE_INVALID')

        credit_type_id = self._default_type_id(RED_INVOICE_TYPE_CODE, 'header')
        credit_no = self._allocate_number(credit_date, credit_type_id)

        header = dict(source_header)
        for key in ('id', 'created_at', 'updated_at', 'created_by',
                    'updated_by', 'invoice_no', 'status', 'posting_date'):
            header.pop(key, None)
        header.update({
            'invoice_no': credit_no,
            'document_type_id': credit_type_id,
            'invoice_date': credit_date,
            'reversal_of_invoice_id': source_header['id'],
            'reversal_reason': payload.get('reason') or '客户退货',
            'remark': payload.get('remark'),
            'status': STATUS_DRAFT,
        })
        header = self.prepare_header(header, for_reversal=True)

        credited = self._credited_qty_by_line(
            [item['id'] for rows in candidates['lines'].values()
             for item in rows])
        credit_lines = []
        for return_line, original, qty in origins:
            remaining = qty
            for candidate in candidates['lines'].get(str(original['id']), ()):
                available = (_to_decimal(candidate.get('qty'))
                             - credited.get(str(candidate['id']),
                                            Decimal('0')))
                if available <= EPSILON:
                    continue
                take = min(remaining, available)
                credit_lines.append(self._build_return_credit_line(
                    return_line, candidate, shipment, original['id'], take,
                    len(credit_lines) + 1))
                remaining -= take
                if remaining <= EPSILON:
                    break
            if remaining > EPSILON:
                raise CustomerInvoiceError(
                    '可贷原票行数量不足（剩余 %s）' % remaining,
                    field_name='return_line_ids',
                    rule='INVOICE_CREDIT_EXCEEDED')

        with _atomic(self.ds):
            credit_id = self._insert_header(header)
            line_ids = self._insert_lines(credit_id, credit_lines)
            totals = self._recalc_impl(credit_id)
        logger.info('[customer_invoice] return credit shipment=%s -> id=%s no=%s',
                    shipment['id'], credit_id, header['invoice_no'])
        return {'id': credit_id, 'invoice_no': header['invoice_no'],
                'status': STATUS_DRAFT,
                'return_shipment_id': shipment['id'],
                'source_invoice_id': source_header['id'],
                'line_ids': line_ids, 'amounts': totals}

    def create_credit_on_account(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """C4：on-account 贷项草稿（不引用任何来源单据，spec §6.4.2）。

        头 `reversal_of_invoice_id` 为空、`document_category='credit_memo'`；
        行 `source_doc_type='manual'`、行键全空、`net_amount < 0`（R-INV-21）。
        """
        payload = dict(payload or {})
        raw_lines = list(payload.get('lines') or [])
        if not raw_lines:
            raise CustomerInvoiceError(
                'on-account 贷项至少需要一行', field_name='lines',
                rule='INVOICE_SOURCE_INVALID')

        header_payload = dict(payload)
        header_payload['customer_account_id'] = (
            payload.get('customer_account_id') or payload.get('customer_id'))
        header_payload['document_type_id'] = self._default_type_id(
            RED_INVOICE_TYPE_CODE, 'header')
        header_payload['reversal_of_invoice_id'] = None
        header_payload['reversal_reason'] = (
            payload.get('reason') or 'on-account 贷项')
        header = self.prepare_header(header_payload)
        if header.get('document_category') != DOCUMENT_CATEGORY_CREDIT_MEMO:
            raise CustomerInvoiceError(
                'on-account 贷项的单据类型必须是贷项通知单',
                field_name='document_type_id',
                rule='INVOICE_SOURCE_INVALID')

        credit_lines = [self._build_on_account_line(item, index)
                        for index, item in enumerate(raw_lines, start=1)]

        with _atomic(self.ds):
            credit_id = self._insert_header(header)
            line_ids = self._insert_lines(credit_id, credit_lines)
            totals = self._recalc_impl(credit_id)
        logger.info('[customer_invoice] on-account credit -> id=%s no=%s',
                    credit_id, header.get('invoice_no'))
        return {'id': credit_id, 'invoice_no': header.get('invoice_no'),
                'status': STATUS_DRAFT, 'line_ids': line_ids,
                'amounts': totals}
