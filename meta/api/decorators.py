# -*- coding: utf-8 -*-
from functools import wraps
from flask import g, request
import logging

from meta.api._response_contract import error_response
from meta.core.permission_gate import declare_permission, evaluate_code

logger = logging.getLogger(__name__)


def require_permission(permission_code):
    """
    API 端点权限校验装饰器

    在 @login_required 之后使用，确保当前用户拥有指定权限。
    无权限时返回 403 Forbidden。

    [FR-005] 判定统一走 meta.core.permission_gate（与 BO 拦截器共用同一解析）。

    Usage:
        @app.route('/api/v1/users')
        @login_required
        @require_permission('user_read')
        def get_users():
            ...
    """
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            user_info = g.get('current_user')
            if not user_info:
                return error_response('请先登录后再操作', error_code='unauthorized', status=401)

            if not evaluate_code(user_info, permission_code):
                logger.warning(
                    f"[require_permission] Denied: user_id={user_info.get('user_id')}, "
                    f"permission={permission_code}, "
                    f"path={request.path}"
                )
                return error_response(
                    '您没有执行该操作的权限',
                    error_code='forbidden',
                    status=403,
                    details={'required_permission': permission_code},
                )

            return f(*args, **kwargs)
        # [EX-05 2026-12-18] 绑定内省：契约测试据此校验权限码均有权威声明
        wrapper._permission_binding = {'kind': 'permission',
                                       'value': permission_code}
        return wrapper
    return decorator


def require_action_permission(action_ref: str):
    """按 BO YAML `action_runtime` 声明的 permission 鉴权（路由不重复硬编码权限码）。"""
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            from meta.core.action_runtime_loader import declared_action_permission
            permission_code = declared_action_permission(action_ref)
            if not permission_code:
                logger.error(
                    f"[require_action_permission] action_runtime 缺少权限声明: {action_ref}")
                return error_response(
                    '动作权限声明缺失: %s' % action_ref,
                    error_code='action_permission_missing',
                    status=500,
                )
            user_info = g.get('current_user')
            if not user_info:
                return error_response('请先登录后再操作', error_code='unauthorized', status=401)
            if not evaluate_code(user_info, permission_code):
                logger.warning(
                    f"[require_action_permission] Denied: user_id={user_info.get('user_id')}, "
                    f"action={action_ref}, permission={permission_code}, path={request.path}"
                )
                return error_response(
                    '您没有执行该操作的权限',
                    error_code='forbidden',
                    status=403,
                    details={'required_permission': permission_code,
                             'action_ref': action_ref},
                )
            return f(*args, **kwargs)
        wrapper._permission_binding = {'kind': 'action', 'value': action_ref}
        return wrapper
    return decorator


__all__ = ['require_action_permission', 'require_permission', 'declare_permission']
