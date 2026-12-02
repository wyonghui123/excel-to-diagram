# -*- coding: utf-8 -*-
"""[CPQ P0 2026-12-02] 商品域跨通道不变量校验。

背景:
  拦截器链只覆盖 bo_api 写路径；manage_service（Excel 导入 / 批量写入）
  不在拦截器链上。同一实体在两条路径上规则不一致，导入可写入非法数据。

口径:
  与通道无关的业务不变量收敛到本模块，由拦截器与 manage_service 共同调用，
  保证 UI / API / 导入判定一致。当前有设备服务期、订单确认审批门槛两条。
"""

from typing import Any, Dict, List, Mapping, Optional

from meta.core.approval_status import APPROVAL_ACTIVE_ALLOWED
from meta.services.business_object_names import SALES_ORDER as SALES_ORDER_OBJECT

EQUIPMENT_OBJECT = 'equipment'
SERVICE_PERIOD_RULE = 'EQ_ERR_SERVICE_PERIOD'
SERVICE_PERIOD_MESSAGE = '服务结束日期必须晚于服务开始日期'

ORDER_APPROVAL_RULE = 'ORDER_APPROVAL_REQUIRED'
ORDER_APPROVAL_MESSAGE = '订单审批未通过，不能确认；请先完成审批'
_ORDER_STATUS_CONFIRMED = 'confirmed'


def equipment_service_period_errors(
        data: Optional[Mapping[str, Any]],
        old_data: Optional[Mapping[str, Any]] = None) -> List[Dict[str, Any]]:
    """校验设备服务期：service_end 必须严格晚于 service_start。

    更新场景传入 old_data，按"旧值 + 本次提交"合并后的结果判定，
    避免只提交 service_end 时漏校验。
    """
    merged: Dict[str, Any] = dict(old_data or {})
    merged.update(dict(data or {}))
    service_start = merged.get('service_start')
    service_end = merged.get('service_end')
    if service_start in (None, '') or service_end in (None, ''):
        return []
    if str(service_end) > str(service_start):
        return []
    return [{
        'field_name': 'service_end',
        'rule': SERVICE_PERIOD_RULE,
        'message': SERVICE_PERIOD_MESSAGE,
        'i18n_key': '',
        'params': {
            'service_start': str(service_start),
            'service_end': str(service_end),
        },
    }]


def sales_order_approval_errors(
        data: Optional[Mapping[str, Any]],
        old_data: Optional[Mapping[str, Any]] = None) -> List[Dict[str, Any]]:
    """确认跃迁门槛：submitted/其他 → confirmed 需审批已通过或免审批。

    与拦截器链（sales_order_guard_service）同一判据，覆盖 manage_service
    （Excel 导入 / 批量写入）不经过拦截器的路径。创建即 confirmed 不拦。
    """
    old: Dict[str, Any] = dict(old_data or {})
    if not old:
        return []
    merged: Dict[str, Any] = dict(old)
    merged.update(dict(data or {}))
    if str(merged.get('status') or '') != _ORDER_STATUS_CONFIRMED:
        return []
    if str(old.get('status') or '') == _ORDER_STATUS_CONFIRMED:
        return []
    approval = (data or {}).get('approval_status')
    if approval in (None, ''):
        approval = old.get('approval_status')
    if str(approval or 'not_required') in APPROVAL_ACTIVE_ALLOWED:
        return []
    return [{
        'field_name': 'approval_status',
        'rule': ORDER_APPROVAL_RULE,
        'message': ORDER_APPROVAL_MESSAGE,
        'i18n_key': '',
        'params': {'approval_status': str(approval or '')},
    }]


#: object_type -> 校验函数(data, old_data) -> 错误明细列表
_DOMAIN_VALIDATORS = {
    EQUIPMENT_OBJECT: equipment_service_period_errors,
    SALES_ORDER_OBJECT: sales_order_approval_errors,
}


def validate_domain_record(object_type: str,
                           data: Optional[Mapping[str, Any]],
                           old_data: Optional[Mapping[str, Any]] = None
                           ) -> List[Dict[str, Any]]:
    """执行对象级不变量校验；未注册对象返回空列表。"""
    validator = _DOMAIN_VALIDATORS.get(object_type)
    if validator is None:
        return []
    return validator(data, old_data) or []


def domain_error_messages(errors: List[Dict[str, Any]]) -> List[str]:
    """把错误明细压平为可直接返回的消息列表。"""
    return [str(item.get('message') or '') for item in errors if item.get('message')]