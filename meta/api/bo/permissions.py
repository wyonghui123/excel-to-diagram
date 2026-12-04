# -*- coding: utf-8 -*-
"""角色统一权限 / 权限集 / 权限规则路由（T13 拆分）。"""

from meta.api.bo.blueprints import (
    role_v2_bp, permission_rule_v2_bp, permission_set_v2_bp,
)
from meta.api.bo.common import *  # noqa: F401,F403
from meta.api.bo.helpers import *  # noqa: F401,F403

@role_v2_bp.route('/<int:permission_set_id>/unified-permissions', methods=['GET'])
@login_required
def get_role_unified_permissions(permission_set_id):
    """获取角色的统一权限（菜单权限矩阵）

    权限计算公式: effective = (auto_menu ∪ manual_include) - manual_exclude
    - auto_menu: 已分配菜单的 required_permissions 自动派生
    - manual_include: permission_set_permissions 中 granted=1 的记录
    - manual_exclude: permission_set_permissions 中 granted=0 的记录
    """
    try:
        from meta.services.menu_permission_service import MenuPermissionService

        ds = _get_data_source()
        menu_service = MenuPermissionService(ds)

        # 获取角色已分配的菜单
        cursor = ds.execute("""
            SELECT rmp.menu_code, m.menu_name, m.menu_path, m.icon, m.sort_order
            FROM permission_set_menu_permissions rmp
            JOIN menus m ON rmp.menu_code = m.menu_code
            WHERE rmp.permission_set_id = ?
            ORDER BY m.sort_order, m.menu_name
        """, [permission_set_id])

        assigned_menus = {}
        for row in cursor.fetchall():
            menu_code = row[0]
            assigned_menus[menu_code] = {
                'menu_code': menu_code,
                'display_name': row[1],
                'menu_path': row[2],
                'icon': row[3],
                'assigned': True,
                'required_permissions': []
            }

        # 查询角色的手动权限覆盖（include/exclude）
        cursor = ds.execute("""
            SELECT rp.permission_id, rp.granted, p.code
            FROM permission_set_permissions rp
            JOIN permissions p ON rp.permission_id = p.id
            WHERE rp.permission_set_id = ?
        """, [permission_set_id])
        manual_overrides = {}  # {perm_code: {'granted': bool, 'source': str}}
        for row in cursor.fetchall():
            manual_overrides[row[2]] = {
                'granted': bool(row[1]),
                'source': 'include' if bool(row[1]) else 'exclude'
            }

        # 获取所有菜单（[单一事实源] 与 LandingPage 末端节点一致）
        cursor = ds.execute("""
            SELECT menu_code, menu_name, menu_path, icon, sort_order,
                   required_permissions, required_any_permission, data_permission_hint
            FROM menus
            WHERE is_active = 1 AND show_in_sidebar = 1
              AND menu_code != 'dashboard'
              AND menu_code NOT IN (
                SELECT DISTINCT parent_menu FROM menus
                WHERE parent_menu IS NOT NULL AND parent_menu != ''
                  AND is_active = 1 AND show_in_sidebar = 1
              )
              AND menu_path IS NOT NULL AND menu_path != ''
              AND (parent_menu IS NULL OR parent_menu = ''
                   OR parent_menu NOT IN (
                     SELECT menu_code FROM menus
                     WHERE page_type = 'multi_object_hub' AND is_active = 1
                   ))
            ORDER BY sort_order, menu_name
        """)

        # 动作分组配置
        ACTION_GROUPS = {
            'view':   {'label': '查看', 'actions': ['read', 'list']},
            'edit':   {'label': '编辑', 'actions': ['read', 'list', 'create', 'update']},
            'manage': {'label': '管理', 'actions': ['read', 'list', 'create', 'update', 'delete']},
        }
        # 独立动作列表
        STANDALONE_ACTIONS = ['export', 'import', 'assign', 'unassign',
                              'associate', 'dissociate', 'grant', 'revoke']

        # 动作标签映射
        action_labels = {
            'read': '查看', 'create': '创建', 'update': '编辑',
            'delete': '删除', 'list': '列表', 'manage': '管理',
            'export': '导出', 'import': '导入', 'assign': '分配',
            'unassign': '取消分配', 'associate': '关联', 'dissociate': '取消关联',
            'grant': '授权', 'revoke': '撤销',
        }

        menus = []
        for row in cursor.fetchall():
            menu_code = row[0]
            required_perm_codes = []
            if row[5]:  # required_permissions
                try:
                    import json
                    required_perm_codes = json.loads(row[5]) if isinstance(row[5], str) else row[5]
                except:
                    pass

            # 转换为前端期望的格式: [{code, label, granted, source}]
            is_assigned = menu_code in assigned_menus
            required_perms = []
            for perm_code in required_perm_codes:
                # 解析权限代码: "domain:read" -> domain, read
                parts = perm_code.split(':')
                resource = parts[0] if len(parts) > 0 else perm_code
                action = parts[1] if len(parts) > 1 else 'read'

                # 计算权限状态
                if perm_code in manual_overrides:
                    override = manual_overrides[perm_code]
                    granted = override['granted']
                    source = override['source']
                elif is_assigned:
                    granted = True
                    source = 'auto'
                else:
                    granted = False
                    source = ''

                # 生成友好的标签
                label = f'{resource.title()} - {action_labels.get(action, action)}'

                required_perms.append({
                    'code': perm_code,
                    'label': label,
                    'granted': granted,
                    'source': source
                })



# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

            # 按 BO 分组推导动作分组状态
            # 收集每个 resource 的权限状态
            resource_perms = {}  # {resource: {action: {granted, source}}}
            for perm_code in required_perm_codes:
                parts = perm_code.split(':')
                resource = parts[0] if len(parts) > 0 else perm_code
                action = parts[1] if len(parts) > 1 else 'read'
                if resource not in resource_perms:
                    resource_perms[resource] = {}
                # 获取该权限的计算结果
                for p in required_perms:
                    if p['code'] == perm_code:
                        resource_perms[resource][action] = {
                            'granted': p['granted'],
                            'source': p['source']
                        }
                        break

            # 推导动作分组状态
            bo_permission_groups = []
            for resource, actions_map in resource_perms.items():
                groups = {}
                for group_key, group_def in ACTION_GROUPS.items():
                    group_actions = group_def['actions']
                    # 检查该 BO 是否有这些动作的权限
                    available_actions = [a for a in group_actions if a in actions_map]
                    if not available_actions:
                        continue  # 该 BO 没有此分组的动作

                    # 分组 granted = 所有可用动作都 granted
                    group_granted = all(
                        actions_map[a]['granted'] for a in available_actions
                    )

                    # 分组 source 推导
                    sources = set(
                        actions_map[a]['source'] for a in available_actions
                    )
                    if 'exclude' in sources:
                        group_source = 'exclude'
                    elif 'include' in sources:
                        group_source = 'include'
                    elif 'auto' in sources:
                        group_source = 'auto'
                    else:
                        group_source = ''

                    groups[group_key] = {
                        'granted': group_granted,
                        'source': group_source
                    }

                # 独立动作
                standalone_perms = []
                for action_key in STANDALONE_ACTIONS:
                    if action_key in actions_map:
                        standalone_perms.append({
                            'action': action_key,
                            'label': action_labels.get(action_key, action_key),
                            'granted': actions_map[action_key]['granted'],
                            'source': actions_map[action_key]['source']
                        })

                bo_permission_groups.append({
                    'bo_id': resource,
                    'bo_name': resource.title(),
                    'groups': groups,
                    'standalone': standalone_perms
                })

            data_hint = None
            if row[7]:  # data_permission_hint
                try:
                    import json
                    data_hint = json.loads(row[7]) if isinstance(row[7], str) else row[7]
                except:
                    pass

            menus.append({
                'menu_code': menu_code,
                'display_name': row[1],
                'menu_path': row[2],
                'icon': row[3],
                'assigned': is_assigned,
                'required_permissions': required_perms,
                'bo_permission_groups': bo_permission_groups,
                'has_data_scope': bool(row[6]),
                'data_permission_hint': data_hint
            })

        # 获取角色信息
        cursor = ds.execute("SELECT id, code, name FROM permission_sets WHERE id = ?", [permission_set_id])
        role_row = cursor.fetchone()
        role_info = None
        if role_row:
            role_info = {'id': role_row[0], 'code': role_row[1], 'name': role_row[2]}

        return ok({
            'role': role_info,
            'menus': menus,
            'total_count': len(menus),
            'assigned_count': len(assigned_menus)
        })
    except Exception as e:
        import traceback
        logger.error(f"[bo_api] unified-permissions error: {e}\n{traceback.format_exc()}")
        return error_response(str(e), status=500)


@role_v2_bp.route('/<int:permission_set_id>/menu-permissions', methods=['PUT'])
@login_required
@require_permission('user:update')
def update_permission_set_menu_permissions(permission_set_id):
    """更新角色的菜单权限和功能权限

    请求体:
    {
        "menu_codes": ["architecture_data", "system_management"],
        "permissions": [
            {"code": "domain:update", "granted": false},   // exclude
            {"code": "product:create", "granted": true}     // include
        ]
    }

    采用全量替换策略：DELETE 该角色所有 permission_set_permissions 记录，再 INSERT 请求中的手动权限。
    """
    try:
        ds = _get_data_source()

        # 获取角色信息
        cursor = ds.execute("SELECT is_system FROM permission_sets WHERE id = ?", [permission_set_id])
        role_row = cursor.fetchone()
        if not role_row:
            return error_response('角色不存在，请检查后重试', status=404)
        if role_row[0]:
            return error_response('系统内置角色不能修改', status=400)

        data = request.get_json(silent=True) or {}
        menu_codes = data.get('menu_codes', [])
        permissions = data.get('permissions', [])

        with ds.transaction():
            # 1. 保存菜单分配
            ds.execute("DELETE FROM permission_set_menu_permissions WHERE permission_set_id = ?", [permission_set_id])
            for menu_code in menu_codes:
                ds.execute(
                    "INSERT INTO permission_set_menu_permissions (permission_set_id, menu_code) VALUES (?, ?)",
                    [permission_set_id, menu_code]
                )

            # 2. 全量替换手动权限 include/exclude
            ds.execute("DELETE FROM permission_set_permissions WHERE permission_set_id = ?", [permission_set_id])
            for perm in permissions:
                perm_code = perm.get('code', '')
                granted = perm.get('granted', True)
                cursor = ds.execute("SELECT id FROM permissions WHERE code = ?", [perm_code])
                perm_row = cursor.fetchone()
                if perm_row:
                    ds.execute("""
                        INSERT INTO permission_set_permissions (permission_set_id, permission_id, granted, created_at)
                        VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                    """, [permission_set_id, perm_row[0], 1 if granted else 0])

        # [FIX 2026-06-12] 角色 v2 菜单权限审计日志: 关联到角色对象
        write_permission_config_audit(
            action='UPDATE',
            object_type='role_v2_menu_permissions',
            object_id=permission_set_id,
            data={'menu_codes': menu_codes, 'permission_count': len(permissions)},
            parent_object_type='role',
            parent_object_id=permission_set_id,
        )

        return ok_message(f'已更新 {len(menu_codes)} 个菜单权限和 {len(permissions)} 个功能权限')
    except Exception as e:
        import traceback
        logger.error(f"[bo_api] update-menu-permissions error: {e}\n{traceback.format_exc()}")
        return error_response(str(e), status=500)


@permission_set_v2_bp.route('', methods=['GET'])
@login_required
def list_permission_sets_v2():
    """[P13-T4] GET /api/v2/permission-sets - 列出所有 Permission Set"""
    try:
        svc = _get_permission_set_service()
        items = svc.list_all()
        return ok(items)
    except Exception as e:
        import traceback
        logger.error(f"[P13-T4] list-permission-sets error: {e}\n{traceback.format_exc()}")
        return error_response(str(e), status=500)


@permission_set_v2_bp.route('', methods=['POST'])
@login_required
@require_permission('user:update')
def create_permission_set_v2():
    """[P13-T4] POST /api/v2/permission-sets - 创建 Permission Set"""
    try:
        svc = _get_permission_set_service()
        data = request.get_json(silent=True) or {}
        if not data.get('code') or not data.get('name'):
            return error_response('code 和 name 是必填字段', status=400)
        ps_id = svc.create({
            'code': data['code'],
            'name': data['name'],
            'description': data.get('description', ''),
        })
        if ps_id is None:
            return error_response('创建 Permission Set 失败', status=500)
        return ok(
            {'id': ps_id, 'code': data['code']},
            message='Permission Set 创建成功',
        ), 201
    except Exception as e:
        import traceback
        logger.error(f"[P13-T4] create-permission-set error: {e}\n{traceback.format_exc()}")
        return error_response(str(e), status=500)


@permission_set_v2_bp.route('/<int:ps_id>', methods=['GET'])
@login_required
def get_permission_set_v2(ps_id):
    """[P13-T4] GET /api/v2/permission-sets/{id} - 查询单个 Permission Set"""
    try:
        svc = _get_permission_set_service()
        ps = svc.get_by_id(ps_id)
        if ps is None:
            return error_response('未找到', status=404)
        return ok(ps)
    except Exception as e:
        logger.error(f"[P13-T4] get-permission-set error: {e}")
        return error_response(str(e), status=500)


@permission_set_v2_bp.route('/<int:ps_id>', methods=['PUT'])
@login_required
@require_permission('user:update')
def update_permission_set_v2(ps_id):
    """[P13-T4] PUT /api/v2/permission-sets/{id} - 更新 Permission Set"""
    try:
        svc = _get_permission_set_service()
        data = request.get_json(silent=True) or {}
        if svc.update(ps_id, data):
            return ok_message('更新成功')
        return error_response('更新失败', status=400)
    except Exception as e:
        logger.error(f"[P13-T4] update-permission-set error: {e}")
        return error_response(str(e), status=500)


@permission_set_v2_bp.route('/<int:ps_id>', methods=['DELETE'])
@login_required
@require_permission('user:update')
def delete_permission_set_v2(ps_id):
    """[P13-T4] DELETE /api/v2/permission-sets/{id} - 删除 Permission Set"""
    try:
        svc = _get_permission_set_service()
        if svc.delete(ps_id):
            return ok_message('删除成功')
        return error_response('删除失败', status=400)
    except Exception as e:
        logger.error(f"[P13-T4] delete-permission-set error: {e}")
        return error_response(str(e), status=500)


@permission_set_v2_bp.route('/<int:ps_id>/assign', methods=['POST'])
@login_required
@require_permission('user:update')
def assign_permission_set_v2(ps_id):
    """[P13-T4] POST /api/v2/permission-sets/{id}/assign - 分配给用户"""
    try:
        svc = _get_permission_set_service()
        data = request.get_json(silent=True) or {}
        user_id = data.get('user_id')
        if not user_id:
            return error_response('user_id 是必填字段', status=400)
        if svc.assign_to_user(user_id, ps_id):
            return ok_message('分配成功'), 201
        return error_response('分配失败', status=400)
    except Exception as e:
        logger.error(f"[P13-T4] assign-permission-set error: {e}")
        return error_response(str(e), status=500)


@permission_set_v2_bp.route('/<int:ps_id>/unassign', methods=['POST'])
@login_required
@require_permission('user:update')
def unassign_permission_set_v2(ps_id):
    """[P13-T4] POST /api/v2/permission-sets/{id}/unassign - 取消分配"""
    try:
        svc = _get_permission_set_service()
        data = request.get_json(silent=True) or {}
        user_id = data.get('user_id')
        if not user_id:
            return error_response('user_id 是必填字段', status=400)
        if svc.unassign_from_user(user_id, ps_id):
            return ok_message('取消分配成功')
        return error_response('取消分配失败', status=400)
    except Exception as e:
        logger.error(f"[P13-T4] unassign-permission-set error: {e}")
        return error_response(str(e), status=500)


@permission_set_v2_bp.route('/<int:ps_id>/permissions', methods=['GET'])
@login_required
def list_set_permissions_v2(ps_id):
    """[P13-T4] GET /api/v2/permission-sets/{id}/permissions - 列出 Set 权限"""
    try:
        svc = _get_permission_set_service()
        perms = svc.get_set_permissions(ps_id)
        return ok(perms)
    except Exception as e:
        logger.error(f"[P13-T4] list-set-permissions error: {e}")
        return error_response(str(e), status=500)


# [Spec 16 2026-08-29] alias: /api/v2/permission-sets/<id>/unified-permissions
# 与 /api/v2/roles/<id>/unified-permissions (role_v2_bp) 等价, 保留两份避免破坏旧调用方
@permission_set_v2_bp.route('/<int:ps_id>/unified-permissions', methods=['GET'])
@login_required
def get_permission_set_unified_permissions_alias(ps_id):
    """[Spec 16] alias: GET /api/v2/permission-sets/{id}/unified-permissions"""
    # 委托给 role_v2_bp 的 handler (内部用 permission_set_id 参数)
    return get_role_unified_permissions(ps_id)


@permission_set_v2_bp.route('/user/<int:user_id>', methods=['GET'])
@login_required
def list_user_permission_sets_v2(user_id):
    """[P13-T4] GET /api/v2/permission-sets/user/{user_id} - 用户的 Permission Sets"""
    try:
        svc = _get_permission_set_service()
        items = svc.get_user_permission_sets(user_id)
        return ok(items)
    except Exception as e:
        logger.error(f"[P13-T4] list-user-permission-sets error: {e}")
        return error_response(str(e), status=500)


@permission_rule_v2_bp.route('', methods=['GET'])
@login_required
def list_permission_rules_v2():
    """获取权限规则列表

    [P11 Phase 11] 数据源切换到 data_permission_rules 统一表, 支持 rule_type 过滤.
    - ?rule_type=dimension  → 仅 dimension 规则
    - ?rule_type=condition  → 仅 condition 规则
    - ?rule_type=owner      → 仅 owner 规则
    - ?rule_type=visibility → 仅 visibility 规则
    - ?rule_type=prohibition → 仅 prohibition 规则
    - 不传 rule_type → 返回所有规则
    """
    try:
        from meta.services.condition_permission_service import ConditionPermissionService
        from meta.core.bo_framework import bo_framework

        service = ConditionPermissionService(bo_framework._data_source)

        permission_set_id = request.args.get('permission_set_id', type=int)
        rule_type = request.args.get('rule_type', type=str)

        # [P11] 优先从 data_permission_rules 统一表读取
        if permission_set_id:
            rules = service.get_unified_rules_by_role(permission_set_id, rule_type=rule_type)
        else:
            rules = service.get_all_unified_rules(rule_type=rule_type)

        return ok(rules)
    except Exception as e:
        import traceback
        logger.error(f"[bo_api] list-permission-rules-v2 error: {e}\n{traceback.format_exc()}")
        return error_response(str(e), status=500)


@permission_rule_v2_bp.route('', methods=['POST'])
@login_required
@require_permission('user:update')
def create_permission_rule_v2():
    """创建权限规则

    [P11 Phase 11] 接受 rule_type 字段, 写入 data_permission_rules 统一表.
    rule_type 默认 'condition' (向后兼容).
    """
    try:
        from meta.services.condition_permission_service import ConditionPermissionService
        from meta.core.bo_framework import bo_framework

        service = ConditionPermissionService(bo_framework._data_source)

        data = request.get_json(silent=True) or {}

        # 兼容: rule_type=prohibition 时, is_denied 默认 True (语义对齐)
        rule_type = data.get('rule_type', 'condition')
        if rule_type == 'prohibition' and 'is_denied' not in data:
            data['is_denied'] = True

        # [Spec 19 M2 FR-002] org/user 行级条件禁 '*' 通配（明确 400，非静默失败）
        from meta.services.condition_permission_service import check_condition_wildcard
        wildcard_err = check_condition_wildcard(
            data.get('resource_type'), data.get('condition'))
        if wildcard_err:
            return error_response(wildcard_err, status=400)

        # 必填字段校验 (visibility 规则可无 condition)
        required_fields = ['permission_set_id', 'resource_type']
        if rule_type in ('condition', 'dimension', 'owner', 'prohibition'):
            required_fields.append('condition')
        for field in required_fields:
            if data.get(field) is None or data.get(field) == '':
                # condition 允许空字符串 (visibility 规则)
                if field == 'condition' and data.get(field) == '':
                    continue
                return error_response(f'{field} 是必填字段', status=400)

        # 获取当前用户
        current_user = getattr(g, 'current_user', None) or {}
        user_id = current_user.get('user_id')

        # [B2/B3 2026-11-13] 写路径条件校验：严格解析（禁 OR/嵌套/未知算子静默丢弃）
        #   + 字段类型 × 算子白名单；非法条件明确 400，不落库。
        from meta.core.condition_converter import ConditionParseError
        try:
            service.validate_condition_fields(
                data.get('resource_type'), data.get('condition'))
        except ConditionParseError as e:
            return error_response(str(e), status=400, error_code='CONDITION_INVALID')

        rule_data = {
            'permission_set_id': data.get('permission_set_id'),
            'rule_type': rule_type,
            'resource_type': data.get('resource_type'),
            'dimension_code': data.get('dimension_code'),
            'condition': data.get('condition', ''),
            # condition_display 由服务端按 condition 现算（B1 单一写入口）
            'scope_mode': data.get('scope_mode', 'include'),
            'permission_level': data.get('permission_level', 'read'),
            'is_denied': data.get('is_denied', False),
            'inherit_to_children': data.get('inherit_to_children', True),
            'propagate_to_parents': data.get('propagate_to_parents', False),
        }

        rule_id = service.create_unified_rule(rule_data)

        if rule_id is None:
            return error_response('创建权限规则失败', status=500)

        return ok(
            {'id': rule_id, 'rule_type': rule_type},
            message='权限规则创建成功',
        ), 201
    except Exception as e:
        import traceback
        logger.error(f"[bo_api] create-permission-rule-v2 error: {e}\n{traceback.format_exc()}")
        return error_response(str(e), status=500)


@permission_rule_v2_bp.route('/<int:rule_id>', methods=['PUT'])
@login_required
@require_permission('user:update')
def update_permission_rule_v2(rule_id):
    """更新权限规则

    [v48 2026-08-27] 优先更新统一表 data_permission_rules（列表查询读该表）；
    若该行不在统一表（legacy 数据）才回退到 update_rule 写 permission_rules。
    此前只调 update_rule() 写 legacy 表，导致"变更条件保存后刷新仍是旧值"。
    """
    try:
        from meta.services.condition_permission_service import ConditionPermissionService
        from meta.core.bo_framework import bo_framework

        service = ConditionPermissionService(bo_framework._data_source)

        data = request.get_json(silent=True) or {}

        # [Spec 19 M2 FR-002] org/user 行级条件禁 '*' 通配（载荷带 resource_type 时明确 400）
        if 'condition' in data:
            from meta.services.condition_permission_service import (
                check_condition_wildcard, WILDCARD_FORBIDDEN_RTS)
            if data.get('resource_type') in WILDCARD_FORBIDDEN_RTS:
                wildcard_err = check_condition_wildcard(
                    data.get('resource_type'), data.get('condition'))
                if wildcard_err:
                    return error_response(wildcard_err, status=400)

            # [B2/B3 2026-11-13] 条件严格解析 + 算子白名单校验（载荷带 condition 时）
            resource_type = data.get('resource_type')
            if not resource_type:
                row = service.ds.execute(
                    'SELECT resource_type FROM data_permission_rules WHERE id = ?',
                    [rule_id]).fetchone()
                if row:
                    resource_type = row[0]
            from meta.core.condition_converter import ConditionParseError
            try:
                service.validate_condition_fields(
                    resource_type, data.get('condition'))
            except ConditionParseError as e:
                return error_response(str(e), status=400, error_code='CONDITION_INVALID')

        # 先尝试统一表更新
        success = service.update_unified_rule(rule_id, data)
        if not success:
            # 回退 legacy 表
            success = service.update_rule(rule_id, data)

        if success:
            return ok_message('权限规则更新成功')
        return error_response('更新失败', status=400)
    except Exception as e:
        import traceback
        logger.error(f"[bo_api] update-permission-rule-v2 error: {e}\n{traceback.format_exc()}")
        return error_response(str(e), status=500)


@permission_rule_v2_bp.route('/<int:rule_id>', methods=['DELETE'])
@login_required
@require_permission('user:update')
def delete_permission_rule_v2(rule_id):
    """删除权限规则

    [P11 Phase 11] 先尝试从 data_permission_rules 删除, 失败回退到 legacy 表.
    """
    try:
        from meta.services.condition_permission_service import ConditionPermissionService
        from meta.core.bo_framework import bo_framework

        service = ConditionPermissionService(bo_framework._data_source)

        # [P11] 优先从统一表删除
        success = service.delete_unified_rule(rule_id)
        if not success:
            # 回退到 legacy 表
            success = service.delete_rule(rule_id)

        if success:
            return ok_message('权限规则删除成功')
        return error_response('删除失败', status=400)
    except Exception as e:
        import traceback
        logger.error(f"[bo_api] delete-permission-rule-v2 error: {e}\n{traceback.format_exc()}")
        return error_response(str(e), status=500)

