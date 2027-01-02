# -*- coding: utf-8 -*-
"""PostgreSQL 方言策略（Phase 1.6 WP6.2 / WP9.1 / G-1 M2-A）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.11.2 N4、WP6.2、WP9.1

职责:
- 定义 PG 禁用 SQL 规则的单一来源（运行时 + 迁移共用，含 RESET/DISCARD）；
- 方言改写逻辑全部委托共享纯函数库 ``meta.core.pg_dialect_compat``；
- 类型映射委托 ``SchemaDDLProvider``（唯一类型表 PG_TYPE_MAPPING）；
- 提供 ``DialectStrategy`` introspection 与旧原生符号的兼容导出。
"""

from __future__ import annotations

import re
from typing import Any, Callable, List, Mapping, Optional, Tuple

from meta.core.backend_contracts import (
    BACKEND_PG,
    ColumnInfo,
    ForbiddenSqlPattern,
    select_forbidden_patterns,
)
from meta.core.pg_dialect_compat import ddl as _compat_ddl
from meta.core.pg_dialect_compat import dml as _compat_dml
from meta.core.pg_dialect_compat import functions as _compat_functions
from meta.core.pg_dialect_compat import params as _compat_params
from meta.core.pg_dialect_compat import pipeline as _compat_pipeline
from meta.core.pg_dialect_compat import pragma as _compat_pragma
from meta.core.schema_ddl import PG_TYPE_MAPPING

__all__ = [
    'PGDialectStrategy',
    'PGBOUNCER_FORBIDDEN_SQL_PATTERNS',
    'PG_INCOMPATIBLE_SQL_PATTERNS',
    'create_provider',
    'pgbouncer_transaction_pooling_violation',
    'translate_sql_to_postgres',
    'translate_sqlite_ddl_to_postgres',
]

_RULE_REASON = 'PgBouncer transaction pooling / 迁移 PG 兼容红线'
_RULE_REMOVAL_PHASE = 'Phase 4'

_FORBIDDEN_RULES: Tuple[ForbiddenSqlPattern, ...] = (
    ForbiddenSqlPattern(
        id='pg.runtime.session_set',
        regex=r'^\s*SET\s+(?!LOCAL\b|TRANSACTION\b|CONSTRAINTS\b)',
        reason=_RULE_REASON,
        scope='runtime',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label='session-level SET',
        flags=re.I,
    ),
    ForbiddenSqlPattern(
        id='pg.runtime.session_reset_discard',
        regex=r'^\s*(?:RESET|DISCARD)\b',
        reason=_RULE_REASON,
        scope='runtime',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label='session-level RESET/DISCARD',
        flags=re.I,
    ),
    ForbiddenSqlPattern(
        id='pg.runtime.session_advisory_lock',
        regex=r'\bpg_(?:try_)?advisory_(?:un)?lock(?:_all)?\s*\(',
        reason=_RULE_REASON,
        scope='runtime',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label='session-level pg_advisory_lock()',
        flags=re.I,
    ),
    ForbiddenSqlPattern(
        id='pg.migration.autoincrement',
        regex=r'\bAUTOINCREMENT\b',
        reason=_RULE_REASON,
        scope='migration',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label='AUTOINCREMENT',
        flags=re.I,
    ),
    ForbiddenSqlPattern(
        id='pg.migration.pragma',
        regex=r'\bPRAGMA\b',
        reason=_RULE_REASON,
        scope='migration',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label='PRAGMA',
        flags=re.I,
    ),
    ForbiddenSqlPattern(
        id='pg.migration.sqlite_master',
        regex=r'\bsqlite_master\b',
        reason=_RULE_REASON,
        scope='migration',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label='sqlite_master',
        flags=re.I,
    ),
    ForbiddenSqlPattern(
        id='pg.migration.insert_or',
        regex=r'\bINSERT\s+OR\s+(?:REPLACE|IGNORE)\b',
        reason=_RULE_REASON,
        scope='migration',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label='INSERT OR REPLACE/IGNORE',
        flags=re.I,
    ),
    ForbiddenSqlPattern(
        id='pg.migration.sqlite_now',
        regex=r'\bdatetime\s*\(\s*[\'"]now[\'"]',
        reason=_RULE_REASON,
        scope='migration',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label="datetime('now')",
        flags=re.I,
    ),
    ForbiddenSqlPattern(
        id='pg.migration.strftime',
        regex=r'\bstrftime\s*\(',
        reason=_RULE_REASON,
        scope='migration',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label='strftime()',
        flags=re.I,
    ),
    ForbiddenSqlPattern(
        id='pg.migration.session_set',
        regex=r'^\s*SET\s+(?!LOCAL\b|TRANSACTION\b|CONSTRAINTS\b)',
        reason=_RULE_REASON,
        scope='migration',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label='session-level SET (use SET LOCAL)',
        flags=re.I | re.M,
    ),
    ForbiddenSqlPattern(
        id='pg.migration.session_advisory_lock',
        regex=r'\bpg_(?:try_)?advisory_(?:un)?lock(?:_all)?\s*\(',
        reason=_RULE_REASON,
        scope='migration',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label='session-level pg_advisory_lock() (use pg_advisory_xact_lock)',
        flags=re.I,
    ),
    ForbiddenSqlPattern(
        id='pg.migration.session_reset_discard',
        regex=r'^\s*(?:RESET|DISCARD)\b',
        reason=_RULE_REASON,
        scope='migration',
        backend=BACKEND_PG,
        removal_phase=_RULE_REMOVAL_PHASE,
        label='session-level RESET/DISCARD',
        flags=re.I | re.M,
    ),
)

# 兼容旧常量视图（派生只读；唯一规则源为 _FORBIDDEN_RULES）
PGBOUNCER_FORBIDDEN_SQL_PATTERNS: Tuple[ForbiddenSqlPattern, ...] = tuple(
    item for item in _FORBIDDEN_RULES if item.scope == 'runtime'
)
PG_INCOMPATIBLE_SQL_PATTERNS: Tuple[ForbiddenSqlPattern, ...] = tuple(
    item for item in _FORBIDDEN_RULES if item.scope == 'migration'
)


def forbidden_patterns(scope: str = 'both') -> Tuple[ForbiddenSqlPattern, ...]:
    return select_forbidden_patterns(_FORBIDDEN_RULES, scope)


def pgbouncer_transaction_pooling_violation(sql: str) -> Optional[str]:
    """返回违反 PgBouncer 事务池契约的标签；合规返回 None。"""
    if not sql:
        return None
    for rule in forbidden_patterns('runtime'):
        if rule.search(sql):
            return rule.display_label
    return None


# 适配器输入归一/解析用胶水正则（方言规则正则唯一定义在共享库）
_SORTABLE_INDEX_SUFFIX = re.compile(r':\d+$')
_PGAD_TABLE_REF_RE = re.compile(
    r'\b(?:FROM|JOIN|UPDATE|INTO)\s+("?[A-Za-z_][A-Za-z0-9_]*"?)', re.I)
_PG_DDL_PREFIX_RE = re.compile(r'\s*(?:CREATE|ALTER|DROP|TRUNCATE)\b', re.I)


def translate_sql_to_postgres(sql: str, has_params: bool = True) -> str:
    """把 SQLite 风格 ``?`` 占位符 SQL 转为 psycopg2 可执行 SQL（共享库委托）。"""
    return _compat_functions.normalize_sql(sql, has_params=has_params)


def translate_sqlite_ddl_to_postgres(sql: str) -> str:
    """把 SQLite 风格 DDL 的自增主键改写为 PG 等价语义（共享库委托）。"""
    return _compat_ddl.rewrite_ddl(sql)


class PGDialectStrategy:
    """PostgreSQL 方言策略（薄委托共享方言库）。"""

    backend = BACKEND_PG

    # 常用编译正则（供 adapter 复用，避免在 adapter 内新增 re.compile）
    ddl_create_table_re = _compat_ddl._CREATE_TABLE_RE
    ddl_auto_pk_re = _compat_ddl._AUTO_PK_RE
    insert_or_re = _compat_dml.INSERT_OR_RE
    insert_cols_re = _compat_dml.INSERT_COLS_RE
    insert_into_re = _compat_dml.INSERT_INTO_RE
    insert_table_cols_re = _compat_dml.INSERT_TABLE_COLS_RE
    conflict_do_update_re = _compat_dml.CONFLICT_DO_UPDATE_RE
    pragma_table_info_re = _compat_pragma._PRAGMA_PATTERNS['table_info']
    sqlite_now_re = _compat_functions._SQLITE_NOW_RE
    ifnull_re = _compat_functions._IFNULL_RE
    on_conflict_re = _compat_dml.ON_CONFLICT_RE
    returning_re = _compat_dml.RETURNING_RE
    ddl_prefix_re = _PG_DDL_PREFIX_RE
    pgad_insert_values_re = _compat_dml.INSERT_VALUES_RE
    pgad_update_set_re = _compat_dml.UPDATE_SET_RE
    pgad_table_ref_re = _PGAD_TABLE_REF_RE
    bool_literal_precheck_re = _compat_dml.BOOL_LITERAL_PRECHECK_RE
    update_set_split_re = _compat_params.UPDATE_SET_SPLIT_RE
    update_assign_re = _compat_params.UPDATE_ASSIGN_RE
    placeholder_re = _compat_params.PLACEHOLDER_RE
    param_col_compare_re = _compat_params.PARAM_COL_COMPARE_RE
    sortable_index_suffix = _SORTABLE_INDEX_SUFFIX
    table_info_sql = _compat_pragma.TABLE_INFO_SQL
    dollar_quote_re = _compat_functions._DOLLAR_QUOTE_RE

    def forbidden_patterns(
        self, scope: str = 'both'
    ) -> Tuple[ForbiddenSqlPattern, ...]:
        return select_forbidden_patterns(_FORBIDDEN_RULES, scope)

    def normalize_sql(self, sql: str, has_params: bool = True) -> str:
        return _compat_functions.normalize_sql(sql, has_params=has_params)

    def translate_statement(self, sql: str, has_params: bool = True) -> str:
        return _compat_functions.normalize_sql(sql, has_params=has_params)

    def type_mapping(self) -> Mapping[Any, str]:
        return PG_TYPE_MAPPING

    def introspect_columns(self, conn: Any, table: str) -> Tuple[ColumnInfo, ...]:
        cur = conn.cursor()
        try:
            cur.execute(_compat_pragma.TABLE_INFO_SQL, (table,))
            rows = cur.fetchall()
        finally:
            close = getattr(cur, 'close', None)
            if callable(close):
                close()
        return tuple(
            ColumnInfo(
                cid=int(row[0]),
                name=str(row[1]),
                type=str(row[2] or ''),
                notnull=int(row[3] or 0),
                dflt_value=row[4] if len(row) > 4 else None,
                pk=int(row[5] or 0) if len(row) > 5 else 0,
            )
            for row in rows
        )

    # -- 兼容旧模块级 helper 的方法入口 ---------------------------------
    def parse_pragma_table_info(self, command: str) -> Optional[str]:
        return _compat_pragma.parse_table_info(command)

    def placeholders_to_question(self, sql: str) -> str:
        return _compat_functions.normalize_placeholders_in(sql)

    def translate_ddl(self, sql: str) -> str:
        return _compat_ddl.rewrite_ddl(sql)

    def rewrite_now_and_ifnull(self, sql: str) -> str:
        return _compat_functions.rewrite_now_ifnull(sql)

    def qualify_on_conflict_columns(self, sql: str) -> str:
        return _compat_dml.qualify_on_conflict(sql)

    def rewrite_rowid(self, sql: str) -> str:
        return _compat_functions.rewrite_rowid(sql)

    def rewrite_sqlite_functions(self, sql: str) -> str:
        return _compat_functions.rewrite_sqlite_functions(sql)

    def rewrite_bool_compare(self, sql: str, names) -> str:
        return _compat_dml.rewrite_bool_compare(sql, names)

    def normalize_value(self, value: Any) -> Any:
        return _compat_params.normalize_value(value, 'production')

    # -- WP9.2 稳定 key 对应方法：INSERT OR / RETURNING / SAVEPOINT 共享库委托 --
    def append_clause(self, sql: str, clause: str) -> str:
        """在 SQL 主体（去尾分号）后追加一个子句。"""
        return _compat_dml.append_clause(sql, clause)

    def rewrite_insert_or(
        self,
        command: str,
        conflict_target_resolver: Optional[Callable[[str, List[str]], List[str]]] = None,
    ) -> str:
        """SQLite ``INSERT OR IGNORE/REPLACE`` → PG ``ON CONFLICT`` 等价写法。"""
        return _compat_dml.rewrite_insert_or(command, conflict_target_resolver)

    def rewrite_returning_id(
        self,
        command: str,
        has_id_column: Optional[Callable[[str], bool]] = None,
    ) -> Tuple[str, bool]:
        """无 RETURNING 的 INSERT 自动追加 ``RETURNING id`` 以支持 lastrowid。"""
        return _compat_dml.rewrite_returning_id(command, has_id_column)

    def execute_with_savepoint(self, target: Any, sql: str, args: Any) -> None:
        """执行单条语句；事务内用独立游标包 SAVEPOINT，使被吞掉的失败语句
        不污染整个事务（对齐 SQLite 单语句失败不中止事务的语义）。
        """
        if (
            getattr(target, '_in_transaction', False)
            and getattr(target, '_tx_conn', None) is not None
        ):
            if getattr(target, '_sp_cursor', None) is None:
                target._sp_cursor = target._tx_conn.cursor()
            target._sp_seq += 1
            sp = 'pgsave_%d' % target._sp_seq
            sp_begin, sp_rollback, sp_release = _compat_pipeline.savepoint_statements(sp)
            try:
                target._sp_cursor.execute(sp_begin)
            except Exception:  # noqa: BLE001
                # psycopg2 不会为 SAVEPOINT 自动发 BEGIN：首语句前显式开启
                target._sp_cursor.execute('BEGIN')
                target._sp_cursor.execute(sp_begin)
            try:
                if args is not None:
                    target._cursor.execute(sql, args)
                else:
                    target._cursor.execute(sql)
            except Exception:
                try:
                    target._sp_cursor.execute(sp_rollback)
                    target._sp_cursor.execute(sp_release)
                except Exception:  # noqa: BLE001
                    pass
                raise
            try:
                target._sp_cursor.execute(sp_release)
            except Exception:  # noqa: BLE001
                pass
            return
        if args is not None:
            target._cursor.execute(sql, args)
        else:
            target._cursor.execute(sql)


_SINGLETON = PGDialectStrategy()


def create_provider() -> PGDialectStrategy:
    """profile provider 工厂（meta.core.dialect_strategies.pg:create_provider）。"""
    return _SINGLETON
