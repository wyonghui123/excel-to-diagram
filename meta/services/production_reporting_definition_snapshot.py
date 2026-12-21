# -*- coding: utf-8 -*-
"""工单工序工艺快照 + 排队等待纯函数（PE-M3 唯一实现）。

依据：docs/specs/spec-mes-masterdata-followup-2026-12-18.md PE-M3 / §2.6。
口径：
  · work_order_operation 创建时从 work_definition_operation / work_definition
    复制 revision、min/max_queue_minutes、work_definition_id 快照；
  · 写入后不随定义修订自动重算；
  · 显式传入与定义不一致的快照 → PRODUCTION_SNAPSHOT_MISMATCH；
  · 表缺失 fail-open（兼容精简夹具），表存在而工序不存在 → NOT_FOUND。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any, Dict, List, Optional

from meta.core.repository_support import table_exists
from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_scoped_query
from meta.core.interceptors.service_guard_interceptor import (
    ServiceGuardInterceptor,
)

SNAPSHOT_FIELDS = (
    'work_definition_revision', 'min_queue_minutes', 'max_queue_minutes',
)


class ProductionSnapshotError(ValueError):
    """工单工序快照错误。"""

    def __init__(self, message: str, code: str = 'PRODUCTION_SNAPSHOT_ERROR',
                 field_name: Optional[str] = None):
        super().__init__(message)
        self.code = code
        self.field_name = field_name


def _blank(value: Any) -> bool:
    return value is None or str(value).strip() == ''


def _scoped_rows(data_source: Any, sql: str, params: Optional[List[Any]] = None,
                 table: str = 'work_definition_operations') -> List[Dict[str, Any]]:
    params = list(params or [])
    if hasattr(data_source, 'query'):
        return list(tenant_scoped_query(data_source, sql, params) or [])
    if isinstance(data_source, sqlite3.Connection):
        scoped_sql, scoped_params = apply_tenant_scope(
            sql, params, table, data_source=data_source)
        cursor = data_source.execute(scoped_sql, scoped_params)
        columns = [item[0] for item in (cursor.description or [])]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]
    return []


def _as_number(value: Any) -> Optional[float]:
    if _blank(value):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _same_value(left: Any, right: Any) -> bool:
    if _blank(left) and _blank(right):
        return True
    if _blank(left) or _blank(right):
        return False
    left_num, right_num = _as_number(left), _as_number(right)
    if left_num is not None and right_num is not None:
        return abs(left_num - right_num) < 1e-9
    return str(left).strip() == str(right).strip()


def capture_operation_snapshot(data_source: Any, payload: Dict[str, Any]) -> Dict[str, Any]:
    """返回补齐/校验快照字段后的 payload 副本；不写库。"""
    normalized = dict(payload or {})
    operation_id = normalized.get('work_definition_operation_id')
    if _blank(operation_id):
        return normalized
    if not table_exists(data_source, 'work_definition_operations'):
        return normalized
    ops = _scoped_rows(
        data_source,
        'SELECT id, work_definition_id, min_queue_minutes, max_queue_minutes '
        'FROM work_definition_operations WHERE id = ?',
        [operation_id], 'work_definition_operations')
    if not ops:
        raise ProductionSnapshotError(
            '来源工序不存在: %s' % operation_id,
            'PRODUCTION_DEFINITION_NOT_FOUND', 'work_definition_operation_id')
    source = ops[0]
    parent_id = source.get('work_definition_id')
    revision = None
    if not _blank(parent_id) and table_exists(data_source, 'work_definitions'):
        defs = _scoped_rows(
            data_source,
            'SELECT id, revision FROM work_definitions WHERE id = ?',
            [parent_id], 'work_definitions')
        if defs:
            revision = defs[0].get('revision')

    expected = {
        'work_definition_id': parent_id,
        'work_definition_revision': revision,
        'min_queue_minutes': source.get('min_queue_minutes'),
        'max_queue_minutes': source.get('max_queue_minutes'),
    }
    for field in ('work_definition_id',) + SNAPSHOT_FIELDS:
        provided = normalized.get(field)
        target = expected.get(field)
        if field in ('work_definition_revision',
                     'min_queue_minutes', 'max_queue_minutes'):
            if not _blank(provided) and not _same_value(provided, target):
                raise ProductionSnapshotError(
                    '%s 与来源工序/工艺定义不一致（传入=%r，期望=%r）' % (
                        field, provided, target),
                    'PRODUCTION_SNAPSHOT_MISMATCH', field)
            normalized[field] = target
        else:
            if not _blank(provided) and not _blank(target) and not _same_value(
                    provided, target):
                raise ProductionSnapshotError(
                    'work_definition_id 与来源工序所属工艺不一致（传入=%r，期望=%r）' % (
                        provided, target),
                    'PRODUCTION_SNAPSHOT_MISMATCH', field)
            if _blank(provided):
                normalized[field] = target
    return normalized


def queue_wait_minutes(previous_finished_at: Any, started_at: Any) -> Optional[float]:
    """排队等待分钟 = (started - previous_finished) / 60；解析失败返回 None。"""
    if _blank(previous_finished_at) or _blank(started_at):
        return None

    def _parse(value: Any) -> Optional[datetime]:
        if isinstance(value, datetime):
            return value.replace(tzinfo=None)
        text = str(value).strip().replace('Z', '+00:00')
        try:
            parsed = datetime.fromisoformat(text)
            return parsed.replace(tzinfo=None)
        except ValueError:
            return None

    prev_dt = _parse(previous_finished_at)
    start_dt = _parse(started_at)
    if prev_dt is None or start_dt is None:
        return None
    return (start_dt - prev_dt).total_seconds() / 60.0


class ProductionSnapshotInterceptor(ServiceGuardInterceptor):
    """work_order_operation 创建/变更来源时自动保存工艺快照。"""

    objects = ('work_order_operation',)
    actions = ('crud_create', 'crud_update')
    guard_priority = 56
    error_types = (ProductionSnapshotError,)

    def _guard(self, context, params, old):
        op_id = params.get('work_definition_operation_id')
        if context.action == 'crud_update':
            if 'work_definition_operation_id' not in params:
                return None
            old_op = old.get('work_definition_operation_id')
            if not _blank(old_op) and _same_value(old_op, op_id):
                # 来源工序未变化：保留已有非空快照，不重算
                if not _blank(old.get('work_definition_revision')):
                    for field in SNAPSHOT_FIELDS:
                        params.setdefault(field, old.get(field))
                    return None
        if _blank(op_id):
            return None
        normalized = capture_operation_snapshot(context.data_source, params)
        for field in ('work_definition_id',) + SNAPSHOT_FIELDS:
            if not _blank(normalized.get(field)) or field in SNAPSHOT_FIELDS:
                params[field] = normalized.get(field)
        return None


__all__ = [
    'SNAPSHOT_FIELDS', 'ProductionSnapshotError',
    'capture_operation_snapshot', 'queue_wait_minutes',
    'ProductionSnapshotInterceptor',
]
