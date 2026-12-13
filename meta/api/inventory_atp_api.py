# -*- coding: utf-8 -*-
"""[P2-B 2026-12-13] 库存 ATP 只读端点：契约与数值全部来自既有端口，本层零计算。

    GET /api/v1/inventory/atp   可用量（现货口径）/ 可承诺量（含已挂钩扣减）

口径真源 = `docs/specs/inv2-reservation-atp/spec.md`；
计算真源 = `inventory.reservation` 端口（InventoryReservationService.atp），
本蓝图只做参数透传 + `as_of` 时间戳，**不复制公式、不新增字段、不做占用**。
"""
from flask import Blueprint, request

from meta.api._response_contract import json_response, ok
from meta.core.coercion import as_bool, as_int, now_iso
from meta.core.hook_registry import get_hook
from meta.core.inventory_errors import InventoryError
from meta.services.auth_middleware import require_permission

inventory_atp_bp = Blueprint(
    'inventory_atp', __name__, url_prefix='/api/v1/inventory')

# 与库龄报表复用同一权限（D36），不新增权限码
READ_PERMISSION = 'inventory_balance:read'


def _platform_ds():
    """平台库数据源（与库龄报表同源取法，避免依赖其它蓝图的私有辅助函数）。"""
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


@inventory_atp_bp.route('/atp', methods=['GET'])
@require_permission(READ_PERMISSION)
def inventory_atp_route():
    query = {
        'org_id': as_int(request.args.get('org_id')),
        'item_id': as_int(request.args.get('item_id')),
        'location_id': as_int(request.args.get('location_id')),
        'batch_id': as_int(request.args.get('batch_id')),
        'stock_status': request.args.get('stock_status') or 'unrestricted',
        'stock_segment_type': request.args.get('stock_segment_type'),
        'project_id': as_int(request.args.get('project_id')),
        'project_task_id': as_int(request.args.get('project_task_id')),
        'sales_order_line_id': as_int(request.args.get('sales_order_line_id')),
        'owner_party_id': as_int(request.args.get('owner_party_id')),
    }
    include_inbound = as_bool(request.args.get('include_inbound'))
    service_cls = get_hook('inventory.reservation')   # 注册的是类对象
    try:
        # 参数校验留在服务层（缺失 org_id/item_id → INV_ENTRY_INVALID），避免两份规则
        data = service_cls(_platform_ds()).atp(query,
                                               include_inbound=include_inbound)
    except InventoryError as err:
        return json_response(err.to_dict(), 400)
    data['as_of'] = now_iso()
    return ok(data)