# -*- coding: utf-8 -*-
"""
菜单权限API

提供菜单权限检查和管理的REST API
"""

from flask import Blueprint, request, jsonify, g
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from meta.core.datasource import get_data_source
from meta.services.menu_permission_service import MenuPermissionService
from meta.api.user_api import login_required
from meta.services.auth_middleware import is_admin
from functools import wraps
from meta.core.db_path import get_meta_db_path
from meta.api._response_contract import ok, ok_message, error_response

def admin_required(f):
    @wraps(f)
    @login_required
    def decorated(*args, **kwargs):
        from meta.api.user_api import get_current_user
        user = get_current_user()
        if not user or not is_admin(user):
            return error_response("您没有执行此操作的权限，需要管理员权限", status=403)
        return f(*args, **kwargs)
    return decorated

menu_permission_bp = Blueprint('menu_permission', __name__, url_prefix='/api/v1/menu-permission')

_data_source = None


def _get_data_source():
    global _data_source
    if _data_source is None:
        db_path = get_meta_db_path()
        _data_source = get_data_source("sqlite", database=db_path)
    return _data_source


def _get_menu_service():
    ds = _get_data_source()
    return MenuPermissionService(ds)


def _safe_parse_json_list(raw):
    if raw is None:
        return []
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str):
        try:
            import json
            val = json.loads(raw)
            return val if isinstance(val, list) else []
        except Exception:
            return []
    return []


def _safe_parse_json_obj(raw):
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            import json
            val = json.loads(raw)
            return val if isinstance(val, dict) else {}
        except Exception:
            return {}
    return {}


@menu_permission_bp.route('/menus', methods=['GET'])
@login_required
def get_accessible_menus():
    """获取当前用户可访问的菜单列表"""
    try:
        user_id = g.current_user['user_id']
        service = _get_menu_service()
        menus = service.get_user_accessible_menus(user_id)
        
        return ok(menus)
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@menu_permission_bp.route('/menus/all', methods=['GET'])
@admin_required
def get_all_menus():
    """获取所有菜单配置（管理员）"""
    try:
        service = _get_menu_service()
        menus = service.get_all_menu_permissions()
        
        return ok(menus)
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@menu_permission_bp.route('/menus/<menu_code>', methods=['GET'])
@login_required
def check_menu_visibility(menu_code):
    """检查当前用户是否可以访问指定菜单"""
    try:
        user_id = g.current_user['user_id']
        service = _get_menu_service()
        result = service.check_menu_visibility(user_id, menu_code)
        
        return ok(result)
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@menu_permission_bp.route('/menus/<menu_code>/consistency', methods=['GET'])
@login_required
def check_menu_consistency(menu_code):
    """检查菜单权限一致性"""
    try:
        user_id = g.current_user['user_id']
        service = _get_menu_service()
        result = service.check_menu_consistency(user_id, menu_code)
        
        return ok(result)
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@menu_permission_bp.route('/menus/report', methods=['GET'])
@login_required
def get_permission_report():
    """获取当前用户的权限一致性报告"""
    try:
        user_id = g.current_user['user_id']
        service = _get_menu_service()
        report = service.get_user_permission_report(user_id)
        
        return ok(report)
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@menu_permission_bp.route('/menus', methods=['POST'])
@admin_required
def create_menu_permission():
    """创建菜单权限配置（管理员）"""
    try:
        data = request.get_json()
        if not data:
            return jsonify({
                'success': False,
                'error': '请求内容不能为空'
            }), 400
        
        required_fields = ['menu_code', 'menu_name', 'menu_path']
        for field in required_fields:
            if field not in data:
                return jsonify({
                    'success': False,
                    'error': f'缺少必填字段: {field}'
                }), 400
        
        service = _get_menu_service()
        menu_id = service.add_menu_permission(data)
        
        if menu_id:
            return ok({'id': menu_id})
        else:
            return jsonify({
                'success': False,
                'error': '创建菜单权限失败'
            }), 500
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@menu_permission_bp.route('/menus/<menu_code>', methods=['PUT'])
@admin_required
def update_menu_permission(menu_code):
    """更新菜单权限配置（管理员）"""
    try:
        data = request.get_json()
        if not data:
            return jsonify({
                'success': False,
                'error': '请求内容不能为空'
            }), 400
        
        service = _get_menu_service()
        success = service.update_menu_permission(menu_code, data)
        
        if success:
            return ok_message('更新成功')
        else:
            return jsonify({
                'success': False,
                'error': '更新菜单权限失败或菜单不存在'
            }), 404
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@menu_permission_bp.route('/menus/<menu_code>', methods=['DELETE'])
@admin_required
def delete_menu_permission(menu_code):
    """删除菜单权限配置（管理员）"""
    try:
        service = _get_menu_service()
        success = service.delete_menu_permission(menu_code)
        
        if success:
            return ok_message('删除成功')
        else:
            return jsonify({
                'success': False,
                'error': '删除菜单权限失败或菜单不存在'
            }), 404
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500


@menu_permission_bp.route('/visible', methods=['GET'])
@login_required
def get_visible_menu_tree():
    """获取当前用户可见的完整菜单树（含层级结构、icon/color/description）"""
    try:
        import json as _json
        from meta.api.permission_set_menu_api import _get_data_source as _role_ds
        
        user = g.current_user
        user_id = user.get('user_id') or user.get('id')
        ds = _role_ds() if callable(_role_ds) else _get_data_source()
        
        # [Spec16 Plan D 2026-09-02] 旧表 group_roles/user_group_members/role_permissions/role_menu_permissions 已重命名为:
        #   group_roles             → org_permission_sets  (group_id, role_id) → (org_id, permission_set_id)
        #   user_group_members      → org_members          (group_id, user_id) → (org_id, user_id)
        #   role_permissions        → permission_set_permissions
        #   role_menu_permissions   → permission_set_menu_permissions
        from meta.core.tenant_sql_guard import tenant_condition
        ops_clause, ops_params = tenant_condition(
            'org_permission_sets', ds, column_prefix='ops.')
        om_clause, om_params = tenant_condition(
            'org_members', ds, column_prefix='om.')
        extra = ''
        if ops_clause:
            extra += ' AND ' + ops_clause
        if om_clause:
            extra += ' AND ' + om_clause
        role_rows = ds.execute(
            """SELECT DISTINCT ops.permission_set_id FROM org_permission_sets ops
               JOIN org_members om ON ops.org_id = om.org_id
               WHERE om.user_id = ?""" + extra, [user_id] + ops_params + om_params
        ).fetchall()
        permission_set_ids = [r[0] for r in role_rows]

        user_perms = set()
        if permission_set_ids:
            ph = ','.join('?' * len(permission_set_ids))
            perm_rows = ds.execute(
                f"SELECT p.code FROM permission_set_permissions psp "
                f"JOIN permissions p ON psp.permission_id = p.id "
                f"WHERE psp.permission_set_id IN ({ph})", permission_set_ids
            ).fetchall()
            user_perms = {r[0] for r in perm_rows}

        # 超级管理员口径与 @admin_required / is_admin 保持一致：DB 权限集含 '*'，
        # 或登录令牌本身持有 '*'（令牌签发时即由 DB 权限集派生）。
        has_super = '*' in user_perms or is_admin(user)

        # [Spec16 Plan D 2026-09-02] 直接授予的菜单: role_menu_permissions → permission_set_menu_permissions
        granted_menu_codes = set()
        if permission_set_ids:
            mh = ','.join('?' * len(permission_set_ids))
            menu_grant_rows = ds.execute(
                f"SELECT DISTINCT psmp.menu_code FROM permission_set_menu_permissions psmp "
                f"WHERE psmp.permission_set_id IN ({mh})", permission_set_ids
            ).fetchall()
            granted_menu_codes = {r[0] for r in menu_grant_rows}

        def _required_perms(m):
            raw = m.get('required_permissions')
            if isinstance(raw, str):
                try:
                    raw = _json.loads(raw)
                except Exception:
                    raw = []
            return raw if isinstance(raw, list) else []

        def _menu_visible(m):
            """[v503 2026-12-11] 顶层与子菜单统一按权限门槛判定。

            required_permissions 含 '*' 表示"仅超级管理员"，不得被
            permission_set_menu_permissions 直授绕过（H2：业务用户误见日志管理）。
            """
            code = m.get('menu_code', '')
            required = _required_perms(m)
            if '*' in required:
                return has_super
            return (has_super or not required
                    or any(p in user_perms for p in required)
                    or (code in granted_menu_codes))

        menu_rows = ds.execute(
            "SELECT * FROM menus WHERE is_active = 1 AND show_in_sidebar = 1 ORDER BY sort_order"
        ).fetchall()
        menu_cols = [d[0] for d in ds.execute("SELECT * FROM menus WHERE 1=0").description] \
            if menu_rows else []
        if not menu_cols:
            menu_rows = ds.execute(
                "SELECT * FROM menu_permissions WHERE is_active = 1 ORDER BY sort_order"
            ).fetchall()
            if menu_rows:
                menu_cols = [d[0] for d in ds.execute(
                    "SELECT * FROM menu_permissions WHERE 1=0"
                ).description]
        
        flat = []
        for row in menu_rows:
            m = dict(zip(menu_cols, row)) if menu_cols else {
                'menu_code': row[0] if len(row) > 0 else '',
                'menu_name': row[1] if len(row) > 1 else '',
                'menu_path': row[2] if len(row) > 2 else '',
                'parent_menu': row[3] if len(row) > 3 else '',
                'sort_order': row[4] if len(row) > 4 else 0,
            }
            code = m.get('menu_code', '')
            # [FIX 2026-06-08] 检查菜单可见性：超级权限 OR 无权限要求 OR 有权限 OR 通过 role_menu_permissions 直接授予
            # [v503 2026-12-11] 顶层不再单独判定：required_permissions 含 '*' 表示"仅超级管理员"，
            #   不得被 permission_set_menu_permissions 直授绕过（H2：业务用户误见日志管理）
            if not _menu_visible(m):
                continue
            
            flat.append({
                'menu_code': code,
                'menu_name': m.get('menu_name', code),
                'menu_path': m.get('menu_path', ''),
                'icon': m.get('icon', ''),
                'color': m.get('color') or 'warm-orange',
                'description': m.get('description', ''),
                'page_type': m.get('page_type', 'object_list'),
                'primary_object_type': m.get('primary_object_type', ''),
                'object_types': _safe_parse_json_list(m.get('object_types')),
                'bo_bindings': _safe_parse_json_list(m.get('bo_bindings')),
                'required_permissions': _required_perms(m),
                'required_any_permission': m.get('required_any_permission', False),
                'data_permission_hint': _safe_parse_json_obj(m.get('data_permission_hint')),
                'page_config': _safe_parse_json_obj(m.get('page_config')),
                'sort_order': m.get('sort_order', 0),
                'parent_menu': m.get('parent_menu', ''),
                'auto_generated': m.get('auto_generated', False),
                'show_in_sidebar': m.get('show_in_sidebar', 1),
            })
        
        visible_codes = {m['menu_code'] for m in flat}
        
        if visible_codes and menu_cols:
            child_rows = ds.execute(
                "SELECT * FROM menus WHERE is_active = 1 AND show_in_sidebar = 0 "
                "AND parent_menu IN (%s) ORDER BY sort_order" % ','.join(['?' for _ in visible_codes]),
                list(visible_codes)
            ).fetchall()
            for row in child_rows:
                m = dict(zip(menu_cols, row))
                # [v503 2026-12-11] 子菜单同样按权限门槛过滤：此前 show_in_sidebar=0
                #   的子项不校验 required_permissions，业务用户能经可见分组拿到
                #   仅超管可见的 audit-log / platform-ops-jobs 等（H2 子项泄漏）。
                if not _menu_visible(m):
                    continue
                code = m.get('menu_code', '')
                flat.append({
                    'menu_code': code,
                    'menu_name': m.get('menu_name', code),
                    'menu_path': m.get('menu_path', ''),
                    'icon': m.get('icon', ''),
                    'color': m.get('color', ''),
                    'description': m.get('description', ''),
                    'page_type': m.get('page_type', 'object_list'),
                    'primary_object_type': m.get('primary_object_type', ''),
                    'object_types': _safe_parse_json_list(m.get('object_types')),
                    'bo_bindings': _safe_parse_json_list(m.get('bo_bindings')),
                    'required_permissions': _safe_parse_json_list(m.get('required_permissions')),
                    'required_any_permission': m.get('required_any_permission', False),
                    'data_permission_hint': _safe_parse_json_obj(m.get('data_permission_hint')),
                    'page_config': _safe_parse_json_obj(m.get('page_config')),
                    'sort_order': m.get('sort_order', 0),
                    'parent_menu': m.get('parent_menu', ''),
                    'auto_generated': m.get('auto_generated', False),
                })
        
        menu_map = {}
        tree = []
        for m in flat:
            m['children'] = []
            menu_map[m['menu_code']] = m
        
        for m in flat:
            parent = m.get('parent_menu')
            if parent and parent in menu_map:
                menu_map[parent]['children'].append(m)
            else:
                if not parent:
                    tree.append(m)
                else:
                    tree.append(m)

        # [FIX 2026-06-14] 后置清理: 空 children 的 custom_page 分组容器 (分组节点) 应当隐藏
        #   否则没有 system 子菜单权限的用户会看到空的"系统管理"分组
        # [FIX 2026-10-14] 修正: 原判定把"所有"无 children 的 custom_page 一律裁掉,
        #   但 custom_page 同样是"自实现页面"的标记 (如 task-management /
        #   platform-ops-jobs, 页面由静态路由渲染, 不走 GenericTabContainer)。
        #   这类"真页面叶子"会被误删, 侧边栏完全不可见。
        #   区分准则: 空分组容器自身不设权限门槛 (required_permissions 为空), 由其子菜单
        #   各自控权; 而显式设了权限门槛的 custom_page 是独立页面, 应保留。
        def _is_group_container(n):
            if n.get('page_type') != 'custom_page':
                return False
            return not n.get('required_permissions')

        def _prune_empty_groups(nodes):
            keep = []
            for n in nodes:
                if n.get('children'):
                    n['children'] = _prune_empty_groups(n['children'])
                # 空分组容器 (custom_page + 无 children + 无权限门槛) → 隐藏
                if _is_group_container(n) and not n.get('children'):
                    continue
                keep.append(n)
            return keep

        tree = _prune_empty_groups(tree)
        
        # Build leaf_menus: leaf nodes excluding hub children and dashboard
        hub_parent_codes = set()
        parent_codes = set()
        parent_page_types = {}
        for m in flat:
            parent_page_types[m['menu_code']] = m.get('page_type')
            if m.get('page_type') == 'multi_object_hub':
                hub_parent_codes.add(m['menu_code'])
            if m.get('children'):
                parent_codes.add(m['menu_code'])

        leaf_menus = []
        for m in flat:
            if not m.get('menu_code') or m['menu_code'] == 'dashboard':
                continue
            if not m.get('menu_path'):
                continue
            # [FIX 2026-06-15 H12] 跳过 group 容器节点 (page_type='custom_page')
            #   之前 v1.0.5 的 parent_codes 判定用 m.get('children'), 但 line 410-418 的
            #   children 填充是 in-place 改 menu_map[parent] 引用, 跟 flat 共享 dict 引用.
            #   多数场景下 parent_codes 能正确判定, 但 group 节点 (如 system) 实际没 children
            #   (因为子菜单是不同 perm scope, line 317 SQL 没把它们的子加到 flat),
            #   导致 system 误进 leaf_menus, 在 landing page 出现"系统管理"分组节点.
            #
            #   改判定: page_type='custom_page' 即视为 group 容器, 不应作为 leaf
            #   (这类菜单通常 menu_path 指向 generic container page 而非真实功能页)
            if m.get('page_type') == 'custom_page':
                continue
            # 隐藏菜单(sid=0, 如 task-management 下的 task-definitions/task-queues 等)不作为 landing 卡片
            # 用 falsy 判断以兼容 int 0 / TEXT '0' / False / None
            # [FIX 2026-09-25 缺陷⑧] 例外: 应用内页面(挂在应用根菜单下, 根菜单 page_type='')
            #   应用页面由 menu_auto_generator 生成时固定 show_in_sidebar=0(语义: 只作父菜单子项,
            #   不进侧边栏顶层), 但语义上就是应用的功能叶子, 应出现在工作台卡片区.
            #   有 children 的应用根菜单仍被下方 parent_codes 规则排除, 不会重复成卡片;
            #   平台叶子(sid=1)与任务管理子项(parent 的 page_type 非空)不受影响.
            if not m.get('show_in_sidebar') and parent_page_types.get(m.get('parent_menu')) != '':
                continue
            # [FIX 2026-08-29] 精确排除: 挂在 custom_page 容器下、无 direct children 的 multi_object_hub
            # [FIX 2026-08-29] 仅展示"严格叶子": 无 children 的功能页
            #   ① 排空容器: 挂在容器(custom_page/multi_object_hub)下、自身也无 children 的多对象空容器
            #      (如 business-config 业务配置, parent=system= custom_page, 无 children) 不作为 landing 卡片
            #   ② arch-data 顶层 hub(parent 非容器)仍作为工作台入口保留
            #   ③ user-permission/system 等容器自身因有 children 走下方 parent_codes 排除
            #   ④ 容器下的 object_list 叶子子菜单(user-list/permission_set-list/org-list)正常展示
            if (m.get('page_type') == 'multi_object_hub'
                    and not m.get('children')
                    and parent_page_types.get(m.get('parent_menu')) in ('custom_page', 'multi_object_hub')):
                continue
            if m['menu_code'] in parent_codes:
                continue
            leaf_menus.append({
                'menu_code': m['menu_code'],
                'menu_name': m.get('menu_name', ''),
                'menu_path': m.get('menu_path', ''),
                'icon': m.get('icon', ''),
                'color': m.get('color', ''),
                'description': m.get('description', ''),
                'page_type': m.get('page_type', 'object_list'),
                'primary_object_type': m.get('primary_object_type', ''),
                'object_types': m.get('object_types', []),
                'bo_bindings': m.get('bo_bindings', []),
                'sort_order': m.get('sort_order', 0),
                'parent_menu': m.get('parent_menu', ''),
            })

        # Build object_type_route_map: objectType → route
        object_type_route_map = {}
        def _build_ot_map(nodes, parent_path=''):
            for node in nodes:
                path = node.get('menu_path') or parent_path or '/' + node.get('menu_code', '')
                if node.get('primary_object_type'):
                    object_type_route_map[node['primary_object_type']] = path
                if node.get('object_types'):
                    for ot in node['object_types']:
                        object_type_route_map[ot] = path
                if node.get('children'):
                    _build_ot_map(node['children'], path)
        _build_ot_map(tree)

        return jsonify({
            'success': True,
            'menus': tree,
            'leaf_menus': leaf_menus,
            'object_type_route_map': object_type_route_map,
        })
    except Exception as e:
        return error_response(str(e), status=500)
