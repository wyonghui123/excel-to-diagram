# -*- coding: utf-8 -*-
"""[MODULE] 销售发票服务 —— 单据头/行录入校验与价格覆盖

[DESCRIPTION] 从 customer_invoice_service.py 抽离（P1-③ 拆分），供 CustomerInvoiceService 继承。
方法体为原样搬迁，逻辑零变更。
"""
import logging
from decimal import Decimal
from typing import Any, Dict, Optional

from meta.core.billing_readiness import (
    evaluate,
    first,
    positive_check,
    quantity_check,
)
from meta.services.invoice_pricing_adapter import (
    resolve_billing_pricing_mode,
    validate_pricing_mode,
)
from meta.services.customer_invoice.constants import (
    STATUS_DRAFT,
    SOURCE_MANUAL,
    SOURCE_PLAN,
    SOURCE_CONSIGNMENT_CONSUMPTION,
    SOURCE_TRANSFER_ORDER_LINE,
    SOURCE_TYPES,
    RED_INVOICE_TYPE_CODE,
    DEFAULT_INVOICE_TYPE_CODE,
    CREDIT_LINE_LOCKED_FIELDS,
    EPSILON,
    HEADER_FIELDS
)
from meta.services.customer_invoice.common import (
    CustomerInvoiceError,
    _now,
    _to_decimal,
    _blank
)
from meta.core.field_freeze import assert_unlocked, policies_for

logger = logging.getLogger('meta.services.customer_invoice_service')


def _text_field_same(field: str, old_value: Any, new_value: Any) -> bool:
    """贷项行原口径：双空视为未变；否则要求两侧非空且 strip 后相等。"""
    if _blank(old_value) and _blank(new_value):
        return True
    return (not _blank(old_value) and not _blank(new_value)
            and str(old_value).strip() == str(new_value).strip())


def _plan_field_same(field: str, old_value: Any, new_value: Any) -> bool:
    """计划行原口径：金额按 EPSILON 容差，其余同贷项行文本比较。"""
    if field == 'billing_base_amount':
        return abs(_to_decimal(old_value) - _to_decimal(new_value)) <= EPSILON
    return _text_field_same(field, old_value, new_value)


class InvoiceInputMixin:
    """单据头/行录入校验与价格覆盖。"""

    def prepare_header(self, payload: Dict[str, Any],
                       *, for_reversal: bool = False) -> Dict[str, Any]:
        """补默认值、取号、金额归零；返回可直接插入的头字典。"""
        raw = dict(payload or {})
        # 白名单过滤：调用方常携带 lines / shipment_id 等非列键，直接插入会报错
        row = {key: raw[key] for key in HEADER_FIELDS if key in raw}
        status = row.get('status') or STATUS_DRAFT
        if status != STATUS_DRAFT:
            raise CustomerInvoiceError(
                '新建发票状态只能是 draft', field_name='status',
                rule='INVOICE_STATE_INVALID')
        row['status'] = STATUS_DRAFT

        for field in ('invoice_date', 'customer_account_id', 'currency_id',
                      'org_id'):
            if _blank(row.get(field)):
                raise CustomerInvoiceError('缺少必填字段 %s' % field,
                                           field_name=field,
                                           rule='INVOICE_SOURCE_INVALID')

        if _blank(row.get('document_type_id')):
            row['document_type_id'] = self._default_type_id(
                RED_INVOICE_TYPE_CODE if for_reversal
                else DEFAULT_INVOICE_TYPE_CODE, 'header')

        # 单据类别 / 方向由类型身份元数据派生，调用方传入值不生效（Fusion 口径）
        meta = self._resolve_document_meta(row['document_type_id'])
        row['document_category'] = meta['document_role']
        row['direction'] = meta['direction']

        if _blank(row.get('invoice_no')):
            row['invoice_no'] = self._allocate_number(
                row['invoice_date'], row['document_type_id'])

        for field in ('net_amount', 'tax_amount', 'gross_amount',
                      'rounding_diff', 'header_discount_amount',
                      'header_surcharge_amount'):
            row[field] = 0
        # 定价模式：调用方显式指定（红冲沿用原票快照）优先；未指定时按
        # 「组织 + 发票类型」解析控制参数（类型级 / 组织级，spec FR-005）。
        # 解析与校验统一走 invoice_pricing_adapter，服务内不写模式字面量分支。
        row['billing_pricing_mode'] = validate_pricing_mode(
            row.get('billing_pricing_mode')
            or resolve_billing_pricing_mode(
                self.ds,
                document_type_id=row.get('document_type_id'),
                org_id=row.get('org_id')))
        if _blank(row.get('pricing_date')):
            row['pricing_date'] = row.get('invoice_date')
        for field in ('bill_to_account_id', 'payer_account_id',
                      'bill_to_address_text', 'tax_registration_no',
                      'exchange_rate', 'exchange_rate_type',
                      'exchange_rate_date', 'payment_term_id', 'incoterm_code',
                      'sales_org_id', 'project_id', 'reversal_of_invoice_id',
                      'reversal_reason', 'remark', 'posting_date'):
            row.setdefault(field, None)
        row['created_at'] = row.get('created_at') or _now()
        row['updated_at'] = row.get('updated_at') or _now()
        return row

    def validate_line_write(self, payload: Dict[str, Any],
                            existing: Optional[Dict[str, Any]] = None,
                            invoice: Optional[Dict[str, Any]] = None,
                            *, allow_plan: bool = True) -> Dict[str, Any]:
        """校验并规范化单行写入（守卫与服务共用）。

        `existing` 为当前行（更新场景），`invoice` 为头（校验状态/币种）。
        `allow_plan=False` 时计划期次行直拒（手工开票口径，spec §294）。
        """
        row = dict(existing or {})
        row.update({k: v for k, v in dict(payload or {}).items() if k != 'id'})
        # 金额口径统一按抬头币种精度（currencies.decimal_places）舍入
        decimals = self._currency_decimals((invoice or {}).get('currency_id'))

        # R-INV-21：贷项行身份字段生成即锁定；草稿期同样不得改键
        if self._is_red(invoice or {}):
            self._assert_credit_line_locked(existing, row, payload or {})

        shipment_line_id = row.get('shipment_line_id')
        schedule_id = row.get('schedule_id')
        order_line_id = row.get('order_line_id')
        keys = [field for field, value in (
            ('shipment_line_id', shipment_line_id),
            ('schedule_id', schedule_id),
            ('order_line_id', order_line_id)) if not _blank(value)]
        # 发货行允许同时携带冗余的 order_line_id（与 v236 CHECK 语义一致）；
        # 仅计划行与其余两者互斥。
        if not _blank(schedule_id) and (
                not _blank(shipment_line_id) or not _blank(order_line_id)):
            raise CustomerInvoiceError(
                '开票计划行不能与发货行 / 订单行同时存在',
                field_name='schedule_id', rule='INVOICE_LINE_XOR')

        if not _blank(schedule_id) or row.get('source_doc_type') == SOURCE_PLAN:
            if not allow_plan:
                raise CustomerInvoiceError(
                    '手工开票不允许携带开票计划期次，请使用按期次开票',
                    field_name='schedule_id', rule='INVOICE_SOURCE_MISMATCH')
            if _blank(schedule_id):
                schedule_id = (row.get('source_line_id')
                               or row.get('source_doc_id'))
                row['schedule_id'] = schedule_id
            if existing is not None:
                self._assert_plan_identity_locked(existing, row)
            schedule = self._require_billing_schedule(schedule_id)
            order_line = self._require_order_line(
                schedule.get('line_id'))
            self._assert_relevance(order_line, expected='plan')
            self._require_billable_order(schedule.get('order_id'))
            if invoice is not None and not _blank(invoice.get('currency_id')):
                order = self._load_order(schedule.get('order_id'))
                if order and str(order.get('currency_id')) != \
                        str(invoice.get('currency_id')):
                    raise CustomerInvoiceError(
                        '发票币种必须等于订单币种',
                        field_name='currency_id',
                        rule='INVOICE_CURRENCY_MISMATCH')
            # 更新草稿行且未改比例时，保留原行金额，避免把已填金额重置为剩余额
            if existing is not None and \
                    _blank((payload or {}).get('billing_percent')) and \
                    not _blank(existing.get('schedule_id')):
                line = dict(existing)
                line['line_no'] = row.get('line_no') or existing.get('line_no')
                return self._finalize_line(line, decimals=decimals)
            line = self._build_line_from_schedule(
                schedule, order_line, row.get('billing_percent'))
            line['line_no'] = row.get('line_no')
            return self._finalize_line(line, decimals=decimals)

        extra_billed = Decimal('0')
        if existing is not None:
            for field in keys:
                if not _blank(existing.get(field)) and \
                        str(existing.get(field)) == str(row.get(field)):
                    extra_billed = _to_decimal(existing.get('qty'))

        if not _blank(shipment_line_id):
            shipment_line = self._require_shipment_line(shipment_line_id)
            self._assert_shipment_billable(shipment_line.get('delivery_id'))
            line = self._build_line_from_shipment_line(
                shipment_line, row.get('qty'), extra_billed=extra_billed)
            line['line_no'] = row.get('line_no')
            line = self._apply_price_override(
                line, payload or {}, existing)
            return self._finalize_line(line, decimals=decimals)
        if not _blank(order_line_id):
            order_line = self._require_order_line(order_line_id)
            self._assert_relevance(order_line)
            qty = row.get('qty')
            available = self._available_order_qty(order_line) + extra_billed
            if _blank(qty):
                qty = available
            reason = first(evaluate([
                positive_check('INVOICE_QTY_EXCEEDED',
                               '开票数量必须大于 0', qty),
                quantity_check('INVOICE_QTY_EXCEEDED',
                               '开票数量超过订单行可开票量 %s' % available,
                               qty, available, tolerance=EPSILON),
            ]))
            if reason:
                raise CustomerInvoiceError(reason['message'],
                                           field_name=reason['field'],
                                           rule=reason['code'])
            if invoice is not None and not _blank(invoice.get('currency_id')):
                order = self._load_order(order_line.get('order_id'))
                if order and str(order.get('currency_id')) != \
                        str(invoice.get('currency_id')):
                    raise CustomerInvoiceError(
                        '发票币种必须等于订单币种',
                        field_name='currency_id',
                        rule='INVOICE_CURRENCY_MISMATCH')
            line = self._build_line_from_order_line(order_line, qty)
            line['line_no'] = row.get('line_no')
            line = self._apply_price_override(
                line, payload or {}, existing)
            return self._finalize_line(line, decimals=decimals)

        # 手工金额行
        source_doc_type = row.get('source_doc_type') or SOURCE_MANUAL
        if source_doc_type == SOURCE_TRANSFER_ORDER_LINE:
            raise CustomerInvoiceError(
                '调拨行不能作为销售发票行来源，请先确认客户寄售消耗',
                field_name='source_doc_type',
                rule='INVOICE_SOURCE_NOT_BILLABLE')
        if source_doc_type == SOURCE_CONSIGNMENT_CONSUMPTION:
            raise CustomerInvoiceError(
                '客户寄售消耗行请使用 create_from_consumption 开票',
                field_name='source_doc_type',
                rule='INVOICE_SOURCE_MISMATCH')
        if source_doc_type not in SOURCE_TYPES:
            raise CustomerInvoiceError(
                '不支持的来源类型 %s' % source_doc_type,
                field_name='source_doc_type',
                rule='INVOICE_SOURCE_MISMATCH')
        return self._finalize_line(self._build_manual_line(row),
                                   decimals=decimals)

    def _assert_credit_line_locked(self, existing: Optional[Dict[str, Any]],
                                   row: Dict[str, Any],
                                   payload: Dict[str, Any]) -> None:
        """R-INV-21：贷项行身份字段锁定（新建必须无行键，更新不得改键）。"""
        if existing is None:
            for field in CREDIT_LINE_LOCKED_FIELDS:
                value = row.get(field)
                if field == 'source_doc_type':
                    if _blank(value) or str(value).strip() == SOURCE_MANUAL:
                        continue
                elif _blank(value):
                    continue
                raise CustomerInvoiceError(
                    '贷项行必须为 on-account 行，不得携带来源行键（%s）' % field,
                    field_name=field, rule='INVOICE_CREDIT_LINE_LOCKED')
            return

        # 声明：meta/schemas/customer_invoice_line.yaml › field_freezes
        assert_unlocked(
            payload, existing,
            policies=policies_for(
                'customer_invoice_line', rule='INVOICE_CREDIT_LINE_LOCKED'),
            comparator=_text_field_same,
            error_factory=lambda field, rule: CustomerInvoiceError(
                '贷项行的来源字段生成后不可修改（%s）' % field,
                field_name=field, rule=rule or 'INVOICE_CREDIT_LINE_LOCKED'))

    def _assert_plan_identity_locked(self, existing: Dict[str, Any],
                                     row: Dict[str, Any]) -> None:
        """计划行身份字段冻结：换绑期次/口径会让过账写错累计。"""
        # 声明：meta/schemas/customer_invoice_line.yaml › field_freezes
        assert_unlocked(
            row, existing,
            policies=policies_for(
                'customer_invoice_line',
                rule='INVOICE_LINE_SOURCE_LOCKED'),
            comparator=_plan_field_same,
            error_factory=lambda field, rule: CustomerInvoiceError(
                '开票计划行的来源字段不可修改（%s）' % field,
                field_name=field, rule=rule or 'INVOICE_LINE_SOURCE_LOCKED'))

    def _apply_price_override(self, line: Dict[str, Any],
                              payload: Dict[str, Any],
                              existing: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        """D13 价格变更：草稿行可覆盖订单单价，但必须填写改价原因。

        - 参考价一律取 `order_unit_price`（订单行单价快照）；
        - 覆盖后 `price_source=manual`，差额按 `(unit_price - 订单价) × qty` 计算；
        - 更新时未提交 unit_price 则沿用行上现有价格与原因；
        - 手工行（`order_unit_price` 为空）不受本条约束。
        """
        order_price = line.get('order_unit_price')
        if order_price is None:
            return line
        order_price = _to_decimal(order_price)

        requested = payload.get('unit_price')
        if _blank(requested):
            if existing is not None:
                price = _to_decimal(existing.get('unit_price'), 'unit_price')
                reason = existing.get('price_change_reason')
                approved = existing.get('price_change_approved_by')
            else:
                price, reason, approved = order_price, None, None
        else:
            price = _to_decimal(requested, 'unit_price')
            reason = payload.get('price_change_reason')
            approved = payload.get('price_change_approved_by')
            if _blank(reason):
                reason = (existing or {}).get('price_change_reason')
            if _blank(approved):
                approved = (existing or {}).get('price_change_approved_by')

        changed = abs(price - order_price) > EPSILON
        reason_code = payload.get('price_override_reason_code')
        if _blank(reason_code):
            reason_code = (existing or {}).get('price_override_reason_code')
        if changed and _blank(reason) and _blank(reason_code):
            raise CustomerInvoiceError(
                '改价必须填写改价原因（原因代码或原因说明）',
                field_name='price_change_reason',
                rule='INVOICE_PRICE_REASON_REQUIRED')
        line['unit_price'] = price
        line['price_source'] = 'manual' if changed else 'order'
        line['price_change_reason'] = reason if changed else None
        line['price_change_approved_by'] = approved if changed else None
        line['price_override_reason_code'] = reason_code if changed else None
        return line
