# -*- coding: utf-8 -*-
"""[OM-UI-P0 2026-12-19] 组织管理页多视图只读查询 facade（org_structure_api）。

依据: docs/specs/spec-org-management-multiview-2026-12-19.md §6
契约:
  · 全部只读；写操作走既有 action_runtime service actions，本模块不新增写端点；
  · 树/as_of/范围解析/角色/岗位/人员/调整单/版本历史/汇总均委托既有 service 或
    复用平台租户/权限 helper；不新增递归 CTE、不直连授权表、不维护第二份标签/计数口径；
  · 空集统一返回 ids: []；legacy 来源历史 as_of 返回 409 as_of_not_supported。
"""
from __future__ import annotations

import json
import logging
from functools import wraps
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from flask import Blueprint, request

from meta.api._response_contract import error_response, ok
from meta.core import org_adjustment_scope, org_hierarchy_scope
from meta.core.datasource import get_data_source
from meta.core.db_path import get_meta_db_path
from meta.core.domain_error import DomainError
from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_condition
from meta.services.auth_middleware import require_permission, require_permission_any
from meta.services.org_adjustment_service import OrgAdjustmentService
from meta.services.org_hierarchy_service import OrgHierarchyService
from meta.services.org_role_service import OrgRoleService
from meta.services.org_scope_service import OrgScopeService
from meta.services.org_service import OrgService
from meta.services.position_hierarchy_service import PositionHierarchyService

logger = logging.getLogger(__name__)

org_structure_bp = Blueprint('org_structure', __name__, url_prefix='/api/v1')

PURPOSES = ('security', 'management', 'reporting', 'procurement', 'establishment')
TARGET_KEYS = ('org', 'org_unit', 'position', 'employee',
               'org_role_assignment', 'org_adjustment')
POSITION_HIERARCHY_VIEWS = {
    'position_reports_to': 'reports_to',
    'position_matrix': 'matrix',
    'position_project': 'project',
}
MAX_TREE_NODES = 2000
MAX_TARGET_IDS = 50000


# ----------------------------------------------------------------------
# 基础 helper
# ----------------------------------------------------------------------

def _ds():
    return get_data_source('sqlite', database=get_meta_db_path())


def _today() -> str:
    return org_adjustment_scope.today().isoformat()


def _handle_errors(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except DomainError as exc:
            return error_response(exc.message, error_code=exc.code, status=exc.http_status)
        except Exception as exc:  # noqa: BLE001
            logger.exception('[org_structure_api] %s failed', request.path)
            return error_response(str(exc), status=500)
    return wrapper


def _rows(ds, sql: str, params: Optional[Sequence[Any]] = None,
          table: Optional[str] = None) -> List[Dict[str, Any]]:
    if table:
        sql, params = apply_tenant_scope(sql, params, table, data_source=ds)
    cursor = ds.execute(sql, list(params or []))
    columns = [d[0] for d in cursor.description] if cursor.description else []
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _one(ds, sql: str, params: Optional[Sequence[Any]] = None,
         table: Optional[str] = None) -> Optional[Dict[str, Any]]:
    rows = _rows(ds, sql, params, table)
    return rows[0] if rows else None


def _table_exists(ds, table: str) -> bool:
    try:
        return org_hierarchy_scope.table_exists(ds, table)
    except Exception:  # noqa: BLE001
        return False


def _table_columns(ds, table: str) -> Set[str]:
    try:
        return {row[1] for row in ds.execute('PRAGMA table_info(%s)' % table).fetchall()}
    except Exception:  # noqa: BLE001
        return set()


def _parse_as_of(raw: Optional[str]) -> Optional[str]:
    if raw is None or str(raw).strip() == '':
        return None
    return org_adjustment_scope.iso_date(raw, 'as_of')


def _parse_int(value: Any, default: Optional[int] = None) -> Optional[int]:
    if value is None or str(value).strip() == '':
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _parse_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ('1', 'true', 'yes', 'on')


def _parse_ids(raw: Any) -> List[int]:
    if raw is None:
        return []
    items = raw if isinstance(raw, (list, tuple)) else str(raw).split(',')
    result: List[int] = []
    for item in items:
        try:
            result.append(int(str(item).strip()))
        except (TypeError, ValueError):
            continue
    return result


def _id_filter_from_args(names: Sequence[str]) -> Tuple[bool, List[int]]:
    for name in names:
        if name in request.args:
            raw = request.args.get(name)
            if raw is None or str(raw).strip() == '':
                return False, []
            return True, _parse_ids(raw)
    return False, []


def _paging() -> Tuple[int, int, int]:
    page = max(1, _parse_int(request.args.get('page'), 1) or 1)
    page_size = _parse_int(request.args.get('page_size'), 20) or 20
    page_size = max(1, min(page_size, 200))
    return page, page_size, (page - 1) * page_size


def _in_clause(column: str, ids: Iterable[Any]) -> Tuple[str, List[Any]]:
    values = list(ids)
    if not values:
        return ' AND 1=0', []
    placeholders = ','.join('?' * len(values))
    return ' AND %s IN (%s)' % (column, placeholders), values


def _paginate(items: Sequence[Any], page: int, page_size: int) -> List[Any]:
    start = (page - 1) * page_size
    return list(items[start:start + page_size])


def _source_mode(purpose: str) -> str:
    return org_hierarchy_scope.source_mode(purpose)


def _as_of_guard_legacy(purpose: str, point: Optional[str]) -> Optional[Any]:
    if _source_mode(purpose) == 'legacy' and point and point != _today():
        return error_response(
            '当前层级来源为兼容投影，不支持按历史时点查看（as_of）',
            error_code='as_of_not_supported', status=409)
    return None


def _entity_rows_by_ids(ds, table: str, ids: Iterable[int]) -> Dict[int, Dict[str, Any]]:
    id_list = sorted({int(v) for v in ids if v is not None})
    if not id_list or not _table_exists(ds, table):
        return {}
    clause, params = _in_clause('id', id_list)
    tc, tp = tenant_condition(table, ds)
    extra = (' AND ' + tc) if tc else ''
    rows = _rows(ds, 'SELECT * FROM {0} WHERE 1=1{1}{2}'.format(table, clause, extra),
                 params + tp, table)
    return {int(row['id']): row for row in rows}


def _org_display(ds, ids: Iterable[int]) -> Dict[int, Dict[str, Any]]:
    return _entity_rows_by_ids(ds, 'orgs', ids)


def _org_unit_display(ds, ids: Iterable[int]) -> Dict[int, Dict[str, Any]]:
    return _entity_rows_by_ids(ds, 'org_unit', ids)


def _badges_from_row(row: Optional[Dict[str, Any]], badge_fields: Sequence[str]) -> Dict[str, Any]:
    if not row:
        return {}
    return {field: row.get(field) for field in badge_fields if row.get(field) is not None}


def _flatten_tree_nodes(
    raw_pairs: Sequence[Tuple[int, Optional[int], Optional[int]]],
    labels: Dict[int, Dict[str, Any]],
    *,
    entity_type: str,
    badge_fields: Sequence[str],
    include_inactive: bool = True,
    search: Optional[str] = None,
    root_id: Optional[int] = None,
    depth_limit: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """把 (id, parent_id, order) 列表组装成带 depth/child_count/badges 的扁平节点。

    raw_pairs 顺序即展示顺序；不做递归 SQL，仅在内存中按父子映射计算深度/子数。
    """
    order: List[int] = []
    parent_map: Dict[int, Optional[int]] = {}
    child_map: Dict[int, List[int]] = {}
    node_order: Dict[int, int] = {}
    for index, (node_id, parent_id, tree_order) in enumerate(raw_pairs):
        node_id = int(node_id)
        order.append(node_id)
        parent_map[node_id] = int(parent_id) if parent_id is not None else None
        node_order[node_id] = tree_order if tree_order is not None else index

    known = set(order)
    for node_id in order:
        parent = parent_map.get(node_id)
        if parent is not None and parent in known:
            child_map.setdefault(parent, []).append(node_id)

    depth_map: Dict[int, int] = {}

    def depth_of(node_id: int, seen: Optional[Set[int]] = None) -> int:
        if node_id in depth_map:
            return depth_map[node_id]
        parent = parent_map.get(node_id)
        seen = seen or set()
        if parent is None or parent not in known or parent in seen:
            depth_map[node_id] = 0
            return 0
        seen.add(node_id)
        value = depth_of(parent, seen) + 1
        depth_map[node_id] = value
        return value

    allowed_ids: Optional[Set[int]] = None
    if root_id is not None:
        if root_id not in known:
            return []
        allowed_ids = {root_id}
        queue = [root_id]
        while queue:
            current = queue.pop(0)
            for child in child_map.get(current, []):
                if child not in allowed_ids:
                    allowed_ids.add(child)
                    queue.append(child)

    keyword = (search or '').strip().lower()
    result: List[Dict[str, Any]] = []
    for node_id in order:
        if allowed_ids is not None and node_id not in allowed_ids:
            continue
        label = labels.get(node_id) or {}
        code = label.get('code') or ''
        name = label.get('name') or label.get('title') or ''
        status = label.get('status')
        if not include_inactive and str(status or '').lower() == 'inactive':
            continue
        if keyword and keyword not in str(code).lower() and keyword not in str(name).lower():
            continue
        depth = depth_of(node_id)
        if depth_limit is not None and depth > depth_limit:
            continue
        result.append({
            'id': node_id,
            'entity_type': entity_type,
            'entity_id': node_id,
            'parent_id': parent_map.get(node_id),
            'code': code,
            'name': name,
            'depth': depth,
            'tree_order': node_order[node_id],
            'child_count': len(child_map.get(node_id, [])),
            'badges': _badges_from_row(label, badge_fields),
        })
    result.sort(key=lambda item: (item['depth'], item['tree_order'], item['id']))
    return result


# ----------------------------------------------------------------------
# 1. 层级定义
# ----------------------------------------------------------------------

@org_structure_bp.route('/org-structure/hierarchy/defs', methods=['GET'])
@require_permission('org_hierarchy:read')
@_handle_errors
def list_hierarchy_defs():
    ds = _ds()
    service = OrgHierarchyService(ds)
    items = service.list_hierarchies(
        purpose=request.args.get('purpose'),
        scope_entity=request.args.get('scope_entity'))
    status = request.args.get('status', 'active')
    if status and status != 'all':
        items = [item for item in items if item.get('status') == status]
    result = []
    for item in items:
        result.append({
            'id': item.get('id'),
            'code': item.get('code'),
            'name': item.get('name'),
            'purpose': item.get('purpose'),
            'scope_entity': item.get('scope_entity'),
            'is_default': bool(item.get('is_default')),
            'status': item.get('status'),
        })
    return ok({'items': result, 'total': len(result)})


# ----------------------------------------------------------------------
# 2. 层级树
# ----------------------------------------------------------------------

def _resolve_purpose(view: Optional[str], purpose: Optional[str]) -> str:
    if purpose:
        return purpose
    if view:
        if view in PURPOSES:
            return view
        if view in POSITION_HIERARCHY_VIEWS:
            return 'security'
        return view
    return 'security'


@org_structure_bp.route('/org-structure/hierarchy/tree', methods=['GET'])
@require_permission('org_hierarchy:read')
@_handle_errors
def get_hierarchy_tree():
    ds = _ds()
    view = request.args.get('view') or request.args.get('purpose') or 'security'
    purpose = _resolve_purpose(request.args.get('view'), request.args.get('purpose'))
    point = _parse_as_of(request.args.get('as_of'))
    as_of_effective = point or _today()
    root_id = _parse_int(request.args.get('root_id'))
    depth_limit = _parse_int(request.args.get('depth'))
    search = request.args.get('search')
    include_inactive = _parse_bool(request.args.get('include_inactive'), False)
    role_guard = _as_of_guard_legacy(purpose, point)
    if role_guard is not None:
        return role_guard
    mode = _source_mode(purpose)
    service = OrgHierarchyService(ds)

    if mode != 'new':
        return ok(_legacy_hierarchy_tree(ds, view, purpose, point, root_id, depth_limit,
                                         search, include_inactive))

    hierarchy_id = _parse_int(request.args.get('hierarchy_id'))
    definition: Optional[Dict[str, Any]] = None
    try:
        if hierarchy_id is not None:
            definition = service.get_definition(hierarchy_id)
        else:
            definition = service.get_default_hierarchy(purpose)
    except DomainError as exc:
        if exc.code in ('NOT_FOUND', 'ORG_HIERARCHY_NOT_PUBLISHED'):
            return ok({
                'view': view, 'source_mode': mode, 'as_of': as_of_effective,
                'hierarchy': None, 'nodes': [], 'total': 0, 'truncated': False,
            })
        raise
    version = None
    try:
        version = org_hierarchy_scope.find_published_version(
            ds, definition['id'], as_of_effective)
    except DomainError as exc:
        if exc.code == 'ORG_HIERARCHY_NOT_PUBLISHED':
            return ok({
                'view': view, 'source_mode': mode, 'as_of': as_of_effective,
                'hierarchy': _hierarchy_payload(definition, None),
                'nodes': [], 'total': 0, 'truncated': False,
            })
        raise

    raw_nodes = service.list_nodes(version['id'])
    entity_type = definition.get('scope_entity') or 'org'
    entity_ids = [node.get('org_id') for node in raw_nodes]
    labels = _org_display(ds, entity_ids) if entity_type == 'org' else _org_unit_display(ds, entity_ids)
    badge_fields = (('org_kind', 'org_subtype', 'status') if entity_type == 'org'
                    else ('org_type', 'status'))
    raw_pairs = [(node['org_id'], node.get('parent_org_id'), node.get('tree_order'))
                 for node in raw_nodes]
    nodes = _flatten_tree_nodes(
        raw_pairs, labels, entity_type=entity_type, badge_fields=badge_fields,
        include_inactive=include_inactive, search=search, root_id=root_id,
        depth_limit=depth_limit)
    total = len(nodes)
    truncated = total > MAX_TREE_NODES
    if truncated:
        nodes = nodes[:MAX_TREE_NODES]
    return ok({
        'view': view,
        'source_mode': mode,
        'as_of': as_of_effective,
        'hierarchy': _hierarchy_payload(definition, version),
        'nodes': nodes,
        'total': total,
        'truncated': truncated,
    })


def _hierarchy_payload(definition: Optional[Dict[str, Any]],
                       version: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not definition:
        return None
    payload = {
        'id': definition.get('id'),
        'code': definition.get('code'),
        'name': definition.get('name'),
        'purpose': definition.get('purpose'),
        'is_default': bool(definition.get('is_default')),
    }
    if version:
        payload.update({
            'version_id': version.get('id'),
            'version_no': version.get('version_no'),
            'effective_from': version.get('effective_from'),
        })
    return payload


def _legacy_hierarchy_tree(ds, view: str, purpose: str, point: Optional[str],
                           root_id: Optional[int], depth_limit: Optional[int],
                           search: Optional[str], include_inactive: bool) -> Dict[str, Any]:
    as_of_effective = point or _today()
    if purpose in ('reporting', 'procurement', 'establishment'):
        return {
            'view': view, 'source_mode': 'legacy', 'as_of': as_of_effective,
            'hierarchy': None, 'nodes': [], 'total': 0, 'truncated': False,
            'empty_reason': 'not_switched',
        }
    table = 'org_unit' if purpose == 'management' else 'orgs'
    if not _table_exists(ds, table):
        return {
            'view': view, 'source_mode': 'legacy', 'as_of': as_of_effective,
            'hierarchy': None, 'nodes': [], 'total': 0, 'truncated': False,
        }
    tc, tp = tenant_condition(table, ds)
    extra = (' AND ' + tc) if tc else ''
    raw_rows = _rows(ds, 'SELECT * FROM {0} WHERE 1=1{1} ORDER BY id'.format(table, extra), tp, table)
    labels = {int(row['id']): row for row in raw_rows}
    raw_pairs = [(row['id'], row.get('parent_id'), index)
                 for index, row in enumerate(raw_rows)]
    badge_fields = ('org_kind', 'org_subtype', 'status') if table == 'orgs' else ('org_type', 'status')
    nodes = _flatten_tree_nodes(
        raw_pairs, labels, entity_type='org' if table == 'orgs' else 'org_unit',
        badge_fields=badge_fields, include_inactive=include_inactive,
        search=search, root_id=root_id, depth_limit=depth_limit)
    total = len(nodes)
    truncated = total > MAX_TREE_NODES
    if truncated:
        nodes = nodes[:MAX_TREE_NODES]
    hierarchy = None
    if table == 'org_unit':
        hierarchy = {
            'id': None, 'code': 'management_legacy', 'name': '人事组织树（兼容投影）',
            'purpose': 'management', 'is_default': True,
        }
    else:
        hierarchy = {
            'id': None, 'code': 'security_legacy', 'name': '安全层级（兼容投影）',
            'purpose': 'security', 'is_default': True,
        }
    return {
        'view': view, 'source_mode': 'legacy', 'as_of': as_of_effective,
        'hierarchy': hierarchy, 'nodes': nodes, 'total': total, 'truncated': truncated,
    }


# ----------------------------------------------------------------------
# 3. 层级版本列表
# ----------------------------------------------------------------------

@org_structure_bp.route('/org-structure/hierarchy/versions', methods=['GET'])
@require_permission('org_hierarchy:read')
@_handle_errors
def list_hierarchy_versions():
    ds = _ds()
    service = OrgHierarchyService(ds)
    hierarchy_id = _parse_int(request.args.get('hierarchy_id'))
    if hierarchy_id is None and request.args.get('purpose'):
        purpose = (request.args.get('purpose') or 'security').strip() or 'security'
        try:
            definition = service.get_default_hierarchy(purpose)
            hierarchy_id = definition.get('id')
        except DomainError:
            hierarchy_id = None
        if hierarchy_id is None:
            return ok({'items': [], 'total': 0})
    if hierarchy_id is None:
        return error_response('hierarchy_id 必填', error_code='data_invalid', status=400)
    point = _parse_as_of(request.args.get('as_of'))
    versions = service.list_versions(hierarchy_id)
    status = request.args.get('status')
    items = []
    for version in versions:
        if status and version.get('status') != status:
            continue
        if point and not _covering(point, version.get('effective_from'), version.get('effective_to')):
            continue
        items.append({
            'id': version.get('id'),
            'hierarchy_id': version.get('hierarchy_id'),
            'version_no': version.get('version_no'),
            'status': version.get('status'),
            'effective_from': version.get('effective_from'),
            'effective_to': version.get('effective_to'),
            'change_note': version.get('change_note'),
            'published_at': version.get('published_at'),
        })
    return ok({'items': items, 'total': len(items)})


def _covering(point: str, start: Any, end: Any) -> bool:
    start_text = str(start or '')[:10]
    end_text = str(end or '')[:10]
    if start_text and start_text > point:
        return False
    if end_text and end_text <= point:
        return False
    return True


# ----------------------------------------------------------------------
# 4. 指定版本节点
# ----------------------------------------------------------------------

@org_structure_bp.route('/org-structure/hierarchy/nodes', methods=['GET'])
@require_permission('org_hierarchy:read')
@_handle_errors
def list_hierarchy_nodes():
    ds = _ds()
    version_id = _parse_int(request.args.get('version_id'))
    if version_id is None:
        return error_response('version_id 必填', error_code='data_invalid', status=400)
    service = OrgHierarchyService(ds)
    version = service.get_version(version_id)
    definition = service.get_definition(version['hierarchy_id'])
    raw_nodes = service.list_nodes(version_id)
    entity_type = definition.get('scope_entity') or 'org'
    entity_ids = [node.get('org_id') for node in raw_nodes]
    labels = _org_display(ds, entity_ids) if entity_type == 'org' else _org_unit_display(ds, entity_ids)
    parent_id = _parse_int(request.args.get('parent_id'))
    search = (request.args.get('search') or '').strip().lower()
    badge_fields = ('org_kind', 'org_subtype', 'status') if entity_type == 'org' else ('org_type', 'status')
    child_map: Dict[Optional[int], List[int]] = {}
    for node in raw_nodes:
        child_map.setdefault(node.get('parent_org_id'), []).append(node['org_id'])
    nodes = []
    for node in raw_nodes:
        org_id = int(node['org_id'])
        if parent_id is not None and node.get('parent_org_id') != parent_id:
            continue
        label = labels.get(org_id) or {}
        code = label.get('code') or ''
        name = label.get('name') or ''
        if search and search not in str(code).lower() and search not in str(name).lower():
            continue
        matching_parent = node.get('parent_org_id') if parent_id is None else parent_id
        _ = matching_parent
        nodes.append({
            'id': org_id, 'entity_type': entity_type, 'entity_id': org_id,
            'parent_id': node.get('parent_org_id'),
            'code': code, 'name': name,
            'tree_order': node.get('tree_order'),
            'child_count': len(child_map.get(org_id, [])),
            'badges': _badges_from_row(label, badge_fields),
        })
    return ok({'version_id': version_id, 'nodes': nodes, 'total': len(nodes)})


# ----------------------------------------------------------------------
# 5. scope-resolve
# ----------------------------------------------------------------------

def _expand_unit_legacy(ds, selected: Set[int], include_desc: bool) -> Set[int]:
    if not selected:
        return set()
    if not _table_exists(ds, 'org_unit'):
        return set(selected)
    tc, tp = tenant_condition('org_unit', ds)
    extra = (' AND ' + tc) if tc else ''
    rows = _rows(ds, 'SELECT id, parent_id FROM org_unit WHERE 1=1' + extra, tp, 'org_unit')
    parents = {int(r['id']): (int(r['parent_id']) if r.get('parent_id') is not None else None)
               for r in rows}
    if not include_desc:
        return {v for v in selected if v in parents}
    children: Dict[int, List[int]] = {}
    for node_id, parent in parents.items():
        if parent is not None:
            children.setdefault(parent, []).append(node_id)
    result: Set[int] = set()
    queue = [v for v in selected if v in parents]
    seen: Set[int] = set()
    while queue:
        current = queue.pop(0)
        if current in seen:
            continue
        seen.add(current)
        result.add(current)
        queue.extend(children.get(current, []))
    return result


def _units_by_security_orgs(ds, org_ids: Iterable[int]) -> Set[int]:
    keys = sorted({int(v) for v in org_ids if v is not None})
    if not keys or not _table_exists(ds, 'org_unit'):
        return set()
    clause, params = _in_clause('security_org_id', keys)
    tc, tp = tenant_condition('org_unit', ds)
    extra = (' AND ' + tc) if tc else ''
    rows = _rows(ds, 'SELECT id FROM org_unit WHERE 1=1%s%s' % (clause, extra),
                 params + tp, 'org_unit')
    return {int(r['id']) for r in rows}


def _expand_positions(ds, selected: Set[int], hierarchy_type: str,
                      point: str, include_desc: bool) -> Set[int]:
    if not selected:
        return set()
    edges_table = 'position_hierarchy_edges'
    rows: List[Dict[str, Any]] = []
    if _table_exists(ds, edges_table):
        tc, tp = tenant_condition(edges_table, ds)
        extra = (' AND ' + tc) if tc else ''
        rows = _rows(
            ds,
            'SELECT position_id, reports_to_position_id FROM position_hierarchy_edges '
            'WHERE hierarchy_type_code = ? '
            'AND substr(effective_from, 1, 10) <= ? '
            'AND (effective_to IS NULL OR substr(effective_to, 1, 10) > ?)' + extra,
            [hierarchy_type, point, point] + tp, 'position_hierarchy_edges')
    if not rows and hierarchy_type == 'reports_to' and _table_exists(ds, 'position'):
        tc, tp = tenant_condition('position', ds)
        extra = (' AND ' + tc) if tc else ''
        rows = _rows(
            ds,
            'SELECT id AS position_id, reports_to_position_id FROM position '
            'WHERE reports_to_position_id IS NOT NULL' + extra, tp, 'position')
    if not include_desc:
        return {int(v) for v in selected}
    children: Dict[int, List[int]] = {}
    for row in rows:
        child = row.get('position_id')
        parent = row.get('reports_to_position_id')
        if child is None or parent is None:
            continue
        children.setdefault(int(parent), []).append(int(child))
    result: Set[int] = set()
    queue = [int(v) for v in selected]
    seen: Set[int] = set()
    while queue:
        current = queue.pop(0)
        if current in seen:
            continue
        seen.add(current)
        result.add(current)
        queue.extend(children.get(current, []))
    return result


def _roles_for_scope(ds, org_ids: Set[int], unit_ids: Set[int], point: str) -> Set[int]:
    if not _table_exists(ds, 'org_role_assignments'):
        return set()
    if not org_ids and not unit_ids:
        return set()
    tc, tp = tenant_condition('org_role_assignments', ds)
    extra = (' AND ' + tc) if tc else ''
    conditions = []
    params: List[Any] = []
    if org_ids:
        clause, values = _in_clause('org_id', sorted(org_ids))
        conditions.append("(org_entity = 'org'" + clause + ')')
        params.extend(values)
    if unit_ids:
        clause, values = _in_clause('org_id', sorted(unit_ids))
        conditions.append("(org_entity = 'org_unit'" + clause + ')')
        params.extend(values)
    where = ' AND (' + ' OR '.join(conditions) + ')' if conditions else ''
    rows = _rows(
        ds,
        'SELECT id FROM org_role_assignments WHERE substr(effective_from, 1, 10) <= ? '
        'AND (effective_to IS NULL OR substr(effective_to, 1, 10) > ?)' + where + extra,
        [point, point] + params + tp, 'org_role_assignments')
    return {int(r['id']) for r in rows}


def _adjustments_for_scope(ds, org_ids: Set[int], unit_ids: Set[int]) -> Set[int]:
    if not _table_exists(ds, 'org_adjustment_items'):
        return set()
    if not org_ids and not unit_ids:
        return set()
    tc, tp = tenant_condition('org_adjustment_items', ds)
    extra = (' AND ' + tc) if tc else ''
    conditions = []
    params: List[Any] = []
    if org_ids:
        clause, values = _in_clause('target_id', sorted(org_ids))
        conditions.append("(target_entity = 'org'" + clause + ')')
        params.extend(values)
    if unit_ids:
        clause, values = _in_clause('target_id', sorted(unit_ids))
        conditions.append("(target_entity = 'org_unit'" + clause + ')')
        params.extend(values)
    where = ' AND (' + ' OR '.join(conditions) + ')' if conditions else ''
    rows = _rows(ds, 'SELECT DISTINCT adjustment_id FROM org_adjustment_items WHERE 1=1'
                 + where + extra, params + tp, 'org_adjustment_items')
    return {int(r['adjustment_id']) for r in rows if r.get('adjustment_id') is not None}


def _employees_for_units(ds, unit_ids: Set[int], point: str) -> Set[int]:
    if not _table_exists(ds, 'assignment') or not unit_ids:
        return set()
    cols = _table_columns(ds, 'assignment')
    tc, tp = tenant_condition('assignment', ds)
    extra = (' AND ' + tc) if tc else ''
    clause, params = _in_clause('org_unit_id', sorted(unit_ids))
    if 'effective_start_date' in cols:
        interval = (" AND substr(effective_start_date, 1, 10) <= ? "
                    "AND (effective_end_date IS NULL OR substr(effective_end_date, 1, 10) > ?)")
    else:
        interval = ''
    emp_col = 'employee_id' if 'employee_id' in cols else None
    if emp_col:
        sql = ('SELECT DISTINCT {0} AS employee_id FROM assignment WHERE 1=1{1}{2}{3}'
               .format(emp_col, clause, interval, extra))
        p = params + ([point, point] if interval else []) + tp
        rows = _rows(ds, sql, p, 'assignment')
        return {int(r['employee_id']) for r in rows if r.get('employee_id') is not None}
    if 'employment_id' in cols and _table_exists(ds, 'employment'):
        sql = ('SELECT DISTINCT e.employee_id AS employee_id FROM assignment a '
               'JOIN employment e ON e.id = a.employment_id WHERE 1=1'
               ' AND a.org_unit_id IN (' + ','.join('?' * len(unit_ids)) + ')')
        p = list(params)
        if interval:
            sql += (' AND substr(a.effective_start_date, 1, 10) <= ? '
                    'AND (a.effective_end_date IS NULL OR substr(a.effective_end_date, 1, 10) > ?)')
            p += [point, point]
        rows = _rows(ds, sql, p, 'assignment')
        return {int(r['employee_id']) for r in rows if r.get('employee_id') is not None}
    return set()


@org_structure_bp.route('/org-structure/hierarchy/scope-resolve', methods=['POST'])
@require_permission_any('org:read', 'org_hierarchy:read', 'org_role:read',
                        'position_hierarchy:read', 'org_adjustment:read',
                        'org_unit:read', 'employee:read')
@_handle_errors
def post_scope_resolve():
    ds = _ds()
    body = request.get_json(silent=True) or {}
    view = str(body.get('view') or request.args.get('view') or 'security')
    point = _parse_as_of(body.get('as_of')) or _today()
    selected_raw = body.get('selected_node_ids') or []
    if not isinstance(selected_raw, list):
        selected_raw = _parse_ids(selected_raw)
    selected = {int(v) for v in selected_raw if str(v).lstrip('-').isdigit()}
    include_desc = body.get('include_descendants', True)
    include_desc = _parse_bool(include_desc, True)
    requested = body.get('targets')
    if not isinstance(requested, list) or not requested:
        requested = list(TARGET_KEYS)
    requested = [t for t in requested if t in TARGET_KEYS]

    purpose = _resolve_purpose(view, body.get('purpose'))
    is_position_view = view in POSITION_HIERARCHY_VIEWS or view.startswith('position_')
    is_unit_view = view in ('org_units', 'org_unit', 'org_unit_tree')
    if is_position_view:
        source_mode = _source_mode('management')
    elif is_unit_view:
        source_mode = _source_mode('management')
    else:
        source_mode = _source_mode(purpose)
    if not is_position_view and not is_unit_view and source_mode == 'legacy' and point != _today():
        return error_response(
            '当前层级来源为兼容投影，不支持按历史时点查看（as_of）',
            error_code='as_of_not_supported', status=409)

    if not selected:
        return ok({
            'view': view, 'source_mode': source_mode, 'as_of': point,
            'targets': {key: {'ids': [], 'count': 0, 'truncated': False}
                        for key in requested},
            'empty': True,
        })

    org_ids: Set[int] = set()
    unit_ids: Set[int] = set()
    position_ids: Set[int] = set()

    if is_position_view:
        hierarchy_type = POSITION_HIERARCHY_VIEWS.get(view) or str(
            body.get('hierarchy_type') or 'reports_to')
        position_ids = _expand_positions(ds, selected, hierarchy_type, point, include_desc)
        unit_ids = _units_for_positions(ds, position_ids)
        org_ids = _security_orgs_for_units(ds, unit_ids)
    elif is_unit_view:
        unit_ids = _expand_unit_legacy(ds, selected, include_desc)
        org_ids = _security_orgs_for_units(ds, unit_ids)
    elif source_mode == 'new':
        service = OrgHierarchyService(ds)
        hierarchy_id = _parse_int(body.get('hierarchy_id'))
        definition = (service.get_definition(hierarchy_id) if hierarchy_id is not None
                      else service.get_default_hierarchy(purpose))
        scope_entity = definition.get('scope_entity') or 'org'
        expanded: Set[int] = set()
        for node_id in sorted(selected):
            try:
                descendants = service.descendants(
                    definition['id'], node_id, as_of=point, include_self=include_desc)
            except DomainError:
                descendants = []
            expanded.update(int(v) for v in descendants)
            if not include_desc:
                expanded.add(int(node_id))
        if scope_entity == 'org_unit':
            unit_ids = expanded
            org_ids = _security_orgs_for_units(ds, unit_ids)
        else:
            org_ids = expanded
            unit_ids = _units_by_security_orgs(ds, org_ids)
        position_ids = _positions_for_units(ds, unit_ids)
    else:
        if purpose == 'management':
            unit_ids = _expand_unit_legacy(ds, selected, include_desc)
            org_ids = _security_orgs_for_units(ds, unit_ids)
        else:
            org_ids = set(OrgScopeService(ds).expand_subtree(selected)) if include_desc else set(selected)
            if not include_desc:
                org_ids = {v for v in selected}
            unit_ids = _units_by_security_orgs(ds, org_ids)
        position_ids = _positions_for_units(ds, unit_ids)

    targets: Dict[str, Dict[str, Any]] = {}
    for key in requested:
        if key == 'org':
            ids = sorted(org_ids)
        elif key == 'org_unit':
            ids = sorted(unit_ids)
        elif key == 'position':
            ids = sorted(position_ids)
        elif key == 'employee':
            ids = sorted(_employees_for_units(ds, unit_ids, point))
        elif key == 'org_role_assignment':
            ids = sorted(_roles_for_scope(ds, org_ids, unit_ids, point))
        elif key == 'org_adjustment':
            ids = sorted(_adjustments_for_scope(ds, org_ids, unit_ids))
        else:
            ids = []
        truncated = len(ids) > MAX_TARGET_IDS
        if truncated:
            ids = ids[:MAX_TARGET_IDS]
        targets[key] = {'ids': ids, 'count': len(ids), 'truncated': truncated}
    empty = all(not item['ids'] for item in targets.values())
    return ok({
        'view': view, 'source_mode': source_mode, 'as_of': point,
        'targets': targets, 'empty': empty,
    })


def _positions_for_units(ds, unit_ids: Set[int]) -> Set[int]:
    if not unit_ids or not _table_exists(ds, 'position'):
        return set()
    clause, params = _in_clause('org_unit_id', sorted(unit_ids))
    tc, tp = tenant_condition('position', ds)
    extra = (' AND ' + tc) if tc else ''
    rows = _rows(ds, 'SELECT id FROM position WHERE 1=1%s%s' % (clause, extra),
                 params + tp, 'position')
    return {int(r['id']) for r in rows}


def _units_for_positions(ds, position_ids: Set[int]) -> Set[int]:
    if not position_ids or not _table_exists(ds, 'position'):
        return set()
    clause, params = _in_clause('id', sorted(position_ids))
    tc, tp = tenant_condition('position', ds)
    extra = (' AND ' + tc) if tc else ''
    rows = _rows(ds, 'SELECT org_unit_id FROM position WHERE 1=1%s%s' % (clause, extra),
                 params + tp, 'position')
    return {int(r['org_unit_id']) for r in rows if r.get('org_unit_id') is not None}


def _security_orgs_for_units(ds, unit_ids: Set[int]) -> Set[int]:
    if not unit_ids or not _table_exists(ds, 'org_unit'):
        return set()
    clause, params = _in_clause('id', sorted(unit_ids))
    tc, tp = tenant_condition('org_unit', ds)
    extra = (' AND ' + tc) if tc else ''
    rows = _rows(
        ds, 'SELECT security_org_id FROM org_unit WHERE 1=1%s%s' % (clause, extra),
        params + tp, 'org_unit')
    return {int(r['security_org_id']) for r in rows
            if r.get('security_org_id') is not None}


# ----------------------------------------------------------------------
# 6. 角色分派列表
# ----------------------------------------------------------------------

def _assignee_name(ds, assignee_type: Any, assignee_id: Any) -> Optional[str]:
    if assignee_id is None:
        return None
    try:
        if assignee_type == 'employee' and _table_exists(ds, 'employees'):
            row = _one(ds, 'SELECT name FROM employees WHERE id = ?', [assignee_id], 'employees')
            return row.get('name') if row else None
        if assignee_type == 'user' and _table_exists(ds, 'users'):
            row = _one(ds, 'SELECT display_name, username FROM users WHERE id = ?', [assignee_id], 'users')
            if row:
                return row.get('display_name') or row.get('username')
    except Exception:  # noqa: BLE001
        return None
    return None


@org_structure_bp.route('/org-structure/roles', methods=['GET'])
@require_permission('org_role:read')
@_handle_errors
def list_org_roles():
    ds = _ds()
    if not _table_exists(ds, 'org_role_assignments'):
        return ok({'items': [], 'total': 0})
    page, page_size, offset = _paging()
    point = _parse_as_of(request.args.get('as_of'))
    include_inactive = _parse_bool(request.args.get('include_inactive'), False)
    include_inactive = include_inactive or _parse_bool(request.args.get('include_history'), False)
    status_filter = (request.args.get('status') or '').strip()
    where = ['1=1']
    params: List[Any] = []
    if request.args.get('org_entity'):
        where.append('org_entity = ?')
        params.append(request.args.get('org_entity'))
    if request.args.get('role_code'):
        where.append('role_code = ?')
        params.append(request.args.get('role_code'))
    org_id = _parse_int(request.args.get('org_id'))
    if org_id is not None:
        where.append('org_id = ?')
        params.append(org_id)
    for name, column in (('org_id__in', 'org_id'), ('id__in', 'id')):
        if name in request.args:
            raw = request.args.get(name)
            ids = _parse_ids(raw)
            if not ids:
                return ok({'items': [], 'total': 0})
            clause, values = _in_clause(column, ids)
            where.append(clause.replace(' AND ', '', 1))
            params.extend(values)
    if point:
        where.append("substr(effective_from, 1, 10) <= ?")
        params.append(point)
        where.append("(effective_to IS NULL OR substr(effective_to, 1, 10) > ?)")
        params.append(point)
    if status_filter:
        where.append('status = ?')
        params.append(status_filter)
    elif not include_inactive:
        where.append("status = 'active'")
    tc, tp = tenant_condition('org_role_assignments', ds)
    if tc:
        where.append(tc)
        params.extend(tp)
    where_sql = ' AND '.join(where)
    total = _one(ds, 'SELECT COUNT(*) AS c FROM org_role_assignments WHERE ' + where_sql,
                 params, 'org_role_assignments')['c']
    rows = _rows(
        ds,
        'SELECT * FROM org_role_assignments WHERE ' + where_sql +
        ' ORDER BY effective_from DESC, id DESC LIMIT ? OFFSET ?',
        params + [page_size, offset], 'org_role_assignments')
    org_ids = {row.get('org_id') for row in rows
               if row.get('org_entity') == 'org' and row.get('org_id') is not None}
    unit_ids = {row.get('org_id') for row in rows
                if row.get('org_entity') == 'org_unit' and row.get('org_id') is not None}
    org_map = _org_display(ds, org_ids)
    unit_map = _org_unit_display(ds, unit_ids)
    items = []
    for row in rows:
        entity_type = row.get('org_entity')
        entity_id = row.get('org_id')
        entity_row: Dict[str, Any] = {}
        if entity_type == 'org' and entity_id is not None:
            entity_row = org_map.get(int(entity_id)) or {}
        elif entity_type == 'org_unit' and entity_id is not None:
            entity_row = unit_map.get(int(entity_id)) or {}
        items.append({
            'id': row.get('id'),
            'org_entity': entity_type,
            'org_id': entity_id,
            'org_name': entity_row.get('name'),
            'org_code': entity_row.get('code'),
            'role_code': row.get('role_code'),
            'assignee_type': row.get('assignee_type'),
            'assignee_id': row.get('assignee_id'),
            'assignee_name': _assignee_name(ds, row.get('assignee_type'), row.get('assignee_id')),
            'is_primary': bool(row.get('is_primary')),
            'effective_from': row.get('effective_from'),
            'effective_to': row.get('effective_to'),
            'status': row.get('status'),
        })
    return ok({'items': items, 'total': total, 'page': page, 'page_size': page_size})


# ----------------------------------------------------------------------
# 7. 岗位汇报线树
# ----------------------------------------------------------------------

@org_structure_bp.route('/org-structure/position-tree', methods=['GET'])
@require_permission('position_hierarchy:read')
@_handle_errors
def get_position_tree():
    ds = _ds()
    hierarchy_type = request.args.get('hierarchy_type') or 'reports_to'
    point = _parse_as_of(request.args.get('as_of')) or _today()
    root_id = _parse_int(request.args.get('position_id'))
    depth_limit = _parse_int(request.args.get('depth'))
    search = (request.args.get('search') or '').strip().lower()
    if not _table_exists(ds, 'position'):
        return ok({'hierarchy_type': hierarchy_type, 'as_of': point,
                   'nodes': [], 'total': 0})
    tc, tp = tenant_condition('position', ds)
    extra = (' AND ' + tc) if tc else ''
    positions = _rows(ds, 'SELECT * FROM position WHERE 1=1' + extra + ' ORDER BY id', tp, 'position')
    by_id = {int(row['id']): row for row in positions}
    edge_rows: List[Dict[str, Any]] = []
    if _table_exists(ds, 'position_hierarchy_edges'):
        etc, etp = tenant_condition('position_hierarchy_edges', ds)
        eextra = (' AND ' + etc) if etc else ''
        edge_rows = _rows(
            ds,
            'SELECT * FROM position_hierarchy_edges WHERE hierarchy_type_code = ? '
            'AND substr(effective_from, 1, 10) <= ? '
            'AND (effective_to IS NULL OR substr(effective_to, 1, 10) > ?)' + eextra,
            [hierarchy_type, point, point] + etp, 'position_hierarchy_edges')
    parent_map: Dict[int, Optional[int]] = {}
    edge_meta: Dict[int, Dict[str, Any]] = {}
    for row in edge_rows:
        child = row.get('position_id')
        if child is None:
            continue
        parent_map[int(child)] = (int(row.get('reports_to_position_id'))
                                  if row.get('reports_to_position_id') is not None else None)
        edge_meta[int(child)] = row
    if not edge_rows and hierarchy_type == 'reports_to':
        for pos_id, row in by_id.items():
            parent = row.get('reports_to_position_id')
            if parent is not None:
                parent_map[pos_id] = int(parent)
    children: Dict[int, List[int]] = {}
    for pos_id in by_id:
        parent = parent_map.get(pos_id)
        if parent is not None and parent in by_id:
            children.setdefault(parent, []).append(pos_id)
    roots = [pos_id for pos_id in by_id if parent_map.get(pos_id) not in by_id]
    ordered = roots
    if root_id is not None:
        if root_id not in by_id:
            return ok({'hierarchy_type': hierarchy_type, 'as_of': point,
                       'nodes': [], 'total': 0})
        ordered = [root_id]
    result_ids: List[int] = []
    queue = [(root, 0) for root in ordered]
    seen: Set[int] = set()
    while queue:
        current, level = queue.pop(0)
        if current in seen:
            continue
        seen.add(current)
        result_ids.append(current)
        if depth_limit is None or level < depth_limit:
            for child in sorted(children.get(current, [])):
                queue.append((child, level + 1))
    incumbent_map = _position_incumbent_counts(ds, result_ids, point)
    nodes = []
    for pos_id in result_ids:
        pos = by_id[pos_id]
        title = pos.get('title') or ''
        code = pos.get('code') or ''
        if search and search not in str(title).lower() and search not in str(code).lower():
            continue
        edge = edge_meta.get(pos_id) or {}
        parent = parent_map.get(pos_id)
        nodes.append({
            'id': pos_id,
            'position_id': pos_id,
            'code': code,
            'title': title,
            'parent_position_id': parent,
            'org_unit_id': pos.get('org_unit_id'),
            'hire_status': pos.get('hiring_status'),
            'hiring_status': pos.get('hiring_status'),
            'status': pos.get('status'),
            'incumbent_count': incumbent_map.get(pos_id, 0),
            'effective_from': edge.get('effective_from'),
            'effective_to': edge.get('effective_to'),
            'child_count': len(children.get(pos_id, [])),
        })
    return ok({'hierarchy_type': hierarchy_type, 'as_of': point,
               'nodes': nodes, 'total': len(nodes)})


def _position_incumbent_counts(ds, position_ids: Sequence[int], point: str) -> Dict[int, int]:
    if not position_ids or not _table_exists(ds, 'assignment'):
        return {}
    cols = _table_columns(ds, 'assignment')
    clause, params = _in_clause('position_id', position_ids)
    extra_sql = ''
    p: List[Any] = list(params)
    if 'effective_start_date' in cols:
        extra_sql += (" AND substr(effective_start_date, 1, 10) <= ? "
                      "AND (effective_end_date IS NULL OR substr(effective_end_date, 1, 10) > ?)")
        p += [point, point]
    if 'status' in cols:
        extra_sql += " AND status = 'active'"
    tc, tp = tenant_condition('assignment', ds)
    if tc:
        extra_sql += ' AND ' + tc
        p += tp
    rows = _rows(
        ds,
        'SELECT position_id, COUNT(*) AS c FROM assignment WHERE 1=1' + clause + extra_sql +
        ' GROUP BY position_id', p, 'assignment')
    return {int(r['position_id']): int(r['c']) for r in rows if r.get('position_id') is not None}


# ----------------------------------------------------------------------
# 8. 人事组织树
# ----------------------------------------------------------------------

@org_structure_bp.route('/org-structure/org-units/tree', methods=['GET'])
@require_permission('org_unit:read')
@_handle_errors
def get_org_units_tree():
    ds = _ds()
    point = _parse_as_of(request.args.get('as_of'))
    as_of_effective = point or _today()
    include_inactive = _parse_bool(request.args.get('include_inactive'), False)
    security_org_id = _parse_int(request.args.get('security_org_id'))
    search = request.args.get('search')
    if not _table_exists(ds, 'org_unit'):
        return ok({'nodes': [], 'total': 0, 'as_of': as_of_effective})
    tc, tp = tenant_condition('org_unit', ds)
    where = ['1=1']
    params: List[Any] = []
    if security_org_id is not None:
        where.append('security_org_id = ?')
        params.append(security_org_id)
    if not include_inactive:
        where.append("status = 'active'")
    if tc:
        where.append(tc)
        params.extend(tp)
    rows = _rows(ds, 'SELECT * FROM org_unit WHERE ' + ' AND '.join(where) + ' ORDER BY id',
                 params, 'org_unit')
    known = {int(row['id']) for row in rows}
    child_counts: Dict[int, int] = {}
    for row in rows:
        parent = row.get('parent_id')
        if parent is not None and int(parent) in known:
            child_counts[int(parent)] = child_counts.get(int(parent), 0) + 1
    keyword = (search or '').strip().lower()
    historical = bool(point and point != _today())
    nodes = []
    for row in rows:
        code = str(row.get('code') or '')
        name = str(row.get('name') or '')
        if keyword and keyword not in code.lower() and keyword not in name.lower():
            continue
        node = {
            'id': int(row['id']),
            'parent_id': row.get('parent_id'),
            'code': code,
            'name': name,
            'org_type': row.get('org_type'),
            'status': row.get('status'),
            'security_org_id': row.get('security_org_id'),
            # 历史时点不得以 manager_employee_id 投影冒充历史负责人
            'manager_employee_id': None if historical else row.get('manager_employee_id'),
            'child_count': child_counts.get(int(row['id']), 0),
        }
        nodes.append(node)
    return ok({'nodes': nodes, 'total': len(nodes), 'as_of': as_of_effective})


# ----------------------------------------------------------------------
# 9. 岗位列表
# ----------------------------------------------------------------------

@org_structure_bp.route('/org-structure/positions', methods=['GET'])
@require_permission_any('position_hierarchy:read', 'position:read')
@_handle_errors
def list_positions():
    ds = _ds()
    if not _table_exists(ds, 'position'):
        return ok({'items': [], 'total': 0})
    page, page_size, offset = _paging()
    point = _parse_as_of(request.args.get('as_of')) or _today()
    where = ['1=1']
    params: List[Any] = []
    if 'id__in' in request.args:
        ids = _parse_ids(request.args.get('id__in'))
        if not ids:
            return ok({'items': [], 'total': 0})
        clause, values = _in_clause('id', ids)
        where.append(clause.replace(' AND ', '', 1))
        params.extend(values)
    unit_filter_ids: List[int] = []
    security_org_id = _parse_int(request.args.get('security_org_id'))
    if security_org_id is not None:
        unit_filter_ids = sorted(_units_by_security_orgs(ds, {security_org_id}))
        if not unit_filter_ids:
            return ok({'items': [], 'total': 0})
    for name, column in (('org_unit_id__in', 'org_unit_id'),
                         ('org_unit_ids', 'org_unit_id')):
        if name in request.args:
            ids = _parse_ids(request.args.get(name))
            if not ids:
                return ok({'items': [], 'total': 0})
            unit_filter_ids = ids
            break
    if unit_filter_ids:
        clause, values = _in_clause('org_unit_id', unit_filter_ids)
        where.append(clause.replace(' AND ', '', 1))
        params.extend(values)
    if request.args.get('status'):
        where.append('status = ?')
        params.append(request.args.get('status'))
    if request.args.get('hiring_status'):
        where.append('hiring_status = ?')
        params.append(request.args.get('hiring_status'))
    tc, tp = tenant_condition('position', ds)
    if tc:
        where.append(tc)
        params.extend(tp)
    where_sql = ' AND '.join(where)
    total = _one(ds, 'SELECT COUNT(*) AS c FROM position WHERE ' + where_sql, params,
                 'position')['c']
    rows = _rows(
        ds,
        'SELECT * FROM position WHERE ' + where_sql + ' ORDER BY id LIMIT ? OFFSET ?',
        params + [page_size, offset], 'position')
    unit_ids = {row.get('org_unit_id') for row in rows if row.get('org_unit_id') is not None}
    units = _org_unit_display(ds, unit_ids)
    headcount_map = _position_incumbent_counts(ds, [row['id'] for row in rows], point)
    items = []
    for row in rows:
        unit = units.get(int(row.get('org_unit_id') or 0)) or {}
        headcount = headcount_map.get(int(row['id']), 0)
        vacancy_count = 1 if row.get('status') == 'active' and headcount == 0 else 0
        items.append({
            'id': row.get('id'),
            'code': row.get('code'),
            'title': row.get('title'),
            'org_unit_id': row.get('org_unit_id'),
            'org_unit_name': unit.get('name'),
            'reports_to_position_id': row.get('reports_to_position_id'),
            'hiring_status': row.get('hiring_status'),
            'status': row.get('status'),
            'fte_capacity': row.get('fte_capacity'),
            'headcount_limit': row.get('headcount_limit'),
            'headcount': headcount,
            'vacancy_count': vacancy_count,
        })
    return ok({'items': items, 'total': total, 'page': page, 'page_size': page_size})


# ----------------------------------------------------------------------
# 10. 人员/任职列表
# ----------------------------------------------------------------------

@org_structure_bp.route('/org-structure/employees', methods=['GET'])
@require_permission_any('employee:read', 'assignment:read')
@_handle_errors
def list_employees():
    ds = _ds()
    if not _table_exists(ds, 'assignment'):
        return ok({'items': [], 'total': 0})
    page, page_size, offset = _paging()
    point = _parse_as_of(request.args.get('as_of')) or _today()
    cols = _table_columns(ds, 'assignment')
    where = ['1=1']
    params: List[Any] = []
    security_org_id = _parse_int(request.args.get('security_org_id'))
    if security_org_id is not None:
        units = sorted(_units_by_security_orgs(ds, {security_org_id}))
        if not units:
            return ok({'items': [], 'total': 0})
        clause, values = _in_clause('a.org_unit_id', units)
        where.append(clause.replace(' AND ', '', 1))
        params.extend(values)
    if 'employee_id__in' in request.args or 'id__in' in request.args:
        raw = request.args.get('employee_id__in', request.args.get('id__in'))
        emp_ids = _parse_ids(raw)
        if not emp_ids:
            return ok({'items': [], 'total': 0})
        if 'employee_id' in cols:
            clause, values = _in_clause('a.employee_id', emp_ids)
            where.append(clause.replace(' AND ', '', 1))
            params.extend(values)
        elif _table_exists(ds, 'employment'):
            clause, values = _in_clause('e.employee_id', emp_ids)
            where.append(clause.replace(' AND ', '', 1))
            params.extend(values)
    for name, column in (('org_unit_id__in', 'a.org_unit_id'),
                         ('org_unit_ids', 'a.org_unit_id')):
        if name in request.args:
            ids = _parse_ids(request.args.get(name))
            if not ids:
                return ok({'items': [], 'total': 0})
            clause, values = _in_clause(column, ids)
            where.append(clause.replace(' AND ', '', 1))
            params.extend(values)
            break
    if request.args.get('position_ids'):
        ids = _parse_ids(request.args.get('position_ids'))
        if not ids:
            return ok({'items': [], 'total': 0})
        clause, values = _in_clause('a.position_id', ids)
        where.append(clause.replace(' AND ', '', 1))
        params.extend(values)
    if 'is_primary' in request.args:
        where.append('a.is_primary = ?')
        params.append(1 if _parse_bool(request.args.get('is_primary')) else 0)
    if 'effective_start_date' in cols:
        where.append('substr(a.effective_start_date, 1, 10) <= ?')
        params.append(point)
        if 'effective_end_date' in cols:
            where.append('(a.effective_end_date IS NULL OR substr(a.effective_end_date, 1, 10) > ?)')
            params.append(point)
    if 'status' in cols:
        where.append("a.status = 'active'")
    tc, tp = tenant_condition('assignment', ds, column_prefix='a.')
    if tc:
        where.append(tc)
        params.extend(tp)

    uses_employment_join = bool(
        'employment_id' in cols and _table_exists(ds, 'employment')
        and _table_exists(ds, 'employees'))
    if uses_employment_join:
        join_emp = ('JOIN employment e ON e.id = a.employment_id '
                    'JOIN employees emp ON emp.id = e.employee_id')
        emp_expr = 'e.employee_id'
    elif 'employee_id' in cols and _table_exists(ds, 'employees'):
        join_emp = 'LEFT JOIN employees emp ON emp.id = a.employee_id'
        emp_expr = 'a.employee_id'
    else:
        return ok({'items': [], 'total': 0})
    where_sql = ' AND '.join(where)
    total = _one(
        ds,
        'SELECT COUNT(*) AS c FROM assignment a ' + join_emp + ' WHERE ' + where_sql,
        params, 'assignment')['c']
    rows = _rows(
        ds,
        'SELECT a.*, emp.code AS emp_no, emp.name AS emp_name, '
        + emp_expr + ' AS resolved_employee_id '
        'FROM assignment a ' + join_emp + ' WHERE ' + where_sql +
        ' ORDER BY a.id LIMIT ? OFFSET ?',
        params + [page_size, offset], 'assignment')
    unit_ids = {row.get('org_unit_id') for row in rows if row.get('org_unit_id') is not None}
    units = _org_unit_display(ds, unit_ids)
    pos_ids = {row.get('position_id') for row in rows if row.get('position_id') is not None}
    positions = _entity_rows_by_ids(ds, 'position', pos_ids)
    items = []
    for row in rows:
        unit = units.get(int(row.get('org_unit_id') or 0)) or {}
        pos = positions.get(int(row.get('position_id') or 0)) or {}
        emp_id = row.get('resolved_employee_id')
        if emp_id is None and row.get('employee_id') is not None:
            emp_id = row.get('employee_id')
        items.append({
            'id': row.get('id'),
            'employee_id': emp_id,
            'employee_no': row.get('emp_no'),
            'name': row.get('emp_name'),
            'org_unit_id': row.get('org_unit_id'),
            'org_unit_name': unit.get('name'),
            'position_id': row.get('position_id'),
            'position_title': pos.get('title'),
            'assignment_type': row.get('assignment_type'),
            'is_primary': bool(row.get('is_primary')),
            'status': row.get('status'),
            'effective_from': row.get('effective_start_date'),
            'effective_to': row.get('effective_end_date'),
        })
    return ok({'items': items, 'total': total, 'page': page, 'page_size': page_size})


# ----------------------------------------------------------------------
# 11. 调整单列表
# ----------------------------------------------------------------------

@org_structure_bp.route('/org-structure/adjustments', methods=['GET'])
@require_permission('org_adjustment:read')
@_handle_errors
def list_adjustments():
    ds = _ds()
    page, page_size, _offset = _paging()
    status = request.args.get('status') or None
    scope_entities = request.args.get('scope_entity') or request.args.get('scope_entities') or None
    service = OrgAdjustmentService(ds)
    rows = service.list_adjustments(status=status, scope_entities=scope_entities, limit=5000)

    provided_ids = False
    ids: List[int] = []
    for name in ('id__in', 'org_id', 'org_ids'):
        if name in request.args:
            if name in ('org_id', 'org_ids'):
                org_ids = _parse_ids(request.args.get(name))
                if org_ids:
                    scope_adjustment_ids = _adjustments_for_scope(ds, set(org_ids), set())
                    provided_ids = True
                    ids = sorted(scope_adjustment_ids)
                else:
                    return ok({'items': [], 'total': 0})
            else:
                ids = _parse_ids(request.args.get(name))
                provided_ids = True
            break
    effective_from = request.args.get('effective_from')
    effective_to = request.args.get('effective_to')
    point = _parse_as_of(request.args.get('as_of'))
    filtered = []
    for row in rows:
        if provided_ids and row.get('id') not in ids:
            continue
        eff = str(row.get('effective_date') or '')[:10]
        if effective_from and eff < effective_from[:10]:
            continue
        if effective_to and eff > effective_to[:10]:
            continue
        if point and eff > point:
            continue
        filtered.append({
            'id': row.get('id'),
            'adjustment_no': row.get('adjustment_no'),
            'title': row.get('title'),
            'effective_date': row.get('effective_date'),
            'status': row.get('status'),
            'scope_entities': row.get('scope_entities'),
            'retry_count': row.get('retry_count'),
            'last_error': row.get('last_error'),
            'submitted_at': row.get('submitted_at'),
            'approved_at': row.get('approved_at'),
            'created_at': row.get('created_at'),
        })
    total = len(filtered)
    return ok({'items': _paginate(filtered, page, page_size), 'total': total,
               'page': page, 'page_size': page_size})


@org_structure_bp.route('/org-structure/runtime-config', methods=['GET'])
@require_permission('org:read')
@_handle_errors
def get_runtime_config():
    """[OM-UI-P3 2026-12-19] 前端只读开关/来源模式（供声明式只读绑定与提示）。"""
    return ok({
        'adjustment_enforced': org_adjustment_scope.is_enforced(),
        'adjustment_read_only': org_adjustment_scope.is_read_only(),
        'source_modes': {
            'security': _source_mode('security'),
            'management': _source_mode('management'),
        },
    })


# ----------------------------------------------------------------------
# 12. 组织实体版本历史
# ----------------------------------------------------------------------

@org_structure_bp.route('/org-structure/entity-versions', methods=['GET'])
@require_permission('org:read')
@_handle_errors
def list_entity_versions():
    ds = _ds()
    entity_type = request.args.get('entity_type') or ''
    entity_id = _parse_int(request.args.get('entity_id'))
    if not entity_type or entity_id is None:
        return error_response('entity_type/entity_id 必填', error_code='data_invalid', status=400)
    point = _parse_as_of(request.args.get('as_of'))
    service = OrgAdjustmentService(ds)
    rows = service.list_versions(entity_type, entity_id)
    items = []
    for row in rows:
        if point and not _covering(point, row.get('effective_from'), row.get('effective_to')):
            continue
        snapshot = row.get('snapshot_json') or row.get('snapshot')
        if isinstance(snapshot, str) and snapshot.strip():
            try:
                snapshot = json.loads(snapshot)
            except (TypeError, ValueError):
                pass
        items.append({
            'entity_type': row.get('org_entity') or row.get('entity_type') or entity_type,
            'entity_id': row.get('org_id') if row.get('org_id') is not None else entity_id,
            'version_no': row.get('version_no'),
            'effective_from': row.get('effective_from'),
            'effective_to': row.get('effective_to'),
            'snapshot': snapshot,
            'change_reason': row.get('change_reason'),
            'adjustment_id': row.get('adjustment_id'),
        })
    return ok({'items': items, 'total': len(items)})


# ----------------------------------------------------------------------
# 13. 组织详情头部聚合
# ----------------------------------------------------------------------

@org_structure_bp.route('/org-structure/orgs/<int:org_id>/summary', methods=['GET'])
@require_permission('org:read')
@_handle_errors
def get_org_summary(org_id: int):
    ds = _ds()
    point = _parse_as_of(request.args.get('as_of')) or _today()
    if not _table_exists(ds, 'orgs'):
        return error_response('组织不存在', error_code='NOT_FOUND', status=404)
    tc, tp = tenant_condition('orgs', ds)
    extra = (' AND ' + tc) if tc else ''
    org = _one(ds, 'SELECT * FROM orgs WHERE id = ?' + extra, [org_id] + tp, 'orgs')
    if not org:
        return error_response('组织不存在', error_code='NOT_FOUND', status=404)

    unit_ids: Set[int] = set()
    if _table_exists(ds, 'org_unit'):
        utc, utp = tenant_condition('org_unit', ds)
        uextra = (' AND ' + utc) if utc else ''
        rows = _rows(ds, 'SELECT id FROM org_unit WHERE security_org_id = ?' + uextra,
                     [org_id] + utp, 'org_unit')
        unit_ids = {int(r['id']) for r in rows}
    position_ids = _positions_for_units(ds, unit_ids)
    incumbent_map = _position_incumbent_counts(ds, sorted(position_ids), point)
    incumbent_count = sum(incumbent_map.values())
    open_position_count = 0
    if position_ids and _table_exists(ds, 'position'):
        p_extra = ''
        ptp: List[Any] = []
        ptc, ptp = tenant_condition('position', ds)
        if ptc:
            p_extra = ' AND ' + ptc
        clause, pparams = _in_clause('id', sorted(position_ids))
        rows = _rows(
            ds,
            'SELECT id FROM position WHERE 1=1%s%s AND status = \'active\''
            % (clause, p_extra), pparams + ptp, 'position')
        for row in rows:
            if incumbent_map.get(int(row['id']), 0) == 0:
                open_position_count += 1

    primary_manager = None
    try:
        manager = OrgRoleService(ds).primary_manager('org', org_id, as_of=point)
        if manager:
            primary_manager = {
                'id': manager.get('id'),
                'role_code': manager.get('role_code'),
                'assignee_type': manager.get('assignee_type'),
                'assignee_id': manager.get('assignee_id'),
                'assignee_name': _assignee_name(
                    ds, manager.get('assignee_type'), manager.get('assignee_id')),
                'is_primary': bool(manager.get('is_primary')),
                'effective_from': manager.get('effective_from'),
                'effective_to': manager.get('effective_to'),
            }
    except Exception:  # noqa: BLE001
        primary_manager = None

    mode = _source_mode('security')
    hierarchy = {'purpose': 'security', 'source_mode': mode, 'as_of': point}
    h_service = None
    if mode == 'new':
        try:
            h_service = OrgHierarchyService(ds)
            definition = h_service.get_default_hierarchy('security')
            version = org_hierarchy_scope.find_published_version(ds, definition['id'], point)
            hierarchy.update({
                'id': definition.get('id'), 'code': definition.get('code'),
                'name': definition.get('name'), 'version_id': version.get('id'),
                'version_no': version.get('version_no'),
                'effective_from': version.get('effective_from'),
            })
        except Exception:  # noqa: BLE001
            hierarchy['version_id'] = None

    def _parent_of(purpose: str) -> Optional[int]:
        if _source_mode(purpose) == 'new':
            try:
                service = h_service or OrgHierarchyService(ds)
                definition = service.get_default_hierarchy(purpose)
                chain = service.ancestors(definition['id'], org_id, as_of=point, include_self=False)
                return int(chain[-1]) if chain else None
            except Exception:  # noqa: BLE001
                return None
        parent = org.get('parent_id')
        return int(parent) if parent is not None else None

    parent_id = int(org['parent_id']) if org.get('parent_id') is not None else None
    security_parent_id = _parent_of('security')
    management_parent_id = _parent_of('management')
    name_ids = {v for v in (parent_id, security_parent_id, management_parent_id) if v is not None}
    parent_map = _org_display(ds, name_ids) if name_ids else {}

    def _name_of(value: Optional[int]) -> Optional[str]:
        if value is None:
            return None
        return (parent_map.get(int(value)) or {}).get('name')

    return ok({
        'org_unit_count': len(unit_ids),
        'position_count': len(position_ids),
        'incumbent_count': incumbent_count,
        'open_position_count': open_position_count,
        'primary_manager': primary_manager,
        'primary_manager_name': ((primary_manager or {}).get('assignee_name')),
        'primary_manager_role_code': ((primary_manager or {}).get('role_code')),
        'parent_id': parent_id,
        'parent_name': _name_of(parent_id),
        'security_parent_id': security_parent_id,
        'security_parent_name': _name_of(security_parent_id),
        'management_parent_id': management_parent_id,
        'management_parent_name': _name_of(management_parent_id),
        'hierarchy': hierarchy,
        'as_of': point,
        'source_mode': mode,
    })


# ----------------------------------------------------------------------
# 15. 组织列表（薄读 facade）
# ----------------------------------------------------------------------

@org_structure_bp.route('/org-structure/orgs', methods=['GET'])
@require_permission('org:read')
@_handle_errors
def list_orgs():
    ds = _ds()
    if not _table_exists(ds, 'orgs'):
        return ok({'items': [], 'total': 0})
    page, page_size, offset = _paging()
    point = _parse_as_of(request.args.get('as_of'))
    effective_point = point or _today()
    historical = bool(point and point != _today())
    where = ['1=1']
    params: List[Any] = []
    provided, ids = _id_filter_from_args(('id__in', 'org_ids'))
    if provided:
        if not ids:
            return ok({'items': [], 'total': 0})
        clause, values = _in_clause('id', ids)
        where.append(clause.replace(' AND ', '', 1))
        params.extend(values)
    for name in ('org_kind', 'org_subtype', 'status'):
        if request.args.get(name):
            where.append('%s = ?' % name)
            params.append(request.args.get(name))
    search = (request.args.get('search') or '').strip()
    if search:
        where.append('(code LIKE ? OR name LIKE ?)')
        params.extend(['%' + search + '%', '%' + search + '%'])
    tc, tp = tenant_condition('orgs', ds)
    if tc:
        where.append(tc)
        params.extend(tp)
    where_sql = ' AND '.join(where)
    total = _one(ds, 'SELECT COUNT(*) AS c FROM orgs WHERE ' + where_sql, params, 'orgs')['c']
    rows = _rows(
        ds,
        'SELECT * FROM orgs WHERE ' + where_sql + ' ORDER BY id LIMIT ? OFFSET ?',
        params + [page_size, offset], 'orgs')
    role_service = OrgRoleService(ds)
    member_service = OrgService(ds)
    version_service = OrgAdjustmentService(ds)
    items = []
    for row in rows:
        org_id = int(row['id'])
        current = dict(row)
        if historical:
            try:
                version = version_service.get_version_as_of('org', org_id, effective_point)
                snapshot = version.get('snapshot_json') or version.get('snapshot')
                if isinstance(snapshot, str) and snapshot.strip():
                    snapshot = json.loads(snapshot)
                if isinstance(snapshot, dict):
                    for key in ('code', 'name', 'org_kind', 'org_subtype',
                                'org_type', 'parent_id', 'status'):
                        if key in snapshot:
                            current[key] = snapshot[key]
            except Exception:  # noqa: BLE001
                pass
        member_count = 0
        try:
            member_count = len(member_service.get_org_members(org_id))
        except Exception:  # noqa: BLE001
            member_count = 0
        primary_manager = None
        try:
            manager = role_service.primary_manager('org', org_id, as_of=effective_point)
            if manager:
                primary_manager = {
                    'id': manager.get('id'),
                    'role_code': manager.get('role_code'),
                    'assignee_type': manager.get('assignee_type'),
                    'assignee_id': manager.get('assignee_id'),
                    'is_primary': bool(manager.get('is_primary')),
                    'effective_from': manager.get('effective_from'),
                    'effective_to': manager.get('effective_to'),
                }
        except Exception:  # noqa: BLE001
            primary_manager = None
        items.append({
            'id': org_id,
            'code': current.get('code'),
            'name': current.get('name'),
            'org_kind': current.get('org_kind'),
            'org_subtype': current.get('org_subtype'),
            'org_type': current.get('org_type'),
            'parent_id': current.get('parent_id'),
            'status': current.get('status'),
            'member_count': member_count,
            'primary_manager': primary_manager,
            'updated_at': current.get('updated_at'),
        })
    return ok({'items': items, 'total': total, 'page': page, 'page_size': page_size})


# ----------------------------------------------------------------------
# 16. 人事组织列表（薄读 facade）
# ----------------------------------------------------------------------

@org_structure_bp.route('/org-structure/org-units', methods=['GET'])
@require_permission('org_unit:read')
@_handle_errors
def list_org_units():
    ds = _ds()
    if not _table_exists(ds, 'org_unit'):
        return ok({'items': [], 'total': 0})
    page, page_size, offset = _paging()
    point = _parse_as_of(request.args.get('as_of'))
    effective_point = point or _today()
    historical = bool(point and point != _today())
    where = ['1=1']
    params: List[Any] = []
    provided, ids = _id_filter_from_args(('id__in', 'org_unit_ids'))
    if provided:
        if not ids:
            return ok({'items': [], 'total': 0})
        clause, values = _in_clause('id', ids)
        where.append(clause.replace(' AND ', '', 1))
        params.extend(values)
    if request.args.get('status'):
        where.append('status = ?')
        params.append(request.args.get('status'))
    search = (request.args.get('search') or '').strip()
    if search:
        where.append('(code LIKE ? OR name LIKE ?)')
        params.extend(['%' + search + '%', '%' + search + '%'])
    tc, tp = tenant_condition('org_unit', ds)
    if tc:
        where.append(tc)
        params.extend(tp)
    where_sql = ' AND '.join(where)
    total = _one(ds, 'SELECT COUNT(*) AS c FROM org_unit WHERE ' + where_sql, params,
                 'org_unit')['c']
    rows = _rows(
        ds,
        'SELECT * FROM org_unit WHERE ' + where_sql + ' ORDER BY id LIMIT ? OFFSET ?',
        params + [page_size, offset], 'org_unit')
    role_service = OrgRoleService(ds)
    items = []
    for row in rows:
        unit_id = int(row['id'])
        current = dict(row)
        if historical:
            try:
                version = OrgAdjustmentService(ds).get_version_as_of(
                    'org_unit', unit_id, effective_point)
                snapshot = version.get('snapshot_json') or version.get('snapshot')
                if isinstance(snapshot, str) and snapshot.strip():
                    snapshot = json.loads(snapshot)
                if isinstance(snapshot, dict):
                    for key in ('code', 'name', 'org_subtype', 'org_type',
                                'parent_id', 'status', 'security_org_id'):
                        if key in snapshot:
                            current[key] = snapshot[key]
            except Exception:  # noqa: BLE001
                pass
        primary_manager = None
        try:
            manager = role_service.primary_manager(
                'org_unit', unit_id, as_of=effective_point)
            if manager:
                primary_manager = {
                    'id': manager.get('id'),
                    'role_code': manager.get('role_code'),
                    'assignee_type': manager.get('assignee_type'),
                    'assignee_id': manager.get('assignee_id'),
                    'is_primary': bool(manager.get('is_primary')),
                    'effective_from': manager.get('effective_from'),
                    'effective_to': manager.get('effective_to'),
                }
        except Exception:  # noqa: BLE001
            primary_manager = None
        items.append({
            'id': unit_id,
            'code': current.get('code'),
            'name': current.get('name'),
            'org_subtype': current.get('org_subtype'),
            'parent_id': current.get('parent_id'),
            'status': current.get('status'),
            'security_org_id': current.get('security_org_id'),
            'primary_manager': primary_manager,
            'updated_at': current.get('updated_at'),
        })
    return ok({'items': items, 'total': total, 'page': page, 'page_size': page_size})
