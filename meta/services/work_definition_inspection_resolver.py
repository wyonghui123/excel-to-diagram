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
from meta.core.tenant_sql_guard import (
    apply_tenant_scope, tenant_condition, tenant_scoped_query,
)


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


#: 计划行 → 检验行快照投影（与 historical quality_inspection_service._plan_lines 一致）
_PLAN_LINE_PROJECTION = (
    'SELECT l.line_no, l.characteristic_id, '
    'l.target_value AS override_target, '
    'l.lower_limit AS override_lower, l.upper_limit AS override_upper, '
    'l.uom_id, l.is_required, '
    # P2-1/P2-5：计划行抽样覆盖字段（与 QualityInspectionService.PLAN_COLUMNS 同源）
    'l.sampling_method, l.sample_size, l.sample_qty_per_unit, '
    'l.sampling_percentage, l.sampling_standard_code, '
    'l.sampling_standard_edition, l.inspection_level, l.aql, '
    'c.code AS characteristic_code, c.name AS characteristic_name, '
    'c.data_type, c.severity, c.target_value, c.lower_limit, '
    'c.upper_limit, c.uom_id AS default_uom_id '
    'FROM inspection_plan_lines l '
    'JOIN inspection_characteristics c ON c.id = l.characteristic_id '
    'WHERE '
)


def _execute_plan_line_query(data_source: Any, where_sql: str,
                             params: List[Any]) -> List[Dict[str, Any]]:
    """执行计划行投影查询（唯一 SQL/租户条件实现）；支持 DataSource / sqlite conn。"""
    l_clause, l_extra = tenant_condition(
        'inspection_plan_lines', data_source, column_prefix='l.')
    c_clause, c_extra = tenant_condition(
        'inspection_characteristics', data_source, column_prefix='c.')
    sql = _PLAN_LINE_PROJECTION + where_sql
    all_params = list(params)
    if l_clause:
        sql += ' AND ' + l_clause
        all_params += list(l_extra)
    if c_clause:
        sql += ' AND ' + c_clause
        all_params += list(c_extra)
    sql += ' ORDER BY l.line_no'
    if hasattr(data_source, 'query'):
        rows = data_source.query(sql, all_params)
        return [dict(row) for row in (rows or [])]
    if isinstance(data_source, sqlite3.Connection):
        cursor = data_source.execute(sql, tuple(all_params))
        columns = [item[0] for item in (cursor.description or [])]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]
    return []


def _fetch_approved_plan_lines(data_source: Any, where_sql: str,
                               params: List[Any]) -> List[Dict[str, Any]]:
    """按 approved 计划读取计划行（含 JOIN，租户谓词按别名限定）。"""
    sql = (
        'SELECT l.* FROM inspection_plan_lines l '
        'JOIN inspection_plans p ON p.id = l.plan_id '
        "WHERE p.status = 'approved' AND " + where_sql)
    if hasattr(data_source, 'query'):
        return [dict(row) for row in (
            tenant_scoped_query(data_source, sql, list(params)) or [])]
    if isinstance(data_source, sqlite3.Connection):
        all_params = list(params)
        for table, prefix in (('inspection_plan_lines', 'l.'),
                              ('inspection_plans', 'p.')):
            clause, extra = tenant_condition(
                table, data_source, column_prefix=prefix)
            if clause:
                sql += ' AND ' + clause
                all_params += list(extra)
        cursor = data_source.execute(sql, tuple(all_params))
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
        # 真 schema 列为 definition_id；历史精简夹具可能用 work_definition_id。
        for owner_col in ('definition_id', 'work_definition_id'):
            try:
                ops = _scoped_fetch(
                    data_source,
                    'SELECT id, %s AS owner_definition_id '
                    'FROM work_definition_operations WHERE id = ?' % owner_col,
                    [work_definition_operation_id],
                    'work_definition_operations')
                break
            except Exception:  # noqa: BLE001 - 精简夹具 fail-open
                ops = []
        if ops:
            definition_id = ops[0].get('owner_definition_id')
    result['work_definition_id'] = definition_id

    try:
        operation_lines = _fetch_approved_plan_lines(
            data_source, 'l.operation_id = ?', [work_definition_operation_id])
    except Exception:  # noqa: BLE001 - 缺表/缺列 fail-open
        operation_lines = []
    definition_lines: List[Dict[str, Any]] = []
    if definition_id not in (None, ''):
        try:
            definition_lines = _fetch_approved_plan_lines(
                data_source,
                'l.work_definition_id = ? '
                'AND (l.operation_id IS NULL OR l.operation_id = 0)',
                [definition_id])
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


def resolve_plan_lines_for_plan(
        data_source: Any, plan_id: Any,
        work_definition_operation_id: Any = None) -> List[Dict[str, Any]]:
    """读取计划行投影（唯一实现）。

    不传工序：返回该 plan 全部行（既有行为不变）。
    传工序：按 ``resolve_plan_lines_for_operation`` 的 approved 绑定结果过滤
    （plan 不在绑定结果中 → 空；仅工序行或所属工艺定义行）。
    """
    if data_source is None or plan_id in (None, ''):
        return []
    if not table_exists(data_source, 'inspection_plan_lines') \
            or not table_exists(data_source, 'inspection_characteristics'):
        return []
    where_sql = 'l.plan_id = ?'
    params: List[Any] = [plan_id]
    if work_definition_operation_id not in (None, ''):
        binding = resolve_plan_lines_for_operation(
            data_source, work_definition_operation_id)
        plan_ids = [str(value) for value in binding.get('plan_ids') or []]
        if str(plan_id) not in plan_ids:
            return []
        definition_id = binding.get('work_definition_id')
        if definition_id not in (None, ''):
            where_sql += (
                ' AND (l.operation_id = ? OR '
                '(l.work_definition_id = ? AND '
                '(l.operation_id IS NULL OR l.operation_id = 0)))')
            params.extend([work_definition_operation_id, definition_id])
        else:
            where_sql += ' AND l.operation_id = ?'
            params.append(work_definition_operation_id)
    try:
        return _execute_plan_line_query(data_source, where_sql, params)
    except Exception:  # noqa: BLE001 - 缺表/缺列 fail-open
        return []


__all__ = ['resolve_plan_lines_for_operation', 'resolve_plan_lines_for_plan']
