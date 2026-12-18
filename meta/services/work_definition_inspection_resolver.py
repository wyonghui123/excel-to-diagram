# -*- coding: utf-8 -*-
"""按工序读取已批准检验计划行（PE-M4 唯一只读解析实现）。

依据：docs/specs/spec-mes-masterdata-followup-2026-12-18.md PE-M4。
口径：
  · 仅 inspection_plans.status = 'approved'；
  · operation_lines：inspection_plan_lines.operation_id = 目标工序；
  · definition_lines：inspection_plan_lines.work_definition_id = 所属工艺
    且 operation_id 为空；
  · 不复制特性定义、不自动创建检验单；
  · 表缺失 fail-open 返回空结果。
"""
from __future__ import annotations

import sqlite3
from typing import Any, Dict, List, Optional

from meta.core.repository_support import table_exists
from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_scoped_query


def _scoped_fetch(data_source: Any, sql: str, params: List[Any],
                  table: str) -> List[Dict[str, Any]]:
    if hasattr(data_source, 'query'):
        return [dict(row) for row in (tenant_scoped_query(
            data_source, sql, params) or [])]
    if isinstance(data_source, sqlite3.Connection):
        scoped_sql, scoped_params = apply_tenant_scope(
            sql, tuple(params), table, data_source=data_source)
        cursor = data_source.execute(scoped_sql, scoped_params)
        columns = [item[0] for item in (cursor.description or [])]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]
    return []


def _empty_result(operation_id: Any) -> Dict[str, Any]:
    return {
        'work_definition_id': None,
        'operation_id': operation_id,
        'operation_lines': [],
        'definition_lines': [],
        'plan_ids': [],
    }


def resolve_plan_lines_for_operation(
        data_source: Any, work_definition_operation_id: Any) -> Dict[str, Any]:
    """按 work_definition_operation_id 解析 approved 计划行。"""
    result = _empty_result(work_definition_operation_id)
    if (data_source is None or work_definition_operation_id in (None, '')
            or not table_exists(data_source, 'inspection_plan_lines')
            or not table_exists(data_source, 'inspection_plans')):
        return result
    definition_id: Optional[Any] = None
    if table_exists(data_source, 'work_definition_operations'):
        try:
            ops = _scoped_fetch(
                data_source,
                'SELECT id, work_definition_id FROM work_definition_operations '
                'WHERE id = ?', [work_definition_operation_id],
                'work_definition_operations')
        except Exception:  # noqa: BLE001 - 精简夹具 fail-open
            ops = []
        if ops:
            definition_id = ops[0].get('work_definition_id')
    result['work_definition_id'] = definition_id

    base_sql = (
        'SELECT l.* FROM inspection_plan_lines l '
        'JOIN inspection_plans p ON p.id = l.plan_id '
        "WHERE p.status = 'approved' AND {where} ")
    try:
        operation_lines = _scoped_fetch(
            data_source,
            base_sql.format(where='l.operation_id = ?'),
            [work_definition_operation_id], 'inspection_plan_lines')
    except Exception:  # noqa: BLE001 - 缺表/缺列 fail-open
        operation_lines = []
    definition_lines: List[Dict[str, Any]] = []
    if definition_id not in (None, ''):
        try:
            definition_lines = _scoped_fetch(
                data_source,
                base_sql.format(
                    where='l.work_definition_id = ? '
                          'AND (l.operation_id IS NULL OR l.operation_id = 0)'),
                [definition_id], 'inspection_plan_lines')
        except Exception:  # noqa: BLE001 - 缺表/缺列 fail-open
            definition_lines = []

    def _sort_key(row: Dict[str, Any]):
        try:
            plan_id = int(row.get('plan_id') or 0)
        except (TypeError, ValueError):
            plan_id = 0
        try:
            line_no = int(row.get('line_no') or 0)
        except (TypeError, ValueError):
            line_no = 0
        return (plan_id, line_no, row.get('id') or 0)

    operation_lines = sorted(operation_lines, key=_sort_key)
    definition_lines = sorted(definition_lines, key=_sort_key)
    plan_ids = sorted({
        row.get('plan_id') for row in (operation_lines + definition_lines)
        if row.get('plan_id') is not None
    })
    result['operation_lines'] = operation_lines
    result['definition_lines'] = definition_lines
    result['plan_ids'] = plan_ids
    return result


__all__ = ['resolve_plan_lines_for_operation']
