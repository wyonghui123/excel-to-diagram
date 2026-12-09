# -*- coding: utf-8 -*-
"""有效权限集统一解析（规格 §11.7 / 契约 C13）。

四来源并集去重：
  - user       : ``user_permission_sets``（用户直授）
  - org        : ``org_members`` 任职组织 ∪ 祖先链 → ``org_permission_sets``
  - position   : ``employees`` → ``employment`` → ``assignment``（主职、active、生效区间）
                 → ``position_permission_sets``
  - assignment : ``assignment_permission_grant``（未过期）

P0 阶段 ``position`` / ``assignment`` 相关表尚未建表，缺失时该来源返回空集
（fail-closed），不抛异常，保证解析器可先接入、后扩来源。

只做「授权事实解析」，不做权限码判定、不做拒绝优先。``as_of`` 由入口传入：
``position`` / ``assignment`` 用它过滤生效区间；``org`` 成员的生效期过滤要等
M2-1a 给 ``org_members`` 增加 ``effective_from`` / ``effective_to`` 后才启用。
"""
from __future__ import annotations

import logging
import os
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from meta.core.org_scope import effective_org_ids
from meta.core.tenant_sql_guard import tenant_condition

logger = logging.getLogger(__name__)

# 解析来源的稳定顺序（输出与测试都依赖此顺序）
DEFAULT_SOURCES: Tuple[str, ...] = ('user', 'org', 'position', 'assignment')

# 表存在性探针缓存：文件库按路径缓存；无路径（内存库 / 连接对象）不缓存
_TABLE_EXISTS_CACHE: Dict[Tuple[Any, str], bool] = {}


def _ds_cache_key(ds: Any) -> Optional[str]:
    path = getattr(ds, '_db_path', None) or getattr(ds, 'db_path', None)
    if not path:
        return None
    return os.path.normcase(os.path.abspath(str(path)))


def _table_exists(ds: Any, table: str) -> bool:
    """探测表是否存在；查询失败按不存在处理（fail-closed）。"""
    key_path = _ds_cache_key(ds)
    cache_key = (key_path, table)
    if key_path is not None and cache_key in _TABLE_EXISTS_CACHE:
        return _TABLE_EXISTS_CACHE[cache_key]
    try:
        # PRAGMA 探针：不触碰业务表读取路径，也避免把元数据表混入租户口径
        rows = ds.execute(f'PRAGMA table_info({table})').fetchall()
        exists = bool(rows)
    except Exception as e:  # noqa: BLE001 - 桩数据源 / 未连接
        logger.debug('[PermissionGrantResolver] probe %s failed: %s', table, e)
        exists = False
    if key_path is not None:
        _TABLE_EXISTS_CACHE[cache_key] = exists
    return exists


def _normalize_as_of(as_of: Any) -> Optional[str]:
    """统一为 YYYY-MM-DD；None 表示按数据库当前日期（date('now')）。"""
    if as_of is None:
        return None
    if isinstance(as_of, datetime):
        return as_of.date().isoformat()
    if isinstance(as_of, date):
        return as_of.isoformat()
    text = str(as_of).strip()
    return text[:10] if text else None


def _fetch_ids(ds: Any, sql: str, params: Sequence[Any]) -> Set[int]:
    try:
        cursor = ds.execute(sql, list(params))
        return {int(row[0]) for row in cursor.fetchall() if row[0] is not None}
    except Exception as e:  # noqa: BLE001 - 缺表 / 旧库
        logger.debug('[PermissionGrantResolver] query failed: %s', e)
        return set()


def _tenant_guard_clause(table: str, ds: Any, column_prefix: str = '') -> Tuple[str, List[Any]]:
    """租户谓词；表未纳入租户域或无 tenant_id 列时返回空谓词。"""
    clause, params = tenant_condition(table, ds, column_prefix=column_prefix)
    return (clause, list(params)) if clause else ('', [])


def _where(parts: Sequence[str]) -> str:
    parts = [p for p in parts if p]
    return (' WHERE ' + ' AND '.join(parts)) if parts else ''


def _source_user(ds: Any, user_id: int) -> Set[int]:
    if not _table_exists(ds, 'user_permission_sets'):
        return set()
    clause, params = _tenant_guard_clause('user_permission_sets', ds)
    sql = (
        'SELECT DISTINCT permission_set_id FROM user_permission_sets'
        + _where(['user_id = ?', clause])
    )
    return _fetch_ids(ds, sql, [user_id, *params])


def _org_grant_ids(ds: Any, org_ids: Sequence[int]) -> Set[int]:
    if not org_ids or not _table_exists(ds, 'org_permission_sets'):
        return set()
    placeholders = ','.join('?' * len(org_ids))
    clause, params = _tenant_guard_clause('org_permission_sets', ds)
    sql = (
        'SELECT DISTINCT permission_set_id FROM org_permission_sets'
        + _where([f'org_id IN ({placeholders})', clause])
    )
    return _fetch_ids(ds, sql, [*org_ids, *params])


def _direct_org_ids(ds: Any, user_id: int) -> Set[int]:
    if not _table_exists(ds, 'org_members'):
        return set()
    clause, params = _tenant_guard_clause('org_members', ds)
    sql = 'SELECT DISTINCT org_id FROM org_members' + _where(['user_id = ?', clause])
    return _fetch_ids(ds, sql, [user_id, *params])


def _source_org(ds: Any, user_id: int) -> Tuple[Set[int], Set[int], Set[int]]:
    """返回 (org 全量含祖先, 仅祖先新增的组织授权, 仅直属组织授权)。"""
    try:
        direct_ids = _direct_org_ids(ds, user_id)
        effective_ids = set(effective_org_ids(ds, user_id))
    except Exception as e:  # noqa: BLE001 - 缺表 / 环路
        logger.debug('[PermissionGrantResolver] org scope failed: %s', e)
        return set(), set(), set()
    effective_ids.update(direct_ids)
    all_grants = _org_grant_ids(ds, sorted(effective_ids))
    direct_grants = _org_grant_ids(ds, sorted(direct_ids))
    return all_grants, all_grants - direct_grants, direct_grants


def _source_position(ds: Any, user_id: int, as_of_expr: str,
                     as_of_params: Sequence[Any]) -> Set[int]:
    required = ('employees', 'employment', 'assignment', 'position_permission_sets')
    if not all(_table_exists(ds, table) for table in required):
        return set()
    clause, params = _tenant_guard_clause(
        'position_permission_sets', ds, column_prefix='pps.')
    sql = (
        'SELECT DISTINCT pps.permission_set_id '
        'FROM employees e '
        'JOIN employment emp ON emp.employee_id = e.id '
        'JOIN assignment a ON a.employment_id = emp.id '
        'JOIN position_permission_sets pps ON pps.position_id = a.position_id'
        + _where([
            'e.user_id = ?',
            "emp.status = 'active'",
            "a.is_primary = 1",
            "a.status = 'active'",
            f'date(a.effective_start_date) <= {as_of_expr}',
            f'(a.effective_end_date IS NULL OR date(a.effective_end_date) >= {as_of_expr})',
            clause,
        ])
    )
    return _fetch_ids(ds, sql, [user_id, *as_of_params, *as_of_params, *params])


def _source_assignment(ds: Any, user_id: int, as_of_expr: str,
                       as_of_params: Sequence[Any]) -> Set[int]:
    """临时授权来源：授权行挂 ``assignment_id``，经有效任职映射到用户。

    任职本身必须在 ``as_of`` 有效；任职结束（人走 / 调岗）后，该任职下的
    历史授权自动不再生效，避免「人走权限留」。按规格 M3-2c，临时授权可挂
    兼岗 assignment，故不限制 ``is_primary``。
    """
    required = ('employees', 'employment', 'assignment', 'assignment_permission_grant')
    if not all(_table_exists(ds, table) for table in required):
        return set()
    clause, params = _tenant_guard_clause(
        'assignment_permission_grant', ds, column_prefix='apg.')
    sql = (
        'SELECT DISTINCT apg.permission_set_id '
        'FROM employees e '
        'JOIN employment emp ON emp.employee_id = e.id '
        'JOIN assignment a ON a.employment_id = emp.id '
        'JOIN assignment_permission_grant apg ON apg.assignment_id = a.id'
        + _where([
            'e.user_id = ?',
            "emp.status = 'active'",
            "a.status = 'active'",
            f'date(a.effective_start_date) <= {as_of_expr}',
            f'(a.effective_end_date IS NULL OR date(a.effective_end_date) >= {as_of_expr})',
            'apg.expires_at IS NOT NULL',
            f'date(apg.expires_at) > {as_of_expr}',
            clause,
        ])
    )
    return _fetch_ids(ds, sql, [user_id, *as_of_params, *as_of_params,
                                *as_of_params, *params])


def resolve_permission_set_ids_by_source(
    ds: Any,
    user_id: int,
    *,
    as_of: Any = None,
) -> Dict[str, Set[int]]:
    """按来源返回授权集合，供影子比对分类差异使用。"""
    as_of_text = _normalize_as_of(as_of)
    as_of_expr = 'date(?)' if as_of_text else "date('now')"
    as_of_params: List[Any] = [as_of_text] if as_of_text else []
    org_all, org_ancestor, org_direct = _source_org(ds, user_id)
    return {
        'user': _source_user(ds, user_id),
        'org': org_all,
        'org_ancestor': org_ancestor,
        'org_direct': org_direct,
        'position': _source_position(ds, user_id, as_of_expr, as_of_params),
        'assignment': _source_assignment(ds, user_id, as_of_expr, as_of_params),
    }


def resolve_permission_set_ids(
    ds: Any,
    user_id: int,
    *,
    as_of: Any = None,
    include: Sequence[str] = DEFAULT_SOURCES,
) -> List[int]:
    """解析用户有效权限集 ID（四来源并集去重、升序）。

    Args:
        ds: 数据源（需提供 ``execute(sql, params)``）。
        user_id: 用户 ID。
        as_of: 业务日（date / datetime / 'YYYY-MM-DD'）；None 时按数据库当前日期。
        include: 启用的来源子集，默认四来源全开。
    """
    sources = resolve_permission_set_ids_by_source(ds, user_id, as_of=as_of)
    merged: Set[int] = set()
    for source in DEFAULT_SOURCES:
        if source not in include:
            continue
        merged.update(sources.get(source, set()))
    return sorted(merged)


def resolve_permission_codes(
    ds: Any,
    user_id: int,
    *,
    as_of: Any = None,
    include: Sequence[str] = DEFAULT_SOURCES,
) -> List[str]:
    """由解析后的权限集 ID 单次 JOIN 得出权限码（升序去重）。"""
    set_ids = resolve_permission_set_ids(ds, user_id, as_of=as_of, include=include)
    if not set_ids:
        return []
    if not _table_exists(ds, 'permission_set_permissions') or not _table_exists(ds, 'permissions'):
        return []
    placeholders = ','.join('?' * len(set_ids))
    perm_clause, perm_params = _tenant_guard_clause('permissions', ds, column_prefix='p.')
    map_clause, map_params = _tenant_guard_clause(
        'permission_set_permissions', ds, column_prefix='rp.')
    try:
        cursor = ds.execute(
            'SELECT DISTINCT p.code FROM permissions p '
            'JOIN permission_set_permissions rp ON p.id = rp.permission_id '
            f'WHERE rp.permission_set_id IN ({placeholders})'
            + perm_clause + map_clause +
            ' ORDER BY p.code',
            list(set_ids) + perm_params + map_params,
        )
        return [row[0] for row in cursor.fetchall() if row[0]]
    except Exception as e:  # noqa: BLE001 - 旧库缺表
        logger.debug('[PermissionGrantResolver] permission codes failed: %s', e)
        return []


# ---------------------------------------------------------------------------
# 影子模式：旧实现结果与解析器结果比对（P0-2a）
# ---------------------------------------------------------------------------

_SHADOW_SAMPLE_DEFAULT = 0.1


def _shadow_sampled() -> bool:
    """按请求采样；仅在 shadow 模式下调用。"""
    raw = os.environ.get('PERMISSION_RESOLVER_SHADOW_SAMPLE')
    try:
        rate = float(raw) if raw is not None else _SHADOW_SAMPLE_DEFAULT
    except (TypeError, ValueError):
        rate = _SHADOW_SAMPLE_DEFAULT
    if rate >= 1:
        return True
    if rate <= 0:
        return False
    import random
    return random.random() < rate


def log_shadow_diff(entry: str, user_id: int, legacy_ids: Sequence[int],
                    resolver_ids: Sequence[int]) -> None:
    legacy_set = set(legacy_ids or [])
    resolver_set = set(resolver_ids or [])
    missing = sorted(resolver_set - legacy_set)
    extra = sorted(legacy_set - resolver_set)
    if not missing and not extra:
        return
    logger.info(
        '[permission-resolver-shadow] entry=%s user=%s missing=%s extra=%s',
        entry, user_id, missing, extra,
    )


def shadow_compare(entry: str, ds: Any, user_id: int,
                   legacy_ids: Sequence[int], *, as_of: Any = None) -> None:
    """shadow 模式下记录旧实现与解析器的差异；异常只吞掉，不影响主流程。"""
    from meta.core.permission_flags import get_resolver_mode
    if get_resolver_mode() != 'shadow' or not _shadow_sampled():
        return
    try:
        resolver_ids = resolve_permission_set_ids(ds, user_id, as_of=as_of)
        log_shadow_diff(entry, user_id, legacy_ids, resolver_ids)
    except Exception as e:  # noqa: BLE001 - 影子比对不得影响请求
        logger.debug('[permission-resolver-shadow] entry=%s compare failed: %s', entry, e)