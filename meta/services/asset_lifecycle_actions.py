# -*- coding: utf-8 -*-
"""设备资产生命周期 BO Action（P0-8a T8）。

声明于 `meta/schemas/equipment.yaml` 的 `action_runtime:` 块，共 8 个：

  · `equipment.create_from_receipt`         —— 收货过账后按 ASSET 行建卡
  · `equipment.create_from_inventory_issue` —— 领用出库事务转资产建卡
  · `equipment.install`                     —— 安装（新使用期 + 位置投影）
  · `equipment.dismantle`                   —— 拆卸（结束使用期 + 清空投影）
  · `equipment.commission`                  —— 投运（结论落安装记录事实）
  · `equipment.capitalize`                  —— 资本化（状态/金额/日期 + 财务关联）
  · `equipment.reverse_capitalization`      —— 资本化冲销
  · `equipment.retire`                      —— 退役/报废（阻断项前置校验）

口径：
  · 业务写入全部委托 `AssetLifecycleService`（唯一写入方），本模块只做参数
    收敛、用户上下文注入与错误翻译；
  · 事务边界由服务层自持（`with ds.transaction()`），本模块不另开事务；
  · 建卡取号在服务内部事务外完成（编号引擎硬约束）；
  · `lifecycle_status` 是投影，只能由服务派生后写入，handler 不接受该字段。
"""

import logging
from typing import Any, Dict

from meta.core.action_kernel import (
    failure as _fail,
    inject_user_context,
    success as _ok,
)
from meta.core.asset_errors import AssetLifecycleError
from meta.services.asset_lifecycle_service import (
    AssetLifecycleService,
)
from meta.services.equipment_warranty_service import (
    EquipmentWarrantyService,
    build_warranty_warning,
)
from meta.core.guard_support import is_blank as _blank

logger = logging.getLogger(__name__)


def _actor(params: Dict[str, Any], context: Any = None) -> Any:
    """审计操作人：params → context.params → context.user 依次回退。"""
    for source in (params, getattr(context, 'params', None) or {},
                   getattr(context, 'user', None) or {}):
        if isinstance(source, dict):
            for key in ('actor', 'user_id', 'operator', 'updated_by'):
                if not _blank(source.get(key)):
                    return source.get(key)
    return None


def _equipment_id(params: Dict[str, Any]) -> Any:
    return params.get('equipment_id') or params.get('id')


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in ('1', 'true', 'yes', 'y', 'on')


def _service() -> AssetLifecycleService:
    return AssetLifecycleService()


def _card_message(prefix: str, result: Dict[str, Any]) -> str:
    """建卡结果统一措辞：新增 / 幂等命中 / 跳过原因。"""
    created = result.get('created') or 0
    existing = result.get('existing') or 0
    if result.get('skipped'):
        return '{0}跳过（{1}）'.format(prefix, result.get('reason') or 'SKIPPED')
    return '{0}完成：新增 {1} 张，幂等命中 {2} 张'.format(prefix, created, existing)


def create_from_receipt_handler(params: Dict[str, Any],
                                context=None) -> Dict[str, Any]:
    """BO Action：`equipment.create_from_receipt`（收货单 → 设备卡）。"""
    inject_user_context()
    receipt_id = (params.get('receipt_id') or params.get('delivery_id')
                  or params.get('id'))
    if _blank(receipt_id):
        return _fail('缺少 receipt_id（收货单 id）', 'INVALID_ARGUMENT')

    try:
        result = _service().create_from_receipt(
            receipt_id, asset_class=params.get('asset_class'),
            actor=_actor(params, context))
    except AssetLifecycleError as error:
        return _fail(str(error), error.code)
    return _ok(result, _card_message('收货建卡', result))


def create_from_inventory_issue_handler(params: Dict[str, Any],
                                        context=None) -> Dict[str, Any]:
    """BO Action：`equipment.create_from_inventory_issue`（领用出库事务 → 设备卡）。"""
    inject_user_context()
    transaction_id = (params.get('transaction_id')
                      or params.get('inventory_txn_id')
                      or params.get('inventory_transaction_id')
                      or params.get('id'))
    if _blank(transaction_id):
        return _fail('缺少 transaction_id（库存出库事务 id）', 'INVALID_ARGUMENT')

    try:
        result = _service().create_from_inventory_issue(
            transaction_id, asset_class=params.get('asset_class'),
            actor=_actor(params, context))
    except AssetLifecycleError as error:
        return _fail(str(error), error.code)
    return _ok(result, _card_message('领用建卡', result))


def install_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`equipment.install`（安装到位置）。"""
    inject_user_context()
    equipment_id = _equipment_id(params)
    location_id = params.get('location_id')
    if _blank(equipment_id):
        return _fail('缺少 equipment_id', 'INVALID_ARGUMENT')
    if _blank(location_id):
        return _fail('缺少 location_id', 'INVALID_ARGUMENT')

    try:
        result = _service().install(
            equipment_id, location_id,
            installed_at=params.get('installed_at'),
            installed_by=params.get('installed_by'),
            work_order_id=params.get('work_order_id'),
            source_type=params.get('source_type') or 'MANUAL',
            reason_code=params.get('reason_code'),
            actor=_actor(params, context))
    except AssetLifecycleError as error:
        return _fail(str(error), error.code)
    message = '设备已安装（幂等命中，使用期未变更）' if result.get('idempotent') \
        else '设备安装完成'
    return _ok(result, message)


def dismantle_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`equipment.dismantle`（拆卸，结束使用期）。"""
    inject_user_context()
    equipment_id = _equipment_id(params)
    if _blank(equipment_id):
        return _fail('缺少 equipment_id', 'INVALID_ARGUMENT')

    try:
        result = _service().dismantle(
            equipment_id,
            dismantled_at=params.get('dismantled_at'),
            dismantled_by=params.get('dismantled_by'),
            reason_code=params.get('reason_code'),
            actor=_actor(params, context))
    except AssetLifecycleError as error:
        return _fail(str(error), error.code)
    message = '设备无有效安装记录，拆卸幂等返回' if result.get('idempotent') \
        else '设备拆卸完成'
    return _ok(result, message)


def commission_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`equipment.commission`（投运）。"""
    inject_user_context()
    equipment_id = _equipment_id(params)
    if _blank(equipment_id):
        return _fail('缺少 equipment_id', 'INVALID_ARGUMENT')

    try:
        result = _service().commission(
            equipment_id,
            commissioned_at=params.get('commissioned_at'),
            commissioned_by=params.get('commissioned_by'),
            commission_result=params.get('commission_result') or 'PASS',
            commission_note=params.get('commission_note'),
            actor=_actor(params, context))
    except AssetLifecycleError as error:
        return _fail(str(error), error.code)
    message = '设备已投运（幂等命中）' if result.get('idempotent') \
        else '设备投运完成'
    return _ok(result, message)


def capitalize_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`equipment.capitalize`（资本化 + 可选财务关联）。"""
    inject_user_context()
    equipment_id = _equipment_id(params)
    if _blank(equipment_id):
        return _fail('缺少 equipment_id', 'INVALID_ARGUMENT')

    try:
        result = _service().capitalize(
            equipment_id,
            capitalized_cost=params.get('capitalized_cost'),
            capitalization_date=params.get('capitalization_date'),
            external_system=params.get('external_system'),
            external_asset_id=params.get('external_asset_id'),
            legal_entity_org_id=params.get('legal_entity_org_id'),
            link_type=params.get('link_type') or 'REFERENCE',
            approved_by=params.get('approved_by'),
            actor=_actor(params, context))
    except AssetLifecycleError as error:
        return _fail(str(error), error.code)
    message = '设备已资本化（幂等命中）' if result.get('idempotent') \
        else '设备资本化完成'
    return _ok(result, message)


def reverse_capitalization_handler(params: Dict[str, Any],
                                   context=None) -> Dict[str, Any]:
    """BO Action：`equipment.reverse_capitalization`（资本化冲销）。"""
    inject_user_context()
    equipment_id = _equipment_id(params)
    if _blank(equipment_id):
        return _fail('缺少 equipment_id', 'INVALID_ARGUMENT')

    try:
        result = _service().reverse_capitalization(
            equipment_id, reason=params.get('reason'),
            actor=_actor(params, context))
    except AssetLifecycleError as error:
        return _fail(str(error), error.code)
    return _ok(result, '资本化冲销完成')


def _warranty_warning(service: AssetLifecycleService,
                      equipment_id: Any) -> Any:
    """退役后在保提示（只读、非阻断）：查询失败仅告警。"""
    try:
        hit = EquipmentWarrantyService(service.ds).find_active_coverage(
            equipment_id)
        return build_warranty_warning(hit)
    except Exception:  # noqa: BLE001 - 提示失败不影响退役结果
        logger.warning('退役在保提示查询失败（不影响退役）：%s', equipment_id,
                       exc_info=True)
        return None


def retire_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`equipment.retire`（退役/报废）。"""
    inject_user_context()
    equipment_id = _equipment_id(params)
    if _blank(equipment_id):
        return _fail('缺少 equipment_id', 'INVALID_ARGUMENT')

    try:
        service = _service()
        result = service.retire(
            equipment_id,
            retired_at=params.get('retired_at'),
            retirement_reason=params.get('retirement_reason'),
            retirement_ref=params.get('retirement_ref'),
            scrapped=_as_bool(params.get('scrapped')),
            actor=_actor(params, context))
    except AssetLifecycleError as error:
        return _fail(str(error), error.code)
    message = '设备已处于退役状态（幂等命中）' if result.get('idempotent') \
        else '设备退役完成'
    warning = _warranty_warning(service, equipment_id)
    if warning:
        result['warnings'] = [warning]
        message = message + '；' + warning['message']
    return _ok(result, message)
