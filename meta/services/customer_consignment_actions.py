# -*- coding: utf-8 -*-
"""客户寄售消耗 BO Action（create / confirm / reverse / generate_invoice）。

由批次 C 在应用装配处调用 `register_customer_consignment_actions(registry)`
注册；本批次不改 `bo_action_registrations.py`。

返回信封: `{'success', 'data', 'message', 'code'}`，错误码透传
`CustomerConsignmentError.rule` / `CustomerInvoiceError.rule`。
"""

import logging
from typing import Any, Dict

from meta.services.customer_consignment_service import (
    CustomerConsignmentError,
    CustomerConsignmentService,
)

logger = logging.getLogger(__name__)

ACTION_CREATE = 'customer_consignment_consumption.create'
ACTION_CONFIRM = 'customer_consignment_consumption.confirm'
ACTION_REVERSE = 'customer_consignment_consumption.reverse'
ACTION_GENERATE_INVOICE = 'customer_invoice.create_from_consumption'

PERMISSION_CREATE = 'customer_consignment_consumption:create'
PERMISSION_CONFIRM = 'customer_consignment_consumption:confirm'
PERMISSION_REVERSE = 'customer_consignment_consumption:reverse'
PERMISSION_GENERATE_INVOICE = 'customer_invoice:create'


def _blank(value: Any) -> bool:
    return value is None or value == ''


def _ok(data: Any, message: str) -> Dict[str, Any]:
    return {'success': True, 'data': data, 'message': message, 'code': 'OK'}


def _fail(message: str, code: str) -> Dict[str, Any]:
    return {'success': False, 'data': None, 'message': message, 'code': code}


def _service() -> CustomerConsignmentService:
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return CustomerConsignmentService(
        get_data_source('sqlite', database=get_meta_db_path()))


def _invoice_service():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    from meta.services.customer_invoice_service import CustomerInvoiceService
    return CustomerInvoiceService(
        get_data_source('sqlite', database=get_meta_db_path()))


def _operator(context: Any = None) -> Any:
    if isinstance(context, dict):
        return context.get('user_id')
    return None


def create_handler(params: Dict[str, Any],
                   context: Any = None) -> Dict[str, Any]:
    """`customer_consignment_consumption.create`：建草稿消耗单。"""
    payload = dict(params or {})
    payload.pop('context', None)
    try:
        data = _service().create_draft(payload)
    except CustomerConsignmentError as exc:
        return _fail(str(exc), exc.rule or 'CC_INVALID')
    logger.info('[customer_consignment_action] create id=%s no=%s',
                data.get('id'), data.get('consumption_no'))
    return _ok(data, '已创建客户寄售消耗单 %s（%s）'
               % (data.get('consumption_no', ''), data.get('status')))


def confirm_handler(params: Dict[str, Any],
                    context: Any = None) -> Dict[str, Any]:
    """`customer_consignment_consumption.confirm`：确认消耗并写库存。"""
    params = dict(params or {})
    consumption_id = params.get('consumption_id') or params.get('id')
    if _blank(consumption_id):
        return _fail('缺少 consumption_id（消耗单 id）', 'INVALID_ARGUMENT')
    operator = params.get('operator') or _operator(context)
    try:
        data = _service().confirm(consumption_id, operator=operator)
    except CustomerConsignmentError as exc:
        return _fail(str(exc), exc.rule or 'CC_INVALID')
    logger.info('[customer_consignment_action] confirm id=%s status=%s',
                data.get('id'), data.get('status'))
    return _ok(data, '消耗单 %s 已确认' % data.get('consumption_no', ''))


def reverse_handler(params: Dict[str, Any],
                    context: Any = None) -> Dict[str, Any]:
    """`customer_consignment_consumption.reverse`：冲销消耗（已开票拒绝）。"""
    params = dict(params or {})
    consumption_id = params.get('consumption_id') or params.get('id')
    if _blank(consumption_id):
        return _fail('缺少 consumption_id（消耗单 id）', 'INVALID_ARGUMENT')
    reason = params.get('reason') or params.get('reversal_reason')
    if _blank(reason):
        return _fail('冲销原因必填', 'CC_STATE_INVALID')
    operator = params.get('operator') or _operator(context)
    try:
        data = _service().reverse(
            consumption_id, reason, operator=operator,
            transaction_date=params.get('transaction_date'))
    except CustomerConsignmentError as exc:
        return _fail(str(exc), exc.rule or 'CC_INVALID')
    logger.info('[customer_consignment_action] reverse id=%s status=%s',
                data.get('id'), data.get('status'))
    return _ok(data, '消耗单 %s 已冲销' % data.get('consumption_no', ''))


def generate_invoice_handler(params: Dict[str, Any],
                             context: Any = None) -> Dict[str, Any]:
    """`customer_invoice.create_from_consumption`：消耗行生成销售发票草稿。"""
    from meta.services.customer_invoice_service import CustomerInvoiceError

    params = dict(params or {})
    params.pop('context', None)
    consumption_id = (params.get('consumption_id') or params.get('id')
                      or params.get('source_doc_id'))
    if _blank(consumption_id):
        return _fail('缺少 consumption_id（消耗单 id）', 'INVALID_ARGUMENT')
    payload = dict(params)
    payload['consumption_id'] = consumption_id
    payload.pop('id', None)
    payload.pop('source_doc_id', None)
    try:
        data = _invoice_service().create_from_consumption(payload)
    except CustomerInvoiceError as exc:
        return _fail(str(exc), getattr(exc, 'rule', '') or
                     'INVOICE_SOURCE_INVALID')
    logger.info('[customer_consignment_action] generate_invoice '
                'consumption=%s invoice=%s', consumption_id,
                data.get('invoice_no'))
    return _ok(data, '已生成销售发票 %s（%s）'
               % (data.get('invoice_no', ''), data.get('status')))


def register_customer_consignment_actions(registry) -> None:
    """注册客户寄售消耗单据动作（create / confirm / reverse / generate_invoice）。"""
    registry.register(
        ACTION_CREATE, create_handler,
        governance='audit',
        description='创建客户寄售消耗单（草稿）',
        object_type='customer_consignment_consumption',
        category='business',
        permission_required=PERMISSION_CREATE,
        idempotent=True)
    registry.register(
        ACTION_CONFIRM, confirm_handler,
        governance='audit',
        description='确认客户寄售消耗（写库存并快照价格）',
        object_type='customer_consignment_consumption',
        category='business',
        permission_required=PERMISSION_CONFIRM,
        idempotent=True)
    registry.register(
        ACTION_REVERSE, reverse_handler,
        governance='audit',
        description='冲销客户寄售消耗（已开票行拒绝）',
        object_type='customer_consignment_consumption',
        category='business',
        permission_required=PERMISSION_REVERSE,
        idempotent=True)
    registry.register(
        ACTION_GENERATE_INVOICE, generate_invoice_handler,
        governance='audit',
        description='由已确认的客户寄售消耗生成草稿销售发票（可按行部分开票）',
        object_type='customer_consignment_consumption',
        category='business',
        permission_required=PERMISSION_GENERATE_INVOICE,
        idempotent=False)
