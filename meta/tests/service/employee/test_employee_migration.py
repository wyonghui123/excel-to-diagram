# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 夹具经 new_compat_conn 翻译（AUTOINCREMENT→PG IDENTITY 等），双后端已验证。
# ALLOW_RAW_SQL: 迁移测试在用例级临时库直写基础设施表 DDL 与种子，验证建表/种子/幂等/回滚。
"""v185 员工主数据 + 员工排班迁移测试（建表 / 索引 / 枚举 / 权限 / 菜单 / 幂等 / 回滚）

依据: docs/specs/spec-unified-resource-model-2026-11-01-v1.0.md
      §FR-015 员工主数据（薄）/ §9.3 数据模型表 / §9.5 实施顺序

口径:
  用最小基础设施表（menus / menu_permissions / permissions / permission_sets /
  permission_set_permissions / enum_types / enum_values）在临时库重放 migrate ——
  验证 2 表 + 6 普通索引 + 2 部分唯一索引 + 2 组枚举（8 值）+ 8 权限 + 1 菜单
  挂主数据（sort_order=102）；复跑只 SKIP；回滚删表 / 菜单 / 权限，枚举保留。
  不写真实开发库；本文件不含裸 SQL DML（播种经 factories）。
"""
import os
import sqlite3
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

from meta.migrations import v185__employee_master as v185  # noqa: E402
from meta.migrations.v185__employee_master import (  # noqa: E402
    ASSIGNMENTS_TABLE,
    EMPLOYEES_TABLE,
    ENUM_SEEDS,
    INDEXES,
    MENUS,
    PARENT_MENU,
    PERMISSIONS,
    TABLES,
    UNIQUE_KEYS,
)
from meta.tests import test_db_support as _tds  # noqa: E402
from meta.tests.factories._pricing_p2_helpers import seed_row  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
SCHEMA_DIR = os.path.join(ROOT, "meta", "schemas")

# bo_id -> 该对象 yaml 中所有枚举字段的 (field_id, enum_type_id)
ENUM_FIELDS_BY_BO = {
    'employee': [('employment_type', 'employment_type'),
                 ('status', 'employment_status')],
}

INFRA_DDL = (
    """
CREATE TABLE menus (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    menu_code VARCHAR(200) UNIQUE NOT NULL,
    menu_name VARCHAR(200) NOT NULL,
    menu_path VARCHAR(200),
    page_type VARCHAR(200) NOT NULL DEFAULT 'object_list',
    object_types TEXT,
    primary_object_type VARCHAR(200),
    bo_bindings TEXT,
    required_permissions TEXT,
    required_any_permission INTEGER DEFAULT 0,
    data_permission_hint TEXT,
    page_config TEXT,
    parent_menu VARCHAR(200),
    icon VARCHAR(200),
    color VARCHAR(200),
    description VARCHAR(200),
    sort_order INTEGER DEFAULT 0,
    is_active INTEGER DEFAULT 1,
    show_in_sidebar INTEGER DEFAULT 1,
    auto_generated INTEGER DEFAULT 0
)
""",
    """
CREATE TABLE menu_permissions (
    menu_code VARCHAR(200) UNIQUE NOT NULL,
    menu_name VARCHAR(200) NOT NULL,
    menu_path VARCHAR(200) NOT NULL,
    required_permissions TEXT,
    required_any_permission INTEGER DEFAULT 0,
    parent_menu VARCHAR(200),
    icon VARCHAR(200),
    sort_order INTEGER DEFAULT 0,
    is_active INTEGER DEFAULT 1,
    data_permission_hint TEXT,
    created_at DATETIME,
    updated_at DATETIME
)
""",
    """
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(200) UNIQUE NOT NULL,
    name VARCHAR(200) NOT NULL,
    resource_type VARCHAR(200),
    action VARCHAR(200)
)
""",
    """
CREATE TABLE permission_sets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(200) UNIQUE NOT NULL,
    name VARCHAR(200) NOT NULL,
    description TEXT,
    is_active INTEGER DEFAULT 1,
    is_system INTEGER DEFAULT 0
)
""",
    """
CREATE TABLE permission_set_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    permission_set_id INTEGER NOT NULL,
    permission_id INTEGER NOT NULL,
    granted INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME
)
""",
    """
CREATE TABLE enum_types (
    id VARCHAR(200) PRIMARY KEY,
    name VARCHAR(200) NOT NULL,
    category VARCHAR(200) NOT NULL,
    mutability VARCHAR(200) NOT NULL,
    dimension_schema TEXT,
    description TEXT,
    created_at DATETIME
)
""",
    """
CREATE TABLE enum_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    enum_type_id VARCHAR(200) NOT NULL,
    code VARCHAR(200) NOT NULL,
    name VARCHAR(200) NOT NULL,
    name_en VARCHAR(200),
    dimensions TEXT,
    sort_order INTEGER DEFAULT 0,
    is_active INTEGER DEFAULT 1,
    is_system INTEGER DEFAULT 0,
    parent_code VARCHAR(200),
    metadata TEXT,
    created_at DATETIME
)
""",
)


def _make_db(tmp_path: Path):
    conn = _tds.new_compat_conn('employee_master.db', tmp_path=tmp_path)
    for ddl in INFRA_DDL:
        conn.execute(ddl)
    seed_row(conn, 'menus', menu_code=PARENT_MENU, menu_name='主数据',
             menu_path='', page_type='multi_object_hub', is_active=1,
             show_in_sidebar=1)
    seed_row(conn, 'permission_sets', code='admin', name='管理员', is_active=1)
    seed_row(conn, 'permission_sets', code='default', name='默认权限集',
             is_active=1)
    conn.commit()
    return conn


def _scalar(conn, sql: str, params=()):
    return conn.execute(sql, params).fetchone()


def _table_names(conn) -> set:
    return {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}


def _index_names(conn) -> set:
    return {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index'")}


def _load_raw(bo_id):
    with open(os.path.join(SCHEMA_DIR, bo_id + '.yaml'), 'r', encoding='utf-8') as f:
        return yaml.safe_load(f)


def _field(schema, field_id):
    for f in schema.get('fields') or []:
        if f.get('id') == field_id:
            return f
    return None


def test_fresh_creates_tables_indexes_enums_permissions_menu(tmp_path):
    conn = _make_db(tmp_path)
    assert v185.migrate_conn(conn) is True

    names = _table_names(conn)
    assert EMPLOYEES_TABLE in names
    assert ASSIGNMENTS_TABLE in names
    assert len(TABLES) == 2

    index_names = _index_names(conn)
    for name, _table, _sql in INDEXES + UNIQUE_KEYS:
        assert name in index_names, '缺索引 {0}'.format(name)
    assert len(INDEXES) == 6
    assert len(UNIQUE_KEYS) == 2

    assert _scalar(conn, 'SELECT COUNT(*) FROM enum_types')[0] == len(ENUM_SEEDS)
    assert len(ENUM_SEEDS) == 2
    expected_values = sum(len(seed[3]) for seed in ENUM_SEEDS)
    assert expected_values == 8
    assert _scalar(conn, 'SELECT COUNT(*) FROM enum_values')[0] == expected_values

    assert _scalar(conn, 'SELECT COUNT(*) FROM permissions')[0] == len(PERMISSIONS)
    assert len(PERMISSIONS) == 8
    for code, _name, _rtype, _action in PERMISSIONS:
        assert _scalar(conn, 'SELECT 1 FROM permissions WHERE code=?', (code,))

    for set_code in ('admin', 'default'):
        set_row = _scalar(
            conn, 'SELECT id FROM permission_sets WHERE code=?', (set_code,))
        assert set_row, '缺权限集 {0}'.format(set_code)
        assert _scalar(
            conn, 'SELECT COUNT(*) FROM permission_set_permissions '
                  'WHERE permission_set_id=?', (set_row[0],)
        )[0] == len(PERMISSIONS)

    assert _scalar(conn, 'SELECT COUNT(*) FROM menus WHERE parent_menu=?',
                   (PARENT_MENU,))[0] == len(MENUS)
    assert len(MENUS) == 1
    assert _scalar(conn, 'SELECT COUNT(*) FROM menu_permissions')[0] == len(MENUS)
    assert v185.verify_conn(conn) is True


def test_menu_fields_and_ordering(tmp_path):
    conn = _make_db(tmp_path)
    assert v185.migrate_conn(conn) is True

    rows = conn.execute(
        'SELECT menu_code, menu_path, sort_order, show_in_sidebar, '
        'page_type, primary_object_type FROM menus WHERE parent_menu=?',
        (PARENT_MENU,)).fetchall()

    assert len(rows) == 1
    row = rows[0]
    assert row[0] == 'employee-list'
    assert row[1] == '/master-data/employee'
    assert row[2] == 102
    assert row[3] == 0
    assert row[4] == 'object_list'
    assert row[5] == 'employee'
    assert _scalar(conn, 'SELECT is_active FROM menus WHERE menu_code=?',
                   ('employee-list',))[0] == 1


def test_enum_seeds_match_schema_declarations():
    """type id 与 schema 的 enum_type_id 一字不差，取值顺序与 enum_values 一致。"""
    seeds = {seed[0]: [v[0] for v in seed[3]] for seed in ENUM_SEEDS}
    assert set(seeds) == {t for _bo, fields in ENUM_FIELDS_BY_BO.items()
                          for _fid, t in fields}
    for bo_id, fields in ENUM_FIELDS_BY_BO.items():
        schema = _load_raw(bo_id)
        for field_id, type_id in fields:
            field = _field(schema, field_id)
            assert field is not None, '{0}.{1} 缺失'.format(bo_id, field_id)
            assert field['value_help']['source']['enum_type_id'] == type_id
            assert [v['value'] for v in field['enum_values']] == seeds[type_id], \
                '{0} 取值与枚举种子不一致'.format(type_id)


def test_permission_codes_two_segment(tmp_path):
    conn = _make_db(tmp_path)
    assert v185.migrate_conn(conn) is True
    for bo_id in ('employee', 'employee_shift_assignment'):
        for action in ('read', 'create', 'update', 'delete'):
            code = '{0}:{0}_{1}'.format(bo_id, action)
            assert _scalar(conn, 'SELECT action, resource_type FROM permissions '
                                 'WHERE code=?', (code,)) == (action, bo_id)


def test_rerun_is_idempotent(tmp_path):
    conn = _make_db(tmp_path)
    assert v185.migrate_conn(conn) is True

    def snapshot():
        return (
            _scalar(conn, 'SELECT COUNT(*) FROM menus')[0],
            _scalar(conn, 'SELECT COUNT(*) FROM menu_permissions')[0],
            _scalar(conn, 'SELECT COUNT(*) FROM permissions')[0],
            _scalar(conn, 'SELECT COUNT(*) FROM permission_set_permissions')[0],
            _scalar(conn, 'SELECT COUNT(*) FROM enum_types')[0],
            _scalar(conn, 'SELECT COUNT(*) FROM enum_values')[0],
            len(_index_names(conn)),
            len(_table_names(conn)),
        )

    before = snapshot()
    assert v185.migrate_conn(conn) is True
    assert snapshot() == before
    assert v185.verify_conn(conn) is True


def test_partial_unique_indexes_enforced(tmp_path):
    conn = _make_db(tmp_path)
    assert v185.migrate_conn(conn) is True
    seed_row(conn, 'employees', employee_no='E1', name='甲',
             person_profile_id=1, org_id=0, status='active',
             hire_date='2026-01-01')
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError):
        seed_row(conn, 'employees', employee_no='E1', name='乙',
                 person_profile_id=2, org_id=0, status='active',
                 hire_date='2026-02-01')
    conn.rollback()
    # 历史离职行可同号
    seed_row(conn, 'employees', employee_no='E1', name='甲',
             person_profile_id=1, org_id=0, status='terminated',
             hire_date='2020-01-01', termination_date='2021-01-01')
    conn.commit()
    assert v185.verify_conn(conn) is True


def test_rollback_drops_tables_menu_permissions(tmp_path):
    conn = _make_db(tmp_path)
    assert v185.migrate_conn(conn) is True

    assert v185.rollback_conn(conn) is True

    names = _table_names(conn)
    assert EMPLOYEES_TABLE not in names
    assert ASSIGNMENTS_TABLE not in names
    assert _scalar(conn, 'SELECT 1 FROM menus WHERE menu_code=?',
                   ('employee-list',)) is None
    assert _scalar(conn, 'SELECT COUNT(*) FROM menu_permissions')[0] == 0
    assert _scalar(conn, 'SELECT COUNT(*) FROM permissions')[0] == 0
    assert _scalar(conn, 'SELECT COUNT(*) FROM permission_set_permissions')[0] == 0
    # 枚举种子保留（可能已被其他对象引用）
    assert _scalar(conn, 'SELECT COUNT(*) FROM enum_types')[0] == len(ENUM_SEEDS)
    assert v185.verify_conn(conn) is False
