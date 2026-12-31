# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移对象（生产不执行 down migration）。
"""[v625 2026-12-18] employees.org_id 主雇佣法人投影回填/校验（OD-P1）。

依据: docs/specs/spec-org-domain-unification-2026-12-18.md §2.3 / §2.4 / §4

口径:
  · 人员法人雇主真源 = 主雇佣 employment.legal_entity_id；
  · employees.org_id = 主雇佣兼容投影（唯一写手 HCM 服务）；
  · 主雇佣判定：active employment 中，assignment.is_primary=1 的承担者优先；
    否则 service_start_date 最早、id 最小；多条 primary 记为冲突；
  · 目标必须是 orgs.org_kind='legal_entity' 且 status='active'；
  · 冲突/无法解析写入 employee_org_projection_conflicts，verify 未解决即失败。

幂等: 仅当 employees.org_id 与目标不一致时 UPDATE；冲突表保留。
回滚: 删除冲突表；employees.org_id 保持现状（不回滚已修正投影）。
"""
import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table,
    migrate_ddl,
    table_columns,
)

CONFLICT_TABLE = 'employee_org_projection_conflicts'


def _table_exists(conn, name):
    checker = getattr(conn, 'schema_has_table', None)
    if callable(checker):
        return bool(checker(name))
    return has_table(conn, name)


def _columns(conn, table):
    if not _table_exists(conn, table):
        return set()
    checker = getattr(conn, 'schema_table_columns', None)
    if callable(checker):
        return set(checker(table))
    return set(table_columns(conn, table))


def _ensure_conflict_table(conn):
    ddl = (
        'CREATE TABLE IF NOT EXISTS {0} ('
        'id INTEGER PRIMARY KEY, '
        'employee_id INTEGER NOT NULL, '
        'tenant_id INTEGER, '
        'old_org_id INTEGER, '
        'target_legal_entity_id INTEGER, '
        'reason TEXT, '
        'resolved INTEGER NOT NULL DEFAULT 0, '
        'created_at DATETIME DEFAULT CURRENT_TIMESTAMP)'
    ).format(CONFLICT_TABLE)
    conn.execute(migrate_ddl(conn, ddl))


def _resolve_primary(conn, employee_id, tenant_id):
    """返回 (target_legal_entity_id, reason|None)。"""
    emp_cols = _columns(conn, 'employment')
    if not emp_cols:
        return None, 'employment 表不存在'
    has_assignment = _table_exists(conn, 'assignment')
    has_assignment_status = 'status' in _columns(conn, 'assignment')
    has_assignment_primary = 'is_primary' in _columns(conn, 'assignment')
    params = [employee_id]
    where = "emp.employee_id = ? AND emp.status = 'active'"
    if 'tenant_id' in emp_cols and tenant_id is not None:
        where += ' AND emp.tenant_id = ?'
        params.append(tenant_id)
    if has_assignment and has_assignment_primary:
        join_sql = (
            'LEFT JOIN assignment a ON a.employment_id = emp.id '
            + ("AND a.status = 'active' " if has_assignment_status else '')
        )
        primary_expr = 'MAX(CASE WHEN a.is_primary = 1 THEN 1 ELSE 0 END)'
    else:
        join_sql = ''
        primary_expr = '0'
    rows = conn.execute(
        'SELECT emp.id, emp.legal_entity_id, emp.service_start_date, '
        '{0} AS has_primary FROM employment emp {1} '
        'WHERE {2} GROUP BY emp.id '
        'ORDER BY has_primary DESC, COALESCE(emp.service_start_date, \'\') ASC, emp.id ASC'
        .format(primary_expr, join_sql, where), params).fetchall()
    if not rows:
        return None, '无 active employment'
    primaries = [r for r in rows if r[3]]
    if len(primaries) > 1:
        return None, 'multiple_primary_employments'
    target = rows[0][1]
    if target is None:
        return None, 'primary employment 缺少 legal_entity_id'
    org_cols = _columns(conn, 'orgs')
    if org_cols and 'org_kind' in org_cols:
        org = conn.execute(
            'SELECT org_kind, status FROM orgs WHERE id = ?', (target,)).fetchone()
        if not org:
            return target, 'target org 不存在'
        if org[0] != 'legal_entity':
            return target, 'target org_kind=%r 非 legal_entity' % (org[0],)
        if 'status' in org_cols and org[1] is not None and org[1] != 'active':
            return target, 'target legal_entity 非 active'
    return target, None


def _apply(conn):
    if not _table_exists(conn, 'employees') or not _table_exists(conn, 'employment'):
        print('  - [SKIP] employees / employment 表不存在')
        return
    env_cols = _columns(conn, 'employees')
    if 'org_id' not in env_cols:
        print('  - [SKIP] employees.org_id 列不存在')
        return
    _ensure_conflict_table(conn)
    has_emp_status = 'status' in env_cols
    has_tenant = 'tenant_id' in env_cols
    sql = 'SELECT id, org_id{0}{1} FROM employees'.format(
        ', status' if has_emp_status else '', ', tenant_id' if has_tenant else '')
    if has_emp_status:
        sql += " WHERE status = 'active'"
    rows = conn.execute(sql).fetchall()
    updated = 0
    conflicts = 0
    for row in rows:
        idx = 2
        employee_status = row[2] if has_emp_status else None
        if has_emp_status:
            idx += 1
        tenant_id = row[idx] if has_tenant else None
        employee_id, old_org = row[0], row[1]
        target, reason = _resolve_primary(conn, employee_id, tenant_id)
        if reason:
            conflicts += 1
            conn.execute(
                'INSERT INTO {0} (employee_id, tenant_id, old_org_id, '
                'target_legal_entity_id, reason) VALUES (?, ?, ?, ?, ?)'
                .format(CONFLICT_TABLE),
                (employee_id, tenant_id, old_org, target, reason))
            continue
        if old_org != target:
            conn.execute(
                'UPDATE employees SET org_id = ? WHERE id = ?',
                (target, employee_id))
            updated += 1
    print('  - [BACKFILL] active 员工 {0} 行，修正 org_id {1} 行，冲突 {2} 行'.format(
        len(rows), updated, conflicts))


def migrate_conn(conn):
    _apply(conn)
    return True


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v625] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v625] 开始: employees.org_id 主雇佣法人投影回填')
        _apply(conn)
        conn.commit()
        print('[v625] 迁移提交完成')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v625] 失败: {0}'.format(exc))
        raise
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    if not _table_exists(conn, 'employees') or not _table_exists(conn, 'employment'):
        print('[v625 verify] PASS (无 employees/employment 表)')
        return True
    ok = True
    env_cols = _columns(conn, 'employees')
    has_tenant = 'tenant_id' in env_cols
    sql = "SELECT id, org_id, tenant_id FROM employees WHERE status = 'active'" \
        if has_tenant else "SELECT id, org_id, NULL FROM employees WHERE status = 'active'"
    rows = conn.execute(sql).fetchall()
    for employee_id, org_id, tenant_id in rows:
        target, reason = _resolve_primary(conn, employee_id, tenant_id)
        if reason:
            # 无 active employment 的员工不参与（除非有冲突记录）
            if reason == '无 active employment':
                continue
            print('[v625 verify] FAIL: employee#{0} {1}'.format(employee_id, reason))
            ok = False
            continue
        if org_id != target:
            print('[v625 verify] FAIL: employee#{0} org_id={1} != 主雇佣法人 {2}'.format(
                employee_id, org_id, target))
            ok = False
    if _table_exists(conn, CONFLICT_TABLE):
        unresolved = conn.execute(
            'SELECT employee_id, reason FROM {0} WHERE resolved = 0'.format(
                CONFLICT_TABLE)).fetchall()
        if unresolved:
            print('[v625 verify] FAIL: 未解决投影冲突 {0} 条: {1}'.format(
                len(unresolved), unresolved[:10]))
            ok = False
    print('[v625 verify] {0}'.format('PASS' if ok else 'FAIL'))
    return ok


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v625 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    try:
        if _table_exists(conn, CONFLICT_TABLE):
            conn.execute('DROP TABLE IF EXISTS {0}'.format(CONFLICT_TABLE))
        conn.commit()
        print('[v625 rollback] 完成（employees.org_id 保留）')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v625 rollback] 失败: {0}'.format(exc))
        return False


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v625 rollback] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return rollback_conn(conn)
    finally:
        conn.close()


downgrade = rollback


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
