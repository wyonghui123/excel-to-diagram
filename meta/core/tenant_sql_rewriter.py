# -*- coding: utf-8 -*-
"""SQL 租户谓词改写器（T5.1）

依据：docs/specs/spec-tenant-model-2026-11-17/spec-low-invasiveness.md §4

目标：把 raw SQL 的租户过滤从「每个调用点手工加谓词」下沉到统一执行入口。
本模块只做**纯函数式改写**，不执行 SQL、不碰连接、不影响事务。

模式（环境变量 ``TENANT_SQL_REWRITE``）：
    off      关闭（显式设置才生效）
    shadow   只记录改写结果，返回原 SQL（默认：采集覆盖率）
    enforce  返回改写后的 SQL；缺少租户值时拒绝

错误类型继承 ``BaseException``：现有代码大量使用 ``except Exception``，
安全边界错误不允许被静默吞掉（spec §4.7）。
"""

from __future__ import annotations

import atexit
import json
import logging
import os
import re
import sys
from functools import lru_cache
from typing import Any, List, Optional, Sequence, Tuple

import sqlglot
from sqlglot import exp

from meta.core.backend_contracts import ENV_TENANT_SQL_REWRITE
from meta.core.tenancy import TENANT_SCOPED_TABLES
from meta.core.tenant_errors import (
    TenantContextMissingError,
    TenantEnforcementError,
    TenantRewriteError,
)
from meta.core.tenant_sql_guard import has_tenant_column

logger = logging.getLogger(__name__)

MODE_ENV = ENV_TENANT_SQL_REWRITE
MODE_OFF = 'off'
MODE_SHADOW = 'shadow'
MODE_ENFORCE = 'enforce'
_MODES = (MODE_OFF, MODE_SHADOW, MODE_ENFORCE)

MAX_SQL_LENGTH = 20 * 1024
CACHE_SIZE = 4096
SHADOW_LOG_LIMIT = 500

_STATS = {'calls': 0, 'skipped': 0, 'rewritten': 0, 'failed': 0, 'skipped_no_column': 0}
_SHADOW_SEEN: set = set()


def get_rewrite_stats() -> dict:
    """T5.2 shadow 采集：调用数 / 跳过数 / 可改写数 / 失败数（近似值）。"""
    return dict(_STATS)


def reset_rewrite_stats() -> None:
    for key in _STATS:
        _STATS[key] = 0
    _SHADOW_SEEN.clear()


if os.environ.get('TENANT_SQL_REWRITE_STATS'):
    atexit.register(
        lambda: print('[TenantSqlRewrite][stats] ' + json.dumps(get_rewrite_stats()), file=sys.stderr)
    )



# TenantEnforcementError / TenantRewriteError / TenantContextMissingError 定义在
# meta.core.tenant_errors（SSOT），此处导入并保持旧导入路径可用。


# 快速判断是否可能涉及租户表；命中才进入解析器。
_TABLE_REF_RE = re.compile(
    r'\b(DELETE\s+FROM|FROM|JOIN|INTO|UPDATE)\s+"{0,1}([A-Za-z_][\w$]*)"{0,1}',
    re.IGNORECASE,
)
# DDL/PRAGMA/ATTACH/VACUUM 等不进入改写器（spec §4.4 白名单）。
_DML_START_RE = re.compile(r'^\s*(SELECT|WITH|INSERT|UPDATE|DELETE)\b', re.IGNORECASE)
_TENANT_TABLES_LOWER = frozenset(t.lower() for t in TENANT_SCOPED_TABLES)


def _mode(value: Optional[str] = None) -> str:
    mode = (value or os.environ.get(MODE_ENV, MODE_SHADOW)).strip().lower()
    if mode not in _MODES:
        logger.warning('[TenantSqlRewrite] unknown mode=%r, fallback to off', mode)
        return MODE_OFF
    return mode


def _mentions_tenant_table(sql: str) -> bool:
    for match in _TABLE_REF_RE.finditer(sql):
        if match.group(2).lower() in _TENANT_TABLES_LOWER:
            return True
    return False


def _tenant_tables_in(sql: str) -> set:
    return {
        match.group(2).lower()
        for match in _TABLE_REF_RE.finditer(sql)
        if match.group(2).lower() in _TENANT_TABLES_LOWER
    }


def _has_tenant_predicate(select: exp.Expression, alias: str) -> bool:
    where = select.args.get('where')
    if where is None:
        return False
    for column in where.find_all(exp.Column):
        if column.name.lower() != 'tenant_id':
            continue
        table = (column.table or '').lower()
        if table in ('', alias.lower()):
            return True
    return False


def _tenant_condition(alias: str, tenant_id: Optional[int] = None) -> exp.Expression:
    """租户谓词。

    enforce 模式（tenant_id 已知）内联整数：占位符在子查询 / ORDER BY / LIMIT
    等位置会打乱参数顺序，内联可彻底规避；tenant_id 为 None（shadow）才回退占位符。
    """
    if tenant_id is None:
        value: exp.Expression = exp.Placeholder()
    else:
        value = exp.Literal.number(int(tenant_id))
    return exp.EQ(
        this=exp.column('tenant_id', table=alias),
        expression=value,
    )


def _from_tables(select: exp.Expression) -> List[exp.Expression]:
    from_ = select.args.get('from_')
    if from_ is None:
        return []
    tables = list(from_.expressions)
    if not tables and from_.this is not None:
        tables.append(from_.this)
    return tables


def _tenant_join_condition(alias: str, tenant_id: Optional[int]):
    """外连接右表谓词：有租户值时内联整数，避免占位符落到 ON 中打乱参数顺序。"""
    if tenant_id is None:
        return _tenant_condition(alias), True
    return exp.EQ(
        this=exp.column('tenant_id', table=alias),
        expression=exp.Literal.number(int(tenant_id)),
    ), False


def _rewrite_selects(expression: exp.Expression, counter: List[int],
                     skip: frozenset, tenant_id: Optional[int] = None) -> None:
    # counter[0] = 新增谓词总数；counter[1] = 新增占位符个数（决定参数追加量）
    for select in expression.find_all(exp.Select):
        for table in _from_tables(select):
            if not isinstance(table, exp.Table):
                continue
            name = table.name
            if not name or name.lower() not in _TENANT_TABLES_LOWER:
                continue
            if name.lower() in skip:
                continue
            alias = table.alias_or_name
            if _has_tenant_predicate(select, alias):
                continue
            select.where(_tenant_condition(alias, tenant_id), copy=False)
            counter[0] += 1
            if tenant_id is None:
                counter[1] += 1

        for join in select.args.get('joins') or []:
            table = join.this
            if not isinstance(table, exp.Table):
                continue
            name = table.name
            if not name or name.lower() not in _TENANT_TABLES_LOWER:
                continue
            if name.lower() in skip:
                continue
            alias = table.alias_or_name
            if _has_tenant_predicate(select, alias):
                continue
            side = str(join.args.get('side') or '').upper()
            if side in ('LEFT', 'FULL'):
                # 左外连接：右表谓词必须进 ON，否则 WHERE 会过滤掉未匹配行
                cond, uses_placeholder = _tenant_join_condition(alias, tenant_id)
                join.on(cond, copy=False)
                counter[0] += 1
                if uses_placeholder:
                    counter[1] += 1
            else:
                select.where(_tenant_condition(alias, tenant_id), copy=False)
                counter[0] += 1
                if tenant_id is None:
                    counter[1] += 1


def _rewrite_mutations(expression: exp.Expression, counter: List[int], skip: frozenset,
                       tenant_id: Optional[int] = None) -> None:
    for update in expression.find_all(exp.Update):
        table = update.this
        if isinstance(table, exp.Table) and table.name.lower() in _TENANT_TABLES_LOWER:
            if table.name.lower() in skip:
                continue
            if not _has_tenant_predicate(update, table.alias_or_name):
                update.where(_tenant_condition(table.alias_or_name, tenant_id), copy=False)
                counter[0] += 1
                if tenant_id is None:
                    counter[1] += 1

    for delete in expression.find_all(exp.Delete):
        table = delete.this
        if isinstance(table, exp.Table) and table.name.lower() in _TENANT_TABLES_LOWER:
            if table.name.lower() in skip:
                continue
            if not _has_tenant_predicate(delete, table.alias_or_name):
                delete.where(_tenant_condition(table.alias_or_name, tenant_id), copy=False)
                counter[0] += 1
                if tenant_id is None:
                    counter[1] += 1


def _rewrite_insert(expression: exp.Expression, counter: List[int], skip: frozenset,
                    tenant_id: Optional[int] = None) -> None:
    for insert in expression.find_all(exp.Insert):
        target = insert.this
        table = target if isinstance(target, exp.Table) else target.this
        if not isinstance(table, exp.Table):
            continue
        if table.name.lower() not in _TENANT_TABLES_LOWER:
            continue
        if table.name.lower() in skip:
            continue

        columns = target.expressions if isinstance(target, exp.Schema) else []
        if not columns:
            raise TenantRewriteError(
                'INSERT without column list cannot be safely augmented: %s' % table.name
            )
        if any(col.name.lower() == 'tenant_id' for col in columns):
            continue
        if not isinstance(target, exp.Schema):
            raise TenantRewriteError('unexpected INSERT target: %r' % (target,))
        target.append('expressions', exp.column('tenant_id'))

        source = insert.expression
        if tenant_id is None:
            value: exp.Expression = exp.Placeholder()
        else:
            value = exp.Literal.number(int(tenant_id))
        if isinstance(source, exp.Values):
            for row in source.expressions:
                if isinstance(row, exp.Tuple):
                    row.append('expressions', value.copy())
        elif isinstance(source, exp.Select):
            source.append('expressions', value.copy())
        else:
            raise TenantRewriteError('unsupported INSERT source: %r' % (source,))
        counter[0] += 1
        if tenant_id is None:
            counter[1] += 1


@lru_cache(maxsize=CACHE_SIZE)
def _rewrite_sql_text(sql: str, skip: frozenset = frozenset(),
                      tenant_id: Optional[int] = None) -> Tuple[str, int, int]:
    """把 SQL 文本改写为含租户谓词的版本。

    返回 (改写后 SQL, 新增谓词总数, 新增占位符个数)。enforce 模式注入的租户值
    一律内联整数（占位符个数为 0），仅 shadow 模式（tenant_id=None）用占位符；
    缓存 key 含 tenant_id 以覆盖内联值。
    """
    if len(sql) > MAX_SQL_LENGTH:
        raise TenantRewriteError('SQL too large to rewrite: %d bytes' % len(sql))
    if not _DML_START_RE.match(sql):
        return sql, 0, 0

    try:
        statements = sqlglot.parse(sql, read='sqlite')
    except Exception as e:  # noqa: BLE001 - sqlglot 抛出的解析异常类型较多
        raise TenantRewriteError('parse failed: %s' % e) from e

    statements = [s for s in statements if s is not None]
    if len(statements) != 1:
        raise TenantRewriteError('multi-statement SQL is not allowed')
    expression = statements[0]
    if isinstance(expression, exp.Block) or not isinstance(
        expression, (exp.Select, exp.Update, exp.Delete, exp.Insert, exp.Union)
    ):
        raise TenantRewriteError('unsupported statement: %s' % type(expression).__name__)

    counter = [0, 0]
    _rewrite_selects(expression, counter, skip, tenant_id)
    _rewrite_mutations(expression, counter, skip, tenant_id)
    _rewrite_insert(expression, counter, skip, tenant_id)

    if counter[0] == 0:
        return sql, 0, 0
    return expression.sql(dialect='sqlite'), counter[0], counter[1]


class TenantSqlRewriter:
    """统一 SQL 租户谓词改写入口（纯函数）。"""

    def rewrite(
        self,
        sql: str,
        params: Optional[Sequence[Any]] = None,
        tenant_id: Optional[int] = None,
        mode: Optional[str] = None,
        data_source: Any = None,
    ) -> Tuple[str, list]:
        params_list = list(params or [])
        current_mode = _mode(mode)
        _STATS['calls'] += 1
        if current_mode == MODE_OFF or not sql or not _mentions_tenant_table(sql):
            _STATS['skipped'] += 1
            return sql, params_list

        if current_mode == MODE_ENFORCE and tenant_id is None:
            raise TenantContextMissingError(
                'tenant context is required to execute tenant-scoped SQL'
            )

        skip = frozenset()
        if data_source is not None:
            missing = {
                table
                for table in _tenant_tables_in(sql)
                if not has_tenant_column(data_source, table)
            }
            if missing:
                _STATS['skipped_no_column'] += 1
                logger.warning(
                    '[TenantSqlRewrite] tenant column missing, table skipped: %s',
                    ','.join(sorted(missing)),
                )
                skip = frozenset(missing)

        try:
            rewritten, injected, placeholders = _rewrite_sql_text(sql, skip, tenant_id)
        except TenantEnforcementError:
            _STATS['failed'] += 1
            if current_mode == MODE_ENFORCE:
                raise
            logger.warning('[TenantSqlRewrite] shadow rewrite failed, execute original: %s', sql)
            return sql, params_list

        if injected == 0:
            _STATS['skipped'] += 1
            return sql, params_list

        _STATS['rewritten'] += 1
        if current_mode == MODE_SHADOW:
            if len(_SHADOW_SEEN) < SHADOW_LOG_LIMIT and sql not in _SHADOW_SEEN:
                _SHADOW_SEEN.add(sql)
                logger.warning('[TenantSqlRewrite] shadow: %s -> %s', sql, rewritten)
            return sql, params_list

        return rewritten, params_list + [tenant_id] * placeholders


_default_rewriter = TenantSqlRewriter()


def rewrite_sql(
    sql: str,
    params: Optional[Sequence[Any]] = None,
    tenant_id: Optional[int] = None,
    mode: Optional[str] = None,
    data_source: Any = None,
) -> Tuple[str, list]:
    """模块级快捷入口，供执行器接线（T5.2）使用。"""
    return _default_rewriter.rewrite(sql, params, tenant_id, mode, data_source)
