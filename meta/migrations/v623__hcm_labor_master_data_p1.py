# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移按平台口径直写建表/ALTER/枚举/权限/菜单与默认授权，并保证幂等。
"""[HCM 劳动力主数据 P1] v623 迁移。

依据: docs/specs/spec-hcm-labor-p1-implementation-2026-12-19.md §2–§3
职责:
  1. 新建表：absence_eligibility_profiles / time_entry_codes（含租户列与唯一约束）；
  2. ALTER：absence_plans 增加 plan_kind / eligibility_profile_id / accrual_term /
     plan_year_start_month；attendance_payroll_input_lines 增加 time_entry_code_id / project_id；
  3. 枚举组：absence_plan_kind / absence_accrual_term / time_entry_category / time_entry_unit；
  4. 菜单 2 个（att-absence-eligibility-profile-list / att-time-entry-code-list）、
     权限码 8 个、管理员默认授权；
  5. 不预置业务数据（不播种 profile / time_entry_code 行）。
幂等: CREATE TABLE IF NOT EXISTS；列按列探测跳过；菜单/权限/授权/枚举按业务键判重。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    sqlite_ddl_with_autoincrement as _ms_ddl,
    table_columns as _ms_table_columns,
)
from meta.migrations._seed_helper import (
    delete_enum_types,
    delete_menu,
    delete_permissions,
    ensure_enum_types,
    ensure_menu,
    ensure_permissions,
    verify_enum_types,
    verify_menu,
    verify_permissions,
)

GROUP_CODE = 'time-attendance'
SEED_TS = '2026-12-19 00:00:00'

NEW_TABLES: Tuple[Tuple[str, str, Tuple[str, ...]], ...] = (
    ('absence_eligibility_profiles', """
CREATE TABLE IF NOT EXISTS absence_eligibility_profiles (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    org_id INTEGER,
    min_service_days INTEGER,
    max_service_days INTEGER,
    min_weekly_hours REAL,
    max_weekly_hours REAL,
    gender_limit VARCHAR(16) NOT NULL DEFAULT 'ANY' CHECK (gender_limit IN ('ANY', 'MALE', 'FEMALE')),
    effective_from DATETIME,
    effective_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)""", (
        'CREATE INDEX IF NOT EXISTS idx_absence_eligibility_profiles_status '
        'ON absence_eligibility_profiles(status)',
    )),
    ('time_entry_codes', """
CREATE TABLE IF NOT EXISTS time_entry_codes (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    category VARCHAR(16) NOT NULL DEFAULT 'WORK' CHECK (category IN ('WORK', 'OVERTIME', 'ABSENCE', 'MANUAL')),
    unit VARCHAR(16) NOT NULL DEFAULT 'HOUR' CHECK (unit IN ('DAY', 'HOUR', 'MINUTE')),
    org_id INTEGER,
    effective_from DATETIME,
    effective_to DATETIME,
    status VARCHAR(16) NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'inactive')),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
)""", (
        'CREATE INDEX IF NOT EXISTS idx_time_entry_codes_status ON time_entry_codes(status)',
    )),
)

#: 扩展列（表 → [(列定义 SQL, 列名)]）
EXTEND_COLUMNS: Dict[str, Tuple[Tuple[str, str], ...]] = {
    'absence_plans': (
        ("plan_kind VARCHAR(32) NOT NULL DEFAULT 'STANDARD' "
         "CHECK (plan_kind IN ('STANDARD', 'QUALIFICATION', 'DONATION', 'COMPENSATORY'))",
         'plan_kind'),
        ('eligibility_profile_id INTEGER', 'eligibility_profile_id'),
        ("accrual_term VARCHAR(32) NOT NULL DEFAULT 'CALENDAR_YEAR' "
         "CHECK (accrual_term IN ('CALENDAR_YEAR', 'ANNIVERSARY', 'PLAN_YEAR', 'FIXED'))",
         'accrual_term'),
        ('plan_year_start_month INTEGER', 'plan_year_start_month'),
    ),
    'attendance_payroll_input_lines': (
        ('time_entry_code_id INTEGER', 'time_entry_code_id'),
        ('project_id INTEGER', 'project_id'),
    ),
}

#: 索引导出（旧库建列后补充）
EXTRA_INDEXES: Tuple[str, ...] = (
    'CREATE INDEX IF NOT EXISTS idx_absence_plans_eligibility_profile '
    'ON absence_plans(eligibility_profile_id)',
)

NEW_ENUMS: List[Tuple[str, str, List[Tuple[str, str, str]]]] = [
    ('absence_plan_kind', '假期计划分型', [
        ('STANDARD', '标准假期', 'Standard'),
        ('QUALIFICATION', '资格假期', 'Qualification'),
        ('DONATION', '捐赠假期', 'Donation'),
        ('COMPENSATORY', '补偿假期', 'Compensatory'),
    ]),
    ('absence_accrual_term', '假期应计周期', [
        ('CALENDAR_YEAR', '自然年', 'Calendar Year'),
        ('ANNIVERSARY', '入职周年', 'Anniversary'),
        ('PLAN_YEAR', '计划年度', 'Plan Year'),
        ('FIXED', '固定日期', 'Fixed'),
    ]),
    ('time_entry_category', '时间录入类别', [
        ('WORK', '工作', 'Work'),
        ('OVERTIME', '加班', 'Overtime'),
        ('ABSENCE', '假勤', 'Absence'),
        ('MANUAL', '手工', 'Manual'),
    ]),
    ('time_entry_unit', '时间录入单位', [
        ('DAY', '天', 'Day'),
        ('HOUR', '小时', 'Hour'),
        ('MINUTE', '分钟', 'Minute'),
    ]),
]

MENUS: Tuple[Dict[str, Any], ...] = (
    {
        'menu_code': 'att-absence-eligibility-profile-list',
        'menu_name': '假期资格条件',
        'menu_path': '/time-attendance/absence-eligibility-profiles',
        'page_type': 'object_list',
        'object_types': json.dumps(['absence_eligibility_profile'], ensure_ascii=False),
        'primary_object_type': 'absence_eligibility_profile',
        'required_permissions': json.dumps(['absence_eligibility_profile:read']),
        'icon': 'List',
        'color': '#409EFF',
        'description': '假期资格条件（组织/司龄/周工时/性别限制）',
        'sort_order': 60,
    },
    {
        'menu_code': 'att-time-entry-code-list',
        'menu_name': '时间录入码',
        'menu_path': '/time-attendance/time-entry-codes',
        'page_type': 'object_list',
        'object_types': json.dumps(['time_entry_code'], ensure_ascii=False),
        'primary_object_type': 'time_entry_code',
        'required_permissions': json.dumps(['time_entry_code:read']),
        'icon': 'Document',
        'color': '#409EFF',
        'description': '时间录入码（类别/计量单位/有效期）',
        'sort_order': 220,
    },
)

PERMISSION_SEEDS: Tuple[Tuple[str, str], ...] = (
    ('absence_eligibility_profile:read', '查看假期资格条件'),
    ('absence_eligibility_profile:create', '新建假期资格条件'),
    ('absence_eligibility_profile:update', '编辑假期资格条件'),
    ('absence_eligibility_profile:delete', '删除假期资格条件'),
    ('time_entry_code:read', '查看时间录入码'),
    ('time_entry_code:create', '新建时间录入码'),
    ('time_entry_code:update', '编辑时间录入码'),
    ('time_entry_code:delete', '删除时间录入码'),
)

ALL_CODES = tuple(code for code, _name in PERMISSION_SEEDS)
ROLE_GRANTS: Dict[str, Tuple[str, ...]] = {
    'admin': ALL_CODES,
    'hr_admin': ALL_CODES,
    'hr': ALL_CODES,
    'hr_manager': ALL_CODES,
}
MENU_GRANT_ROLES = tuple(ROLE_GRANTS.keys())


def _has_table(conn, name: str) -> bool:
    return _ms_has_table(conn, name)


def _columns(conn, table: str) -> set:
    try:
        return set(_ms_table_columns(conn, table))
    except Exception:  # noqa: BLE001
        return set()


def _insert_row(conn, table: str, row: Dict[str, Any]) -> None:
    cols = _columns(conn, table)
    keys = [key for key in row if key in cols]
    conn.execute(
        'INSERT INTO %s (%s) VALUES (%s)'
        % (table, ', '.join(keys), ', '.join('?' for _ in keys)),
        [row[key] for key in keys])


# ---------------------------------------------------------------------------
# 1. 表 / 列
# ---------------------------------------------------------------------------

def _create_tables(conn: sqlite3.Connection) -> None:
    for table, ddl, indexes in NEW_TABLES:
        conn.execute(_ms_ddl(ddl))
        for sql in indexes:
            conn.execute(sql)
        print('  + TABLE %s' % table)


def _extend_columns(conn: sqlite3.Connection) -> List[str]:
    added: List[str] = []
    for table, columns in EXTEND_COLUMNS.items():
        if not _has_table(conn, table):
            print('  - [SKIP] 表不存在: %s' % table)
            continue
        existing = _columns(conn, table)
        for ddl, name in columns:
            if name in existing:
                continue
            conn.execute('ALTER TABLE %s ADD COLUMN %s' % (table, ddl))
            print('  + ALTER TABLE %s ADD COLUMN %s' % (table, name))
            added.append('%s.%s' % (table, name))
    for sql in EXTRA_INDEXES:
        try:
            conn.execute(sql)
        except sqlite3.Error:
            pass
    return added


# ---------------------------------------------------------------------------
# 2. 权限 / 默认授权
# ---------------------------------------------------------------------------

def _resolve_set_ids(conn) -> Dict[str, int]:
    if not _has_table(conn, 'permission_sets'):
        return {}
    result: Dict[str, int] = {}
    for code in ROLE_GRANTS:
        row = conn.execute(
            'SELECT id FROM permission_sets WHERE code = ?', (code,)).fetchone()
        if row:
            result[code] = int(row[0])
    return result


def _grant_permissions(conn, set_id: int, codes: Sequence[str]) -> int:
    if not (_has_table(conn, 'permissions')
            and _has_table(conn, 'permission_set_permissions')):
        return 0
    cols = _columns(conn, 'permission_set_permissions')
    granted = 0
    for code in codes:
        perm = conn.execute(
            'SELECT id FROM permissions WHERE code = ?', (code,)).fetchone()
        if not perm:
            continue
        existing = conn.execute(
            'SELECT id FROM permission_set_permissions '
            'WHERE permission_set_id = ? AND permission_id = ?',
            (set_id, perm[0])).fetchone()
        if existing:
            if 'granted' in cols:
                conn.execute(
                    'UPDATE permission_set_permissions SET granted = 1 WHERE id = ?',
                    (existing[0],))
            continue
        _insert_row(conn, 'permission_set_permissions', {
            'permission_set_id': set_id,
            'permission_id': perm[0],
            'granted': 1,
            'created_at': SEED_TS,
        })
        granted += 1
    return granted


def _grant_menus(conn, set_id: int, menu_codes: Sequence[str]) -> int:
    if not _has_table(conn, 'permission_set_menu_permissions'):
        return 0
    granted = 0
    for code in menu_codes:
        existing = conn.execute(
            'SELECT 1 FROM permission_set_menu_permissions '
            'WHERE permission_set_id = ? AND menu_code = ?',
            (set_id, code)).fetchone()
        if existing:
            continue
        _insert_row(conn, 'permission_set_menu_permissions', {
            'permission_set_id': set_id,
            'menu_code': code,
            'created_at': SEED_TS,
        })
        granted += 1
    return granted


def _do_grants(conn) -> int:
    total = 0
    menu_codes = tuple(row['menu_code'] for row in MENUS)
    for role_code, set_id in _resolve_set_ids(conn).items():
        total += _grant_permissions(conn, set_id, ROLE_GRANTS[role_code])
        if role_code in MENU_GRANT_ROLES:
            total += _grant_menus(conn, set_id, menu_codes)
    return total


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def migrate_conn(conn: sqlite3.Connection) -> bool:
    _create_tables(conn)
    _extend_columns(conn)
    ensure_enum_types(conn, NEW_ENUMS)
    ensure_permissions(conn, PERMISSION_SEEDS)
    ensure_menu(conn, MENUS, group_code=GROUP_CODE)
    _do_grants(conn)
    return True


def requires_tables() -> list:
    return ['absence_plans', 'attendance_payroll_input_lines',
            'enum_types', 'enum_values',
            'permissions', 'permission_sets', 'permission_set_permissions',
            'permission_set_menu_permissions', 'menus']


def prerequisites() -> list:
    return []


def migrate(db_path, skip_backup: bool = False) -> bool:  # noqa: ARG001
    path = Path(db_path)
    if not path.exists():
        print('[v623] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v623] 开始: HCM 劳动力主数据 P1（资格条件/时间录入码 + 计划分型 + 维度）')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v623] 迁移提交完成')
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v623 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        problems: List[str] = []
        for table, _ddl, _indexes in NEW_TABLES:
            if not _has_table(conn, table):
                problems.append('缺表: %s' % table)
            else:
                cols = _columns(conn, table)
                if 'tenant_id' not in cols:
                    problems.append('缺列: %s.tenant_id' % table)
        for table, columns in EXTEND_COLUMNS.items():
            if not _has_table(conn, table):
                problems.append('缺表: %s' % table)
                continue
            existing = _columns(conn, table)
            for _ddl, name in columns:
                if name not in existing:
                    problems.append('缺扩展列: %s.%s' % (table, name))
        problems.extend(verify_menu(conn, MENUS, group_code=GROUP_CODE))
        problems.extend(verify_permissions(conn, ALL_CODES))
        if _has_table(conn, 'enum_types') and _has_table(conn, 'enum_values'):
            problems.extend(verify_enum_types(conn, NEW_ENUMS))
        set_ids = _resolve_set_ids(conn)
        if 'admin' not in set_ids:
            print('[v623 verify] [warn] 未找到系统管理员权限集 admin，跳过默认授权校验')
        elif _has_table(conn, 'permission_set_permissions'):
            for code in ALL_CODES:
                perm = conn.execute(
                    'SELECT id FROM permissions WHERE code = ?', (code,)).fetchone()
                if not perm:
                    continue
                grant = conn.execute(
                    'SELECT 1 FROM permission_set_permissions '
                    'WHERE permission_set_id = ? AND permission_id = ?',
                    (set_ids['admin'], perm[0])).fetchone()
                if not grant:
                    problems.append('admin 未授权: %s' % code)
        if problems:
            print('[v623 verify] 失败:')
            for item in problems:
                print('  ! %s' % item)
            return False
        print('[v623 verify] 通过')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v623 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        delete_menu(conn, MENUS)
        if _has_table(conn, 'permission_set_permissions'):
            marks = ', '.join('?' for _ in ALL_CODES)
            conn.execute(
                'DELETE FROM permission_set_permissions WHERE permission_id IN '
                '(SELECT id FROM permissions WHERE code IN (%s))' % marks, ALL_CODES)
        if _has_table(conn, 'permission_set_menu_permissions'):
            codes = [row['menu_code'] for row in MENUS]
            marks = ', '.join('?' for _ in codes)
            conn.execute(
                'DELETE FROM permission_set_menu_permissions WHERE menu_code IN (%s)'
                % marks, codes)
        delete_permissions(conn, ALL_CODES)
        delete_enum_types(conn, NEW_ENUMS)
        for table, columns in EXTEND_COLUMNS.items():
            if not _has_table(conn, table):
                continue
            existing = _columns(conn, table)
            for _ddl, name in columns:
                if name in existing:
                    try:
                        conn.execute('ALTER TABLE %s DROP COLUMN %s' % (table, name))
                    except sqlite3.OperationalError:
                        pass
        for table, _ddl, _indexes in NEW_TABLES:
            conn.execute('DROP TABLE IF EXISTS %s' % table)
        conn.commit()
        print('[v623 rollback] 已回滚')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
