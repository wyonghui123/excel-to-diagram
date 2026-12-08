# -*- coding: utf-8 -*-
"""employees → employment / assignment 回填作业（HCM M1，C10 兼容迁移第 1 步）。

依据：spec-hcm-core-master-data-hire-transfer-exit-2026-12-08 §3.5 / §3.6 / §6 C10。

规则：
  1. 默认 dry-run；只有 ``--apply`` 才写 employment / assignment。
  2. ``employees`` 保持只读投影，本作业不写旧表。
  3. 映射口径：
     - person_id ← person_profile.party_id（employees.person_profile_id 1:1）
     - employment_type ← employees.employment_type（contractor / dispatched 不映射，
       按规格 §3.5 走 external_worker，计入 excluded）
     - legal_entity_id ← position.org_unit_id → org_unit.legal_entity_id；
       其次 security_org_id 唯一映射；最后回退 ``--default-legal-entity-id``
     - assignment.org_unit_id ← position.org_unit_id；无岗位时用 security_org_id
       唯一映射的人事组织；都解析不到则只建 employment，记 skipped_assignment
     - service_start_date / assignment.effective_start_date ← employees.hire_date
     - terminated → employment/assignment.status='ended'，service_end_date=termination_date
  4. 幂等：employment 按 ``employees.id``（UNIQUE employee_id）去重；
     assignment 按 ``(employment_id, effective_start_date)`` 去重；重复执行只补缺口。
  5. 双读校验：报告 employees / employment / assignment 三方计数与逐员工缺口，
     供切换编制校验读路径前签认。

用法::

    python -m meta.jobs.backfill_employment_assignment --tenant 1 --dry-run
    python -m meta.jobs.backfill_employment_assignment --tenant 1 --apply \
        --default-legal-entity-id 1 --output report.json
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

from meta.core.tenant_sql_guard import tenant_condition

#: employees.employment_type 可通过本作业迁移的取值
_MAPPABLE_TYPES = ('full_time', 'part_time', 'intern', 'fixed_term')
#: 规格 §3.5：合同工 / 外包 / 派遣必须走 external_worker，不进入 employment
_EXTERNAL_TYPES = ('contractor', 'dispatched')

_REQUIRED_TABLES = ('employees', 'employment', 'assignment', 'org_unit', 'position')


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


def _where(clause: str, extra: str = '') -> str:
    parts = [part for part in (clause, extra) if part]
    return f' WHERE {" AND ".join(parts)}' if parts else ''


def _rows(ds: Any, sql: str, params: List[Any]) -> List[Any]:
    return list(ds.execute(sql, params).fetchall())


def _employee_scope(ds: Any, tenant: Optional[int]):
    return tenant_condition('employees', ds, tenant_id=tenant)


def _lookup_org_unit(ds: Any, tenant: Optional[int], *, position_id: Any,
                     security_org_id: Any):
    """解析人事组织：优先岗位归属，其次 security_org_id 唯一映射。"""
    if position_id is not None:
        clause, params = tenant_condition('position', ds, tenant_id=tenant)
        sql = 'SELECT org_unit_id FROM position WHERE id = ?'
        if clause:
            sql += f' AND {clause}'
        row = ds.execute(sql, [position_id] + params).fetchone()
        if row and row[0] is not None:
            return int(row[0]), None
    if security_org_id is not None:
        clause, params = tenant_condition('org_unit', ds, tenant_id=tenant)
        sql = 'SELECT id FROM org_unit WHERE security_org_id = ?'
        if clause:
            sql += f' AND {clause}'
        sql += ' ORDER BY id LIMIT 2'
        ids = [int(r[0]) for r in _rows(ds, sql, [security_org_id] + params)]
        if len(ids) == 1:
            return ids[0], None
        if len(ids) > 1:
            return None, 'ambiguous_org_unit'
    return None, 'missing_org_unit'


def _lookup_legal_entity(ds: Any, tenant: Optional[int], org_unit_id: Optional[int],
                         default_legal_entity_id: Optional[int]) -> Optional[int]:
    if org_unit_id is not None:
        clause, params = tenant_condition('org_unit', ds, tenant_id=tenant)
        sql = 'SELECT legal_entity_id FROM org_unit WHERE id = ?'
        if clause:
            sql += f' AND {clause}'
        row = ds.execute(sql, [org_unit_id] + params).fetchone()
        if row and row[0] is not None:
            return int(row[0])
    return default_legal_entity_id


def _employment_exists(ds: Any, tenant: Optional[int], employee_id: int) -> Optional[int]:
    clause, params = tenant_condition('employment', ds, tenant_id=tenant)
    sql = 'SELECT id FROM employment WHERE employee_id = ?'
    if clause:
        sql += f' AND {clause}'
    row = ds.execute(sql, [employee_id] + params).fetchone()
    return int(row[0]) if row else None


def _assignment_exists(ds: Any, tenant: Optional[int], employment_id: int,
                       start_date: Any) -> bool:
    clause, params = tenant_condition('assignment', ds, tenant_id=tenant)
    sql = ('SELECT 1 FROM assignment WHERE employment_id = ? '
           'AND effective_start_date = ?')
    if clause:
        sql += f' AND {clause}'
    return ds.execute(sql, [employment_id, start_date] + params).fetchone() is not None


def _status_mapping(employee_status: Optional[str]):
    """返回 (employment.status, assignment.status, ended)。"""
    if employee_status == 'terminated':
        return 'ended', 'ended', True
    return 'active', 'active', False


def run(data_source: Any = None, tenant: Optional[int] = None, *,
        apply: bool = False,
        default_legal_entity_id: Optional[int] = None,
        limit: Optional[int] = None) -> Dict[str, Any]:
    """执行回填；返回可复现报告。``apply=False`` 时零写入。"""
    ds = data_source or _default_data_source()
    if ds is None:
        return {'error': 'data_source_unavailable'}
    for table in _REQUIRED_TABLES:
        if not _table_exists(ds, table):
            return {'error': f'{table}_table_missing'}
    if not _table_exists(ds, 'person_profile'):
        return {'error': 'person_profile_table_missing'}

    clause, params = _employee_scope(ds, tenant)
    sql = ('SELECT id, person_profile_id, org_id, location_id, position, position_id, '
           'employment_type, status, hire_date, termination_date '
           f'FROM employees{_where(clause)} ORDER BY id')
    if limit:
        sql += f' LIMIT {int(limit)}'
    employees = _rows(ds, sql, params)

    excluded: Dict[str, int] = {}
    skipped: Dict[str, int] = {}
    planned_employment: List[Dict[str, Any]] = []
    planned_assignment: List[Dict[str, Any]] = []
    existing_employment = 0
    existing_assignment = 0

    for row in employees:
        (employee_id, person_profile_id, security_org_id, location_id, legacy_title,
         position_id, employment_type, employee_status, hire_date, termination_date) = row

        if employment_type in _EXTERNAL_TYPES:
            excluded['external_worker_required'] = excluded.get(
                'external_worker_required', 0) + 1
            continue
        if employment_type not in _MAPPABLE_TYPES:
            key = 'unmapped_employment_type:%s' % employment_type
            excluded[key] = excluded.get(key, 0) + 1
            continue

        person_row = ds.execute(
            'SELECT party_id FROM person_profile WHERE id = ?',
            [person_profile_id]).fetchone()
        if not person_row or person_row[0] is None:
            skipped['missing_person'] = skipped.get('missing_person', 0) + 1
            continue
        person_id = int(person_row[0])

        org_unit_id, org_reason = _lookup_org_unit(
            ds, tenant, position_id=position_id, security_org_id=security_org_id)
        legal_entity_id = _lookup_legal_entity(
            ds, tenant, org_unit_id, default_legal_entity_id)
        if legal_entity_id is None:
            skipped['missing_legal_entity'] = skipped.get('missing_legal_entity', 0) + 1
            continue

        start_date = hire_date or date.today().isoformat()
        emp_status, asg_status, ended = _status_mapping(employee_status)

        employment_id = _employment_exists(ds, tenant, employee_id)
        if employment_id is None:
            planned_employment.append({
                'employee_id': employee_id,
                'person_id': person_id,
                'legal_entity_id': legal_entity_id,
                'employment_type': employment_type,
                'service_start_date': start_date,
                'service_end_date': termination_date if ended else None,
                'status': emp_status,
            })
        else:
            existing_employment += 1

        if org_unit_id is None:
            skipped[org_reason or 'missing_org_unit'] = skipped.get(
                org_reason or 'missing_org_unit', 0) + 1
            continue

        target_employment_id = employment_id  # None 时由写入阶段回填
        if employment_id is not None and _assignment_exists(
                ds, tenant, employment_id, start_date):
            existing_assignment += 1
            continue
        planned_assignment.append({
            'employee_id': employee_id,
            'employment_id': target_employment_id,
            'position_id': position_id,
            'org_unit_id': org_unit_id,
            'location_id': location_id,
            'legacy_position_title': legacy_title,
            'status': asg_status,
            'effective_start_date': start_date,
            'effective_end_date': termination_date if ended else None,
        })

    created_employment = 0
    created_assignment = 0
    if apply:
        new_employment_id: Dict[int, int] = {}
        for item in planned_employment:
            cursor = ds.execute(
                'INSERT INTO employment (person_id, employee_id, legal_entity_id, '
                'employment_type, service_start_date, service_end_date, status, '
                'tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                [item['person_id'], item['employee_id'], item['legal_entity_id'],
                 item['employment_type'], item['service_start_date'],
                 item['service_end_date'], item['status'], tenant or 1])
            new_employment_id[item['employee_id']] = int(cursor.lastrowid)
            created_employment += 1
        for item in planned_assignment:
            if item['employment_id'] is None:
                item['employment_id'] = new_employment_id.get(item['employee_id'])
        for item in planned_assignment:
            if item['employment_id'] is None:
                continue
            ds.execute(
                'INSERT INTO assignment (employment_id, position_id, org_unit_id, '
                'location_id, fte, assignment_type, is_primary, status, '
                'probation_status, source, legacy_position_title, '
                'effective_start_date, effective_end_date, effective_sequence, tenant_id) '
                'VALUES (?, ?, ?, ?, 1.0, ?, 1, ?, ?, ?, ?, ?, ?, 1, ?)',
                [item['employment_id'], item['position_id'], item['org_unit_id'],
                 item['location_id'], 'primary', item['status'], 'none', 'migration',
                 item['legacy_position_title'], item['effective_start_date'],
                 item['effective_end_date'], tenant or 1])
            created_assignment += 1
        if created_employment or created_assignment:
            ds.commit()

    return {
        'table': 'employees → employment / assignment',
        'tenant': tenant,
        'apply': bool(apply),
        'total_employees': len(employees),
        'excluded': excluded,
        'skipped': skipped,
        'planned_employment': len(planned_employment),
        'planned_assignment': len(planned_assignment),
        'existing_employment': existing_employment,
        'existing_assignment': existing_assignment,
        'created_employment': created_employment,
        'created_assignment': created_assignment,
        'dual_read': _dual_read(ds, tenant),
    }


def _dual_read(ds: Any, tenant: Optional[int]) -> Dict[str, Any]:
    """双读校验：employees / employment / assignment 计数与缺口（只读）。"""
    emp_clause, emp_params = tenant_condition('employees', ds, tenant_id=tenant)
    employees = ds.execute(
        f'SELECT COUNT(*) FROM employees{_where(emp_clause)}', emp_params).fetchone()[0]

    employment_clause, employment_params = tenant_condition(
        'employment', ds, tenant_id=tenant)
    employments = ds.execute(
        f'SELECT COUNT(*) FROM employment{_where(employment_clause, "employee_id IS NOT NULL")}',
        employment_params).fetchone()[0]

    assignment_clause, assignment_params = tenant_condition(
        'assignment', ds, tenant_id=tenant)
    assignments = ds.execute(
        f'SELECT COUNT(*) FROM assignment{_where(assignment_clause)}',
        assignment_params).fetchone()[0]

    gap_clause, gap_params = tenant_condition(
        'employees', ds, tenant_id=tenant, column_prefix='e.')
    gap_sql = (
        'SELECT e.id FROM employees e '
        'LEFT JOIN employment emp ON emp.employee_id = e.id '
        'WHERE emp.id IS NULL')
    if gap_clause:
        gap_sql += f' AND {gap_clause}'
    gap_sql += ' ORDER BY e.id'
    gaps = [int(r[0]) for r in _rows(ds, gap_sql, gap_params)]

    return {
        'employees': int(employees),
        'employments': int(employments),
        'assignments': int(assignments),
        'employees_without_employment': len(gaps),
        'employee_ids_without_employment': gaps[:100],
    }


def dumps(report: Dict[str, Any]) -> str:
    return json.dumps(report, sort_keys=True, indent=2, ensure_ascii=False)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='employees → employment / assignment 回填')
    parser.add_argument('--tenant', type=int, default=None)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true', help='只比对不写（默认）')
    mode.add_argument('--apply', action='store_true', help='写入 employment / assignment')
    parser.add_argument('--default-legal-entity-id', type=int, default=None,
                        help='组织解析不到法人时的兜底法人 ID')
    parser.add_argument('--limit', type=int, default=None, help='最多处理 N 个员工')
    parser.add_argument('--output', help='完整报告 JSON 路径')
    args = parser.parse_args(argv)

    report = run(tenant=args.tenant, apply=args.apply,
                 default_legal_entity_id=args.default_legal_entity_id,
                 limit=args.limit)
    text = dumps(report)
    if args.output:
        Path(args.output).write_text(text, encoding='utf-8')
    print(text, file=sys.stderr if args.output else sys.stdout)
    return 0 if 'error' not in report else 2


if __name__ == '__main__':
    raise SystemExit(main())