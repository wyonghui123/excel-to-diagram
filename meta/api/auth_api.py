# -*- coding: utf-8 -*-
"""
认证API

提供登录、登出、获取当前用户信息等接口
"""

from flask import Blueprint, request, jsonify, g, make_response, abort
from meta.api._response_contract import error_response, ok, ok_message
from meta.services.auth_provider import LocalAuthProvider, _hash_password_pbdkdf2
from meta.services.token_service import TokenService
from meta.services.auth_middleware import login_required, get_current_user, is_admin
from meta.services.rate_limiter import rate_limiter
from meta.services.token_blacklist_service import token_blacklist_service
from meta.core.datasource import get_data_source
from meta.core.tenant_sql_guard import tenant_condition
import os
from meta.core.db_path import get_meta_db_path

auth_bp = Blueprint('auth', __name__, url_prefix='/api/v1/auth')
# [租户模型 P2] 会话级租户切换（平台运维通道 P4 前仅拒绝普通用户）
session_bp = Blueprint('session', __name__, url_prefix='/api/v1/session')


def _is_production():
    """
    [FR-023] 检测当前是否为生产环境。
    多源判断,任一为 True 即视为生产:
    - FLASK_ENV == 'production' (标准 Flask)
    - FLASK_PRODUCTION == 'true' (项目自定义)
    - FLASK_ENV == 'staging' (staging 也视作生产,无 dev-login)

    Returns:
        bool: True 表示生产/staging 环境
    """
    flask_env = os.environ.get('FLASK_ENV', '').lower()
    flask_prod = os.environ.get('FLASK_PRODUCTION', '').lower() == 'true'
    return flask_env in ('production', 'staging') or flask_prod

_data_source = None
_auth_provider = None


def init_auth_services(data_source=None):
    global _data_source, _auth_provider
    if data_source:
        _data_source = data_source
    elif _data_source is None:
        # [INCIDENT-2026-09-03] 同 user_authenticate.py: 相对路径 fallback 依赖 cwd,
        # staging 上指向旧库导致登录崩溃, 优先用环境变量。
        db_path = os.environ.get('SQLITE_DB_PATH') or get_meta_db_path()
        _data_source = get_data_source("sqlite", database=db_path)
    _auth_provider = LocalAuthProvider(_data_source)


def _get_auth_provider():
    if _auth_provider is None:
        init_auth_services()
    return _auth_provider


def _extract_token_from_request():
    token = request.cookies.get('auth_token')
    if token:
        return token
    auth_header = request.headers.get('Authorization', '')
    if auth_header.startswith('Bearer '):
        return auth_header[7:]
    return None


# ── [租户模型 P4/T4.1] 平台运维租户切换字段 ──

def _can_switch_tenant(permissions) -> bool:
    """平台运维才允许切换租户（决策 17：普通用户恒 false）。

    权限码单一真源见 ``meta.core.platform_permissions``。
    """
    from meta.core.platform_permissions import TENANT_SWITCH, has_platform_permission

    return has_platform_permission(permissions, TENANT_SWITCH)


def _available_tenants() -> list:
    """可切换租户列表（active，不含平台租户 0）；异常时降级为空列表。"""
    from meta.core.tenancy import PLATFORM_TENANT_ID

    try:
        rows = _data_source.execute(
            "SELECT id, code, name, tenant_type FROM tenants "
            "WHERE status = 'active' AND id != ? ORDER BY id",
            [PLATFORM_TENANT_ID],
        ).fetchall()
    except Exception:
        return []
    return [
        {'id': int(r[0]), 'code': r[1], 'name': r[2], 'tenant_type': r[3]}
        for r in rows
    ]


def _tenant_switch_fields(permissions) -> dict:
    """登录/会话响应中的租户切换字段（仅授权时附带可选租户）。"""
    can_switch = _can_switch_tenant(permissions)
    return {
        'can_switch_tenant': can_switch,
        'available_tenants': _available_tenants() if can_switch else [],
    }


@auth_bp.route('/login', methods=['POST'])
def login():
    client_ip = request.headers.get('X-Forwarded-For', request.remote_addr)
    if client_ip is not None and ',' in client_ip:
        client_ip = client_ip.split(',')[0].strip()

    data = request.get_json(silent=True) or {}
    username = data.get('username', '').strip()
    password = data.get('password', '')

    if not username or not password:
        return error_response('用户名和密码不能为空')

    is_locked, lockout_msg = rate_limiter.check_rate_limit(client_ip, username)
    if is_locked:
        return error_response(lockout_msg, status=429)

    provider = _get_auth_provider()
    user_info = provider.authenticate({'username': username, 'password': password})

    if not user_info:
        is_locked, lockout_msg = rate_limiter.record_failed_attempt(client_ip, username)
        if is_locked:
            return error_response(lockout_msg, status=429)
        return error_response(f'用户名或密码错误 ({lockout_msg})', status=401)

    rate_limiter.record_successful_attempt(client_ip, username)

    token, expires_at = TokenService.create_token(user_info)

    cursor = _data_source.execute(
        "SELECT must_change_password FROM users WHERE id = ?",
        [user_info.user_id]
    )
    row = cursor.fetchone()
    must_change_password = bool(row[0]) if row else False

    # [租户模型 P2] 登录即确定租户：平台租户(0)不允许普通会话持有
    from meta.core.tenant_context import (
        is_enforce_enabled, resolve_user_tenant, tenant_status, tenant_summary,
    )
    from meta.core.tenancy import DEFAULT_TENANT_ID, PLATFORM_TENANT_ID
    from flask import session

    tenant_id = resolve_user_tenant(user_info.user_id, _data_source)
    if tenant_id is None:
        tenant_id = DEFAULT_TENANT_ID
    if tenant_id == PLATFORM_TENANT_ID:
        return error_response('平台租户不可用于普通登录', status=403)
    status = tenant_status(tenant_id, _data_source)
    if status is not None and status != 'active':
        return error_response(
            '租户已停用，请联系管理员', code='tenant_disabled', status=403)
    session['user_id'] = user_info.user_id
    session['username'] = user_info.username
    session['display_name'] = user_info.display_name
    session['logged_in'] = True
    session['tenant_id'] = tenant_id

    response = make_response(jsonify({
        'success': True,
        'data': {
            'user': {
                'user_id': user_info.user_id,
                'username': user_info.username,
                'display_name': user_info.display_name,
                'email': user_info.email,
                'roles': user_info.roles,
                'permissions': user_info.permissions,
            },
            'token': token,
            'must_change_password': must_change_password,
            'tenant': tenant_summary(tenant_id, _data_source),
            **_tenant_switch_fields(user_info.permissions),
            'tenant_enforce_enabled': is_enforce_enabled(),
        },
        'message': '登录成功',
    }))
    response.set_cookie(
        'auth_token',
        value=token,
        max_age=86400 * 7,
        httponly=True,
        secure=False,
        samesite='Lax',
        path='/',
    )
    return response


@auth_bp.route('/logout', methods=['POST'])
@login_required
def logout():
    token = _extract_token_from_request()
    if token:
        payload = TokenService.extract_payload_without_verification(token)
        if payload and 'exp' in payload:
            from datetime import datetime
            expires_at = datetime.utcfromtimestamp(payload['exp'])
            token_blacklist_service.add_to_blacklist(token, expires_at)
    response = make_response(jsonify({
        'success': True,
        'message': '登出成功',
    }))
    response.delete_cookie('auth_token', path='/')
    return response


@auth_bp.route('/me', methods=['GET'])
@login_required
def get_current_user_info():
    user = get_current_user()
    if not user:
        return error_response('未登录', status=401)

    # [租户模型 P2] 会话恢复返回租户上下文；普通用户不允许切换租户（决策 17）
    from flask import session

    from meta.core.tenant_context import (
        current_tenant_id, is_enforce_enabled, resolve_user_tenant,
        set_tenant_context, tenant_summary,
    )

    # session 缺失（JWT-only / 会话重建）时回退到用户归属租户，避免默认成 1
    tenant_id = session.get('tenant_id')
    if tenant_id is None:
        tenant_id = resolve_user_tenant(user.get('user_id'))
        if tenant_id is not None:
            session['tenant_id'] = int(tenant_id)
            set_tenant_context(int(tenant_id))
    if tenant_id is None:
        tenant_id = current_tenant_id()

    return ok({
        'user_id': user.get('user_id'),
        'username': user.get('username'),
        'display_name': user.get('display_name'),
        'email': user.get('email'),
        'roles': user.get('roles', []),
        'permissions': user.get('permissions', []),
        'is_admin': is_admin(user),
        'tenant': tenant_summary(tenant_id),
        **_tenant_switch_fields(user.get('permissions', [])),
        'tenant_enforce_enabled': is_enforce_enabled(),
    })


@session_bp.route('/tenant', methods=['POST'])
@login_required
def switch_tenant():
    """切换当前会话租户（T4.1：平台运维授权 + 切换留痕）。"""
    from flask import session

    from meta.core.tenancy import PLATFORM_TENANT_ID
    from meta.core.tenant_context import (
        is_enforce_enabled, set_tenant_context, tenant_summary,
    )

    from meta.core.platform_permissions import TENANT_SWITCH, has_platform_permission

    user = get_current_user() or {}
    permissions = user.get('permissions') or []
    if not has_platform_permission(permissions, TENANT_SWITCH):
        return error_response('无租户切换权限', code='tenant_switch_forbidden', status=403)

    payload = request.get_json(silent=True) or {}
    try:
        tenant_id = int(payload.get('tenant_id'))
    except (TypeError, ValueError):
        return error_response('tenant_id 必填且必须为整数', code='invalid_param', status=400)
    if tenant_id == PLATFORM_TENANT_ID:
        return error_response('平台租户不可切换进入', code='tenant_switch_forbidden', status=403)

    row = _data_source.execute(
        "SELECT status FROM tenants WHERE id = ?", [tenant_id]
    ).fetchone()
    if not row:
        return error_response('租户不存在', code='tenant_not_found', status=404)
    if row[0] != 'active':
        return error_response('租户已停用', code='tenant_disabled', status=403)

    previous_tenant_id = session.get('tenant_id')
    session['tenant_id'] = tenant_id
    set_tenant_context(tenant_id)

    # [T4.1] 跨租户切换留痕：平台运维审计必需
    try:
        from meta.core.datasource import resolve_audit_data_source
        from meta.services.audit_service import AuditService

        AuditService(resolve_audit_data_source(_data_source)).log(
            object_type='tenant',
            object_id=tenant_id,
            action='UPDATE',
            old_data={'tenant_id': previous_tenant_id},
            new_data={'tenant_id': tenant_id},
            user_id=user.get('user_id'),
            user_name=user.get('username'),
            ip_address=request.headers.get('X-Forwarded-For', request.remote_addr),
        )
    except Exception:
        pass

    return ok({
        'tenant': tenant_summary(tenant_id, _data_source),
        **_tenant_switch_fields(permissions),
        'tenant_enforce_enabled': is_enforce_enabled(),
    }, '租户已切换')


@auth_bp.route('/dev-login', methods=['GET'])
def dev_login():
    # [FR-023] 生产环境直接 404,隐藏端点存在性
    if _is_production():
        # 不记录日志,避免泄露存在性
        abort(404)

    username = request.args.get('username', 'admin')
    dev_mode = os.environ.get('FLASK_ENV') in ('development', 'dev', None)
    if not dev_mode:
        # 非开发/生产环境(如显式设置其他 FLASK_ENV),返回 403
        return error_response('仅开发环境可用', status=403)

    provider = _get_auth_provider()
    cursor = _data_source.execute(
        "SELECT id, username, display_name, email FROM users WHERE username = ?", [username]
    )
    row = cursor.fetchone()
    if not row:
        return error_response(f'用户 {username} 不存在', status=404)

    # [PG 租户上下文] TENANT_REQUIRE_CONTEXT=1 时，登录前尚无 session 租户；
    # 先按用户归属租户建立请求上下文，供下方 tenant_condition 使用。
    from meta.core.tenant_context import resolve_user_tenant, set_tenant_context
    _dev_tenant_id = resolve_user_tenant(row[0], _data_source)
    if _dev_tenant_id is not None:
        set_tenant_context(int(_dev_tenant_id))

    # [FIX 2026-09-17] 同时纳入直接用户授权 (user_permission_sets),
    # 之前只走 org_permission_sets, admin 的 user_permission_sets=admin → permission_set=admin → '*'
    # 在 org_permission_sets 为空时全部丢失, dev-login 拿到空 permissions, is_admin() 返回 False。
    u_clause, u_params = tenant_condition('users', _data_source, column_prefix='u.')
    ups_clause, ups_params = tenant_condition(
        'user_permission_sets', _data_source, column_prefix='ups.')
    gr_clause, gr_params = tenant_condition(
        'org_permission_sets', _data_source, column_prefix='gr.')
    ugm_clause, ugm_params = tenant_condition(
        'org_members', _data_source, column_prefix='ugm.')
    u_on = (' AND ' + u_clause) if u_clause else ''
    ups_on = (' AND ' + ups_clause) if ups_clause else ''
    gr_on = (' AND ' + gr_clause) if gr_clause else ''
    ugm_on = (' AND ' + ugm_clause) if ugm_clause else ''
    cursor2 = _data_source.execute(
        "SELECT r.name, r.code, p.code "
        "FROM permission_sets r "
        "JOIN users u ON u.username = ?" + u_on + " "
        "LEFT JOIN user_permission_sets ups ON ups.user_id = u.id AND ups.permission_set_id = r.id" + ups_on + " "
        "LEFT JOIN org_permission_sets gr ON gr.permission_set_id = r.id" + gr_on + " "
        "LEFT JOIN org_members ugm ON ugm.org_id = gr.org_id AND ugm.user_id = u.id" + ugm_on + " "
        "LEFT JOIN permission_set_permissions rp ON r.id = rp.permission_set_id "
        "LEFT JOIN permissions p ON rp.permission_id = p.id "
        "WHERE ups.id IS NOT NULL OR ugm.id IS NOT NULL",
        [username] + list(u_params) + list(ups_params) + list(gr_params) + list(ugm_params)
    )
    rows = cursor2.fetchall()
    roles = {}
    permissions = set()
    for r in rows:
        role_key = r[1]
        if role_key not in roles:
            roles[role_key] = {'name': r[0], 'code': r[1]}
        if r[2]:
            permissions.add(r[2])
    roles = list(roles.values())
    permissions = list(permissions)
    # admin 的 permission_set 会展开全部权限行，JWT 随之超过浏览器单 cookie 4096 字节上限
    # （Chromium 直接丢弃 auth_token → /me 401）。已含通配符 '*' 时收敛，语义等价且与 /me 一致。
    if '*' in permissions:
        permissions = ['*']

    from meta.services.auth_provider import UserInfo
    user_info = UserInfo(
        user_id=row[0], username=row[1], display_name=row[2],
        email=row[3], roles=roles, permissions=permissions
    )
    token, _ = TokenService.create_token(user_info)

    # [租户模型 P2] dev-login 与正式登录同路径解析租户
    from meta.core.tenancy import DEFAULT_TENANT_ID, PLATFORM_TENANT_ID
    from meta.core.tenant_context import (
        is_enforce_enabled, resolve_user_tenant, tenant_status, tenant_summary,
    )

    tenant_id = resolve_user_tenant(row[0], _data_source) or DEFAULT_TENANT_ID
    if tenant_id == PLATFORM_TENANT_ID:
        return error_response('平台租户不可用于普通登录', status=403)
    status = tenant_status(tenant_id, _data_source)
    if status is not None and status != 'active':
        return error_response(
            '租户已停用，请联系管理员', code='tenant_disabled', status=403)

    response = make_response(jsonify({
        'success': True,
        'data': {
            'user': {'user_id': row[0], 'username': row[1], 'display_name': row[2]},
            'tenant': tenant_summary(tenant_id, _data_source),
            **_tenant_switch_fields(permissions),
            'tenant_enforce_enabled': is_enforce_enabled(),
        },
        'message': f'dev-login: {username}',
    }))
    # P2 修复：写 session（兼容 auth_helpers.is_authenticated()）
    from flask import session
    session['user_id'] = row[0]
    session['username'] = row[1]
    session['display_name'] = row[2]
    session['tenant_id'] = tenant_id
    session['logged_in'] = True
    session.permanent = True
    response.set_cookie(
        'auth_token', value=token,
        max_age=86400 * 7, httponly=True, secure=False,
        samesite='Lax', path='/',
    )
    return response


@auth_bp.route('/change-password', methods=['POST'])
@login_required
def change_password():
    user = get_current_user()
    user_id = user.get('user_id')
    username = user.get('username', '')

    client_ip = request.headers.get('X-Forwarded-For', request.remote_addr)
    if client_ip is not None and ',' in client_ip:
        client_ip = client_ip.split(',')[0].strip()

    is_locked, lockout_msg = rate_limiter.check_rate_limit(client_ip, username)
    if is_locked:
        return error_response(lockout_msg, status=429)

    data = request.get_json(silent=True) or {}
    old_password = data.get('old_password', '')
    new_password = data.get('new_password', '')

    if not old_password or not new_password:
        return error_response('旧密码和新密码不能为空')

    if len(new_password) < 6:
        return error_response('新密码长度不能少于6位')

    provider = _get_auth_provider()
    user_info = provider.authenticate({
        'username': username,
        'password': old_password
    })

    if not user_info:
        is_locked, lockout_msg = rate_limiter.record_failed_attempt(client_ip, username)
        response_data = {
            'success': False,
            'message': '旧密码错误',
        }
        if not is_locked:
            response_data['message'] += f' ({lockout_msg})'
        return jsonify(response_data), 400

    rate_limiter.record_successful_attempt(client_ip, username)

    new_hash = _hash_password_pbdkdf2(new_password)

    from meta.core.tenant_sql_guard import apply_tenant_scope

    pwd_sql, pwd_params = apply_tenant_scope(
        "UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?",
        [new_hash, user_id], 'users', data_source=_data_source)
    with _data_source.transaction():
        _data_source.execute(pwd_sql, pwd_params)

    client_ip_addr = request.headers.get('X-Forwarded-For', request.remote_addr)
    if ',' in client_ip_addr:
        client_ip_addr = client_ip_addr.split(',')[0].strip()

    # [FR-004] 审计写入统一走 AuditService.log（自动获得 transaction_id/outcome）
    try:
        from meta.core.datasource import resolve_audit_data_source
        from meta.services.audit_service import AuditService
        AuditService(resolve_audit_data_source(_data_source)).log(
            object_type='user',
            object_id=user_id,
            action='UPDATE',
            old_data={'password_hash': '***'},
            new_data={'password_hash': '***'},
            user_id=user_id,
            user_name=username,
            ip_address=client_ip_addr,
        )
    except Exception as e:
        # 不影响主流程, 仅记录警告
        import logging
        logging.getLogger(__name__).warning(f"[Audit] password change audit failed: {e}")

    return ok_message('密码修改成功')
