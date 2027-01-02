# -*- coding: utf-8 -*-
"""固定阶段管线骨架（单次改写目标架构；M1 仅提供纯函数编排）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import ddl, dml, functions, params as params_mod
from .profile import PRODUCTION, RewriteContext
from .types import type_family

# 管线阶段固定顺序（契约：顺序不可变，测试锁定）
PIPELINE_STAGES: Tuple[str, ...] = (
    'precheck',
    'placeholders_in',
    'ddl',
    'functions',
    'dml',
    'returning_id',
    'params',
    'finalize',
    'postcheck',
)


@dataclass
class PipelineHooks:
    """调用方注入的角色化钩子（测试专属/连接状态相关能力）。"""

    pre_handle: Optional[Callable[[str, tuple, RewriteContext], Any]] = None
    postcheck: Optional[Callable[[str, tuple, RewriteContext], Any]] = None
    resolve_columns: Optional[Callable[[str], Dict[str, Dict[str, str]]]] = None
    has_id_column: Optional[Callable[[str], bool]] = None
    conflict_target_resolver: Optional[Callable[[str, List[str]], List[str]]] = None


@dataclass
class PipelineResult:
    sql: str
    params: Any
    handled: bool = False
    trace: Dict[str, bool] = field(default_factory=dict)


def savepoint_statements(name: str) -> Tuple[str, str, str]:
    """SAVEPOINT 三元语句（与生产 execute_with_savepoint 命名约定一致）。"""
    return (
        'SAVEPOINT %s' % name,
        'ROLLBACK TO SAVEPOINT %s' % name,
        'RELEASE SAVEPOINT %s' % name,
    )


def _column_maps(ctx: RewriteContext):
    tables = dict(ctx.columns or {})
    bool_names = set()
    date_names = set()
    text_names = set()
    for cols in tables.values():
        for col, dtype in (cols or {}).items():
            fam = type_family(dtype)
            if fam == 'bool':
                bool_names.add(col.lower())
            elif fam == 'date':
                date_names.add(col.lower())
            elif fam == 'text':
                text_names.add(col.lower())
    return tables, bool_names, date_names, text_names


def run_pipeline(
    sql: str,
    params: Any,
    ctx: RewriteContext,
    hooks: Optional[PipelineHooks] = None,
) -> PipelineResult:
    """按 PIPELINE_STAGES 顺序执行纯函数改写。"""
    hooks = hooks or PipelineHooks()
    profile = ctx.profile or PRODUCTION
    trace: Dict[str, bool] = {stage: False for stage in PIPELINE_STAGES}
    current_params = params

    # 1 precheck
    trace['precheck'] = True
    if hooks.pre_handle is not None:
        early = hooks.pre_handle(sql, params, ctx)
        if early is not None:
            return PipelineResult(
                sql=early[0], params=early[1], handled=True, trace=trace)
    trace['precheck'] = False

    # 2 placeholders_in
    if params:
        new_sql = functions.normalize_placeholders_in(sql)
        if new_sql != sql:
            trace['placeholders_in'] = True
        sql = new_sql

    # 3 ddl
    new_sql = ddl.rewrite_ddl(sql, profile)
    if new_sql != sql:
        trace['ddl'] = True
    sql = new_sql

    # 4 functions
    new_sql = functions.rewrite_functions(sql, profile)
    if new_sql != sql:
        trace['functions'] = True
    sql = new_sql

    # 5 dml（固定子序：insert_or → conflict → rowid → bool/date/text 字面量）
    tables, bool_names, date_names, text_names = _column_maps(ctx)
    new_sql = dml.rewrite_insert_or(sql, hooks.conflict_target_resolver)
    if new_sql != sql:
        trace['dml'] = True
    sql = new_sql
    new_sql = dml.qualify_on_conflict(sql)
    if new_sql != sql:
        trace['dml'] = True
    sql = new_sql
    new_sql = functions.rewrite_rowid(sql)
    if new_sql != sql:
        trace['dml'] = True
    sql = new_sql
    if bool_names:
        if profile.bool_compare_strict:
            if dml.BOOL_LITERAL_PRECHECK_RE.search(sql):
                new_sql = dml.rewrite_bool_compare(sql, bool_names)
                if new_sql != sql:
                    trace['dml'] = True
                sql = new_sql
        else:
            new_sql = dml.rewrite_bool_compare_test(sql, bool_names)
            if new_sql != sql:
                trace['dml'] = True
            sql = new_sql
    if profile.bool_insert_literals and tables:
        table_types = {}
        for cols in tables.values():
            for col, dtype in (cols or {}).items():
                table_types.setdefault(col.lower(), dtype)
        new_sql = dml.rewrite_bool_insert_literals(sql, table_types)
        if new_sql != sql:
            trace['dml'] = True
        sql = new_sql
    if profile.nullif_empty_rewrite:
        new_sql = dml.rewrite_nullif_empty(sql)
        if new_sql != sql:
            trace['dml'] = True
        sql = new_sql
    if profile.date_empty_compare and date_names:
        new_sql = dml.rewrite_date_empty(sql, date_names)
        if new_sql != sql:
            trace['dml'] = True
        sql = new_sql
    if profile.nullable_text_affinity and text_names:
        new_sql = dml.rewrite_text_affinity(sql, text_names)
        if new_sql != sql:
            trace['dml'] = True
        sql = new_sql

    # 6 returning_id
    if hooks.has_id_column is not None:
        new_sql, appended = dml.rewrite_returning_id(
            sql, hooks.has_id_column)
        if appended:
            trace['returning_id'] = True
        sql = new_sql

    # 7 params
    column_types = hooks.resolve_columns(sql) if hooks.resolve_columns else tables
    new_params = params_mod.coerce_params(
        sql,
        current_params,
        column_types=column_types,
        style=profile.param_style,
        bool_names=bool_names or None,
        date_names=date_names or None,
        text_cols=text_names or None,
    )
    if new_params != current_params:
        trace['params'] = True
    current_params = new_params

    # 8 finalize
    new_sql = functions.finalize_sql(
        sql, has_params=bool(current_params))
    if new_sql != sql:
        trace['finalize'] = True
    sql = new_sql

    # 9 postcheck
    if hooks.postcheck is not None:
        checked = hooks.postcheck(sql, current_params, ctx)
        if checked is not None:
            sql, current_params = checked
            trace['postcheck'] = True

    return PipelineResult(sql=sql, params=current_params, trace=trace)
