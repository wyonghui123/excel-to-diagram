# -*- coding: utf-8 -*-
"""
用户管理API - 基于BOFramework重构版本

使用元数据驱动的BOFramework实现统一的CRUD操作和审计日志。
"""

import os
import logging
from datetime import datetime
from flask import Blueprint, request, jsonify, g
from meta.api._response_contract import ok, ok_message, error_response
from meta.core.query_spec import parse_query_spec
from meta.services.auth_middleware import login_required, require_permission, get_current_user, is_admin
from meta.services.query.virtual_sort import _build_audit_derived_order_join
from meta.services.permission_service import PermissionService
from meta.services.auth_provider import _hash_password_pbdkdf2
from meta.services.data_permission_service import DataPermissionService
from meta.services.org_service import OrgService
from meta.services.audit_interceptor import AuditInterceptor as SvcAuditInterceptor
from meta.core.bo_framework import BOFramework
from meta.core.interceptors.persistence_interceptor import PersistenceInterceptor
from meta.core.interceptors.audit_interceptor import AuditInterceptor
from meta.core.interceptors.context_interceptor import ContextInterceptor
from meta.core.datasource import get_data_source
from meta.core.yaml_loader import register_from_directory, get_yaml_schema_dir
from meta.core.db_path import get_meta_db_path
from meta.core.permission_flags import get_membership_source
from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_condition

logger = logging.getLogger(__name__)

user_bp = Blueprint('user', __name__, url_prefix='/api/v1/users')

_data_source = None
_bo_framework = None
_perm_service = None
_data_perm_service = None
_org_service = None
_svc_audit_interceptor = None


def _tenant_scoped_user_sql(table, sql, params=None):
    """[租户模型 P2] 为 users 相关 raw SQL 追加租户谓词。"""
    return apply_tenant_scope(sql, list(params or []), table, data_source=_data_source)


def init_user_services(data_source=None):
    """初始化用户服务"""
    global _data_source, _perm_service, _data_perm_service, _org_service, _svc_audit_interceptor
    
    if data_source:
        _data_source = data_source
    elif _data_source is None:
        db_path = get_meta_db_path()
        _data_source = get_data_source("sqlite", database=db_path)
    
    schema_dir = get_yaml_schema_dir()
    register_from_directory(schema_dir)
    
    _perm_service = PermissionService(_data_source)
    _data_perm_service = DataPermissionService(_data_source)
    _org_service = OrgService(_data_source)
    _svc_audit_interceptor = SvcAuditInterceptor(_data_source)


def _get_bo_framework():
    """获取全局 BOFramework 实例（在server.py中初始化）"""
    from meta.core.bo_framework import bo_framework
    return bo_framework


def _get_perm_service():
    """获取权限服务实例"""
    if _perm_service is None:
        init_user_services()
    return _perm_service


def _get_data_perm_service():
    """获取数据权限服务实例"""
    if _data_perm_service is None:
        init_user_services()
    return _data_perm_service


def _get_org_service():
    """获取用户组服务实例"""
    if _org_service is None:
        init_user_services()
    return _org_service


def _get_svc_audit_interceptor():
    """获取审计日志拦截器实例"""
    if _svc_audit_interceptor is None:
        init_user_services()
    return _svc_audit_interceptor


# 用户表允许排序的字段白名单（防止 SQL 注入）
# 注意：users 表的物理列；'updated_at' 是 audit_logs 派生的虚拟字段
_USER_SORTABLE_COLUMNS = frozenset({
    'id', 'username', 'email', 'display_name', 'status',
    'sso_provider', 'last_login_at', 'created_at', 'updated_at',
})
_USER_PHYSICAL_COLUMNS = frozenset({
    'id', 'username', 'email', 'display_name', 'status',
    'sso_provider', 'last_login_at', 'created_at',
})


def _parse_sort_params():
    """从 query string 解析排序参数，兼容两种常见约定。

    约定 1（El-Table v2 / Element Plus）:
        ?sort_by=updated_at&order=desc
    约定 2（Django REST framework）:
        ?ordering=-updated_at     ← '-' 前缀表示 DESC

    Returns:
        (sort_by, sort_dir) 元组，sort_dir 为 'asc' 或 'desc'。
        无参数时默认 ('id', 'asc')，保持与原始行为兼容。
    """
    # 约定 1
    sort_by = request.args.get('sort_by', '').strip()
    order = request.args.get('order', '').strip().lower()
    if sort_by:
        if order not in ('asc', 'desc'):
            order = 'asc'
        return sort_by, order

    # 约定 2
    ordering = request.args.get('ordering', '').strip()
    if ordering:
        if ordering.startswith('-'):
            return ordering[1:], 'desc'
        return ordering, 'asc'

    return 'id', 'asc'


def _build_user_order_sql(sort_by: str, sort_dir: str):
    """根据排序字段构造 (join_clause, order_by_sql) 元组。

    物理列（id/username/...）直接 ORDER BY；虚拟字段（updated_at）走
    audit_logs 子查询聚合。

    Args:
        sort_by: 排序字段名（必须已在 _USER_SORTABLE_COLUMNS 白名单内）
        sort_dir: 'asc' 或 'desc'

    Returns:
        (join_clause, order_by_sql):
        - join_clause: 例如 "LEFT JOIN (SELECT ... FROM v_audit_all ...) _audit_sort ON ..."
                       若无需 JOIN 则返回空串
        - order_by_sql: 例如 "_audit_sort._audit_value DESC" 或 "users.username ASC"
    """
    # 防御：白名单校验（防 SQL 注入）
    if sort_by not in _USER_SORTABLE_COLUMNS:
        sort_by = 'id'
    if sort_dir not in ('asc', 'desc'):
        sort_dir = 'asc'

    if sort_by == 'updated_at':
        # 走 audit_logs 子查询
        result = _build_audit_derived_order_join(
            table_name='users', obj_type='user',
            sort_field='updated_at', sort_direction=sort_dir,
        )
        if not result:
            # fallback: 退回到 created_at 排序（不会出错）
            return '', f'users.created_at {sort_dir.upper()}'
        join_clause, order_alias, sort_dir = result
        return join_clause, f'{order_alias} {sort_dir.upper()}'

    # 物理列：直接 ORDER BY
    return '', f'users.{sort_by} {sort_dir.upper()}'


def _set_user_context():
    """设置用户上下文"""
    current_user = get_current_user()
    bo = _get_bo_framework()
    bo.set_user_context(
        user_id=current_user.get('user_id'),
        user_name=current_user.get('display_name', current_user.get('username', 'unknown')),
        ip_address=request.remote_addr,
    )


def _guard_membership_projection(org_ids):
    """[M2-2] projection 模式下禁止人员接口直写 org_members。

    规格 §M2-2：``HCM_MEMBERSHIP_SOURCE=projection`` 时成员关系由 HCM 投影服务
    唯一写入。拦截放在事务开始前，避免「用户已创建、成员部分写入」的脏状态。

    Returns:
        错误响应（Flask Response）或 None（允许继续）。
    """
    if org_ids and get_membership_source() == 'projection':
        return error_response(
            '成员关系由 HCM 投影服务维护，人员接口不再直接写入组织成员；请通过任职/调动流程变更',
            status=400,
        )
    return None


@user_bp.route('', methods=['GET'])
@login_required
def list_users():
    """列出用户（带权限过滤）"""
    current_user = get_current_user()
    user_id = current_user.get('user_id')
    
    has_all_permission = is_admin()
    has_group_permission = _get_perm_service().has_permission(user_id, 'user:manage:group')
    
    if not has_all_permission and not has_group_permission:
        return error_response('需要用户管理权限', status=403)

    spec = parse_query_spec(request.args)
    page, page_size = spec.page, spec.page_size
    keyword = request.args.get('keyword', '').strip()
    org_id = request.args.get('org_id', type=int)

    # [FIX 2026-06-08] 排序参数解析：兼容两种常见约定
    # 1. El-Table v2 / Element Plus: ?sort_by=updated_at&order=desc
    # 2. Django REST:              ?ordering=-updated_at  (前缀 '-' 表示 DESC)
    sort_by, sort_dir = _parse_sort_params()

    conditions = []
    params = []

    if keyword:
        conditions.append("(username LIKE ? OR display_name LIKE ? OR email LIKE ?)")
        kw = f'%{keyword}%'
        params.extend([kw, kw, kw])

    if org_id:
        conditions.append("id IN (SELECT user_id FROM org_members WHERE org_id = ?)")
        params.append(org_id)

    tenant_clause, tenant_params = tenant_condition('users', _data_source, column_prefix='users.')
    if tenant_clause:
        conditions.append(tenant_clause)
        params.extend(tenant_params)

    if not has_all_permission and has_group_permission:
        manageable_user_ids = _get_org_service().get_manageable_users(user_id, has_all_permission=False)
        if not manageable_user_ids:
            return jsonify({
                'success': True,
                'data': [],
                'total': 0,
                'page': page,
                'page_size': page_size,
            })
        placeholders = ','.join(['?' for _ in manageable_user_ids])
        conditions.append(f"id IN ({placeholders})")
        params.extend(manageable_user_ids)

    where_clause = " AND ".join(conditions) if conditions else "1=1"

    count_sql = f"SELECT COUNT(*) FROM users WHERE {where_clause}"
    cursor = _data_source.execute(count_sql, tuple(params))
    total = cursor.fetchone()[0]

    offset = (page - 1) * page_size

    # [FIX 2026-06-08] 构造 ORDER BY：物理字段直接排序，updated_at 走 audit JOIN
    # [V007.51 Phase 2] 物化列优先：users 表有物化 updated_at 列，优先直接读取
    join_clause, order_by = _build_user_order_sql(sort_by, sort_dir)

    # [V007.51] 检查是否可用物化列（零 JOIN 开销）
    _use_materialized = False
    if not join_clause:
        audit_result = _build_audit_derived_order_join(
            table_name='users', obj_type='user',
            sort_field='updated_at', sort_direction='asc',
        )
        if audit_result:
            join_clause = audit_result[0]
            # V007.51: join_clause 为空字符串表示走物化列
            if join_clause == "":
                _use_materialized = True
                order_by_materialized = audit_result[1]  # COALESCE(users.updated_at, users.created_at)

    # [V007.51] 物化列路径：直接从 users.updated_at 读取，不需要 _audit_sort
    if _use_materialized:
        data_sql = f"""
            SELECT users.id, users.username, users.email, users.display_name,
                   users.status, users.sso_provider, users.last_login_at, users.created_at,
                   COALESCE(users.updated_at, users.created_at) AS updated_at
            FROM users
            WHERE {where_clause}
            ORDER BY {order_by}
            LIMIT ? OFFSET ?
        """
    else:
        # 回退：走 _audit_sort LEFT JOIN
        data_sql = f"""
            SELECT users.id, users.username, users.email, users.display_name,
                   users.status, users.sso_provider, users.last_login_at, users.created_at,
                   _audit_sort._audit_value AS updated_at
            FROM users {join_clause}
            WHERE {where_clause}
            ORDER BY {order_by}
            LIMIT ? OFFSET ?
        """
    cursor = _data_source.execute(data_sql, tuple(params + [page_size, offset]))
    columns = [desc[0] for desc in cursor.description]
    users = [dict(zip(columns, row)) for row in cursor.fetchall()]

    # [FR-006] 批量获取用户角色, 避免 N+1 查询
    if users:
        user_ids = [u['id'] for u in users]
        placeholders = ','.join(['?'] * len(user_ids))
        cursor = _data_source.execute(
            f"SELECT ugm.user_id, r.id, r.code, r.name, r.description, r.is_system "
            f"FROM permission_sets r "
            f"JOIN org_permission_sets gr ON r.id = gr.permission_set_id "
            f"JOIN org_members ugm ON gr.org_id = ugm.org_id "
            f"WHERE ugm.user_id IN ({placeholders})",
            user_ids
        )
        role_map = {}
        for row in cursor.fetchall():
            uid = row[0]
            if uid not in role_map:
                role_map[uid] = []
            role_map[uid].append({
                'id': row[1], 'code': row[2], 'name': row[3],
                'description': row[4], 'is_system': row[5]
            })
        for u in users:
            u['roles'] = role_map.get(u['id'], [])
    else:
        for u in users:
            u['roles'] = []

    return jsonify({
        'success': True,
        'data': users,
        'total': total,
        'page': page,
        'page_size': page_size,
    })


@user_bp.route('', methods=['POST'])
@login_required
def create_user():
    """创建用户

    [Spec 19 M2 FR-004] 委托管理员（持有 org_member:manage / user:create /
    user:manage:group 任一码）可在受托组织范围内创建用户，必须指定 org_ids
    （归属组织，须全部落在受托子树内）；全局管理员 org_ids 可选。
    """
    current = get_current_user()
    user_permissions = current.get('permissions', []) or []
    is_super = is_admin()
    is_delegate = (
        'org_member:manage' in user_permissions
        or 'user:create' in user_permissions
        or 'user:manage:group' in user_permissions
    )
    if not is_super and not is_delegate:
        return error_response('需要管理员权限或组织管理委托', status=403)

    data = request.get_json(silent=True) or {}
    username = data.get('username', '').strip()
    password = data.get('password', '')
    email = data.get('email', '').strip()
    display_name = data.get('display_name', '').strip()

    if not username:
        return error_response('用户名不能为空', status=400)

    if password and len(password) < 6:
        return error_response('密码长度不能少于6位', status=400)

    # [Spec 19 M2 FR-004] 归属组织与行级范围校验（钥匙二）
    raw_org_ids = data.get('org_ids') or []
    org_ids = []
    for v in raw_org_ids:
        try:
            org_ids.append(int(v))
        except (TypeError, ValueError):
            return error_response(f'org_ids 含非法值: {v}', status=400)

    if not is_super:
        if not org_ids:
            return error_response('受托管理员创建用户必须指定 org_ids（归属组织）', status=400)
        from meta.services.org_admin_scope_service import OrgAdminScopeService
        from meta.core.bo_framework import bo_framework as _bof
        scope_svc = OrgAdminScopeService(_bof._data_source)
        for oid in org_ids:
            ok, reason = scope_svc.check_org_scope(current.get('user_id'), oid, 'crud_create')
            if not ok:
                from meta.core.permission_audit import log_permission_decision
                log_permission_decision(
                    user_id=current.get('user_id'),
                    target_type='user', target_id=None, action='create',
                    decision='deny',
                    reason=f'create user with org#{oid}: {reason}',
                    interceptor='user_api.create_user',
                )
                return error_response(f'组织 #{oid} 不在受托范围内（{reason}）', status=403)

    # [M2-2] projection 模式：成员关系由 HCM 投影服务写，接口在事务前拒绝
    guard_error = _guard_membership_projection(org_ids)
    if guard_error:
        return guard_error

    sql, params = _tenant_scoped_user_sql('users', "SELECT id FROM users WHERE username = ?", [username])
    cursor = _data_source.execute(sql, params)
    if cursor.fetchone():
        return error_response('用户名已存在', status=400)

    # [NEW] 2026-06-08: 留空时由 BO Framework 自动生成 12 位强随机临时密码
    user_payload = {
        'username': username,
        'email': email,
        'display_name': display_name or username,
        'status': 'active',
    }
    if password:
        user_payload['password_hash'] = _hash_password_pbdkdf2(password)

    _set_user_context()
    bo = _get_bo_framework()

    with bo.transaction():
        result = bo.create('user', user_payload)

        if not result.success:
            return error_response(result.message, status=400)

        user_id = result.data['id']
        generated_temp_password = result.data.get('generated_temp_password')

        # [Spec 19 M2 FR-004] 绑定归属组织（org_members）
        if org_ids:
            org_service = _get_org_service()
            for oid in org_ids:
                org_service.add_member(oid, user_id)

        role_ids = data.get('role_ids', [])
        for permission_set_id in role_ids:
            _get_perm_service().assign_permission_set(user_id, permission_set_id)

    response_data = {'id': user_id, 'username': username}
    if generated_temp_password:
        response_data['generated_temp_password'] = generated_temp_password
        response_data['must_change_password'] = True
    return jsonify({
        'success': True,
        'data': response_data,
        'message': '用户创建成功',
    }), 201


@user_bp.route('/me', methods=['GET'])
@login_required
def get_current_user_profile():
    """获取当前用户个人信息"""
    current = get_current_user()
    user_id = current.get('user_id')

    # [FIX 2026-06-09] 使用全局 _data_source 而不是硬编码路径
    # 避免测试环境中 GET/PUT 使用不同数据库导致的不一致问题
    sql, params = _tenant_scoped_user_sql('users', 'SELECT * FROM users WHERE id = ?', [user_id])
    cursor = _data_source.execute(sql, params)
    row = cursor.fetchone()
    
    if not row:
        return error_response('用户不存在', status=404)
    
    cols = [d[0] for d in cursor.description]
    user = dict(zip(cols, row))
    
    # 移除敏感字段
    user.pop('password_hash', None)
    
    # 添加角色和权限信息
    user['roles'] = _get_perm_service().get_user_permission_sets(user_id)
    
    perm_service = _get_perm_service()
    user['permissions'] = perm_service.get_user_permissions(user_id)
    user['is_admin'] = is_admin()

    return ok(user)


@user_bp.route('/me', methods=['PUT'])
@login_required
def update_current_user_profile():
    """更新当前用户个人信息及偏好设置"""
    current = get_current_user()
    user_id = current.get('user_id')
    data = request.get_json(silent=True) or {}

    # [FIX 2026-06-09] status 字段只能通过 state_transition 操作修改, 普通 PUT 拒绝
    # 与 /<int:user_id> PUT 端点保持一致 (admin 和 self 都不允许通过 PUT 改 status)
    if 'status' in data:
        return error_response(
            '状态变更必须通过 state_transition 操作, 请使用相关按钮',
            error_code='STATUS_CHANGE_VIA_PUT_NOT_ALLOWED',
            status=400,
        )

    profile_fields = ['display_name', 'email']
    preference_fields = ['locale', 'timezone', 'date_style', 'time_style', 'hour_cycle']
    allowed_fields = profile_fields + preference_fields

    update_data = {k: v for k, v in data.items() if k in allowed_fields}

    if not update_data:
        return error_response('没有可更新的字段', status=400)

    _set_user_context()
    bo = _get_bo_framework()
    
    result = bo.update('user', user_id, update_data)
    
    if not result.success:
        return error_response(result.message, status=400)

    return ok_message('个人信息更新成功')


@user_bp.route('/<int:user_id>', methods=['GET'])
@login_required
def get_user(user_id):
    """获取用户详情"""
    try:
        if not is_admin() and get_current_user().get('user_id') != user_id:
            return error_response('无权查看', status=403)

        _set_user_context()
        bo = _get_bo_framework()
        
        result = bo.read('user', user_id)
        
        if not result.success:
            return error_response('用户不存在', status=404)

        user = result.data
        user['roles'] = _get_perm_service().get_user_permission_sets(user_id)
        user['permissions'] = _get_perm_service().get_user_permissions(user_id)
        user['groups'] = _get_org_service().get_orgs(user_id)
        user['data_permissions'] = _get_data_perm_service().get_all_user_data_permissions_with_groups(user_id)

        return ok(user)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return error_response(f'获取用户详情失败: {str(e)}', status=500)


@user_bp.route('/<int:user_id>/permission-preview', methods=['GET'])
@login_required
@require_permission('user:read')
def get_user_permission_preview(user_id):
    """权限预览：user 有效权限全集（经所属 org 继承链聚合，含来源追溯）"""
    try:
        service = _get_org_service()
        return ok(service.get_permission_preview('user', user_id))
    except Exception as e:
        return error_response(str(e), status=500)


@user_bp.route('/<int:user_id>/permission-config', methods=['GET'])
@login_required
@require_permission('user:read')
def get_user_permission_config(user_id):
    """融合权限配置：user 下所有有效权限集合并为「完整的一份」（菜单+矩阵+数据范围）"""
    try:
        service = _get_org_service()
        return ok(service.get_fused_permission_config('user', user_id))
    except Exception as e:
        import traceback
        traceback.print_exc()
        return error_response(str(e), status=500)


@user_bp.route('/<int:user_id>', methods=['PUT'])
@login_required
def update_user(user_id):
    """更新用户"""
    current_user = get_current_user()
    operator_id = current_user.get('user_id')
    
    has_all_permission = is_admin()
    # [Spec 19 M2 FR-004] 委托管理员编辑码：user:update（新格式）或
    # user:manage:group（v1 遗留码，过渡期兼容）
    user_permissions = current_user.get('permissions', []) or []
    has_group_permission = (
        _get_perm_service().has_permission(operator_id, 'user:manage:group')
        or 'user:update' in user_permissions
    )
    
    is_self = operator_id == user_id
    
    if not has_all_permission and not has_group_permission and not is_self:
        return error_response('无权修改', status=403)
    
    if not has_all_permission and not is_self:
        if not _get_org_service().can_manage_user(operator_id, user_id, has_all_permission=False):
            return error_response('无权修改该用户', status=403)

    data = request.get_json(silent=True) or {}

    # [FIX 2026-06-09] status 字段只能通过 state_transition 操作修改, 普通 PUT 拒绝
    # 避免 admin 误用 PUT 接口直接传 status='locked' 旁路 state_transition rule
    # (state_transition rule 里有 from_states 校验 + audit log + 业务校验, 普通 PUT 没有)
    if 'status' in data:
        return error_response(
            '状态变更必须通过 state_transition 操作, 请使用相关按钮',
            error_code='STATUS_CHANGE_VIA_PUT_NOT_ALLOWED',
            status=400,
        )

    update_data = {}
    for field in ['email', 'display_name']:
        if field in data:
            update_data[field] = data[field]

    _set_user_context()
    bo = _get_bo_framework()

    if update_data or ((has_all_permission or has_group_permission) and 'role_ids' in data):
        with bo.transaction():
            if update_data:
                result = bo.update('user', user_id, update_data)

                if not result.success:
                    return error_response(result.message, status=400)

            if (has_all_permission or has_group_permission) and 'role_ids' in data:
                if not has_all_permission:
                    if not _get_org_service().can_manage_user(operator_id, user_id, has_all_permission=False):
                        return error_response('无权修改该用户角色', status=403)
                
                current_roles = {r['id'] for r in _get_perm_service().get_user_permission_sets(user_id)}
                new_roles = set(data['role_ids'])

                added_roles = new_roles - current_roles
                removed_roles = current_roles - new_roles

                for permission_set_id in added_roles:
                    if not _get_data_perm_service().can_assign_role(operator_id, permission_set_id):
                        return error_response('无权分配该角色，可能导致权限提升', status=403)
                    _get_perm_service().assign_permission_set(user_id, permission_set_id)
                    _get_svc_audit_interceptor().log_associate(
                        object_type='user',
                        object_id=user_id,
                        tgt_type='role',
                        tgt_id=permission_set_id,
                        association_name='roles',
                        user_id=str(operator_id) if operator_id else None,
                        user_name=operator_name,
                    )
                for permission_set_id in removed_roles:
                    # [Spec 19 M2 V4] 移除权限集同样受 can_assign_role 约束：
                    # 优先级低于目标权限集的操作者不可移除（防破坏受托配置）
                    if not _get_data_perm_service().can_assign_role(operator_id, permission_set_id):
                        return error_response('无权移除该角色（角色优先级不足）', status=403)
                    _get_perm_service().remove_permission_set(user_id, permission_set_id)
                    _get_svc_audit_interceptor().log_dissociate(
                        object_type='user',
                        object_id=user_id,
                        tgt_type='role',
                        tgt_id=permission_set_id,
                        association_name='roles',
                        user_id=str(operator_id) if operator_id else None,
                        user_name=operator_name,
                    )

    return ok_message('用户更新成功')


@user_bp.route('/<int:user_id>', methods=['DELETE'])
@login_required
def delete_user(user_id):
    """删除用户"""
    if not is_admin():
        return error_response('需要管理员权限', status=403)
    
    _set_user_context()
    bo = _get_bo_framework()
    
    result = bo.delete('user', user_id)
    
    if not result.success:
        if '不存在' in result.message:
            return error_response('用户不存在', status=404)
        return error_response(result.message, status=400)

    return ok_message('用户删除成功')


@user_bp.route('/batch-delete', methods=['POST'])
@login_required
def batch_delete_users():
    """批量删除用户"""
    if not is_admin():
        return error_response('需要管理员权限', status=403)
    
    data = request.get_json(silent=True) or {}
    ids = data.get('ids', [])
    
    if not ids:
        return error_response('请选择要删除的记录', status=400)
    
    _set_user_context()
    bo = _get_bo_framework()
    
    try:
        deleted_count = 0
        errors = []
        
        for user_id in ids:
            result = bo.delete('user', user_id)
            if result.success:
                deleted_count += 1
            else:
                errors.append(f'ID {user_id}: {result.message}')
        
        if deleted_count > 0:
            return jsonify({
                'success': True,
                'data': {'count': deleted_count},
                'message': f'成功删除 {deleted_count} 条记录' + (f'，失败 {len(errors)} 条' if errors else ''),
                'errors': errors if errors else None
            })
        else:
            return jsonify({
                'success': False,
                'message': '删除失败',
                'errors': errors
            }), 400
    except Exception as e:
        logger.error(f'批量删除用户失败: {str(e)}')
        return error_response(str(e), status=500)


@user_bp.route('/<int:user_id>/reset-password', methods=['POST'])
@login_required
def reset_password(user_id):
    """重置密码

    [Spec 19 M2 FR-004] 全局管理员；或受托管理员（user:update /
    user:manage:group / org_member:manage 任一码）对受托组织范围内
    任职的用户（check_user_scope）。
    """
    current = get_current_user()
    user_permissions = current.get('permissions', []) or []
    if not is_admin():
        delegate_codes = {'user:update', 'user:manage:group', 'org_member:manage'}
        if not (delegate_codes & set(user_permissions)):
            return error_response('需要管理员权限', status=403)
        from meta.services.org_admin_scope_service import OrgAdminScopeService
        from meta.core.bo_framework import bo_framework as _bof
        scope_svc = OrgAdminScopeService(_bof._data_source)
        ok, reason = scope_svc.check_user_scope(current.get('user_id'), user_id, 'reset_password')
        if not ok:
            from meta.core.permission_audit import log_permission_decision
            log_permission_decision(
                user_id=current.get('user_id'),
                target_type='user', target_id=user_id, action='reset_password',
                decision='deny', reason=reason,
                interceptor='user_api.reset_password',
            )
            return error_response(f'用户 #{user_id} 不在受托范围内（{reason}）', status=403)

    data = request.get_json(silent=True) or {}
    new_password = data.get('new_password', '')

    if not new_password or len(new_password) < 6:
        return error_response('新密码长度不能少于6位', status=400)

    sql, params = _tenant_scoped_user_sql(
        'users', "SELECT username FROM users WHERE id = ?", [user_id]
    )
    cursor = _data_source.execute(sql, params)
    row = cursor.fetchone()
    if not row:
        return error_response('用户不存在', status=404)

    password_hash = _hash_password_pbdkdf2(new_password)

    _set_user_context()
    with _data_source.transaction():
        sql, params = _tenant_scoped_user_sql(
            'users',
            "UPDATE users SET password_hash = ?, must_change_password = 1 WHERE id = ?",
            [password_hash, user_id]
        )
        _data_source.execute(sql, params)

    current_user = get_current_user()
    operator_name = current_user.get('display_name', current_user.get('username', 'unknown'))
    operator_id = current_user.get('user_id')

    ip_addr = request.headers.get('X-Forwarded-For', request.remote_addr)
    if ',' in ip_addr:
        ip_addr = ip_addr.split(',')[0].strip()

    # [FR-004] 审计写入统一走 AuditService.log
    try:
        from meta.core.datasource import resolve_audit_data_source
        from meta.services.audit_service import AuditService
        AuditService(resolve_audit_data_source(_data_source)).log(
            object_type='user',
            object_id=user_id,
            action='UPDATE',
            old_data={'password_hash': '***'},
            new_data={'password_hash': f'reset by {operator_name}'},
            user_id=operator_id,
            user_name=operator_name,
            ip_address=ip_addr,
        )
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(f"[Audit] user reset password audit failed: {e}")

    return ok_message('密码重置成功，用户下次登录需修改密码')


@user_bp.route('/batch-data-permissions', methods=['POST'])
@login_required
def batch_add_user_data_permissions():
    """批量添加用户数据权限"""
    if not is_admin():
        return error_response('需要管理员权限', status=403)

    try:
        data = request.get_json()
        user_ids = data.get('user_ids', [])
        resource_type = data.get('resource_type')
        resource_id = data.get('resource_id')
        permission_level = data.get('permission_level', 'read')
        inherit_to_children = data.get('inherit_to_children', True)

        if not user_ids or not resource_type or not resource_id:
            return error_response('user_ids, resource_type, resource_id are required', status=400)

        result = _get_data_perm_service().add_batch_user_data_permissions(
            user_ids, resource_type, resource_id, permission_level, inherit_to_children
        )

        return ok(result)
    except Exception as e:
        return error_response(str(e), status=500)


@user_bp.route('/self', methods=['GET'])
@login_required
def get_current_user_detail():
    """获取当前用户详情"""
    user_id = g.current_user['user_id']
    
    _set_user_context()
    bo = _get_bo_framework()
    
    result = bo.read('user', user_id)
    
    if not result.success:
        return error_response('User not found', status=404)

    user = result.data
    user['roles'] = _get_perm_service().get_user_permission_sets(user_id)
    user['permissions'] = _get_perm_service().get_user_permissions(user_id)

    return ok(user)


@user_bp.route('/self', methods=['PUT'])
@login_required
def update_user_self():
    """更新当前用户个人信息及偏好设置（备用路由）"""
    current = get_current_user()
    user_id = current.get('user_id')
    data = request.get_json(silent=True) or {}

    profile_fields = ['display_name', 'email']
    preference_fields = ['locale', 'timezone', 'date_style', 'time_style', 'hour_cycle']
    allowed_fields = profile_fields + preference_fields
    
    update_data = {k: v for k, v in data.items() if k in allowed_fields}

    if not update_data:
        return error_response('没有可更新的字段', status=400)

    _set_user_context()
    bo = _get_bo_framework()

    result = bo.update('user', user_id, update_data)

    if not result.success:
        return error_response(result.message, status=400)

    return ok_message('个人信息更新成功')


@user_bp.route('/<int:user_id>/menus', methods=['GET'])
@login_required
def get_user_menus(user_id):
    """获取指定用户的菜单权限"""
    try:
        ds = _data_source
        
        sql, params = _tenant_scoped_user_sql('users', "SELECT id, username FROM users WHERE id = ?", [user_id])
        cursor = ds.execute(sql, params)
        user = cursor.fetchone()
        if not user:
            return error_response('用户不存在', status=404)

        ugm_clause, ugm_params = tenant_condition('org_members', ds, column_prefix='ugm.')
        tenant_suffix = f" AND {ugm_clause}" if ugm_clause else ''
        cursor = ds.execute(f"""
            SELECT DISTINCT mp.menu_code, mp.menu_name, mp.menu_path, mp.icon, mp.sort_order
            FROM menu_permissions mp
            JOIN permission_set_menu_permissions rmp ON mp.menu_code = rmp.menu_code
            JOIN org_permission_sets gr ON rmp.permission_set_id = gr.permission_set_id
            JOIN org_members ugm ON gr.org_id = ugm.org_id
            WHERE ugm.user_id = ?{tenant_suffix}
            AND mp.is_active = 1
            ORDER BY mp.sort_order
        """, [user_id] + ugm_params)
        
        columns = [desc[0] for desc in cursor.description]
        menus = []
        for row in cursor.fetchall():
            menu = dict(zip(columns, row))
            menu['assigned'] = True
            menus.append(menu)
        
        return ok(menus)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return error_response(str(e), status=500)


@user_bp.route('/<int:user_id>/logs', methods=['GET'])
@login_required
def get_user_logs(user_id):
    """获取指定用户的操作日志"""
    try:
        ds = _data_source
        
        sql, params = _tenant_scoped_user_sql('users', "SELECT id, username FROM users WHERE id = ?", [user_id])
        cursor = ds.execute(sql, params)
        user = cursor.fetchone()
        if not user:
            return error_response('用户不存在', status=404)
        
        spec = parse_query_spec(request.args)
        page, page_size, offset = spec.page, spec.page_size, spec.offset
        
        cursor = ds.execute("""
            SELECT * FROM v_audit_all
            WHERE object_type = 'user' AND object_id = ?
            ORDER BY created_at DESC
            LIMIT ? OFFSET ?
        """, [user_id, page_size, offset])
        
        columns = [desc[0] for desc in cursor.description]
        logs = []
        for row in cursor.fetchall():
            logs.append(dict(zip(columns, row)))
        
        cursor = ds.execute(
            "SELECT COUNT(*) as total FROM v_audit_all WHERE object_type = 'user' AND object_id = ?",
            [user_id]
        )
        total = cursor.fetchone()[0]
        
        return jsonify({
            'success': True,
            'data': logs,
            'total': total,
            'page': page,
            'page_size': page_size
        })
    except Exception as e:
        import traceback
        traceback.print_exc()
        return error_response(str(e), status=500)
