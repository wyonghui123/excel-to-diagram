# -*- coding: utf-8 -*-
"""raw SQL 租户谓词工具（P2）

依据: docs/specs/spec-tenant-model-2026-11-17/spec.md §6.5

用于服务/API 层手写 SQL 的统一租户过滤，避免逐处硬编码：

    sql, params = apply_tenant_scope(
        "SELECT * FROM sales_orders WHERE status = ?", ['open'], 'sales_orders'
    )
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any, Optional, Sequence, Tuple

from meta.core.tenancy import is_tenant_scoped

logger = logging.getLogger(__name__)

_COLUMN_CACHE: dict = {}

_TENANT_COL_RE = re.compile(r"\btenant_id\b", re.IGNORECASE)
_TAIL_RE = re.compile(
    r"\b(ORDER\s+BY|GROUP\s+BY|LIMIT|OFFSET|HAVING)\b", re.IGNORECASE
)
_HAS_WHERE_RE = re.compile(r"\bWHERE\b", re.IGNORECASE)


def _resolve_tenant_id(tenant_id: Optional[int]) -> int:
    if tenant_id is not None:
        return int(tenant_id)
    from meta.core.tenant_context import current_tenant_id

    return current_tenant_id()


def _cache_key(data_source: Any, table: str) -> Tuple[Any, ...]:
    """缓存键优先使用库路径，使迁移后 ``reset_tenant_column_cache()`` 跨实例生效；
    无路径信息（桩数据源 / 非文件库）时退化为实例 id。"""
    path = getattr(data_source, '_db_path', None) or getattr(data_source, 'db_path', None)
    if not path:
        for attr in ('database', 'database_name', 'dsn', 'url'):
            candidate = getattr(data_source, attr, None)
            if isinstance(candidate, str) and candidate:
                path = candidate
                break
    if not path:
        return ('instance', id(data_source), table)
    return ('path', os.path.normcase(os.path.abspath(str(path))), table)


def reset_tenant_column_cache(table: Optional[str] = None) -> int:
    """清空 ``tenant_id`` 列探针缓存，返回清除条数。

    迁移完成 / 回滚 / 运行期建表加列后必须调用：否则迁移前缓存下的 ``False``
    会让本进程后续查询静默跳过租户过滤（fail-open）。
    """
    if table is None:
        count = len(_COLUMN_CACHE)
        _COLUMN_CACHE.clear()
        return count
    keys = [key for key in _COLUMN_CACHE if key[-1] == table]
    for key in keys:
        _COLUMN_CACHE.pop(key, None)
    return len(keys)


def _probe_column_exists(data_source: Any, table: str, column: str) -> bool:
    """跨方言探测列是否存在。

    [PG Phase 1] PostgreSQL 不能用 PRAGMA；且失败探测若在事务内执行非法 SQL
    会中止整个事务（异常被吞后后续语句全部报 ``current transaction is aborted``），
    改用 information_schema 查询（表不存在也是空结果，不会破坏事务）。
    """
    dialect = str(getattr(data_source, 'dialect', '') or '').lower()
    if dialect in ('postgresql', 'pg'):
        cursor = data_source.execute(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = current_schema() "
            "AND table_name = %s AND column_name = %s LIMIT 1",
            (table, column),
        )
        return bool(cursor.fetchall())
    rows = data_source.execute('PRAGMA table_info("%s")' % table).fetchall()
    return any(row[1] == column for row in rows)


def has_tenant_column(data_source: Any, table: str) -> bool:
    """探测表是否有 tenant_id 列（按库路径 + 表名缓存）。"""
    if data_source is None:
        return False
    key = _cache_key(data_source, table)
    cached = _COLUMN_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        has = _probe_column_exists(data_source, table, 'tenant_id')
    except Exception as e:  # noqa: BLE001 - 兼容桩数据源 / 未连接
        logger.debug('[TenantSqlGuard] probe %s failed: %s', table, e)
        has = False
    _COLUMN_CACHE[key] = has
    return has


def has_uid_column(data_source: Any, table_name: str) -> bool:
    """探测表是否有 ``uid`` 列（与 tenant_id 探针同缓存 / 同失效策略）。

    未迁移的旧库返回 False，写路径据此跳过身份盖章（fail-safe，不阻断旧库）。
    """
    if data_source is None:
        return False
    # 前缀 'uid' 避免与 tenant_id 探针共用键；key[-1] 仍是表名，
    # 因此 ``reset_tenant_column_cache(table)`` 会同时清掉两种探针。
    key = ('uid',) + _cache_key(data_source, table_name)
    cached = _COLUMN_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        has = _probe_column_exists(data_source, table_name, 'uid')
    except Exception as e:  # noqa: BLE001 - 兼容桩数据源 / 未连接
        logger.debug('[TenantSqlGuard] uid probe %s failed: %s', table_name, e)
        has = False
    _COLUMN_CACHE[key] = has
    return has


def apply_tenant_scope(
    sql: str,
    params: Optional[Sequence[Any]] = None,
    table: Optional[str] = None,
    tenant_id: Optional[int] = None,
    data_source: Any = None,
) -> Tuple[str, list]:
    """为 raw SQL 追加 ``tenant_id = ?``。

    - ``TENANT_ENFORCE_ENABLED=0``（spec §6.4 降级「只写不筛」）→ 原样返回
    - ``table`` 不是租户表（``tenancy.is_tenant_scoped`` 反向默认）→ 原样返回
    - 提供 ``data_source`` 且该表无 tenant_id 列（最小测试库/旧库）→ 原样返回
    - SQL 已显式包含 tenant_id → 原样返回（视为已治理）
    - 谓词插入到 WHERE 之后 / 或新建 WHERE，位于 ORDER/GROUP/LIMIT 之前
    """
    if not sql or not table or not is_tenant_scoped(table):
        return sql, list(params or [])
    if not _enforce_enabled():
        return sql, list(params or [])
    if data_source is not None and not has_tenant_column(data_source, table):
        return sql, list(params or [])
    if _TENANT_COL_RE.search(sql):
        return sql, list(params or [])

    tid = _resolve_tenant_id(tenant_id)
    clause = 'tenant_id = ?'
    head, _sep, tail = _split_at_tail(sql)
    connector = ' AND ' if _HAS_WHERE_RE.search(head) else ' WHERE '
    new_sql = head.rstrip() + connector + clause
    if tail.strip():
        new_sql += ' ' + tail.strip()

    return new_sql, list(params or []) + [tid]


def tenant_condition(
    table: str,
    data_source: Any = None,
    tenant_id: Optional[int] = None,
    column_prefix: str = '',
) -> Tuple[str, list]:
    """返回可直接拼进 WHERE 的 ``('tenant_id = ?', [tid])``。

    给「已有 WHERE 拼接」的 API 查询复用，避免各处手写探针：

    - ``TENANT_ENFORCE_ENABLED=0`` → ``('', [])``
    - 表不在租户域（``tenancy.is_tenant_scoped``，反向默认）→ ``('', [])``
    - 无 tenant_id 列（旧库）→ ``('', [])``
    - ``column_prefix``：join 查询传 ``'m.'`` 生成 ``m.tenant_id = ?``，避免列名歧义
    """
    if not table or not is_tenant_scoped(table):
        return '', []
    if not _enforce_enabled():
        return '', []
    if not has_tenant_column(data_source, table):
        return '', []
    column = f'{column_prefix}tenant_id' if column_prefix else 'tenant_id'
    return f'{column} = ?', [_resolve_tenant_id(tenant_id)]


def append_tenant_condition(
    sql: str,
    params: Optional[Sequence[Any]] = None,
    table: Optional[str] = None,
    tenant_id: Optional[int] = None,
    data_source: Any = None,
    column_prefix: str = '',
) -> Tuple[str, list]:
    """在已有 WHERE 之后**追加** ``AND tenant_id = ?``（不解析尾部）。

    给「SQL 已含 WHERE，且已知没有 ORDER BY/LIMIT 尾部」的守卫查询复用；
    与 `apply_tenant_scope` 的差别只在插入位置与「已含 tenant_id 时是否跳过」。
    ``column_prefix`` 用于 join 场景消歧（如 ``'l.'`` → ``l.tenant_id = ?``）。
    """
    clause, extra = tenant_condition(table, data_source, tenant_id, column_prefix)
    current = list(params or [])
    if not clause:
        return sql, current
    return '{0} AND {1}'.format(sql, clause), current + extra


def tenant_exists(
    data_source: Any,
    table: str,
    *,
    row_id: Any,
    id_column: str = 'id',
    tenant_id: Optional[int] = None,
) -> bool:
    """``SELECT 1 FROM {table} WHERE {id_column} = ? [AND tenant_id = ?]`` 存在性判定。

    P7-B1：替代服务层各写一份的 ``_tenant_scoped_exists``；判据与
    ``tenant_condition`` 完全一致（非租户表 / 无 tenant_id 列 / 降级模式 → 只按 id 判）。
    """
    clause, params = tenant_condition(table, data_source, tenant_id=tenant_id)
    sql = 'SELECT 1 FROM {0} WHERE {1} = ?'.format(table, id_column)
    query_params: list = [row_id]
    if clause:
        sql += ' AND ' + clause
        query_params.extend(params)
    return data_source.execute(sql, query_params).fetchone() is not None


def tenant_insert_parts(
    data_source: Any, table: str, *, tenant_id: Optional[int] = None
) -> Tuple[str, list]:
    """INSERT 列片段：``(', tenant_id', [tid])``；表无 tenant_id 列（旧库）→ ``('', [])``。

    与 ``apply_tenant_scope`` 不同，写路径**不看** ``TENANT_ENFORCE_ENABLED``：
    降级模式（只写不筛）仍要盖章，保证数据归属不丢。
    """
    if not has_tenant_column(data_source, table):
        return '', []
    return ', tenant_id', [_resolve_tenant_id(tenant_id)]


def tenant_values_parts(
    data_source: Any, table: str, *, tenant_id: Optional[int] = None
) -> Tuple[str, list]:
    """VALUES 占位片段：``(', ?', [tid])``；判据与 ``tenant_insert_parts`` 同源。

    给「列 / 占位 / 取值」三段式拼装的调用点（如 ``permission_service``）复用。
    """
    if not has_tenant_column(data_source, table):
        return '', []
    return ', ?', [_resolve_tenant_id(tenant_id)]


def _enforce_enabled() -> bool:
    from meta.core.tenant_context import is_enforce_enabled

    return is_enforce_enabled()


def _split_at_tail(sql: str) -> Tuple[str, str, str]:
    """在 ORDER BY / GROUP BY / LIMIT / OFFSET / HAVING 前切分（尾部分隔符为空串）。"""
    match = _TAIL_RE.search(sql)
    if not match:
        return sql, '', ''
    return sql[:match.start()].rstrip(), ' ', sql[match.start():]


def _scoped_sql(data_source: Any, sql: str,
                params: Optional[Sequence[Any]] = None,
                tenant_id: Optional[int] = None) -> Tuple[str, list]:
    """按强制口径改写裸 SQL（单表谓词 + JOIN 别名 + 写语句租户列）。"""
    from meta.core.tenant_sql_rewriter import rewrite_sql
    if tenant_id is None:
        from meta.core.tenant_context import current_tenant_id

        tenant_id = current_tenant_id()
    return rewrite_sql(
        sql, list(params or ()), tenant_id=tenant_id, mode='enforce',
        data_source=data_source)


def tenant_scoped_query(data_source: Any, sql: str,
                        params: Optional[Sequence[Any]] = None,
                        tenant_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """租户作用域查询统一封装：改写后执行并返回行列表。"""
    scoped_sql, scoped_params = _scoped_sql(
        data_source, sql, params, tenant_id=tenant_id)
    return data_source.query(scoped_sql, tuple(scoped_params))


def tenant_scoped_execute(data_source: Any, sql: str,
                          params: Optional[Sequence[Any]] = None,
                          tenant_id: Optional[int] = None) -> Any:
    """租户作用域写语句统一封装：改写后执行。"""
    scoped_sql, scoped_params = _scoped_sql(
        data_source, sql, params, tenant_id=tenant_id)
    return data_source.execute(scoped_sql, tuple(scoped_params))
