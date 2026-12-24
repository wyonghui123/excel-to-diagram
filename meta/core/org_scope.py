# -*- coding: utf-8 -*-
"""[PLAT 2026-12-05] 组织作用域查询（从 OrgService 下沉到技术平台层）。

权限 / 菜单 / 认证（L0）需要"用户有效组织集合"与"组织子树用户"，
在此统一实现，避免 L0 反向依赖 L1 的 OrgService。

OrgService 的同名方法保留为薄委托，查询口径与返回结构不变。

[P5 2026-12-12] 组织职能判定与法人上溯一并下沉（原实现散落在
`services/org_service.find_ancestor_org` + 4 处自建 `_org_has_function`）：
`find_ancestor_org` 上溯算法、`has_org_function` 职能判定、`legal_entity_of`
法人上溯的唯一实现都在本模块，`services` 只允许委托，不允许各写一份。
"""
import logging
from typing import Any, Callable, Dict, List, Optional

from meta.core.org_function import LEGAL_ENTITY
from meta.core.tenancy import is_tenant_scoped
from meta.core.tenant_sql_guard import tenant_condition

logger = logging.getLogger(__name__)

_ORG_TABLE = 'orgs'
_MEMBER_TABLE = 'org_members'

#: `org_functions` 未在元模型声明（T0 实测 `get_table_name('org_function')`
#: 返回 None），按 table_const 例外条款回退字面量，P6 补 YAML 后自动切换。
_ORG_FUNCTION_TABLE_FALLBACK = 'org_functions'


def _rows_to_dicts(cursor) -> List[Dict[str, Any]]:
    columns = [desc[0] for desc in cursor.description] if cursor.description else []
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _fetch_org(ds: Any, org_id: int) -> Optional[Dict[str, Any]]:
    _tc, _tp = tenant_condition(_ORG_TABLE, ds)
    cursor = ds.execute(
        f"SELECT * FROM orgs WHERE id = ?{(' AND ' + _tc) if _tc else ''}",
        [org_id, *_tp],
    )
    rows = _rows_to_dicts(cursor)
    return rows[0] if rows else None


def ancestor_org_ids(ds: Any, org_id: int) -> List[int]:
    """获取所有祖先组织 ID（含环路保护）。

    [OD-P2 2026-12-18] security purpose 切换新层级后委托闭包查询（禁止新增递归 SQL）。
    """
    from meta.core import org_hierarchy_scope
    if org_hierarchy_scope.is_new_source('security'):
        # 与新闭包结果保持一致，同时维持旧契约「父 -> 根」顺序
        return list(reversed(org_hierarchy_scope.security_ancestors(
            ds, org_id, include_self=False)))
    ancestors: List[int] = []
    visited = set()
    current_id = org_id
    while current_id is not None:
        if current_id in visited:
            break
        visited.add(current_id)
        group = _fetch_org(ds, current_id)
        if not group:
            break
        parent_id = group.get('parent_id')
        if parent_id is None:
            break
        ancestors.append(parent_id)
        current_id = parent_id
    return ancestors


def child_org_ids(ds: Any, org_id: int) -> List[int]:
    _tc, _tp = tenant_condition(_ORG_TABLE, ds)
    cursor = ds.execute(
        f"SELECT * FROM orgs WHERE parent_id = ?{(' AND ' + _tc) if _tc else ''} ORDER BY name",
        [org_id, *_tp],
    )
    return [row['id'] for row in _rows_to_dicts(cursor)]


def descendant_org_ids(ds: Any, org_id: int) -> List[int]:
    """获取所有子孙组织 ID（递归）。

    [OD-P2 2026-12-18] security purpose 切换新层级后委托闭包查询（禁止新增递归 SQL）。
    """
    from meta.core import org_hierarchy_scope
    if org_hierarchy_scope.is_new_source('security'):
        return org_hierarchy_scope.security_descendants(
            ds, org_id, include_self=False)
    descendants: List[int] = []
    for child_id in child_org_ids(ds, org_id):
        descendants.append(child_id)
        descendants.extend(descendant_org_ids(ds, child_id))
    return descendants


def effective_org_ids(ds: Any, user_id: int) -> List[int]:
    """用户有效组织 ID = 任职 org ∪ 各 org 祖先链（含自身）。"""
    _tc, _tp = tenant_condition(_MEMBER_TABLE, ds)
    cursor = ds.execute(
        f"SELECT DISTINCT org_id FROM org_members WHERE user_id = ?{(' AND ' + _tc) if _tc else ''}",
        [user_id, *_tp],
    )
    direct_ids = [row[0] for row in cursor.fetchall()]
    effective = set(direct_ids)
    for org_id in direct_ids:
        effective.update(ancestor_org_ids(ds, org_id))
    return sorted(effective)


def subtree_user_ids(ds: Any, org_id: int) -> List[int]:
    """组织自身 + 全部子孙组织的成员用户 ID。"""
    org_ids = [org_id] + descendant_org_ids(ds, org_id)
    if not org_ids:
        return []
    placeholders = ','.join('?' * len(org_ids))
    _tc, _tp = tenant_condition(_MEMBER_TABLE, ds)
    cursor = ds.execute(
        f"SELECT DISTINCT user_id FROM org_members WHERE org_id IN ({placeholders})"
        f"{(' AND ' + _tc) if _tc else ''}",
        [*org_ids, *_tp],
    )
    return [row[0] for row in cursor.fetchall()]


# ---------------------------------------------------------------------------
# [P5 2026-12-12] 组织职能判定 / 法人上溯
# ---------------------------------------------------------------------------
def _org_function_table() -> str:
    """[P5] `org_functions` 表名：元模型未声明该 BO，解析为空时回退字面量。"""
    from meta.core.metadata_resolver import MetadataResolver

    return (MetadataResolver.get_table_name('org_function')
            or _ORG_FUNCTION_TABLE_FALLBACK)


def _select_rows(ds: Any, sql: str, params: List[Any]) -> List[Dict[str, Any]]:
    """统一只读入口：有 `query` 用 `query`（返回 dict 行），否则用 `execute` 游标。

    真实 DataSource 两者等价；但守卫替身 / 旧封装常只实现 `query`，
    逐域迁移时若强依赖 `execute` 会把「职能表缺失」误判成 fail-open。
    """
    query = getattr(ds, 'query', None)
    if callable(query):
        return list(query(sql, params) or [])
    cursor = ds.execute(sql, params)
    rows = cursor.fetchall()
    columns = [desc[0] for desc in cursor.description] if cursor.description else []
    return [dict(zip(columns, row)) for row in rows]


def _load_org_row(ds: Any, org_id: Any) -> Optional[Dict[str, Any]]:
    """上溯用组织行（id / parent_id / status）。

    与实际调用点原有查询逐字对齐：列集相同、**不带**租户谓词
    （现有 3 处上溯均无 tenant 条件，本函数不做「顺手加成」）。
    """
    rows = _select_rows(
        ds, 'SELECT id, parent_id, status FROM orgs WHERE id = ?', [org_id])
    return rows[0] if rows else None


def has_org_function(ds: Any, org_id: Any, function_type: str, *,
                     fail_open: bool) -> bool:
    """组织是否具备某职能。

    `fail_open` **必填**：调用点必须显式声明既有口径（职能表缺失时放行还是抛错），
    不提供默认值，避免合并后某个域的 fail-closed 口径被静默改成 fail-open。
    """
    try:
        table = _org_function_table()
        if is_tenant_scoped(table):
            _tc, _tp = tenant_condition(table, ds)
        else:
            _tc, _tp = '', []
        sql = (('SELECT 1 FROM %s WHERE org_id = ? AND function_type = ?'
                % table)
               + (' AND ' + _tc if _tc else '') + ' LIMIT 1')
        rows = _select_rows(ds, sql, [org_id, function_type] + list(_tp))
        return bool(rows)
    except Exception as error:  # noqa: BLE001 - 旧环境 / 替身无职能表
        if fail_open:
            logger.warning('[org_scope] 读取组织职能 %s 失败: %s', org_id, error)
            return True
        raise


def find_ancestor_org(org_id: Any,
                      load_org: Callable[[Any], Optional[Dict[str, Any]]],
                      has_function: Callable[[Any], bool],
                      max_depth: int = 50) -> Optional[Any]:
    """沿 `parent_id` 上溯，返回首个满足 `has_function` 的组织 id。

    组织 / 法人上溯的唯一实现（L1，原 `services/org_service.py` 迁入，逻辑逐字不动）。
    调用方注入 `load_org` 与 `has_function`，以保留各域自己的租户作用域、职能有效期与
    「职能表缺失 fail-open」口径。找不到或 `parent_id` 成环时返回 None。
    """
    if org_id is None or org_id == '':
        return None
    visited = set()
    current = org_id
    depth = 0
    while current is not None and depth < max_depth:
        marker = str(current)
        if marker in visited:
            break
        visited.add(marker)
        org = load_org(current)
        if org is None:
            break
        if has_function(current):
            return current
        current = org.get('parent_id')
        depth += 1
    return None


def legal_entity_of(ds: Any, org_id: Any,
                    *, max_depth: int = 50) -> Optional[Any]:
    """沿 `parent_id` 上溯，返回首个具法人职能（`org_function.LEGAL_ENTITY`）的组织 id。

    解析不到返回 None（不新增错误码）：错误口径由调用方维持——
    采购 / 收货留空不阻断，寻源按 TR-003 降级，调拨自行抛 `TO_LEGAL_ENTITY_UNRESOLVED`。
    职能表缺失时沿用既有口径 fail-open（视作具备职能，与迁移前逐位一致）。
    """
    return find_ancestor_org(
        org_id, lambda oid: _load_org_row(ds, oid),
        lambda oid: has_org_function(ds, oid, LEGAL_ENTITY, fail_open=True),
        max_depth=max_depth)