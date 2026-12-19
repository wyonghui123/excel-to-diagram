# -*- coding: utf-8 -*-
"""
组织 API - 基于BOFramework重构版本

使用元数据驱动的BOFramework实现统一的CRUD操作和审计日志。
"""

from flask import Blueprint, request, jsonify, g
from meta.api._response_contract import ok, error_response
from meta.core.query_spec import parse_query_spec
from meta.api._deprecation import v1_deprecated
from meta.services.auth_middleware import login_required, require_permission, require_permission_any, is_admin, get_current_user
from meta.services.org_service import OrgService
from meta.services.data_permission_service import DataPermissionService
from meta.core.bo_framework import BOFramework
from meta.core.interceptors.persistence_interceptor import PersistenceInterceptor
from meta.core.interceptors.audit_interceptor import AuditInterceptor
from meta.core.interceptors.context_interceptor import ContextInterceptor
from meta.core.datasource import get_data_source
from meta.core.yaml_loader import register_from_directory, get_yaml_schema_dir, registry
import os
from meta.core.db_path import get_meta_db_path

def admin_required(f):
    from functools import wraps
    @wraps(f)
    def decorated(*args, **kwargs):
        user = get_current_user()
        if not user or not is_admin(user):
            return error_response('您没有执行此操作的权限，需要管理员权限', status=403)
        return f(*args, **kwargs)
    return decorated

org_bp = Blueprint('org', __name__, url_prefix='/api/v1')

_data_source = None
_bo_framework = None
_group_service = None
_perm_service = None


def init_org_services(data_source=None):
    """初始化组织服务"""
    global _data_source, _group_service, _perm_service
    
    if data_source:
        _data_source = data_source
    elif _data_source is None:
        db_path = get_meta_db_path()
        _data_source = get_data_source("sqlite", database=db_path)
    
    schema_dir = get_yaml_schema_dir()
    register_from_directory(schema_dir)
    
    _group_service = OrgService(_data_source)
    _perm_service = DataPermissionService(_data_source)


def _get_bo_framework():
    """获取全局 BOFramework 实例（在server.py中初始化）"""
    from meta.core.bo_framework import bo_framework
    return bo_framework


def _get_group_service():
    """获取组织服务实例"""
    if _group_service is None:
        init_org_services()
    return _group_service


def _get_perm_service():
    """获取数据权限服务实例"""
    if _perm_service is None:
        init_org_services()
    return _perm_service


def _set_user_context():
    """设置用户上下文"""
    current_user = get_current_user()
    bo = _get_bo_framework()
    bo.set_user_context(
        user_id=current_user.get('user_id') if current_user else None,
        user_name=current_user.get('display_name', current_user.get('username', 'unknown')) if current_user else 'unknown',
    )


def _bump_org_subtree_users(org_id: int) -> None:
    """组织（含子孙）全部成员权限变更后失效令牌，强制重新鉴权拉取最新权限

    [最小范围] 组织挂/摘权限集会影响该组织自身 + 全部子孙组织的成员，
    必须对所有受影响用户 token bump，否则已登录用户要等 token 过期才生效。
    """
    try:
        _get_group_service()  # 确保 _data_source 已初始化
        from meta.services.token_version_service import token_version_service
        user_ids = OrgService(_data_source).get_org_subtree_user_ids(org_id)
        if user_ids:
            token_version_service.bump(user_ids)
    except Exception:
        pass


# v1.4 P8 Sunset (2026-06-05): 已移除 4 个主表 CRUD 端点
#   - GET /orgs: 改用 v2/bo/org 端点
#   - POST /orgs: 改用 v2/bo/org 端点
#   - GET /orgs/<id>: 改用 v2/bo/org/<id> 端点
#   - PUT /orgs/<id>: 改用 v2/bo/org/<id> 端点
#   - DELETE /orgs/<id>: 改用 v2/bo/org/<id> DELETE 端点
#
# 保留的 v1 业务关系端点（业务路径）：
#   - /orgs/<id>/members
#   - /orgs/<id>/data-permissions
#   - /orgs/<id>/roles
#   - /orgs/<id>/logs
#   - /system/migrate-group-permissions-to-roles

# 保留 v1/orgs/<id> 业务关系端点
# （移到下面以维持模块化结构）


@org_bp.route('/orgs/<int:org_id>/members', methods=['GET'])
@login_required
@require_permission('user:read')
@v1_deprecated(migrated_to='/api/v2/bo/org/<org_id>/associations/members')
def get_group_members(org_id):
    """
    [已废弃] 获取组织成员
    请使用 v2 API: GET /api/v2/bo/org/{org_id}/associations/members
    """
    try:
        service = _get_group_service()
        members = service.get_org_members(org_id)
        return ok(members)
    except Exception as e:
        return error_response(str(e), status=500)


@org_bp.route('/orgs/<int:org_id>/members', methods=['POST'])
@login_required
@require_permission_any('user:update', 'org_member:manage')  # [Spec 19 M1 TR-002] 过渡期双码并存
@v1_deprecated(migrated_to='/api/v2/bo/org/<org_id>/associations/members')
def add_group_member(org_id):
    """
    [已废弃] 添加成员到组织
    请使用 v2 API: POST /api/v2/bo/org/{org_id}/associations/members
    """
    try:
        import logging
        logger = logging.getLogger(__name__)
        
        data = request.get_json()
        user_ids = data.get('user_ids', [])
        user_id = data.get('user_id')
        is_manager = data.get('is_manager', False)

        # [v088 2026-09-15 soft-delete Spec 19 M4] is_manager 入参已废弃 (FR-011 过渡完成).
        #   受托管理员授权应改用资源矩阵 org 行级规则 (OrgAdminScopeService).
        if is_manager:
            import logging
            logging.getLogger(__name__).warning(
                '[v088 deprecated] add_group_member(is_manager=True) 拒绝; '
                '请改用资源矩阵 org 行级规则配置委托'
            )
            return error_response(
                (
                    'is_manager 入参已废弃 (Spec 19 M4 软删 v088). '
                    '受托管理员授权应改用资源矩阵 org 行级规则配置委托. '
                    '详细见 docs/spec_权限体系升级/19_org_admin_delegation.md §8 M4.'
                ),
                error_code='DEPRECATED_IS_MANAGER',
                status=400
            )

        if user_id:
            user_ids = [user_id]

        if not user_ids:
            return error_response('user_id is required', status=400)

        current_user = get_current_user()
        _set_user_context()
        bo = _get_bo_framework()
        
        logger.info(f"[add_group_member] BOFramework instance: {bo}")
        logger.info(f"[add_group_member] Interceptors: {bo._interceptors}")
        
        added_count = 0
        for uid in user_ids:
            logger.info(f"[add_group_member] Calling bo.associate for user {uid}")
            result = bo.associate(
                src_type='org',
                src_id=org_id,
                tgt_type='user',
                tgt_id=uid,
                association_name='members'
            )
            
            logger.info(f"[add_group_member] Result: success={result.success}, message={result.message}")
            
            if result.success:
                added_count += 1

        return ok({'added_count': added_count})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return error_response(str(e), status=500)


@org_bp.route('/orgs/<int:org_id>/members', methods=['PUT'])
@login_required
@require_permission_any('user:update', 'org_member:manage')  # [Spec 19 M1 TR-002] 过渡期双码并存
def set_group_members(org_id):
    """增量更新组织成员（只记录新增的成员）"""
    try:
        data = request.get_json()
        new_user_ids = set(data.get('user_ids', []))
        
        current_user = get_current_user()
        _set_user_context()
        bo = _get_bo_framework()

        with _data_source.transaction():
            cursor = _data_source.execute(
                "SELECT user_id FROM org_members WHERE org_id = ?",
                [org_id]
            )
            rows = cursor.fetchall()
            existing_user_ids = set(row[0] for row in rows)

            users_to_add = new_user_ids - existing_user_ids
            users_to_remove = existing_user_ids - new_user_ids

            removed_count = 0
            for uid in users_to_remove:
                result = bo.dissociate(
                    src_type='org',
                    src_id=org_id,
                    tgt_type='user',
                    tgt_id=uid,
                    association_name='members'
                )
                if result.success:
                    removed_count += 1

            added_count = 0
            for uid in users_to_add:
                result = bo.associate(
                    src_type='org',
                    src_id=org_id,
                    tgt_type='user',
                    tgt_id=uid,
                    association_name='members'
                )
                if result.success:
                    added_count += 1

        return ok({
            'added_count': added_count,
            'removed_count': removed_count
        })
    except Exception as e:
        import traceback
        traceback.print_exc()
        return error_response(str(e), status=500)


@org_bp.route('/orgs/<int:org_id>/members/<int:user_id>', methods=['DELETE'])
@login_required
@require_permission_any('user:update', 'org_member:manage')  # [Spec 19 M1 TR-002] 过渡期双码并存
def remove_group_member(org_id, user_id):
    """从组织移除成员"""
    try:
        current_user = get_current_user()
        _set_user_context()
        bo = _get_bo_framework()
        
        result = bo.dissociate(
            src_type='org',
            src_id=org_id,
            tgt_type='user',
            tgt_id=user_id,
            association_name='members'
        )
        
        if result.success:
            return jsonify({'success': True})
        return error_response(result.message, status=500)
    except Exception as e:
        return error_response(str(e), status=500)


@org_bp.route('/orgs/<int:org_id>/data-permissions', methods=['GET'])
@login_required
@require_permission('user:read')
@v1_deprecated(migrated_to='/api/v2/bo/org/<org_id>/associations/roles')
def get_org_data_permissions(org_id):
    """[已废弃] 获取组织数据权限 - 建议通过角色关联获取权限"""
    try:
        service = _get_perm_service()
        perms = service.get_org_data_permissions(org_id)
        return jsonify({'success': True, 'data': perms,
                        '_hint': '建议使用 /orgs/{id}/roles 接口通过角色间接分配数据权限'})
    except Exception as e:
        return error_response(str(e), status=500)


@org_bp.route('/orgs/<int:org_id>/data-permissions', methods=['POST'])
@login_required
@admin_required  # [Spec 19 M1 FR-005] 权限配置属敏感动作，仅限全局管理员（原 user:update 全局码可横向越权）
@v1_deprecated(migrated_to='/api/v2/bo/org/<org_id>/associations/permission_sets')
def add_group_data_permission(org_id):
    """[已废弃] 为组织添加数据权限 - 建议创建角色并关联到组织"""
    try:
        service = _get_perm_service()
        data = request.get_json()
        resource_type = data.get('resource_type')
        resource_id = data.get('resource_id')
        permission_level = data.get('permission_level', 'read')
        inherit_to_children = data.get('inherit_to_children', True)

        if not resource_type or not resource_id:
            return error_response('资源类型和资源 ID 不能为空', status=400)

        perm_id = service.add_group_data_permission(org_id, resource_type, resource_id, permission_level, inherit_to_children)
        if perm_id:
            return ok({'id': perm_id})
        return error_response('Failed to add permission', status=500)
    except Exception as e:
        return error_response(str(e), status=500)


@org_bp.route('/orgs/<int:org_id>/data-permissions/<int:perm_id>', methods=['DELETE'])
@login_required
@admin_required  # [Spec 19 M1 FR-005] 同上：敏感动作仅限全局管理员
@v1_deprecated(migrated_to='/api/v2/bo/org/<org_id>/associations/permission_sets')
def remove_group_data_permission(org_id, perm_id):
    """[已废弃] 删除组织数据权限"""
    try:
        service = _get_perm_service()
        success = service.remove_group_data_permission(perm_id)
        if success:
            return jsonify({'success': True})
        return error_response('Failed to delete permission', status=500)
    except Exception as e:
        return error_response(str(e), status=500)


@org_bp.route('/orgs/<int:org_id>/permission-preview', methods=['GET'])
@login_required
@require_permission('org:read')
def get_org_permission_preview(org_id):
    """权限预览：org 有效权限全集（含父级继承与来源追溯）"""
    try:
        service = _get_group_service()
        return ok(service.get_permission_preview('org', org_id))
    except Exception as e:
        return error_response(str(e), status=500)


@org_bp.route('/orgs/<int:org_id>/permission-config', methods=['GET'])
@login_required
@require_permission('org:read')
def get_org_permission_config(org_id):
    """融合权限配置：org 下所有有效权限集合并为「完整的一份」（菜单+矩阵+数据范围）

    [OM-UI-P0 2026-12-19] 只读扩展：as_of 透传（仅用于 security 层级来源追溯与角色分派求值，
      权限事实来源仍唯一为现有 fused 配置）；返回 security_path/source_trace 不改变旧字段。
    """
    try:
        from meta.core import org_adjustment_scope, org_hierarchy_scope
        from meta.services.org_hierarchy_service import OrgHierarchyService
        from meta.services.org_role_service import OrgRoleService

        as_of_raw = request.args.get('as_of')
        point = (org_adjustment_scope.iso_date(as_of_raw, 'as_of')
                 if as_of_raw else org_adjustment_scope.today().isoformat())
        service = _get_group_service()
        data = service.get_fused_permission_config('org', org_id)
        payload = dict(data) if isinstance(data, dict) else {'config': data}

        mode = org_hierarchy_scope.source_mode('security')
        security_path = []
        version_id = None
        trace_mode = mode
        if mode == 'new':
            try:
                ds = _data_source
                h_service = OrgHierarchyService(ds)
                definition = h_service.get_default_hierarchy('security')
                version = org_hierarchy_scope.find_published_version(
                    ds, definition['id'], point)
                version_id = version.get('id')
                ancestor_ids = h_service.ancestors(definition, org_id, as_of=point,
                                                   include_self=True)
                org_rows = {}
                if ancestor_ids:
                    from meta.core.tenant_sql_guard import apply_tenant_scope
                    placeholders = ','.join('?' * len(ancestor_ids))
                    org_sql, org_params = apply_tenant_scope(
                        'SELECT id, code, name FROM orgs WHERE id IN (%s)' % placeholders,
                        list(ancestor_ids), 'orgs', data_source=ds)
                    cursor = ds.execute(org_sql, org_params)
                    org_rows = {int(row[0]): {'code': row[1], 'name': row[2]}
                                for row in cursor.fetchall()}
                for ancestor_id in ancestor_ids:
                    info = org_rows.get(int(ancestor_id), {})
                    security_path.append({
                        'org_entity': 'org',
                        'org_id': int(ancestor_id),
                        'code': info.get('code'),
                        'name': info.get('name'),
                        'relation': 'self' if int(ancestor_id) == int(org_id) else 'ancestor',
                    })
            except Exception:  # noqa: BLE001 - 无发布版本时保持空 path，不伪造
                security_path = []
        else:
            trace_mode = 'legacy'

        role_assignments = []
        try:
            role_service = OrgRoleService(_data_source)
            rows = role_service.list_assignments('org', org_id, as_of=point) \
                if hasattr(role_service, 'list_assignments') else []
            for row in rows:
                role_assignments.append({
                    'id': row.get('id'),
                    'role_code': row.get('role_code'),
                    'assignee_type': row.get('assignee_type'),
                    'assignee_id': row.get('assignee_id'),
                    'is_primary': bool(row.get('is_primary')),
                    'effective_from': row.get('effective_from'),
                    'effective_to': row.get('effective_to'),
                    'status': row.get('status'),
                })
        except Exception:  # noqa: BLE001
            role_assignments = []

        payload.update({
            'as_of': point,
            'source_mode': trace_mode,
            'security_org_id': org_id,
            'security_path': security_path,
            'source_trace': {
                'mode': trace_mode,
                'as_of': point,
                'version_id': version_id,
                'note': ('当前为兼容投影来源，历史时点权限来源追溯不可用'
                         if trace_mode == 'legacy' else ''),
            },
            'role_assignments': role_assignments,
            'non_permission_notes': [
                '角色分派（org_role_assignment）与岗位不直接授予权限，仅 security 层级参与权限继承'
            ],
        })
        return ok(payload)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return error_response(str(e), status=500)


@org_bp.route('/orgs/<int:org_id>/roles', methods=['GET'])
@login_required
@require_permission('user:read')
@v1_deprecated(migrated_to='/api/v2/bo/org/<org_id>/associations/permission_sets')
def get_org_permission_sets(org_id):
    """
    [已废弃] 获取组织关联的权限集列表
    请使用 v2 API: GET /api/v2/bo/org/{org_id}/associations/permission_sets
    """
    try:
        service = _get_group_service()
        roles = service.get_org_permission_sets(org_id)
        return ok(roles)
    except Exception as e:
        return error_response(str(e), status=500)


@org_bp.route('/orgs/<int:org_id>/roles', methods=['POST'])
@login_required
@admin_required  # [Spec 19 M1 FR-005] 权限集绑定 = 委托配置本身，仅限全局管理员（原 user:update 全局码可横向越权）
def set_org_permission_sets(org_id):
    """批量设置组织角色（增量更新）"""
    try:
        data = request.get_json()
        new_permission_set_ids = set(data.get('permission_set_ids', []))

        current_user = get_current_user()
        _set_user_context()
        bo = _get_bo_framework()

        with _data_source.transaction():
            cursor = _data_source.execute(
                "SELECT permission_set_id FROM org_permission_sets WHERE org_id = ?",
                [org_id]
            )
            rows = cursor.fetchall()
            existing_permission_set_ids = set(row[0] for row in rows)

            permission_sets_to_add = new_permission_set_ids - existing_permission_set_ids
            permission_sets_to_remove = existing_permission_set_ids - new_permission_set_ids

            removed_count = 0
            for pid in permission_sets_to_remove:
                result = bo.dissociate(
                    src_type='org',
                    src_id=org_id,
                    tgt_type='permission_set',
                    tgt_id=pid,
                    association_name='permission_sets'
                )
                if result.success:
                    removed_count += 1

            added_count = 0
            for pid in permission_sets_to_add:
                result = bo.associate(
                    src_type='org',
                    src_id=org_id,
                    tgt_type='permission_set',
                    tgt_id=pid,
                    association_name='permission_sets'
                )
                if result.success:
                    added_count += 1

        # [最小范围] 挂/摘权限集影响 org 子树全部成员，失效令牌强制刷新
        _bump_org_subtree_users(org_id)

        return ok({
            'added_count': added_count,
            'removed_count': removed_count
        })
    except Exception as e:
        import traceback
        traceback.print_exc()
        return error_response(str(e), status=500)


@org_bp.route('/orgs/<int:org_id>/roles/<int:permission_set_id>', methods=['POST'])
@login_required
@admin_required  # [Spec 19 M1 FR-005] 同上：敏感动作仅限全局管理员
def add_group_role(org_id, permission_set_id):
    """为组织添加单个权限集"""
    try:
        current_user = get_current_user()
        _set_user_context()
        bo = _get_bo_framework()

        result = bo.associate(
            src_type='org',
            src_id=org_id,
            tgt_type='permission_set',
            tgt_id=permission_set_id,
            association_name='permission_sets'
        )

        if result.success:
            _bump_org_subtree_users(org_id)
            return jsonify({'success': True})
        return error_response(result.message, status=400)
    except Exception as e:
        return error_response(str(e), status=500)


@org_bp.route('/orgs/<int:org_id>/roles/<int:permission_set_id>', methods=['DELETE'])
@login_required
@admin_required  # [Spec 19 M1 FR-005] 同上：敏感动作仅限全局管理员
def remove_group_role(org_id, permission_set_id):
    """从组织移除权限集"""
    try:
        current_user = get_current_user()
        _set_user_context()
        bo = _get_bo_framework()

        result = bo.dissociate(
            src_type='org',
            src_id=org_id,
            tgt_type='permission_set',
            tgt_id=permission_set_id,
            association_name='permission_sets'
        )

        if result.success:
            _bump_org_subtree_users(org_id)
            return jsonify({'success': True})
        return error_response(result.message, status=500)
    except Exception as e:
        return error_response(str(e), status=500)


@org_bp.route('/orgs/<int:org_id>/roles/available', methods=['GET'])
@login_required
@require_permission('user:read')
def get_available_roles_for_group(org_id):
    """获取可分配给该组织的角色列表（未关联的）"""
    try:
        service = _get_group_service()
        roles = service.get_permission_sets_not_in_org(org_id)
        return ok(roles)
    except Exception as e:
        return error_response(str(e), status=500)


@org_bp.route('/system/migrate-group-permissions-to-roles', methods=['POST'])
@login_required
@admin_required
def migrate_group_permissions():
    """将旧的组织直接数据权限迁移到基于角色的模型 [仅管理员]"""
    try:
        service = _get_group_service()
        migrated_count = service.migrate_org_data_permissions_to_roles()
        return ok(
            {'migrated_group_count': migrated_count},
            message=f'成功迁移 {migrated_count} 个组织的直接数据权限到对应角色'
        )
    except Exception as e:
        return error_response(str(e), status=500)


@org_bp.route('/orgs/<int:org_id>/logs', methods=['GET'])
@login_required
def get_user_group_logs(org_id):
    """获取指定组织的操作日志"""
    try:
        cursor = _data_source.execute("SELECT id, name FROM orgs WHERE id = ?", [org_id])
        group = cursor.fetchone()
        if not group:
            return error_response('组织不存在', status=404)

        spec = parse_query_spec(request.args)
        page, page_size, offset = spec.page, spec.page_size, spec.offset

        # [租户模型 P2] 审计日志按当前租户过滤（旧库无列时跳过）
        from meta.core.tenant_context import current_tenant_id
        from meta.core.tenant_sql_guard import has_tenant_column

        _t, _tp = '', []
        if has_tenant_column(_data_source, 'audit_logs'):
            _t, _tp = ' AND tenant_id = ?', [current_tenant_id()]

        cursor = _data_source.execute(f"""
            SELECT * FROM audit_logs
            WHERE object_type IN ('org','user_group') AND object_id = ?{_t}
            ORDER BY created_at DESC
            LIMIT ? OFFSET ?
        """, [org_id, *_tp, page_size, offset])

        columns = [desc[0] for desc in cursor.description]
        logs = []
        for row in cursor.fetchall():
            logs.append(dict(zip(columns, row)))

        cursor = _data_source.execute(
            f"SELECT COUNT(*) as total FROM audit_logs "
            f"WHERE object_type IN ('org','user_group') AND object_id = ?{_t}",
            [org_id, *_tp]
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
