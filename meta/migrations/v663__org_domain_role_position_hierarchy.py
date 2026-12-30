# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移对象（生产不执行 down migration）。
"""[v628 2026-12-18] 岗位汇报线 + 组织角色分派：建表 + 回填 + verify/rollback（OD-P4-1）。

依据: docs/specs/spec-org-domain-unification-2026-12-18.md §2.6 / §3 OD-P4-1 / §4

范围:
  · 按 meta/schemas/position_hierarchy_edge.yaml / org_role_assignment.yaml
    生成语义建 2 表与索引；
  · 回填 position.reports_to_position_id → reports_to 边
    （effective_from = COALESCE(date(created_at), '1970-01-01'), effective_to NULL）；
  · 回填 orgs.manager_id → org_role_assignments(org, manager, user, primary)
    org_unit.manager_employee_id → org_role_assignments(org_unit, manager, employee, primary)；
  · 旧列保持原值不变（降为只读兼容投影，由领域服务同事务维护）。

幂等:
  表/索引 IF NOT EXISTS；边按 (position_id, hierarchy_type_code, effective_from) 判存；
  角色按 (org_entity, org_id, role_code, effective_from) 判存。

回滚:
  删除 position_hierarchy_edges / org_role_assignments 与索引；旧列数据保留。
"""
import sqlite3
from pathlib import Path

from meta.core import org_domain
from meta.migrations._migration_schema import (
    has_table,
    migrate_ddl,
    table_columns,
)

POSITION_TABLE = 'position'
EDGE_TABLE = 'position_hierarchy_edges'
ROLE_TABLE = 'org_role_assignments'
PRIMARY_EDGE_TYPE = 'reports_to'
MANAGER_ROLE = 'manager'
INITIAL_EFFECTIVE_FROM = '1970-01-01'

DDL = (
    '''CREATE TABLE IF NOT EXISTS position_hierarchy_edges (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    hierarchy_type_code VARCHAR(32) NOT NULL CHECK (hierarchy_type_code IN ('reports_to', 'matrix', 'project')),
    position_id INTEGER NOT NULL,
    reports_to_position_id INTEGER NOT NULL,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (position_id) REFERENCES position(id),
    FOREIGN KEY (reports_to_position_id) REFERENCES position(id)
)''',
    '''CREATE TABLE IF NOT EXISTS org_role_assignments (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    org_entity VARCHAR(16) NOT NULL CHECK (org_entity IN ('org', 'org_unit')),
    org_id INTEGER NOT NULL,
    role_code VARCHAR(32) NOT NULL CHECK (role_code IN ('manager')),
    assignee_type VARCHAR(16) NOT NULL CHECK (assignee_type IN ('employee', 'user')),
    assignee_id INTEGER NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 0,
    effective_from DATETIME NOT NULL,
    effective_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)''',
)

INDEXES = (
    'CREATE UNIQUE INDEX IF NOT EXISTS idx_position_hierarchy_edge_unique '
    'ON position_hierarchy_edges(tenant_id, position_id, hierarchy_type_code, effective_from)',
    'CREATE INDEX IF NOT EXISTS idx_position_hierarchy_edges_position_id '
    'ON position_hierarchy_edges(position_id)',
    'CREATE INDEX IF NOT EXISTS idx_position_hierarchy_edge_parent '
    'ON position_hierarchy_edges(reports_to_position_id)',
    'CREATE INDEX IF NOT EXISTS idx_position_hierarchy_edge_type '
    'ON position_hierarchy_edges(hierarchy_type_code, effective_from)',
    'CREATE INDEX IF NOT EXISTS idx_position_hierarchy_edges_tenant '
    'ON position_hierarchy_edges(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS idx_org_role_assignment_unique '
    'ON org_role_assignments(tenant_id, org_entity, org_id, role_code, effective_from)',
    'CREATE INDEX IF NOT EXISTS idx_org_role_assignment_primary '
    'ON org_role_assignments(org_entity, org_id, role_code, is_primary, status)',
    'CREATE INDEX IF NOT EXISTS idx_org_role_assignment_assignee '
    'ON org_role_assignments(assignee_type, assignee_id)',
    'CREATE INDEX IF NOT EXISTS idx_org_role_assignments_tenant '
    'ON org_role_assignments(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_org_role_assignments_uid '
    'ON org_role_assignments(uid)',
)

ALL_TABLES = (ROLE_TABLE, EDGE_TABLE)
ALL_INDEXES = (
    'idx_position_hierarchy_edge_unique',
    'idx_position_hierarchy_edges_position_id',
    'idx_position_hierarchy_edge_parent',
    'idx_position_hierarchy_edge_type',
    'idx_position_hierarchy_edges_tenant',
    'idx_org_role_assignment_unique',
    'idx_org_role_assignment_primary',
    'idx_org_role_assignment_assignee',
    'idx_org_role_assignments_tenant',
    'ux_org_role_assignments_uid',
)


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


def _edge_tenant(conn):
    return 1


def _backfill_edges(conn):
    if not _table_exists(conn, POSITION_TABLE):
        return 0
    cols = _columns(conn, POSITION_TABLE)
    if 'reports_to_position_id' not in cols:
        return 0
    created_expr = ("COALESCE(SUBSTR(CAST(created_at AS TEXT), 1, 10), '{0}')".format(INITIAL_EFFECTIVE_FROM)
                    if 'created_at' in cols else "'{0}'".format(INITIAL_EFFECTIVE_FROM))
    tenant_expr = 'COALESCE(tenant_id, 1)' if 'tenant_id' in cols else '1'
    rows = conn.execute(
        'SELECT id, reports_to_position_id, {0}, {1} FROM position '
        'WHERE reports_to_position_id IS NOT NULL ORDER BY id'.format(
            created_expr, tenant_expr)).fetchall()
    inserted = 0
    for pos_id, parent_id, eff, tenant_id in rows:
        eff_text = str(eff or INITIAL_EFFECTIVE_FROM)[:10]
        if parent_id == pos_id:
            print('  - [CONFLICT] 岗位 {0} reports_to_position_id 指向自身，回填跳过'.format(pos_id))
            continue
        if conn.execute(
                'SELECT 1 FROM position_hierarchy_edges WHERE position_id = ? '
                'AND hierarchy_type_code = ? AND SUBSTR(CAST(effective_from AS TEXT), 1, 10) = ?',
                (pos_id, PRIMARY_EDGE_TYPE, eff_text)).fetchone():
            continue
        conn.execute(
            'INSERT INTO position_hierarchy_edges (tenant_id, hierarchy_type_code, '
            'position_id, reports_to_position_id, effective_from, effective_to) '
            'VALUES (?, ?, ?, ?, ?, NULL)',
            (tenant_id or 1, PRIMARY_EDGE_TYPE, pos_id, parent_id, eff_text))
        inserted += 1
    print('  + POSITION EDGE 回填 {0} 条'.format(inserted))
    return inserted


def _insert_manager_role(conn, entity, org_id, assignee_type, assignee_id, tenant_id):
    if conn.execute(
            'SELECT 1 FROM org_role_assignments WHERE org_entity = ? AND org_id = ? '
            'AND role_code = ? AND SUBSTR(CAST(effective_from AS TEXT), 1, 10) = ?',
            (entity, org_id, MANAGER_ROLE, INITIAL_EFFECTIVE_FROM)).fetchone():
        return False
    conn.execute(
        'INSERT INTO org_role_assignments (tenant_id, org_entity, org_id, role_code, '
        'assignee_type, assignee_id, is_primary, effective_from, effective_to, status) '
        'VALUES (?, ?, ?, ?, ?, ?, 1, ?, NULL, ?)',
        (tenant_id or 1, entity, org_id, MANAGER_ROLE, assignee_type,
         assignee_id, INITIAL_EFFECTIVE_FROM, 'active'))
    return True


def _backfill_roles(conn):
    inserted = 0
    if _table_exists(conn, 'orgs'):
        cols = _columns(conn, 'orgs')
        if 'manager_id' in cols:
            tenant_expr = 'COALESCE(tenant_id, 1)' if 'tenant_id' in cols else '1'
            rows = conn.execute(
                'SELECT id, manager_id, {0} FROM orgs WHERE manager_id IS NOT NULL '
                'ORDER BY id'.format(tenant_expr)).fetchall()
            for org_id, manager_id, tenant_id in rows:
                if _insert_manager_role(
                        conn, 'org', org_id, 'user', manager_id, tenant_id):
                    inserted += 1
    if _table_exists(conn, 'org_unit'):
        cols = _columns(conn, 'org_unit')
        if 'manager_employee_id' in cols:
            tenant_expr = 'COALESCE(tenant_id, 1)' if 'tenant_id' in cols else '1'
            rows = conn.execute(
                'SELECT id, manager_employee_id, {0} FROM org_unit '
                'WHERE manager_employee_id IS NOT NULL ORDER BY id'.format(
                    tenant_expr)).fetchall()
            for org_id, employee_id, tenant_id in rows:
                if _insert_manager_role(
                        conn, 'org_unit', org_id, 'employee', employee_id, tenant_id):
                    inserted += 1
    print('  + ORG ROLE 回填 {0} 条'.format(inserted))
    return inserted


def _apply(conn):
    for ddl in DDL:
        conn.execute(migrate_ddl(conn, ddl))
    for ddl in INDEXES:
        conn.execute(ddl)
    _backfill_edges(conn)
    _backfill_roles(conn)


def migrate_conn(conn):
    _apply(conn)
    return True


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return []


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v628] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v628] 开始: 岗位汇报线/组织角色分派建表 + 旧列回填')
        _apply(conn)
        conn.commit()
        print('[v628] 迁移提交完成')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v628] 失败: {0}'.format(exc))
        raise
    finally:
        conn.close()


# --------------------------------------------------------------------- verify
def _interval_rows(conn, select_sql, key_indexes):
    """校验按 key 的区间半开非重叠且仅最后一行开放。

    select_sql 末两列必须为 effective_from, effective_to；key_indexes 指向 key 列。
    """
    problems = []
    grouped = {}
    for row in conn.execute(select_sql).fetchall():
        key = tuple(row[i] for i in key_indexes)
        grouped.setdefault(key, []).append((row[-2], row[-1]))
    for key, rows in grouped.items():
        rows.sort(key=lambda r: str(r[0])[:10])
        prev_to = None
        for index, (eff_from_raw, eff_to_raw) in enumerate(rows):
            eff_from = str(eff_from_raw)[:10]
            eff_to = str(eff_to_raw)[:10] if eff_to_raw is not None else None
            if eff_to is not None and eff_to <= eff_from:
                problems.append('{0} 区间非法 [{1},{2})'.format(key, eff_from, eff_to))
            if prev_to is not None and eff_from < prev_to:
                problems.append('{0} 区间重叠({1})'.format(key, eff_from))
            if eff_to is None and index != len(rows) - 1:
                problems.append('{0} 非最后一行存在开放区间'.format(key))
            prev_to = eff_to
    return problems


def _verify_edges(conn):
    problems = []
    problems.extend(_interval_rows(
        conn,
        'SELECT position_id, hierarchy_type_code, effective_from, effective_to '
        'FROM position_hierarchy_edges ORDER BY position_id, hierarchy_type_code, '
        'effective_from',
        (0, 1)))
    # 自指 / 存在性 / reports_to 单父 / 成环
    position_ids = set()
    if _table_exists(conn, POSITION_TABLE):
        position_ids = {r[0] for r in conn.execute('SELECT id FROM position')}
    open_parent = {}
    for pos_id, parent_id, eff_from, eff_to in conn.execute(
            'SELECT position_id, reports_to_position_id, effective_from, effective_to '
            "FROM position_hierarchy_edges WHERE hierarchy_type_code = 'reports_to' "
            'ORDER BY position_id, effective_from').fetchall():
        if pos_id == parent_id:
            problems.append('岗位汇报线自指: position_id={0}'.format(pos_id))
        if position_ids:
            if pos_id not in position_ids:
                problems.append('汇报线岗位不存在: {0}'.format(pos_id))
            if parent_id not in position_ids:
                problems.append('汇报线上级岗位不存在: {0}'.format(parent_id))
        if eff_to is None:
            if pos_id in open_parent:
                problems.append('岗位 {0} 存在多条开放 reports_to 边'.format(pos_id))
            open_parent[pos_id] = parent_id
    # 成环检测
    for start in open_parent:
        seen = set()
        current = start
        while current in open_parent:
            if current in seen:
                problems.append('岗位 reports_to 存在环: {0}'.format(start))
                break
            seen.add(current)
            current = open_parent[current]
    # 旧列 parity：非空 reports_to_position_id 必须有当前边且一致
    if _table_exists(conn, POSITION_TABLE) and 'reports_to_position_id' in _columns(conn, POSITION_TABLE):
        for pos_id, parent_id in conn.execute(
                'SELECT id, reports_to_position_id FROM position '
                'WHERE reports_to_position_id IS NOT NULL').fetchall():
            current = open_parent.get(pos_id)
            if current is None:
                problems.append('旧列 parity 缺失: position {0} 无 reports_to 边'.format(pos_id))
            elif current != parent_id:
                problems.append('旧列 parity 不一致: position {0} 旧={1} 边={2}'.format(
                    pos_id, parent_id, current))
    return problems


def _verify_roles(conn):
    problems = []
    problems.extend(_interval_rows(
        conn,
        'SELECT org_entity, org_id, role_code, effective_from, effective_to '
        "FROM org_role_assignments WHERE status = 'active' "
        'ORDER BY org_entity, org_id, role_code, effective_from',
        (0, 1, 2)))
    valid_roles = set(org_domain.enum_codes().get('org_role_type') or ())
    valid_assignees = set(org_domain.enum_codes().get('org_assignee_type') or ())
    for org_entity, org_id, role_code, assignee_type in conn.execute(
            'SELECT DISTINCT org_entity, org_id, role_code, assignee_type '
            'FROM org_role_assignments').fetchall():
        if valid_roles and role_code not in valid_roles:
            problems.append('非法 role_code: {0}'.format(role_code))
        if valid_assignees and assignee_type not in valid_assignees:
            problems.append('非法 assignee_type: {0}'.format(assignee_type))
    # 主负责人唯一（同组织同角色同天至多一个开放 active primary）
    for org_entity, org_id, role_code, count in conn.execute(
            "SELECT org_entity, org_id, role_code, COUNT(*) FROM org_role_assignments "
            "WHERE status = 'active' AND is_primary = 1 AND effective_to IS NULL "
            'GROUP BY org_entity, org_id, role_code HAVING COUNT(*) > 1').fetchall():
        problems.append('主负责人冲突: {0}#{1}/{2} 开放 primary={3}'.format(
            org_entity, org_id, role_code, count))
    # 负责人角色必须有主负责人
    for org_entity, org_id in conn.execute(
            "SELECT DISTINCT org_entity, org_id FROM org_role_assignments "
            "WHERE role_code = ? AND status = 'active' AND effective_to IS NULL",
            (MANAGER_ROLE,)).fetchall():
        primary = conn.execute(
            "SELECT COUNT(*) FROM org_role_assignments WHERE org_entity = ? "
            "AND org_id = ? AND role_code = ? AND status = 'active' "
            'AND is_primary = 1 AND effective_to IS NULL',
            (org_entity, org_id, MANAGER_ROLE)).fetchone()[0]
        if primary != 1:
            problems.append('manager 角色主负责人不唯一: {0}#{1} primary={2}'.format(
                org_entity, org_id, primary))
    # 旧列 parity
    projections = (
        ('org', 'orgs', 'manager_id', 'user'),
        ('org_unit', 'org_unit', 'manager_employee_id', 'employee'),
    )
    for entity, table, column, assignee_type in projections:
        if not _table_exists(conn, table) or column not in _columns(conn, table):
            continue
        tenants = {}
        if 'tenant_id' in _columns(conn, table):
            tenants = {r[0]: r[1] for r in conn.execute(
                'SELECT id, tenant_id FROM {0}'.format(table))}
        for org_id, legacy_value in conn.execute(
                'SELECT id, {0} FROM {1}'.format(column, table)).fetchall():
            row = conn.execute(
                "SELECT assignee_id FROM org_role_assignments WHERE org_entity = ? "
                "AND org_id = ? AND role_code = ? AND status = 'active' "
                'AND is_primary = 1 AND effective_to IS NULL AND assignee_type = ?',
                (entity, org_id, MANAGER_ROLE, assignee_type)).fetchone()
            current = row[0] if row else None
            if current != legacy_value:
                problems.append('旧列 parity 不一致: {0}#{1} 旧={2} 角色={3}'.format(
                    entity, org_id, legacy_value, current))
    return problems


def verify_conn(conn) -> bool:
    ok = True
    for table in ALL_TABLES:
        if not _table_exists(conn, table):
            print('[v628 verify] FAIL: 缺少表 {0}'.format(table))
            ok = False
    if not ok:
        return False
    problems = _verify_edges(conn) + _verify_roles(conn)
    for message in problems[:30]:
        print('[v628 verify] FAIL: {0}'.format(message))
    if problems:
        ok = False
    print('[v628 verify] {0}'.format('PASS' if ok else 'FAIL'))
    return ok


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v628 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    for table in ALL_TABLES:
        conn.execute('DROP TABLE IF EXISTS {0}'.format(table))
    for index in ALL_INDEXES:
        conn.execute('DROP INDEX IF EXISTS {0}'.format(index))
    return True


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v628 rollback] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        rollback_conn(conn)
        conn.commit()
        print('[v628 rollback] 完成（汇报线/角色表已删除，旧列保留）')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v628 rollback] 失败: {0}'.format(exc))
        return False
    finally:
        conn.close()


downgrade = rollback


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
