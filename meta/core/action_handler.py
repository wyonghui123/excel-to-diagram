# -*- coding: utf-8 -*-
"""平台 Action runtime handler 公共封装（PF-04）。

统一解析 data_source / actor / 参数，统一事务包裹与领域错误信封，
避免各领域服务重复 `_handler_ds/_handler_actor/_run_handler` 模板。
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, Optional

from meta.core.domain_error import DomainError


def resolve_action_ds():
    from meta.core.action_audit import resolve_action_data_source
    return resolve_action_data_source()


def resolve_actor(context: Optional[Dict[str, Any]] = None) -> Any:
    context = context or {}
    return context.get('actor') or context.get('user') or context.get('user_id')


def resolve_int_param(params: Optional[Dict[str, Any]],
                      context: Optional[Dict[str, Any]],
                      keys: Iterable[str], name: str = 'id',
                      *, required: bool = True,
                      error_code: str = 'INVALID_ARGUMENT') -> Optional[int]:
    params = params or {}
    value = None
    for key in keys:
        if params.get(key) not in (None, ''):
            value = params.get(key)
            break
    if value in (None, '') and context:
        value = context.get('record_id') or (context.get('record') or {}).get('id')
    if value in (None, ''):
        if not required:
            return None
        raise DomainError(error_code, '缺少 %s' % name, 400)
    try:
        return int(value)
    except (TypeError, ValueError):
        raise DomainError('INVALID_NUMBER', '%s 非法: %s' % (name, value), 400)


def run_handler(func: Callable[[Any, Dict[str, Any], Dict[str, Any]], Any],
                params: Optional[Dict[str, Any]] = None,
                context: Optional[Dict[str, Any]] = None,
                *, success_message: str = '操作成功') -> Dict[str, Any]:
    """执行 handler 函数并封装标准结果信封。

    `func(ds, params, context)` 在事务内执行；DomainError / ValueError 转错误信封。
    """
    ds = resolve_action_ds()
    try:
        already_in_tx = bool(getattr(ds, 'in_transaction', False))
        if hasattr(ds, 'transaction') and not already_in_tx:
            with ds.transaction():
                data = func(ds, params or {}, context or {})
        else:
            data = func(ds, params or {}, context or {})
        return {'success': True, 'data': data, 'message': success_message}
    except DomainError as exc:
        payload = {'code': exc.code, 'message': exc.message}
        if exc.data is not None:
            payload['data'] = exc.data
        return {'success': False, 'error': payload, 'message': exc.message}
    except ValueError as exc:
        return {'success': False,
                'error': {'code': 'expense_validation_error',
                          'message': str(exc)},
                'message': str(exc)}


__all__ = ['resolve_action_ds', 'resolve_actor', 'resolve_int_param', 'run_handler']
