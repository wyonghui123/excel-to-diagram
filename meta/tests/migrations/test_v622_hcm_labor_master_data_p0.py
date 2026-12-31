# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移用例在用例级隔离库自建迁移前最小旧表与演示前置数据。
# ALLOW_SQLITE_SYNTAX: 旧版基线 DDL 用 AUTOINCREMENT（按 is_pg_shim 替换为 BIGSERIAL），并用 PRAGMA table_info 校验扩展列。
"""v622 迁移测试：HCM 劳动力主数据 P0（扩展列 + 菜单/权限 + 演示租户种子）。

依据: docs/specs/spec-hcm-labor-master-data-2026-12-19.md §9.3 T01–T05
"""

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v622__hcm_labor_master_data_p0 as v622
from meta.tests.test_db_support import new_compat_conn

_BASE_DDL = """
CREATE TABLE orgs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code TEXT NOT NULL, name TEXT NOT NULL
);
CREATE TABLE employees (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employee_no TEXT, name TEXT,
    status TEXT NOT NULL DEFAULT 'active'
);
CREATE TABLE calendars (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code TEXT NOT NULL, name TEXT,
    status TEXT NOT NULL DEFAULT 'active'
);
CREATE TABLE locations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code TEXT NOT NULL, name TEXT,
    latitude REAL, longitude REAL
);
CREATE TABLE attendance_work_time_systems (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code TEXT NOT NULL, name TEXT
);
CREATE TABLE attendance_punch_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code TEXT NOT NULL, name TEXT,
    status TEXT NOT NULL DEFAULT 'active'
);
CREATE TABLE attendance_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code TEXT NOT NULL, name TEXT,
    group_type TEXT NOT NULL DEFAULT 'FIXED',
    work_time_system_id INTEGER,
    default_shift_id INTEGER,
    calendar_id INTEGER,
    punch_rule_id INTEGER,
    approval_policy_id INTEGER,
    effective_from DATE, effective_to DATE,
    org_id INTEGER,
    status TEXT NOT NULL DEFAULT 'DRAFT',
    created_at TEXT, updated_at TEXT,
    uid TEXT,
    UNIQUE (tenant_id, code)
);
CREATE TABLE attendance_group_members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    group_id INTEGER NOT NULL,
    employee_id INTEGER,
    scope_type TEXT NOT NULL DEFAULT 'EMPLOYEE',
    scope_id INTEGER,
    effective_from DATE, effective_to DATE,
    created_at TEXT, updated_at TEXT
);
CREATE TABLE attendance_punch_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employee_id INTEGER, status TEXT
);
CREATE TABLE absence_types (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code TEXT NOT NULL, name TEXT
);
CREATE TABLE absence_reasons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code TEXT NOT NULL, name TEXT
);
CREATE TABLE shifts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code TEXT NOT NULL, name TEXT,
    start_time TEXT, end_time TEXT,
    crosses_midnight INTEGER DEFAULT 0,
    break_minutes INTEGER DEFAULT 0,
    shift_type TEXT NOT NULL DEFAULT 'regular',
    org_id INTEGER,
    is_active INTEGER DEFAULT 1,
    valid_from DATE, valid_to DATE,
    created_at TEXT, updated_at TEXT,
    UNIQUE (tenant_id, code)
);
CREATE TABLE resource_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code TEXT NOT NULL, name TEXT,
    group_kind TEXT NOT NULL DEFAULT 'work_center',
    org_id INTEGER,
    is_active INTEGER DEFAULT 1,
    valid_from DATE, valid_to DATE,
    created_at TEXT, updated_at TEXT,
    UNIQUE (tenant_id, code)
);
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE, name TEXT
);
CREATE TABLE permission_sets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE NOT NULL, name TEXT,
    is_active INTEGER DEFAULT 1, is_system INTEGER DEFAULT 0,
    created_at TEXT
);
CREATE TABLE permission_set_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    permission_set_id INTEGER NOT NULL,
    permission_id INTEGER NOT NULL,
    granted INTEGER NOT NULL DEFAULT 1,
    created_at TEXT
);
CREATE TABLE permission_set_menu_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    permission_set_id INTEGER NOT NULL,
    menu_code TEXT NOT NULL,
    created_at TEXT
);
CREATE TABLE menus (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    menu_code TEXT UNIQUE, menu_name TEXT, menu_path TEXT, page_type TEXT,
    object_types TEXT, primary_object_type TEXT, required_permissions TEXT,
    parent_menu TEXT, icon TEXT, color TEXT, description TEXT,
    sort_order INTEGER, is_active INTEGER, show_in_sidebar INTEGER,
    auto_generated INTEGER
);
CREATE TABLE menu_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    menu_code TEXT UNIQUE, menu_name TEXT, menu_path TEXT,
    required_permissions TEXT, parent_menu TEXT, icon TEXT,
    sort_order INTEGER, is_active INTEGER
);
"""


def _make_conn(tmp_path, with_prereqs=True):
    conn = new_compat_conn('hcm_p0_v622.db', tmp_path=tmp_path)
    ddl = _BASE_DDL
    if getattr(conn, 'is_pg_shim', False):
        ddl = ddl.replace(
            'INTEGER PRIMARY KEY AUTOINCREMENT', 'BIGSERIAL PRIMARY KEY')
    for stmt in ddl.split(';'):
        if stmt.strip():
            conn.execute(stmt)
    conn.execute(
        "INSERT INTO permission_sets (id, code, name, is_active, is_system) "
        "VALUES (1, 'admin', '系统管理员', 1, 1)")
    conn.execute(
        "INSERT INTO permissions (code, name) VALUES ('absence_reason:read', '查看请假原因')")
    if with_prereqs:
        conn.execute("INSERT INTO orgs (id, tenant_id, code, name) VALUES (1, 1, 'ORG1', '总部')")
        conn.execute(
            "INSERT INTO employees (id, tenant_id, employee_no, name, status) "
            "VALUES (1, 1, 'E-001', '演练员工', 'active')")
        conn.execute(
            "INSERT INTO calendars (id, tenant_id, code, name, status) "
            "VALUES (2, 1, 'CAL-000002', '厂区日历', 'active')")
        conn.execute(
            "INSERT INTO calendars (id, tenant_id, code, name, status) "
            "VALUES (1, 1, 'CAL-000001', '中国基准日历', 'active')")
        conn.execute(
            "INSERT INTO attendance_work_time_systems (id, tenant_id, code, name) "
            "VALUES (1, 1, 'STANDARD', '标准工时制')")
        conn.execute(
            "INSERT INTO attendance_punch_rules (id, tenant_id, code, name, status) "
            "VALUES (1, 1, 'DEFAULT', '默认打卡规则', 'active')")
        conn.execute(
            "INSERT INTO locations (id, tenant_id, code, name) "
            "VALUES (3, 1, 'SITE-SH', '上海园区')")
    if getattr(conn, 'is_pg_shim', False):
        conn.execute(
            "SELECT setval(pg_get_serial_sequence('orgs', 'id'), "
            "(SELECT COALESCE(MAX(id), 1) FROM orgs))")
        conn.execute(
            "SELECT setval(pg_get_serial_sequence('employees', 'id'), "
            "(SELECT COALESCE(MAX(id), 1) FROM employees))")
        conn.execute(
            "SELECT setval(pg_get_serial_sequence('calendars', 'id'), "
            "(SELECT COALESCE(MAX(id), 1) FROM calendars))")
        conn.execute(
            "SELECT setval(pg_get_serial_sequence('locations', 'id'), "
            "(SELECT COALESCE(MAX(id), 1) FROM locations))")
        conn.execute(
            "SELECT setval(pg_get_serial_sequence('attendance_work_time_systems', 'id'), "
            "(SELECT COALESCE(MAX(id), 1) FROM attendance_work_time_systems))")
        conn.execute(
            "SELECT setval(pg_get_serial_sequence('attendance_punch_rules', 'id'), "
            "(SELECT COALESCE(MAX(id), 1) FROM attendance_punch_rules))")
        conn.execute(
            "SELECT setval(pg_get_serial_sequence('permissions', 'id'), "
            "(SELECT COALESCE(MAX(id), 1) FROM permissions))")
        conn.execute(
            "SELECT setval(pg_get_serial_sequence('permission_sets', 'id'), "
            "(SELECT COALESCE(MAX(id), 1) FROM permission_sets))")
    conn.commit()
    return conn


def test_migrate_verify_and_columns(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v622.migrate_conn(conn) is True
        conn.commit()
        assert v622.verify_conn(conn) is True
        for table, columns in v622.EXTEND_COLUMNS.items():
            existing = {r[1] for r in conn.execute('PRAGMA table_info(%s)' % table)}
            for name, _ddl in columns:
                assert name in existing
    finally:
        conn.close()


def test_menus_and_permissions_and_admin_grants(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v622.migrate_conn(conn) is True
        conn.commit()
        menus = {r[0]: (r[1], r[2]) for r in conn.execute(
            'SELECT menu_code, parent_menu, is_active FROM menus')}
        assert set(menus) == {
            'att-absence-reason-list', 'att-piece-rate-rule-list',
            'att-piece-rate-record-list'}
        for parent, active in menus.values():
            assert parent == 'time-attendance'
            assert active == 1
        assert conn.execute(
            'SELECT COUNT(*) FROM menu_permissions '
            'WHERE menu_code IN (%s) AND is_active=1'
            % ', '.join('?' for _ in menus), tuple(menus)).fetchone()[0] == 3

        perms = {r[0] for r in conn.execute('SELECT code FROM permissions')}
        assert set(code for code, _name in v622.PERMISSION_SEEDS) <= perms

        admin_grants = {r[0] for r in conn.execute(
            'SELECT p.code FROM permission_set_permissions sp '
            'JOIN permissions p ON p.id = sp.permission_id '
            'WHERE sp.permission_set_id = 1 AND sp.granted = 1')}
        assert set(v622.ALL_CODES) <= admin_grants
        menu_grants = {r[0] for r in conn.execute(
            'SELECT menu_code FROM permission_set_menu_permissions '
            'WHERE permission_set_id = 1')}
        assert menu_grants == {
            'att-absence-reason-list', 'att-piece-rate-rule-list',
            'att-piece-rate-record-list'}
        # 不预置 absence_reasons 业务数据
        assert conn.execute('SELECT COUNT(*) FROM absence_reasons').fetchone()[0] == 0
    finally:
        conn.close()


def test_demo_tenant_seed_and_idempotency(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v622.migrate_conn(conn) is True
        conn.commit()
        assert v622.migrate_conn(conn) is True
        conn.commit()
        assert v622.verify_conn(conn) is True
        assert conn.execute(
            "SELECT COUNT(*) FROM shifts WHERE tenant_id=1 AND code='DAY-STD'"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM resource_groups WHERE tenant_id=1 AND code='WC-DEFAULT'"
        ).fetchone()[0] == 1
        group = conn.execute(
            'SELECT id, calendar_id, work_location_id, default_shift_id, status '
            "FROM attendance_groups WHERE tenant_id=1 AND code='GRP-DEFAULT'"
        ).fetchone()
        assert group is not None
        group_id, calendar_id, location_id, shift_id, status = group
        assert calendar_id == 1  # 优先 CAL-000001
        assert location_id == 3  # SITE-SH
        assert shift_id is not None
        assert status == 'ACTIVE'
        members = conn.execute(
            'SELECT employee_id, scope_type FROM attendance_group_members '
            'WHERE tenant_id=1 AND group_id=?', (group_id,)).fetchall()
        assert members == [(1, 'EMPLOYEE')]
    finally:
        conn.close()


def test_menu_codes_registered_in_migration_owned():
    from meta.scripts.init_menu_permissions import MIGRATION_OWNED_MENUS
    expected = {row['menu_code'] for row in v622.MENUS}
    assert expected <= set(MIGRATION_OWNED_MENUS)


def test_demo_seed_skips_without_prerequisites(tmp_path):
    conn = _make_conn(tmp_path, with_prereqs=False)
    try:
        assert v622.migrate_conn(conn) is True
        conn.commit()
        assert v622.verify_conn(conn) is True
        assert conn.execute('SELECT COUNT(*) FROM attendance_groups').fetchone()[0] == 0
        assert conn.execute('SELECT COUNT(*) FROM shifts').fetchone()[0] == 0
    finally:
        conn.close()
