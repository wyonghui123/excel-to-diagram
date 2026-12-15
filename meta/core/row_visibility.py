# -*- coding: utf-8 -*-
"""[D14-05] 行级敏感读面过滤（按字段权限隐藏行）。

背景
----
部分对象用行内枚举字段区分「公开内容」与「内部内容」（典型：`case_message`
的 `visibility = PUBLIC / INTERNAL`）。对象级读权限（`case_message:read`）
只能表达「能不能读这张表」，挡不住同表内的内部备注；只靠服务层/单个 API
各自过滤，通用 BO 读路径（列表 / 详情 / v1、v2 接口 / 导出前置查询）会漏。

本模块提供声明式策略：命中策略的对象在通用 BO 读路径上
  1. 列表/计数查询：无特权权限时自动追加隐含过滤条件（fail-closed）；
  2. 单条读取结果：无特权权限且命中隐藏值时按「不存在」处理（不暴露存在性）；
  3. 结果集兜底：任何漏网的结果行在返回前再次剔除隐藏行。

用户权限来源：`ActionContext.user_info` 优先，其次 `user_context.current_user()`
（Flask 请求 g / 后台线程局部）。都取不到时视为无权（fail-closed）。

分层：`meta/core/**` 基础设施层，不依赖上层 services/api。
"""

from typing import Any, Dict, Optional

from meta.core.user_context import current_user

#: object_type -> 策略
#:   field: 判定字段
#:   allowed_values: 无特权权限时允许返回的取值（其余一律隐藏）
#:   permission: 需要携带才可看全量的权限码（`*` 通配视同持有）
ROW_READ_POLICIES: Dict[str, Dict[str, Any]] = {
    'case_message': {
        'field': 'visibility',
        'allowed_values': ('PUBLIC',),
        'permission': 'case_message:read_internal',
    },
}

LIST_ACTIONS = ('crud_query', 'crud_list', 'query', 'list')
READ_ACTIONS = ('crud_read', 'read')


def _permission_set(user_info: Optional[Dict[str, Any]]):
    if not isinstance(user_info, dict):
        return set()
    perms = user_info.get('permissions') or []
    if isinstance(perms, str):
        return {p.strip() for p in perms.split(',') if p.strip()}
    try:
        return set(perms)
    except TypeError:
        return set()


def _resolve_user(context, user_info=None) -> Optional[Dict[str, Any]]:
    if user_info is not None:
        return user_info
    ctx_user = getattr(context, 'user_info', None) if context is not None else None
    if ctx_user:
        return ctx_user
    try:
        return current_user()
    except Exception:  # noqa: BLE001 - 无上下文时按未登录处理
        return None


def can_see_hidden_rows(object_type: str, user_info=None, context=None) -> bool:
    """当前用户是否可见该对象的隐藏行（无策略的对象恒为 True）。"""
    policy = ROW_READ_POLICIES.get(object_type)
    if not policy:
        return True
    user = _resolve_user(context, user_info)
    if not user:
        return False
    perms = _permission_set(user)
    return '*' in perms or policy['permission'] in perms


def _is_hidden(object_type: str, row: Any) -> bool:
    if not isinstance(row, dict):
        return False
    policy = ROW_READ_POLICIES[object_type]
    value = row.get(policy['field'])
    if value is None:
        return False
    return value not in policy['allowed_values']


def inject_query_condition(context) -> None:
    """在列表/计数查询进入拦截器链前追加隐含过滤条件（仅一次）。"""
    action = getattr(context, 'action', '')
    if action not in LIST_ACTIONS:
        return
    object_type = getattr(context, 'object_type', '') or ''
    policy = ROW_READ_POLICIES.get(object_type)
    if not policy:
        return
    if can_see_hidden_rows(object_type, context=context):
        return
    extra = getattr(context, 'extra', None)
    if not isinstance(extra, dict):
        return
    conds = extra.setdefault('query_conditions', [])
    marker = '_row_visibility_applied'
    if extra.get(marker):
        return
    allowed = list(policy['allowed_values'])
    if len(allowed) == 1:
        cond = {'field': policy['field'], 'operator': 'eq', 'value': allowed[0]}
    else:
        # 用 or 组而非 in：data_permission_filter 回写时会把 in 的 values 弄丢
        cond = {
            'type': 'or',
            'conditions': [
                {'field': policy['field'], 'operator': 'eq', 'value': v}
                for v in allowed
            ],
        }
    conds.append(cond)
    extra[marker] = True


def _filter_rows(object_type: str, data: Any) -> Any:
    if isinstance(data, list):
        return [row for row in data if not _is_hidden(object_type, row)]
    if isinstance(data, dict):
        for key in ('items', 'records', 'rows'):
            if isinstance(data.get(key), list):
                data[key] = [r for r in data[key]
                             if not _is_hidden(object_type, r)]
        if isinstance(data.get('data'), list):
            data['data'] = [r for r in data['data']
                            if not _is_hidden(object_type, r)]
    return data


def apply_read_result_filter(context) -> None:
    """结果集兜底：单条命中隐藏值 → 404 口径；列表剔除隐藏行。"""
    action = getattr(context, 'action', '')
    if action not in READ_ACTIONS and action not in LIST_ACTIONS:
        return
    object_type = getattr(context, 'object_type', '') or ''
    if object_type not in ROW_READ_POLICIES:
        return
    if can_see_hidden_rows(object_type, context=context):
        return
    result = getattr(context, 'result', None)
    if not result or not getattr(result, 'success', False):
        return
    data = getattr(result, 'data', None)
    if action in READ_ACTIONS:
        if _is_hidden(object_type, data):
            from meta.core.action_context import ActionResult
            context.result = ActionResult(
                success=False,
                message='记录不存在或无访问权限',
                errors=['NOT_FOUND'],
            )
        return
    result.data = _filter_rows(object_type, data)
