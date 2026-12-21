# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 结构/元数据迁移按平台既有口径直写 DDL + permissions + menus/menu_permissions
# 与默认授权，并以业务键幂等播种演示租户考勤主数据。
"""[HCM 劳动力主数据 P0] v622 迁移。

依据: docs/specs/spec-hcm-labor-master-data-2026-12-19.md §9.3 T01–T05
职责:
  1. 扩展列：attendance_groups / attendance_punch_records 的 work_location_id；
     absence_types / absence_reasons / attendance_punch_rules 的 effective_from/to；
  2. 3 个考勤菜单（请假原因 / 计件单价规则 / 计件记录）+ menu_permissions；
  3. 权限码补齐 + 默认权限集授权（按 permission_sets.code 查找，不写死 id）；
  4. 演示租户（tenant_id=1）考勤主数据种子：班次 DAY-STD / 工作中心 WC-DEFAULT /
     考勤组 GRP-DEFAULT / 成员（首个 active 员工）；不预置 absence_reasons，
     不新建 CAL-CN-STD。
幂等: 列按列探测跳过；菜单/权限/权限集授权按业务键判重；种子按 code 判重。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    table_columns as _ms_table_columns,
)
from meta.migrations._seed_helper import (
    delete_menu,
    ensure_menu,
    ensure_permissions,
    verify_menu,
    verify_permissions,
)

TENANT_ID = 1
GROUP_CODE = 'time-attendance'
SEED_TS = '2026-12-19 00:00:00'

#: 扩展列（表 → [(列, 列定义)]）
EXTEND_COLUMNS: Dict[str, Tuple[Tuple[str, str], ...]] = {
    'attendance_groups': (
        ('work_location_id', 'INTEGER'),
    ),
    'attendance_punch_records': (
        ('work_location_id', 'INTEGER'),
    ),
    'absence_types': (
        ('effective_from', 'DATE'),
        ('effective_to', 'DATE'),
    ),
    'absence_reasons': (
        ('effective_from', 'DATE'),
        ('effective_to', 'DATE'),
    ),
    'attendance_punch_rules': (
        ('effective_from', 'DATE'),
        ('effective_to', 'DATE'),
    ),
}

MENUS: Tuple[Dict[str, Any], ...] = (
    {
        'menu_code': 'att-absence-reason-list',
        'menu_name': '请假原因',
        'menu_path': '/time-attendance/absence-reasons',
        'page_type': 'object_list',
        'object_types': json.dumps(['absence_reason'], ensure_ascii=False),
        'primary_object_type': 'absence_reason',
        'required_permissions': json.dumps(['absence_reason:read']),
        'icon': 'List',
        'color': '#409EFF',
        'description': '请假原因字典（按假期类型归类的二级原因）',
        'sort_order': 55,
    },
    {
        'menu_code': 'att-piece-rate-rule-list',
        'menu_name': '计件单价规则',
        'menu_path': '/time-attendance/piece-rate-rules',
        'page_type': 'object_list',
        'object_types': json.dumps(['piece_rate_rule'], ensure_ascii=False),
        'primary_object_type': 'piece_rate_rule',
        'required_permissions': json.dumps(['piece_rate_rule:read']),
        'icon': 'Document',
        'color': '#409EFF',
        'description': '计件单价规则（工序/物料匹配、组织优先、有效期与阶梯）',
        'sort_order': 200,
    },
    {
        'menu_code': 'att-piece-rate-record-list',
        'menu_name': '计件记录',
        'menu_path': '/time-attendance/piece-rate-records',
        'page_type': 'object_list',
        'object_types': json.dumps(['piece_rate_record'], ensure_ascii=False),
        'primary_object_type': 'piece_rate_record',
        'required_permissions': json.dumps(['piece_rate_record:read']),
        'icon': 'List',
        'color': '#409EFF',
        'description': '计件产量事实（单价快照与金额）',
        'sort_order': 210,
    },
)

MENU_PERMISSION_CODES = (
    'absence_reason:read',
    'piece_rate_rule:read',
    'piece_rate_record:read',
)

CONFIG_WRITE_CODES = (
    'absence_reason:create',
    'absence_reason:update',
    'piece_rate_rule:create',
    'piece_rate_rule:update',
    'piece_rate_record:create',
    'piece_rate_record:update',
)

ACTION_CODES = (
    'absence_request:submit',
    'absence_request:approve',
    'absence_request:reject',
    'absence_request:cancel',
    'absence_plan:carryover',
    'absence_plan:expire',
    'absence_accrual_rule:run',
)

PERMISSION_SEEDS: Tuple[Tuple[str, str], ...] = (
    ('absence_reason:read', '查看请假原因'),
    ('absence_reason:create', '新建请假原因'),
    ('absence_reason:update', '编辑请假原因'),
    ('piece_rate_rule:read', '查看计件单价规则'),
    ('piece_rate_rule:create', '新建计件单价规则'),
    ('piece_rate_rule:update', '编辑计件单价规则'),
    ('piece_rate_record:read', '查看计件记录'),
    ('piece_rate_record:create', '新建计件记录'),
    ('piece_rate_record:update', '编辑计件记录'),
    ('absence_request:submit', '提交请假申请'),
    ('absence_request:approve', '审批通过请假申请'),
    ('absence_request:reject', '驳回请假申请'),
    ('absence_request:cancel', '撤销请假申请'),
    ('absence_plan:carryover', '假期方案结转'),
    ('absence_plan:expire', '假期方案到期失效'),
    ('absence_accrual_rule:run', '执行假期额度规则'),
)

ALL_CODES = MENU_PERMISSION_CODES + CONFIG_WRITE_CODES + ACTION_CODES

#: 角色权限集 → 授权码（按 permission_sets.code 查找，不写死 id）
ROLE_GRANTS: Dict[str, Tuple[str, ...]] = {
    'admin': ALL_CODES,
    'hr_admin': ALL_CODES,
    'hr': ALL_CODES,
    'hr_manager': ALL_CODES,
    'manager': MENU_PERMISSION_CODES + ACTION_CODES,
    'employee': ('absence_request:submit', 'absence_request:cancel'),
}
MENU_GRANT_ROLES = ('admin', 'hr_admin', 'hr', 'hr_manager')

SEED_SHIFT_CODE = 'DAY-STD'
SEED_RESOURCE_GROUP_CODE = 'WC-DEFAULT'
SEED_GROUP_CODE = 'GRP-DEFAULT'
SEED_LOCATION_CODE = 'SITE-SH'


def _has_table(conn, name: str) -> bool:
    return _ms_has_table(conn, name)


def _columns(conn, table: str) -> set:
    try:
        return set(_ms_table_columns(conn, table))
    except Exception:  # noqa: BLE001
        return set()


# ---------------------------------------------------------------------------
# 1. 扩展列
# ---------------------------------------------------------------------------

def _extend_columns(conn: sqlite3.Connection) -> List[str]:
    added: List[str] = []
    for table, columns in EXTEND_COLUMNS.items():
        if not _has_table(conn, table):
            print('  - [SKIP] 表不存在: %s' % table)
            continue
        existing = _columns(conn, table)
        for name, ddl in columns:
            if name in existing:
                continue
            conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, name, ddl))
            print('  + ALTER TABLE %s ADD COLUMN %s' % (table, name))
            added.append('%s.%s' % (table, name))
    return added


# ---------------------------------------------------------------------------
# 2/3. 菜单 + 权限 + 默认授权
# ---------------------------------------------------------------------------

def _do_permissions(conn: sqlite3.Connection) -> int:
    return ensure_permissions(conn, PERMISSION_SEEDS)


def _insert_row(conn, table: str, row: Dict[str, Any]) -> None:
    cols = _columns(conn, table)
    keys = [key for key in row if key in cols]
    conn.execute(
        'INSERT INTO %s (%s) VALUES (%s)'
        % (table, ', '.join(keys), ', '.join('?' for _ in keys)),
        [row[key] for key in keys])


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


def _grant_permissions(conn, set_id: int, codes: Iterable[str]) -> int:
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
        row: Dict[str, Any] = {
            'permission_set_id': set_id,
            'permission_id': perm[0],
            'granted': 1,
            'created_at': SEED_TS,
        }
        _insert_row(conn, 'permission_set_permissions', row)
        granted += 1
    return granted


def _grant_menus(conn, set_id: int, menu_codes: Iterable[str]) -> int:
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
    for role_code, set_id in _resolve_set_ids(conn).items():
        total += _grant_permissions(conn, set_id, ROLE_GRANTS[role_code])
        if role_code in MENU_GRANT_ROLES:
            total += _grant_menus(
                conn, set_id, tuple(row['menu_code'] for row in MENUS))
    return total


# ---------------------------------------------------------------------------
# 4. 演示租户种子（tenant_id=1，按 code 幂等）
# ---------------------------------------------------------------------------

def _first_value(conn, sql: str, params: Sequence[Any] = ()) -> Optional[Any]:
    try:
        row = conn.execute(sql, tuple(params)).fetchone()
    except sqlite3.Error:
        return None
    return row[0] if row else None


def _seed_demo_tenant(conn: sqlite3.Connection) -> None:
    if not (_has_table(conn, 'orgs') and _has_table(conn, 'employees')
            and _has_table(conn, 'calendars')):
        print('  - [SKIP] 演示租户种子: 缺少 orgs/employees/calendars 表')
        return
    first_org = _first_value(
        conn, 'SELECT id FROM orgs WHERE tenant_id = ? ORDER BY id LIMIT 1', (TENANT_ID,))
    first_employee = _first_value(
        conn,
        "SELECT id FROM employees WHERE tenant_id = ? "
        "AND lower(COALESCE(status, '')) = 'active' ORDER BY id LIMIT 1",
        (TENANT_ID,))
    first_calendar = _first_value(
        conn,
        "SELECT id FROM calendars WHERE tenant_id = ? "
        "AND lower(COALESCE(status, '')) = 'active' ORDER BY id LIMIT 1",
        (TENANT_ID,))
    missing = []
    if first_org is None:
        missing.append('orgs')
    if first_employee is None:
        missing.append('active employees')
    if first_calendar is None:
        missing.append('active calendars')
    if missing:
        print('  - [SKIP] 演示租户种子: 缺少前置数据 %s' % ', '.join(missing))
        return

    if _has_table(conn, 'shifts'):
        existing = _first_value(
            conn, 'SELECT id FROM shifts WHERE tenant_id = ? AND code = ?',
            (TENANT_ID, SEED_SHIFT_CODE))
        if existing is None:
            _insert_row(conn, 'shifts', {
                'tenant_id': TENANT_ID,
                'code': SEED_SHIFT_CODE,
                'name': '标准白班',
                'start_time': '08:30',
                'end_time': '17:30',
                'crosses_midnight': 0,
                'break_minutes': 60,
                'shift_type': 'regular',
                'org_id': first_org,
                'is_active': 1,
                'valid_from': '2000-01-01',
                'created_at': SEED_TS,
                'updated_at': SEED_TS,
            })
            print('  + SEED shift %s' % SEED_SHIFT_CODE)

    if _has_table(conn, 'resource_groups'):
        existing = _first_value(
            conn, 'SELECT id FROM resource_groups WHERE tenant_id = ? AND code = ?',
            (TENANT_ID, SEED_RESOURCE_GROUP_CODE))
        if existing is None:
            _insert_row(conn, 'resource_groups', {
                'tenant_id': TENANT_ID,
                'code': SEED_RESOURCE_GROUP_CODE,
                'name': '默认工作中心',
                'group_kind': 'work_center',
                'org_id': first_org,
                'is_active': 1,
                'valid_from': '2000-01-01',
                'created_at': SEED_TS,
                'updated_at': SEED_TS,
            })
            print('  + SEED resource_group %s' % SEED_RESOURCE_GROUP_CODE)

    if not (_has_table(conn, 'attendance_groups')
            and _has_table(conn, 'attendance_group_members')):
        print('  - [SKIP] 演示租户考勤组种子: 缺少 attendance_groups 表')
        return
    work_time_system_id = _first_value(
        conn,
        'SELECT id FROM attendance_work_time_systems WHERE tenant_id = ? AND code = ?',
        (TENANT_ID, 'STANDARD'))
    punch_rule_id = _first_value(
        conn,
        "SELECT id FROM attendance_punch_rules WHERE tenant_id = ? AND code = ? "
        "AND lower(COALESCE(status, '')) = 'active'",
        (TENANT_ID, 'DEFAULT'))
    if work_time_system_id is None or punch_rule_id is None:
        print('  - [SKIP] 演示租户考勤组种子: 缺少工时制度 STANDARD 或打卡规则 DEFAULT')
        return

    shift_id = _first_value(
        conn, 'SELECT id FROM shifts WHERE tenant_id = ? AND code = ?',
        (TENANT_ID, SEED_SHIFT_CODE)) if _has_table(conn, 'shifts') else None
    calendar_id = _first_value(
        conn,
        "SELECT id FROM calendars WHERE tenant_id = ? AND code = 'CAL-000001' "
        "AND lower(COALESCE(status, '')) = 'active'",
        (TENANT_ID,)) or first_calendar
    location_id = _first_value(
        conn,
        'SELECT id FROM locations WHERE tenant_id = ? AND code = ?',
        (TENANT_ID, SEED_LOCATION_CODE)) if _has_table(conn, 'locations') else None

    group_id = _first_value(
        conn, 'SELECT id FROM attendance_groups WHERE tenant_id = ? AND code = ?',
        (TENANT_ID, SEED_GROUP_CODE))
    if group_id is None:
        _insert_row(conn, 'attendance_groups', {
            'tenant_id': TENANT_ID,
            'code': SEED_GROUP_CODE,
            'name': '默认考勤组',
            'group_type': 'FIXED',
            'work_time_system_id': work_time_system_id,
            'default_shift_id': shift_id,
            'calendar_id': calendar_id,
            'work_location_id': location_id,
            'punch_rule_id': punch_rule_id,
            'effective_from': '2000-01-01',
            'effective_to': None,
            'org_id': first_org,
            'status': 'ACTIVE',
            'created_at': SEED_TS,
            'updated_at': SEED_TS,
        })
        group_id = _first_value(
            conn, 'SELECT id FROM attendance_groups WHERE tenant_id = ? AND code = ?',
            (TENANT_ID, SEED_GROUP_CODE))
        print('  + SEED attendance_group %s' % SEED_GROUP_CODE)

    if group_id is not None:
        exists_member = conn.execute(
            "SELECT 1 FROM attendance_group_members WHERE tenant_id = ? AND group_id = ? "
            "AND scope_type = 'EMPLOYEE' AND (employee_id = ? OR scope_id = ?) LIMIT 1",
            (TENANT_ID, group_id, first_employee, first_employee)).fetchone()
        if not exists_member:
            _insert_row(conn, 'attendance_group_members', {
                'tenant_id': TENANT_ID,
                'group_id': group_id,
                'employee_id': first_employee,
                'scope_type': 'EMPLOYEE',
                'scope_id': first_employee,
                'effective_from': '2000-01-01',
                'effective_to': None,
                'created_at': SEED_TS,
                'updated_at': SEED_TS,
            })
            print('  + SEED attendance_group_member employee=%s' % first_employee)


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------

def migrate_conn(conn: sqlite3.Connection) -> bool:
    """在已打开连接上执行扩展列/权限/菜单/授权/种子（事务由调用方控制）。"""
    _extend_columns(conn)
    _do_permissions(conn)
    ensure_menu(conn, MENUS, group_code=GROUP_CODE)
    _do_grants(conn)
    _seed_demo_tenant(conn)
    return True


def requires_tables() -> list:
    return ['employees', 'orgs', 'calendars', 'locations',
            'attendance_work_time_systems', 'attendance_punch_rules',
            'attendance_groups', 'attendance_punch_records',
            'absence_types', 'absence_reasons',
            'permissions', 'permission_sets', 'permission_set_permissions',
            'permission_set_menu_permissions', 'menus']


def prerequisites() -> list:
    return []


def migrate(db_path, skip_backup: bool = False) -> bool:  # noqa: ARG001
    path = Path(db_path)
    if not path.exists():
        print('[v622] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v622] 开始: HCM 劳动力主数据 P0（扩展列 + 菜单/权限 + 演示租户种子）')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v622] 迁移提交完成')
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v622 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        problems: List[str] = []
        for table, columns in EXTEND_COLUMNS.items():
            if not _has_table(conn, table):
                problems.append('缺表: %s' % table)
                continue
            existing = _columns(conn, table)
            for name, _ddl in columns:
                if name not in existing:
                    problems.append('缺扩展列: %s.%s' % (table, name))
        problems.extend(verify_menu(conn, MENUS, group_code=GROUP_CODE))
        problems.extend(verify_permissions(
            conn, [code for code, _name in PERMISSION_SEEDS]))
        set_ids = _resolve_set_ids(conn)
        if 'admin' not in set_ids:
            print('[v622 verify] [warn] 未找到系统管理员权限集 admin，跳过默认授权校验')
        elif _has_table(conn, 'permission_set_permissions'):
            for code in ('absence_reason:read', 'piece_rate_rule:read',
                         'piece_rate_record:read'):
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
        # 演示租户种子：仅当前置数据齐全时校验
        try:
            ready = (_first_value(
                conn, 'SELECT id FROM orgs WHERE tenant_id = ? ORDER BY id LIMIT 1',
                (TENANT_ID,)) is not None
                and _first_value(
                    conn,
                    "SELECT id FROM employees WHERE tenant_id = ? "
                    "AND lower(COALESCE(status, '')) = 'active' ORDER BY id LIMIT 1",
                    (TENANT_ID,)) is not None
                and _first_value(
                    conn,
                    "SELECT id FROM calendars WHERE tenant_id = ? "
                    "AND lower(COALESCE(status, '')) = 'active' ORDER BY id LIMIT 1",
                    (TENANT_ID,)) is not None)
        except sqlite3.Error:
            ready = False
        if ready and _has_table(conn, 'attendance_groups'):
            group = conn.execute(
                'SELECT id FROM attendance_groups WHERE tenant_id = ? AND code = ?',
                (TENANT_ID, SEED_GROUP_CODE)).fetchone()
            if not group:
                problems.append('缺演示考勤组: %s' % SEED_GROUP_CODE)
            elif _has_table(conn, 'attendance_group_members'):
                member = conn.execute(
                    'SELECT 1 FROM attendance_group_members '
                    'WHERE tenant_id = ? AND group_id = ? LIMIT 1',
                    (TENANT_ID, group[0])).fetchone()
                if not member:
                    problems.append('演示考勤组缺成员: %s' % SEED_GROUP_CODE)
        if problems:
            print('[v622 verify] 失败:')
            for item in problems:
                print('  ! %s' % item)
            return False
        print('[v622 verify] 通过')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v622 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        # 演示种子（仅 tenant_id=1 且按 code 精确匹配）
        if _has_table(conn, 'attendance_group_members'):
            conn.execute(
                'DELETE FROM attendance_group_members WHERE tenant_id = ? AND group_id IN '
                '(SELECT id FROM attendance_groups WHERE tenant_id = ? AND code = ?)',
                (TENANT_ID, TENANT_ID, SEED_GROUP_CODE))
        for table, code in (
                ('attendance_groups', SEED_GROUP_CODE),
                ('shifts', SEED_SHIFT_CODE),
                ('resource_groups', SEED_RESOURCE_GROUP_CODE)):
            if _has_table(conn, table):
                conn.execute(
                    'DELETE FROM %s WHERE tenant_id = ? AND code = ?' % table,
                    (TENANT_ID, code))
        delete_menu(conn, MENUS)
        if _has_table(conn, 'permission_set_permissions'):
            codes = [code for code, _name in PERMISSION_SEEDS]
            marks = ', '.join('?' for _ in codes)
            conn.execute(
                'DELETE FROM permission_set_permissions WHERE permission_id IN '
                '(SELECT id FROM permissions WHERE code IN (%s))' % marks, codes)
        if _has_table(conn, 'permission_set_menu_permissions'):
            menu_codes = [row['menu_code'] for row in MENUS]
            marks = ', '.join('?' for _ in menu_codes)
            conn.execute(
                'DELETE FROM permission_set_menu_permissions WHERE menu_code IN (%s)'
                % marks, menu_codes)
        if _has_table(conn, 'permissions'):
            conn.executemany(
                'DELETE FROM permissions WHERE code = ?',
                [(code,) for code, _name in PERMISSION_SEEDS])
        for table, columns in EXTEND_COLUMNS.items():
            if not _has_table(conn, table):
                continue
            existing = _columns(conn, table)
            for name, _ddl in columns:
                if name in existing:
                    try:
                        conn.execute('ALTER TABLE %s DROP COLUMN %s' % (table, name))
                    except sqlite3.OperationalError:
                        pass
        conn.commit()
        print('[v622 rollback] 已回滚')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate_pg(data_source) -> bool:
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
