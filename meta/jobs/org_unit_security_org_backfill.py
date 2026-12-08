# -*- coding: utf-8 -*-
"""人事组织 → 安全组织回填作业（Q11 M1-0）。

依据：
  - spec-hcm-core-master-data-hire-transfer-exit-2026-12-08 §3.1
  - tasks-hcm-permission-projection-2026-12-08 §2 M1-0

规则：
  1. 默认 dry-run，只有 ``--apply`` 才写 ``org_unit.security_org_id``；
  2. 匹配口径 ``org_unit.code = orgs.code`` 精确匹配；
  3. 一个 ``org_unit`` 只允许命中一个 ``orgs.id``，命中多个视为歧义不写；
  4. 允许 N 个 ``org_unit`` 指向同一安全组织；
  5. 重复执行幂等（只更新 security_org_id 为空的记录）。

用法::

    python -m meta.jobs.org_unit_security_org_backfill --tenant 1 --dry-run
    python -m meta.jobs.org_unit_security_org_backfill --tenant 1 --apply \
        --output unmatched.csv

闸门 G1：``security_org_id`` 非空率 100%，且全部命中有效 ``orgs.id``。
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from meta.core.tenant_sql_guard import tenant_condition

#: 输出 CSV 列（人工确认后二次导入用）
CSV_COLUMNS = ('org_unit_id', 'code', 'reason', 'orgs_ids')


def _default_data_source():
    from meta.services.query_service import _get_data_source

    try:
        return _get_data_source()
    except Exception:  # noqa: BLE001 - 作业允许无库运行并输出错误
        return None


def _table_exists(ds: Any, table: str) -> bool:
    """探针：缺表时作业直接返回错误，不抛栈。"""
    try:
        ds.execute(f'SELECT 1 FROM {table} LIMIT 1')
        return True
    except Exception:  # noqa: BLE001 - 缺表 / 旧库
        return False


def _where(clause: str, extra: str = '') -> str:
    parts = [part for part in (clause, extra) if part]
    return f' WHERE {" AND ".join(parts)}' if parts else ''


def _count(ds: Any, sql: str, params: List[Any]) -> int:
    row = ds.execute(sql, params).fetchone()
    return int(row[0] or 0) if row else 0


def _match_orgs(ds: Any, code: Optional[str], tenant: Optional[int]) -> List[int]:
    """按 code 精确匹配安全组织；返回全部命中 ID（>1 表示歧义）。"""
    if code is None or str(code).strip() == '':
        return []
    org_clause, org_params = tenant_condition('orgs', ds, tenant_id=tenant)
    sql = 'SELECT id FROM orgs WHERE code = ?'
    if org_clause:
        sql += f' AND {org_clause}'
    sql += ' ORDER BY id LIMIT 3'
    cursor = ds.execute(sql, [code] + org_params)
    return [int(row[0]) for row in cursor.fetchall() if row[0] is not None]


def run(data_source: Any = None, tenant: Optional[int] = None,
        apply: bool = False) -> Dict[str, Any]:
    """执行回填；返回可复现报告（不包含写事务副作用）。"""
    ds = data_source or _default_data_source()
    if ds is None:
        return {'error': 'data_source_unavailable'}
    if not _table_exists(ds, 'org_unit'):
        return {'error': 'org_unit_table_missing'}
    if not _table_exists(ds, 'orgs'):
        return {'error': 'orgs_table_missing'}

    clause, params = tenant_condition('org_unit', ds, tenant_id=tenant)
    total = _count(ds, f'SELECT COUNT(*) FROM org_unit{_where(clause)}', params)
    mapped = _count(
        ds,
        f'SELECT COUNT(*) FROM org_unit{_where(clause, "security_org_id IS NOT NULL")}',
        params,
    )
    cursor = ds.execute(
        f'SELECT id, code FROM org_unit'
        f'{_where(clause, "security_org_id IS NULL")} ORDER BY id',
        params,
    )
    pending = [(int(row[0]), row[1]) for row in cursor.fetchall()]

    matched: List[Dict[str, Any]] = []
    unmatched: List[Dict[str, Any]] = []
    ambiguous: List[Dict[str, Any]] = []
    for org_unit_id, code in pending:
        org_ids = _match_orgs(ds, code, tenant)
        if len(org_ids) == 1:
            matched.append({'org_unit_id': org_unit_id, 'code': code,
                            'security_org_id': org_ids[0]})
        elif not org_ids:
            unmatched.append({'org_unit_id': org_unit_id, 'code': code,
                              'reason': 'no_orgs_code_match'})
        else:
            ambiguous.append({'org_unit_id': org_unit_id, 'code': code,
                              'orgs_ids': org_ids,
                              'reason': 'multiple_orgs_code_match'})

    applied = 0
    if apply:
        for item in matched:
            ds.execute(
                'UPDATE org_unit SET security_org_id = ? '
                'WHERE id = ? AND security_org_id IS NULL',
                [item['security_org_id'], item['org_unit_id']],
            )
            applied += 1
        if applied:
            ds.commit()

    dangling_cursor = ds.execute(
        'SELECT ou.id, ou.security_org_id FROM org_unit ou '
        'LEFT JOIN orgs o ON o.id = ou.security_org_id '
        'WHERE ou.security_org_id IS NOT NULL AND o.id IS NULL ORDER BY ou.id',
        [],
    )
    dangling = [
        {'org_unit_id': int(row[0]), 'security_org_id': int(row[1])}
        for row in dangling_cursor.fetchall()
    ]

    null_after = _count(
        ds,
        f'SELECT COUNT(*) FROM org_unit{_where(clause, "security_org_id IS NULL")}',
        params,
    )
    non_null_ratio = 0.0 if total == 0 else round((total - null_after) / total, 4)

    return {
        'table': 'org_unit',
        'tenant': tenant,
        'apply': bool(apply),
        'total': total,
        'already_mapped': mapped,
        'unmapped': len(pending),
        'matched': len(matched),
        'applied': applied,
        'null_after': null_after,
        'non_null_ratio': non_null_ratio,
        'gate_g1_passed': null_after == 0 and not dangling,
        'matched_rows': matched,
        'unmatched': unmatched,
        'ambiguous': ambiguous,
        'dangling': dangling,
    }


def write_csv(report: Dict[str, Any], path: str) -> None:
    """把未匹配 / 歧义记录写成 CSV（人工确认后二次导入）。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for item in report.get('unmatched', []):
            writer.writerow({
                'org_unit_id': item['org_unit_id'],
                'code': item.get('code') or '',
                'reason': item.get('reason', ''),
                'orgs_ids': '',
            })
        for item in report.get('ambiguous', []):
            writer.writerow({
                'org_unit_id': item['org_unit_id'],
                'code': item.get('code') or '',
                'reason': item.get('reason', ''),
                'orgs_ids': ','.join(str(v) for v in item.get('orgs_ids', [])),
            })


def dumps(report: Dict[str, Any]) -> str:
    return json.dumps(report, sort_keys=True, indent=2, ensure_ascii=False)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='org_unit → orgs 安全组织回填')
    parser.add_argument('--tenant', type=int, default=None)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true', help='只比对不写（默认）')
    mode.add_argument('--apply', action='store_true', help='写入 security_org_id')
    parser.add_argument('--output', help='未匹配 / 歧义记录 CSV 路径')
    parser.add_argument('--json-output', help='完整报告 JSON 路径')
    args = parser.parse_args(argv)

    report = run(tenant=args.tenant, apply=args.apply)
    text = dumps(report)
    if args.json_output:
        Path(args.json_output).write_text(text, encoding='utf-8')
    if args.output:
        write_csv(report, args.output)
    print(text, file=sys.stderr if args.json_output else sys.stdout)
    return 0 if 'error' not in report else 2


if __name__ == '__main__':
    raise SystemExit(main())