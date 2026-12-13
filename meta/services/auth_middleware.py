# -*- coding: utf-8 -*-
"""
权限检查中间件
"""

from functools import wraps
from flask import request, g, make_response, current_app
from meta.api._response_contract import error_response
from meta.services.token_service import TokenService
from meta.services.token_blacklist_service import token_blacklist_service
from meta.core.permission_gate import evaluate_code, evaluate
# [P8-P9-1] 用户上下文原语下沉 meta.core.user_context；同名再导出，外部 import 点不变。
from meta.core.user_context import current_user as get_current_user  # noqa: F401
from meta.core.user_context import is_admin  # noqa: F401


SELF_SERVICE_WHITELIST = {
    ('POST', '/api/v1/auth/change-password'),
    ('GET', '/api/v1/auth/me'),
    ('PUT', '/api/v1/users/self'),
    ('GET', '/api/v1/users/self'),
    ('GET', '/api/v1/data-permissions/self'),
}


def is_self_service():
    """Check if current request is a self-service operation"""
    return (request.method, request.path) in SELF_SERVICE_WHITELIST


def _extract_token():
    auth_header = request.headers.get('Authorization', '').strip()
    if auth_header and auth_header.lower().startswith('bearer '):
        token = auth_header[7:].strip()
        if token:
            return token
    token = request.cookies.get('auth_token')
    if token:
        return token
    return ''


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        token = _extract_token()

        if not token:
            return error_response('请先登录后再操作', error_code='unauthorized', status=401)

        try:
            if token_blacklist_service.is_blacklisted(token):
                return error_response('登录凭证已失效，请重新登录', error_code='token_blacklisted', status=401)
        except Exception:
            return error_response('认证服务暂时不可用，请稍后重试', error_code='auth_service_error', status=401)

        user_info = TokenService.verify_token(token)
        if not user_info:
            return error_response('登录已过期，请重新登录', error_code='token_expired', status=401)

        from meta.services.token_version_service import token_version_service
        user_id = user_info.get('user_id', 0)
        token_version = user_info.get('token_version', 0)
        if user_id and token_version and not token_version_service.check(user_id, token_version):
            return error_response('权限已变更，请重新登录', error_code='stale_session', status=401)

        g.current_user = user_info

        resp = make_response(f(*args, **kwargs))
        # [TEST-FIX] 在测试环境中不设置 auth_token cookie
        # 避免测试客户端累积 cookie 导致后续"未认证"测试意外通过
        if not current_app.config.get('TESTING'):
            resp.set_cookie(
                'auth_token',
                value=token,
                max_age=86400 * 7,
                httponly=True,
                secure=False,
                samesite='Lax',
                path='/',
            )
        return resp
    return decorated


def require_permission(permission_code: str):
    def decorator(f):
        @wraps(f)
        @login_required
        def decorated(*args, **kwargs):
            if is_self_service():
                return f(*args, **kwargs)

            # [FR-005] 功能权限判定统一走 PermissionGate
            if not evaluate_code(g.current_user, permission_code):
                return error_response(
                    '您没有执行该操作的权限',
                    error_code='forbidden',
                    status=403,
                    details={'required_permission': permission_code},
                )

            return f(*args, **kwargs)
        return decorated
    return decorator


def require_permission_any(*permission_codes):
    """[Spec 19 M1 TR-002] 任一权限码放行（过渡期双码并存）

    语义：持有 codes 中任意一个（或 '*' 通配）即放行。
    用途：org_api 成员管理端点从 user:update 过渡到 org_member:manage 期间
    两码并存，避免一步到位破坏既有持码用户。
    """
    def decorator(f):
        @wraps(f)
        @login_required
        def decorated(*args, **kwargs):
            if is_self_service():
                return f(*args, **kwargs)

            # [FR-005] 功能权限判定统一走 PermissionGate
            if not any(evaluate_code(g.current_user, code) for code in permission_codes):
                return error_response(
                    '您没有执行该操作的权限',
                    error_code='forbidden',
                    status=403,
                    details={'required_permission_any': list(permission_codes)},
                )

            return f(*args, **kwargs)
        return decorated
    return decorator


def require_permission_unified(resource_type: str, action_code: str):
    """
    统一语义的权限检查装饰器
    
    参数：
    - resource_type: 业务对象类型
    - action_code: 服务动作编码
    """
    def decorator(f):
        @wraps(f)
        @login_required
        def decorated(*args, **kwargs):
            if is_self_service():
                return f(*args, **kwargs)
            
            # 构建权限编码
            permission_code = f"{resource_type}:{action_code}"

            # [FR-005] 功能权限判定统一走 PermissionGate
            if not evaluate_code(g.current_user, permission_code):
                return error_response(
                    '您没有执行该操作的权限',
                    error_code='forbidden',
                    status=403,
                    details={
                        'required_permission': permission_code,
                        'resource_type': resource_type,
                        'action_code': action_code,
                    },
                )

            return f(*args, **kwargs)
        return decorated
    return decorator


def check_generic_read_permission(object_type: str):
    """[P3 2026-11-10] 通用 BO 读接口（generic_api_mode=read_only）的对象级权限检查。

    只读档位解决的是「通用写口子」，不解决「谁能读」：执行账本等对象含
    params/result/error，必须按对象功能权限判定（canonical
    `<object_type>:read`，或在 yaml 的 authorization.permissions.read 声明）。
    管理员（'*'）始终放行。

    可在 before_request 阶段调用：此阶段 login_required 尚未把用户写入
    g.current_user，因此回落到自行验 token。

    Returns:
        None = 放行（含未登录/坏 token，交给 login_required 统一返回 401）；
        否则返回 allowed=False 的 PermissionDecision，调用方据此返回 403。
    """
    user_info = get_current_user()
    if user_info is None:
        token = _extract_token()
        if not token:
            return None
        try:
            user_info = TokenService.verify_token(token)
        except Exception:
            return None
    decision = evaluate(user_info, object_type, 'crud_read')
    return None if decision.allowed else decision


# [P8-P9-1] `is_admin` 已下沉 meta.core.user_context（V1 口径：拥有 '*' 通配即管理员），
# 本模块仅作同名再导出，见文件顶部导入。
