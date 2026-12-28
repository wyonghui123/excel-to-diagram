# -*- coding: utf-8 -*-
"""raw SQL 租户谓词工具（P2 / hardened 2026-12-23）

依据:
  - docs/specs/spec-tenant-model-2026-11-17/spec.md §6.5
  - docs/specs/spec-tenant-defense-hardening-2026-12-23.md WP1

用于服务/API 层手写 SQL 的统一租户过滤，避免逐处硬编码：

    sql, params = apply_tenant_scope(
        "SELECT * FROM sales_orders WHERE status = ?", ['open'], 'sales_orders'
    )

严格模式（``TENANT_GUARD_STRICT=1``，PG profile 默认开启）：
  - 探测异常抛 ``TenantScopeProbeError``，不写缓存；
  - 非租户表 / 未知分类 / 旧库缺列 / 关闭强制 调用 helper 抛 ``TenantScopeMisuseError``；
  - 缺少显式租户上下文抛 ``TenantContextMissingError``；
  - 所有这些异常继承 ``BaseException``，不会被 ``except Exception`` 吞掉。
兼容模式（SQLite 旧测试/旧库）：保留旧的「无列跳过」语义，但同样不再用
「SQL 任意位置出现 tenant_id」做放行判定（必须 AST 校验 WHERE/ON 等值谓词）。
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any, List, Optional, Sequence, Tuple

import sqlglot
from sqlglot import exp

from meta.core.tenancy import is_tenant_scoped
from meta.core.tenant_errors import (
    TenantContextMissingError,
    TenantScopeMisuseError,
    TenantScopeProbeError,
)

logger = logging.getLogger(__name__)

_COLUMN_CACHE: dict = {}

_TAIL_RE = re.compile(
    r"\b(ORDER\s+BY|GROUP\s+BY|LIMIT|OFFSET|HAVING)\b", re.IGNORECASE
)
_HAS_WHERE_RE = re.compile(r"\bWHERE\b", re.IGNORECASE)


def _strict() -> bool:
    from meta.core.tenant_context import is_guard_strict

    return is_guard_strict()


def _resolve_tenant_id(tenant_id: Optional[int]) -> int:
    if tenant_id is not None:
        return int(tenant_id)
    from meta.core.tenant_context import (
        current_tenant_id,
        explicit_tenant_id,
        is_system_scope,
    )

    if _strict():
        explicit = explicit_tenant_id()
        if explicit is not None:
            return explicit
        if is_system_scope():
            from meta.core.tenancy import PLATFORM_TENANT_ID

            return PLATFORM_TENANT_ID
        raise TenantContextMissingError(
            'tenant context is required (TENANT_GUARD_STRICT=1)'
        )
    return current_tenant_id()


def _in_system_scope() -> bool:
    from meta.core.tenant_context import is_system_scope

    return is_system_scope()


def _require_tenant_table(table: Optional[str], strict: bool) -> bool:
    """确认 table 是租户表；严格模式下非租户/未知分类直接抛错。"""
    if not table:
        if strict:
            raise TenantScopeMisuseError('tenant scope helper requires an explicit table name')
        return False
    kind = None
    try:
        from meta.core.tenancy import classify_table
    except Exception:  # noqa: BLE001 - WP3 前兼容
        classify_table = None
    if classify_table is not None:
        kind = classify_table(table)
    if kind is None:
        scoped = is_tenant_scoped(table)
        kind = 'tenant' if scoped else 'platform'
    if kind == 'tenant':
        return True
    if kind == 'unknown':
        # unknown：严格模式 fail-closed 抛错；兼容模式按租户表处理（反向默认）
        if strict:
            raise TenantScopeMisuseError(
                'table %r has unknown tenancy classification' % table
            )
        return True
    if strict:
        raise TenantScopeMisuseError(
            'table %r is classified as %s, tenant scope helper is not allowed' % (table, kind)
        )
    return False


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
    """清空 ``tenant_id`` 列探针缓存，返回清除条数。"""
    if table is None:
        count = len(_COLUMN_CACHE)
        _COLUMN_CACHE.clear()
        return count
    keys = [key for key in _COLUMN_CACHE if key[-1] == table]
    for key in keys:
        _COLUMN_CACHE.pop(key, None)
    return len(keys)


def _probe_column_exists(data_source: Any, table: str, column: str) -> bool:
    """跨方言探测列是否存在（PG 用 information_schema，SQLite 用 PRAGMA）。"""
    dialect = str(getattr(data_source, 'dialect', '') or '').lower()
    if dialect in ('postgresql', 'pg', 'postgres'):
        cursor = data_source.execute(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = current_schema() "
            "AND table_name = %s AND column_name = %s LIMIT 1",
            (table, column),
        )
        return bool(cursor.fetchall())
    rows = data_source.execute('PRAGMA table_info("%s")' % table).fetchall()
    return any(row[1] == column for row in rows)


def probe_tenant_column(data_source: Any, table: str) -> bool:
    """三态探针：返回明确的 True/False；探测失败抛 ``TenantScopeProbeError`` 且不写缓存。"""
    if data_source is None:
        return False
    key = _cache_key(data_source, table)
    cached = _COLUMN_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        has = _probe_column_exists(data_source, table, 'tenant_id')
    except Exception as e:  # noqa: BLE001 - 统一转成安全异常
        raise TenantScopeProbeError(
            'tenant_id column probe failed for %s: %s' % (table, e)
        ) from e
    _COLUMN_CACHE[key] = bool(has)
    return bool(has)


def has_tenant_column(data_source: Any, table: str) -> bool:
    """探测表是否有 tenant_id 列（按库路径 + 表名缓存）。

    探测失败：严格模式抛 ``TenantScopeProbeError``；兼容模式返回 False 且**不缓存**
    （避免一次瞬时失败把整进程降级为 fail-open）。
    """
    if data_source is None:
        return False
    try:
        return probe_tenant_column(data_source, table)
    except TenantScopeProbeError:
        if _strict():
            raise
        logger.debug('[TenantSqlGuard] probe %s failed (compat mode, not cached)', table)
        return False


def has_uid_column(data_source: Any, table_name: str) -> bool:
    """探测表是否有 ``uid`` 列（异常不写缓存）。"""
    if data_source is None:
        return False
    key = ('uid',) + _cache_key(data_source, table_name)
    cached = _COLUMN_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        has = _probe_column_exists(data_source, table_name, 'uid')
    except Exception as e:  # noqa: BLE001 - 兼容桩数据源 / 未连接
        logger.debug('[TenantSqlGuard] uid probe %s failed: %s', table_name, e)
        return False
    _COLUMN_CACHE[key] = bool(has)
    return bool(has)


def _is_tenant_column(node: Any, table: Optional[str] = None, aliases=None) -> bool:
    if not isinstance(node, exp.Column):
        return False
    if (node.name or '').lower() != 'tenant_id':
        return False
    qualifier = (node.table or '').lower()
    if not table or not qualifier:
        return True
    if aliases is not None:
        return qualifier in aliases
    return qualifier == table.lower()


def _alias_map(node: Any) -> dict:
    """当前作用域内 表名 -> 别名集合（用于边别名匹配 tenant_id 列）。"""
    mapping: dict = {}
    sources = []
    from_arg = node.args.get('from') or node.args.get('from_')
    if from_arg is not None:
        sources.append(from_arg)
    sources.extend(node.args.get('joins') or [])
    for source in sources:
        for tbl in source.find_all(exp.Table):
            name = (tbl.name or '').lower()
            if not name:
                continue
            alias = (tbl.alias or tbl.name or '').lower()
            mapping.setdefault(name, set()).add(alias)
    this = node.args.get('this')
    if isinstance(this, exp.Table) and (this.name or ''):
        name = this.name.lower()
        mapping.setdefault(name, set()).add((this.alias or this.name).lower())
    return mapping


def _scope_has_tenant_eq(node: Any, table: Optional[str] = None) -> bool:
    aliases = None
    if table:
        mapping = _alias_map(node)
        aliases = mapping.get(table.lower())
        if aliases is None:
            # 作用域里找不到目标表（例如纯片段/别名未知）：保守不放行
            return False
        aliases = set(aliases) | {table.lower()}
    roots = []
    where = node.args.get('where')
    if where is not None:
        roots.append(where.this)
    for join in node.args.get('joins') or []:
        on = join.args.get('on')
        if on is not None:
            roots.append(on)
    for root in roots:
        for eq in root.find_all(exp.EQ):
            # 只认同层作用域（WHERE/ON）里的谓词；子查询里的 tenant_id 不算
            owner = eq.find_ancestor(exp.Select, exp.Update, exp.Delete)
            if owner is not node:
                continue
            if (_is_tenant_column(eq.this, table, aliases)
                    or _is_tenant_column(eq.expression, table, aliases)):
                return True
    return False


def verify_tenant_predicate(sql: str, table: Optional[str] = None) -> bool:
    """AST 校验：SQL 的目标表在 WHERE/ON 中确有 ``tenant_id = ...`` 等值谓词。

    注释 / 选择列 / INSERT 列名 / 无关子查询里出现 ``tenant_id`` 都不算。
    解析失败或非单语句时保守抛 ``TenantScopeMisuseError``。
    """
    if not sql or not str(sql).strip():
        return False
    try:
        statements = sqlglot.parse(sql, read='sqlite')
    except Exception as e:  # noqa: BLE001 - sqlglot 异常类型较多
        raise TenantScopeMisuseError(
            'cannot parse SQL for tenant predicate verification: %s' % e
        ) from e
    statements = [s for s in statements if s is not None]
    if len(statements) != 1:
        raise TenantScopeMisuseError(
            'expected single statement when verifying tenant predicate (got %d)' % len(statements)
        )
    expression = statements[0]
    if isinstance(expression, exp.Insert):
        return False
    if isinstance(expression, (exp.Update, exp.Delete)):
        return _scope_has_tenant_eq(expression, table or None)
    if isinstance(expression, exp.Union):
        selects = list(expression.find_all(exp.Select))
        return bool(selects) and all(_scope_has_tenant_eq(s, table or None) for s in selects)
    if isinstance(expression, exp.Select):
        return _scope_has_tenant_eq(expression, table or None)
    # 其他语句类型（DDL 等）：保守认为未带租户谓词
    return False


def _insert_statement(sql: str) -> Any:
    """单条 INSERT 语句返回 AST；非 INSERT 或解析失败返回 None。"""
    try:
        statements = [s for s in sqlglot.parse(sql, read='sqlite') if s is not None]
    except Exception:  # noqa: BLE001 - 解析失败按非 INSERT 处理（后续 verify 兜底）
        return None
    if len(statements) != 1 or not isinstance(statements[0], exp.Insert):
        return None
    return statements[0]


def _insert_has_tenant_column(statement: Any) -> bool:
    """INSERT 列清单是否显式包含 tenant_id（spec-tenant-defense-hardening §3.4）。"""
    schema = statement.this
    if not isinstance(schema, exp.Schema):
        return False
    return any((col.name or '').lower() == 'tenant_id'
               for col in schema.expressions)


def apply_tenant_scope(
    sql: str,
    params: Optional[Sequence[Any]] = None,
    table: Optional[str] = None,
    tenant_id: Optional[int] = None,
    data_source: Any = None,
) -> Tuple[str, list]:
    """为 raw SQL 追加 ``tenant_id = ?``。

    严格模式（``TENANT_GUARD_STRICT=1``）：非租户表 / 未知分类 / 关闭强制 / 旧库缺列
    抛 ``TenantScopeMisuseError``；探测异常抛 ``TenantScopeProbeError``；缺上下文抛
    ``TenantContextMissingError``。
    兼容模式：非租户表 / 关闭强制 / 明确无列原样返回（旧测试/旧库），但同样用
    :func:`verify_tenant_predicate` 判断 SQL 是否已治理（不再词法扫 tenant_id）。
    """
    strict = _strict()
    if not sql:
        if strict:
            raise TenantScopeMisuseError('empty sql passed to apply_tenant_scope')
        return sql, list(params or [])
    if _in_system_scope():
        return sql, list(params or [])
    if not _require_tenant_table(table, strict):
        return sql, list(params or [])
    if not _enforce_enabled():
        if strict:
            raise TenantScopeMisuseError(
                'TENANT_ENFORCE_ENABLED=0 is only allowed in tests (strict mode)'
            )
        return sql, list(params or [])
    if data_source is not None and not has_tenant_column(data_source, table):
        if strict:
            raise TenantScopeMisuseError(
                'table %r has no tenant_id column; refusing un-scoped SQL' % table
            )
        return sql, list(params or [])
    # [J0 2026-12-25] INSERT 没有 WHERE 谓词：租户列由列清单携带（规范 §3.4：
    # INSERT 检查列清单含 tenant_id）。原实现走到下面会追加 " WHERE tenant_id = ?"，
    # 生成非法 SQL，导致 process_instances / journeys 等经 _tenant_scoped_execute
    # 的 INSERT 报 syntax error。
    insert_stmt = _insert_statement(sql)
    if insert_stmt is not None:
        if _insert_has_tenant_column(insert_stmt):
            return sql, list(params or [])
        if strict:
            raise TenantScopeMisuseError(
                'INSERT 缺少 tenant_id 列，无法追加 WHERE 谓词')
        return sql, list(params or [])
    if verify_tenant_predicate(sql, table):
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
    """返回可直接拼进 WHERE 的 ``('tenant_id = ?', [tid])``。"""
    strict = _strict()
    if _in_system_scope():
        return '', []
    if not _require_tenant_table(table, strict):
        return '', []
    if not _enforce_enabled():
        if strict:
            raise TenantScopeMisuseError(
                'TENANT_ENFORCE_ENABLED=0 is only allowed in tests (strict mode)'
            )
        return '', []
    if data_source is not None and not has_tenant_column(data_source, table):
        if strict:
            raise TenantScopeMisuseError(
                'table %r has no tenant_id column; refusing unscoped condition' % table
            )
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
    """在已有 WHERE 之后**追加** ``AND tenant_id = ?``（不解析尾部）。"""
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
    """``SELECT 1 FROM {table} WHERE {id_column} = ? [AND tenant_id = ?]`` 存在性判定。"""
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
    """INSERT 列片段：``(', tenant_id', [tid])``；表无 tenant_id 列（旧库）→ ``('', [])``。"""
    strict = _strict()
    _require_tenant_table(table, strict)
    if data_source is not None and not has_tenant_column(data_source, table):
        if strict:
            raise TenantScopeMisuseError(
                'table %r has no tenant_id column; refusing insert without stamping' % table
            )
        return '', []
    if data_source is None and strict:
        raise TenantScopeMisuseError(
            'tenant_insert_parts requires data_source in strict mode'
        )
    return ', tenant_id', [_resolve_tenant_id(tenant_id)]


def tenant_values_parts(
    data_source: Any, table: str, *, tenant_id: Optional[int] = None
) -> Tuple[str, list]:
    """VALUES 占位片段：``(', ?', [tid])``；判据与 ``tenant_insert_parts`` 同源。"""
    strict = _strict()
    _require_tenant_table(table, strict)
    if data_source is not None and not has_tenant_column(data_source, table):
        if strict:
            raise TenantScopeMisuseError(
                'table %r has no tenant_id column; refusing insert without stamping' % table
            )
        return '', []
    if data_source is None and strict:
        raise TenantScopeMisuseError(
            'tenant_values_parts requires data_source in strict mode'
        )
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
        tenant_id = _resolve_tenant_id(None)
    return rewrite_sql(
        sql, list(params or ()), tenant_id=tenant_id, mode='enforce',
        data_source=data_source)


def tenant_scoped_query(data_source: Any, sql: str,
                        params: Optional[Sequence[Any]] = None,
                        tenant_id: Optional[int] = None) -> List[dict]:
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
