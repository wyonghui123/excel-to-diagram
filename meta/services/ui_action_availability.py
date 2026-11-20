# -*- coding: utf-8 -*-
"""详情页动作可用性（平台通用读模型）。

详情接口在返回记录时注入 ``available_actions``，形状::

    {
      "case.resolve": {"enabled": true, "reason": "", "input_fields": [...]},
      "case.close":   {"enabled": false, "reason": "关闭前必须完成效果验证"}
    }

判定顺序（越靠后优先级越高）：

1. 动作声明（YAML ``detail.actions``）里的 ``permission`` / ``visible_when``；
2. BO Action 注册表的 ``permission_required``（YAML 未声明时兜底）；
3. 领域可用性 provider（``register_availability``），负责状态机、动态下拉选项。

权限只在后端判定；前端只消费结果，不再硬编码权限码。
"""
import logging
from typing import Any, Callable, Dict, Optional

from meta.core.bo_action_registry import BoActionRegistry

logger = logging.getLogger(__name__)

Provider = Callable[[Dict[str, Any], str, Dict[str, Any], Any], Optional[Dict[str, Any]]]

_PROVIDERS: Dict[str, Provider] = {}


def register_availability(object_type: str, provider: Provider) -> None:
    """注册对象级动作可用性 provider（重复注册覆盖旧值）。"""
    _PROVIDERS[object_type] = provider


def clear_availability_providers() -> None:
    """清空 provider（仅测试使用）。"""
    _PROVIDERS.clear()


def describe_available_actions(meta_obj, record: Dict[str, Any], *,
                               data_source=None,
                               permission_checker: Optional[Callable[[str], bool]] = None,
                               condition_evaluator: Optional[Callable] = None
                               ) -> Dict[str, Dict[str, Any]]:
    """返回 ``{action_id: {enabled, reason, input_fields?}}``。"""
    # 元数据对象 id 才是对象类型码（name 是中文显示名，不能用于 provider 查找）
    object_type = getattr(meta_obj, 'id', '') or getattr(meta_obj, 'name', '')
    detail = getattr(getattr(meta_obj, 'ui_view_config', None), 'detail', None)
    actions = getattr(detail, 'actions', None) or []
    provider = _PROVIDERS.get(object_type)

    result: Dict[str, Dict[str, Any]] = {}
    for declared in actions:
        if not isinstance(declared, dict):
            continue
        action_id = declared.get('action') or ''
        if not action_id:
            continue

        item: Dict[str, Any] = {'enabled': True, 'reason': ''}

        required = declared.get('permission') or _registry_permission(action_id)
        if required and permission_checker is not None:
            try:
                if not permission_checker(required):
                    item['enabled'] = False
                    item['reason'] = '无操作权限'
            except Exception:  # noqa: BLE001 - 权限判定异常不放大为 500
                logger.warning('[ui_action_availability] 权限判定失败: %s', action_id,
                               exc_info=True)
                item['enabled'] = False
                item['reason'] = '无操作权限'

        condition = declared.get('visible_when') or declared.get('condition')
        if condition and condition_evaluator is not None:
            try:
                if not condition_evaluator(condition, record):
                    item['enabled'] = False
                    item['reason'] = item['reason'] or '当前状态不可用'
            except Exception:  # noqa: BLE001 - 条件求值失败按不可用处理
                logger.warning('[ui_action_availability] 条件求值失败: %s', action_id,
                               exc_info=True)
                item['enabled'] = False
                item['reason'] = '当前状态不可用'

        if provider is not None:
            try:
                override = provider(record, action_id, dict(item), data_source)
            except Exception:  # noqa: BLE001 - 领域规则异常按不可用处理
                logger.warning('[ui_action_availability] 领域规则失败: %s', action_id,
                               exc_info=True)
                override = {'enabled': False, 'reason': '动作可用性校验失败'}
            if isinstance(override, dict):
                for key, value in override.items():
                    if value is not None:
                        item[key] = value

        if 'input_fields' not in item and declared.get('input_fields'):
            item['input_fields'] = declared['input_fields']
        result[action_id] = item

    return result


def _registry_permission(action_id: str) -> str:
    """从 BO Action 注册表取权限码（动作未注册时返回空）。"""
    try:
        meta = BoActionRegistry().get(action_id)
    except Exception:  # noqa: BLE001
        return ''
    return (getattr(meta, 'permission_required', '') or '') if meta else ''
