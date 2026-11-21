# -*- coding: utf-8 -*-
"""[CUSTOMER_CONSIGNMENT 2026-11-21] 客户寄售余额查询 API。

依据: docs/specs/spec-customer-consignment-2026-11-21.md §13 / §19.6

只读视图：按 customer / item / site 维度聚合客户现场仓自有段余额，
不改状态、不产生凭证。
"""

from flask import Blueprint, request

from meta.api._response_contract import error_response, ok_list
from meta.core.permission_gate import evaluate
from meta.services.auth_middleware import get_current_user, login_required
from meta.services.customer_consignment_service import (
    CustomerConsignmentService,
)

customer_consignment_bp = Blueprint(
    'customer_consignment', __name__,
    url_prefix='/api/v1/customer-consignment')

READ_RESOURCE = 'customer_consignment_consumption'


def _can_read() -> bool:
    return evaluate(get_current_user(), READ_RESOURCE, 'crud_read').allowed


@customer_consignment_bp.route('/balance', methods=['GET'])
@login_required
def balance():
    """客户现场仓余额：customer_id / item_id / site_id 任一或全部过滤。"""
    if not _can_read():
        return error_response(
            '您没有查看客户寄售余额的权限', error_code='forbidden',
            status=403, details={'required_permission': f'{READ_RESOURCE}:read'})
    customer_id = request.args.get('customer_id', type=int)
    item_id = request.args.get('item_id', type=int)
    site_id = request.args.get('site_id', type=int)
    rows = CustomerConsignmentService().balance(
        customer_id=customer_id, item_id=item_id, site_id=site_id)
    return ok_list(rows, total=len(rows))
