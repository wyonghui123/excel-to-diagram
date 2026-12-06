# -*- coding: utf-8 -*-
"""[v446 2026-12-03] 战略合同条款级检索与风险看板（P2）。

依据: docs/specs/spec-strategic-contract-2026-12-03.md v1.6 §8.10

语义:
  · `search_clauses` 检索条款库（编码/标题/正文模糊匹配 + 状态/租户过滤）；
  · `search_snapshots` 检索版本快照，联表带出合同编号，可按合同/偏离级别/租户过滤；
  · `risk_dashboard` 汇总条款数、快照数、偏离分布、强制条款偏离、高风险条款
    与存在 major 偏离的合同数；
  · 纯查询，不写审计、不改状态。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.core.tenant_sql_guard import tenant_condition

CLAUSE_COLUMNS = (
    'id, clause_code, title, category_code, version_no, status, '
    'is_mandatory, effective_from, effective_to')

DEV_LEVELS = ('none', 'minor', 'major')


def _limit(value: Any, default: int = 50, maximum: int = 500) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(1, min(number, maximum))


def _offset(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def search_clauses(ds, keyword: Optional[str] = None,
                   status: Optional[str] = None,
                   tenant_id: Any = None,
                   limit: int = 50, offset: int = 0) -> Dict[str, Any]:
    """检索条款库。"""
    where: List[str] = []
    params: List[Any] = []
    if keyword:
        pattern = '%{0}%'.format(keyword)
        where.append('(clause_code LIKE ? OR title LIKE ? OR body_text LIKE ?)')
        params.extend([pattern, pattern, pattern])
    if status:
        where.append('status = ?')
        params.append(status)
    if tenant_id not in (None, ''):
        clause, clause_params = tenant_condition(
            'contract_clauses', ds, tenant_id=tenant_id)
        if clause:
            where.append(clause)
            params.extend(clause_params)

    sql = 'SELECT {0} FROM contract_clauses'.format(CLAUSE_COLUMNS)
    if where:
        sql += ' WHERE ' + ' AND '.join(where)
    sql += ' ORDER BY clause_code, version_no DESC LIMIT ? OFFSET ?'
    params.extend([_limit(limit), _offset(offset)])

    rows = ds.query(sql, params) or []
    items = [dict(row) for row in rows]
    return {'items': items, 'count': len(items),
            'limit': _limit(limit), 'offset': _offset(offset)}


def search_snapshots(ds, keyword: Optional[str] = None,
                     contract_id: Any = None,
                     deviation_level: Optional[str] = None,
                     tenant_id: Any = None,
                     limit: int = 50, offset: int = 0) -> Dict[str, Any]:
    """检索版本条款快照（含合同编号）。"""
    where: List[str] = []
    params: List[Any] = []
    if keyword:
        pattern = '%{0}%'.format(keyword)
        where.append('(s.clause_code LIKE ? OR s.title LIKE ? '
                     'OR s.body_text LIKE ?)')
        params.extend([pattern, pattern, pattern])
    if contract_id not in (None, ''):
        where.append('v.contract_id = ?')
        params.append(contract_id)
    if deviation_level:
        where.append('s.deviation_level = ?')
        params.append(deviation_level)
    if tenant_id not in (None, ''):
        clause, clause_params = tenant_condition(
            'contract_clause_snapshots', ds, tenant_id=tenant_id,
            column_prefix='s.')
        if clause:
            where.append(clause)
            params.extend(clause_params)

    sql = (
        'SELECT s.id, s.version_id, s.clause_code, s.title, s.body_text, '
        's.is_mandatory, s.deviation_level, s.text_hash, s.accepted_by, '
        's.accepted_at, v.version_no, v.contract_id, '
        'c.contract_no, c.title AS contract_title '
        'FROM contract_clause_snapshots s '
        'JOIN contract_versions v ON v.id = s.version_id '
        'JOIN contracts c ON c.id = v.contract_id')
    if where:
        sql += ' WHERE ' + ' AND '.join(where)
    sql += ' ORDER BY s.id DESC LIMIT ? OFFSET ?'
    params.extend([_limit(limit), _offset(offset)])

    rows = ds.query(sql, params) or []
    items = [dict(row) for row in rows]
    return {'items': items, 'count': len(items),
            'limit': _limit(limit), 'offset': _offset(offset)}


def risk_dashboard(ds, tenant_id: Any = None) -> Dict[str, Any]:
    """条款/偏离风险看板汇总。"""
    tenant_filter = ''
    tenant_params: List[Any] = []
    if tenant_id not in (None, ''):
        tenant_filter, tenant_params = tenant_condition(
            'contract_clauses', ds, tenant_id=tenant_id)

    clause_sql = 'SELECT COUNT(*) AS cnt FROM contract_clauses'
    if tenant_filter:
        clause_sql += ' WHERE ' + tenant_filter
    clause_rows = ds.query(clause_sql, list(tenant_params)) or []
    clause_count = int((clause_rows[0] or {}).get('cnt') or 0) if clause_rows else 0

    dist_sql = (
        'SELECT deviation_level, COUNT(*) AS cnt, '
        'SUM(CASE WHEN is_mandatory = 1 THEN 1 ELSE 0 END) AS mandatory_cnt '
        'FROM contract_clause_snapshots')
    if tenant_filter:
        dist_sql += ' WHERE ' + tenant_filter
    dist_sql += ' GROUP BY deviation_level'
    dist_rows = ds.query(dist_sql, list(tenant_params)) or []

    distribution = {level: 0 for level in DEV_LEVELS}
    mandatory_with_deviation = 0
    snapshot_count = 0
    for row in dist_rows:
        level = str(row.get('deviation_level') or '')
        count = int(row.get('cnt') or 0)
        snapshot_count += count
        if level in distribution:
            distribution[level] += count
        if level != 'none':
            mandatory_with_deviation += int(row.get('mandatory_cnt') or 0)

    risky_sql = (
        "SELECT clause_code, COUNT(*) AS cnt, "
        "SUM(CASE WHEN deviation_level = 'major' THEN 1 ELSE 0 END) AS major_cnt "
        "FROM contract_clause_snapshots WHERE deviation_level <> 'none'")
    risky_params: List[Any] = []
    if tenant_filter:
        risky_sql += ' AND ' + tenant_filter
        risky_params.append(tenant_id)
    risky_sql += ' GROUP BY clause_code ORDER BY cnt DESC, clause_code LIMIT 5'
    risky_rows = ds.query(risky_sql, risky_params) or []
    top_risky = [{'clause_code': str(row.get('clause_code') or ''),
                  'deviation_count': int(row.get('cnt') or 0),
                  'major_count': int(row.get('major_cnt') or 0)}
                 for row in risky_rows]

    major_sql = (
        "SELECT COUNT(DISTINCT v.contract_id) AS cnt "
        "FROM contract_clause_snapshots s "
        "JOIN contract_versions v ON v.id = s.version_id "
        "WHERE s.deviation_level = 'major'")
    major_params: List[Any] = []
    if tenant_filter:
        major_sql += ' AND s.tenant_id = ?'
        major_params.append(tenant_id)
    major_rows = ds.query(major_sql, major_params) or []
    contracts_with_major = int(
        (major_rows[0] or {}).get('cnt') or 0) if major_rows else 0

    return {
        'clause_count': clause_count,
        'snapshot_count': snapshot_count,
        'deviation_distribution': distribution,
        'mandatory_with_deviation': mandatory_with_deviation,
        'top_risky_clauses': top_risky,
        'contracts_with_major': contracts_with_major,
    }