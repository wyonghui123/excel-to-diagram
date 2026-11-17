# -*- coding: utf-8 -*-
"""行级动作可用性内联下发（批次三）。

在列表响应中就地写入 ``items[*]['available_actions']``，消除列表页额外 RTT。
判定引擎复用 ``ActionPolicy.evaluate_batch``，本模块只负责：

1. 从元数据收集行级动作（列表声明 + 标准动作 id）；
2. 补充后端唯一欠缺的「系统内置行」规则（``system_record``）；
3. 一次性按 ``id__in`` 读记录并回写结果。

任何异常都只记日志、不写字段，列表接口照常返回 200。
"""
import copy
import logging

from meta.services.action_policy import create_action_policy

logger = logging.getLogger(__name__)

#: 视为行级动作的 position（toolbar / batch 不参与）
ROW_ACTION_POSITIONS = {'row', 'inline'}
#: 即使未显式声明 position，这些 id 也按行级动作处理
ROW_ACTION_IDS = {'edit', 'delete', 'view', 'detail'}
#: 系统内置行的拒绝原因（与 readonly_object 同构：范围_原因）
SYSTEM_ROW_REASON = 'system_record'
MAX_ROW_ACTIONS = 8
#: system_record 只覆盖写动作；view/detail 不受系统行影响
SYSTEM_ROW_BLOCKED_ACTIONS = ('edit', 'delete')
#: 以 ``category == 'system'`` 判定系统行的对象
CATEGORY_SYSTEM_OBJECTS = {'enum_type'}


def _list_actions(meta_obj):
    """读取 list.actions，路径与 ActionPolicy._load_from_meta_object 保持一致。"""
    ui_view_config = getattr(meta_obj, 'ui_view_config', None)
    if ui_view_config:
        list_config = getattr(ui_view_config, 'list', None)
        if list_config:
            raw_actions = getattr(list_config, 'actions', None)
            if isinstance(raw_actions, list) and raw_actions:
                return raw_actions
    list_config = getattr(meta_obj, 'list_config', None)
    if list_config:
        raw_actions = getattr(list_config, 'actions', None)
        if isinstance(raw_actions, list):
            return raw_actions
    return []


def _action_id_of(action):
    if isinstance(action, dict):
        raw = action.get('id') or action.get('key') or ''
    else:
        raw = getattr(action, 'id', '') or getattr(action, 'key', '') or ''
    return str(raw).strip().lower()


def _action_position_of(action):
    if isinstance(action, dict):
        raw = action.get('position') or ''
    else:
        raw = getattr(action, 'position', '') or ''
    return str(raw).strip().lower()


def collect_row_actions(meta_obj):
    """取 list.actions 中的行级动作，id 归一化小写去重，保持声明顺序。"""
    actions = []
    seen = set()
    for action in _list_actions(meta_obj):
        action_id = _action_id_of(action)
        if not action_id or action_id in seen:
            continue
        if (_action_position_of(action) in ROW_ACTION_POSITIONS
                or action_id in ROW_ACTION_IDS):
            actions.append(action)
            seen.add(action_id)
        if len(actions) >= MAX_ROW_ACTIONS:
            break
    return actions


def is_system_record(object_type, record):
    """系统内置行：is_system / system_value / enum_type.category == 'system'。"""
    if not isinstance(record, dict):
        return False
    if record.get('is_system') in (True, 1) or record.get('system_value') in (True, 1):
        return True
    return (object_type in CATEGORY_SYSTEM_OBJECTS
            and record.get('category') == 'system')


def _load_records(data_source, meta_obj, ids):
    """一次 id__in 读取记录；失败返回空映射 → 条件求值 fail-closed。"""
    table_name = getattr(meta_obj, 'table_name', None)
    if data_source is None or not table_name or not ids:
        return {}
    try:
        rows = data_source.find(table_name, {'id__in': list(ids)})
    except Exception as exc:  # noqa: BLE001 - 读失败只降级条件求值
        logger.warning('[row_action_availability] 读取记录失败，条件 fail-closed: %s', exc)
        return {}
    return {str(row.get('id')): row for row in rows if isinstance(row, dict)}


def _apply_system_record(verdict, record, object_type):
    """系统内置行：仅把仍启用的 edit/delete 单调关闭为 system_record。"""
    if not is_system_record(object_type, record):
        return verdict
    for action_id in SYSTEM_ROW_BLOCKED_ACTIONS:
        current = verdict.get(action_id)
        if isinstance(current, dict) and current.get('enabled') is True:
            verdict[action_id] = {
                'enabled': False,
                'reason': SYSTEM_ROW_REASON,
                'required_permission': current.get('required_permission', ''),
            }
    return verdict


def attach_available_actions(meta_obj, items, *, object_type,
                             permission_checker=None, condition_evaluator=None,
                             data_source=None, records=None):
    """就地写入 ``items[*]['available_actions']``；任何异常只记日志，不抛。

    - 无行级动作 / 无 id → 不写字段（前端回退 evaluate，缺失 ≠ 拒绝）
    - 记录一次 ``id__in`` 读取，禁止逐行查询
    - ``system_record`` 只允许 true→false，不覆盖更具体的 no_permission/readonly_object
    """
    try:
        if not items or meta_obj is None:
            return
        actions = collect_row_actions(meta_obj)
        if not actions:
            return
        ids = [item.get('id') for item in items
               if isinstance(item, dict) and item.get('id') is not None]
        if not ids:
            return
        if records is None:
            records = _load_records(data_source, meta_obj, ids)
        record_map = records if isinstance(records, dict) else {}

        # 权限码按请求内缓存：同一动作在 N 行上只查一次（避免 N×M 次权限查询）
        permission_cache = {}

        def _cached_permission(code):
            if code not in permission_cache:
                permission_cache[code] = bool(permission_checker(code))
            return permission_cache[code]

        checker = _cached_permission if permission_checker is not None else None
        verdicts = create_action_policy(meta_obj).evaluate_batch(
            ids=ids,
            actions=actions,
            permission_checker=checker,
            condition_evaluator=condition_evaluator,
            records=records,
        )

        for item in items:
            if not isinstance(item, dict):
                continue
            row_id = item.get('id')
            if row_id is None:
                continue
            verdict = verdicts.get(str(row_id))
            if not isinstance(verdict, dict):
                continue
            item['available_actions'] = _apply_system_record(
                copy.deepcopy(verdict), record_map.get(str(row_id)), object_type)
    except Exception as exc:  # noqa: BLE001 - 内联失败不得影响列表主流程
        logger.warning('[row_action_availability] 行级动作评估失败，跳过内联字段: %s', exc)
