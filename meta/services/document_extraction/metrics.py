# -*- coding: utf-8 -*-
"""抽取运行指标（Spec §9.1）。

只读聚合既有两张表（attachment_extractions / attachment_extraction_fields），
不建新表、不写状态。P50/P95 用 Python 侧计算（SQLite 无 percentile 函数）。
"""

import math
from typing import Any, Dict, List, Optional

from meta.core.tenant_sql_guard import tenant_condition, tenant_scoped_query
from meta.services.document_extraction import constants as C

TABLE = 'attachment_extractions'
FIELD_TABLE = 'attachment_extraction_fields'


def _percentile(values: List[float], ratio: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, math.ceil(len(ordered) * ratio) - 1)
    return ordered[min(index, len(ordered) - 1)]


def _filters(ds, tenant_id: Optional[int], date_from: Optional[str],
             date_to: Optional[str]):
    clauses, params = [], []
    clause, clause_params = tenant_condition(TABLE, ds, tenant_id)
    if clause:
        clauses.append(clause)
        params.extend(clause_params)
    if date_from:
        clauses.append('created_at >= ?')
        params.append(date_from)
    if date_to:
        clauses.append('created_at <= ?')
        params.append('%s 23:59:59' % date_to)
    where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
    return where, tuple(params)


def _row(ds, sql, params, tenant_id: Optional[int] = None) -> Dict[str, Any]:
    rows = tenant_scoped_query(ds, sql, list(params), tenant_id=tenant_id)
    return dict(rows[0]) if rows else {}


def summary(ds, *, tenant_id: Optional[int] = None,
            date_from: Optional[str] = None,
            date_to: Optional[str] = None) -> Dict[str, Any]:
    """返回运行指标：总量/状态分布/通道分布/耗时/失败码 Top/STP。"""
    where, params = _filters(ds, tenant_id, date_from, date_to)

    total = int(_row(ds, 'SELECT COUNT(*) AS n FROM %s%s' % (TABLE, where),
                     params, tenant_id=tenant_id).get('n') or 0)

    status_rows = tenant_scoped_query(
        ds,
        'SELECT status, COUNT(*) AS n FROM %s%s GROUP BY status ORDER BY n DESC'
        % (TABLE, where), list(params), tenant_id=tenant_id)
    by_status = {row['status']: int(row['n']) for row in status_rows}

    channel_rows = tenant_scoped_query(
        ds,
        'SELECT channel, COUNT(*) AS n, '
        'SUM(CASE WHEN status = ? THEN 1 ELSE 0 END) AS succeeded, '
        'SUM(CASE WHEN status = ? THEN 1 ELSE 0 END) AS failed '
        'FROM %s%s GROUP BY channel ORDER BY n DESC'
        % (TABLE, where),
        [C.STATUS_SUCCEEDED, C.STATUS_FAILED] + list(params),
        tenant_id=tenant_id)

    duration_rows = tenant_scoped_query(
        ds,
        'SELECT channel, duration_ms FROM %s%s duration_ms IS NOT NULL'
        % (TABLE, where + ' AND' if where else ' WHERE'), list(params),
        tenant_id=tenant_id)
    durations = {}
    for row in duration_rows:
        durations.setdefault(row['channel'], []).append(float(row['duration_ms']))

    channels = []
    for row in channel_rows:
        channel_total = int(row['n'] or 0)
        values = durations.get(row['channel'], [])
        channels.append({
            'channel': row['channel'],
            'total': channel_total,
            'succeeded': int(row['succeeded'] or 0),
            'failed': int(row['failed'] or 0),
            'success_rate': round(int(row['succeeded'] or 0) / channel_total, 4)
            if channel_total else 0,
            'avg_duration_ms': round(sum(values) / len(values), 1) if values else None,
            'p50_ms': _percentile(values, 0.50),
            'p95_ms': _percentile(values, 0.95),
        })

    failure_rows = tenant_scoped_query(
        ds,
        'SELECT error_code, COUNT(*) AS n FROM %s%s status = ? '
        'AND error_code IS NOT NULL GROUP BY error_code ORDER BY n DESC LIMIT 10'
        % (TABLE, where + ' AND' if where else ' WHERE'),
        list(params) + [C.STATUS_FAILED], tenant_id=tenant_id)
    failures = [{
        'error_code': row['error_code'],
        'count': int(row['n']),
        'share': round(int(row['n']) / total, 4) if total else 0,
    } for row in failure_rows]

    drafted = int(_row(
        ds, 'SELECT COUNT(*) AS n FROM %s%s%s draft_target_id IS NOT NULL'
        % (TABLE, where, ' AND' if where else ' WHERE'), params,
        tenant_id=tenant_id).get('n') or 0)
    untouched = int(_row(
        ds,
        'SELECT COUNT(*) AS n FROM %s e%s%s e.draft_target_id IS NOT NULL '
        'AND NOT EXISTS (SELECT 1 FROM %s f WHERE f.extraction_id = e.id '
        'AND f.line_no = 0 AND f.corrected_at IS NOT NULL)'
        % (TABLE, where, ' AND' if where else ' WHERE', FIELD_TABLE),
        params, tenant_id=tenant_id).get('n') or 0)

    succeeded = by_status.get(C.STATUS_SUCCEEDED, 0)
    return {
        'total': total,
        'succeeded': succeeded,
        'failed': by_status.get(C.STATUS_FAILED, 0),
        'success_rate': round(succeeded / total, 4) if total else 0,
        'by_status': by_status,
        'channels': channels,
        'failures': failures,
        'draft_created': drafted,
        'stp': {
            'untouched_drafts': untouched,
            'rate': round(untouched / total, 4) if total else 0,
        },
    }