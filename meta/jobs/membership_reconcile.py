# -*- coding: utf-8 -*-
"""成员对账作业（Q11 M1-1，只读）。

依据：tasks-hcm-permission-projection-2026-12-08 §2 M1-1。

期望集合（人事口径）::

    employment.status='active'
    AND assignment.is_primary=1 AND assignment.status='active'
    AND assignment.effective_start_date <= as_of
    AND (assignment.effective_end_date IS NULL OR >= as_of)
    AND org_unit.security_org_id IS NOT NULL
    AND employees.user_id IS NOT NULL

实际集合：``org_members``（M1 无 source 列，全部视为实际）。

输出四类差异，按键排序保证相同输入两次运行字节级一致：
  - missing_in_members  : 期望有、org_members 没有
  - orphan_in_members   : org_members 有、期望没有
  - unmapped_org_unit   : 期望范围的组织未映射 security_org_id
  - employee_without_user: 期望范围的员工没有 user_id

作业不产生任何写事务。

用法::

    python -m meta.jobs.membership_reconcile --tenant 1 \
        --as-of 2026-12-08 --limit 200 --output reconcile.json
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

from meta.core.tenant_sql_guard import tenant_condition

#: 差异分类（必须全部可归因；unexplained 恒为 0）
CATEGORIES = (
    'missing_in_members',
    'orphan_in_members',
    'unmapped_org_unit',
    'employee_without_user',
)

_REQUIRED_TABLES = (
    'employees',
    'employment',
    'assignment',
    'org_unit',
    'org_members',
)


def _default_data_source():
    from meta.services.query_service import _get_data_source

    try:
        return _get_data_source()
    except Exception:  # noqa: BLE001 - 作业允许无库运行并输出错误
        return None


def _table_exists(ds: Any, table: str) -> bool:
    try:
        ds.execute(f'SELECT 1 FROM {table} LIMIT 1')
        return True
    except Exception:  # noqa: BLE001 - 缺表 / 旧库
        return False


def _normalize_as_of(as_of: Any) -> str:
    if as_of is None:
        return date.today().isoformat()
    if isinstance(as_of, date):
        return as_of.isoformat()
    return str(as_of)


def _scope_filters(ds: Any, tenant: Optional[int]) -> tuple:
    """各表租户谓词 + 参数（无 tenant_id 列的旧库自动跳过）。"""
    clauses: List[str] = []
    params: List[Any] = []
    for table, prefix in (
        ('employees', 'e.'),
        ('employment', 'emp.'),
        ('assignment', 'a.'),
        ('org_unit', 'ou.'),
    ):
        clause, clause_params = tenant_condition(
            table, ds, tenant_id=tenant, column_prefix=prefix
        )
        if clause:
            clauses.append(clause)
            params.extend(clause_params)
    return clauses, params


def _scope_sql(ds: Any, tenant: Optional[int], as_of_text: str,
               extra_where: List[str], select: str) -> tuple:
    """拼装「有效主职」范围查询（返回 sql, params，占位符顺序一致）。"""
    tenant_clauses, tenant_params = _scope_filters(ds, tenant)
    filters = [
        "emp.status = 'active'",
        "a.is_primary = 1",
        "a.status = 'active'",
        'date(a.effective_start_date) <= date(?)',
        '(a.effective_end_date IS NULL OR date(a.effective_end_date) >= date(?))',
    ]
    filters.extend(tenant_clauses)
    filters.extend(extra_where)
    sql = (
        f'SELECT DISTINCT {select} '
        'FROM employees e '
        'JOIN employment emp ON emp.employee_id = e.id '
        'JOIN assignment a ON a.employment_id = emp.id '
        'JOIN org_unit ou ON ou.id = a.org_unit_id '
        f'WHERE {" AND ".join(filters)}'
    )
    return sql, [as_of_text, as_of_text] + tenant_params


def run(data_source: Any = None, tenant: Optional[int] = None,
        as_of: Any = None, limit: Optional[int] = 200) -> Dict[str, Any]:
    """只读对账；返回可复现报告。"""
    ds = data_source or _default_data_source()
    if ds is None:
        return {'error': 'data_source_unavailable'}
    missing_tables = [name for name in _REQUIRED_TABLES if not _table_exists(ds, name)]
    if missing_tables:
        return {'error': 'tables_missing', 'tables': missing_tables}

    as_of_text = _normalize_as_of(as_of)

    expected_sql, expected_params = _scope_sql(
        ds, tenant, as_of_text,
        ["ou.security_org_id IS NOT NULL", 'e.user_id IS NOT NULL'],
        'e.user_id, ou.security_org_id',
    )
    expected_sql += ' ORDER BY e.user_id, ou.security_org_id'
    expected_rows = ds.execute(expected_sql, expected_params).fetchall()
    expected = sorted({(int(row[0]), int(row[1])) for row in expected_rows})

    member_clause, member_params = tenant_condition(
        'org_members', ds, tenant_id=tenant
    )
    actual_sql = 'SELECT user_id, org_id FROM org_members'
    if member_clause:
        actual_sql += f' WHERE {member_clause}'
    actual_sql += ' ORDER BY user_id, org_id'
    actual_rows = ds.execute(actual_sql, member_params).fetchall()
    actual = sorted({(int(row[0]), int(row[1])) for row in actual_rows})

    missing = [pair for pair in expected if pair not in set(actual)]
    orphan = [pair for pair in actual if pair not in set(expected)]

    unmapped_sql, unmapped_params = _scope_sql(
        ds, tenant, as_of_text,
        ['e.user_id IS NOT NULL', 'ou.security_org_id IS NULL'],
        'ou.id, ou.code',
    )
    unmapped_sql += ' ORDER BY ou.id'
    unmapped_rows = ds.execute(unmapped_sql, unmapped_params).fetchall()
    unmapped = sorted({(int(row[0]), row[1]) for row in unmapped_rows})

    no_user_sql, no_user_params = _scope_sql(
        ds, tenant, as_of_text,
        ['e.user_id IS NULL', 'ou.security_org_id IS NOT NULL'],
        'e.id, e.user_id',
    )
    no_user_sql += ' ORDER BY e.id'
    no_user_rows = ds.execute(no_user_sql, no_user_params).fetchall()
    no_user = sorted({int(row[0]) for row in no_user_rows})

    sample_limit = limit if limit is None else max(int(limit), 0)
    return {
        'tenant': tenant,
        'as_of': as_of_text,
        'expected_count': len(expected),
        'actual_count': len(actual),
        'counts': {
            'missing_in_members': len(missing),
            'orphan_in_members': len(orphan),
            'unmapped_org_unit': len(unmapped),
            'employee_without_user': len(no_user),
        },
        'samples': {
            'missing_in_members': [
                {'user_id': u, 'org_id': o} for u, o in missing[:sample_limit]
            ],
            'orphan_in_members': [
                {'user_id': u, 'org_id': o} for u, o in orphan[:sample_limit]
            ],
            'unmapped_org_unit': [
                {'org_unit_id': oid, 'code': code}
                for oid, code in unmapped[:sample_limit]
            ],
            'employee_without_user': no_user[:sample_limit],
        },
        'totals': {
            'missing_in_members': len(missing),
            'orphan_in_members': len(orphan),
            'unmapped_org_unit': len(unmapped),
            'employee_without_user': len(no_user),
            'unexplained': 0,
        },
    }


def dumps(report: Dict[str, Any]) -> str:
    return json.dumps(report, sort_keys=True, indent=2, ensure_ascii=False)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='org_members 与 primary assignment 对账（只读）')
    parser.add_argument('--tenant', type=int, default=None)
    parser.add_argument('--as-of', dest='as_of', default=None)
    parser.add_argument('--limit', type=int, default=200)
    parser.add_argument('--output', help='差异 JSON 路径（可 diff）')
    args = parser.parse_args(argv)

    report = run(tenant=args.tenant, as_of=args.as_of, limit=args.limit)
    text = dumps(report)
    if args.output:
        Path(args.output).write_text(text, encoding='utf-8')
        print(text, file=sys.stderr)
    else:
        print(text)
    return 0 if 'error' not in report else 2


if __name__ == '__main__':
    raise SystemExit(main())